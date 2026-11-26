# -*- coding: utf-8 -*-
"""LIC1019B/通用因果图流程化操作台：引导式上传、评审、建模、导出。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
UPLOAD_DIR = ROOT / "uploads"
RUNS.mkdir(exist_ok=True, parents=True)
UPLOAD_DIR.mkdir(exist_ok=True, parents=True)

st.set_page_config(page_title="因果图流程化操作台", page_icon="🧭", layout="wide")

with open(ROOT / ".streamlit" / "style.css", encoding="utf-8") as f:
    st.markdown(f"<style>{f.read()}</style>", unsafe_allow_html=True)

st.markdown(
    """
    <div style="display:flex;align-items:center;gap:14px;padding:18px 22px;background:#ffffff;border:1px solid #e5eaf2;border-radius:16px;box-shadow:0 8px 24px rgba(25,38,55,.06)">
      <div style="width:48px;height:48px;border-radius:14px;background:linear-gradient(135deg,#eaf2ff,#d9ecff);display:flex;align-items:center;justify-content:center;font-size:24px">🧭</div>
      <div style="flex:1">
        <div style="font-size:24px;font-weight:750;color:#223044;line-height:1.25">因果图流程化操作台</div>
        <div style="font-size:13px;color:#68758a">上传数据 → 建立工艺先验 → 因果图构建 → 工艺评审 → 校验锁定 → 导出 → 训练反馈</div>
      </div>
      <div style="display:flex;gap:10px">
        <div style="padding:8px 12px;border-radius:10px;background:#f4f8ff;color:#35619e;font-size:12px;font-weight:650">当前版本 v0.3</div>
        <div style="padding:8px 12px;border-radius:10px;background:#f0fbf6;color:#20815b;font-size:12px;font-weight:650">流程可追溯</div>
      </div>
    </div>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    """
    <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:16px 0 20px">
      <div style="background:#fff;border:1px solid #e5eaf2;border-radius:14px;padding:14px 16px">
        <div style="color:#68758a;font-size:12px">当前步骤</div>
        <div style="color:#223044;font-size:20px;font-weight:750;margin-top:3px">第 {step} / 7 步</div>
      </div>
      <div style="background:#fff;border:1px solid #e5eaf2;border-radius:14px;padding:14px 16px">
        <div style="color:#68758a;font-size:12px">数据状态</div>
        <div style="color:#24a06b;font-size:20px;font-weight:750;margin-top:3px">待上传</div>
      </div>
      <div style="background:#fff;border:1px solid #e5eaf2;border-radius:14px;padding:14px 16px">
        <div style="color:#68758a;font-size:12px">图版本</div>
        <div style="color:#223044;font-size:20px;font-weight:750;margin-top:3px">未生成</div>
      </div>
      <div style="background:#fff;border:1px solid #e5eaf2;border-radius:14px;padding:14px 16px">
        <div style="color:#68758a;font-size:12px">校验状态</div>
        <div style="color:#d98a1c;font-size:20px;font-weight:750;margin-top:3px">待校验</div>
      </div>
    </div>
    """.replace("{step}", str(st.session_state.get("step", 1))),
    unsafe_allow_html=True,
)


STEPS = ["① 数据准备", "② 工艺先验", "③ 因果图构建", "④ 工艺评审", "⑤ 校验锁定", "⑥ 模型导出", "⑦ 训练反馈"]
STATUSES = ["已确认", "待补充数据", "观察", "剔除", "控制边", "下游边", "专家覆盖"]

if "step" not in st.session_state:
    st.session_state.step = 1
if "data_df" not in st.session_state:
    st.session_state.data_df = None
if "points" not in st.session_state:
    st.session_state.points = None
if "edges" not in st.session_state:
    st.session_state.edges = None
if "validation" not in st.session_state:
    st.session_state.validation = None
if "versions" not in st.session_state:
    st.session_state.versions = []


def go(step):
    st.session_state.step = step
    st.rerun()


st.divider()
cols = st.columns(7)
for i, name in enumerate(STEPS, 1):
    with cols[i-1]:
        st.button(name, use_container_width=True, on_click=go, args=(i,), type="primary" if st.session_state.step == i else "secondary")

st.divider()
step = st.session_state.step

