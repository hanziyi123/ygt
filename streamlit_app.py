# -*- coding: utf-8 -*-
"""因果图流程化操作台：多法证据建图（线性 Granger / 神经 Granger / PCMCI）+ 工艺评审 + 校验 + 模型导出。

后台算法在 engine.py；图形渲染在 graph_viz.py；本文件只负责交互和状态管理。
"""
from __future__ import annotations

import hashlib
import html as _html
import io
import json
import os
import pickle
import shutil
import time
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import engine
import graph_viz

ROOT = Path(__file__).resolve().parent
DATA_STORE = Path(os.environ.get("CAUSALFLOW_DATA_STORE", r"D:\加氢裂化\数据储存"))
STATE_DIR = Path(os.environ.get("CAUSALFLOW_STATE_DIR", str(ROOT / ".state")))
STATE_FILE = STATE_DIR / "current_session.json"
CAND_PKL = STATE_DIR / "candidate.pkl"
EV_PKL = STATE_DIR / "evidence.pkl"
PREP_PKL = STATE_DIR / "prep.pkl"
RUNS_DIR = STATE_DIR / "runs"          # 内容寻址运行缓存（方案A）
RUNS_DIR.mkdir(exist_ok=True, parents=True)
UPLOADS = ROOT / "uploads"
DATA_STORE.mkdir(exist_ok=True, parents=True)
STATE_DIR.mkdir(exist_ok=True, parents=True)
UPLOADS.mkdir(exist_ok=True, parents=True)

TARGET_EXAMPLE = "冷高分液位LIC1019B"
EXAMPLE_CSV = Path(os.environ.get("CAUSALFLOW_EXAMPLE_CSV", r"D:\加氢裂化\LIC1019B_PV_1min_clean.csv"))

EXAMPLE_ROLES = {
    "裂化反应器床层温度TIC1285": "direct_parent",
    "反应压力PIC1023": "direct_parent",
    "反应总进料量FIC1009": "upstream",
    "精制反应进料温度TIC1025": "upstream",
    "新氢用量FT1040": "upstream",
    "新氢管网压力PIC1028A": "upstream",
    "罐区蜡油流量FIC1003": "upstream",
    "混合蜡油流量FT1004A": "upstream",
    "焦化蜡油流量FT1005A": "upstream",
    "冷低分油流量FT1037": "downstream",
}
EXAMPLE_PRIOR = [
    {"src": "反应总进料量FIC1009", "dst": "精制反应进料温度TIC1025", "lag_low": 10, "lag_high": 15, "reason": "进料→R-101入口温度"},
    {"src": "精制反应进料温度TIC1025", "dst": "裂化反应器床层温度TIC1285", "lag_low": 20, "lag_high": 30, "reason": "精制入口→裂化床温"},
    {"src": "反应总进料量FIC1009", "dst": "裂化反应器床层温度TIC1285", "lag_low": 5, "lag_high": 10, "reason": "进料→床温直接项"},
    {"src": "新氢用量FT1040", "dst": "裂化反应器床层温度TIC1285", "lag_low": 10, "lag_high": 20, "reason": "新氢→床温，弱"},
    {"src": "新氢管网压力PIC1028A", "dst": "新氢用量FT1040", "lag_low": 5, "lag_high": 10, "reason": "V-110压力→新氢流量"},
    {"src": "裂化反应器床层温度TIC1285", "dst": TARGET_EXAMPLE, "lag_low": 10, "lag_high": 15, "reason": "床温→V-103气相→E-110→V-106"},
    {"src": "反应压力PIC1023", "dst": TARGET_EXAMPLE, "lag_low": 5, "lag_high": 10, "reason": "V-106压力→气液平衡"},
    {"src": "反应总进料量FIC1009", "dst": TARGET_EXAMPLE, "lag_low": 10, "lag_high": 15, "reason": "进料→气相负荷"},
    {"src": "新氢用量FT1040", "dst": TARGET_EXAMPLE, "lag_low": 5, "lag_high": 10, "reason": "新氢→气相负荷"},
    {"src": TARGET_EXAMPLE, "dst": "冷低分油流量FT1037", "edge_type": "downstream", "lag_low": 5, "lag_high": 10, "reason": "V-106→LV1019A/B→V-107→FT1037"},
]
EXAMPLE_FORBIDDEN = [("冷低分油流量FT1037", TARGET_EXAMPLE)]
EXAMPLE_MISSING = [
    {"tag": "2203_LV_1019A/B", "reason": "LIC1019B 真实阀位未采集"},
    {"tag": "E110_OUTLET_TEMP", "reason": "E-110 出口温度未采集"},
    {"tag": "V106_TEMP", "reason": "V-106 温度未采集"},
]

PARENT_COLS_CN = {
    "parent_tag": "父节点位号",
    "parent_name": "父节点名称",
    "role": "角色",
    "usage": "用途",
    "weight": "重要性",
    "weight_source": "重要性来源",
    "lag_low": "滞后下限(min)",
    "lag_high": "滞后上限(min)",
    "lag_unit": "滞后单位",
    "status": "评审状态",
    "graph_version": "图版本",
    "comment": "备注",
}
EDGE_COLS_CN = {
    "edge_id": "边编号",
    "src": "源变量",
    "dst": "目标变量",
    "edge_type": "边类型",
    "relationship": "关系",
    "method_sources": "证据来源",
    "linear_score": "线性ΔR²",
    "linear_stability": "线性稳定性",
    "linear_lag": "线性滞后",
    "neural_score": "神经ΔMSE",
    "neural_stability": "神经稳定性",
    "neural_lag": "神经滞后",
    "v2_score": "v2分数",
    "v2_lag": "v2滞后",
    "lag_low": "滞后下限(min)",
    "lag_high": "滞后上限(min)",
    "importance": "重要性",
    "importance_source": "重要性来源",
    "process_status": "工艺状态",
    "review_status": "评审状态",
    "reviewer": "评审人",
    "review_time": "评审时间",
    "comment": "工艺意见",
}


def localize_table(df: pd.DataFrame, mapping: dict[str, str]) -> pd.DataFrame:
    """Rename only for display; downloaded files keep the English contract."""
    return df.rename(columns={k: v for k, v in mapping.items() if k in df.columns})


ROLE_VALUE_CN = {
    "target": "目标", "direct_parent": "直接父节点", "upstream": "上游",
    "downstream": "下游", "control_mv": "控制变量", "missing": "缺失",
}
USAGE_VALUE_CN = {"causal_parent": "因果父节点", "predictive_feature": "预测特征"}
STATUS_VALUE_CN = {
    "confirmed": "已确认", "expert_override": "专家覆盖", "observe": "观察",
    "rejected": "剔除", "needs_more_data": "补数据", "control_edge": "控制边",
    "downstream_edge": "下游边", "proposed": "待评审",
}


def effective_review_status(edge_type: str, status: str) -> str:
    """Downstream/control edges must not become causal 'confirmed' by batch."""
    if status == "已确认" and edge_type == "downstream":
        return "下游边"
    if status == "已确认" and edge_type == "control":
        return "控制边"
    return status


def localize_parent_table(df: pd.DataFrame) -> pd.DataFrame:
    out = localize_table(df, PARENT_COLS_CN).copy()
    if "角色" in out.columns:
        out["角色"] = out["角色"].map(lambda x: ROLE_VALUE_CN.get(str(x), x))
    if "用途" in out.columns:
        out["用途"] = out["用途"].map(lambda x: USAGE_VALUE_CN.get(str(x), x))
    if "评审状态" in out.columns:
        out["评审状态"] = out["评审状态"].map(lambda x: STATUS_VALUE_CN.get(str(x), x))
    return out


def _json_lag_label(x) -> str:
    if isinstance(x, dict):
        lo, hi = x.get("low"), x.get("high")
        if lo is not None and hi is not None:
            return f"{float(lo):.0f}–{float(hi):.0f} min"
        if lo is not None:
            return f"{float(lo):.0f} min"
    return "—"


def _json_imp_label(x) -> str:
    if isinstance(x, dict):
        for k in ("linear_delta_r2", "neural_delta_mse", "v2_score"):
            v = x.get(k)
            if v is not None:
                return f"{v:.4f}"
        if x.get("consensus"):
            return str(x["consensus"])
    return "—"


def ensure_model_ready(run_dir: Path, data_path: str | None) -> tuple[Path | None, bool]:
    """Backfill model_ready.json for versions locked before this export existed."""
    mr = run_dir / "model_ready.json"
    if mr.exists():
        return mr, False
    parents_p = run_dir / "parents.csv"
    mi_p = run_dir / "model_inputs.json"
    if not parents_p.exists() or not mi_p.exists():
        return None, False
    try:
        parents = pd.read_csv(parents_p)
        mi = json.loads(mi_p.read_text(encoding="utf-8"))
        man = {}
        if (run_dir / "manifest.json").exists():
            man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        target = man.get("target") or mi.get("target")
        if not target:
            return None, False
        freq = int((man.get("quality") or {}).get("freq_min")
                   or (man.get("run_meta") or {}).get("freq_min") or 5)
        channels: list[str] = []
        if data_path and Path(data_path).exists():
            try:
                raw = read_table(Path(data_path), Path(data_path).name)
                tcol = engine.find_time_column(raw)
                channels = [str(c) for c in raw.columns if c != tcol]
            except Exception:
                channels = []
        if not channels:
            channels = [target] + [str(x) for x in parents.get("parent_tag", []) if str(x) != target]
        if target not in channels:
            channels.insert(0, target)

        cov = []
        for _, r in parents.iterrows():
            if str(r.get("usage", "causal_parent")) != "causal_parent":
                continue
            status = str(r.get("status", "")).strip()
            if status and status not in {"confirmed", "expert_override", "已确认", "专家覆盖"}:
                continue
            tag = str(r["parent_tag"])
            low = r.get("lag_low")
            high = r.get("lag_high")
            low = float(low) if pd.notna(low) else None
            high = float(high) if pd.notna(high) else None
            cov.append({
                "tag": tag,
                "index": channels.index(tag) if tag in channels else None,
                "role": str(r.get("role", "upstream")),
                "usage": "causal_parent",
                "weight": float(r.get("weight", 0.0) or 0.0),
                "weight_source": str(r.get("weight_source", "")),
                "lag_low_min": low,
                "lag_high_min": high,
                "lag_low_steps": int(max(1, round(low / freq))) if low is not None else None,
                "lag_high_steps": int(max(1, round(high / freq))) if high is not None else None,
            })
        if not cov:
            return None, False
        model_ready = {
            "target": target,
            "target_index": channels.index(target),
            "channels": channels,
            "graph_version": man.get("version") or mi.get("graph_version"),
            "data_hash": man.get("data_hash"),
            "freq_min": freq,
            "context_minutes": None,
            "horizon_minutes": None,
            "n_covariates": len(cov),
            "covariates": cov,
            "predictive_features": mi.get("predictive_features", []) or [],
            "usage_note": "旧版本自动补生成；covariates 仅用历史值(past_only)；"
                          "context_minutes/horizon_minutes 由模型实验配置填写。",
        }
        mr.write_text(json.dumps(model_ready, ensure_ascii=False, indent=2), encoding="utf-8")
        return mr, True
    except Exception:
        return None, False


