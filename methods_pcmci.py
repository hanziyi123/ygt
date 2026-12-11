# -*- coding: utf-8 -*-
"""PCMCI 证据适配器（tigramite），独立第三证据流。

输出与 engine.EVIDENCE_COLS 同构，供候选表并集使用：
  method="pcmci", score=|MCI 强度|, p_value, lag_point/low/high,
  stability=折间显著比例, conditioning_set="mci_parents"

设计：
  - 全量跑一次拿到显著边（p < alpha_mci）；
  - 3 折各跑一次，统计显著折比例作为稳定性（与线性法口径一致）；
  - 只保留滞后 tau>=1 的边（同期边留给 PCMCI+ / 预测特征，不进因果父节点）。
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

import numpy as np
import pandas as pd

from engine import EVIDENCE_COLS, PreparedData, config_hash, code_hash, now_iso, safe_float


def _make_test(ci_test: str):
    if ci_test == "gpdc":
        from tigramite.independence_tests.gpdc import GPDC
        return GPDC()
    from tigramite.independence_tests.parcorr import ParCorr
    return ParCorr()


def _run_pcmci(X: np.ndarray, var_names: list[str], tau_max: int,
               alpha_pc: float, alpha_mci: float, ci_test: str,
               max_conds_dim: int = 3, max_conds_py: int = 2, max_conds_px: int = 2):
    from tigramite import data_processing as pp
    from tigramite.pcmci import PCMCI

    dataframe = pp.DataFrame(X, var_names=var_names)
    pcmci = PCMCI(dataframe=dataframe, cond_ind_test=_make_test(ci_test), verbosity=0)
    res = pcmci.run_pcmci(tau_min=0, tau_max=int(tau_max),
                          pc_alpha=float(alpha_pc), alpha_level=float(alpha_mci),
                          max_conds_dim=int(max_conds_dim),
                          max_conds_py=int(max_conds_py),
                          max_conds_px=int(max_conds_px))
    return res["p_matrix"], res["val_matrix"]


def pcmci_evidence(
    prep: PreparedData,
    max_lag: int = 12,
    folds: int = 3,
    alpha_pc: float = 0.05,
    alpha_mci: float = 0.01,
    ci_test: str = "parcorr",
    max_conds_dim: int = 3,
    max_conds_py: int = 2,
    max_conds_px: int = 2,
    max_points: int = 20000,
    progress: Callable[[str], None] | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    say = progress or (lambda _: None)
    X = prep.matrix()
    n0, p = X.shape
    tau_max = max(1, min(int(max_lag), n0 // 20))
    stride = max(1, int(np.ceil(n0 / max(1, max_points))))
    X = X[::stride]
    n = len(X)
    say(f"PCMCI（{ci_test}）：{p} 变量，{n} 点（原 {n0}，步长 {stride}），tau_max={tau_max}，"
        f"条件集上限 {max_conds_dim}/{max_conds_py}，折数 {folds}")

    t0 = time.time()
    pmat, vmat = _run_pcmci(X, list(prep.columns), tau_max, alpha_pc, alpha_mci, ci_test,
                            max_conds_dim, max_conds_py, max_conds_px)
    say(f"  全量完成：{time.time()-t0:.1f}s")

    # 折稳定性：连续时间块
    fold_p: list[np.ndarray] = []
    edges = np.linspace(0, n, max(2, int(folds)) + 1).astype(int)
    for f in range(len(edges) - 1):
        seg = X[edges[f]:edges[f + 1]]
        if len(seg) < 60:
            continue
        try:
            pf, _ = _run_pcmci(seg, list(prep.columns), tau_max, alpha_pc, alpha_mci, ci_test,
                               max_conds_dim, max_conds_py, max_conds_px)
            fold_p.append(pf)
        except Exception as exc:
            say(f"  折 {f+1} 失败：{type(exc).__name__}: {exc}")
    say(f"  折稳定性完成：{len(fold_p)} 折，累计 {time.time()-t0:.1f}s")

    freq = int(prep.freq_min)
    rows = []
    created = now_iso()
    chash = config_hash({"method": "pcmci", "tau_max": tau_max, "folds": folds,
                         "alpha_pc": alpha_pc, "alpha_mci": alpha_mci, "ci": ci_test,
                         "max_conds_dim": max_conds_dim, "max_conds_py": max_conds_py,
                         "max_conds_px": max_conds_px, "max_points": max_points})
    for j in range(p):            # dst
        for i in range(p):        # src
            if i == j:
                continue
            for tau in range(1, tau_max + 1):
                pval = float(pmat[i, j, tau])
                if not np.isfinite(pval) or pval >= alpha_mci:
                    continue
                val = float(vmat[i, j, tau])
                if not np.isfinite(val) or abs(val) < 1e-12:
                    continue
                stab = (float(np.mean([pf[i, j, tau] < alpha_mci for pf in fold_p]))
                        if fold_p else np.nan)
                rows.append({
                    "evidence_id": f"EV-P-{len(rows)+1:04d}",
                    "method": "pcmci",
                    "src": prep.columns[i],
                    "dst": prep.columns[j],
                    "edge_type": "process",
                    "score": abs(val),
                    "score_type": "mci_strength",
                    "p_value": pval,
                    "stability": stab,
                    "lag_point": float(tau * freq),
                    "lag_low": float(max(1, tau - 1) * freq),
                    "lag_high": float(min(tau_max, tau + 1) * freq),
                    "lag_unit": "min",
                    "boundary_flag": bool(tau in (1, tau_max)),
                    "n_samples": int(n),
                    "n_folds": int(len(fold_p)),
                    "seed_mean": np.nan,
                    "seed_std": np.nan,
                    "conditioning_set": "mci_parents",
                    "data_hash": prep.data_hash,
                    "config_hash": chash,
                    "code_hash": code_hash(),
                    "created_at": created,
                    "detail": json.dumps({"ci_test": ci_test, "tau_max": tau_max,
                                          "alpha_pc": alpha_pc, "alpha_mci": alpha_mci,
                                          "signed_mci": round(val, 6)},
                                         ensure_ascii=False),
                })
    df = pd.DataFrame(rows, columns=EVIDENCE_COLS)
    metrics = {"n_edges": len(df), "tau_max": tau_max, "ci_test": ci_test,
               "elapsed_sec": round(time.time() - t0, 1), "n_folds": len(fold_p)}
    return df, metrics
