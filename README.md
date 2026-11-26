# 因果图流程化操作台

这是一个用于“原始数据 + 工艺资料 + 因果建模 + 工艺评审 + 模型导出”的引导式操作台。  
当前版本为通用流程模板，不内置具体工厂案例数据；用户需要按步骤上传自己的数据与资料。

## 当前流程

```text
① 数据准备
   上传过程数据 CSV/Parquet
   上传点位表
   上传 P&ID / DCS / 控制组态等资料

② 工艺先验
   选择目标变量
   给每个变量指定角色：
   直接父节点 / 上游变量 / 下游变量 / 控制变量 / 缺失需补测

③ 因果图构建
   设置最大滞后
   选择方法：线性 Granger / 神经 Granger / v2工艺约束图 / 三法并集
   生成候选边表

④ 工艺评审
   中文评审状态
   填写评审人
   填写工艺意见 / 批注
   修改滞后区间
   保存后返回第③步继续修正因果图

⑤ 校验锁定
   检查已确认边
   检查滞后区间
   检查下游变量不能作为父节点
   检查 DAG / 环路

⑥ 模型导出
   生成版本目录
   导出 causal_graph.json
   导出 edges.csv
   供时序模型训练使用

⑦ 训练反馈
   预留模型结果、逐边消融、误差工况回流接口
```

## 启动

```bash
cd causalflow_mvp
python -m streamlit run streamlit_app.py --server.port 8502 --server.address 127.0.0.1 --server.headless true
```

## 目录结构

```text
causalflow_mvp/
├── streamlit_app.py        # 引导式操作台
├── causalflow.py           # CLI 版流程
├── draw_graph.py           # 图绘制
├── app.html                # 静态演示页
├── configs/
├── data/
├── review/
├── outputs/
├── uploads/                # 用户上传资料
└── runs/                   # 每次导出的版本目录
```

## 注意

- 当前版本重点完成“流程引导 + 评审界面 + 校验 + 导出”。
- Granger / 神经因果算法尚未在 Streamlit 中动态执行，当前第③步先生成候选边表。
- 后续版本将把 `linear_granger.py`、`neural_granger.py` 和 `v2_graph.py` 接入按钮触发任务队列。
