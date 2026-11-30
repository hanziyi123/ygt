# -*- coding: utf-8 -*-
"""TimesFM input builder for the causalflow console.

Usage:
    python adapters/timesfm_adapter.py \
        --model-ready <run>/model_ready.json \
        --data <raw.csv> \
        --context-minutes 8192 --horizon-minutes 10 \
        --max-windows 3 --save-npz timesfm_inputs.npz

It does not call TimesFM. It produces:
    context_target      (N, L)
    context_covariates  (N, L, C)
    future_target       (N, H)
plus a meta JSON with tag order, freq, lag steps and graph_version.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

try:
    from .common import iter_windows, load_model_ready, prepare_frame, read_table, stack_windows, steps_for
except ImportError:
    from common import iter_windows, load_model_ready, prepare_frame, read_table, stack_windows, steps_for


def build_inputs(
    model_ready_path: str | Path,
    data_path: str | Path,
    context_minutes: float = 512,
    horizon_minutes: float = 10,
    stride: int | None = None,
    max_windows: int | None = None,
    time_col: str | None = None,
) -> dict[str, Any]:
    cfg = load_model_ready(model_ready_path)
    raw = read_table(data_path, time_col=time_col)
    frame = prepare_frame(raw, cfg, time_col=time_col, resample=True)
    context_steps, horizon_steps = steps_for(cfg, context_minutes, horizon_minutes)
    windows = list(iter_windows(frame, cfg, context_steps, horizon_steps, stride, max_windows))
    arrays = stack_windows(windows)
    meta = {
        "target": cfg["target"],
        "channels": cfg["channels"],
        "covariate_tags": [c["tag"] for c in cfg["covariates"]],
        "context_steps": context_steps,
        "horizon_steps": horizon_steps,
        "context_minutes": context_minutes,
        "horizon_minutes": horizon_minutes,
        "freq_min": cfg["freq_min"],
        "graph_version": cfg.get("graph_version"),
        "data_hash": cfg.get("data_hash"),
        "n_windows": len(windows),
        "first_context_start": str(windows[0]["context_index"][0]) if windows else None,
        "last_future_end": str(windows[-1]["future_index"][-1]) if windows else None,
    }
    return {"arrays": arrays, "meta": meta, "windows": windows, "frame": frame}


def save_npz(result: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, **result["arrays"])
    out.with_suffix(".meta.json").write_text(
        json.dumps(result["meta"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-ready", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--context-minutes", type=float, default=512)
    ap.add_argument("--horizon-minutes", type=float, default=10)
    ap.add_argument("--stride", type=int, default=None)
    ap.add_argument("--max-windows", type=int, default=3)
    ap.add_argument("--time-col", default=None)
    ap.add_argument("--save-npz", default=None)
    args = ap.parse_args()

    result = build_inputs(
        args.model_ready, args.data,
        context_minutes=args.context_minutes,
        horizon_minutes=args.horizon_minutes,
        stride=args.stride,
        max_windows=args.max_windows,
        time_col=args.time_col,
    )
    a = result["arrays"]
    print(json.dumps(result["meta"], ensure_ascii=False, indent=2))
    print("shapes:", {k: v.shape for k, v in a.items()})
    if args.save_npz:
        print("saved:", save_npz(result, args.save_npz))


if __name__ == "__main__":
    main()

