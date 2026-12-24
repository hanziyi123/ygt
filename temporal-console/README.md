# 时序因果建图操作台

## 用 uv 运行

安装 Git 和 uv 后，在终端执行以下命令。已有仓库副本时，直接进入 `temporal-console` 目录。

```powershell
git clone https://cnb.cool/Simulation_AI_Team/cause_effect.git
cd cause_effect/temporal-console
uv sync --locked
uv run --locked python -X utf8 console_app.py --open
```

默认使用 Python 3.13。首次同步时 uv 会在本目录创建 `.venv` 并安装锁定依赖。浏览器会自动打开 [本机操作台](http://127.0.0.1:8516/)。需要更换端口时在启动命令末尾加 `--port 8517`。按 Ctrl+C 停止服务。

## 建图和导出

1. 用内置示例查看图谱，或上传 CSV、Parquet 数据并选择时间列、目标变量和候选影响变量。候选框可用中文、字母或数字搜索，多个关键词用空格分隔，回车切换勾选。
2. 只上传数据时，操作台执行纯数据分析。附带工艺 PDF 和 DCS 图时，可核对工艺筛选结果后再建图。
3. 核对采样间隔和最大滞后步数，点击「开始建图」。目标位于环绕图中心，父节点按重要性从正上方顺时针排列。卡片同时显示重要性和按采样间隔换算的滞后时间。「未定位」表示尚未确定滞后时间。
4. 「中间滞后」默认关闭。如需查看父节点之间的关系，在开始建图前勾选并设置取前 N 名，默认 7 名。第二阶段只在入选父节点间检验，使用工艺资料时会按每个去向重新筛选。原始目标内重要性保持不变。
5. 可切换查看环绕图和已生成的中间滞后网络，点击节点查看检验详情，或将当前视图导出为 PNG、SVG。详细说明见[使用说明](使用说明.md)。

运行结果、导出图片与本地环境均由本目录的忽略规则排除。提交代码时请勿加入实际生产数据、工艺文件或个人配置。

## 验证

```powershell
uv run --locked python -X utf8 -m unittest test_console test_process test_intermediate
```

如需同时运行内置数据的训练测试，在 PowerShell 中先设置 `$env:TEST_TRAIN = "1"`。这些测试会额外运行模型训练。
