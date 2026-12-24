# 因果图流程化操作台

## 时序因果建图操作台（8516）

[时序因果建图操作台](temporal-console/README.md)支持 CSV 和 Parquet 数据。可以只用测量数据建图，也可以加入工艺 PDF 和 DCS 图作为约束。环绕图同时显示父节点、重要性和滞后时间，支持导出 PNG 和 SVG。

在仓库根目录执行以下命令即可启动。子目录使用独立的 uv 环境和锁文件。

```powershell
cd temporal-console
uv sync --locked
uv run --locked python -X utf8 console_app.py --open
```

## 原有 Streamlit 操作台（8502）

这是一个用于「原始数据 + 工艺资料 + 因果建模 + 工艺评审 + 模型导出」的通用操作台。  
LIC1019B 只是内置示例项目，代码路径不绑定具体装置；任意装置可通过上传数据 + 角色/先验边表使用。

## 快速开始（uv）

环境要求：**Python 3.10+**，**uv**（没有的话执行一次 `pip install uv` 即可）。

```powershell
# 一键按锁文件精确安装依赖（uv.lock，117 个包，跨机器版本完全一致）
uv sync

# 启动（也可双击 start_demo.bat）
.venv\Scripts\python.exe -m streamlit run streamlit_app.py --server.port 8502 --server.address 127.0.0.1 --server.headless true
```

打开 `http://127.0.0.1:8502`；关闭 `causalflow-server` 窗口即可停止服务。

> uv 替代 pip 的原因：并行下载 + 全局缓存 + 毫秒级依赖解析，同样一套依赖（含 torch）pip 通常要十几分钟，uv 约 1~2 分钟。
> 兼容旧方式：`uv pip install -r requirements.txt -p .venv`（不读锁文件，按版本范围解析）。

局域网访问改成 `--server.address 0.0.0.0`，其他人访问 `http://你的局域网IP:8502`，需要本机常开并放行防火墙端口。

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
   选择方法：线性 Granger / 神经 Granger / 两法证据
   v2 工艺约束不占方法位：角色/禁止边/先验无证据，作为候选层过滤器生效
   真正执行算法，生成证据长表和候选边表

④ 工艺评审
   逐条改评审状态、滞后区间、评审人、工艺意见
   评审状态：待评审 / 已确认 / 观察 / 剔除 / 补数据 / 控制边 / 下游边 / 专家覆盖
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

## 目录结构

```text
cause_effect/
├── streamlit_app.py        # 操作台（调用 engine.py）
├── engine.py               # 两法证据引擎：数据准备 / 线性 / 神经 / v2 过滤 / 校验 / 导出
├── causalflow.py           # CLI 版流程（读已有 v2 边表，作为兼容入口）
├── draw_graph.py           # 旧图绘制脚本（未被 UI 调用）
├── app.html                # 静态演示页（未被 UI 调用）
├── pyproject.toml          # 项目定义（依赖声明）
├── uv.lock                 # 锁文件（精确版本 + hash，uv sync 用）
├── requirements.txt        # 兼容旧 pip 流程
├── start_demo.bat          # 一键启动（自动用 .venv）
├── templates/              # 模型指标 / 逐边消融 CSV 模板
├── configs/                # 工艺配置文件
├── data/                   # 内置示例数据
├── review/                 # 评审记录
├── outputs/                # 中间输出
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

可用环境变量 `CAUSALFLOW_DATA_STORE` 修改根目录。  
同一天第二次及以后锁定会生成 `YYYY-MM-DD_2`、`YYYY-MM-DD_3`，不覆盖当天更早的结果。  
每个目录包含 `graph.png`、`causal_graph.json`、`parents.csv`、`model_inputs.json`、`edges.csv`、`edges_confirmed.csv`、`manifest.json`，有训练反馈时还会有 `feedback/`。

## 注意

- 神经 Granger 依赖 PyTorch；未安装时 UI 会提示，不影响线性/两法（线性部分）。
- 图版本锁定后只读；重新评审需从当前版本新建 draft。
- 下游/控制边可进入 `model_inputs.json` 的 `predictive_features`，但不会进入 `parents.csv` 的 `causal_parent`。
- 页面表格为中文预览；下载的 CSV 保留英文字段名，供模型/脚本直接读取。
- `专家覆盖` 状态等价于人工确认，参与校验与导出。

## 给大模型的配置

锁定后除 `parents.csv` / `model_inputs.json` 外，还会生成 `model_ready.json`：

- 目标与 `target_index`；
- `channels` 通道顺序；
- 因果协变量、索引、滞后分钟/步数、重要性；
- `graph_version`、`data_hash`、`freq_min`。

操作台只输出图配置，不做窗口切分。  
TimesFM / Chronos 的 context、horizon、滑动窗口、标准化，由模型侧脚本读取 `model_ready.json` 后自行处理。
