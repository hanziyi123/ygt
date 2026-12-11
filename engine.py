# -*- coding: utf-8 -*-
"""Generic causal-graph engine for the causalflow console.

This module is intentionally UI-agnostic.  It turns an uploaded table into
three kinds of evidence (linear Granger, neural Granger, process-constrained
v2 graph), then builds a reviewable candidate graph and exports model inputs.

The LIC1019B example is only a configuration, not a code path.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
import pandas as pd
from scipy import stats

try:  # networkx is optional; fallback DFS is used if missing
    import networkx as nx
except Exception:  # pragma: no cover
    nx = None

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
except Exception:  # pragma: no cover
    plt = None


# ---------------------------------------------------------------------------
# constants / schemas
# ---------------------------------------------------------------------------

ROLE_LABELS = {
    "target": "目标",
    "direct_parent": "直接父节点",
    "upstream": "上游变量",
    "downstream": "下游变量",
    "control_mv": "控制变量",
    "missing": "缺失/需补测",
    "unused": "不使用",
}
ROLE_KEYS = {v: k for k, v in ROLE_LABELS.items()}

REVIEW_LABELS = ["待评审", "已确认", "观察", "剔除", "补数据", "控制边", "下游边", "专家覆盖"]
REVIEW_KEYS = {
    "待评审": "proposed",
    "已确认": "confirmed",
    "观察": "observe",
    "剔除": "rejected",
    "补数据": "needs_more_data",
    "控制边": "control_edge",
    "下游边": "downstream_edge",
    "专家覆盖": "expert_override",
}
REVIEW_LABEL_BY_KEY = {v: k for k, v in REVIEW_KEYS.items()}

LAST_DRAW_ERROR = ""

EVIDENCE_COLS = [
    "evidence_id", "method", "src", "dst", "edge_type", "score", "score_type",
    "p_value", "stability", "lag_point", "lag_low", "lag_high", "lag_unit",
    "boundary_flag", "n_samples", "n_folds", "seed_mean", "seed_std",
    "conditioning_set", "data_hash", "config_hash", "code_hash", "created_at",
    "process_status",
    "detail",
]

CANDIDATE_COLS = [
    "edge_id", "src", "dst", "edge_type", "relationship",
    "method_sources", "linear_score", "linear_stability", "linear_lag",
    "neural_score", "neural_stability", "neural_lag",
    "v2_score", "v2_lag",
    "pcmci_score", "pcmci_stability", "pcmci_lag",
    "lag_low", "lag_high",
    "importance", "importance_source", "process_status",
    "review_status", "reviewer", "review_time", "comment",
]


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def df_hash(df: pd.DataFrame) -> str:
    h = pd.util.hash_pandas_object(df, index=True).values.tobytes()
    return sha256_bytes(h)


def config_hash(params: dict[str, Any]) -> str:
    return sha256_bytes(json.dumps(params, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))


def make_dated_run_dir(root: str | Path, when: datetime | None = None) -> Path:
    """Create ``root/YYYY-MM-DD``; if that day already has output, use _2, _3...

    Every locked graph gets one folder containing all of its files.  The first
    run of a day is exactly ``YYYY-MM-DD``; later runs on the same day get a
    numeric suffix so an earlier result is never overwritten.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    when = when or datetime.now()
    date = when.strftime("%Y-%m-%d")
    candidate = root / date
    if not candidate.exists():
        candidate.mkdir()
        return candidate
    if not any(candidate.iterdir()):
        return candidate
    i = 2
    while True:
        candidate = root / f"{date}_{i}"
        if not candidate.exists():
            candidate.mkdir()
            return candidate
        if not any(candidate.iterdir()):
            return candidate
        i += 1



def code_hash() -> str:
    try:
        return sha256_bytes(Path(__file__).read_bytes())
    except Exception:
        return ""


def safe_float(x: Any, default: float = float("nan")) -> float:
    try:
        v = float(x)
        return v if math.isfinite(v) else default
    except Exception:
        return default


