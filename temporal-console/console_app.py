"""Local web console for the portable time-series discovery algorithm."""
import argparse
import re
import secrets
import subprocess
import tempfile
import threading
import time
import webbrowser
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.request import urlopen

from flask import Flask, abort, jsonify, request, send_from_directory
from werkzeug.serving import make_server

from settings import R, Path, json, sys, dump
from console_links import top_count, save_rules
from console_data import InvalidMeasurements, read_table, overview, prepare, preprocess, preview

app = Flask(__name__, static_folder="web", static_url_path="/web")
app.config["MAX_CONTENT_LENGTH"] = None
app.json.ensure_ascii = False
DEMO = R / "example"
RUNS = R / "运行结果"
IMAGES = R / "导出图片"
lock = threading.Lock()
sample = read_table(DEMO / "demo.csv")
sources = {"demo": (sample, overview(sample, "demo", "demo.csv"))}
documents = {}
parse_lock = threading.Lock()
job = {}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@app.before_request
def local_only():
    host = request.host
    if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::\d+)?", host):
        abort(403)
    if request.method == "POST":
        if request.headers.get("X-Console") != "local" or request.headers.get("Origin", request.host_url[:-1]) != request.host_url[:-1]:
            abort(403)


@app.after_request
def headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
    return response


@app.errorhandler(MemoryError)
def out_of_memory(_):
    return jsonify(error="本机可用内存不足，请释放内存或缩短建图区间后再试。"), 503


@app.errorhandler(ValueError)
def invalid(error):
    if isinstance(error, InvalidMeasurements):
        return jsonify(error=str(error), invalid=error.columns), 400
    return jsonify(error=str(error)), 400


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/health")
def health():
    return "temporal-console-v1"


@app.get("/api/demo")
def demo():
    return sources["demo"][1]


@app.get("/api/source")
def last_source():
    with lock:
        meta = sources[next(reversed(sources))][1]
        if job.get('form',{}).get('source') == meta['key']:
            return dict(meta, resumeConfig=dict(job["form"], id=job["id"]))
        return meta


def get_source(key):
    with lock:
        source = sources.get(key)
    if source is None:
        raise ValueError("数据已过期，请重新导入文件。")
    return source


@app.post("/api/preview")
def sample_rows():
    options = request.get_json()
    data, meta = get_source(options.get("source"))
    time_col = options.get("time")
    cols = options.get("columns", [])
    if (not isinstance(cols, list) or not cols or time_col not in meta["columns"]
            or any(c not in meta["columns"] or c == time_col for c in cols)):
        raise ValueError("请确认预览的时间列与变量。")
    return preview(data, time_col, cols[:12])


@app.post("/api/upload")
def upload():
    file = request.files.get("file")
    if not file or Path(file.filename).suffix.lower() not in {".csv", ".parquet"}:
        raise ValueError("请导入 CSV 或 Parquet 文件。")
    key = secrets.token_hex(12)
    name = Path(file.filename).name
    try:
        # Werkzeug has already spooled the file. Read that stream without a second copy.
        data = read_table(Path(name), file.stream)
        result = overview(data, key, name)
    except (ValueError, MemoryError):
        raise
    except Exception as exc:
        raise ValueError(f"无法读取数据文件，请检查格式。{exc}") from None
    with lock:
        # Keep the two latest uploads available across page refreshes.
        sources[key] = data, result
        while len(sources) > 3:
            expired = next(k for k in sources if k != "demo")
            del sources[expired]
            for token in [k for k, (owner, _) in documents.items() if owner == expired]:
                del documents[token]
    return result


