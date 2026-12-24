"""Run one validated analysis in a process that can be stopped independently."""
from shutil import copyfile

from settings import Path, sys, json, pd, dump
from discover import discover


def train(staging, out):
    params = json.loads((staging / "params.json").read_text(encoding="utf-8"))
    data = pd.read_parquet(staging / "input.parquet")
    report = params.get("processReport")
    if params.get("mode") == "process":
        if not report or set(data.columns) != set(report["kept"]) | {params["target"]}:
            raise ValueError("训练数据与工艺筛选清单不一致。")
        print("工艺约束", len(report["kept"]), "个候选参与训练，排除", len(report["removed"]), flush=True)
    work = staging / "graph"
    graph = discover(data, params["maxlag"], work, graph_target=params["target"])
    out.mkdir(parents=True, exist_ok=False)
    for name in ("graph.json", "edges.csv", "metadata.json"):
        copyfile(work / name, out / name)
    if report:
        dump(report, out / "process.json")
        meta = json.loads((out / "metadata.json").read_text(encoding="utf8"))
        dump(dict(meta, mode="process", processFile="process.json"), out / "metadata.json")
    dump(params, out / "run.tmp")
    (out / "run.tmp").replace(out / "run.json")
    if params.get("intermediate"):
        from console_links import build_links
        build_links(staging, out, data, params, graph, discover)


if __name__ == "__main__":
    train(Path(sys.argv[1]), Path(sys.argv[2]))