def render_causal_graph_json(path: Path):
    g = json.loads(path.read_text(encoding="utf-8"))
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("图版本", g.get("version", "—"))
    c2.metric("目标", g.get("target", "—"))
    c3.metric("节点数", len(g.get("nodes", [])))
    c4.metric("边数", len(g.get("edges", [])))
    edges = pd.DataFrame(g.get("edges", []))
    if len(edges):
        show = pd.DataFrame({
            "边编号": edges.get("edge_id", ""),
            "源变量": edges.get("src", ""),
            "目标变量": edges.get("dst", ""),
            "边类型": edges.get("edge_type", ""),
            "用途": edges.get("usage", ""),
            "滞后": edges.get("lag_edge", pd.Series([None] * len(edges))).map(_json_lag_label),
            "重要性": edges.get("importance", pd.Series([None] * len(edges))).map(_json_imp_label),
            "评审状态": edges.get("status", ""),
        })
        st.dataframe(show, use_container_width=True, hide_index=True, height=240)
    with st.expander("查看原始 causal_graph.json（供模型/开发排查）", expanded=False):
        st.code(json.dumps(g, ensure_ascii=False, indent=2)[:8000], language="json")


def render_model_inputs_json(path: Path):
    m = json.loads(path.read_text(encoding="utf-8"))
    parents = m.get("causal_parents", []) or []
    preds = m.get("predictive_features", []) or []
    c1, c2 = st.columns(2)
    c1.metric("因果父节点", len(parents))
    c2.metric("预测特征", len(preds))
    st.markdown("**因果父节点（进 parents.csv / 因果模型）**")
    st.write("、".join(parents) if parents else "无")
    if preds:
        p = pd.DataFrame(preds).rename(columns={"tag": "变量", "usage": "用途", "reason": "原因"})
        st.markdown("**预测特征（可进模型，但不作因果父节点）**")
        st.dataframe(p, use_container_width=True, hide_index=True)
    with st.expander("查看原始 model_inputs.json（供模型/开发排查）", expanded=False):
        st.code(json.dumps(m, ensure_ascii=False, indent=2)[:8000], language="json")


def render_manifest_json(path: Path):
    m = json.loads(path.read_text(encoding="utf-8"))
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("目标", m.get("target", "—"))
    c2.metric("候选边", m.get("n_edges", "—"))
    c3.metric("已确认边", m.get("n_confirmed", "—"))
    c4.metric("数据 hash", str(m.get("data_hash", "—"))[:14] + "…")
    st.caption(f"运行目录：{m.get('run_id', '—')}；创建时间：{m.get('created_at', '—')}")
    with st.expander("查看原始 manifest.json（审计用）", expanded=False):
        st.code(json.dumps(m, ensure_ascii=False, indent=2)[:8000], language="json")




STEPS = ["① 数据准备", "② 工艺先验", "③ 因果图构建", "④ 工艺评审", "⑤ 校验锁定", "⑥ 模型导出", "⑦ 训练反馈"]

st.set_page_config(page_title="因果图流程化操作台", page_icon="🧭", layout="wide")
st.markdown(
    """
    <style>
    .block-container {padding-top: 1.15rem; padding-bottom: 2rem;}
    div[data-testid="stMetricValue"] {font-size: 1.32rem;}
    .small-note {color: #6b7280; font-size: 0.86rem; line-height: 1.55;}
    .upload-help {min-height: 3.6rem; color: #6b7280; font-size: 0.86rem; line-height: 1.55;}
    .status-strip {
        display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px;
        padding: 8px 12px; margin: 4px 0 14px 0;
        background: #f8fafc; border: 1px solid #e5e7eb; border-radius: 10px;
        font-size: 0.84rem; color: #334155;
    }
    .status-pill {
        display: inline-flex; align-items: center; gap: 5px;
        padding: 2px 9px; border-radius: 999px; background: #ffffff;
        border: 1px solid #e2e8f0; color: #1e293b; font-weight: 500;
    }
    .status-pill .lbl {color: #64748b; font-weight: 400;}
    .status-pill.ok {background: #ecfdf5; border-color: #a7f3d0; color: #065f46;}
    .status-pill.warn {background: #fffbeb; border-color: #fde68a; color: #92400e;}
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# state helpers
# ---------------------------------------------------------------------------

def init_state():
    defaults = {
        "step": 1,
        "raw_df": None,
        "data_path": None,
        "time_col": None,
        "target": None,
        "roles": {},
        "points": None,
        "prior_edges": [],
        "forbidden_edges": [],
        "missing_nodes": [],
        "project_name": "未命名项目",
        "prep": None,
        "quality": None,
        "evidence": None,
        "candidate": None,
        "run_meta": None,
        "validation": None,
        "validation_done": False,
        "locked": False,
        "run_dir": None,
        "review_rev": 0,
        "last_methods": [],
        "workflow_done": False,
        "finish_error": False,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def go(step: int):
    st.session_state.step = int(max(1, min(7, step)))
    save_state()
    st.rerun()


def reset_analysis():
    st.session_state.prep = None
    st.session_state.quality = None
    st.session_state.evidence = None
    st.session_state.candidate = None
    st.session_state.run_meta = None
    st.session_state.validation = None
    st.session_state.validation_done = False
    st.session_state.locked = False
    st.session_state.run_dir = None
    st.session_state.workflow_done = False
    st.session_state.finish_error = False


def complete_workflow():
    """Finish the 7-step flow without looping back to step 7."""
    if st.session_state.get("locked") and st.session_state.get("run_dir"):
        st.session_state.workflow_done = True
        st.session_state.finish_error = False
    else:
        st.session_state.finish_error = True
    save_state()
    st.rerun()


def _normalize_time_index(df: pd.DataFrame) -> pd.DataFrame:
    """Parquet often stores time as the index; make it a real column."""
    time_names = {"时间", "time", "timestamp", "datetime", "date", "日期"}
    idx_name = str(df.index.name).strip() if df.index.name is not None else ""
    if isinstance(df.index, pd.DatetimeIndex) or idx_name.lower() in time_names:
        df = df.reset_index()
        if df.columns[0] == "index":
            new_name = idx_name or "时间"
            df = df.rename(columns={"index": new_name})
    return df


def read_table(path_or_buffer, name: str) -> pd.DataFrame:
    low = str(name).lower()
    if low.endswith(".parquet"):
        return _normalize_time_index(pd.read_parquet(path_or_buffer))
    if low.endswith(".xlsx") or low.endswith(".xls"):
        return _normalize_time_index(pd.read_excel(path_or_buffer))
    last = None
    for enc in ("utf-8-sig", "gbk", "gb18030", "utf-8"):
        try:
            # UploadedFile / BytesIO must be rewound before each retry;
            # otherwise a failed UTF-8 read leaves the pointer mid-file and
            # the GBK retry parses garbage (this was the "找不到时间列" bug).
            if hasattr(path_or_buffer, "seek"):
                path_or_buffer.seek(0)
            df = pd.read_csv(path_or_buffer, encoding=enc)
            df.columns = [str(c).strip().lstrip("\ufeff") for c in df.columns]
            return _normalize_time_index(df)
        except Exception as e:
            last = e
    raise last


def save_state():
    """Persist the local single-user session so a browser refresh resumes it."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        payload = {}
        for k in [
            "step", "data_path", "time_col", "target", "roles", "prior_edges",
            "forbidden_edges", "missing_nodes", "project_name", "quality",
            "run_meta", "validation", "validation_done", "locked", "run_dir",
            "review_rev", "last_methods", "workflow_done", "finish_error",
            "rule_events", "prior_source",
        ]:
            payload[k] = st.session_state.get(k)
        STATE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                              encoding="utf-8")
        cand = st.session_state.get("candidate")
        if cand is not None:
            cand.to_pickle(CAND_PKL)
        ev = st.session_state.get("evidence")
        if ev is not None:
            ev.to_pickle(EV_PKL)
        prep = st.session_state.get("prep")
        if prep is not None:
            with open(PREP_PKL, "wb") as f:
                pickle.dump(prep, f)
        points = st.session_state.get("points")
        if points is not None:
            points.to_pickle(STATE_DIR / "points.pkl")
    except Exception:
        pass


def load_state() -> bool:
    """Restore the last local session; returns True if something was restored."""
    if not STATE_FILE.exists():
        return False
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        for k, v in data.items():
            if k in st.session_state or k in {
                "step", "data_path", "time_col", "target", "roles", "prior_edges",
                "forbidden_edges", "missing_nodes", "project_name", "quality",
                "run_meta", "validation", "validation_done", "locked", "run_dir",
                "review_rev", "last_methods", "workflow_done", "finish_error",
                "rule_events", "prior_source",
            }:
                st.session_state[k] = v
        data_path = st.session_state.get("data_path")
        if data_path and Path(data_path).exists():
            st.session_state.raw_df = read_table(Path(data_path), Path(data_path).name)
        if CAND_PKL.exists():
            st.session_state.candidate = pd.read_pickle(CAND_PKL)
        if EV_PKL.exists():
            st.session_state.evidence = pd.read_pickle(EV_PKL)
        if PREP_PKL.exists():
            with open(PREP_PKL, "rb") as f:
                st.session_state.prep = pickle.load(f)
        pkl_points = STATE_DIR / "points.pkl"
        if pkl_points.exists():
            st.session_state.points = pd.read_pickle(pkl_points)
        return True
    except Exception:
        return False


def clear_state():
    for p in [STATE_FILE, CAND_PKL, EV_PKL, PREP_PKL, STATE_DIR / "points.pkl"]:
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass


def new_project():
    clear_state()
    st.session_state.clear()
    init_state()
    st.rerun()




def role_options():
    return list(engine.ROLE_LABELS.values())


def role_key(label: str) -> str:
    return engine.ROLE_KEYS.get(label, "unused")


def role_label(key: str) -> str:
    return engine.ROLE_LABELS.get(key, "不使用")


def load_example():
    if not EXAMPLE_CSV.exists():
        st.error(f"示例数据不存在：{EXAMPLE_CSV}")
        return
    df = read_table(EXAMPLE_CSV, EXAMPLE_CSV.name)
    st.session_state.raw_df = df
    st.session_state.data_path = str(EXAMPLE_CSV)
    st.session_state.time_col = engine.find_time_column(df, "时间")
    st.session_state.target = TARGET_EXAMPLE
    st.session_state.roles = dict(EXAMPLE_ROLES)
    st.session_state.prior_edges = [dict(x) for x in EXAMPLE_PRIOR]
    st.session_state.forbidden_edges = list(EXAMPLE_FORBIDDEN)
    st.session_state.missing_nodes = list(EXAMPLE_MISSING)
    st.session_state.project_name = "LIC1019B 示例"
    st.session_state.points = pd.DataFrame(
        [{"变量": k, "角色": role_label(v)} for k, v in EXAMPLE_ROLES.items()]
        + [{"变量": TARGET_EXAMPLE, "角色": "目标"}]
    )
    reset_analysis()
    st.session_state.step = 2
    save_state()
    st.rerun()


def normalize_process_prior(raw: dict, source: str) -> dict | None:
    """把任意工艺配置文件规范成 {roles, forbidden, control, direct_parents}。
    只认 nodes[].tag/role + process_rules 三兄弟；没有 nodes 就不算先验文件。"""
    if not isinstance(raw, dict):
        return None
    roles = {}
    for nd in raw.get("nodes") or []:
        if not isinstance(nd, dict):
            continue
        tag = str(nd.get("tag", "")).strip()
        role = str(nd.get("role", "")).strip()
        if tag and role:
            roles[tag] = role
    if not roles:
        return None
    rules = raw.get("process_rules") or {}
    forbidden = [tuple(x) for x in (rules.get("forbidden_edges") or [])
                 if isinstance(x, (list, tuple)) and len(x) == 2]
    control = [tuple(x) for x in (rules.get("control_edges") or [])
               if isinstance(x, (list, tuple)) and len(x) == 2]
    direct = [str(x) for x in (rules.get("direct_parents") or [])]
    return {"roles": roles, "forbidden": forbidden, "control": control,
            "direct_parents": direct, "source": source}