@app.post("/api/process")
def upload_process():
    source = request.form.get("source")
    get_source(source)
    pdf, picture = request.files.get("pdf"), request.files.get("diagram")
    if not pdf or not picture or Path(pdf.filename).suffix.lower() != ".pdf" or (
            Path(picture.filename).suffix.lower() not in {".png", ".jpeg", ".jpg"}):
        raise ValueError("工艺分析需要一份 PDF 和一张 DCS 原图（PNG 或 JPG）。")
    with parse_lock:
        try:
            from process_constraints import parse
            evidence = parse(pdf.stream, picture.stream)
        except ImportError:
            raise ValueError("请先安装 requirements.txt 中的工艺资料解析依赖。") from None
    evidence.summary.update(pdf=Path(pdf.filename).name, diagram=Path(picture.filename).name)
    token = secrets.token_hex(16)
    with lock:
        if source not in sources:
            raise ValueError("数据已更换，请重新选择工艺资料。")
        documents[token] = (source, evidence)
        while len(documents)>12:
            del documents[next(iter(documents))]
    return dict(key=token, **evidence.summary)


def screen_process(options):
    token = options.get("process")
    with lock:
        pair = documents.get(token) if isinstance(token, str) else None
    if not pair or pair[0] != options.get("source"):
        raise ValueError("工艺资料已过期或与数据不对应，请重新上传或移除资料。")
    return pair[1].screen(options["target"], options["columns"], options.get("overrides"))


@app.post("/api/process/screen")
def review_process():
    options = request.get_json()
    _, meta = get_source(options.get("source"))
    cols = options.get("columns")
    allowed = set(meta["columns"])
    if (not isinstance(cols,list) or any(not isinstance(c,str) or c not in allowed for c in cols)
            or not isinstance(options.get("target"),str) or options["target"] not in allowed):
        raise ValueError("请核对目标及候选位号。")
    return screen_process(options)


def checked(*, materialize=True):
    options = request.get_json()
    limit = top_count(options)
    key = options.get("source")
    data, meta = get_source(key)
    name = meta["name"]
    target = options.get("target")
    sources_selected = options.get("columns", [])
    time_col = options.get("time")
    if not isinstance(target, str) or not target or target == time_col or target not in meta["columns"]:
        raise ValueError("请先选择一个目标变量，不能使用时间列。")
    if not isinstance(sources_selected, list) or not sources_selected:
        raise ValueError("请至少勾选一个候选影响变量。")
    if target in sources_selected:
        raise ValueError("目标变量不能同时作为候选影响变量。")
    available = set(meta["columns"])
    if any(not isinstance(n, str) or n == time_col or n not in available for n in sources_selected):
        raise ValueError("候选影响变量中有无效列，请重新选择。")
    # Preserve file order so the design matrix and matched seeds agree with the full graph.
    selected = set(sources_selected) | {target}
    if len(selected) != len(sources_selected) + 1:
        raise ValueError("候选影响变量不能重复。")
    report = None
    if options.get("process") is not None:
        report = screen_process(options)
        if not report["kept"]:
            raise ValueError("工艺筛选后没有可训练的候选，请查看筛选明细或调整选择。")
        selected = set(report["kept"]) | {target}
    elif options.get("overrides") or options.get("mode", "data") != "data":
        raise ValueError("请先上传工艺资料。")
    columns = [n for n in meta["columns"] if n in selected]
    frame, params = prepare(data, dict(options, columns=columns), materialize=materialize, auto=True)
    params.update(name=name, target=target, source="demo" if key == "demo" else "upload")
    params["mode"] = "process" if report else "data"
    if limit is not None:
        params.update(intermediate=True, topN=limit)
    if report:
        for col, reason in params.get("excluded", {}).items():
            report["kept"].pop(col, None)
            report["removed"][col] = "预处理 · "+reason
        params["processReport"] = report
    return frame, params


@app.post("/api/preprocess")
def candidate_profile():
    cfg = request.get_json()
    data, _ = get_source(cfg.get("source"))
    return preprocess(data, cfg.get("time"), cfg.get("until", ""))


@app.post("/api/check")
def check():
    return checked(materialize=False)[1]


