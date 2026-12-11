# -*- coding: utf-8 -*-
"""Clean, collision-free static PNG and offline interactive SVG graph renderers.

Kept separate from engine.py so UI visualization upgrades do not alter
engine_code_hash() or invalidate cached runs.
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import engine

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
except Exception:
    plt = None

try:
    import networkx as nx
except Exception:
    nx = None


EDGE_COLORS = {
    "process": "#2E6DA4",
    "downstream": "#2A9D8F",
    "control": "#8E6BBE",
}

EDGE_TYPE_CN = {
    "process": "工艺/因果边",
    "downstream": "下游（预测特征）",
    "control": "控制边",
}

ROLE_CN = {
    "target": "目标",
    "direct_parent": "直接父节点",
    "upstream": "上游",
    "downstream": "下游",
    "control_mv": "控制变量",
    "missing": "缺失",
}


def _disambiguated_labels(nodes: list[str]) -> dict[str, str]:
    """Use short tags unless two distinct full tags collide on the same short tag."""
    short_map = {n: engine._short_tag(n) for n in nodes}
    counts: dict[str, int] = {}
    for s in short_map.values():
        counts[s] = counts.get(s, 0) + 1
    out: dict[str, str] = {}
    for n, s in short_map.items():
        if counts.get(s, 0) > 1:
            out[n] = n if len(n) <= 22 else (n[:20] + "…")
        else:
            out[n] = s
    return out


def _resolve_overlaps(
    pos: dict[str, tuple[float, float]],
    target: str,
    node_w: float,
    node_h: float,
    pad_x: float = 0.032,
    pad_y: float = 0.028,
    iters: int = 180,
) -> dict[str, tuple[float, float]]:
    """Iteratively push overlapping node boxes apart while pinning target at center."""
    coords = {k: np.array([float(v[0]), float(v[1])], dtype=float) for k, v in pos.items()}
    names = list(coords.keys())
    min_dx = node_w + pad_x
    min_dy = node_h + pad_y

    for _ in range(iters):
        moved = False
        for i in range(len(names)):
            u = names[i]
            for j in range(i + 1, len(names)):
                v = names[j]
                diff = coords[v] - coords[u]
                ox = min_dx - abs(diff[0])
                oy = min_dy - abs(diff[1])
                if ox > 0 and oy > 0:
                    moved = True
                    # Push along the axis requiring less displacement (or radial if coincident)
                    if abs(diff[0]) < 1e-6 and abs(diff[1]) < 1e-6:
                        push = np.array([min_dx * 0.5, min_dy * 0.35])
                    elif ox / min_dx < oy / min_dy:
                        sign = 1.0 if diff[0] >= 0 else -1.0
                        push = np.array([sign * (ox * 0.55 + 1e-3), 0.0])
                    else:
                        sign = 1.0 if diff[1] >= 0 else -1.0
                        push = np.array([0.0, sign * (oy * 0.55 + 1e-3)])

                    if u == target:
                        coords[v] += push * 1.4
                    elif v == target:
                        coords[u] -= push * 1.4
                    else:
                        coords[u] -= push * 0.5
                        coords[v] += push * 0.5
        if not moved:
            break

    return {k: (float(v[0]), float(v[1])) for k, v in coords.items()}


def _compute_layout(
    edges: pd.DataFrame,
    target: str,
    roles: dict[str, str],
) -> tuple[dict[str, tuple[float, float]], float, float, bool, dict[str, Any]]:
    """Compute collision-free node positions and metadata."""
    g_nodes: list[str] = []
    seen = set()
    for _, r in edges.iterrows():
        for col in ("src", "dst"):
            n = str(r[col])
            if n not in seen:
                seen.add(n)
                g_nodes.append(n)
    if target not in seen:
        g_nodes.append(target)

    def info_for(n: str):
        sub = edges[(edges["src"] == n) & (edges["dst"] == target)]
        if len(sub):
            return sub.iloc[0]
        sub = edges[edges["src"] == n]
        if len(sub):
            return sub.iloc[0]
        sub = edges[edges["dst"] == n]
        return sub.iloc[0] if len(sub) else None

    node_info = {n: info_for(n) for n in g_nodes}
    process_edges = [
        (str(r["src"]), str(r["dst"]))
        for _, r in edges.iterrows()
        if r.get("edge_type") == "process"
    ]
    side_all = [n for n in g_nodes if roles.get(n) in {"downstream", "control_mv"}]
    is_star = (
        len(process_edges) > 0
        and all(dst == target for _, dst in process_edges)
        and len(g_nodes) <= 14
        and not side_all
    )

    pos: dict[str, tuple[float, float]] = {}
    if is_star:
        pos[target] = (0.50, 0.50)
        parents = [n for n in g_nodes if n != target]
        parents.sort(key=lambda n: -engine._node_importance(edges, n))
        lags: list[float] = []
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
        # Wider radius than engine.py to prevent adjacent or center collisions
        base_r = 0.39 if len(parents) <= 8 else 0.44
        angles = np.linspace(
            -math.pi / 2,
            -math.pi / 2 + 2 * math.pi,
            max(1, len(parents)),
            endpoint=False,
        )
        for n, theta, lag in zip(parents, angles, lags):
            radius = base_r + (0.16 * (lag - lo_l) / (hi_l - lo_l) if hi_l > lo_l else 0.04)
            pos[n] = (
                0.50 + radius * 1.15 * math.cos(theta),
                0.50 + radius * 0.85 * math.sin(theta),
            )
        node_w = 0.235
        node_h = 0.130
        pos = _resolve_overlaps(pos, target, node_w=node_w, node_h=node_h, pad_x=0.04, pad_y=0.035)
    else:
        rev: dict[str, list[str]] = {u: [] for u in g_nodes}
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

        max_rows = 7 if len(g_nodes) <= 28 else 9
        columns: list[list[str]] = []
        for d in sorted([d for d in groups if d > 0], reverse=True):
            nodes = sorted(groups[d], key=lambda n: -engine._node_importance(edges, n))
            for i in range(0, len(nodes), max_rows):
                columns.append(nodes[i:i + max_rows])
        columns.append([target])
        side_sorted = sorted(side_all, key=lambda n: -engine._node_importance(edges, n))
        for i in range(0, len(side_sorted), max_rows):
            columns.append(side_sorted[i:i + max_rows])
        assigned = {n for col in columns for n in col}
        leftovers = [n for n in g_nodes if n not in assigned]
        for i in range(0, len(leftovers), max_rows):
            columns.append(leftovers[i:i + max_rows])
        if not columns:
            columns = [[target]]

        ncols = len(columns)
        nrows = max(len(c) for c in columns)
        x0, x1 = 0.06, 0.94
        y0, y1 = 0.08, 0.92
        cell_w = (x1 - x0) / max(1, ncols)
        cell_h = (y1 - y0) / max(1, nrows - 1) if nrows > 1 else (y1 - y0)
        for ci, col in enumerate(columns):
            x = x0 + cell_w * (ci + 0.5)
            top = 0.5 + (len(col) - 1) * cell_h / 2
            for ri, n in enumerate(col):
                pos[n] = (x, top - ri * cell_h)
        node_w = min(0.23, cell_w * 0.84)
        node_h = min(0.115, cell_h * 0.68)
        pos = _resolve_overlaps(pos, target, node_w=node_w, node_h=node_h, pad_x=0.03, pad_y=0.025)

    return pos, node_w, node_h, is_star, node_info


def _filter_top_nodes(
    edges: pd.DataFrame,
    target: str,
    title: str | None,
    max_nodes: int | None,
) -> tuple[pd.DataFrame, str | None]:
    if max_nodes and edges is not None and len(edges):
        all_nodes = set(edges["src"]).union(set(edges["dst"]))
        if len(all_nodes) > max_nodes:
            keep = {target}
            ranked = sorted(all_nodes - keep, key=lambda n: -engine._node_importance(edges, n))
            keep.update(ranked[:max(0, max_nodes - 1)])
            edges = edges[edges["src"].isin(keep) & edges["dst"].isin(keep)].copy()
            title = f"{title or target}（仅显示重要节点 Top {max_nodes}）"
    return edges, title


def draw_graph_clean(
    edges: pd.DataFrame,
    target: str,
    out_path: str | Path,
    roles: dict[str, str] | None = None,
    title: str | None = None,
    max_nodes: int | None = 24,
) -> Path | None:
    """Draw a collision-free static PNG causal graph with a clean 2D legend."""
    if plt is None or edges is None or len(edges) == 0:
        return None
    try:
        roles = roles or {}
        edges, title = _filter_top_nodes(edges, target, title, max_nodes)
        pos, node_w, node_h, is_star, node_info = _compute_layout(edges, target, roles)
        if not pos:
            return None

        labels = _disambiguated_labels(list(pos.keys()))
        plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS"]
        plt.rcParams["axes.unicode_minus"] = False

        xs = [p[0] for p in pos.values()]
        ys = [p[1] for p in pos.values()]
        xmin = min(xs) - node_w * 0.72
        xmax = max(xs) + node_w * 0.72
        ymin = min(ys) - node_h * 0.90
        ymax = max(ys) + node_h * 0.90

        span_x = max(0.8, xmax - xmin)
        span_y = max(0.6, ymax - ymin)
        fig_w = max(11.5, min(16.0, span_x * 9.5))
        fig_h = max(7.2, min(11.0, span_y * 7.8))

        fig, ax = plt.subplots(figsize=(fig_w, fig_h))
        ax.set_xlim(xmin, xmax)
        ax.set_ylim(ymin, ymax)
        ax.axis("off")

        imps = []
        for _, r in edges.iterrows():
            v = r.get("importance")
            if pd.isna(v):
                v = r.get("linear_score")
            imps.append(float(v) if pd.notna(v) else 0.0)
        max_imp = max(imps) if imps else 1.0

        def border_point(src: np.ndarray, dst: np.ndarray, at_dst: bool) -> np.ndarray:
            d = dst - src
            if abs(d[0]) < 1e-9 and abs(d[1]) < 1e-9:
                return dst
            sx = (node_w / 2) / abs(d[0]) if abs(d[0]) > 1e-9 else float("inf")
            sy = (node_h / 2) / abs(d[1]) if abs(d[1]) > 1e-9 else float("inf")
            s = min(sx, sy)
            return dst - d * s if at_dst else src + d * s

        for idx, (_, r) in enumerate(edges.iterrows()):
            u, v = str(r["src"]), str(r["dst"])
            if u not in pos or v not in pos:
                continue
            kind = str(r.get("edge_type", "process"))
            status = str(r.get("review_status", "待评审"))
            color = EDGE_COLORS.get(kind, "#6B7280")
            pending = status in {"待评审", "观察"}
            imp = imps[idx] if idx < len(imps) else 0.0
            lw = 1.0 + 5.2 * max(0.0, imp / max_imp) ** 0.65 if max_imp > 0 else 1.4
            c1, c2 = np.array(pos[u]), np.array(pos[v])
            p1 = border_point(c1, c2, at_dst=False)
            p2 = border_point(c1, c2, at_dst=True)
            rad = 0.0 if is_star else (0.08 if abs(p1[0] - p2[0]) < 0.25 else 0.03)
            ax.add_patch(FancyArrowPatch(
                p1, p2,
                arrowstyle="-|>",
                mutation_scale=15,
                lw=lw,
                color=color,
                linestyle=(0, (4, 2)) if pending else "-",
                alpha=0.90,
                shrinkA=0,
                shrinkB=0,
                connectionstyle=f"arc3,rad={rad}",
                zorder=5,
            ))

        node_font = 8.8 if is_star else 8.0
        detail_font = 6.7 if is_star else 6.1

        for n, (x, y) in pos.items():
            is_target = n == target
            role = ROLE_CN.get(roles.get(n, ""), "") if not is_target else "目标"
            if is_target:
                fc, ec = "#FDECEC", "#C0392B"
            elif roles.get(n) == "downstream":
                fc, ec = "#EEF6F5", "#2A9D8F"
            elif roles.get(n) == "control_mv":
                fc, ec = "#F3ECFA", "#8E6BBE"
            else:
                fc, ec = "#EBF3FA", "#2E6DA4"

            ax.add_patch(FancyBboxPatch(
                (x - node_w / 2, y - node_h / 2),
                node_w,
                node_h,
                boxstyle="round,pad=0.005,rounding_size=0.012",
                fc=fc,
                ec=ec,
                lw=1.8 if is_target else 1.25,
                zorder=8,
            ))
            ax.text(
                x, y + node_h * 0.29, labels[n],
                ha="center", va="center",
                fontsize=node_font + (0.7 if is_target else 0.0),
                fontweight="bold", color="#111827", zorder=9,
            )

            detail: list[str] = []
            if is_target:
                detail = ["目标变量"]
            else:
                line1, line2 = [], []
                if role:
                    line1.append(role)
                r = node_info.get(n)
                if r is not None:
                    lag = engine._edge_lag(r)
                    if lag and lag != "滞后?":
                        line1.append(lag)
                    imp_s = engine._edge_imp(r)
                    if imp_s:
                        line2.append(imp_s)
                    status = str(r.get("review_status", "")).strip()
                    if status in {"待评审", "已确认", "观察", "专家覆盖"}:
                        line2.append(status)
                    if bool(r.get("boundary_flag")):
                        line2.append("⚠边界")
                if line1:
                    detail.append(" · ".join(line1))
                if line2:
                    detail.append(" · ".join(line2))
            if detail:
                ax.text(
                    x, y - node_h * 0.14, "\n".join(detail),
                    ha="center", va="center",
                    fontsize=detail_font, color=ec, zorder=9, linespacing=1.22,
                )

        ax.set_title(title or f"{target} 因果图", fontsize=14, loc="left", fontweight="bold", pad=22)
        ax.text(
            0.0, 1.01,
            "颜色=边类型 · 线型=评审状态 · 线宽∝重要性 · 长滞后离目标更远",
            transform=ax.transAxes, fontsize=8.4, color="#6B7280", va="bottom",
        )

        # Clean 2-dimensional legend (no contradictory orange dashed line)
        handles = [
            Line2D([0], [0], color=EDGE_COLORS["process"], lw=2.4, label="工艺/因果边"),
            Line2D([0], [0], color=EDGE_COLORS["downstream"], lw=2.4, label="下游（预测特征）"),
            Line2D([0], [0], color=EDGE_COLORS["control"], lw=2.4, label="控制边"),
            Line2D([0], [0], color="#374151", lw=2.0, ls="-", label="实线 = 已确认"),
            Line2D([0], [0], color="#374151", lw=2.0, ls=(0, (4, 2)), label="虚线 = 待评审/观察"),
        ]
        ax.legend(
            handles=handles, loc="lower left", bbox_to_anchor=(0.0, -0.02),
            fontsize=8.2, frameon=False, ncol=5,
        )

        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out, dpi=220, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        return out
    except Exception:
        return engine.draw_graph(edges, target, out_path, roles=roles, title=title, max_nodes=max_nodes)


def render_interactive_graph_html(
    edges: pd.DataFrame,
    target: str,
    roles: dict[str, str] | None = None,
    title: str | None = None,
    max_nodes: int | None = 32,
) -> str:
    """Build a self-contained offline SVG+JS interactive causal graph widget."""
    roles = roles or {}
    if edges is None or len(edges) == 0:
        return "<div style='padding:24px;color:#6b7280;'>暂无可绘制的边。</div>"

    edges, title = _filter_top_nodes(edges, target, title, max_nodes)
    pos, node_w, node_h, is_star, node_info = _compute_layout(edges, target, roles)
    labels = _disambiguated_labels(list(pos.keys()))

    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    xmin = min(xs) - node_w * 0.72
    xmax = max(xs) + node_w * 0.72
    ymin = min(ys) - node_h * 0.85
    ymax = max(ys) + node_h * 0.85

    svg_w = 1040.0
    svg_h = 540.0
    pad = 26.0
    scale_x = (svg_w - 2 * pad) / max(0.5, xmax - xmin)
    scale_y = (svg_h - 2 * pad) / max(0.5, ymax - ymin)

    box_w = max(136.0, min(176.0, node_w * scale_x))
    box_h = max(62.0, min(78.0, node_h * scale_y))

    nodes_payload = []
    for n, (x, y) in pos.items():
        # Flip Y from matplotlib math coordinates to SVG top-down coordinates
        sx = pad + (x - xmin) * scale_x
        sy = pad + (ymax - y) * scale_y
        is_target = n == target
        r_key = "target" if is_target else roles.get(n, "")
        role_cn = ROLE_CN.get(r_key, "未标角色")
        r = node_info.get(n)
        lag_txt = engine._edge_lag(r) if (r is not None and not is_target) else ""
        imp_txt = engine._edge_imp(r) if (r is not None and not is_target) else ""
        status_txt = str(r.get("review_status", "")).strip() if (r is not None and not is_target) else ""

        if is_target:
            fc, ec = "#FDECEC", "#C0392B"
        elif r_key == "downstream":
            fc, ec = "#EEF6F5", "#2A9D8F"
        elif r_key == "control_mv":
            fc, ec = "#F3ECFA", "#8E6BBE"
        else:
            fc, ec = "#EBF3FA", "#2E6DA4"

        line1 = "目标变量" if is_target else " · ".join([x for x in (role_cn, lag_txt) if x and x != "滞后?"])
        line2 = "" if is_target else " · ".join([x for x in (imp_txt, status_txt) if x])
        nodes_payload.append({
            "id": n,
            "label": labels[n],
            "full_tag": n,
            "role": role_cn,
            "x": round(sx, 2),
            "y": round(sy, 2),
            "w": round(box_w, 2),
            "h": round(box_h, 2),
            "fc": fc,
            "ec": ec,
            "is_target": is_target,
            "line1": line1,
            "line2": line2,
        })

    imps = []
    for _, r in edges.iterrows():
        v = r.get("importance")
        if pd.isna(v):
            v = r.get("linear_score")
        imps.append(float(v) if pd.notna(v) else 0.0)
    max_imp = max(imps) if imps else 1.0

    def _fmt_num(val) -> str:
        return f"{float(val):.4f}" if pd.notna(val) else "-"

    edges_payload = []
    for idx, (_, r) in enumerate(edges.iterrows()):
        u, v = str(r["src"]), str(r["dst"])
        if u not in pos or v not in pos:
            continue
        kind = str(r.get("edge_type", "process"))
        status = str(r.get("review_status", "待评审"))
        pending = status in {"待评审", "观察"}
        imp = imps[idx] if idx < len(imps) else 0.0
        lw = 1.6 + 4.4 * max(0.0, imp / max_imp) ** 0.65 if max_imp > 0 else 2.0
        edges_payload.append({
            "src": u,
            "dst": v,
            "kind": kind,
            "kind_cn": EDGE_TYPE_CN.get(kind, kind),
            "color": EDGE_COLORS.get(kind, "#6B7280"),
            "pending": pending,
            "status": status,
            "lw": round(lw, 2),
            "lag": engine._edge_lag(r),
            "lin": _fmt_num(r.get("linear_score")),
            "lin_stab": _fmt_num(r.get("linear_stability")),
            "neu": _fmt_num(r.get("neural_score")),
            "pcmci": _fmt_num(r.get("pcmci_score")),
            "curve": 0.0 if is_star else 22.0,
        })

    data_json = json.dumps(
        {"nodes": nodes_payload, "edges": edges_payload, "svg_w": svg_w, "svg_h": svg_h},
        ensure_ascii=False,
    )
    safe_title = html.escape(title or f"{target} 因果图")

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Microsoft YaHei", "Segoe UI", sans-serif; }}
  body {{ margin: 0; padding: 0; background: #ffffff; color: #111827; }}
  .wrap {{ border: 1px solid #e5e7eb; border-radius: 10px; overflow: hidden; background: #fcfcfd; }}
  .toolbar {{
    display: flex; align-items: center; justify-content: space-between;
    padding: 8px 12px; background: #f8fafc; border-bottom: 1px solid #e5e7eb; gap: 10px;
  }}
  .title {{ font-size: 13.5px; font-weight: 600; color: #1f2937; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .hint {{ font-size: 11.5px; color: #6b7280; }}
  .btns {{ display: flex; gap: 6px; flex-shrink: 0; }}
  .btn {{
    border: 1px solid #d1d5db; background: #fff; color: #374151;
    border-radius: 6px; padding: 3px 9px; font-size: 12px; cursor: pointer;
  }}
  .btn:hover {{ background: #f3f4f6; border-color: #9ca3af; }}
  .canvas-box {{ position: relative; width: 100%; height: 500px; overflow: hidden; cursor: grab; background: radial-gradient(#e5e7eb 0.8px, transparent 0.8px) 0 0 / 18px 18px #ffffff; }}
  .canvas-box.grabbing {{ cursor: grabbing; }}
  svg {{ width: 100%; height: 100%; display: block; user-select: none; }}
  .node-g {{ cursor: move; }}
  .node-g:hover rect {{ filter: drop-shadow(0 3px 8px rgba(15,23,42,0.16)); }}
  .edge-hit {{ cursor: pointer; }}
  .tooltip {{
    position: fixed; pointer-events: none; display: none; z-index: 9999;
    background: rgba(17, 24, 39, 0.94); color: #f9fafb; border-radius: 8px;
    padding: 8px 11px; font-size: 12px; line-height: 1.5; max-width: 300px;
    box-shadow: 0 8px 20px rgba(0,0,0,0.22);
  }}
  .legend {{
    display: flex; flex-wrap: wrap; align-items: center; gap: 16px;
    padding: 7px 12px; background: #f8fafc; border-top: 1px solid #e5e7eb; font-size: 11.5px; color: #4b5563;
  }}
  .leg-item {{ display: inline-flex; align-items: center; gap: 6px; }}
  .leg-line {{ width: 22px; height: 0; display: inline-block; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="toolbar">
    <div>
      <div class="title">{safe_title}</div>
      <div class="hint">支持拖拽节点调整位置 · 滚轮缩放 / 拖拽画布平移 · 悬停节点或连线查看完整位号与证据</div>
    </div>
    <div class="btns">
      <button class="btn" onclick="zoomBy(1.18)">放大 +</button>
      <button class="btn" onclick="zoomBy(0.85)">缩小 −</button>
      <button class="btn" onclick="resetView()">自适应复位</button>
    </div>
  </div>
  <div class="canvas-box" id="canvasBox">
    <svg id="svg" viewBox="0 0 {svg_w} {svg_h}">
      <defs>
        <marker id="arrow-process" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
          <path d="M 0 1.2 L 9.5 5 L 0 8.8 z" fill="#2E6DA4"/>
        </marker>
        <marker id="arrow-downstream" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
          <path d="M 0 1.2 L 9.5 5 L 0 8.8 z" fill="#2A9D8F"/>
        </marker>
        <marker id="arrow-control" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
          <path d="M 0 1.2 L 9.5 5 L 0 8.8 z" fill="#8E6BBE"/>
        </marker>
      </defs>
      <g id="viewport">
        <g id="edgesLayer"></g>
        <g id="nodesLayer"></g>
      </g>
    </svg>
  </div>
  <div class="legend">
    <span><strong>边类型：</strong></span>
    <span class="leg-item"><span class="leg-line" style="border-top:3px solid #2E6DA4;"></span>工艺/因果边</span>
    <span class="leg-item"><span class="leg-line" style="border-top:3px solid #2A9D8F;"></span>下游（预测特征）</span>
    <span class="leg-item"><span class="leg-line" style="border-top:3px solid #8E6BBE;"></span>控制边</span>
    <span style="color:#d1d5db;">|</span>
    <span><strong>评审状态：</strong></span>
    <span class="leg-item"><span class="leg-line" style="border-top:2.5px solid #374151;"></span>实线 = 已确认</span>
    <span class="leg-item"><span class="leg-line" style="border-top:2.5px dashed #374151;"></span>虚线 = 待评审/观察</span>
    <span style="color:#d1d5db;">|</span>
    <span>线宽 ∝ 重要性 · 长滞后离目标更远</span>
  </div>
</div>
<div class="tooltip" id="tip"></div>

<script>
const DATA = {data_json};
const svg = document.getElementById("svg");
const vp = document.getElementById("viewport");
const edgesLayer = document.getElementById("edgesLayer");
const nodesLayer = document.getElementById("nodesLayer");
const tip = document.getElementById("tip");
const box = document.getElementById("canvasBox");

const nodeMap = {{}};
DATA.nodes.forEach(n => nodeMap[n.id] = n);

let tx = 0, ty = 0, scale = 1.0;
function applyTransform() {{
  vp.setAttribute("transform", `translate(${{tx}},${{ty}}) scale(${{scale}})`);
}}
function zoomBy(factor, cx = DATA.svg_w / 2, cy = DATA.svg_h / 2) {{
  const next = Math.max(0.45, Math.min(2.8, scale * factor));
  const k = next / scale;
  tx = cx - (cx - tx) * k;
  ty = cy - (cy - ty) * k;
  scale = next;
  applyTransform();
}}
function resetView() {{
  tx = 0; ty = 0; scale = 1.0;
  applyTransform();
}}

function borderPt(src, dst, atDst) {{
  const dx = dst.x - src.x, dy = dst.y - src.y;
  if (Math.abs(dx) < 1e-6 && Math.abs(dy) < 1e-6) return {{x: dst.x, y: dst.y}};
  const hw = (atDst ? dst.w : src.w) / 2 + 2;
  const hh = (atDst ? dst.h : src.h) / 2 + 2;
  const sx = Math.abs(dx) > 1e-6 ? hw / Math.abs(dx) : 1e9;
  const sy = Math.abs(dy) > 1e-6 ? hh / Math.abs(dy) : 1e9;
  const s = Math.min(sx, sy);
  return atDst ? {{x: dst.x - dx * s, y: dst.y - dy * s}} : {{x: src.x + dx * s, y: src.y + dy * s}};
}}

function edgePath(e) {{
  const u = nodeMap[e.src], v = nodeMap[e.dst];
  const p1 = borderPt(u, v, false);
  const p2 = borderPt(u, v, true);
  if (!e.curve) return `M ${{p1.x}} ${{p1.y}} L ${{p2.x}} ${{p2.y}}`;
  const mx = (p1.x + p2.x) / 2, my = (p1.y + p2.y) / 2;
  const dx = p2.x - p1.x, dy = p2.y - p1.y;
  const len = Math.hypot(dx, dy) || 1;
  const cx = mx - (dy / len) * e.curve;
  const cy = my + (dx / len) * e.curve;
  return `M ${{p1.x}} ${{p1.y}} Q ${{cx}} ${{cy}} ${{p2.x}} ${{p2.y}}`;
}}

function showTip(ev, htmlStr) {{
  tip.innerHTML = htmlStr;
  tip.style.display = "block";
  const x = Math.min(window.innerWidth - 315, ev.clientX + 14);
  const y = Math.min(window.innerHeight - 140, ev.clientY + 14);
  tip.style.left = x + "px";
  tip.style.top = y + "px";
}}
function hideTip() {{ tip.style.display = "none"; }}

const edgeEls = [];
DATA.edges.forEach(e => {{
  const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
  const d = edgePath(e);
  const vis = document.createElementNS("http://www.w3.org/2000/svg", "path");
  vis.setAttribute("d", d);
  vis.setAttribute("fill", "none");
  vis.setAttribute("stroke", e.color);
  vis.setAttribute("stroke-width", e.lw);
  if (e.pending) vis.setAttribute("stroke-dasharray", "6,4");
  const markerKind = (e.kind === "process" || e.kind === "downstream" || e.kind === "control") ? e.kind : "process";
  vis.setAttribute("marker-end", `url(#arrow-${{markerKind}})`);
  vis.setAttribute("opacity", "0.90");

  const hit = document.createElementNS("http://www.w3.org/2000/svg", "path");
  hit.setAttribute("d", d);
  hit.setAttribute("fill", "none");
  hit.setAttribute("stroke", "transparent");
  hit.setAttribute("stroke-width", "14");
  hit.classList.add("edge-hit");
  hit.addEventListener("mousemove", ev => {{
    vis.setAttribute("opacity", "1.0");
    showTip(ev,
      `<div><b>${{e.src}}</b> → <b>${{e.dst}}</b></div>` +
      `<div>类型：${{e.kind_cn}} · 状态：${{e.status}}</div>` +
      `<div>滞后：${{e.lag}}</div>` +
      `<div>线性 ΔR²：${{e.lin}}（稳定性 ${{e.lin_stab}}）</div>` +
      `<div>神经 ΔMSE：${{e.neu}} · PCMCI：${{e.pcmci}}</div>`
    );
  }});
  hit.addEventListener("mouseleave", () => {{ vis.setAttribute("opacity", "0.90"); hideTip(); }});
  g.appendChild(vis);
  g.appendChild(hit);
  edgesLayer.appendChild(g);
  edgeEls.push({{edge: e, vis, hit}});
}});

function redrawEdges() {{
  edgeEls.forEach(item => {{
    const d = edgePath(item.edge);
    item.vis.setAttribute("d", d);
    item.hit.setAttribute("d", d);
  }});
}}

let dragNode = null, dragOff = {{x:0, y:0}};
let panning = false, panStart = {{x:0, y:0, tx:0, ty:0}};

function svgPoint(clientX, clientY) {{
  const rect = svg.getBoundingClientRect();
  const vx = ((clientX - rect.left) / rect.width) * DATA.svg_w;
  const vy = ((clientY - rect.top) / rect.height) * DATA.svg_h;
  return {{ x: (vx - tx) / scale, y: (vy - ty) / scale, vx, vy }};
}}

DATA.nodes.forEach(n => {{
  const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
  g.classList.add("node-g");
  g.setAttribute("transform", `translate(${{n.x}},${{n.y}})`);

  const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  rect.setAttribute("x", -n.w / 2);
  rect.setAttribute("y", -n.h / 2);
  rect.setAttribute("width", n.w);
  rect.setAttribute("height", n.h);
  rect.setAttribute("rx", 8);
  rect.setAttribute("fill", n.fc);
  rect.setAttribute("stroke", n.ec);
  rect.setAttribute("stroke-width", n.is_target ? "2.2" : "1.5");

  const t1 = document.createElementNS("http://www.w3.org/2000/svg", "text");
  t1.setAttribute("text-anchor", "middle");
  t1.setAttribute("y", n.line2 ? -n.h * 0.17 : -n.h * 0.08);
  t1.setAttribute("font-size", n.is_target ? "13" : "12");
  t1.setAttribute("font-weight", "700");
  t1.setAttribute("fill", "#111827");
  t1.textContent = n.label;

  const t2 = document.createElementNS("http://www.w3.org/2000/svg", "text");
  t2.setAttribute("text-anchor", "middle");
  t2.setAttribute("y", n.line2 ? n.h * 0.07 : n.h * 0.22);
  t2.setAttribute("font-size", "10.5");
  t2.setAttribute("fill", n.ec);
  t2.textContent = n.line1;

  g.appendChild(rect);
  g.appendChild(t1);
  g.appendChild(t2);
  if (n.line2) {{
    const t3 = document.createElementNS("http://www.w3.org/2000/svg", "text");
    t3.setAttribute("text-anchor", "middle");
    t3.setAttribute("y", n.h * 0.30);
    t3.setAttribute("font-size", "10");
    t3.setAttribute("fill", n.ec);
    t3.textContent = n.line2;
    g.appendChild(t3);
  }}

  g.addEventListener("mousedown", ev => {{
    ev.stopPropagation();
    const p = svgPoint(ev.clientX, ev.clientY);
    dragNode = {{n, g}};
    dragOff = {{x: p.x - n.x, y: p.y - n.y}};
  }});
  g.addEventListener("mousemove", ev => {{
    if (dragNode) return;
    showTip(ev,
      `<div><b>${{n.full_tag}}</b></div>` +
      `<div>角色：${{n.role}}</div>` +
      (n.line1 && !n.is_target ? `<div>${{n.line1}}</div>` : "") +
      (n.line2 ? `<div>${{n.line2}}</div>` : "")
    );
  }});
  g.addEventListener("mouseleave", hideTip);
  nodesLayer.appendChild(g);
}});

svg.addEventListener("mousedown", ev => {{
  panning = true;
  box.classList.add("grabbing");
  panStart = {{x: ev.clientX, y: ev.clientY, tx, ty}};
}});

window.addEventListener("mousemove", ev => {{
  if (dragNode) {{
    const p = svgPoint(ev.clientX, ev.clientY);
    dragNode.n.x = p.x - dragOff.x;
    dragNode.n.y = p.y - dragOff.y;
    dragNode.g.setAttribute("transform", `translate(${{dragNode.n.x}},${{dragNode.n.y}})`);
    redrawEdges();
    hideTip();
  }} else if (panning) {{
    const rect = svg.getBoundingClientRect();
    const dx = ((ev.clientX - panStart.x) / rect.width) * DATA.svg_w;
    const dy = ((ev.clientY - panStart.y) / rect.height) * DATA.svg_h;
    tx = panStart.tx + dx;
    ty = panStart.ty + dy;
    applyTransform();
  }}
}});

window.addEventListener("mouseup", () => {{
  dragNode = null;
  panning = false;
  box.classList.remove("grabbing");
}});

box.addEventListener("wheel", ev => {{
  ev.preventDefault();
  const p = svgPoint(ev.clientX, ev.clientY);
  zoomBy(ev.deltaY < 0 ? 1.12 : 0.89, p.vx, p.vy);
}}, {{passive: false}});
</script>
</body>
</html>"""