if step == 1:
    st.subheader("① 数据准备：请上传原始数据与资料")
    st.markdown("请按下方顺序上传。系统会逐步检查数据格式、时间列、目标变量和必要资料，不会直接套用示例数据。")

    with st.form("upload_form", clear_on_submit=False):
        st.markdown("##### 1. 上传过程数据")
        st.caption("支持 CSV / Parquet。若为 Excel，请先另存为 CSV。")
        data_file = st.file_uploader("选择数据文件", accept_multiple_files=False)
        st.markdown("##### 2. 上传点位表")
        st.caption("建议列：位号、中文名称、单位、设备、工艺角色、允许滞后区间。")
        point_file = st.file_uploader("选择点位表", accept_multiple_files=False)
        st.markdown("##### 3. 上传工艺资料")
        st.caption("P&ID / DCS 截图 / 控制组态 / 点位说明等，支持多个文件。")
        process_files = st.file_uploader("选择工艺资料", accept_multiple_files=True)
        submitted = st.form_submit_button("开始数据检查", use_container_width=True, type="primary")

    if submitted:
        if not data_file:
            st.error("请先上传过程数据文件。")
        else:
            try:
                if data_file.name.lower().endswith(".csv"):
                    df = pd.read_csv(data_file)
                else:
                    df = pd.read_parquet(data_file)
                st.session_state.data_df = df
                if point_file:
                    pts = pd.read_csv(point_file)
                    st.session_state.points = pts
                st.session_state.uploaded_assets = [f.name for f in process_files]
                st.success(f"数据读取成功：{df.shape[0]} 行 × {df.shape[1]} 列。")
                if "时间" in df.columns:
                    st.info(f"检测到时间列：{df['时间'].dtype}")
                else:
                    st.warning("未检测到名为“时间”的时间列，请在下一步确认时间列。")
                for f in process_files:
                    (UPLOAD_DIR / f.name).write_bytes(f.getbuffer())
                st.session_state.step = 2
                st.rerun()
            except Exception as e:
                st.error(f"数据读取失败：{e}")

    if st.session_state.data_df is not None:
        st.write("当前数据预览：")
        st.dataframe(st.session_state.data_df.head(20), use_container_width=True)
        if st.button("进入下一步：工艺先验", type="primary"):
            go(2)

elif step == 2:
    st.subheader("② 工艺先验：确认变量角色与方向")
    st.markdown("请填写目标变量，并给每个候选变量指定角色。系统会用这些信息约束后续因果方向。")
    if st.session_state.data_df is None:
        st.warning("请先在第①步上传数据。")
    else:
        cols = list(st.session_state.data_df.columns)
        with st.form("prior_form"):
            target = st.selectbox("目标变量", cols)
            st.markdown("##### 变量角色与工艺约束")
            roles = {}
            for c in cols:
                if c == target:
                    continue
                role = st.selectbox(f"{c} 的角色", ["不使用", "直接父节点", "上游变量", "下游变量", "控制变量", "缺失/需补测"], key=f"role_{c}")
                if role != "不使用":
                    roles[c] = role
            confirmed = st.form_submit_button("保存工艺先验", use_container_width=True, type="primary")
        if confirmed:
            st.session_state.target = target
            st.session_state.roles = roles
            st.success("工艺先验已保存。")
            if st.button("进入因果图构建", type="primary"):
                go(3)

elif step == 3:
    st.subheader("③ 因果图构建：自动生成候选边")
    st.markdown("系统根据目标变量、变量角色和默认滞后搜索范围生成候选边。工艺人员后续可以逐条修改。")
    if not hasattr(st.session_state, "roles") or not st.session_state.roles:
        st.warning("请先完成第②步工艺先验。")
    else:
        with st.form("build_form"):
            max_lag = st.number_input("最大滞后（分钟）", min_value=1, max_value=240, value=60, step=1)
            method = st.selectbox("建图方法", ["线性 Granger", "神经 Granger", "v2/工艺约束图", "三法并集"])
            run = st.form_submit_button("开始构建因果图", use_container_width=True, type="primary")
        if run:
            target = st.session_state.target
            roles = st.session_state.roles
            rows = []
            for src, role in roles.items():
                if role in ["直接父节点", "上游变量"]:
                    relation = "直接" if role == "直接父节点" else "间接/候选"
                    rows.append({
                        "边编号": f"E{len(rows)+1:03d}",
                        "源变量": src,
                        "目标变量": target,
                        "边类型": "工艺",
                        "关系": relation,
                        "滞后下限": 1,
                        "滞后上限": max_lag,
                        "统计证据": "待计算",
                        "评审状态": "待补充数据",
                        "评审人": "",
                        "评审时间": "",
                        "工艺意见": ""
                    })
            st.session_state.edges = pd.DataFrame(rows)
            st.success(f"已生成 {len(rows)} 条候选边。")
            st.data_editor(st.session_state.edges, use_container_width=True, hide_index=True)
            if st.button("进入工艺评审", type="primary"):
                go(4)

