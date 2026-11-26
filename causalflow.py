# -*- coding: utf-8 -*-
"""causalflow MVP: config-driven causal graph review and export pipeline."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "configs" / "lic1019b_v2.yaml"
OUTPUT_DIR = ROOT / "outputs"
REVIEW_DIR = ROOT / "review"

DISPLAY_TO_TAG = {
    "FIC1003": "2203_FIC_1003.PV",
    "FT1004A": "2203_FT_1004A.PV",
    "FT1005A": "2203_FT_1005A.PV",
    "FIC1009": "2203_FIC_1009.PV",
    "TIC1025": "2203_TIC_1025.PV",
    "TIC1285": "2203_TIC_1285.PV",
    "FT1040": "2203_FT_1040.PV",
    "PIC1028A": "2203_PIC_1028A.PV",
    "LIC1019B": "2203_LIC_1019B.PV",
    "PIC1023": "2203_PIC_1023.PV",
    "FT1037": "2203_FT_1037.PV",
}

REVIEW_COLS = [
    "review_status",
    "reviewer",
    "review_time",
    "review_lag_min",
    "review_lag_max",
    "review_comment",
]


def load_config() -> dict[str, Any]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def node_map(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["tag"]: n for n in config["nodes"]}


def normalize_edges(config: dict[str, Any]) -> pd.DataFrame:
    src_csv = ROOT / config["data"]["source_edges"]
    raw = pd.read_csv(src_csv, encoding="utf-8")
    nm = node_map(config)

    rows: list[dict[str, Any]] = []
    for i, r in raw.iterrows():
        src = DISPLAY_TO_TAG.get(str(r["源"]), str(r["源"]))
        dst = DISPLAY_TO_TAG.get(str(r["目标"]), str(r["目标"]))
        if src not in nm or dst not in nm:
            continue

        lag = pd.to_numeric(r.get("滞后_min"), errors="coerce")
        score = pd.to_numeric(r.get("条件ΔR²"), errors="coerce")
        relationship = str(r.get("关系", ""))
        status = "confirmed" if relationship in {"直接", "直接（较弱）", "下游", "弱/间接"} else "needs_more_data"

        if relationship == "下游":
            status = "downstream_edge"
        elif "P&ID" in str(r.get("依据", "")) or "DCS" in str(r.get("依据", "")):
            status = "needs_more_data"

        edge_type = "process"
        if relationship == "下游":
            edge_type = "downstream"
        elif src == config["run"]["target"]["tag"]:
            edge_type = "control_or_downstream"

        rows.append(
            {
                "edge_id": f"E{i+1:03d}",
                "src_tag": src,
                "dst_tag": dst,
                "src_name": nm[src]["name"],
                "dst_name": nm[dst]["name"],
                "edge_type": edge_type,
                "relationship": relationship,
                "lag_min": lag,
                "lag_max": lag,
                "lag_source": str(r.get("依据", "")),
                "score": score,
                "score_type": "linear_delta_r2",
                "evidence": str(r.get("说明", "")),
                "process_status": relationship,
                "review_status": status,
                "reviewer": "",
                "review_time": "",
                "review_lag_min": pd.NA,
                "review_lag_max": pd.NA,
                "review_comment": "",
            }
        )

    # Add documented missing control edge, but keep it outside parent graph.
    control_edges = config["process_rules"].get("control_edges", [])
    for i, pair in enumerate(control_edges, start=len(rows) + 1):
        src, dst = pair
        if src in nm and dst in nm:
            rows.append(
                {
                    "edge_id": f"E{i:03d}",
                    "src_tag": src,
                    "dst_tag": dst,
                    "src_name": nm[src]["name"],
                    "dst_name": nm[dst]["name"],
                    "edge_type": "control",
                    "relationship": "控制边",
                    "lag_min": pd.NA,
                    "lag_max": pd.NA,
                    "lag_source": "DCS/POU",
                    "score": pd.NA,
                    "score_type": "not_estimated",
                    "evidence": "PID输出/高选/分程/手操器控制链，不作工艺因果边",
                    "process_status": "控制边",
                    "review_status": "control_edge",
                    "reviewer": "",
                    "review_time": "",
                    "review_lag_min": pd.NA,
                    "review_lag_max": pd.NA,
                    "review_comment": "",
                }
            )

    return pd.DataFrame(rows)


def ensure_dirs() -> None:
    OUTPUT_DIR.mkdir(exist_ok=True, parents=True)
    REVIEW_DIR.mkdir(exist_ok=True, parents=True)


def cmd_init(config: dict[str, Any]) -> None:
    ensure_dirs()
    edges = normalize_edges(config)
    edges.to_csv(OUTPUT_DIR / "candidate_edges.csv", index=False, encoding="utf-8-sig")
    write_quality_report(config, edges)
    print(f"initialized: {len(edges)} candidate edges")
    print(f"output: {OUTPUT_DIR / 'candidate_edges.csv'}")


def write_quality_report(config: dict[str, Any], edges: pd.DataFrame) -> None:
    nm = node_map(config)
    target = config["run"]["target"]["tag"]
    lines = [
        "# LIC1019B 因果图流程化数据与口径报告",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 图版本：{config['run']['id']} {config['run']['version']}",
        f"- 目标变量：{target} / {nm[target]['name']}",
        f"- 候选边数：{len(edges)}",
        "",
        "## 当前证据口径",
        "",
        "- 统计证据来自 v2 分析：5 min 重采样 + 10 h 高通数据。",
        "- 滞后列区分：边表中的滞后为 v2 给定滞后，不混用 1 min 相位法数值。",
        "- 本 MVP 不重新计算 Granger，先固定已有 v2 证据，验证流程和评审格式。",
        "",
        "## 工艺角色",
        "",
        "| 位号 | 名称 | 角色 | 单位 |",
        "|---|---|---|---|",
    ]
    for n in config["nodes"]:
        lines.append(f"| {n['tag']} | {n['name']} | {n['role']} | {n['unit']} |")

    lines += [
        "",
        "## 必须标注的缺失变量",
        "",
        "- `LV1019A/B` 真实阀位 / OP：当前 1 min 主数据中无有效观测。",
        "- `E-110 出口温度`：未采集，但位于 TIC1285→LIC1019B 的关键路径。",
        "- `V-106 温度`：未采集，影响气液平衡。",
        "- 这些变量会写入最终 `causal_graph.json` 的 `missing_nodes`，用于解释模型上限。",
        "",
        "## 评审规则",
        "",
        "- 工艺人员只修改 `review_*` 列，不修改统计分数列。",
        "- `rejected` 必须填写 `review_comment`。",
        "- 滞后建议填写区间，而不是单点值。",
        "- 下游边和控制边不进入时序模型父节点清单。",
    ]
    path = OUTPUT_DIR / "data_quality_report.md"
    path.write_text("\n".join(lines), encoding="utf-8")


def cmd_export_review(config: dict[str, Any]) -> None:
    ensure_dirs()
    candidate = OUTPUT_DIR / "candidate_edges.csv"
    if not candidate.exists():
        cmd_init(config)
    edges = pd.read_csv(candidate, encoding="utf-8-sig")
    out = REVIEW_DIR / "edges_for_review.xlsx"
    edges.to_excel(out, index=False, sheet_name="edges_review")
    print(f"review template: {out}")


def cmd_apply_review(config: dict[str, Any]) -> None:
    candidate = OUTPUT_DIR / "candidate_edges.csv"
    review_path = REVIEW_DIR / "edges_for_review.xlsx"
    if not candidate.exists():
        cmd_init(config)
    if not review_path.exists():
        cmd_export_review(config)

    edges = pd.read_csv(candidate, encoding="utf-8-sig")
    review = pd.read_excel(review_path, sheet_name="edges_review")
    required = {"edge_id", *REVIEW_COLS}
    missing = required - set(review.columns)
    if missing:
        raise ValueError(f"review file missing columns: {sorted(missing)}")

    review = review[["edge_id", *REVIEW_COLS]].copy()
    for col in ["review_lag_min", "review_lag_max"]:
        review[col] = pd.to_numeric(review[col], errors="coerce")
    merged = edges.merge(review, on="edge_id", how="left", suffixes=("", "_new"))
    for col in REVIEW_COLS:
        new_col = f"{col}_new"
        if new_col in merged.columns:
            merged[col] = merged[new_col].combine_first(merged[col])
            merged.drop(columns=[new_col], inplace=True)

    # Basic review validation.
    statuses = set(config["review"]["statuses"])
    invalid = merged[~merged["review_status"].isin(statuses)]
    if len(invalid):
        raise ValueError(f"invalid review_status: {invalid[['edge_id','review_status']].to_dict('records')}")

    rejects_without_comment = merged[(merged["review_status"] == "rejected") & (merged["review_comment"].fillna("").str.strip() == "")]
    if config["review"]["require_comment_on_reject"] and len(rejects_without_comment):
        raise ValueError(f"rejected edge requires comment: {rejects_without_comment['edge_id'].tolist()}")

    merged.to_csv(OUTPUT_DIR / "reviewed_edges.csv", index=False, encoding="utf-8-sig")
    print(f"review applied: {len(merged)} edges")


def cmd_build(config: dict[str, Any]) -> None:
    reviewed = OUTPUT_DIR / "reviewed_edges.csv"
    if not reviewed.exists():
        raise FileNotFoundError("reviewed_edges.csv not found. Run apply-review first.")

    edges = pd.read_csv(reviewed, encoding="utf-8-sig")
    nm = node_map(config)
    target = config["run"]["target"]["tag"]

    # Graph validation.
    active = edges[edges["review_status"].isin(["confirmed", "expert_override"])].copy()
    graph_edges = active[~active["edge_type"].isin(["downstream", "control", "control_or_downstream"])].copy()
    check_dag(graph_edges)
    check_forbidden(config, graph_edges)

    # Use reviewer lag when available.
    def lag_range(row: pd.Series) -> tuple[float | None, float | None]:
        lo = row["review_lag_min"] if pd.notna(row["review_lag_min"]) else row["lag_min"]
        hi = row["review_lag_max"] if pd.notna(row["review_lag_max"]) else row["lag_max"]
        return (None if pd.isna(lo) else float(lo), None if pd.isna(hi) else float(hi))

    exported_edges: list[dict[str, Any]] = []
    for _, row in edges.iterrows():
        if row["review_status"] not in {"confirmed", "expert_override", "control_edge", "downstream_edge", "observe"}:
            continue
        lo, hi = lag_range(row)
        exported_edges.append(
            {
                "edge_id": row["edge_id"],
                "src": row["src_tag"],
                "dst": row["dst_tag"],
                "type": row["edge_type"],
                "status": row["review_status"],
                "lag_min": lo,
                "lag_max": hi,
                "lag_source": row["lag_source"],
                "importance": None if pd.isna(row["score"]) else float(row["score"]),
                "importance_source": row["score_type"],
                "reviewer": row.get("reviewer", ""),
                "review_time": row.get("review_time", ""),
                "comment": row.get("review_comment", ""),
                "evidence": row.get("evidence", ""),
            }
        )

    graph = {
        "graph_id": config["run"]["id"],
        "version": config["run"]["version"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "target": target,
        "nodes": config["nodes"],
        "edges": exported_edges,
        "missing_nodes": [
            {"tag": "2203_LV_1019A/B", "name": "LIC1019B真实阀位", "reason": "主数据中无有效观测"},
            {"tag": "E110_OUTLET_TEMP", "name": "E-110出口温度", "reason": "未采集"},
            {"tag": "V106_TEMP", "name": "V-106温度", "reason": "未采集"},
        ],
        "notes": [
            "本图由 causalflow MVP 生成。",
            "统计证据来自既有 v2 分析，不在本步骤重新计算。",
            "confirmed/expert_override 才作为时序模型父节点依据。",
        ],
    }

    out_graph = ROOT / config["export"]["graph_json"]
    out_graph.parent.mkdir(exist_ok=True, parents=True)
    out_graph.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")

    # Parent export.
    parent_edges = active[active["dst_tag"] == target].copy()
    parent_edges = parent_edges[~parent_edges["edge_type"].isin(["downstream", "control", "control_or_downstream"])]
    parent_edges["weight"] = parent_edges["score"].fillna(0)
    parent_rows = []
    for _, row in parent_edges.iterrows():
        lo, hi = lag_range(row)
        parent_rows.append(
            {
                "parent_tag": row["src_tag"],
                "parent_name": row["src_name"],
                "role": nm[row["src_tag"]]["role"],
                "weight": None if pd.isna(row["score"]) else float(row["score"]),
                "lag_min": lo,
                "lag_max": hi,
                "status": row["review_status"],
                "comment": row.get("review_comment", ""),
            }
        )
    parents = pd.DataFrame(parent_rows)
    parents.to_csv(ROOT / config["export"]["parents_csv"], index=False, encoding="utf-8-sig")

    edges_out = edges[["edge_id", "src_tag", "dst_tag", "src_name", "dst_name", "edge_type", "relationship", "lag_min", "lag_max", "score", "score_type", "review_status", "reviewer", "review_time", "review_lag_min", "review_lag_max", "review_comment"]]
    edges_out.to_csv(ROOT / config["export"]["edges_csv"], index=False, encoding="utf-8-sig")

    print(f"built graph: {out_graph}")
    print(f"confirmed parents: {len(parents)}")


def check_dag(edges: pd.DataFrame) -> None:
    graph: dict[str, list[str]] = {}
    for _, row in edges.iterrows():
        graph.setdefault(row["src_tag"], []).append(row["dst_tag"])
    visited: set[str] = set()
    stack: set[str] = set()

    def visit(node: str) -> None:
        if node in stack:
            raise ValueError(f"cycle detected at {node}")
        if node in visited:
            return
        stack.add(node)
        for nxt in graph.get(node, []):
            visit(nxt)
        stack.remove(node)
        visited.add(node)

    for node in list(graph):
        visit(node)


def check_forbidden(config: dict[str, Any], edges: pd.DataFrame) -> None:
    forbidden = {tuple(pair) for pair in config["process_rules"].get("forbidden_edges", [])}
    bad = []
    for _, row in edges.iterrows():
        if (row["src_tag"], row["dst_tag"]) in forbidden:
            bad.append(row["edge_id"])
    if bad:
        raise ValueError(f"forbidden edges present: {bad}")


def cmd_compare(config: dict[str, Any]) -> None:
    candidate = pd.read_csv(OUTPUT_DIR / "candidate_edges.csv", encoding="utf-8-sig")
    reviewed_path = OUTPUT_DIR / "reviewed_edges.csv"
    if reviewed_path.exists():
        reviewed = pd.read_csv(reviewed_path, encoding="utf-8-sig")
    else:
        reviewed = candidate.copy()

    old = candidate.set_index("edge_id")["review_status"].to_dict()
    new = reviewed.set_index("edge_id")["review_status"].to_dict()
    changed = []
    for edge_id, status in new.items():
        if edge_id in old and old[edge_id] != status:
            changed.append({"edge_id": edge_id, "from": old[edge_id], "to": status})
    pd.DataFrame(changed).to_csv(OUTPUT_DIR / "review_diff.csv", index=False, encoding="utf-8-sig")
    print(f"changed review decisions: {len(changed)}")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    sub.add_parser("export-review")
    sub.add_parser("apply-review")
    sub.add_parser("build")
    sub.add_parser("compare")
    args = parser.parse_args()
    config = load_config()
    if args.command == "init":
        cmd_init(config)
    elif args.command == "export-review":
        cmd_export_review(config)
    elif args.command == "apply-review":
        cmd_apply_review(config)
    elif args.command == "build":
        cmd_build(config)
    elif args.command == "compare":
        cmd_compare(config)


if __name__ == "__main__":
    main()
