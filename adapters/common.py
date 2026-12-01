# -*- coding: utf-8 -*-
"""Shared data adapter for model_ready.json consumers.

This module does NOT run TimesFM/Chronos.  It turns the console's
model_ready.json + a raw table into the arrays/DataFrames those models expect.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pandas as pd


def load_model_ready(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    for key in ("target", "channels", "covariates", "freq_min"):
        if key not in data:
            raise ValueError(f"model_ready.json 缺少字段：{key}")
    if data["target"] not in data["channels"]:
        raise ValueError(f"target {data['target']!r} 不在 channels 中")
    tags = [c["tag"] for c in data["covariates"]]
    if len(tags) != len(set(tags)):
        raise ValueError("covariates 中存在重复 tag")
    return data


def _normalize_time_index(df: pd.DataFrame) -> pd.DataFrame:
    time_names = {"时间", "time", "timestamp", "datetime", "date", "日期"}
    idx_name = str(df.index.name).strip() if df.index.name is not None else ""
    if isinstance(df.index, pd.DatetimeIndex) or idx_name.lower() in time_names:
        df = df.reset_index()
        if df.columns[0] == "index":
            df = df.rename(columns={"index": idx_name or "时间"})
    return df


def read_table(path: str | Path, time_col: str | None = None) -> pd.DataFrame:
    p = Path(path)
    low = p.name.lower()
    if low.endswith(".parquet"):
        df = _normalize_time_index(pd.read_parquet(p))
    elif low.endswith(".xlsx") or low.endswith(".xls"):
        df = _normalize_time_index(pd.read_excel(p))
    else:
        last = None
        df = None
        for enc in ("utf-8-sig", "gbk", "gb18030", "utf-8"):
            try:
                df = _normalize_time_index(pd.read_csv(p, encoding=enc))
                break
            except Exception as e:  # noqa: BLE001
                last = e
        if df is None:
            raise last  # type: ignore[misc]
    if time_col and time_col in df.columns:
        return df
    for c in df.columns:
        s = str(c).strip().lower()
        if s in {"时间", "time", "timestamp", "datetime", "date", "日期"}:
            return df
    if pd.api.types.is_datetime64_any_dtype(df.iloc[:, 0]):
        return df
    raise ValueError("找不到时间列，请用 time_col 指定")


def prepare_frame(
    raw: pd.DataFrame,
    cfg: dict[str, Any],
    time_col: str | None = None,
    resample: bool = True,
) -> pd.DataFrame:
    """Select target + covariates, parse time, resample to cfg['freq_min']."""
    target = cfg["target"]
    cov_tags = [c["tag"] for c in cfg["covariates"]]
    missing = [c for c in [target] + cov_tags if c not in raw.columns]
    if missing:
        raise ValueError(f"数据缺列：{missing}")

    tc = time_col
    if tc is None:
        for c in raw.columns:
            if str(c).strip().lower() in {"时间", "time", "timestamp", "datetime", "date", "日期"}:
                tc = c
                break
    if tc is None:
        tc = raw.columns[0]
    df = raw[[tc] + [target] + cov_tags].copy()
    df[tc] = pd.to_datetime(df[tc], errors="coerce")
    df = df.dropna(subset=[tc]).sort_values(tc).set_index(tc)
    df = df.apply(pd.to_numeric, errors="coerce")
    if resample:
        freq = max(1, int(cfg["freq_min"]))
        if freq > 1:
            df = df.resample(f"{freq}min").mean()
    df = df.ffill(limit=3).dropna()
    if len(df) == 0:
        raise ValueError("清洗后没有有效样本")
    return df


def steps_for(cfg: dict[str, Any], context_minutes: float, horizon_minutes: float) -> tuple[int, int]:
    freq = max(1, int(cfg["freq_min"]))
    context_steps = max(1, int(round(context_minutes / freq)))
    horizon_steps = max(1, int(round(horizon_minutes / freq)))
    return context_steps, horizon_steps


def iter_windows(
    frame: pd.DataFrame,
    cfg: dict[str, Any],
    context_steps: int,
    horizon_steps: int,
    stride: int | None = None,
    max_windows: int | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield (context target, context covariates, future target, timestamps)."""
    target = cfg["target"]
    cov_tags = [c["tag"] for c in cfg["covariates"]]
    stride = int(stride or horizon_steps)
    y_all = frame[target].to_numpy(dtype=float)
    x_all = frame[cov_tags].to_numpy(dtype=float) if cov_tags else np.empty((len(frame), 0))
    times = frame.index
    n = len(frame)
    produced = 0
    for end in range(context_steps, n - horizon_steps + 1, max(1, stride)):
        ctx_slice = slice(end - context_steps, end)
        fut_slice = slice(end, end + horizon_steps)
        yield {
            "context_target": y_all[ctx_slice],
            "context_covariates": x_all[ctx_slice],
            "future_target": y_all[fut_slice],
            "context_index": times[ctx_slice],
            "future_index": times[fut_slice],
            "end_index": end,
        }
        produced += 1
        if max_windows and produced >= max_windows:
            break


def stack_windows(windows: list[dict[str, Any]]) -> dict[str, np.ndarray]:
    if not windows:
        raise ValueError("没有可用窗口，检查 context/horizon 与数据长度")
    return {
        "context_target": np.stack([w["context_target"] for w in windows]),
        "context_covariates": np.stack([w["context_covariates"] for w in windows]),
        "future_target": np.stack([w["future_target"] for w in windows]),
    }