def sanitize_json(obj: Any) -> Any:
    """Recursively replace NaN/Inf/numpy scalars so the result is strict JSON."""
    if isinstance(obj, dict):
        return {str(k): sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_json(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if obj is pd.NA:
        return None
    return obj


def find_time_column(df: pd.DataFrame, preferred: str | None = None) -> str | None:
    if preferred and preferred in df.columns:
        return preferred
    for c in df.columns:
        s = str(c).strip().lower()
        if s in {"时间", "time", "timestamp", "datetime", "date", "日期"}:
            return c
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            return c
    # try parsing the first few rows of object columns
    for c in df.columns:
        if df[c].dtype == object:
            sample = df[c].dropna().astype(str).head(5)
            if len(sample) == 0:
                continue
            try:
                parsed = pd.to_datetime(sample, errors="coerce")
                if parsed.notna().mean() >= 0.8:
                    return c
            except Exception:
                pass
    return None


# ---------------------------------------------------------------------------
# data preparation
# ---------------------------------------------------------------------------

@dataclass
class PreparedData:
    data: pd.DataFrame
    target: str
    columns: list[str]
    freq_min: int
    data_hash: str
    quality: dict[str, Any] = field(default_factory=dict)
    dropped_columns: list[str] = field(default_factory=list)

    @property
    def target_idx(self) -> int:
        return self.columns.index(self.target)

    def matrix(self) -> np.ndarray:
        return self.data[self.columns].to_numpy(dtype=float)


def suggest_roles(
    df: pd.DataFrame,
    target: str,
    time_col: str | None = None,
    max_lag: int = 12,
) -> pd.DataFrame:
    """Suggest process roles from DCS tag semantics + lead/lag correlation.

    This is a *suggestion* only: data can propose control/downstream/upstream
    candidates, but cannot prove direct parent / path / missing variables.
    """
    if target not in df.columns:
        raise ValueError(f"目标变量 {target!r} 不在数据列中。")
    tc = find_time_column(df, time_col)
    data = df.drop(columns=[tc]) if tc in df.columns else df
    data = data.select_dtypes(include=[np.number])
    if target not in data.columns:
        raise ValueError("目标列不是数值列，无法建议角色。")
    n = len(data)
    if n < 50:
        raise ValueError("样本太少，无法建议角色。")
    step = max(1, n // 5000)
    data = data.iloc[::step].copy()
    y_all = data[target].astype(float).to_numpy()
    labels = {"target": "目标", "direct_parent": "直接父节点", "upstream": "上游",
              "downstream": "下游", "control_mv": "控制变量", "missing": "缺失/需补测",
              "unused": "不使用"}

    def corr(a: np.ndarray, b: np.ndarray) -> float:
        if len(a) < 20 or np.std(a) < 1e-12 or np.std(b) < 1e-12:
            return 0.0
        return float(np.corrcoef(a, b)[0, 1])

    rows = [{"变量": target, "role": "target", "建议角色": "目标",
             "置信度": "—", "依据": "手动指定的预测目标"}]
    for c in data.columns:
        if c == target:
            continue
        tag = str(c)
        m = re.search(r"\.([A-Za-z]+)$", tag)
        suffix = m.group(1).upper() if m else ""
        # DCS: .SV/.MV/.OP are setpoint / controller output, not process parents.
        if suffix in {"SV", "MV", "OP"}:
            rows.append({"变量": c, "role": "control_mv", "建议角色": "控制变量",
                         "置信度": "高", "依据": f"位号后缀 .{suffix}，按控制量处理"})
            continue
        x_all = data[c].astype(float).to_numpy()
        valid = np.isfinite(x_all) & np.isfinite(y_all)
        if valid.sum() < 50:
            rows.append({"变量": c, "role": "unused", "建议角色": "不使用",
                         "置信度": "低", "依据": "有效样本不足"})
            continue
        x = x_all[valid]
        y = y_all[valid]
        lead, rev = [], []
        for k in range(1, max(1, min(int(max_lag), len(x) // 20)) + 1):
            lead.append(abs(corr(x[:-k], y[k:])))
            rev.append(abs(corr(y[:-k], x[k:])))
        lead_best = int(np.argmax(lead)) + 1 if lead else 0
        rev_best = int(np.argmax(rev)) + 1 if rev else 0
        lead_score = max(lead) if lead else 0.0
        rev_score = max(rev) if rev else 0.0
        diff = lead_score - rev_score
        if lead_score >= 0.05 and diff >= 0.01:
            conf = "中" if diff < 0.15 else "较高"
            rows.append({"变量": c, "role": "upstream", "建议角色": "上游",
                         "置信度": conf,
                         "依据": f"数据上领先目标约 {lead_best} 步（|r|={lead_score:.2f}），仅候选"})
        elif rev_score >= 0.05 and diff <= -0.01:
            conf = "中" if abs(diff) < 0.15 else "较高"
            rows.append({"变量": c, "role": "downstream", "建议角色": "下游",
                         "置信度": conf,
                         "依据": f"目标领先它约 {rev_best} 步（|r|={rev_score:.2f}），仅候选"})
        elif max(lead_score, rev_score) >= 0.02:
            # weak but directional: keep it as a low-confidence suggestion
            if lead_score >= rev_score:
                rows.append({"变量": c, "role": "upstream", "建议角色": "上游",
                             "置信度": "低",
                             "依据": f"弱领先信号（|r|={lead_score:.2f}），仅候选"})
            else:
                rows.append({"变量": c, "role": "downstream", "建议角色": "下游",
                             "置信度": "低",
                             "依据": f"弱滞后信号（|r|={rev_score:.2f}），仅候选"})
        else:
            rows.append({"变量": c, "role": "unused", "建议角色": "不使用",
                         "置信度": "低", "依据": "领先/滞后方向不明显"})
    return pd.DataFrame(rows, columns=["变量", "role", "建议角色", "置信度", "依据"])


def prepare_data(
    df: pd.DataFrame,
    target: str,
    time_col: str | None = None,
    candidates: Iterable[str] | None = None,
    freq_min: int = 5,
    highpass_hours: float = 10.0,
    max_missing_ratio: float = 0.4,
    progress: Callable[[str], None] | None = None,
) -> PreparedData:
    """Clean, resample, optionally high-pass, and align a wide table."""
    say = progress or (lambda _: None)
    if df is None or len(df) == 0:
        raise ValueError("数据为空。")
    df = df.copy()
    tc = find_time_column(df, time_col)
    if tc is None:
        raise ValueError("找不到时间列，请在上传数据中保留“时间/time/timestamp”列。")
    say(f"时间列：{tc}")
    df[tc] = pd.to_datetime(df[tc], errors="coerce")
    df = df.dropna(subset=[tc]).sort_values(tc)
    df = df.drop_duplicates(subset=[tc], keep="last")
    df = df.set_index(tc)

    if target not in df.columns:
        raise ValueError(f"目标变量 {target!r} 不在数据列中。")
    if candidates is None:
        candidates = [c for c in df.columns if c != target]
    candidates = [c for c in candidates if c in df.columns and c != target]
    cols = [target] + candidates
    df = df[cols].apply(pd.to_numeric, errors="coerce")

    raw_rows = len(df)
    # resample
    if freq_min and int(freq_min) > 1:
        df = df.resample(f"{int(freq_min)}min").mean()
        say(f"重采样：{freq_min} min，{len(df)} 行")
    # remove columns with too many missing or no variance
    keep = []
    dropped = []
    for c in df.columns:
        miss = float(df[c].isna().mean())
        if miss > max_missing_ratio:
            dropped.append((c, f"缺失率 {miss:.1%}"))
            continue
        if df[c].dropna().nunique() < 3:
            dropped.append((c, "有效取值过少/近似常数"))
            continue
        keep.append(c)
    if target not in keep:
        raise ValueError(f"目标变量 {target!r} 缺失过多或近似常数，无法建模。")
    df = df[keep]
    # fill short gaps, then drop remaining
    df = df.ffill(limit=3).dropna()
    if len(df) < 50:
        raise ValueError(f"有效样本过少：{len(df)} 行。请降低频率或检查数据。")

    # optional high-pass: subtract rolling mean to remove slow drift
    if highpass_hours and highpass_hours > 0:
        win = max(3, int(round(highpass_hours * 60 / max(1, int(freq_min)))))
        if win < len(df):
            df = df - df.rolling(win, min_periods=max(3, win // 2)).mean()
            df = df.dropna()
            say(f"高通：{highpass_hours} h（窗口 {win} 点）")

    df = df.replace([np.inf, -np.inf], np.nan).dropna()
    if len(df) < 50:
        raise ValueError(f"清洗后样本过少：{len(df)} 行。")

    quality = {
        "raw_rows": int(raw_rows),
        "clean_rows": int(len(df)),
        "columns": int(len(df.columns)),
        "start": str(df.index.min()),
        "end": str(df.index.max()),
        "freq_min": int(freq_min),
        "highpass_hours": float(highpass_hours or 0),
        "missing_ratio": {c: float(df[c].isna().mean()) for c in df.columns},
        "dropped_columns": dropped,
    }
    return PreparedData(
        data=df,
        target=target,
        columns=list(df.columns),
        freq_min=int(freq_min),
        data_hash=df_hash(df),
        quality=quality,
        dropped_columns=[c for c, _ in dropped],
    )


# ---------------------------------------------------------------------------
# linear conditional Granger
# ---------------------------------------------------------------------------

def _lag_design(X: np.ndarray, lags: int) -> tuple[np.ndarray, np.ndarray]:
    """Return (Y, Z) where Y is X[lags:], Z contains lagged X plus intercept."""
    n, p = X.shape
    if n <= lags + 5:
        raise ValueError("样本不足以构建滞后矩阵。")
    Y = X[lags:]
    blocks = [np.ones((len(Y), 1))]
    for k in range(1, lags + 1):
        blocks.append(X[lags - k:n - k])
    Z = np.hstack(blocks)
    return Y, Z


def _rss(y: np.ndarray, X: np.ndarray) -> float:
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    r = y - X @ beta
    return float(r @ r)


def linear_granger(
    prep: PreparedData,
    max_lag: int = 12,
    folds: int = 5,
    min_score: float = 0.005,
    focus_nodes: Iterable[str] | None = None,
    progress: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """Conditional Granger: drop the source's whole lag block, measure ΔR².

    ``focus_nodes`` limits the destinations.  The console passes the main
    target plus intermediate nodes on the process-prior paths, so upstream
    chains are still recovered without treating every variable as a target.
    """
    say = progress or (lambda _: None)
    X = prep.matrix()
    n, p = X.shape
    if p < 2:
        raise ValueError("至少需要目标 + 1 个候选变量。")
    max_lag = max(2, min(int(max_lag), max(2, n // 20)))
    focus_set = {str(x) for x in focus_nodes} if focus_nodes else None
    if focus_set:
        dst_indices = [prep.columns.index(x) for x in focus_set if x in prep.columns]
        if not dst_indices:
            dst_indices = [prep.target_idx]
    else:
        dst_indices = list(range(p))
    say(f"线性条件 Granger：{p} 变量，{n} 点，max_lag={max_lag}，{folds} 折；"
        f"边目标 {len(dst_indices)} 个")

    # Precompute per-fold design matrices (contiguous time blocks)
    fold_slices = np.array_split(np.arange(n), max(2, int(folds)))
    fold_designs = []
    for sl in fold_slices:
        if len(sl) <= max_lag + 5:
            continue
        seg = X[sl]
        try:
            Y, Z = _lag_design(seg, max_lag)
        except ValueError:
            continue
        fold_designs.append((Y, Z))
    if not fold_designs:
        raise ValueError("分折后样本不足，请减少 max_lag 或 folds。")

    # full-data design for p-value and lag profile
    Y_full, Z_full = _lag_design(X, max_lag)
    base_cols = list(range(Z_full.shape[1]))
    var_blocks = {v: [1 + k * p + v for k in range(max_lag)] for v in range(p)}
    target_idx = prep.target_idx
    rows: list[dict[str, Any]] = []
    created = now_iso()
    dhash = prep.data_hash
    chash = config_hash({"method": "linear", "max_lag": max_lag, "folds": folds, "min_score": min_score})
    chash_code = code_hash()

    # Fit the full-data model once for all destinations.  A single-column drop
    # (used by the lag profile) is then available analytically:
    #   RSS_drop_j = RSS_full + beta_j^2 / (X'X)^{-1}_{jj}
    # This removes ~1,300 repeated OLS fits for a 10-variable graph.
    beta_full, *_ = np.linalg.lstsq(Z_full, Y_full, rcond=None)
    resid_full = Y_full - Z_full @ beta_full
    full_rss_full = np.einsum("ij,ij->j", resid_full, resid_full)
    XtX_inv = np.linalg.pinv(Z_full.T @ Z_full)

    # Precompute the full-model RSS once per destination / fold.  The previous
    # implementation refit the same full model for every source, which was the
    # main reason a 10-variable graph took ~1 minute.
    full_rss_fold = np.zeros((p, len(fold_designs)), dtype=float)
    for fi, (Yf, Zf) in enumerate(fold_designs):
        for d in range(p):
            full_rss_fold[d, fi] = _rss(Yf[:, d], Zf)

    for dst in dst_indices:
        y_full = Y_full[:, dst]
        rss_full = full_rss_full[dst]
        for src in range(p):
            if src == dst:
                continue
            # fold stability: only the reduced model has to be fitted now
            dr2_folds = []
            for fi, (Yf, Zf) in enumerate(fold_designs):
                drop = [c for c in var_blocks[src] if c < Zf.shape[1]]
                keep = [c for c in base_cols if c < Zf.shape[1] and c not in drop]
                r0 = _rss(Yf[:, dst], Zf[:, keep])
                r1 = full_rss_fold[dst, fi]
                dr2_folds.append((r0 - r1) / r0 if r0 > 1e-12 else 0.0)
            mean_dr2 = float(np.mean(dr2_folds)) if dr2_folds else 0.0
            stability = float(np.mean([d > 0.002 for d in dr2_folds])) if dr2_folds else 0.0

            # Cheap screen before the expensive p-value / lag profile.
            if mean_dr2 < min_score and stability < 0.4:
                continue

            # p-value from full-data F test
            keep_full = [c for c in base_cols if c not in var_blocks[src]]
            rss_reduced = _rss(y_full, Z_full[:, keep_full])
            q = len(var_blocks[src])
            df2 = len(y_full) - Z_full.shape[1]
            if rss_full > 0 and df2 > 0:
                F = ((rss_reduced - rss_full) / q) / (rss_full / df2)
                p_value = float(stats.f.sf(max(F, 0.0), q, df2))
            else:
                p_value = 1.0

            # lag profile: analytic single-column drop, no extra OLS fits
            profile = []
            for k in range(max_lag):
                j = 1 + k * p + src
                denom = float(XtX_inv[j, j])
                delta = float(beta_full[j, dst] ** 2 / denom) if denom > 1e-15 else 0.0
                r0 = rss_full + delta
                profile.append(float(delta / r0) if r0 > 1e-12 else 0.0)
            best = int(np.argmax(profile)) + 1
            lag_point = best * prep.freq_min
            lag_low = max(1, best - 1) * prep.freq_min
            lag_high = min(max_lag, best + 1) * prep.freq_min
            boundary = best in (1, max_lag)

            rows.append({
                "evidence_id": f"EV-L-{len(rows)+1:04d}",
                "method": "linear",
                "src": prep.columns[src],
                "dst": prep.columns[dst],
                "edge_type": "process",
                "score": mean_dr2,
                "score_type": "delta_r2",
                "p_value": p_value,
                "stability": stability,
                "lag_point": lag_point,
                "lag_low": lag_low,
                "lag_high": lag_high,
                "lag_unit": "min",
                "boundary_flag": bool(boundary),
                "n_samples": int(len(y_full)),
                "n_folds": int(len(fold_designs)),
                "seed_mean": np.nan,
                "seed_std": np.nan,
                "conditioning_set": "all_other_vars",
                "data_hash": dhash,
                "config_hash": chash,
                "code_hash": chash_code,
                "created_at": created,
                "detail": json.dumps({"lag_profile": [round(v, 6) for v in profile]}, ensure_ascii=False),
            })
        say(f"  边目标 {prep.columns[dst]}：完成 {p-1} 个候选")
    return pd.DataFrame(rows, columns=EVIDENCE_COLS)


# ---------------------------------------------------------------------------
# neural Granger
# ---------------------------------------------------------------------------

def neural_granger(
    prep: PreparedData,
    max_lag: int = 12,
    folds: int = 3,
    seeds: int = 2,
    epochs: int = 80,
    patience: int = 10,
    hidden: tuple[int, int] = (128, 64),
    lr: float = 2e-3,
    lam: float = 3e-4,
    lag_topk: int = 5,
    lag_profile_max_points: int = 20000,
    lag_exclude: Iterable[str] | None = None,
    progress: Callable[[str], None] | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """MLP + group lasso + permutation importance, generic over columns.

    ``lag_topk > 0`` 时，对 ΔMSE 排名前 K 的变量做**逐滞后阶**置换，
    得到该变量的滞后剖面并据此填 lag_point/lag_low/lag_high——
    这是神经证据补滞后的唯一严谨来源（整块置换只回答"有没有用"）。
    """
    say = progress or (lambda _: None)
    try:
        import torch
        import torch.nn as nn
        import torch.nn.functional as F
    except Exception as e:  # pragma: no cover
        raise RuntimeError("神经 Granger 需要 PyTorch，请先安装 torch。") from e

    torch.set_num_threads(max(1, min(12, os.cpu_count() or 4)))
    X = prep.matrix()
    n, p = X.shape
    max_lag = max(2, min(int(max_lag), max(2, n // 20)))
    target_idx = prep.target_idx
    say(f"神经 Granger：{p} 变量，{n} 点，max_lag={max_lag}，{folds} 折 × {seeds} seed")

    class Net(nn.Module):
        def __init__(self, din: int):
            super().__init__()
            self.fc1 = nn.Linear(din, hidden[0])
            self.fc2 = nn.Linear(hidden[0], hidden[1])
            self.fc3 = nn.Linear(hidden[1], 1)
            self.do = nn.Dropout(0.1)

        def forward(self, x):
            z = F.relu(self.fc1(x))
            z = self.do(z)
            z = F.relu(self.fc2(z))
            z = self.do(z)
            return self.fc3(z).squeeze(-1)

    def design(idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        idx = np.asarray(idx)
        idx = idx[idx >= max_lag]
        Xlag = np.stack([X[idx - k] for k in range(1, max_lag + 1)], axis=1)
        return idx, Xlag.reshape(len(idx), -1)

    def train_net(Xtr, ytr, Xva, yva, seed: int):
        torch.manual_seed(seed)
        net = Net(Xtr.shape[1])
        opt = torch.optim.Adam(net.parameters(), lr=lr)
        Xtr_t = torch.tensor(Xtr, dtype=torch.float32)
        ytr_t = torch.tensor(ytr, dtype=torch.float32)
        Xva_t = torch.tensor(Xva, dtype=torch.float32)
        yva_t = torch.tensor(yva, dtype=torch.float32)
        best, best_state, wait = float("inf"), None, 0
        for _ in range(int(epochs)):
            net.train()
            perm = torch.randperm(len(Xtr_t))
            for i in range(0, len(Xtr_t), 512):
                j = perm[i:i + 512]
                pred = net(Xtr_t[j])
                loss = F.mse_loss(pred, ytr_t[j])
                w = net.fc1.weight
                g = 0.0
                for v in range(p):
                    cols = [k * p + v for k in range(max_lag)]
                    g = g + torch.sqrt((w[:, cols] ** 2).sum() + 1e-8)
                loss = loss + lam * g
                opt.zero_grad()
                loss.backward()
                opt.step()
            net.eval()
            with torch.no_grad():
                v = float(F.mse_loss(net(Xva_t), yva_t))
            if v < best - 1e-8:
                best, wait = v, 0
                best_state = {k: t.detach().clone() for k, t in net.state_dict().items()}
            else:
                wait += 1
                if wait >= patience:
                    break
        if best_state is not None:
            net.load_state_dict(best_state)
        return net

    edges = np.linspace(0, n, max(2, int(folds)) + 1).astype(int)
    imp = np.zeros((len(edges) - 1, int(seeds), p), dtype=float)
    r2s: list[float] = []
    fold_ctx: list[dict[str, Any]] = []   # 供逐阶滞后剖面复用训练好的网络
    for f in range(len(edges) - 1):
        tr_idx = np.concatenate([np.arange(0, edges[f]), np.arange(edges[f + 1], n)])
        te_idx = np.arange(edges[f], edges[f + 1])
        itr, Xtr = design(tr_idx)
        ite, Xte = design(te_idx)
        if len(itr) < 30 or len(ite) < 10:
            continue
        m = int(len(itr) * 0.85)
        # standardize using train stats
        mu, sd = Xtr[:m].mean(0), Xtr[:m].std(0) + 1e-8
        Xtr = (Xtr - mu) / sd
        Xte = (Xte - mu) / sd
        y_mu, y_sd = float(np.mean(X[itr[:m], target_idx])), float(np.std(X[itr[:m], target_idx]) + 1e-8)
        ytr = (X[itr, target_idx] - y_mu) / y_sd
        yte = (X[ite, target_idx] - y_mu) / y_sd
        fold_nets = []
        for si in range(int(seeds)):
            seed = 100 + si
            net = train_net(Xtr[:m], ytr[:m], Xtr[m:], ytr[m:], seed)
            net.eval()
            fold_nets.append(net)
            with torch.no_grad():
                pt = net(torch.tensor(Xte, dtype=torch.float32)).numpy()
            base = float(np.mean((pt - yte) ** 2))
            r2 = 1 - base / (float(np.var(yte)) + 1e-12)
            r2s.append(float(r2))
            g = torch.Generator()
            g.manual_seed(1000 + seed)
            for v in range(p):
                cols = [k * p + v for k in range(max_lag)]
                Xp = torch.tensor(Xte, dtype=torch.float32).clone()
                perm = torch.randperm(len(Xp), generator=g)
                Xp[:, cols] = Xp[perm][:, cols]
                with torch.no_grad():
                    q = net(Xp).numpy()
                imp[f, si, v] = float(np.mean((q - yte) ** 2)) - base
        fold_ctx.append({"ite": ite, "mu": mu, "sd": sd, "y_mu": y_mu, "y_sd": y_sd,
                         "nets": fold_nets})
        say(f"  折 {f+1}/{len(edges)-1} 完成，线性/神经测试 R²={np.mean(r2s):.3f}")

    mean_imp = imp.mean((0, 1)) if imp.size else np.zeros(p)
    std_imp = imp.mean(1).std(0) if imp.size else np.zeros(p)
    stab = (imp > 1e-4).mean((0, 1)) if imp.size else np.zeros(p)

    # ---- 逐阶滞后剖面（Top-K 变量）：补神经证据缺失的滞后 ----
    lag_profiles: dict[int, list[float]] = {}
    if lag_topk and lag_topk > 0 and fold_ctx and max_lag >= 2:
        _exclude = {str(x) for x in (lag_exclude or [])}
        order = [v for v in np.argsort(-mean_imp)
                 if v != target_idx and prep.columns[int(v)] not in _exclude][:int(lag_topk)]
        if order:
            say(f"  逐阶置换：Top-{len(order)} 变量 × {max_lag} 阶（每折最多 "
                f"{lag_profile_max_points} 点）")
            acc = {int(v): np.zeros(max_lag, dtype=float) for v in order}
            n_runs = 0
            for ctx in fold_ctx:
                ite = np.asarray(ctx["ite"])
                stride = max(1, int(np.ceil(len(ite) / max(1, lag_profile_max_points))))
                ite_sub = ite[::stride]
                _, Xte_sub = design(ite_sub)
                Xte_sub = (Xte_sub - ctx["mu"]) / ctx["sd"]
                yte_sub = (X[ite_sub, target_idx] - ctx["y_mu"]) / ctx["y_sd"]
                Xt = torch.tensor(Xte_sub, dtype=torch.float32)
                yt = torch.tensor(yte_sub, dtype=torch.float32)
                g = torch.Generator()
                g.manual_seed(4242)
                for net in ctx["nets"]:
                    net.eval()
                    with torch.no_grad():
                        base = float(F.mse_loss(net(Xt), yt))
                    for v in order:
                        for k in range(1, max_lag + 1):
                            col = (k - 1) * p + int(v)
                            Xp = Xt.clone()
                            perm = torch.randperm(len(Xp), generator=g)
                            Xp[:, col] = Xp[perm, col]
                            with torch.no_grad():
                                delta = float(F.mse_loss(net(Xp), yt)) - base
                            acc[int(v)][k - 1] += delta
                    n_runs += 1
            if n_runs:
                for v, arr in acc.items():
                    lag_profiles[v] = [round(float(x / n_runs), 8) for x in arr]
    rows = []
    created = now_iso()
    dhash = prep.data_hash
    chash = config_hash({"method": "neural", "max_lag": max_lag, "folds": folds, "seeds": seeds,
                         "epochs": epochs, "hidden": hidden, "lag_topk": lag_topk})
    chash_code = code_hash()
    freq = int(prep.freq_min)
    for v, c in enumerate(prep.columns):
        if v == target_idx:
            continue
        if mean_imp[v] <= 0 and stab[v] <= 0:
            continue
        prof = lag_profiles.get(v)
        if prof:
            best = int(np.argmax(prof)) + 1
            lag_point = float(best * freq)
            lag_low = float(max(1, best - 1) * freq)
            lag_high = float(min(max_lag, best + 1) * freq)
            boundary = bool(best in (1, max_lag))
        else:
            lag_point = lag_low = lag_high = np.nan
            boundary = False
        detail_obj: dict[str, Any] = {
            "test_r2_mean": float(np.mean(r2s)) if r2s else None,
            "test_r2_std": float(np.std(r2s)) if r2s else None,
        }
        if prof:
            detail_obj["lag_profile"] = prof
            detail_obj["lag_source"] = "per-lag permutation (top-k)"
        rows.append({
            "evidence_id": f"EV-N-{len(rows)+1:04d}",
            "method": "neural",
            "src": c,
            "dst": prep.target,
            "edge_type": "process",
            "score": float(mean_imp[v]),
            "score_type": "delta_mse",
            "p_value": np.nan,
            "stability": float(stab[v]),
            "lag_point": lag_point,
            "lag_low": lag_low,
            "lag_high": lag_high,
            "lag_unit": "min",
            "boundary_flag": boundary,
            "n_samples": int(len(Xte)),
            "n_folds": int(len(edges) - 1),
            "seed_mean": float(mean_imp[v]),
            "seed_std": float(std_imp[v]),
            "conditioning_set": "all_other_vars",
            "data_hash": dhash,
            "config_hash": chash,
            "code_hash": chash_code,
            "created_at": created,
            "detail": json.dumps(detail_obj, ensure_ascii=False),
        })
    metrics = {"test_r2_mean": float(np.mean(r2s)) if r2s else None,
               "test_r2_std": float(np.std(r2s)) if r2s else None,
               "n_folds": int(len(edges) - 1), "seeds": int(seeds),
               "lag_profile_vars": len(lag_profiles)}
    return pd.DataFrame(rows, columns=EVIDENCE_COLS), metrics


# ---------------------------------------------------------------------------
# v2 / process-constrained graph
# ---------------------------------------------------------------------------

def v2_process_graph(
    prep: PreparedData,
    roles: dict[str, str],
    prior_edges: list[dict[str, Any]],
    linear_evidence: pd.DataFrame | None = None,
    neural_evidence: pd.DataFrame | None = None,
    progress: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """Process-constrained graph: prior structure + data strength + lag intervals."""
    say = progress or (lambda _: None)
    target = prep.target
    lin = _evidence_lookup(linear_evidence)
    neu = _evidence_lookup(neural_evidence)
    edges: dict[tuple[str, str], dict[str, Any]] = {}

    def add(src: str, dst: str, edge_type: str = "process", lag_low=None, lag_high=None, reason="工艺先验"):
        if src == dst or src not in prep.columns or dst not in prep.columns:
            return
        key = (src, dst)
        if key in edges:
            return
        le = lin.get(key, {})
        ne = neu.get(key, {})
        score = le.get("score", np.nan)
        if not np.isfinite(score) and np.isfinite(ne.get("score", np.nan)):
            score = ne.get("score", np.nan)
        edges[key] = {
            "src": src, "dst": dst, "edge_type": edge_type,
            "v2_score": score if np.isfinite(score) else 0.0,
            "v2_lag": lag_low if lag_low is not None else le.get("lag_point", np.nan),
            "lag_low": lag_low if lag_low is not None else le.get("lag_low", np.nan),
            "lag_high": lag_high if lag_high is not None else le.get("lag_high", np.nan),
            "process_status": reason,
        }

    # 1) explicit prior edges win
    for e in prior_edges or []:
        add(e.get("src", ""), e.get("dst", ""), e.get("edge_type", "process"),
            e.get("lag_low"), e.get("lag_high"), e.get("reason", "工艺先验"))
    # 2) if no prior, derive from roles + linear evidence
    if not edges:
        for src, role in roles.items():
            if src not in prep.columns or src == target:
                continue
            if role in {"direct_parent", "upstream"}:
                add(src, target, "process", reason="角色推断")
            elif role == "downstream":
                add(target, src, "downstream", reason="下游角色")
            elif role == "control_mv":
                add(target, src, "control", reason="控制变量")
    # 3) make sure direct parents from roles exist
    for src, role in roles.items():
        if role == "direct_parent" and src != target:
            add(src, target, "process", reason="直接父节点")
    # 4) add strong linear edges that are not forbidden by roles
    if linear_evidence is not None and len(linear_evidence):
        for _, r in linear_evidence.iterrows():
            src, dst = r["src"], r["dst"]
            if (src, dst) in edges:
                continue
            if roles.get(src) == "downstream" or roles.get(src) == "control_mv":
                continue
            if r.get("score", 0) >= 0.03 and r.get("stability", 0) >= 0.6:
                add(src, dst, "process", reason="线性强边")
    say(f"v2 工艺图：{len(edges)} 条边")
    rows = []
    for i, (key, e) in enumerate(edges.items(), 1):
        rows.append({
            "evidence_id": f"EV-V-{i:04d}",
            "method": "v2",
            "src": e["src"], "dst": e["dst"], "edge_type": e["edge_type"],
            "score": e["v2_score"], "score_type": "process_constrained",
            "p_value": np.nan, "stability": np.nan,
            "lag_point": e["v2_lag"], "lag_low": e["lag_low"], "lag_high": e["lag_high"],
            "lag_unit": "min", "boundary_flag": False,
            "n_samples": len(prep.data), "n_folds": np.nan,
            "seed_mean": np.nan, "seed_std": np.nan,
            "conditioning_set": "process_prior",
            "data_hash": prep.data_hash,
            "config_hash": config_hash({"method": "v2", "n_edges": len(edges)}),
            "code_hash": code_hash(), "created_at": now_iso(),
            "process_status": e["process_status"],
            "detail": json.dumps({"process_status": e["process_status"]}, ensure_ascii=False),
        })
    return pd.DataFrame(rows, columns=EVIDENCE_COLS)


# ---------------------------------------------------------------------------
# fusion / candidate graph
# ---------------------------------------------------------------------------

def _evidence_lookup(ev: pd.DataFrame | None) -> dict[tuple[str, str], dict[str, Any]]:
    """同一 (src,dst) 多行证据（如 PCMCI 的多个滞后阶）保留最强的一行。
    分数相同则保留更小滞后（更保守）。"""
    if ev is None or len(ev) == 0:
        return {}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for _, r in ev.iterrows():
        key = (r["src"], r["dst"])
        cand = r.to_dict()
        prev = out.get(key)
        if prev is None:
            out[key] = cand
            continue
        s_new = cand.get("score", float("-inf"))
        s_old = prev.get("score", float("-inf"))
        l_new = cand.get("lag_point", float("inf"))
        l_old = prev.get("lag_point", float("inf"))
        try:
            s_new = float(s_new) if pd.notna(s_new) else float("-inf")
            s_old = float(s_old) if pd.notna(s_old) else float("-inf")
        except Exception:
            pass
        better = (s_new > s_old) or (
            s_new == s_old and pd.notna(l_new) and pd.notna(l_old) and float(l_new) < float(l_old)
        )
        if better:
            out[key] = cand
    return out


def build_candidate_edges(
    prep: PreparedData,
    roles: dict[str, str],
    evidence: pd.DataFrame,
    prior_edges: list[dict[str, Any]] | None = None,
    forbidden_edges: list[tuple[str, str]] | None = None,
    min_score: float = 0.008,
) -> pd.DataFrame:
    """Union evidence + prior, classify, and attach review fields."""
    target = prep.target
    lin = _evidence_lookup(evidence[evidence["method"] == "linear"] if len(evidence) else None)
    neu = _evidence_lookup(evidence[evidence["method"] == "neural"] if len(evidence) else None)
    v2 = _evidence_lookup(evidence[evidence["method"] == "v2"] if len(evidence) else None)
    pc = _evidence_lookup(evidence[evidence["method"] == "pcmci"] if len(evidence) else None)
    forbidden = set(map(tuple, forbidden_edges or []))
    keys: set[tuple[str, str]] = set()
    for k, v in lin.items():
        if v.get("score", 0) >= min_score or v.get("stability", 0) >= 0.4:
            keys.add(k)
    for k, v in neu.items():
        if v.get("score", 0) >= 0.003 or v.get("stability", 0) >= 0.5:
            keys.add(k)
    keys |= set(v2.keys())
    keys |= set(pc.keys())
    for e in prior_edges or []:
        keys.add((e.get("src", ""), e.get("dst", "")))
    keys = {k for k in keys if k[0] in prep.columns and k[1] in prep.columns and k[0] != k[1]}
    prior_pairs = {(e.get("src", ""), e.get("dst", "")) for e in (prior_edges or [])}

    rows = []
    for i, (src, dst) in enumerate(sorted(keys, key=lambda x: (x[1], x[0])), 1):
        if (src, dst) in forbidden:
            continue
        le = lin.get((src, dst), {})
        ne = neu.get((src, dst), {})
        ve = v2.get((src, dst), {})
        # edge type / relationship from prior or roles
        etype = ve.get("edge_type") or ("downstream" if roles.get(dst) == "downstream" and src == target else "process")
        if roles.get(src) == "downstream":
            etype = "downstream"
        if roles.get(src) == "control_mv":
            etype = "control"
        if etype == "process" and dst == target and roles.get(src) == "direct_parent":
            relationship = "直接父节点"
        elif etype == "process" and dst == target and roles.get(src) == "upstream":
            relationship = "上游/间接"
        elif etype == "downstream":
            relationship = "下游"
        elif etype == "control":
            relationship = "控制边"
        else:
            relationship = "候选"
        pe = pc.get((src, dst), {})
        scores = [x for x in [le.get("score"), ne.get("score"), ve.get("score"), pe.get("score")]
                  if pd.notna(x)]
        importance = max(scores) if scores else np.nan
        methods = [m for m, e in [("linear", le), ("neural", ne), ("v2", ve), ("pcmci", pe)] if e]
        # 滞后优先级：工艺先验(v2) > 线性(分辨率最高) > PCMCI
        lag_low = ve.get("lag_low") if pd.notna(ve.get("lag_low", np.nan)) else le.get("lag_low", np.nan)
        lag_high = ve.get("lag_high") if pd.notna(ve.get("lag_high", np.nan)) else le.get("lag_high", np.nan)
        if pd.isna(lag_low) and pd.notna(ve.get("v2_lag", np.nan)):
            lag_low = ve.get("v2_lag")
        if pd.isna(lag_low) and pd.notna(pe.get("lag_low", np.nan)):
            lag_low = pe.get("lag_low")
        if pd.isna(lag_high) and pd.notna(pe.get("lag_high", np.nan)):
            lag_high = pe.get("lag_high")
        if pd.isna(lag_high) and pd.notna(lag_low):
            lag_high = lag_low
        # target-centric candidate graph: target edges + explicit process-prior paths
        if etype in {"downstream", "control"}:
            if src != target:
                continue
        elif dst != target and (src, dst) not in prior_pairs:
            continue
        # A role is a prior/constraint, not evidence.  Edges created only by a
        # role get "观察" and cannot be confirmed as causal parents; explicit
        # prior edges and data-supported edges stay "待评审".
        role_only = (
            bool(ve) and not le and not ne
            and str(ve.get("process_status", "")) in {"角色推断", "直接父节点", "下游角色", "控制变量"}
        )
        review_status = "观察" if role_only else "待评审"
        rows.append({
            "edge_id": f"E{i:03d}",
            "src": src, "dst": dst, "edge_type": etype, "relationship": relationship,
            "method_sources": "+".join(methods),
            "linear_score": le.get("score", np.nan),
            "linear_stability": le.get("stability", np.nan),
            "linear_lag": le.get("lag_point", np.nan),
            "neural_score": ne.get("score", np.nan),
            "neural_stability": ne.get("stability", np.nan),
            "neural_lag": ne.get("lag_point", np.nan),
            "v2_score": ve.get("score", np.nan),
            "v2_lag": ve.get("v2_lag", np.nan),
            "pcmci_score": pe.get("score", np.nan),
            "pcmci_stability": pe.get("stability", np.nan),
            "pcmci_lag": pe.get("lag_point", np.nan),
            "lag_low": lag_low, "lag_high": lag_high,
            "importance": importance,
            "importance_source": "max(linear, neural, v2, pcmci)" if scores else "",
            "process_status": ve.get("process_status", "数据候选"),
            "review_status": review_status,
            "reviewer": "", "review_time": "", "comment": "",
        })
    out = pd.DataFrame(rows, columns=CANDIDATE_COLS)
    if len(out):
        out["_focus"] = (out["dst"] == target).astype(int)
        out = out.sort_values(["_focus", "importance"], ascending=[False, False]).drop(columns="_focus").reset_index(drop=True)
        out["edge_id"] = [f"E{i:03d}" for i in range(1, len(out) + 1)]
    return out


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------

def validate_graph(
    edges: pd.DataFrame,
    prep: PreparedData,
    roles: dict[str, str],
    forbidden_edges: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if edges is None or len(edges) == 0:
        return [{"level": "error", "code": "no_edges", "message": "没有候选边，无法校验。", "edge_id": ""}]

    # duplicate IDs
    dup = edges[edges["edge_id"].duplicated(keep=False)]
    for _, r in dup.iterrows():
        issues.append({"level": "error", "code": "duplicate_id",
                       "message": f"边编号重复：{r['edge_id']}", "edge_id": r["edge_id"]})

    active = edges[edges["review_status"].isin(["已确认", "专家覆盖"])].copy()
    for _, r in edges.iterrows():
        if r["lag_low"] is not None and r["lag_high"] is not None and pd.notna(r["lag_low"]) and pd.notna(r["lag_high"]):
            if float(r["lag_low"]) > float(r["lag_high"]):
                issues.append({"level": "error", "code": "bad_lag",
                               "message": f"{r['edge_id']} 滞后下限大于上限。", "edge_id": r["edge_id"]})
    # forbidden
    forbidden = set(map(tuple, forbidden_edges or []))
    for _, r in active.iterrows():
        if (r["src"], r["dst"]) in forbidden:
            issues.append({"level": "error", "code": "forbidden",
                           "message": f"{r['src']} → {r['dst']} 是工艺禁止边。", "edge_id": r["edge_id"]})
    # roles
    for _, r in active.iterrows():
        if r["edge_type"] == "process" and roles.get(r["src"]) == "downstream":
            issues.append({"level": "error", "code": "downstream_parent",
                           "message": f"{r['src']} 是下游变量，不能作为已确认父节点。", "edge_id": r["edge_id"]})
        if r["edge_type"] == "process" and roles.get(r["src"]) == "control_mv":
            issues.append({"level": "error", "code": "control_parent",
                           "message": f"{r['src']} 是控制变量，不能作为因果父节点。", "edge_id": r["edge_id"]})
    # DAG among confirmed process edges
    proc = active[active["edge_type"] == "process"]
    graph: dict[str, list[str]] = {}
    for _, r in proc.iterrows():
        graph.setdefault(r["src"], []).append(r["dst"])
    visiting, visited = set(), set()
    cycle_path: list[str] = []

    def dfs(node: str, stack: list[str]) -> bool:
        if node in visiting:
            cycle_path.extend(stack[stack.index(node):] + [node])
            return True
        if node in visited:
            return False
        visiting.add(node)
        for nxt in graph.get(node, []):
            if dfs(nxt, stack + [nxt]):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    for node in list(graph):
        if dfs(node, [node]):
            break
    if cycle_path:
        issues.append({"level": "error", "code": "cycle",
                       "message": "检测到环：" + " → ".join(cycle_path), "edge_id": ""})
    # path lag monotonic: for direct A->B->C and A->C, lag(A->C) >= lag(B->C)
    by_pair = {(r["src"], r["dst"]): r for _, r in proc.iterrows()}
    for (a, b), ra in by_pair.items():
        for (b2, c), rb in by_pair.items():
            if b != b2:
                continue
            direct = by_pair.get((a, c))
            if direct is None:
                continue
            la, lb = ra.get("lag_low"), rb.get("lag_low")
            ld = direct.get("lag_low")
            if all(pd.notna(x) for x in [la, lb, ld]):
                if float(ld) + 1e-6 < float(lb) + float(la):
                    issues.append({"level": "warning", "code": "path_lag",
                                   "message": f"路径 {a}→{b}→{c} 的累计滞后 {float(la)+float(lb):.0f} min "
                                              f"大于直达边 {ld:.0f} min，请确认口径。",
                                   "edge_id": direct["edge_id"]})
    if len(active) == 0:
        issues.append({"level": "error", "code": "no_confirmed", "message": "没有已确认或专家覆盖的边。", "edge_id": ""})
    return issues


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------

def _node_role(roles: dict[str, str], col: str, target: str) -> str:
    if col == target:
        return "target"
    return roles.get(col, "unused")


def export_graph(
    prep: PreparedData,
    edges: pd.DataFrame,
    roles: dict[str, str],
    out_dir: str | Path,
    graph_id: str = "causal_graph",
    version: str = "v1",
    missing_nodes: list[dict[str, Any]] | None = None,
    manifest_extra: dict[str, Any] | None = None,
) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    active = edges[edges["review_status"].isin(["已确认", "专家覆盖", "下游边", "控制边"])].copy()
    causal = active[(active["edge_type"] == "process") &
                    (active["review_status"].isin(["已确认", "专家覆盖"]))].copy()
    downstream = active[active["edge_type"] == "downstream"].copy()
    control = active[active["edge_type"] == "control"].copy()

    nodes = []
    for c in prep.columns:
        role = _node_role(roles, c, prep.target)
        if role == "unused":
            continue
        nodes.append({"tag": c, "name": c, "role": role})

    def edge_rec(r: pd.Series) -> dict[str, Any]:
        return sanitize_json({
            "edge_id": r["edge_id"], "src": r["src"], "dst": r["dst"],
            "edge_type": r["edge_type"], "status": REVIEW_KEYS.get(r["review_status"], "proposed"),
            "usage": "causal_parent" if r["edge_type"] == "process" else "predictive_feature",
            "lag_edge": {"low": r.get("lag_low"), "high": r.get("lag_high"), "unit": "min",
                         "source": r.get("method_sources", ""), "resolution": prep.freq_min},
            "lag_path": {},
            "importance": {"linear_delta_r2": r.get("linear_score"),
                           "neural_delta_mse": r.get("neural_score"),
                           "v2_score": r.get("v2_score"),
                           "pcmci_strength": r.get("pcmci_score")},
            "evidence_refs": [], "process_refs": [r.get("process_status", "")],
            "reviewer": r.get("reviewer", ""), "comment": r.get("comment", ""),
        })

    graph = sanitize_json({
        "graph_id": graph_id, "version": version, "status": "locked",
        "created_at": now_iso(), "target": prep.target,
        "data_version": prep.data_hash,
        "code_version": code_hash(),
        "config_hash": config_hash({"graph_id": graph_id, "version": version}),
        "nodes": nodes,
        "edges": [edge_rec(r) for _, r in active.iterrows()],
        "missing_nodes": missing_nodes or [],
        "notes": ["由 causalflow 通用建图引擎生成。",
                  "causal_parent 仅包含已确认的 process 边；下游/控制边只作预测特征。"],
    })
    graph_path = out / "causal_graph.json"
    graph_path.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")

    # parents.csv
    parent_rows = []
    for _, r in causal[causal["dst"] == prep.target].iterrows():
        parent_rows.append({
            "parent_tag": r["src"], "parent_name": r["src"], "role": roles.get(r["src"], "upstream"),
            "usage": "causal_parent", "weight": r.get("importance"),
            "weight_source": r.get("importance_source", ""),
            "lag_low": r.get("lag_low"), "lag_high": r.get("lag_high"),
            "lag_unit": "min", "status": REVIEW_KEYS.get(r["review_status"], "proposed"),
            "graph_version": version, "comment": r.get("comment", ""),
        })
    parents = pd.DataFrame(parent_rows)
    parents.to_csv(out / "parents.csv", index=False, encoding="utf-8-sig")

    # model_inputs.json: causal vs predictive
    pred_rows: list[dict[str, Any]] = []
    for _, r in downstream.iterrows():
        pred_rows.append({"tag": r["dst"], "usage": "predictive_feature",
                          "reason": "下游变量，可提升预测但不作因果解释"})
    for _, r in control.iterrows():
        pred_rows.append({"tag": r["dst"], "usage": "predictive_feature",
                          "reason": "控制变量，只作预测特征"})
    for _, r in active[active["review_status"] == "观察"].iterrows():
        pred_rows.append({"tag": r["src"], "usage": "predictive_feature",
                          "reason": "观察边，暂不作强因果"})
    pred_df = pd.DataFrame(pred_rows).drop_duplicates("tag") if pred_rows else pd.DataFrame(columns=["tag", "usage", "reason"])
    model_inputs = {
        "graph_version": version,
        "target": prep.target,
        "causal_parents": parents["parent_tag"].tolist() if len(parents) else [],
        "predictive_features": pred_df.to_dict(orient="records"),
        "lag_features": {
            r["src"]: {"low": r.get("lag_low"), "high": r.get("lag_high"), "mode": "window"}
            for _, r in causal[causal["dst"] == prep.target].iterrows()
        },
    }
    (out / "model_inputs.json").write_text(json.dumps(sanitize_json(model_inputs), ensure_ascii=False, indent=2),
                                            encoding="utf-8")

    edges.to_csv(out / "edges.csv", index=False, encoding="utf-8-sig")
    active.to_csv(out / "edges_confirmed.csv", index=False, encoding="utf-8-sig")

    # final deliverable: the graph image itself, not only JSON/CSV
    graph_png = draw_graph(active, prep.target, out / "graph.png",
                           roles=roles, title=f"{graph_id} · {version}")

    # model_ready.json: direct input config for TimesFM / Chronos style models.
    # Covariates = confirmed causal parents of the target, sorted by importance,
    # with lag windows rescaled to the data's sampling frequency.
    channels = list(prep.columns)
    confirmed_parents = causal[causal["dst"] == prep.target].copy()
    if len(confirmed_parents):
        confirmed_parents["_w"] = confirmed_parents.get("importance", 0.0)
        confirmed_parents = confirmed_parents.sort_values("_w", ascending=False)
    covariates = []
    for _, r in confirmed_parents.iterrows():
        lag_low = r.get("lag_low")
        lag_high = r.get("lag_high")
        cov = {
            "tag": r["src"],
            "index": channels.index(r["src"]) if r["src"] in channels else None,
            "role": roles.get(r["src"], "upstream"),
            "usage": "causal_parent",
            "weight": safe_float(r.get("importance"), 0.0),
            "weight_source": r.get("importance_source", ""),
            "lag_low_min": safe_float(lag_low) if pd.notna(lag_low) else None,
            "lag_high_min": safe_float(lag_high) if pd.notna(lag_high) else None,
            "lag_low_steps": None,
            "lag_high_steps": None,
        }
        # steps at the data's own frequency (e.g. 1-min data: steps == minutes)
        step = max(1, prep.freq_min)
        if cov["lag_low_min"] is not None:
            cov["lag_low_steps"] = int(max(1, round(cov["lag_low_min"] / step)))
        if cov["lag_high_min"] is not None:
            cov["lag_high_steps"] = int(max(1, round(cov["lag_high_min"] / step)))
        if cov["lag_high_steps"] is None and cov["lag_low_steps"] is not None:
            cov["lag_high_steps"] = cov["lag_low_steps"]
        covariates.append(cov)

    # predictive features: downstream/control use dst; observed edges use src
    pred_rows: list[dict[str, Any]] = []
    for _, r in downstream.iterrows():
        pred_rows.append({"tag": r["dst"], "usage": "predictive_feature",
                          "reason": "下游变量，可辅助预测但不作因果解释"})
    for _, r in control.iterrows():
        pred_rows.append({"tag": r["dst"], "usage": "predictive_feature",
                          "reason": "控制变量，只作预测特征"})
    for _, r in active[active["review_status"] == "观察"].iterrows():
        pred_rows.append({"tag": r["src"], "usage": "predictive_feature",
                          "reason": "观察边，暂不作强因果"})
    predictive = pd.DataFrame(pred_rows).drop_duplicates("tag").to_dict(orient="records") if pred_rows else []

    model_ready = {
        "target": prep.target,
        "target_index": channels.index(prep.target),
        "channels": channels,
        "graph_version": version,
        "data_hash": prep.data_hash,
        "freq_min": prep.freq_min,
        "context_minutes": None,
        "horizon_minutes": None,
        "n_covariates": len(covariates),
        "covariates": covariates,
        "predictive_features": predictive,
        "usage_note": "covariates 仅用历史值(past_only)；lag_*_steps 按 freq_min 换算；"
                      "context_minutes/horizon_minutes 由模型实验配置填写；"
                      "长上下文模型不要因 lag 截短 context，图只负责选通道和定最小历史。",
    }
    model_ready_path = out / "model_ready.json"
    model_ready_path.write_text(json.dumps(sanitize_json(model_ready), ensure_ascii=False, indent=2),
                                encoding="utf-8")

    manifest = {
        "run_id": out.name, "graph_id": graph_id, "version": version,
        "created_at": now_iso(), "target": prep.target,
        "data_hash": prep.data_hash, "code_hash": code_hash(),
        "quality": prep.quality,
        "n_edges": int(len(edges)), "n_confirmed": int(len(active)),
        "files": ["causal_graph.json", "parents.csv", "model_inputs.json", "model_ready.json",
                  "edges.csv", "edges_confirmed.csv"]
                 + (["graph.png"] if graph_png else []),
    }
    if manifest_extra:
        manifest.update(manifest_extra)
    (out / "manifest.json").write_text(json.dumps(sanitize_json(manifest), ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    result = {"graph": graph_path, "parents": out / "parents.csv",
              "model_inputs": out / "model_inputs.json", "model_ready": model_ready_path,
              "edges": out / "edges.csv",
              "confirmed": out / "edges_confirmed.csv", "manifest": out / "manifest.json"}
    if graph_png:
        result["graph_png"] = graph_png
    return result


# ---------------------------------------------------------------------------
# lightweight graph drawing
# ---------------------------------------------------------------------------

LIC_POS = {
    "FIC1003": (1.00, 8.20), "FT1004A": (1.00, 6.70), "FT1005A": (1.00, 5.20),
    "FIC1009": (3.10, 6.70), "PIC1028A": (5.20, 9.60), "FT1040": (6.95, 9.05),
    "TIC1025": (5.20, 7.85), "TIC1285": (8.00, 6.30), "PIC1023": (8.00, 2.75),
    "LIC1019B": (10.20, 5.55), "FT1037": (12.05, 3.05),
}
LIC_EDGE_OFFSETS = {
    ("FIC1003", "FIC1009"): (0.0, -0.28), ("FT1004A", "FIC1009"): (0.0, 0.28),
    ("FT1005A", "FIC1009"): (0.0, -0.28),
    ("FIC1009", "TIC1025"): (-0.18, 0.10), ("TIC1025", "TIC1285"): (0.05, 0.28),
    ("FIC1009", "TIC1285"): (-0.10, 0.18), ("PIC1028A", "FT1040"): (-0.10, -0.28),
    ("FT1040", "TIC1285"): (0.72, 0.10), ("TIC1285", "LIC1019B"): (0.10, 0.30),
    ("PIC1023", "LIC1019B"): (-0.42, -0.18), ("LIC1019B", "FT1037"): (0.80, 0.40),
    ("FIC1009", "LIC1019B"): (-0.35, -0.38), ("FT1040", "LIC1019B"): (-0.20, 0.38),
    ("PIC1028A", "LIC1019B"): (0.10, 0.45), ("TIC1025", "LIC1019B"): (-0.45, 0.12),
    ("FT1004A", "LIC1019B"): (-0.35, -0.10), ("FT1005A", "LIC1019B"): (-0.30, 0.20),
    ("FIC1003", "LIC1019B"): (-0.20, 0.35),
}


def _short_tag(name: str) -> str:
    # Supports both "LIC1019B" and DCS-style "2203_LIC_1019B.PV".
    m = re.search(r"([A-Z]{2,}[_-]?\d+[A-Z]?(?:[_-]\d+)?)", str(name))
    base = m.group(1) if m else (str(name)[:12] + "…" if len(str(name)) > 12 else str(name))
    # keep .PV/.SV so LIC_1019B.PV and LIC_1019B.SV are distinct nodes
    suffix = re.search(r"\.([A-Za-z][A-Za-z0-9_]*)$", str(name).strip())
    if suffix:
        base += "." + suffix.group(1)
    return base


def _role_label(name: str, roles: dict[str, str] | None, edges: pd.DataFrame, target: str = "") -> str:
    if name == target:
        return "目标"
    key = (roles or {}).get(name)
    label = {
        "target": "目标", "direct_parent": "直接父节点", "upstream": "上游",
        "downstream": "下游", "control_mv": "控制变量", "missing": "缺失",
    }.get(key, "")
    if label:
        return label
    sub = edges[(edges["src"] == name) | (edges["dst"] == name)]
    if len(sub) and (sub["edge_type"] == "downstream").any():
        return "下游"
    if len(sub) and (sub["edge_type"] == "control").any():
        return "控制变量"
    if len(sub) and (sub["dst"] == target).any():
        return "候选父节点"
    return "上游" if len(sub) and (sub["src"] == name).any() else ""


def _edge_lag(r: pd.Series) -> str:
    lo, hi = r.get("lag_low"), r.get("lag_high")
    if pd.notna(lo) and pd.notna(hi):
        if float(lo) == float(hi):
            return f"{float(lo):.0f} min"
        return f"{float(lo):.0f}–{float(hi):.0f} min"
    for k in ("linear_lag", "v2_lag", "lag_point"):
        v = r.get(k)
        if pd.notna(v):
            return f"{float(v):.0f} min"
    return "滞后?"


def _edge_imp(r: pd.Series) -> str:
    for k, label in (("linear_score", "ΔR²"), ("neural_score", "ΔMSE"),
                     ("v2_score", "v2"), ("pcmci_score", "PCMCI")):
        v = r.get(k)
        if pd.notna(v):
            return f"{label}={float(v):.3f}"
    return ""


def _edge_label(r: pd.Series) -> str:
    parts = [_edge_lag(r)]
    imp = _edge_imp(r)
    if imp:
        parts.append(imp)
    if bool(r.get("boundary_flag")):
        parts.append("⚠边界")
    if r.get("edge_type") == "downstream":
        parts.append("下游")
    elif r.get("edge_type") == "control":
        parts.append("控制")
    elif r.get("review_status") in {"待评审", "观察"}:
        parts.append("待评审")
    return "\n".join(parts)


def _lic_positions(edges: pd.DataFrame, target: str) -> dict[str, tuple[float, float]] | None:
    nodes = set(edges["src"]).union(set(edges["dst"]))
    if target not in nodes:
        return None
    out = {}
    for n in nodes:
        tag = _short_tag(n)
        if tag not in LIC_POS:
            return None
        out[n] = LIC_POS[tag]
    return out


def _draw_preset(edges: pd.DataFrame, target: str, out_path: str | Path,
                 roles: dict[str, str] | None, title: str | None) -> Path | None:
    from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
    from matplotlib.lines import Line2D

    pos = _lic_positions(edges, target)
    if not pos:
        return None
    roles = dict(roles or {})
    roles[target] = "target"
    fig, ax = plt.subplots(figsize=(15.6, 10.4))
    ax.set_xlim(0.0, 13.60)
    ax.set_ylim(0.55, 10.45)
    ax.axis("off")
    colors = {"process": "#2E6DA4", "downstream": "#2A9D8F", "control": "#8E6BBE"}

    imps = []
    for _, r in edges.iterrows():
        v = r.get("importance")
        if pd.isna(v):
            v = r.get("linear_score")
        imps.append(float(v) if pd.notna(v) else 0.0)
    max_imp = max(imps) if imps else 1.0

    for idx, (_, r) in enumerate(edges.iterrows()):
        u, v = r["src"], r["dst"]
        if u not in pos or v not in pos:
            continue
        kind = r.get("edge_type", "process")
        status = r.get("review_status", "待评审")
        color = colors.get(kind, "#6B7280")
        pending = status in {"待评审", "观察"}
        lw = 1.0 + 5.8 * max(0.0, imps[idx] / max_imp) ** 0.6 if max_imp > 0 else 1.2
        p1, p2 = pos[u], pos[v]
        rad = 0.10 if (u, v) in {("TIC1025", "TIC1285"), ("PIC1023", "LIC1019B")} else 0.04
        ax.add_patch(FancyArrowPatch(
            p1, p2, arrowstyle="-|>", mutation_scale=13, lw=lw, color=color,
            linestyle=(0, (4, 2)) if pending else "-", alpha=0.88,
            shrinkA=34, shrinkB=36, connectionstyle=f"arc3,rad={rad}", zorder=3,
        ))
        ox, oy = LIC_EDGE_OFFSETS.get((_short_tag(u), _short_tag(v)), (0.0, 0.20))
        mx, my = (p1[0] + p2[0]) / 2 + ox, (p1[1] + p2[1]) / 2 + oy
        ax.text(mx, my, _edge_label(r), ha="center", va="center", fontsize=7.2,
                color=color, zorder=9, linespacing=1.22,
                bbox=dict(boxstyle="round,pad=0.20", fc="white", ec="none", alpha=0.90))

    for n, (x, y) in pos.items():
        is_target = n == target
        role = _role_label(n, roles, edges, target)
        if is_target:
            fc, ec = "#F7E8E8", "#B54A4A"
        elif (roles or {}).get(n) == "downstream":
            fc, ec = "#F1F3F5", "#6B7280"
        else:
            fc, ec = "#E8F0F8", "#2E6DA4"
        w = 2.15 if is_target else 1.95
        h = 1.00 if is_target else 0.88
        ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h,
                                    boxstyle="round,pad=0.04,rounding_size=0.10",
                                    fc=fc, ec=ec, lw=1.8 if is_target else 1.4, zorder=8))
        ax.text(x, y + (0.12 if role else 0), _short_tag(n), ha="center", va="center",
                fontsize=10.0 if is_target else 9.2, fontweight="bold", color="#1F2937", zorder=9)
        if role:
            ax.text(x, y - 0.24, role, ha="center", va="center", fontsize=7.0, color=ec, zorder=9)

    ax.set_title(title or f"{target} 因果图", fontsize=15.5, loc="left", fontweight="bold", pad=12)
    handles = [
        Line2D([0], [0], color=colors["process"], lw=2.2, label="工艺/因果边"),
        Line2D([0], [0], color=colors["downstream"], lw=2.2, ls=(0, (4, 2)), label="下游（预测特征）"),
        Line2D([0], [0], color=colors["control"], lw=2.2, ls=(0, (4, 2)), label="控制边"),
        Line2D([0], [0], color="#D98E2B", lw=1.8, ls=(0, (4, 2)), label="待评审/观察"),
    ]
    ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.0, 0.0),
              fontsize=8.0, frameon=False, ncol=4)
    ax.text(0.0, -0.035, "边标签：上=滞后区间，下=条件 ΔR² / ΔMSE；虚线=未确认；"
                         "下游边不作为因果父节点。",
            transform=ax.transAxes, fontsize=7.8, color="#6B7280", va="top")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=210, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


def draw_graph(
    edges: pd.DataFrame,
    target: str,
    out_path: str | Path,
    roles: dict[str, str] | None = None,
    title: str | None = None,
    use_preset: bool = True,
    max_nodes: int | None = 24,
) -> Path | None:
    """Draw a review-grade causal graph with lag + importance on every edge.

    This follows the old v2/v4 drawing logic: node = variable + role, edge =
    direction + lag interval + evidence strength, line width proportional to
    importance, dashed for pending/observed edges.
    """
    if plt is None:
        return None
    try:
        if nx is None:
            return None
        from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
        from matplotlib.lines import Line2D

        plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS"]
        plt.rcParams["axes.unicode_minus"] = False
        roles = roles or {}
        # Large graphs are unreadable even without overlap: keep target plus
        # the most important nodes so the image stays reviewable.
        if max_nodes and edges is not None and len(edges):
            all_nodes = set(edges["src"]).union(set(edges["dst"]))
            if len(all_nodes) > max_nodes:
                keep = {target}
                ranked = sorted(all_nodes - keep,
                                key=lambda n: -_node_importance(edges, n))
                keep.update(ranked[:max(0, max_nodes - 1)])
                edges = edges[edges["src"].isin(keep) & edges["dst"].isin(keep)].copy()
                title = f"{title or target}（仅显示重要节点 top {max_nodes}）"

        # LIC1019B has a well-tested preset layout from the v2 drawing script.
        # Use it when all node tags are known; other projects use the generic
        # layered layout below.
        if use_preset and _lic_positions(edges, target):
            return _draw_preset(edges, target, out_path, roles, title)

        def short(name: str) -> str:
            return _short_tag(name)

        def role_text(name: str) -> str:
            key = roles.get(name)
            return {
                "target": "目标", "direct_parent": "直接父节点", "upstream": "上游",
                "downstream": "下游", "control_mv": "控制变量", "missing": "缺失",
            }.get(key, "")

        def lag_text(r: pd.Series) -> str:
            lo, hi = r.get("lag_low"), r.get("lag_high")
            if pd.notna(lo) and pd.notna(hi):
                if float(lo) == float(hi):
                    return f"{float(lo):.0f} min"
                return f"{float(lo):.0f}–{float(hi):.0f} min"
            for k in ("linear_lag", "v2_lag", "lag_point"):
                v = r.get(k)
                if pd.notna(v):
                    return f"{float(v):.0f} min"
            return "滞后?"

        def imp_text(r: pd.Series) -> str:
            lin, neu, v2 = r.get("linear_score"), r.get("neural_score"), r.get("v2_score")
            if pd.notna(lin):
                return f"ΔR²={float(lin):.3f}"
            if pd.notna(neu):
                return f"ΔMSE={float(neu):.3f}"
            if pd.notna(v2):
                return f"v2={float(v2):.3f}"
            return ""

        def edge_label(r: pd.Series) -> str:
            parts = [lag_text(r)]
            if imp_text(r):
                parts.append(imp_text(r))
            if r.get("edge_type") == "downstream":
                parts.append("下游")
            elif r.get("edge_type") == "control":
                parts.append("控制")
            elif r.get("review_status") in {"待评审", "观察"}:
                parts.append("待评审")
            return "\n".join(parts)

        g = nx.DiGraph()
        for _, r in edges.iterrows():
            g.add_edge(r["src"], r["dst"], kind=r.get("edge_type", "process"),
                       status=r.get("review_status", "待评审"), row=r)
        if g.number_of_nodes() == 0:
            return None

        # ---- edge metadata per node (shown inside the node box, not on the line)
        def info_for(n: str):
            sub = edges[(edges["src"] == n) & (edges["dst"] == target)]
            if len(sub):
                return sub.iloc[0]
            sub = edges[edges["src"] == n]
            if len(sub):
                return sub.iloc[0]
            sub = edges[edges["dst"] == n]
            return sub.iloc[0] if len(sub) else None

        node_info = {n: info_for(n) for n in g.nodes}

        # ---- layout: star graphs are radial around the target; chains use layers
        process_edges = [(r["src"], r["dst"]) for _, r in edges.iterrows() if r.get("edge_type") == "process"]
        is_star = (
            len(process_edges) > 0
            and all(dst == target for _, dst in process_edges)
            and len(g.nodes) <= 12
        )
        pos = {}
        max_rows_used = 1
        side_all = [n for n in g.nodes if roles.get(n) in {"downstream", "control_mv"}]
        is_star = is_star and not side_all

        if is_star:
            pos[target] = (0.50, 0.50)
            parents = [n for n in g.nodes if n != target]
            parents.sort(key=lambda n: -_node_importance(edges, n))
            lags = []
            for n in parents:
                r = node_info.get(n)
                lo = r.get("lag_low") if r is not None else None
                hi = r.get("lag_high") if r is not None else None
                if pd.notna(lo) and pd.notna(hi):
                    lags.append((float(lo) + float(hi)) / 2)
                elif pd.notna(lo):
                    lags.append(float(lo))
                else:
                    lags.append(10.0)
            lo_l, hi_l = (min(lags), max(lags)) if lags else (0.0, 1.0)
            angles = np.linspace(-np.pi / 2, -np.pi / 2 + 2 * np.pi,
                                 max(1, len(parents)), endpoint=False)
            for n, theta, lag in zip(parents, angles, lags):
                radius = 0.32 + 0.16 * (lag - lo_l) / (hi_l - lo_l) if hi_l > lo_l else 0.40
                pos[n] = (0.50 + radius * math.cos(theta),
                          0.50 + radius * 0.72 * math.sin(theta))
            node_h = 0.120
            node_w = 0.220
        else:
            # Adaptive semantic grid: deepest upstream on the left, target,
            # then downstream/control on the right.  Every group is chunked
            # into columns of at most max_rows, so node count does not force
            # one giant overlapping stack.
            rev = {u: [] for u in g.nodes}
            for u, v in process_edges:
                rev.setdefault(v, []).append(u)
            depth = {target: 0}
            queue = [target]
            while queue:
                cur = queue.pop(0)
                for pred in rev.get(cur, []):
                    if pred not in depth:
                        depth[pred] = depth[cur] + 1
                        queue.append(pred)
            groups: dict[int, list[str]] = {}
            for n, d in depth.items():
                groups.setdefault(d, []).append(n)

            max_rows = 8 if len(g.nodes) <= 32 else 10
            columns: list[list[str]] = []
            for d in sorted([d for d in groups if d > 0], reverse=True):
                nodes = sorted(groups[d], key=lambda n: -_node_importance(edges, n))
                for i in range(0, len(nodes), max_rows):
                    columns.append(nodes[i:i + max_rows])
            columns.append([target])
            side_sorted = sorted(side_all, key=lambda n: -_node_importance(edges, n))
            for i in range(0, len(side_sorted), max_rows):
                columns.append(side_sorted[i:i + max_rows])
            assigned = {n for col in columns for n in col}
            leftovers = [n for n in g.nodes if n not in assigned]
            for i in range(0, len(leftovers), max_rows):
                columns.append(leftovers[i:i + max_rows])
            if not columns:
                columns = [[target]]

            ncols = len(columns)
            nrows = max(len(c) for c in columns)
            x0, x1 = 0.035, 0.965
            y0, y1 = 0.10, 0.90
            cell_w = (x1 - x0) / ncols
            cell_h = (y1 - y0) / max(1, nrows - 1) if nrows > 1 else (y1 - y0)
            for ci, col in enumerate(columns):
                x = x0 + cell_w * (ci + 0.5)
                top = 0.5 + (len(col) - 1) * cell_h / 2
                for ri, n in enumerate(col):
                    pos[n] = (x, top - ri * cell_h)
            max_rows_used = nrows
            node_w = min(0.220, cell_w * 0.88)
            node_h = min(0.100, cell_h * 0.68)

        node_font = max(6.0, min(8.6, node_h * 85))
        detail_font = max(5.0, min(6.6, node_h * 62))
        compact = not is_star
        if compact:
            node_font = max(6.0, min(8.0, node_w * 52))
            detail_font = max(5.0, min(5.8, node_w * 36))
        fig_w = 12.0 if len(g.nodes) <= 24 else 15.2
        fig_h = 8.0 if len(g.nodes) <= 24 else 9.0
        fig, ax = plt.subplots(figsize=(fig_w, fig_h))
        ax.set_xlim(-0.15, 1.12)
        ax.set_ylim(-0.06, 1.08)
        ax.axis("off")

        # ---- edges with labels
        imps = []
        for _, r in edges.iterrows():
            v = r.get("importance")
            if pd.isna(v):
                v = r.get("linear_score")
            imps.append(float(v) if pd.notna(v) else 0.0)
        max_imp = max(imps) if imps else 1.0
        colors = {"process": "#2E6DA4", "downstream": "#2A9D8F", "control": "#8E6BBE"}
        # ---- arrows end at node borders, so arrowheads are never hidden
        def border_point(src: np.ndarray, dst: np.ndarray, at_dst: bool) -> np.ndarray:
            d = dst - src
            if abs(d[0]) < 1e-9 and abs(d[1]) < 1e-9:
                return dst
            sx = (node_w / 2) / abs(d[0]) if abs(d[0]) > 1e-9 else float("inf")
            sy = (node_h / 2) / abs(d[1]) if abs(d[1]) > 1e-9 else float("inf")
            s = min(sx, sy)
            return dst - d * s if at_dst else src + d * s

        for idx, (_, r) in enumerate(edges.iterrows()):
            u, v = r["src"], r["dst"]
            if u not in pos or v not in pos:
                continue
            kind = r.get("edge_type", "process")
            status = r.get("review_status", "待评审")
            color = colors.get(kind, "#6B7280")
            pending = status in {"待评审", "观察"}
            imp = imps[idx] if idx < len(imps) else 0.0
            lw = 0.9 + 5.6 * max(0.0, imp / max_imp) ** 0.65 if max_imp > 0 else 1.2
            c1, c2 = np.array(pos[u]), np.array(pos[v])
            p1 = border_point(c1, c2, at_dst=False)
            p2 = border_point(c1, c2, at_dst=True)
            rad = 0.0 if is_star else (0.08 if abs(p1[0] - p2[0]) < 0.25 else 0.03)
            arrow = FancyArrowPatch(
                p1, p2, arrowstyle="-|>", mutation_scale=15, lw=lw, color=color,
                linestyle=(0, (4, 2)) if pending else "-", alpha=0.92,
                shrinkA=0, shrinkB=0, connectionstyle=f"arc3,rad={rad}", zorder=9,
            )
            ax.add_patch(arrow)

        # ---- nodes: tag + role + lag + evidence + status all inside the box
        for n, (x, y) in pos.items():
            is_target = n == target
            role = role_text(n)
            if is_target:
                fc, ec = "#F7E8E8", "#B54A4A"
            elif roles.get(n) == "downstream":
                fc, ec = "#EEF1F5", "#6B7280"
            elif roles.get(n) == "control_mv":
                fc, ec = "#F3ECFA", "#8E6BBE"
            else:
                fc, ec = "#E8F0F8", "#2E6DA4"
            w, h = node_w, node_h
            ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h,
                                        boxstyle="round,pad=0.006,rounding_size=0.010",
                                        fc=fc, ec=ec, lw=1.6 if is_target else 1.2, zorder=8))
            ax.text(x, y + h * 0.32, short(n), ha="center", va="center",
                    fontsize=node_font + (0.8 if is_target else 0), fontweight="bold",
                    color="#1F2937", zorder=9)
            detail = []
            if is_target:
                detail = ["目标"]
            else:
                line1, line2 = [], []
                if role:
                    line1.append(role)
                r = node_info.get(n)
                if r is not None:
                    lag = _edge_lag(r)
                    if lag and lag != "滞后?":
                        line1.append(lag)
                    imp = _edge_imp(r)
                    if imp:
                        line2.append(imp)
                    status = str(r.get("review_status", "")).strip()
                    if status in {"待评审", "已确认", "观察", "专家覆盖"}:
                        line2.append(status)
                    if bool(r.get("boundary_flag")):
                        line2.append("⚠边界")
                if compact:
                    if line1:
                        detail.append(" · ".join(line1))
                    if line2:
                        detail.append(" · ".join(line2))
                else:
                    detail = line1 + line2
            if detail:
                ax.text(x, y - h * 0.10, "\n".join(detail), ha="center", va="center",
                        fontsize=detail_font, color=ec, zorder=9, linespacing=1.12)

        # ---- title / legend / footnote
        ax.set_title(title or f"{target} 因果图", fontsize=14.5, loc="left", fontweight="bold", pad=28)
        ax.text(0.0, 1.012, "节点框内=变量 / 角色 / 滞后 / 证据 / 状态；线宽 ∝ 重要性；长滞后离目标更远",
                transform=ax.transAxes, fontsize=8.2, color="#6B7280", va="bottom")
        handles = [
            Line2D([0], [0], color=colors["process"], lw=2.2, label="工艺/因果边"),
            Line2D([0], [0], color=colors["downstream"], lw=2.2, ls=(0, (4, 2)), label="下游（预测特征）"),
            Line2D([0], [0], color=colors["control"], lw=2.2, ls=(0, (4, 2)), label="控制边"),
            Line2D([0], [0], color="#D98E2B", lw=1.8, ls=(0, (4, 2)), label="待评审/观察"),
        ]
        ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.0, -0.01),
                  fontsize=7.8, frameon=False, ncol=4)
        ax.text(0.0, -0.05, "线宽=重要性；虚线=未确认；节点框内为滞后/证据/状态；"
                           "下游边不作为因果父节点。",
                transform=ax.transAxes, fontsize=7.6, color="#6B7280", va="top")

        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out, dpi=210, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        return out
    except Exception as e:
        global LAST_DRAW_ERROR
        LAST_DRAW_ERROR = f"{type(e).__name__}: {e}"
        return None


def _node_importance(edges: pd.DataFrame, node: str) -> float:
    sub = edges[(edges["src"] == node) | (edges["dst"] == node)]
    if len(sub) == 0:
        return 0.0
    vals = []
    for _, r in sub.iterrows():
        for k in ("importance", "linear_score", "neural_score", "v2_score"):
            v = r.get(k)
            if pd.notna(v):
                vals.append(float(v))
                break
    return max(vals) if vals else 0.0




