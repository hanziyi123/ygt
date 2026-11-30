# -*- coding: utf-8 -*-
"""Chronos input builder for the causalflow console.

Usage:
    python adapters/chronos_adapter.py \
        --model-ready <run>/model_ready.json \
        --data <raw.csv> \
        --context-minutes 128 --horizon-minutes 64 \
        --max-windows 3 --save-dir chronos_inputs

It does not call Chronos/LoRA. It produces:
    context_wide.csv     index=time, columns=target + covariates
    context_long.csv     id, timestamp, target
    meta.json            order, freq, prediction_length, graph_version
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd

try:
    from .common import iter_windows, load_model_ready, prepare_frame, read_table, steps_for
except ImportError:
    from common import iter_windows, load_model_ready, prepare_frame, read_table, steps_for


def build_inputs(
    model_ready_path: str | Path,
    data_path: str | Path,
    context_minutes: float = 128,
    horizon_minutes: float = 64,
    stride: int | None = None,
    max_windows: int | None = None,
    time_col: str | None = None,
) -> dict[str, Any]:
    cfg = load_model_ready(model_ready_path)
    raw = read_table(data_path, time_col=time_col)
    frame = prepare_frame(raw, cfg, time_col=time_col, resample=True)
    context_steps, horizon_steps = steps_for(cfg, context_minutes, horizon_minutes)
    windows = list(iter_windows(frame, cfg, context_steps, horizon_steps, stride, max_windows))
    if not windows:
        raise ValueError("没有可用窗口，检查 context/horizon 与数据长度")

    cov_tags = [c["tag"] for c in cfg["covariates"]]
    target = cfg["target"]

    # Chronos-2 accepts wide DataFrames; also provide long target format.
    samples = []
    for w in windows:
        wide = pd.DataFrame(
            w["context_covariates"], index=w["context_index"], columns=cov_tags
        )
        wide.insert(0, target, w["context_target"])
        long = pd.DataFrame({
            "id": target,
            "timestamp": w["context_index"],
            "target": w["context_target"],
        })
        samples.append({
            "context_wide": wide.reset_index().rename(columns={"index": "timestamp"}),
            "context_long": long,
            "future_target": w["future_target"],
            "future_index": w["future_index"],
        })

    meta = {
        "target": target,
        "covariate_tags": cov_tags,
        "context_steps": context_steps,
        "horizon_steps": horizon_steps,
        "prediction_length": horizon_steps,
        "context_minutes": context_minutes,
        "horizon_minutes": horizon_minutes,
        "freq_min": cfg["freq_min"],
        "graph_version": cfg.get("graph_version"),
        "data_hash": cfg.get("data_hash"),
        "n_windows": len(samples),
        "usage": "context_wide/context_long 为 past_only；future_target 仅用于评估，不能泄漏进输入。",
    }
    return {"samples": samples, "meta": meta, "frame": frame}


def save_inputs(result: dict[str, Any], out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    samples = result["samples"]
    first = samples[0]
    first["context_wide"].to_csv(out / "context_wide.csv", index=False, encoding="utf-8-sig")
    first["context_long"].to_csv(out / "context_long.csv", index=False, encoding="utf-8-sig")

    # All windows: one combined CSV each, with window_id, so n_windows is real.
    wide_all = []
    long_all = []
    for i, s in enumerate(samples):
        w = s["context_wide"].copy()
        w.insert(0, "window_id", i)
        wide_all.append(w)
        lg = s["context_long"].copy()
        lg.insert(0, "window_id", i)
        long_all.append(lg)
    pd.concat(wide_all, ignore_index=True).to_csv(
        out / "context_windows.csv", index=False, encoding="utf-8-sig")
    pd.concat(long_all, ignore_index=True).to_csv(
        out / "context_windows_long.csv", index=False, encoding="utf-8-sig")

    meta = dict(result["meta"])
    meta["saved_windows"] = len(samples)
    meta["files"] = {
        "context_wide.csv": "第一个窗口；兼容旧接口",
        "context_long.csv": "第一个窗口的长表",
        "context_windows.csv": "全部窗口，宽表，含 window_id",
        "context_windows_long.csv": "全部窗口，长表，含 window_id",
    }
    (out / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-ready", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--context-minutes", type=float, default=128)
    ap.add_argument("--horizon-minutes", type=float, default=64)
    ap.add_argument("--stride", type=int, default=None)
    ap.add_argument("--max-windows", type=int, default=3)
    ap.add_argument("--time-col", default=None)
    ap.add_argument("--save-dir", default=None)
    args = ap.parse_args()

    result = build_inputs(
        args.model_ready, args.data,
        context_minutes=args.context_minutes,
        horizon_minutes=args.horizon_minutes,
        stride=args.stride,
        max_windows=args.max_windows,
        time_col=args.time_col,
    )
    print(json.dumps(result["meta"], ensure_ascii=False, indent=2))
    print("first context shape:", result["samples"][0]["context_wide"].shape)
    if args.save_dir:
        print("saved:", save_inputs(result, args.save_dir))


if __name__ == "__main__":
    main()

