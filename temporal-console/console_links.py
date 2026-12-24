"""Optional second pass for the console. Reuses the original single-target pipeline."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from settings import dump


def top_count(options):
    enabled = options.get("intermediate", False)
    if type(enabled) is not bool:
        raise ValueError("请确认中间滞后开关。")
    if not enabled:
        return None
    top = options.get("topN", 7)
    if type(top) is not int or top < 1:
        raise ValueError("取前 N 名必须填写正整数。")
    return top


def save_rules(evidence, path):
    # Parsed evidence is local to the job. Never copy raw PDF or DCS files.
    dump(dict(groups={k: sorted(v) for k, v in evidence.groups.items()},
              stages={k: sorted(v) for k, v in evidence.stages.items()},
              routes=dict(evidence.routes), labels=evidence.labels,
              prefixes=evidence.prefixes, points=sorted(evidence.points),
              diagram=sorted(evidence.diagram), summary=evidence.summary), path)


def read_rules(path):
    from process_constraints import Evidence
    meta = json.loads(path.read_text(encoding="utf8"))
    ev = Evidence()
    for attr in ("groups", "stages"):
        getattr(ev, attr).update({k: set(v) for k, v in meta[attr].items()})
    ev.routes.update(meta["routes"])
    for attr in ("labels", "prefixes", "summary"):
        setattr(ev, attr, meta[attr])
    ev.points, ev.diagram = set(meta["points"]), set(meta["diagram"])
    return ev


def publish(path, obj):
    tmp = path.with_suffix(".tmp")
    dump(obj, tmp)
    tmp.replace(path)


def build_links(staging, out, data, params, graph, discover):
    top = params["topN"]
    ranked = sorted((r for r in graph["records"] if r["confirmed"]
                     and r["target"] == params["target"]), key=lambda r: -r["weight"])
    names = [r["source"] for r in ranked[:top]]
    evidence = read_rules(staging / "rules.json") if params["mode"] == "process" else None
    edges, excluded, messages = [], {}, {}
    # Only the selected parents enter this pass. Never renormalize the original weights.
    for i, target in enumerate(names, 1):
        choices = [s for s in names if s != target]
        reasons = {}
        if evidence and choices:
            try:
                report = evidence.screen(target, choices)
            except ValueError as exc:
                # A manually included point may not have a unique match as a destination.
                messages[target] = str(exc)
                continue
            excluded[target] = report["removed"]
            reasons = report["kept"]
            choices = list(reasons)
        if not choices:
            continue
        with TemporaryDirectory(dir=staging, prefix="link-") as temp:
            work = Path(temp) / "graph"
            publish(staging / "link-progress.json",
                    dict(number=i, count=len(names), target=target, folder=Path(temp).name))
            frame = data[[s for s in names if s == target or s in choices]]
            print("中间滞后", i, "/", len(names), target, len(choices), flush=True)
            try:
                result = discover(frame, params["maxlag"], work, graph_target=target)
            except ValueError as exc:
                messages[target] = str(exc)
                continue
            for edge in result["records"]:
                if edge["target"] != target or edge["source"] not in choices:
                    raise ValueError("中间滞后返回了范围外的节点。")
                edges.append(dict(edge, reason=reasons.get(edge["source"], "")))
    publish(out / "intermediate.json", dict(nodes=names, requested=top, records=edges,
            excluded=excluded, messages=messages))
