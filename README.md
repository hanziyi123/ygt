# 因果图流程化操作台

这是一个用于“原始数据 + 工艺资料 + 因果建模 + 工艺评审 + 模型导出”的通用操作台。  
LIC1019B 只是内置示例项目，代码路径不绑定具体装置；任意装置可通过上传数据 + 角色/先验边表使用。

## 当前流程

```text
① 数据准备
   上传过程数据 CSV/Parquet/Excel
   上传点位表（可选）
   上传 P&ID / DCS / 控制组态等资料（可选）
   或点击“加载 LIC1019B 示例”

② 工艺先验
   选择目标变量
   给每个变量指定角色：
   直接父节点 / 上游变量 / 下游变量 / 控制变量 / 缺失需补测
   可上传工艺先验边表 CSV：src,dst,lag_low,lag_high,edge_type,reason

③ 因果图构建
   设置重采样、最大滞后、高通、折数、seed
   选择方法：线性 Granger / 神经 Granger / v2工艺约束图 / 三法证据
   真正执行算法，生成证据长表和候选边表

④ 工艺评审
   逐条改评审状态、滞后区间、评审人、工艺意见
   只有点“保存评审”才写回，未保存的修改不生效

⑤ 校验锁定
   检查唯一 ID、滞后区间、禁止边、下游/控制变量、DAG/环路、路径滞后
   通过后锁定图版本

⑥ 模型导出
   生成版本目录
   导出 causal_graph.json / parents.csv / model_inputs.json / edges.csv
   供时序模型训练使用

⑦ 训练反馈
   上传模型指标 CSV / 逐边消融 CSV（可选）
   写本轮结论，生成 feedback_summary.md
   反馈只作为下一轮评审输入，不自动改图
```

## 启动

### 演示 / 单机（推荐）

双击：

```text
start_demo.bat
```

会自动启动服务并打开：

```text
http://127.0.0.1:8502
```

关闭 `causalflow-server` 窗口即可停止服务。

### 手动启动

```bash
cd causalflow_mvp
pip install -r requirements.txt
python -m streamlit run streamlit_app.py --server.port 8502 --server.address 127.0.0.1 --server.headless true
```

### 局域网访问

```bash
python -m streamlit run streamlit_app.py --server.port 8502 --server.address 0.0.0.0 --server.headless true
```

其他人访问 `http://你的局域网IP:8502`，需要本机常开并放行防火墙端口。

## 目录结构

```text
causalflow_mvp/
├── streamlit_app.py        # 操作台（调用 engine.py）
├── engine.py               # 通用三法引擎：数据准备 / 线性 / 神经 / v2 / 融合 / 校验 / 导出
├── causalflow.py           # CLI 版流程（读已有 v2 边表，作为兼容入口）
├── draw_graph.py           # 旧图绘制脚本（未被 UI 调用）
├── app.html                # 静态演示页（未被 UI 调用）
├── requirements.txt
├── templates/              # 模型指标 / 逐边消融 CSV 模板
├── configs/
├── data/
├── review/
├── outputs/
├── uploads/                # 用户上传资料（刷新恢复用）
├── .state/                 # 本地会话状态（自动生成，不入库）
└── runs/                   # 旧版输出目录（新版本输出到 数据储存）
```

## 算法与旧脚本的关系

- `engine.py` 把原 `因果方法_分析/` 与 `因果图核对/v2/` 里的线性 Granger、神经 MLP、v2 工艺约束逻辑，重构成通用接口；不再依赖 `H_v4.npz` 或 LIC1019B 列名。
- 旧脚本继续保留，作为回归基线：同一数据口径下，新引擎的 ΔR²/ΔMSE 应与 `边表_v2.csv`、`线性ΔR2_v2.csv`、`神经Granger_v2.csv` 在容差内一致。
- 当前 UI 已真实执行算法；`causalflow.py` 仍只读已有边表，属于兼容/演示入口。

## 输出位置

每次锁定因果图版本后，所有文件统一放到：

```text
D:\加氢裂化\数据储存\YYYY-MM-DD\
```

同一天第二次及以后锁定会生成 `YYYY-MM-DD_2`、`YYYY-MM-DD_3`，不覆盖当天更早的结果。  
每个目录包含 `graph.png`、`causal_graph.json`、`parents.csv`、`model_inputs.json`、`edges.csv`、`edges_confirmed.csv`、`manifest.json`，有训练反馈时还会有 `feedback/`。

## 注意

- 神经 Granger 依赖 PyTorch；未安装时 UI 会提示，不影响线性/v2。
- 图版本锁定后只读；重新评审需从当前版本新建 draft。
- 下游/控制边可进入 `model_inputs.json` 的 `predictive_features`，但不会进入 `parents.csv` 的 `causal_parent`。
- 页面表格为中文预览；下载的 CSV 保留英文字段名，供模型/脚本直接读取。

## 模型适配（TimesFM / Chronos）

锁定后除 `parents.csv` / `model_inputs.json` 外，还会生成 `model_ready.json`：目标、协变量、滞后步数、`graph_version`、`data_hash`。

```text
adapters/
├── common.py
├── timesfm_adapter.py   # 输出 context_target / context_covariates / future_target
└── chronos_adapter.py   # 输出 context_wide.csv / context_long.csv
```

示例：

```powershell
python adapters\timesfm_adapter.py `
  --model-ready <run>\model_ready.json `
  --data <raw.csv> `
  --context-minutes 8192 --horizon-minutes 10 `
  --max-windows 3 --save-npz timesfm_inputs.npz

python adapters\chronos_adapter.py `
  --model-ready <run>\model_ready.json `
  --data <raw.csv> `
  --context-minutes 128 --horizon-minutes 64 `
  --max-windows 3 --save-dir chronos_inputs
```

这两个脚本只准备模型输入，不包含 TimesFM/Chronos 推理代码。
