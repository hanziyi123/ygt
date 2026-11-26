# -*- coding: utf-8 -*-
"""LIC1019B/通用因果图流程化操作台：引导式上传、评审、建模、导出。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
from graphviz import Digraph

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
UPLOAD_DIR = ROOT / "uploads"
RUNS.mkdir(exist_ok=True, parents=True)
UPLOAD_DIR.mkdir(exist_ok=True, parents=True)

st.set_page_config(page_title="因果图流程化操作台", page_icon="🧭", layout="wide")

with open(ROOT / ".streamlit" / "style.css", encoding="utf-8") as f:
    st.markdown(f"<style>{f.read()}</style>", unsafe_allow_html=True)

# Top hero: title + search-like action + version chips
st.markdown(
    """
    <div style='background:#ffffff;border:1px solid #e3e9f2;border-radius:18px;padding:18px 22px;box-shadow:0 10px 28px rgba(25,38,55,.07)'>
      <div style='display:flex;align-items:center;justify-content:space-between;gap:16px'>
        <div style='display:flex;align-items:center;gap:12px'>
          <div style='width:44px;height:44px;border-radius:14px;background:#e8f2ff;color:#2b63d6;display:flex;align-items:center;justify-content:center;font-size:22px'>🧭</div>
          <div>
            <div style='font-size:24px;font-weight:800;color:#223044'>因果图流程化操作台</div>
            <div style='font-size:12px;color:#68758a;margin-top:2px'>工艺先验 · 数据证据 · 人工评审 · 版本导出</div>
          </div>
        </div>
        <div style='display:flex;gap:8px;align-items:center'>
          <div style='padding:8px 12px;border-radius:999px;background:#f1f6ff;color:#2b63d6;font-size:12px;font-weight:700'>v0.4</div>
          <div style='padding:8px 12px;border-radius:999px;background:#eff8f4;color:#20815b;font-size:12px;font-weight:700'>可追溯</div>
        </div>
      </div>
      <div style='display:flex;gap:10px;margin-top:16px;flex-wrap:wrap'>
        <div style='padding:7px 12px;border-radius:999px;background:#f8fafc;border:1px solid #e3e9f2;color:#56677d;font-size:12px'>#F6F8FC</div>
        <div style='padding:7px 12px;border-radius:999px;background:#eaf4ff;border:1px solid #cde3ff;color:#2b63d6;font-size:12px'>#3B82F6</div>
        <div style='padding:7px 12px;border-radius:999px;background:#eefaf4;border:1px solid #cdeadd;color:#20815b;font-size:12px'>#24A06B</div>
        <div style='padding:7px 12px;border-radius:999px;background:#fff7ed;border:1px solid #ffe1bd;color:#a05b00;font-size:12px'>#D98A1C</div>
      </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# Dashboard metric cards
step_no = st.session_state.get("step", 1)
st.markdown(
    f"""
    <div style='display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:18px 0'>
      <div style='background:#fff;border:1px solid #e3e9f2;border-radius:16px;padding:16px'>
        <div style='display:flex;justify-content:space-between;align-items:center'><span style='font-size:12px;color:#68758a'>当前流程</span><span style='font-size:11px;color:#2b63d6'>STEP</span></div>
        <div style='font-size:22px;font-weight:800;color:#223044;margin-top:6px'>{step_no} / 7</div>
        <div style='font-size:12px;color:#68758a;margin-top:4px'>{st.session_state.get("step_name", "数据准备")}</div>
      </div>
      <div style='background:#fff;border:1px solid #e3e9f2;border-radius:16px;padding:16px'>
        <div style='display:flex;justify-content:space-between;align-items:center'><span style='font-size:12px;color:#68758a'>数据状态</span><span style='font-size:11px;color:#24a06b'>DATA</span></div>
        <div style='font-size:22px;font-weight:800;color:#223044;margin-top:6px'>{'已上传' if st.session_state.get('data_df') is not None else '待上传'}</div>
        <div style='font-size:12px;color:#68758a;margin-top:4px'>{st.session_state.get('data_file_name', '尚未选择文件')}</div>
      </div>
      <div style='background:#fff;border:1px solid #e3e9f2;border-radius:16px;padding:16px'>
        <div style='display:flex;justify-content:space-between;align-items:center'><span style='font-size:12px;color:#68758a'>候选边</span><span style='font-size:11px;color:#2b63d6'>EDGES</span></div>
        <div style='font-size:22px;font-weight:800;color:#223044;margin-top:6px'>{0 if st.session_state.get('edges') is None else len(st.session_state['edges'])}</div>
        <div style='font-size:12px;color:#68758a;margin-top:4px'>{st.session_state.get('build_method', '未构建')}</div>
      </div>
      <div style='background:#fff;border:1px solid #e3e9f2;border-radius:16px;padding:16px'>
        <div style='display:flex;justify-content:space-between;align-items:center'><span style='font-size:12px;color:#68758a'>校验状态</span><span style='font-size:11px;color:#d98a1c'>CHECK</span></div>
        <div style='font-size:22px;font-weight:800;color:#223044;margin-top:6px'>{'通过' if st.session_state.get('validation') == [] else '待校验'}</div>
        <div style='font-size:12px;color:#68758a;margin-top:4px'>{'无异常' if st.session_state.get('validation') == [] else '未锁定'}</div>
      </div>
    </div>
    """,
    unsafe_allow_html=True,
)
STEPS = ["① 数据准备", "② 工艺先验", "③ 因果图构建", "④ 工艺评审", "⑤ 校验锁定", "⑥ 模型导出", "⑦ 训练反馈"]
STATUSES = ["已确认", "待补充数据", "观察", "剔除", "控制边", "下游边", "专家覆盖"]