def status():
    # Called under lock. A successful worker publishes run.json atomically.
    if not job:
        return {"state": "idle"}
    uid, proc = job["id"], job["process"]
    folder = RUNS / uid
    result = dict(id=uid, name=job["name"], target=job["target"],
                  seconds=int(time.monotonic() - job["start"]), mode=job.get("mode","data"))
    code = proc.poll()
    if code is None:
        staging = Path(job["tmp"].name)
        work = staging / "graph"
        progress_file = staging / "link-progress.json"
        link = read_json(progress_file) if progress_file.exists() else None
        if link:
            work = staging / link["folder"] / "graph"
        base = sum((work / "base" / f"{i}.npz").exists() for i in range(5))
        joint = sum((work / f"{i}.npz").exists() for i in range(5))
        if base < 5:
            stage = f"基础模型训练 · 第 {base + 1} / 5 段"
        elif joint < 5:
            stage = f"联合检验与滞后定位 · 第 {joint + 1} / 5 段"
        else:
            stage = "构建网络与整理输出"
        progress = (base + joint) * 9 + 3
        if job.get("form", {}).get("intermediate"):
            progress = max(1, progress // 4)
            if link:
                i, total = link["number"], link["count"]
                stage = f'中间滞后 {i}/{total} · {link["target"]} · {stage}'
                progress = 25 + int(74 * (i - 1 + (base + joint) / 10) / total)
            result["directReady"] = (folder / "run.json").exists()
        return dict(result, state="running", stage=stage, progress=progress)
    if "state" not in job:
        tmp = job.pop("tmp")
        log = (Path(tmp.name) / "run.log").read_text(encoding="utf8", errors="replace").strip()
        if folder.is_dir():
            (folder / "run.log").write_text(log, encoding="utf8")
        tmp.cleanup()
        if code == 0 and (folder / "run.json").exists():
            job["state"] = "finished"
        elif job.get("stopped"):
            job["state"] = "cancelled"
        else:
            job["state"] = "failed"
            job["error"] = log.splitlines()[-1][:500] if log else f"分析进程已退出（{code}）"
    return dict(result, state=job["state"], error=job.get("error"), directReady=(folder / "run.json").exists())


@app.post("/api/run")
def run():
    frame, params = checked()
    with lock:
        if status()["state"] == "running":
            return jsonify(error="已有分析在运行，请等待结束或停止当前任务。"), 409
        now = datetime.now()
        uid = now.strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4)
        params["created"] = now.strftime("%Y-%m-%d %H:%M:%S")
        tmp = tempfile.TemporaryDirectory(prefix="temporal-")
        staging = Path(tmp.name)
        try:
            if params.get("intermediate") and params.get("processReport"):
                token = request.get_json()["process"]
                owner, evidence = documents.get(token, (None, None))
                if owner != request.get_json()["source"] or evidence is None:
                    raise ValueError("工艺资料已过期，请重新导入。")
                save_rules(evidence, staging / "rules.json")
            frame.to_parquet(staging / "input.parquet", index=True)
            dump(params, staging / "params.json")
            with (staging / "run.log").open("wb") as log:
                proc = subprocess.Popen(
                    [sys.executable, "-X", "utf8", "-u", str(R / "console_worker.py"), str(staging), str(RUNS / uid)],
                    cwd=R, stdout=log, stderr=subprocess.STDOUT)
        except Exception:
            tmp.cleanup()
            raise
        job.clear()
        job.update(id=uid, name=params["name"], target=params["target"], mode=params["mode"],
                   tmp=tmp, process=proc, start=time.monotonic())
        options = request.get_json()
        job["form"] = dict(source=options["source"], time=params["time"], target=params["target"],
                           columns=options["columns"], interval=params["interval"], maxlag=params["maxlag"],
                           until=params["until"], includeNamed=options.get("includeNamed") is True)
        if params.get("intermediate"):
            job["form"].update(intermediate=True, topN=params["topN"])
        if params.get("processReport"):
            job["form"].update(material=dict(params["processReport"]["files"], key=options["process"]),
                               overrides=options.get("overrides",{}))
        def collect():
            proc.wait()
            with lock:
                if job.get("process") is proc:
                    status()
        threading.Thread(target=collect,daemon=True).start()
        return status()