elif step == 4:
    st.subheader("④ 工艺评审：填写意见与批注")
    st.markdown("请逐条确认因果方向、滞后区间和工艺意见。意见会随图版本保存。")
    if st.session_state.edges is None:
        st.warning("请先在第③步构建因果图。")
    else:
        st.markdown("##### 逐条批注")
        for i, row in st.session_state.edges.iterrows():
            with st.expander(f"{row['边编号']}：{row['源变量']} → {row['目标变量']}"):
                c1, c2, c3 = st.columns([2, 1, 1])
                with c1:
                    status = st.selectbox("评审状态", STATUSES, index=STATUSES.index(row["评审状态"]) if row["评审状态"] in STATUSES else 0, key=f"status_{i}")
                with c2:
                    lag_min = st.number_input("滞后下限", min_value=0, value=int(row["滞后下限"]), key=f"lmin_{i}")
                with c3:
                    lag_max = st.number_input("滞后上限", min_value=0, value=int(row["滞后上限"]), key=f"lmax_{i}")
                reviewer = st.text_input("评审人", value=row["评审人"], key=f"rev_{i}")
                comment = st.text_area("工艺意见 / 批注", value=row["工艺意见"], height=90, key=f"comment_{i}")
                st.session_state.edges.at[i, "评审状态"] = status
                st.session_state.edges.at[i, "滞后下限"] = lag_min
                st.session_state.edges.at[i, "滞后上限"] = lag_max
                st.session_state.edges.at[i, "评审人"] = reviewer
                st.session_state.edges.at[i, "工艺意见"] = comment
                st.session_state.edges.at[i, "评审时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        c1, c2 = st.columns(2)
        with c1:
            if st.button("保存评审意见", type="primary", use_container_width=True):
                st.session_state.step = 3
                st.success("评审意见已保存，返回因果图构建步骤。")
                st.rerun()
        with c2:
            if st.button("继续校验锁定", use_container_width=True):
                go(5)

elif step == 5:
    st.subheader("⑤ 校验锁定")
    st.markdown("检查图是否满足工艺约束、滞后区间和 DAG 要求。")
    if st.session_state.edges is None:
        st.warning("请先完成评审。")
    else:
        if st.button("校验并锁定", type="primary", use_container_width=True):
            issues = []
            df = st.session_state.edges
            if ((df["评审状态"] == "已确认") | (df["评审状态"] == "专家覆盖")).sum() == 0:
                issues.append("没有已确认或专家覆盖的因果边。")
            bad_lag = df[df["滞后下限"] > df["滞后上限"]]
            if not bad_lag.empty:
                issues.append("存在滞后下限大于上限的边。")
            if st.session_state.roles:
                for src, role in st.session_state.roles.items():
                    if role == "下游变量":
                        bad = df[(df["源变量"] == src) & (df["评审状态"].isin(["已确认", "专家覆盖"]))]
                        if not bad.empty:
                            issues.append(f"下游变量 {src} 不应作为已确认父节点。")
            st.session_state.validation = issues
        if st.session_state.validation is None:
            st.info("尚未校验。")
        elif st.session_state.validation:
            st.error("未通过：" + "；".join(st.session_state.validation))
        else:
            st.success("校验通过，可以导出。")

elif step == 6:
    st.subheader("⑥ 模型导出")
    st.markdown("导出版本化因果图、父节点清单和评审记录，供时序模型训练使用。")
    if st.session_state.edges is None:
        st.warning("请先完成校验。")
    else:
        version = st.text_input("版本号", value=f"v{len(st.session_state.versions)+1}")
        if st.button("生成导出文件", type="primary", use_container_width=True):
            run_dir = RUNS / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{version}"
            run_dir.mkdir(parents=True, exist_ok=True)
            edges = st.session_state.edges
            graph = {
                "graph_id": "user_uploaded_causal_graph",
                "version": version,
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "target": st.session_state.get("target"),
                "nodes": [
                    {"tag": c, "role": "target" if c == st.session_state.get("target") else st.session_state.get("roles", {}).get(c, "unused")}
                    for c in (st.session_state.data_df.columns if st.session_state.data_df is not None else [])
                ],
                "edges": edges.to_dict(orient="records"),
                "missing_nodes": []
            }
            (run_dir / "causal_graph.json").write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
            edges.to_csv(run_dir / "edges.csv", index=False, encoding="utf-8-sig")
            st.session_state.versions.append(version)
            st.success(f"已导出到 {run_dir}")
            st.download_button("下载 causal_graph.json", json.dumps(graph, ensure_ascii=False, indent=2), file_name="causal_graph.json")
            st.download_button("下载 edges.csv", edges.to_csv(index=False).encode("utf-8-sig"), file_name="edges.csv")

elif step == 7:
    st.subheader("⑦ 训练反馈")
    st.markdown("后续可接入模型训练结果、逐边消融和误差工况分析。")
    st.info("当前版本预留训练反馈入口。")

st.divider()
left, middle, right = st.columns([1, 1, 4])
with left:
    st.button("上一步", on_click=lambda: go(max(1, st.session_state.step-1)), use_container_width=True)
with middle:
    st.button("下一步", on_click=lambda: go(min(7, st.session_state.step+1)), use_container_width=True, type="primary")
with right:
    st.write(f"当前步骤：{STEPS[step-1]}")