if "step" not in st.session_state:
    st.session_state.step = 1
    st.session_state.step_name = "数据准备"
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
    st.session_state.step_name = STEPS[step-1].split(" ", 1)[-1]
    st.rerun()


st.markdown(
    """
    <div style='background:#fff;border:1px solid #e3e9f2;border-radius:16px;padding:8px;display:flex;gap:8px;overflow-x:auto;margin-bottom:18px'>
      <div style='padding:10px 14px;border-radius:12px;background:#eff6ff;color:#2b63d6;font-weight:750;font-size:13px'>工作流</div>
      <div style='padding:10px 14px;color:#56677d;font-size:13px'>数据</div>
      <div style='padding:10px 14px;color:#56677d;font-size:13px'>工艺</div>
      <div style='padding:10px 14px;color:#56677d;font-size:13px'>因果图</div>
      <div style='padding:10px 14px;color:#56677d;font-size:13px'>评审</div>
      <div style='padding:10px 14px;color:#56677d;font-size:13px'>模型</div>
    </div>
    """,
    unsafe_allow_html=True,
)
cols = st.columns(7)
for i, name in enumerate(STEPS, 1):
    with cols[i-1]:
        st.button(name.replace("① ", "").replace("② ", "").replace("③ ", "").replace("④ ", "").replace("⑤ ", "").replace("⑥ ", "").replace("⑦ ", ""), use_container_width=True, on_click=go, args=(i,), type="primary" if st.session_state.step == i else "secondary")
step = st.session_state.step