def load_process_prior_yaml(path: Path) -> dict | None:
    try:
        import yaml as _yaml
        raw = _yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return normalize_process_prior(raw, str(path))


def discover_process_priors() -> list[dict]:
    """通用发现：configs/*.yaml|yml 里凡含 nodes（tag/role）的文件都算工艺先验。
    没有配置文件的工程 → 返回空列表，流程照常（只用角色表）。"""
    out: list[dict] = []
    cfg_dir = ROOT / "configs"
    if cfg_dir.exists():
        for p in sorted(list(cfg_dir.glob("*.yaml")) + list(cfg_dir.glob("*.yml"))):
            got = load_process_prior_yaml(p)
            if got:
                out.append(got)
    return out


def log_rule_event(text: str) -> None:
    """规则层操作留痕（工艺口径修正、角色冲突裁决）。"""
    events = st.session_state.get("rule_events") or []
    events.append({"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "event": text})
    st.session_state["rule_events"] = events


# ---------------------------------------------------------------------------
# 方案A：内容寻址运行缓存（数据指纹 + 参数 + 代码hash + 角色 → 键）
# ---------------------------------------------------------------------------

def _sha12(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def engine_code_hash() -> str:
    try:
        return _sha12(Path(engine.__file__).resolve().read_bytes())
    except Exception:
        return ""


def run_cache_key(df_path, target, roles, prior_edges, freq_min, max_lag,
                  highpass, folds, seeds, quick, methods) -> str:
    data_fp = None
    try:
        if df_path and Path(df_path).exists():
            stt = Path(df_path).stat()
            data_fp = {"path": str(Path(df_path).resolve()),
                       "size": int(stt.st_size), "mtime_ns": int(stt.st_mtime_ns)}
    except Exception:
        data_fp = None
    prior_norm = sorted(
        [{k: str(v) for k, v in e.items()} for e in (prior_edges or [])],
        key=lambda x: (x.get("src", ""), x.get("dst", "")),
    )
    payload = {
        "data": data_fp,
        "target": str(target),
        "roles": {k: str((roles or {})[k]) for k in sorted(roles or {})},
        "prior": prior_norm,
        "freq": int(freq_min), "max_lag": int(max_lag),
        "highpass": float(highpass or 0),
        "folds": int(folds), "seeds": int(seeds), "quick": bool(quick),
        "methods": sorted(str(m) for m in (methods or [])),
        "engine": engine_code_hash(),
        "pcmci": "parcorr/0.05/0.01/2/1/1/6000",   # 适配器参数变更时同步改这里
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _prune_runs(keep: int = 40) -> None:
    try:
        dirs = [p for p in RUNS_DIR.iterdir() if p.is_dir()]
        dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for old in dirs[keep:]:
            shutil.rmtree(old, ignore_errors=True)
    except Exception:
        pass


def save_run_cache(key: str, meta: dict, evidence: pd.DataFrame,
                   candidate: pd.DataFrame) -> Path | None:
    d = RUNS_DIR / key[:24]
    try:
        d.mkdir(parents=True, exist_ok=True)
        evidence.to_pickle(d / "evidence.pkl")
        candidate.to_pickle(d / "candidate.pkl")
        meta = dict(meta)
        meta["key"] = key
        meta.setdefault("created_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        (d / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        _prune_runs()
        return d
    except Exception:
        return None


def load_run_cache_dir(d: Path) -> dict | None:
    try:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        ev = pd.read_pickle(d / "evidence.pkl")
        cand = pd.read_pickle(d / "candidate.pkl")
        return {"meta": meta, "evidence": ev, "candidate": cand}
    except Exception:
        return None


def load_run_cache(key: str) -> dict | None:
    return load_run_cache_dir(RUNS_DIR / key[:24])


def list_run_history(limit: int = 40) -> list[dict]:
    out: list[dict] = []
    if not RUNS_DIR.exists():
        return out
    dirs = [p for p in RUNS_DIR.iterdir() if p.is_dir()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for d in dirs[:limit]:
        try:
            m = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            label = (f"{m.get('created_at', '?')} · {m.get('method', '?')} · "
                     f"{m.get('freq_min', '?')}min/{m.get('max_lag', '?')}点 · "
                     f"候选 {m.get('n_candidate', '?')} · {m.get('elapsed_sec', '?')}s")
            out.append({"dir": d, "meta": m, "label": label})
        except Exception:
            continue
    return out


def postprocess_candidate(cand: pd.DataFrame, roles: dict, target: str,
                          forbidden: list | None) -> tuple[pd.DataFrame, list[str], list[str]]:
    """工艺约束层后处理（可选约束，全通用）：
    禁止边剔除、角色冲突降级观察、先验无证据边降级 needs_data。"""
    conflicts, prior_only = [], []
    if cand is None or len(cand) == 0:
        return cand, conflicts, prior_only
    cand = cand.copy()
    forbidden_set = set(map(tuple, forbidden or []))
    for i, r in cand.iterrows():
        src, dst, etype = str(r["src"]), str(r["dst"]), str(r["edge_type"])
        if (src, dst) in forbidden_set:
            cand.at[i, "review_status"] = "剔除"
            cand.at[i, "process_status"] = "禁止边"
            cand.at[i, "comment"] = (str(r.get("comment") or "")
                                     + " [硬约束: 工艺禁止边]").strip()
            continue
        if etype == "process" and dst == target:
            src_role = roles.get(src, "unused")
            if src_role in {"downstream", "control_mv"}:
                cand.at[i, "review_status"] = "观察"
                cand.at[i, "process_status"] = "角色冲突"
                cand.at[i, "comment"] = (str(r.get("comment") or "")
                                         + f" [角色冲突: 数据方向 {src}→目标, "
                                           f"工艺角色={role_label(src_role)}, 已降级观察]").strip()
                conflicts.append(f"{src}（工艺={role_label(src_role)}，数据=→目标）")
            elif pd.isna(r.get("linear_score")) and pd.isna(r.get("neural_score")):
                cand.at[i, "review_status"] = "观察"
                cand.at[i, "process_status"] = "needs_data"
                cand.at[i, "comment"] = (str(r.get("comment") or "")
                                         + " [工艺先验声明, 缺数据证据, 建议补数据/阶跃试验]").strip()
                prior_only.append(f"{src}→{dst}")
    return cand, conflicts, prior_only


def role_direction_audit(evidence: pd.DataFrame | None, roles: dict, target: str) -> list[str]:
    """对比数据方向与工艺角色：上游变量若被数据判成『目标→它』，方向可疑。"""
    out: list[str] = []
    if evidence is None or len(evidence) == 0 or "method" not in evidence.columns:
        return out
    ev = evidence[evidence["method"] == "linear"]
    for _, r in ev.iterrows():
        src, dst = str(r["src"]), str(r["dst"])
        if dst == target and roles.get(src) == "downstream":
            out.append(f"{src}：工艺=下游，数据给出 {src}→目标")
        if src == target and roles.get(dst) == "upstream":
            out.append(f"{dst}：工艺=上游，数据给出 目标→{dst}")
    return sorted(set(out))


def current_numeric_columns() -> list[str]:
    df = st.session_state.raw_df
    if df is None:
        return []
    tcol = st.session_state.time_col
    out = []
    for c in df.columns:
        if c == tcol:
            continue
        if pd.api.types.is_numeric_dtype(df[c]):
            out.append(c)
    return out


EDGE_TYPE_CN = {"process": "工艺边", "downstream": "下游边", "control": "控制边"}
METHOD_CN = {"linear": "线性", "neural": "神经", "pcmci": "PCMCI", "prior": "先验"}


def _cn_methods(val) -> str:
    if pd.isna(val) or not str(val).strip():
        return "-"
    parts = [p.strip() for p in str(val).replace("+", ",").replace("/", ",").split(",") if p.strip()]
    return "、".join(METHOD_CN.get(p.lower(), p) for p in parts) or "-"


def _fmt_lag_range(lo, hi) -> str:
    has_lo, has_hi = pd.notna(lo), pd.notna(hi)
    if has_lo and has_hi:
        lo_f, hi_f = float(lo), float(hi)
        if round(lo_f, 1) == round(hi_f, 1):
            return f"{lo_f:.0f} min"
        return f"{lo_f:.0f}–{hi_f:.0f} min"
    if has_lo:
        return f"{float(lo):.0f} min"
    if has_hi:
        return f"{float(hi):.0f} min"
    return "-"


def _step_done(i: int) -> bool:
    cand = st.session_state.get("candidate")
    if i == 1:
        return st.session_state.get("raw_df") is not None and st.session_state.get("time_col") is not None
    if i == 2:
        return bool(st.session_state.get("roles"))
    if i == 3:
        return st.session_state.get("evidence") is not None
    if i == 4:
        return cand is not None and len(cand) > 0 and bool((cand["review_status"] != "待评审").any())
    if i == 5:
        return bool(st.session_state.get("locked"))
    if i == 6:
        return bool(st.session_state.get("locked") and st.session_state.get("run_dir"))
    if i == 7:
        return bool(st.session_state.get("workflow_done"))
    return False


def render_top_status_bar() -> None:
    proj = _html.escape(str(st.session_state.get("project_name") or "未命名项目"))
    df = st.session_state.get("raw_df")
    data_txt = f"已加载 ({len(df):,} 行)" if df is not None else "未加载"
    data_cls = "ok" if df is not None else "warn"
    target = _html.escape(str(st.session_state.get("target") or "未选择"))
    cand = st.session_state.get("candidate")
    n_cand = len(cand) if cand is not None else 0
    locked = bool(st.session_state.get("locked"))
    lock_txt = "已锁定" if locked else "未锁定"
    lock_cls = "ok" if locked else ""

    st.markdown(
        f"""
        <div class="status-strip">
          <span class="status-pill"><span class="lbl">项目</span>{proj}</span>
          <span class="status-pill {data_cls}"><span class="lbl">数据</span>{data_txt}</span>
          <span class="status-pill"><span class="lbl">目标</span>{target}</span>
          <span class="status-pill"><span class="lbl">候选边</span>{n_cand} 条</span>
          <span class="status-pill {lock_cls}"><span class="lbl">图版本</span>{lock_txt}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# sidebar & header
# ---------------------------------------------------------------------------

init_state()
restored = load_state()

st.title("因果图流程化操作台")
st.caption("① 数据准备 → ② 工艺先验（可选）→ ③ 多法证据 → ④ 工艺评审 → ⑤ 校验锁定 → ⑥ 模型导出 → ⑦ 训练反馈")
render_top_status_bar()

with st.sidebar:
    st.markdown("### 流程导航")
    st.caption("按步骤推进，点击可跳转（✓ 已完成 · ● 当前）")
    for i, name in enumerate(STEPS, 1):
        is_cur = st.session_state.step == i
        prefix = "● " if is_cur else ("✓ " if _step_done(i) else "○ ")
        st.button(
            prefix + name,
            use_container_width=True,
            on_click=go,
            args=(i,),
            type="primary" if is_cur else "secondary",
            key=f"nav_step_{i}",
        )
    st.divider()
    if restored:
        st.caption("已恢复上次进度")
    if st.button("加载 LIC1019B 示例", use_container_width=True):
        load_example()
    if not st.session_state.get("_confirm_new_proj"):
        if st.button("新建项目（清空进度）", use_container_width=True):
            st.session_state["_confirm_new_proj"] = True
            st.rerun()
    else:
        st.warning("将清空当前数据、角色与评审进度，确定吗？")
        c_ok, c_cancel = st.columns(2)
        with c_ok:
            if st.button("确认清空", type="primary", use_container_width=True):
                new_project()
        with c_cancel:
            if st.button("取消", use_container_width=True):
                st.session_state["_confirm_new_proj"] = False
                st.rerun()

step = st.session_state.step


# ---------------------------------------------------------------------------
# step 1: data
# ---------------------------------------------------------------------------

if step == 1:
    st.subheader("① 数据准备：上传数据与工艺资料")
    st.markdown(
        '<div class="small-note">系统不内置案例数据；可以上传任意装置的数据。'
        '第一次使用建议点左侧“加载 LIC1019B 示例”先跑通流程。</div>',
        unsafe_allow_html=True,
    )

    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("##### 1. 过程数据")
        st.caption("CSV / Parquet / Excel，需包含时间列和目标变量。")
        data_file = st.file_uploader("选择过程数据", type=["csv", "parquet", "xlsx", "xls"], key="up_data")
    with c2:
        st.markdown("##### 2. 点位表")
        st.caption("可选：位号、名称、单位、角色、允许滞后。")
        point_file = st.file_uploader("选择点位表", type=["csv", "xlsx", "xls"], key="up_points")
    with c3:
        st.markdown("##### 3. 工艺资料")
        st.caption("P&ID / DCS 截图 / POU 组态，支持多个文件。")
        process_files = st.file_uploader("选择工艺资料", accept_multiple_files=True, key="up_docs")

    if st.button("开始数据检查", type="primary", use_container_width=True, disabled=data_file is None):
        try:
            df = read_table(data_file, data_file.name)
            tcol = engine.find_time_column(df)
            st.session_state.raw_df = df
            try:
                safe = Path(data_file.name).name
                data_file.seek(0)
                dest = UPLOADS / safe
                dest.write_bytes(data_file.read())
                st.session_state.data_path = str(dest)
            except Exception:
                pass
            st.session_state.time_col = tcol
            st.session_state.project_name = Path(data_file.name).stem
            if point_file is not None:
                try:
                    st.session_state.points = read_table(point_file, point_file.name)
                except Exception as e:
                    st.warning(f"点位表读取失败：{e}")
            for f in process_files or []:
                safe = Path(f.name).name
                (UPLOADS / safe).write_bytes(f.getbuffer())
            reset_analysis()
            if tcol is None:
                st.warning("已读取数据，但未自动识别时间列。请在下方手动选择时间列。")
            else:
                st.success(f"读取成功：{df.shape[0]:,} 行 × {df.shape[1]} 列；时间列：{tcol}")
        except Exception as e:
            st.error(f"数据读取失败：{e}")

    if st.session_state.raw_df is not None:
        df = _normalize_time_index(st.session_state.raw_df)
        st.session_state.raw_df = df
        if st.session_state.time_col is None:
            auto_time = engine.find_time_column(df)
            if auto_time is not None:
                st.session_state.time_col = auto_time
        st.divider()
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("行数", f"{len(df):,}")
        m2.metric("列数", len(df.columns))
        m3.metric("时间列", st.session_state.time_col or "未识别")
        m4.metric("数值列", len(current_numeric_columns()))

        st.markdown("##### 时间列确认")
        options = [str(c) for c in df.columns]
        default_idx = options.index(st.session_state.time_col) if st.session_state.time_col in options else 0
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        with c1:
            picked = st.selectbox("用于时间对齐的列", options, index=default_idx, key="time_col_pick")
        with c2:
            if st.button("确认时间列", type="primary", use_container_width=True):
                st.session_state.time_col = picked
                reset_analysis()
                st.success(f"时间列已设为：{picked}")
                st.rerun()
        if st.session_state.time_col is None:
            st.error("尚未确认时间列，确认后才能进入下一步。")

        st.dataframe(df.head(12), use_container_width=True, height=260)
        if st.button("进入下一步：工艺先验", type="primary", disabled=st.session_state.time_col is None):
            go(2)


# ---------------------------------------------------------------------------
# step 2: process prior
# ---------------------------------------------------------------------------

elif step == 2:
    st.subheader("② 工艺先验：目标与变量角色")
    df = st.session_state.raw_df
    if df is None:
        st.warning("请先在第①步加载数据。")
    else:
        num_cols = current_numeric_columns()
        if not num_cols:
            st.error("没有可用的数值列。")
        else:
            c1, c2 = st.columns([2, 1])
            with c1:
                default_target = st.session_state.target if st.session_state.target in num_cols else num_cols[0]
                target = st.selectbox("目标变量", num_cols, index=num_cols.index(default_target))
            with c2:
                st.metric("候选变量", len([c for c in num_cols if c != target]))

            # ---- 工艺口径核对（可选：发现到配置文件才出现） ----
            priors = discover_process_priors()
            up_prior = st.file_uploader("可选：上传工艺配置文件（yaml；nodes 段含 tag/role 即生效）",
                                        type=["yaml", "yml"], key="prior_yaml")
            if up_prior is not None:
                try:
                    import yaml as _yaml
                    got = normalize_process_prior(_yaml.safe_load(up_prior.read()), up_prior.name)
                    if got:
                        st.session_state["uploaded_prior"] = got
                    else:
                        st.warning("该 yaml 不含 nodes[tag/role]，未作为工艺先验使用。")
                except Exception as e:
                    st.warning(f"yaml 解析失败：{e}")
            if st.session_state.get("uploaded_prior"):
                priors = [st.session_state["uploaded_prior"]] + priors
            if priors:
                st.markdown("##### 工艺口径核对（工艺文件 vs 页面角色）")
                labels = [Path(q["source"]).name for q in priors]
                pick = st.selectbox("使用的工艺配置文件", labels, key="prior_pick") if len(labels) > 1 else labels[0]
                pc = priors[labels.index(pick)] if len(labels) > 1 else priors[0]
                st.session_state["active_prior"] = pc
                st.caption(f"来源：{pc['source']}；节点 {len(pc['roles'])} 个，"
                           f"禁止边 {len(pc['forbidden'])} 条，控制边 {len(pc['control'])} 条")
                cmp_rows = []
                for tag, yrole in pc["roles"].items():
                    if tag == target:
                        cmp_rows.append({"位号": tag, "工艺文件": "目标",
                                         "当前角色": "目标", "判定": "✅ 一致"})
                    elif tag not in num_cols:
                        cmp_rows.append({"位号": tag, "工艺文件": role_label(yrole),
                                         "当前角色": "—（数据无此列）", "判定": "⚠ 缺列"})
                    else:
                        cur_key = st.session_state.roles.get(tag, "unused")
                        ok = cur_key == yrole
                        cmp_rows.append({"位号": tag, "工艺文件": role_label(yrole),
                                         "当前角色": role_label(cur_key),
                                         "判定": "✅ 一致" if ok else "❌ 冲突"})
                cmp_df = pd.DataFrame(cmp_rows)
                st.dataframe(cmp_df, use_container_width=True, hide_index=True, height=280)
                n_conf = int((cmp_df["判定"] == "❌ 冲突").sum())
                if n_conf:
                    st.warning(f"{n_conf} 个角色与工艺文件不一致；工艺口径优先，建议一键修正。")
                cA, cB = st.columns([1, 1.4])
                with cA:
                    if st.button("按工艺文件修正角色（推荐）", type="primary",
                                 use_container_width=True):
                        new_roles = {t: r for t, r in pc["roles"].items()
                                     if t != target and t in num_cols}
                        st.session_state.roles = new_roles
                        st.session_state.forbidden_edges = [tuple(x) for x in pc["forbidden"]]
                        st.session_state["prior_source"] = pc["source"]
                        st.session_state.pop("roles_editor", None)
                        log_rule_event(f"按工艺文件修正角色 {len(new_roles)} 个；"
                                       f"载入禁止边 {pc['forbidden']}")
                        save_state()
                        st.rerun()
                with cB:
                    st.caption("修正会同时载入禁止边/控制边，⑤校验自动拦截；"
                               "若选择保留页面设置，请在下表备注写明原因（随会话保存）。")
            else:
                st.caption("未检测到工艺配置文件：本步只需设置角色即可，③直接运行分析出图。"
                           "（工艺约束是可选增强，不是前置条件。）")

            st.markdown("##### 自动建议角色（可选）")
            st.caption("按位号后缀 + 领先/滞后相关给建议；建议是什么角色就填入什么角色。")
            if st.button("根据数据自动建议角色", use_container_width=True):
                try:
                    st.session_state.role_suggestions = engine.suggest_roles(
                        df, target, time_col=st.session_state.time_col
                    )
                    st.session_state.role_suggestions_target = target
                except Exception as e:
                    st.error(f"角色建议失败：{e}")
            sug = st.session_state.get("role_suggestions")
            if sug is not None and st.session_state.get("role_suggestions_target") == target:
                st.dataframe(sug[["变量", "建议角色", "置信度", "依据"]],
                             use_container_width=True, hide_index=True, height=240)
                apply_rows = sug[sug["role"] != "target"]
                if len(apply_rows):
                    if st.button("应用建议到角色表", use_container_width=True):
                        st.session_state.roles = {
                            str(r["变量"]): str(r["role"])
                            for _, r in apply_rows.iterrows()
                        }
                        # data_editor keeps its own widget state under this key;
                        # drop it so the role table re-renders from the new roles.
                        st.session_state.pop("roles_editor", None)
                        save_state()
                        st.rerun()

            if st.session_state.get("_roles_editor_target") != target:
                st.session_state.pop("roles_editor", None)
                st.session_state["_roles_editor_target"] = target

            st.markdown("##### 变量角色")
            st.caption("角色会约束方向：下游/控制变量不能作为已确认父节点；上游变量可沿先验路径进入图。")
            if not st.session_state.roles and not st.session_state.prior_edges:
                st.warning("仅凭数据表只能得到线性/神经的统计候选，不能确定工艺上下游。"
                           "请先设角色（或按上方工艺文件一键修正），或上传点位表/P&ID/先验边表。")
            elif st.session_state.roles and all(v == "upstream" for v in st.session_state.roles.values()):
                st.warning("当前所有变量都是“上游”。如果这是默认值而不是工艺判断，"
                           "请重新区分直接父节点/下游/控制变量，否则角色纠偏无从判断。")
            rows = []
            for c in [x for x in num_cols if x != target]:
                rows.append({
                    "变量": c,
                    "角色": role_label(st.session_state.roles.get(c, "unused")),
                    "允许滞后下限": 1,
                    "允许滞后上限": 60,
                    "备注": "",
                })
            roles_df = pd.DataFrame(rows)
            edited = st.data_editor(
                roles_df,
                use_container_width=True,
                hide_index=True,
                num_rows="fixed",
                column_config={
                    "角色": st.column_config.SelectboxColumn("角色", options=[x for x in role_options() if x not in {"目标"}], required=True),
                    "允许滞后下限": st.column_config.NumberColumn("允许滞后下限(min)", min_value=0, step=1),
                    "允许滞后上限": st.column_config.NumberColumn("允许滞后上限(min)", min_value=0, step=1),
                    "备注": st.column_config.TextColumn("备注"),
                },
                key="roles_editor",
            )

            with st.expander("可选：上传工艺先验边表（CSV）", expanded=False):
                st.caption("列建议：src,dst,lag_low,lag_high,edge_type,reason。先验边会作为“工艺声明边”进入候选表，"
                           "缺数据证据时降级观察（needs_data）。")
                prior_file = st.file_uploader("工艺先验边表", type=["csv"], key="prior_csv")
                if prior_file is not None:
                    try:
                        p = read_table(prior_file, prior_file.name)
                        st.session_state.prior_edges = p.to_dict(orient="records")
                        st.success(f"已读取 {len(p)} 条先验边")
                    except Exception as e:
                        st.warning(f"先验边表读取失败：{e}")
                if st.session_state.prior_edges:
                    st.dataframe(pd.DataFrame(st.session_state.prior_edges), use_container_width=True, height=180)

            c1, c2, c3 = st.columns([1, 1, 2])
            with c1:
                if st.button("保存工艺先验", type="primary", use_container_width=True):
                    roles = {}
                    for _, r in edited.iterrows():
                        k = role_key(r["角色"])
                        if k != "unused":
                            roles[r["变量"]] = k
                    st.session_state.target = target
                    st.session_state.roles = roles
                    _pc = st.session_state.get("active_prior")
                    if _pc:
                        _mismatch = [
                            f"{t}: 文件={role_label(_pc['roles'][t])} 页面={role_label(roles.get(t, 'unused'))}"
                            for t in _pc["roles"]
                            if t != target and t in num_cols and roles.get(t, "unused") != _pc["roles"][t]
                        ]
                        if _mismatch:
                            log_rule_event("保存角色时与工艺文件不一致：" + "；".join(_mismatch))
                    reset_analysis()
                    st.success(f"已保存：目标 {target}，{len(roles)} 个变量有角色。")
            with c2:
                if st.button("清空全部角色", use_container_width=True):
                    st.session_state.roles = {}
                    st.session_state.pop("roles_editor", None)
                    save_state()
                    st.rerun()
            with c3:
                if st.session_state.roles:
                    counts = pd.Series(list(st.session_state.roles.values())).value_counts()
                    st.caption("角色分布：" + " · ".join(f"{role_label(k)} {v}" for k, v in counts.items()))

            if st.session_state.roles:
                st.divider()
                if st.button("进入因果图构建", type="primary"):
                    go(3)


# ---------------------------------------------------------------------------
# step 3: build evidence
# ---------------------------------------------------------------------------

elif step == 3:
    st.subheader("③ 因果图构建：证据计算（线性 / 神经 / PCMCI）")
    st.markdown(
        '<div class="small-note">工艺约束（角色、禁止边、控制边）已在②步就位，本步只算数据证据。'
        '三种证据流可任选组合，合并进候选边表后供④工艺评审；候选层会按工艺角色做方向核对与降级。</div>',
        unsafe_allow_html=True,
    )
    df = st.session_state.raw_df
    if df is None:
        st.warning("请先在第①步加载数据。")
    elif not st.session_state.roles:
        st.warning("请先在第②步保存工艺先验。")
    else:
        methods_sel = st.pills(
            "证据流（可多选，取并集进候选表）",
            ["线性 Granger", "神经 Granger", "PCMCI"],
            selection_mode="multi",
            default=["线性 Granger"],
            key="step3_methods_pills",
            help="勾几个跑几个；候选表取并集。PCMCI 首次运行较慢（条件独立检验 + 折稳定性）。",
        ) or []
        if not methods_sel:
            st.warning("请至少选择一种证据流。")

        c1, c2, c3, c4 = st.columns([1, 1.15, 1, 1])
        with c1:
            freq_min = st.selectbox(
                "重采样步长",
                [1, 5, 10],
                index=1,
                format_func=lambda x: f"{x} min",
                help="将原始高频时序按固定步长重采样对齐；步长越大速度越快，但会损失短滞后细节。",
            )
        with c2:
            # 上限按"窗口分钟数"约束（默认 180 min），随重采样自适应换算为点数，
            # 避免 1 min 采样时 36 点的死上限把 60 min 窗口拦在门外。
            LAG_WINDOW_MAX_MIN = 180
            lag_points_cap = max(4, LAG_WINDOW_MAX_MIN // int(freq_min))
            max_lag = st.number_input(
                "最大滞后（点数）",
                min_value=2,
                max_value=lag_points_cap,
                value=12,
                step=1,
                help=f"真实滞后 = 点数 × {freq_min} min；当前窗口上限 {lag_points_cap * freq_min} min；"
                     f"引擎会自动截断至 样本量/20，防止过拟合。",
            )
        with c3:
            highpass = st.selectbox(
                "高通去漂移",
                [0, 5, 10, 20],
                index=2,
                format_func=lambda x: "关闭" if x == 0 else f"{x} h",
                help="滤除周期长于该小时数的慢趋势漂移（如昼夜/班次缓变），减少虚假相关；选“关闭”则保留原始趋势。",
            )
        with c4:
            folds = st.selectbox(
                "交叉验证折数",
                [2, 3, 5],
                index=1,
                help="按时间切分多折评估稳定性（如 3 折有 2 折显著则稳定性=0.67）；折数越多耗时越长。",
            )

        st.caption(
            f"滞后窗口：**{max_lag * freq_min} min**（{max_lag} 点 × {freq_min} min） · "
            f"原始数据：**{len(st.session_state.raw_df):,} 行**"
        )
        _use_linear = "线性 Granger" in methods_sel
        _use_neural = "神经 Granger" in methods_sel
        _use_pcmci = "PCMCI" in methods_sel

        # 方法专属参数：仅勾选对应方法时展示，默认保持与历史缓存一致
        seeds = 2
        quick = True
        if _use_neural or _use_pcmci:
            with st.container(border=True):
                st.caption("已选方法专属参数")
                if _use_neural:
                    nc1, nc2 = st.columns([1, 1.5], vertical_alignment="center")
                    with nc1:
                        seeds = st.selectbox(
                            "神经 seed 数",
                            [1, 2, 3],
                            index=1,
                            help="每个交叉验证折内重复训练的随机种子数，越大越稳但耗时线性增加。",
                        )
                    with nc2:
                        quick = st.checkbox(
                            "神经快速模式（少 epoch）",
                            value=True,
                            help="开启后减少每折训练 epoch 数（80 vs 140），适合快速探索。",
                        )
                if _use_pcmci:
                    st.caption(
                        "PCMCI 配置：ParCorr 线性偏相关检验 · α_PC = 0.05 · α_MCI = 0.01 · "
                        "条件集上限 2/1 · 最多 6,000 点子样本。"
                    )

        # ---- 运行历史（内容寻址缓存，恢复不重算）----
        _hist = list_run_history()
        run_btn_col, hist_hint_col = st.columns([2, 1], vertical_alignment="center")
        with run_btn_col:
            run_clicked = st.button(
                "运行分析",
                type="primary",
                use_container_width=True,
                disabled=not methods_sel,
            )
        with hist_hint_col:
            st.caption(f"已缓存 **{len(_hist)}** 次运行，参数一致时秒开。")

        if _hist:
            with st.expander(f"运行历史（已缓存 {len(_hist)} 次，恢复不重算）", expanded=False):
                _labels = [h["label"] for h in _hist]
                _pick = st.selectbox("选择一次运行", _labels, key="hist_pick")
                if st.button("恢复该次结果", use_container_width=True):
                    _cached = load_run_cache_dir(_hist[_labels.index(_pick)]["dir"])
                    if _cached is None:
                        st.warning("该缓存读取失败，请重新运行一次。")
                    else:
                        st.session_state.evidence = _cached["evidence"]
                        st.session_state.candidate = _cached["candidate"]
                        st.session_state.run_meta = _cached["meta"]
                        st.session_state.last_methods = _cached["meta"].get("methods", [])
                        st.session_state.cache_hit = _cached["meta"].get("created_at", "")
                        for _k, _v in {"validation": None, "validation_done": False,
                                       "locked": False, "run_dir": None}.items():
                            st.session_state[_k] = _v
                        try:
                            _prep = engine.prepare_data(
                                df, target=st.session_state.target,
                                time_col=st.session_state.time_col,
                                freq_min=int(_cached["meta"].get("freq_min", 5)),
                                highpass_hours=float(_cached["meta"].get("highpass_hours", 0) or 0),
                            )
                            st.session_state.prep = _prep
                            st.session_state.quality = _prep.quality
                        except Exception:
                            pass
                        save_state()
                        st.rerun()

        if run_clicked:
            # 只失效校验/锁定，不清证据——缓存负责复用
            for _k, _v in {"validation": None, "validation_done": False,
                           "locked": False, "run_dir": None,
                           "workflow_done": False, "finish_error": False}.items():
                st.session_state[_k] = _v
            t0 = time.time()
            _ckey = run_cache_key(
                st.session_state.get("data_path"), st.session_state.target,
                st.session_state.roles, st.session_state.prior_edges,
                freq_min, max_lag, highpass, folds, seeds, quick, methods_sel,
            )
            _hit = load_run_cache(_ckey)
            if _hit is not None:
                try:
                    _prep = engine.prepare_data(
                        df, target=st.session_state.target,
                        time_col=st.session_state.time_col,
                        freq_min=freq_min, highpass_hours=highpass,
                    )
                    st.session_state.prep = _prep
                    st.session_state.quality = _prep.quality
                except Exception:
                    pass
                st.session_state.evidence = _hit["evidence"]
                st.session_state.candidate = _hit["candidate"]
                st.session_state.run_meta = _hit["meta"]
                st.session_state.last_methods = _hit["meta"].get("methods", [])
                st.session_state.cache_hit = _hit["meta"].get("created_at", "")
                save_state()
            else:
                st.session_state.cache_hit = ""
                try:
                    with st.status("正在准备数据…", expanded=True) as status:
                        status.write("清洗、重采样、对齐…")
                        prep = engine.prepare_data(
                            df, target=st.session_state.target, time_col=st.session_state.time_col,
                            freq_min=freq_min, highpass_hours=highpass,
                            progress=status.write,
                        )
                        st.session_state.prep = prep
                        st.session_state.quality = prep.quality
                        status.write(f"有效样本：{len(prep.data):,} 行 × {len(prep.columns)} 列；hash={prep.data_hash[:20]}…")

                        evidence_parts = []
                        methods = []
                        if _use_linear:
                            status.write("运行线性条件 Granger…")
                            focus = {st.session_state.target}
                            focus |= {e.get("dst") for e in st.session_state.prior_edges
                                      if e.get("dst") in prep.columns}
                            status.write("边目标：主目标 + 先验路径中间变量（不是多个最终目标）")
                            lin = engine.linear_granger(prep, max_lag=max_lag, folds=folds,
                                                        focus_nodes=focus, progress=status.write)
                            evidence_parts.append(lin)
                            methods.append("linear")
                        if _use_neural:
                            status.write("运行神经 Granger（MLP + 置换重要性，含 Top-5 逐阶滞后）…")
                            neu, metrics = engine.neural_granger(
                                prep, max_lag=max_lag, folds=min(3, folds), seeds=seeds,
                                epochs=80 if quick else 140, patience=10 if quick else 15,
                                lag_topk=5,
                                lag_exclude=[c for c, role in st.session_state.roles.items()
                                             if role in {"downstream", "control_mv"}],
                                progress=status.write,
                            )
                            evidence_parts.append(neu)
                            methods.append("neural")
                            st.session_state["neural_metrics"] = metrics
                        if _use_pcmci:
                            import methods_pcmci
                            status.write("运行 PCMCI（ParCorr，条件集上限 2/1，6k 点子样本 + 3 折稳定性）…")
                            pcm, pcm_metrics = methods_pcmci.pcmci_evidence(
                                prep, max_lag=max_lag, folds=min(3, folds),
                                alpha_pc=0.05, alpha_mci=0.01, ci_test="parcorr",
                                max_conds_dim=2, max_conds_py=1, max_conds_px=1,
                                max_points=6000, progress=status.write,
                            )
                            evidence_parts.append(pcm)
                            methods.append("pcmci")
                            st.session_state["pcmci_metrics"] = pcm_metrics

                        evidence = pd.concat(evidence_parts, ignore_index=True) if evidence_parts else pd.DataFrame()
                        # 单选 → 只装该法证据；多选 → 并集（先验边只在多选时并入）
                        if len(methods_sel) == 1 and len(evidence):
                            _only = {"线性 Granger": "linear", "神经 Granger": "neural",
                                     "PCMCI": "pcmci"}[methods_sel[0]]
                            graph_evidence = evidence[evidence["method"] == _only]
                            graph_prior = []
                        else:
                            graph_evidence = evidence
                            graph_prior = st.session_state.prior_edges
                        candidate = engine.build_candidate_edges(
                            prep, st.session_state.roles, graph_evidence,
                            prior_edges=graph_prior,
                            forbidden_edges=st.session_state.forbidden_edges,
                        )
                        # 工艺约束层后处理（原 v2 方法位）：禁止边剔除、角色冲突降级、先验无证据降级
                        candidate, conflicts, prior_only = postprocess_candidate(
                            candidate, st.session_state.roles, st.session_state.target,
                            st.session_state.forbidden_edges,
                        )
                        st.session_state.role_conflicts = conflicts
                        st.session_state.prior_only_edges = prior_only
                        st.session_state.evidence = evidence
                        st.session_state.candidate = candidate
                        st.session_state.last_methods = methods
                        st.session_state.run_meta = {
                            "method": " + ".join(methods_sel) if methods_sel else "未选择",
                            "freq_min": freq_min, "max_lag": max_lag,
                            "highpass_hours": highpass, "folds": folds, "seeds": seeds,
                            "elapsed_sec": round(time.time() - t0, 1),
                            "n_evidence": len(evidence), "n_candidate": len(candidate),
                            "methods": methods,
                        }
                        status.update(label=f"完成：{len(evidence)} 条证据，{len(candidate)} 条候选边，"
                                            f"{time.time()-t0:.1f}s", state="complete")

                    # 写入内容寻址缓存（键已含数据指纹/参数/角色/engine hash）
                    _meta = dict(st.session_state.run_meta)
                    _meta.update({
                        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "data_hash": getattr(prep, "data_hash", ""),
                        "quality": st.session_state.quality,
                        "methods": methods,
                    })
                    save_run_cache(_ckey, _meta, evidence, candidate)
                except Exception as e:
                    st.exception(e)

        if st.session_state.evidence is not None:
            ev = st.session_state.evidence
            cand = st.session_state.candidate
            st.divider()
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("原始证据条数", len(ev))
            m2.metric("候选边（合并去重后）", len(cand))
            m3.metric("目标变量", st.session_state.target)
            _elapsed = (st.session_state.run_meta or {}).get("elapsed_sec", 0)
            m4.metric("记录计算耗时", f"{_elapsed} s")
            _hit_ts = st.session_state.get("cache_hit")
            if _hit_ts:
                st.caption(f"♻ 命中运行缓存（{_hit_ts} 计算，本次秒开恢复）；换参数或改角色后才会重算。")

            _conf = sorted(set(st.session_state.get("role_conflicts") or []))
            _audit = role_direction_audit(st.session_state.evidence,
                                          st.session_state.roles,
                                          st.session_state.target)
            if _conf or _audit:
                with st.expander(f"⚠ 角色-数据方向核对（冲突 {len(_conf)} 条 / 可疑 {len(_audit)} 条）",
                                 expanded=True):
                    if _conf:
                        st.markdown("**候选边与工艺角色冲突（已自动降级观察）：**")
                        for x in _conf:
                            st.write("- " + x)
                    if _audit:
                        st.markdown("**数据方向与工艺角色不一致（未进候选，供核对）：**")
                        for x in _audit[:20]:
                            st.write("- " + x)
                        st.caption("若是自动建议角色造成的误判，回②步改角色后重跑；"
                                   "无工艺文件时以你的角色表为准。")

            g_head, g_mode = st.columns([2.6, 1.4], vertical_alignment="center")
            with g_head:
                st.markdown("##### 候选因果图")
            with g_mode:
                view_mode = st.segmented_control(
                    "图形模式",
                    ["交互图", "静态高清图"],
                    default="交互图",
                    selection_mode="single",
                    label_visibility="collapsed",
                    key="step3_graph_view",
                ) or "交互图"

            _gtitle = f"{st.session_state.project_name} · {(st.session_state.run_meta or {}).get('method', '')}"
            if len(cand) == 0:
                st.info("暂无候选边可绘制。")
            elif view_mode == "交互图":
                _html_graph = graph_viz.render_interactive_graph_html(
                    cand,
                    st.session_state.target,
                    roles=st.session_state.roles,
                    title=_gtitle,
                )
                components.html(_html_graph, height=630, scrolling=False)
            else:
                png = graph_viz.draw_graph_clean(
                    cand,
                    st.session_state.target,
                    ROOT / "outputs" / "candidate_graph.png",
                    roles=st.session_state.roles,
                    title=_gtitle,
                )
                if png and png.exists():
                    st.image(str(png), use_container_width=True)
                else:
                    detail = getattr(engine, "LAST_DRAW_ERROR", "") or "matplotlib/networkx 未安装"
                    st.warning(f"图预览失败：{detail}")

            st.caption(
                f"当前视图 =「{(st.session_state.run_meta or {}).get('method', '')}」的候选边；"
                "上方调整证据流后点“运行分析”可切换或合并，命中缓存时秒开不重算。"
            )

            tabs = st.tabs(["候选边", "证据明细", "数据质量", "工艺拓扑"])
            with tabs[0]:
                if len(cand):
                    show = pd.DataFrame({
                        "边编号": cand["edge_id"].astype(str),
                        "源变量": cand["src"].astype(str),
                        "目标变量": cand["dst"].astype(str),
                        "边类型": cand["edge_type"].map(lambda x: EDGE_TYPE_CN.get(str(x), str(x))),
                        "证据来源": cand["method_sources"].map(_cn_methods),
                        "滞后区间": [
                            _fmt_lag_range(lo, hi)
                            for lo, hi in zip(cand["lag_low"], cand["lag_high"])
                        ],
                    })
                    col_cfg: dict[str, Any] = {}
                    for raw_col, cn_col in [
                        ("linear_score", "线性ΔR²"),
                        ("linear_stability", "线性稳定性"),
                        ("neural_score", "神经ΔMSE"),
                        ("pcmci_score", "PCMCI强度"),
                    ]:
                        if raw_col in cand.columns and cand[raw_col].notna().any():
                            show[cn_col] = pd.to_numeric(cand[raw_col], errors="coerce")
                            col_cfg[cn_col] = st.column_config.NumberColumn(cn_col, format="%.4f")
                    if "importance" in cand.columns and cand["importance"].notna().any():
                        show["综合重要性"] = pd.to_numeric(cand["importance"], errors="coerce")
                        col_cfg["综合重要性"] = st.column_config.NumberColumn("综合重要性", format="%.4f")
                    st.dataframe(show, use_container_width=True, hide_index=True, height=340, column_config=col_cfg)
                else:
                    st.info("没有候选边，请检查阈值或角色设置。")
            with tabs[1]:
                if len(ev):
                    ev_show = pd.DataFrame({
                        "方法": ev["method"].map(lambda x: METHOD_CN.get(str(x).lower(), str(x))),
                        "源变量": ev["src"].astype(str),
                        "目标变量": ev["dst"].astype(str),
                        "强度分数": pd.to_numeric(ev["score"], errors="coerce"),
                        "稳定性": pd.to_numeric(ev["stability"], errors="coerce"),
                        "最佳滞后(min)": pd.to_numeric(ev["lag_point"], errors="coerce"),
                        "滞后区间": [
                            _fmt_lag_range(lo, hi)
                            for lo, hi in zip(ev["lag_low"], ev["lag_high"])
                        ],
                        "p值": pd.to_numeric(ev["p_value"], errors="coerce"),
                    })
                    st.dataframe(
                        ev_show,
                        use_container_width=True,
                        hide_index=True,
                        height=340,
                        column_config={
                            "强度分数": st.column_config.NumberColumn("强度分数", format="%.4f"),
                            "稳定性": st.column_config.NumberColumn("稳定性", format="%.3f"),
                            "最佳滞后(min)": st.column_config.NumberColumn("最佳滞后(min)", format="%.0f"),
                            "p值": st.column_config.NumberColumn("p值", format="%.4f"),
                        },
                    )
            with tabs[2]:
                st.json(st.session_state.quality or {})
            with tabs[3]:
                st.caption("仅由②步角色表生成（无统计强度）：谁按工艺应当影响谁，用于评审开场对照。")
                tgt = st.session_state.target
                topo_rows = []
                for var, role in st.session_state.roles.items():
                    if var == tgt:
                        continue
                    if role == "upstream":
                        topo_rows.append({"src": var, "dst": tgt, "edge_type": "process"})
                    elif role == "downstream":
                        topo_rows.append({"src": tgt, "dst": var, "edge_type": "downstream"})
                    elif role == "control_mv":
                        topo_rows.append({"src": tgt, "dst": var, "edge_type": "control"})
                if topo_rows:
                    tdf = pd.DataFrame(topo_rows)
                    tdf.insert(0, "edge_id", [f"T{i:03d}" for i in range(1, len(tdf) + 1)])
                    tdf["review_status"] = "观察"
                    for col in ("lag_low", "lag_high", "importance", "linear_score", "neural_score"):
                        tdf[col] = np.nan
                    tp = graph_viz.draw_graph_clean(
                        tdf, tgt, ROOT / "outputs" / "process_topology.png",
                        roles=st.session_state.roles,
                        title="工艺拓扑（角色表，无强度）",
                    )
                    if tp and tp.exists():
                        st.image(str(tp), use_container_width=True)
                    else:
                        st.warning(f"拓扑图绘制失败：{getattr(engine, 'LAST_DRAW_ERROR', '') or '未知原因'}")
                else:
                    st.info("角色表为空，无法生成工艺拓扑。")

# ---------------------------------------------------------------------------
# step 4: review
# ---------------------------------------------------------------------------

elif step == 4:
    st.subheader("④ 工艺评审：逐条确认/修改")
    cand = st.session_state.candidate
    if cand is None or len(cand) == 0:
        st.warning("请先在第③步生成候选边。")
    else:
        target_name = st.session_state.target
        process = cand[cand["edge_type"] == "process"]
        parent_edges = process[process["dst"] == target_name]
        middle_edges = process[process["dst"] != target_name]
        side_edges = cand[cand["edge_type"].isin(["downstream", "control"])]
        c1, c2, c3, c4, c5 = st.columns([1.2, 1, 1, 1, 1])
        with c1:
            filt = st.selectbox("筛选", ["全部", "待评审", "已确认", "观察", "剔除", "补数据", "下游边", "控制边"])
        with c2:
            st.metric("候选边总数", len(cand))
        with c3:
            st.metric("指向目标的父节点边", len(parent_edges))
        with c4:
            st.metric("中间链路边", len(middle_edges))
        with c5:
            st.metric("下游/控制边", len(side_edges))
        st.caption("候选边 = 指向目标的父节点边 + 中间链路边 + 下游/控制边；父节点边包含直接父节点和上游/间接父节点。")

        show = cand.copy()
        if filt != "全部":
            show = show[show["review_status"] == filt]
        show = show.reset_index(drop=True)
        display = pd.DataFrame({
            "边编号": show["edge_id"].astype(str),
            "源变量": show["src"].astype(str),
            "目标变量": show["dst"].astype(str),
            "边类型": show["edge_type"].astype(str),
            "关系": show["relationship"].fillna("").astype(str),
            "线性ΔR²": pd.to_numeric(show["linear_score"], errors="coerce"),
            "线性稳定性": pd.to_numeric(show["linear_stability"], errors="coerce"),
            "神经ΔMSE": pd.to_numeric(show["neural_score"], errors="coerce"),
            "PCMCI强度": pd.to_numeric(show.get("pcmci_score", pd.Series(index=show.index, dtype=float)), errors="coerce"),
            "滞后下限": pd.to_numeric(show["lag_low"], errors="coerce"),
            "滞后上限": pd.to_numeric(show["lag_high"], errors="coerce"),
            "重要性": pd.to_numeric(show["importance"], errors="coerce"),
            "评审状态": show["review_status"].fillna("待评审").astype(str),
            "评审人": show["reviewer"].fillna("").astype(str),
            "工艺意见": show["comment"].fillna("").astype(str),
        })

        st.markdown("##### 批量操作")
        st.caption("先在上方筛选（例如“待评审”），再批量设置状态；批量只改状态和评审人，不改滞后。")
        b1, b2, b3, b4 = st.columns([1.2, 1.2, 1.1, 0.9], vertical_alignment="bottom")
        with b1:
            batch_status = st.selectbox("批量设为", engine.REVIEW_LABELS, index=1, key="batch_status")
        with b2:
            batch_scope = st.selectbox("范围", ["当前筛选全部", "仅高置信候选"], key="batch_scope")
        with b3:
            batch_reviewer = st.text_input("批量评审人", key="batch_reviewer", placeholder="例如：工艺-张")
        with b4:
            apply_batch = st.button("批量应用", type="primary", use_container_width=True)
        if apply_batch:
            if batch_scope == "仅高置信候选":
                target_name = st.session_state.target
                chosen = show[
                    (show["edge_type"] == "process")
                    & (show["dst"] == target_name)
                    & (pd.to_numeric(show["linear_score"], errors="coerce") >= 0.02)
                    & (pd.to_numeric(show["linear_stability"], errors="coerce") >= 0.8)
                ]
            else:
                chosen = show
            if len(chosen) == 0:
                st.warning("当前范围内没有可批量应用的边。")
            else:
                for eid in chosen["edge_id"].tolist():
                    idx = cand.index[cand["edge_id"] == eid]
                    if len(idx) == 0:
                        continue
                    i = idx[0]
                    cand.at[i, "review_status"] = effective_review_status(
                        str(cand.at[i, "edge_type"]), batch_status
                    )
                    if batch_reviewer.strip():
                        cand.at[i, "reviewer"] = batch_reviewer.strip()
                    cand.at[i, "review_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                st.session_state.candidate = cand
                st.session_state.review_rev += 1
                st.success(f"已批量设置 {len(chosen)} 条边为“{batch_status}”。")
                save_state()
                st.rerun()

        with st.form("review_form"):
            edited = st.data_editor(
                display,
                use_container_width=True,
                hide_index=True,
                num_rows="fixed",
                column_config={
                    "线性ΔR²": st.column_config.NumberColumn("线性ΔR²", format="%.4f", disabled=True),
                    "线性稳定性": st.column_config.NumberColumn("线性稳定性", format="%.2f", disabled=True),
                    "神经ΔMSE": st.column_config.NumberColumn("神经ΔMSE", format="%.4f", disabled=True),
                    "PCMCI强度": st.column_config.NumberColumn("PCMCI强度", format="%.4f", disabled=True),
                    "滞后下限": st.column_config.NumberColumn("滞后下限(min)", min_value=0, step=1),
                    "滞后上限": st.column_config.NumberColumn("滞后上限(min)", min_value=0, step=1),
                    "重要性": st.column_config.NumberColumn("重要性", format="%.4f", disabled=True),
                    "评审状态": st.column_config.SelectboxColumn("评审状态", options=engine.REVIEW_LABELS, required=True),
                    "评审人": st.column_config.TextColumn("评审人"),
                    "工艺意见": st.column_config.TextColumn("工艺意见", width="large"),
                },
                key=f"review_editor_{st.session_state.review_rev}",
            )
            c1, c2, c3 = st.columns([1, 1, 2])
            with c1:
                save = st.form_submit_button("保存评审", type="primary", use_container_width=True)
            with c2:
                confirm_strong = st.form_submit_button("确认高置信", use_container_width=True)
            with c3:
                st.caption("“保存评审”只写回当前筛选表；未保存的修改不会生效。")

        if save or confirm_strong:
            target = st.session_state.target
            for _, r in edited.iterrows():
                idx = cand.index[cand["edge_id"] == r["边编号"]]
                if len(idx) == 0:
                    continue
                i = idx[0]
                if save:
                    cand.at[i, "review_status"] = effective_review_status(
                        str(cand.at[i, "edge_type"]), r["评审状态"]
                    )
                    cand.at[i, "lag_low"] = pd.to_numeric(r["滞后下限"], errors="coerce")
                    cand.at[i, "lag_high"] = pd.to_numeric(r["滞后上限"], errors="coerce")
                    cand.at[i, "reviewer"] = str(r["评审人"] or "")
                    cand.at[i, "comment"] = str(r["工艺意见"] or "")
                    cand.at[i, "review_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if confirm_strong:
                    if (r["边类型"] == "process" and r["目标变量"] == target
                            and pd.notna(r["线性ΔR²"]) and float(r["线性ΔR²"]) >= 0.02
                            and pd.notna(r["线性稳定性"]) and float(r["线性稳定性"]) >= 0.8):
                        cand.at[i, "review_status"] = "已确认"
            st.session_state.candidate = cand
            st.session_state.review_rev += 1
            st.success("已保存。刷新表格后可继续修改。")
            save_state()
            st.rerun()

        st.divider()
        c1, c2 = st.columns(2)
        with c1:
            if st.button("进入校验锁定", type="primary", use_container_width=True):
                go(5)
        with c2:
            if st.button("返回修改候选图", use_container_width=True):
                go(3)


# ---------------------------------------------------------------------------
# step 5: validate / lock
# ---------------------------------------------------------------------------

elif step == 5:
    st.subheader("⑤ 校验与锁定")
    cand = st.session_state.candidate
    prep = st.session_state.prep
    if cand is None or prep is None:
        st.warning("请先完成第③步建图。")
    else:
        if st.button("运行校验", type="primary", use_container_width=True):
            with st.spinner("正在检查 DAG、禁止边、下游/控制父节点和滞后区间…"):
                issues = engine.validate_graph(cand, prep, st.session_state.roles, st.session_state.forbidden_edges)
            st.session_state.validation = issues
            st.session_state.validation_done = True
            st.toast(f"校验完成：{len(issues)} 条问题/提示")
        issues = st.session_state.validation or []
        errors = [x for x in issues if x["level"] == "error"]
        warnings = [x for x in issues if x["level"] == "warning"]
        if not st.session_state.validation_done:
            st.info("尚未校验。点击上方“运行校验”后会显示阻断项和提示项。")
        elif errors:
            st.error(f"发现 {len(errors)} 个阻断问题：")
            for x in errors:
                st.write(f"- `{x['code']}` {x['message']}")
            if warnings:
                st.warning(f"另有 {len(warnings)} 个提示：")
                for x in warnings[:20]:
                    st.write(f"- `{x['code']}` {x['message']}")
        elif warnings:
            st.warning(f"无阻断问题，但有 {len(warnings)} 个提示：")
            for x in warnings[:20]:
                st.write(f"- `{x['code']}` {x['message']}")
            st.success("校验通过：可以锁定，建议先确认上述提示。")
        else:
            st.success("校验通过：0 个阻断、0 个提示，可以锁定。")

        active = cand[cand["review_status"].isin(["已确认", "专家覆盖"])]
        confirmed_process = active[active["edge_type"] == "process"]
        confirmed_parents = confirmed_process[confirmed_process["dst"] == st.session_state.target]
        confirmed_middle = confirmed_process[confirmed_process["dst"] != st.session_state.target]
        confirmed_side = active[active["edge_type"].isin(["downstream", "control"])]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("已确认 process 边", len(confirmed_process))
        m2.metric("其中指向目标的父节点", len(confirmed_parents))
        m3.metric("中间链路边", len(confirmed_middle))
        m4.metric("下游/控制边", len(confirmed_side))

        can_lock = st.session_state.validation_done and len(active) > 0 and not errors
        if st.button("锁定图版本并导出", type="primary", disabled=not can_lock, use_container_width=True):
            version = f"v{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            run_dir = engine.make_dated_run_dir(DATA_STORE)
            files = engine.export_graph(
                prep, cand, st.session_state.roles, run_dir,
                graph_id=st.session_state.project_name or "causal_graph",
                version=version,
                missing_nodes=st.session_state.missing_nodes,
                manifest_extra={"methods": st.session_state.last_methods,
                                "run_meta": st.session_state.run_meta},
            )
            st.session_state.run_dir = str(run_dir)
            st.session_state.locked = True
            st.success(f"已锁定：{run_dir.name}")
            st.caption("已生成因果图、parents.csv、model_inputs.json 和审计文件。")

        if st.session_state.locked and st.session_state.run_dir:
            st.divider()
            st.markdown("##### 锁定结果")
            run_dir = Path(st.session_state.run_dir)
            if (run_dir / "parents.csv").exists():
                parents = pd.read_csv(run_dir / "parents.csv")
                st.dataframe(localize_parent_table(parents), use_container_width=True)
                st.caption("中文预览；下载的 parents.csv 仍保留英文字段名，供模型直接读取。")
            if st.button("进入模型导出", type="primary"):
                go(6)


# ---------------------------------------------------------------------------
# step 6: export
# ---------------------------------------------------------------------------

elif step == 6:
    st.subheader("⑥ 模型导出")
    run_dir = Path(st.session_state.run_dir) if st.session_state.run_dir else None
    if not run_dir or not run_dir.exists():
        st.warning("请先在第⑤步锁定图版本。")
    else:
        st.success(f"当前版本：{run_dir.name}")
        parents_path = run_dir / "parents.csv"
        model_inputs_path = run_dir / "model_inputs.json"
        model_ready_path = run_dir / "model_ready.json"
        backfilled = False
        if not model_ready_path.exists():
            new_mr, backfilled = ensure_model_ready(run_dir, st.session_state.get("data_path"))
            if new_mr is not None:
                model_ready_path = new_mr
        c1, c2, c3 = st.columns(3)
        c1.metric("因果父节点", len(pd.read_csv(parents_path)) if parents_path.exists() else 0)
        c2.metric("输出目录", run_dir.name)
        c3.metric("图版本", "已锁定")
        if backfilled:
            st.caption("旧版本没有 model_ready.json，已按 parents.csv / model_inputs.json 自动补生成。")

        if (run_dir / "graph.png").exists():
            st.markdown("##### 因果图")
            st.image(str(run_dir / "graph.png"), use_container_width=True)

        with st.expander("给模型训练（展开查看）", expanded=False):
            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**parents.csv**")
                st.caption("父节点 + 滞后窗口；训练脚本直接读这一张表。")
                with st.container(height=330, border=True):
                    if parents_path.exists():
                        parents = pd.read_csv(parents_path)
                        st.dataframe(localize_parent_table(parents).head(10),
                                     use_container_width=True, hide_index=True, height=280)
            with c2:
                st.markdown("**model_inputs.json**")
                st.caption("区分“因果父节点”和“预测特征”；推荐模型读取。")
                with st.container(height=330, border=True):
                    if model_inputs_path.exists():
                        mi = json.loads(model_inputs_path.read_text(encoding="utf-8"))
                        cp = mi.get("causal_parents", []) or []
                        pf = mi.get("predictive_features", []) or []
                        st.write("因果父节点：" + ("、".join(cp) if cp else "无"))
                        if pf:
                            pdf = pd.DataFrame(pf).rename(columns={"tag": "变量", "usage": "用途", "reason": "原因"})
                            st.dataframe(pdf, use_container_width=True, hide_index=True, height=150)

            b1, b2 = st.columns(2)
            with b1:
                if parents_path.exists():
                    st.download_button("下载 parents.csv", parents_path.read_bytes(),
                                       file_name="parents.csv", key="dl_parents_main", use_container_width=True)
            with b2:
                if model_inputs_path.exists():
                    st.download_button("下载 model_inputs.json", model_inputs_path.read_bytes(),
                                       file_name="model_inputs.json", key="dl_model_inputs_main", use_container_width=True)

            st.divider()
            st.markdown("**给大模型：model_ready.json**")
            if not model_ready_path.exists():
                st.warning("当前版本没有 model_ready.json。请用新版本重新锁定一次。")
            else:
                mr = json.loads(model_ready_path.read_text(encoding="utf-8"))
                c1, c2, c3 = st.columns(3)
                c1.metric("协变量数", mr.get("n_covariates", 0))
                c2.metric("采样频率", f"{mr.get('freq_min', '—')} min")
                c3.metric("图版本", mr.get("graph_version", "—"))
                with st.expander("查看 model_ready.json 协变量", expanded=False):
                    cov = pd.DataFrame(mr.get("covariates", []))
                    if len(cov):
                        cols = [c for c in ["tag", "index", "role", "weight", "lag_low_steps", "lag_high_steps"] if c in cov.columns]
                        st.dataframe(cov[cols], use_container_width=True, hide_index=True, height=220)
                st.download_button("下载 model_ready.json", model_ready_path.read_bytes(),
                                   file_name="model_ready.json", key="dl_model_ready_main", use_container_width=True)

        # one-click package
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in run_dir.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(run_dir))
        st.download_button(
            "下载完整结果包（zip）",
            buf.getvalue(),
            file_name=f"{run_dir.name}_因果图结果.zip",
            mime="application/zip",
            use_container_width=True,
        )

        with st.expander("审计 / 排查文件（一般不用看）", expanded=False):
            st.caption("这些是完整边表、元数据和图结构，用于复现、审计或开发排查。")
            for name in ["edges.csv", "edges_confirmed.csv", "manifest.json", "causal_graph.json"]:
                p = run_dir / name
                if not p.exists():
                    continue
                st.markdown(f"**{name}**")
                if name in {"edges.csv", "edges_confirmed.csv"}:
                    df = localize_table(pd.read_csv(p), EDGE_COLS_CN)
                    st.dataframe(df.head(10), use_container_width=True, hide_index=True, height=180)
                elif name == "manifest.json":
                    m = json.loads(p.read_text(encoding="utf-8"))
                    st.write(f"目标：{m.get('target', '—')}；候选边：{m.get('n_edges', '—')}；"
                             f"已确认：{m.get('n_confirmed', '—')}；数据 hash：{str(m.get('data_hash', '—'))[:18]}…")
                else:
                    g = json.loads(p.read_text(encoding="utf-8"))
                    st.write(f"图版本：{g.get('version', '—')}；节点：{len(g.get('nodes', []))}；"
                             f"边：{len(g.get('edges', []))}；目标：{g.get('target', '—')}")
                st.download_button(f"下载 {name}", p.read_bytes(), file_name=name, key=f"dl_audit_{name}")

        st.info("训练只需要 parents.csv 或 model_inputs.json；edges.csv / manifest.json 不用给模型。")


# ---------------------------------------------------------------------------
# step 7: feedback
# ---------------------------------------------------------------------------

elif step == 7:
    st.subheader("⑦ 训练反馈")
    st.markdown("把模型指标、逐边消融和下一轮建议挂到当前图版本上；反馈只生成评审建议，不自动改图。")
    if st.session_state.get("workflow_done"):
        st.success("流程已完成：因果图已锁定并导出。")
        done_dir = Path(st.session_state.run_dir) if st.session_state.run_dir else None
        if done_dir and done_dir.exists():
            c1, c2, c3 = st.columns(3)
            c1.metric("输出目录", done_dir.name)
            c2.metric("因果父节点", len(pd.read_csv(done_dir / "parents.csv")) if (done_dir / "parents.csv").exists() else 0)
            c3.metric("图版本", "已锁定")
            st.caption(f"文件位置：`{done_dir}`")
            if (done_dir / "graph.png").exists():
                st.image(str(done_dir / "graph.png"), use_container_width=True)
        st.info("如需修改图，请回到第④步重新评审；当前锁定版本不会变。")
        st.divider()
    elif st.session_state.get("finish_error"):
        st.error("还没有锁定图版本。请先在第⑤步完成校验并锁定，再点“完成”。")

    run_dir = Path(st.session_state.run_dir) if st.session_state.run_dir else None
    if not run_dir or not run_dir.exists():
        st.warning("请先在第⑤步锁定一个图版本，再录入训练反馈。")
        st.info("锁定后会生成 parents.csv / model_inputs.json，训练脚本可以直接读取。")
    else:
        st.success(f"当前图版本：{run_dir.name}")
        c1, c2, c3 = st.columns(3)
        c1.metric("版本目录", run_dir.name)
        c2.metric("已确认父节点", int(len(pd.read_csv(run_dir / "parents.csv"))) if (run_dir / "parents.csv").exists() else 0)
        manifest = {}
        if (run_dir / "manifest.json").exists():
            try:
                manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            except Exception:
                pass
        c3.metric("数据 hash", str(manifest.get("data_hash", "—"))[:18] + "…")

        parents_path = run_dir / "parents.csv"
        if parents_path.exists():
            with st.expander("当前因果父节点（展开查看）", expanded=False):
                parents_df = pd.read_csv(parents_path)
                st.dataframe(localize_parent_table(parents_df), use_container_width=True, height=220)
                st.caption("中文预览；下载的 parents.csv 仍保留英文字段名。")

        st.caption("模型指标 / 逐边消融：需要时展开上传。")
        metrics_df = None
        ablation_df = None
        with st.expander("上传模型结果（可选，不是模型权重）（展开查看）", expanded=False):
            st.markdown("##### 上传模型结果（可选，不是模型权重）")
            st.caption(
                "这里上传的是时序模型训练完之后的评估结果，用来判断“哪条因果边真的有用”。"
                "没有训练结果就留空，只写下面的文字结论也可以。"
            )
            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**① 模型指标 CSV**")
                st.markdown(
                    '<div class="upload-help">每行一个模型 / 预测步长；建议列：'
                    '<code>model, horizon_min, r2, mae, rmse, note</code>。</div>',
                    unsafe_allow_html=True,
                )
                tmpl1 = ROOT / "templates" / "model_metrics_template.csv"
                if tmpl1.exists():
                    st.download_button("下载模型指标模板", tmpl1.read_bytes(),
                                       file_name="model_metrics_template.csv", key="fb_tmpl_metrics")
                metrics_file = st.file_uploader("上传模型指标 CSV", type=["csv"], key="fb_metrics")
            with c2:
                st.markdown("**② 逐边消融 CSV**")
                st.markdown(
                    '<div class="upload-help">每行一条边 / 一次消融；'
                    '<code>delta = full_value - ablated_value</code>，正数表示该边有帮助。</div>',
                    unsafe_allow_html=True,
                )
                tmpl2 = ROOT / "templates" / "edge_ablation_template.csv"
                if tmpl2.exists():
                    st.download_button("下载逐边消融模板", tmpl2.read_bytes(),
                                       file_name="edge_ablation_template.csv", key="fb_tmpl_ablation")
                ablation_file = st.file_uploader("上传逐边消融 CSV", type=["csv"], key="fb_ablation")

            metrics_df = None
            ablation_df = None
            if metrics_file is not None:
                try:
                    metrics_df = read_table(metrics_file, metrics_file.name)
                    st.caption(f"模型指标：{len(metrics_df)} 行 × {len(metrics_df.columns)} 列")
                    st.dataframe(metrics_df, use_container_width=True, height=220)
                    num = metrics_df.select_dtypes(include="number")
                    if len(num.columns) and len(metrics_df.columns) >= 2:
                        try:
                            st.line_chart(metrics_df.set_index(metrics_df.columns[0])[num.columns])
                        except Exception:
                            pass
                except Exception as e:
                    st.error(f"模型指标读取失败：{e}")
            if ablation_file is not None:
                try:
                    ablation_df = read_table(ablation_file, ablation_file.name)
                    st.caption(f"逐边消融：{len(ablation_df)} 行 × {len(ablation_df.columns)} 列")
                    st.dataframe(ablation_df, use_container_width=True, height=220)
                    if "edge_id" in ablation_df.columns and "delta" in ablation_df.columns:
                        try:
                            st.bar_chart(ablation_df.set_index("edge_id")["delta"])
                        except Exception:
                            pass
                except Exception as e:
                    st.error(f"逐边消融读取失败：{e}")

        comment = st.text_area("本轮结论 / 下一轮建议", height=110,
                               placeholder="例如：FIC1009→TIC1025 消融后 R² 下降 0.01，建议保留；FT1004A 去掉后无变化，建议观察。")
        if st.button("保存反馈并生成下一轮建议", type="primary", use_container_width=True):
            feedback_dir = run_dir / "feedback"
            feedback_dir.mkdir(exist_ok=True)
            if metrics_df is not None:
                metrics_df.to_csv(feedback_dir / "model_metrics.csv", index=False, encoding="utf-8-sig")
            if ablation_df is not None:
                ablation_df.to_csv(feedback_dir / "edge_ablation.csv", index=False, encoding="utf-8-sig")
            summary = [
                "# 模型反馈与下一轮图评审建议",
                "",
                f"- 图版本：{run_dir.name}",
                f"- 目标：{manifest.get('target', st.session_state.target)}",
                f"- 数据 hash：{manifest.get('data_hash', '')}",
                f"- 记录时间：{datetime.now().isoformat(timespec='seconds')}",
                "",
                "## 本轮结论",
                comment.strip() or "（未填写）",
                "",
                "## 附件",
                "- model_metrics.csv" if metrics_df is not None else "- 未上传模型指标",
                "- edge_ablation.csv" if ablation_df is not None else "- 未上传逐边消融",
                "",
                "> 反馈只作为下一轮评审输入，不自动修改已锁定的图。",
            ]
            (feedback_dir / "feedback_summary.md").write_text("\n".join(summary), encoding="utf-8")
            st.success(f"反馈已保存：{feedback_dir}")
            for name in ["model_metrics.csv", "edge_ablation.csv", "feedback_summary.md"]:
                fp = feedback_dir / name
                if fp.exists():
                    st.download_button(f"下载 {name}", fp.read_bytes(), file_name=name, key=f"fb_dl_{name}")


st.divider()
left, middle, right = st.columns([1.5, 1.6, 2.9], vertical_alignment="center")
with left:
    prev_label = f"上一步：{STEPS[step - 2]}" if step > 1 else "上一步"
    st.button(
        prev_label,
        on_click=lambda: go(max(1, st.session_state.step - 1)),
        use_container_width=True,
        disabled=step <= 1,
    )
with middle:
    if step == 7:
        if st.session_state.get("workflow_done"):
            st.button("已完成", disabled=True, use_container_width=True, type="primary")
        else:
            st.button("完成", on_click=complete_workflow, use_container_width=True, type="primary")
    else:
        next_label = f"下一步：{STEPS[step]}"
        st.button(
            next_label,
            on_click=lambda: go(min(7, st.session_state.step + 1)),
            use_container_width=True,
            type="primary",
        )
with right:
    st.caption(f"当前步骤：{STEPS[st.session_state.step - 1]}")

# Persist the current local session so a browser refresh can resume it.
save_state()