@app.get("/api/job")
def current():
    with lock:
        return status()


@app.post("/api/cancel/<uid>")
def cancel(uid):
    with lock:
        if uid != job.get("id"):
            abort(404)
        if status()["state"] == "running":
            job["stopped"] = True
            job["process"].terminate()
            job["process"].wait(timeout=10)
        return status()


def result_dir(uid):
    if uid == "demo":
        return DEMO / "result"
    folder = RUNS / uid
    if not re.fullmatch(r"\d{8}_\d{6}_\w+", uid) or not (folder / "run.json").is_file():
        abort(404)
    return folder


@app.get("/api/history")
def history():
    items = []
    for file in sorted(RUNS.glob("*/run.json"), reverse=True):
        if re.fullmatch(r"\d{8}_\d{6}_\w+", file.parent.name):
            items.append(dict(id=file.parent.name, **read_json(file)))
    items.append(dict(id="demo", **read_json(DEMO / "result" / "run.json")))
    return items


@app.get("/api/result/<uid>")
def result(uid):
    folder = result_dir(uid)
    data = dict(id=uid, config=read_json(folder / "run.json"), **read_json(folder / "graph.json"))
    if data["config"].get("intermediate") and (folder / "intermediate.json").exists():
        data["intermediate"] = read_json(folder / "intermediate.json")
    return data


def check_image(data, kind):
    if kind == "png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or not data.endswith(b"IEND\xaeB\x60\x82"):
            raise ValueError("PNG 图片不完整。")
        return
    # The renderer only needs static SVG shapes, text and internal paint references.
    tags = {"svg", "defs", "linearGradient", "stop", "marker", "path", "rect",
            "g", "text", "title", "circle"}
    namespace = "{http://www.w3.org/2000/svg}"
    if kind != "svg" or not data.startswith(b"<svg ") or b"<!" in data or b"<?" in data:
        raise ValueError("请导出 PNG 或 SVG 图片。")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise ValueError("SVG 图片不完整。") from None
    for el in root.iter():
        if el.tag not in {namespace + tag for tag in tags}:
            raise ValueError("SVG 中存在不支持的元素。")
        for k, v in el.attrib.items():
            attr = k.split("}")[-1].lower()
            if attr.startswith("on") or attr in ("href", "style", "base"):
                raise ValueError("SVG 中存在不支持的属性。")
            if attr in ("fill", "stroke", "marker-end") and not re.fullmatch(
                    r"(?:#[\da-fA-F]{3,8}|[a-z]+|url\(#[\w-]+\))", v):
                raise ValueError("SVG 只允许引用图内的样式。")


@app.post("/api/image/<uid>/<kind>")
def save_image(uid, kind):
    result_dir(uid)
    if not request.content_length or request.content_length > 32 * 1024 * 1024:
        raise ValueError("导出图片为空或超过 32 MB。")
    data = request.get_data()
    check_image(data, kind)
    IMAGES.mkdir(exist_ok=True)
    name = f"时序网络_{uid}_{datetime.now():%Y%m%d_%H%M%S_%f}.{kind}"
    with (IMAGES / name).open("xb") as handle:
        handle.write(data)
    return dict(name=name, path=str(IMAGES / name))


@app.get("/api/image/<name>")
def fetch_image(name):
    if not re.fullmatch(r"时序网络_\w+\.(png|svg)", name):
        abort(404)
    return send_from_directory(IMAGES, name, as_attachment=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8516)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    if args.open:
        try:
            with urlopen(url + "api/health", timeout=.4) as r:
                if r.read(30) == b"temporal-console-v1":
                    webbrowser.open(url)
                    return
        except OSError:
            pass
    server = make_server("127.0.0.1", args.port, app, threaded=True)
    print(f"时序因果操作台  {url}   按 Ctrl+C 结束服务", flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    finally:
        with lock:
            if status()["state"] == "running":
                job["process"].terminate()
                job["process"].wait()
                status()


if __name__ == "__main__":
    main()