if step == 1:
    st.subheader("① 数据准备：请上传原始数据与资料")
    st.markdown("请按顺序完成三个上传卡片。系统会检查数据格式、时间列和变量列，不会套用示例数据。")

    with st.form("upload_form", clear_on_submit=False):
        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown('<div style="background:#fff;border:1px solid #e3e9f2;border-radius:14px;padding:14px;height:100%"><div style="font-size:12px;color:#3b82f6;font-weight:750">01</div><div style="font-weight:700;color:#223044;margin-top:2px">过程数据</div><div style="color:#68758a;font-size:12px;margin-top:4px">CSV / Parquet / Excel</div></div>', unsafe_allow_html=True)
            data_file = st.file_uploader("上传过程数据", accept_multiple_files=False, label_visibility="collapsed")
        with c2:
            st.markdown('<div style="background:#fff;border:1px solid #e3e9f2;border-radius:14px;padding:14px;height:100%"><div style="font-size:12px;color:#3b82f6;font-weight:750">02</div><div style="font-weight:700;color:#223044;margin-top:2px">点位表</div><div style="color:#68758a;font-size:12px;margin-top:4px">位号、名称、单位、角色</div></div>', unsafe_allow_html=True)
            point_file = st.file_uploader("上传点位表", accept_multiple_files=False, label_visibility="collapsed")
        with c3:
            st.markdown('<div style="background:#fff;border:1px solid #e3e9f2;border-radius:14px;padding:14px;height:100%"><div style="font-size:12px;color:#3b82f6;font-weight:750">03</div><div style="font-weight:700;color:#223044;margin-top:2px">工艺资料</div><div style="color:#68758a;font-size:12px;margin-top:4px">P&ID / DCS / 控制组态</div></div>', unsafe_allow_html=True)
            process_files = st.file_uploader("上传工艺资料", accept_multiple_files=True, label_visibility="collapsed")

        st.markdown("#### 数据检查")
        st.caption("检查完成后自动进入工艺先验；如果格式暂时无法解析，会给出明确错误。")
        submitted = st.form_submit_button("开始数据检查", use_container_width=True, type="primary")

    if submitted:
        if not data_file:
            st.error("请先上传过程数据文件。")
        else:
            try:
                name = data_file.name.lower()
                if name.endswith(".csv"):
                    df = pd.read_csv(data_file)
                elif name.endswith((".xlsx", ".xls")):
                    df = pd.read_excel(data_file)
                else:
                    df = pd.read_parquet(data_file)
                st.session_state.data_df = df
                st.session_state.data_file_name = data_file.name
                if point_file:
                    pname = point_file.name.lower()
                    if pname.endswith(".csv"):
                        st.session_state.points = pd.read_csv(point_file)
                    elif pname.endswith((".xlsx", ".xls")):
                        st.session_state.points = pd.read_excel(point_file)
                    else:
                        st.session_state.points = pd.read_parquet(point_file)
                st.session_state.uploaded_assets = [f.name for f in process_files]
                for f in process_files:
                    (UPLOAD_DIR / f.name).write_bytes(f.getbuffer())
                st.session_state.step = 2
                st.rerun()
            except Exception as e:
                st.error(f"数据读取失败：{e}")

    if st.session_state.data_df is not None:
        st.markdown("#### 当前数据概览")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("行数", f"{len(st.session_state.data_df):,}")
        m2.metric("列数", f"{st.session_state.data_df.shape[1]:,}")
        m3.metric("时间列", "检测到" if "时间" in st.session_state.data_df.columns else "未检测")
        m4.metric("文件", st.session_state.get("data_file_name", "-"))
        with st.expander("预览前 20 行", expanded=False):
            st.dataframe(st.session_state.data_df.head(20), use_container_width=True)
        if st.button("进入工艺先验", type="primary"):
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
    st.subheader("③ 因果图构建：生成候选边并预览")
    st.markdown("先根据工艺角色生成候选边，再进行评审。真实算法将在下一版接入后台任务。")
    if not hasattr(st.session_state, "roles") or not st.session_state.roles:
        st.warning("请先完成第②步工艺先验。")
    else:
        with st.form("build_form"):
            c1, c2 = st.columns(2)
            with c1:
                max_lag = st.number_input("最大滞后（分钟）", min_value=1, max_value=240, value=60, step=1)
            with c2:
                method = st.selectbox("建图方法", ["线性 Granger", "神经 Granger", "v2/工艺约束图", "三法并集"])
            run = st.form_submit_button("开始构建因果图", use_container_width=True, type="primary")

        if run:
            target = st.session_state.target
            rows = []
            for src, role in st.session_state.roles.items():
                if role in ["直接父节点", "上游变量"]:
                    rows.append({
                        "边编号": f"E{len(rows)+1:03d}",
                        "源变量": src,
                        "目标变量": target,
                        "边类型": "工艺",
                        "关系": "直接" if role == "直接父节点" else "间接/候选",
                        "滞后下限": 1,
                        "滞后上限": max_lag,
                        "统计证据": "待计算",
                        "评审状态": "待补充数据",
                        "评审人": "",
                        "评审时间": "",
                        "工艺意见": ""
                    })
            st.session_state.edges = pd.DataFrame(rows)
            st.session_state.build_method = method
            st.success(f"已生成 {len(rows)} 条候选边。")

        if st.session_state.edges is not None:
            c1, c2 = st.columns([1.2, 1])
            with c1:
                st.markdown("#### 候选边表")
                st.dataframe(st.session_state.edges, use_container_width=True, hide_index=True)
            with c2:
                st.markdown("#### 因果图预览")
                dg = Digraph()
                dg.attr(rankdir="LR")
                dg.attr("node", shape="box", style="rounded,filled", color="#dbeafe", fillcolor="#eff6ff", fontname="Microsoft YaHei", fontsize="11")
                dg.attr("edge", color="#7f9ac0", arrowsize="0.7")
                for col in st.session_state.data_df.columns:
                    role = st.session_state.roles.get(col, "不使用")
                    if col == st.session_state.target:
                        dg.node(col, fillcolor="#dcfce7", color="#86efac")
                    elif role == "直接父节点":
                        dg.node(col)
                    elif role == "上游变量":
                        dg.node(col, fillcolor="#f8fafc")
                for _, row in st.session_state.edges.iterrows():
                    dg.edge(row["源变量"], row["目标变量"])
                st.graphviz_chart(dg)
                st.caption("绿色为目标变量，浅蓝为直接父节点，浅灰为上游候选变量。")
            if st.button("进入工艺评审", type="primary"):
                go(4)
elif step == 4:
    st.subheader("④ 工艺评审：左侧选择边，右侧填写批注")
    st.markdown("请逐条确认因果方向、滞后区间和工艺意见。保存意见后自动返回第③步重新构建/查看因果图。")
    if st.session_state.edges is None:
        st.warning("请先在第③步构建因果图。")
    else:
        edges = st.session_state.edges
        left, right = st.columns([1, 1.25], gap="medium")
        with left:
            st.markdown("#### 边列表")
            status_counts = edges["评审状态"].value_counts().to_dict()
            st.markdown(
                f"""<div style='background:#fff;border:1px solid #e3e9f2;border-radius:12px;padding:10px;margin-bottom:8px'>
                <span style='color:#24a06b;font-weight:700'>已确认 {status_counts.get('已确认',0)}</span>
                <span style='margin-left:12px;color:#d98a1c;font-weight:700'>待补充 {status_counts.get('待补充数据',0)}</span>
                <span style='margin-left:12px;color:#dc2626;font-weight:700'>剔除 {status_counts.get('剔除',0)}</span>
                </div>""",
                unsafe_allow_html=True,
            )
            st.dataframe(
                edges[["边编号", "源变量", "目标变量", "关系", "评审状态"]],
                use_container_width=True,
                hide_index=True,
                height=420,
            )
            selected_edge = st.selectbox("选择要批注的边", edges["边编号"].tolist())
        with right:
            st.markdown("#### 批注面板")
            row = edges[edges["边编号"] == selected_edge].iloc[0]
            idx = edges.index[edges["边编号"] == selected_edge][0]
            st.markdown(
                f"""<div style='background:#fff;border:1px solid #e3e9f2;border-radius:14px;padding:14px'>
                <div style='font-weight:750;color:#223044;font-size:15px'>{row['源变量']} → {row['目标变量']}</div>
                <div style='color:#68758a;font-size:12px;margin-top:4px'>{row['边类型']} · {row['关系']}</div>
                </div>""",
                unsafe_allow_html=True,
            )
            status = st.selectbox("评审状态", STATUSES, index=STATUSES.index(row["评审状态"]) if row["评审状态"] in STATUSES else 0)
            lc1, lc2 = st.columns(2)
            with lc1:
                lag_min = st.number_input("滞后下限", min_value=0, value=int(row["滞后下限"]))
            with lc2:
                lag_max = st.number_input("滞后上限", min_value=0, value=int(row["滞后上限"]))
            reviewer = st.text_input("评审人", value=row["评审人"], placeholder="请输入姓名或工号")
            comment = st.text_area("工艺意见 / 批注", value=row["工艺意见"], height=130, placeholder="例如：方向正确，现场滞后约 10~15 分钟；压力边建议保留。")
            if st.button("保存当前边并返回因果图", type="primary", use_container_width=True):
                edges.at[idx, "评审状态"] = status
                edges.at[idx, "滞后下限"] = lag_min
                edges.at[idx, "滞后上限"] = lag_max
                edges.at[idx, "评审人"] = reviewer
                edges.at[idx, "工艺意见"] = comment
                edges.at[idx, "评审时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                st.session_state.edges = edges
                st.session_state.step = 3
                st.rerun()

        st.divider()
        c1, c2 = st.columns(2)
        with c1:
            if st.button("批量导出评审表", use_container_width=True):
                edges.to_excel(ROOT / "review" / "edges_for_review.xlsx", index=False, sheet_name="edges_review")
                st.success("已导出 review/edges_for_review.xlsx")
        with c2:
            if st.button("全部填写完成，进入校验", use_container_width=True, type="primary"):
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
