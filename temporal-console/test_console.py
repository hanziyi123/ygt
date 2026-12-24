"""Local tests. The optional end-to-end run takes about half a minute on CPU."""
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import console_app as server
from console_data import prepare
from settings import origins, pd

HEADERS = {"X-Console": "local"}


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()
        self.data = server.sources["demo"][0]
        self.options = dict(source="demo", time="clock", columns=list(self.data)[1:],
                            interval="30s", maxlag=6, until="")
        self.focused = self.options | dict(target="state", columns=["flow", "feed", "out"])

    def test_target_is_required_and_exclusive(self):
        for override in [dict(target=None), dict(target=""), dict(target="clock"), dict(target="unknown"),
                         dict(target=["state"]), dict(columns=[]), dict(columns=["state"]),
                         dict(columns=["flow","flow"]), dict(columns=["feed","clock"])]:
            for endpoint in ("/api/check", "/api/run"):
                response = self.client.post(endpoint, json=self.focused | override, headers=HEADERS)
                self.assertEqual(response.status_code, 400, override)
        response = self.client.post("/api/check", json=self.focused | dict(columns=["flow"]), headers=HEADERS)
        self.assertEqual(response.json["target"], "state")
        self.assertEqual(response.json["columns"], ["flow", "state"])

    def test_target_lag_selection(self):
        from study import plan
        frame, _ = prepare(self.data, self.options)
        for lag in [6, 20]:
            full = next(plan(frame, lag, "expanding"))[-1]
            single = next(plan(frame, lag, "expanding", target_index=2))[-1]
            self.assertEqual(set(single), {(i, 2) for i in range(4)})
            for key, value in single.items():
                self.assertEqual(value.tolist(), full[key].tolist())

    def test_unusable_columns_reported_together(self):
        data = self.data.assign(feed=0, flow="text", out=float("nan"))
        with patch.dict(server.sources, {"demo": (data, server.sources["demo"][1])}):
            response = self.client.post("/api/check", json=self.focused, headers=HEADERS)
            self.assertEqual(response.status_code, 400)
            self.assertCountEqual(response.json["invalid"], ["feed", "flow", "out"])
            response = self.client.post("/api/check", json=self.focused | dict(target="feed", columns=["state"]), headers=HEADERS)
            self.assertEqual(response.json["invalid"], ["feed"])
            self.assertIn("目标变量", response.json["error"])

    def test_auto_preprocess_csv_and_parquet(self):
        d = self.data.rename(columns={"flow": "流量.PV", "out": "调节.MV", "feed": "给料.OUT"})
        d["序号"] = range(len(d))
        d["位号"] = "T"
        d["PIC.SV"] = d.state
        d["温度设定值"] = d.state
        d["FIC_sp"] = d.state
        d["FIC_SPAN.PV"] = d.state
        d["恒定值"] = 1
        d["空列"] = float("nan")
        d["文本"] = "mode"
        d["无穷"] = float("inf")
        d["仅后期变化"] = d.state
        d.loc[:1000, "仅后期变化"] = 0.
        for ext in ("csv", "parquet"):
            file = io.BytesIO()
            if ext == "csv":
                d.to_csv(file, index=False)
            else:
                d.to_parquet(file, index=False, row_group_size=500)
            file.seek(0)
            meta = self.client.post("/api/upload", headers=HEADERS,
                                    data={"file": (file, "preprocess."+ext)}).json
            cfg = self.focused | dict(source=meta["key"], columns=[n for n in d if n not in ("clock", "state")])
            def post(endpoint, **updates):
                response = self.client.post("/api/"+endpoint, json=cfg | updates, headers=HEADERS)
                self.assertEqual(response.status_code, 200, response.json)
                return response.json
            profile = post("preprocess")
            self.assertEqual(profile["named"], {"序号":"标识列", "位号":"标识列", "PIC.SV":"设定值",
                                                "FIC_sp":"设定值", "温度设定值":"设定值"})
            self.assertEqual(profile["invalid"], {"位号":"非数值", "空列":"全空", "恒定值":"恒定", "文本":"非数值", "无穷":"含无穷值"})
            keep = ["流量.PV","给料.OUT","state","调节.MV","FIC_SPAN.PV","仅后期变化"]
            checked = post("check")
            self.assertEqual(checked["columns"], keep)
            self.assertEqual(checked["valid"], 1994)
            self.assertEqual(checked["excluded"], profile["invalid"] | profile["named"])
            self.assertEqual(post("preprocess", until=str(d.clock[950]))["invalid"]["仅后期变化"], "恒定")
            self.assertEqual(post("check", until=str(d.clock[950]))["columns"], keep[:-1])
            self.assertIn("PIC.SV", post("check", includeNamed=True)["columns"])
            self.assertEqual(post("check", target="PIC.SV", columns=["state","序号"])["columns"], ["state","PIC.SV"])
            data, _ = server.get_source(meta["key"])
            frame, params = prepare(data, cfg | dict(columns=list(d)[1:]), auto=True)
            self.assertEqual(list(frame), keep)
            self.assertEqual(params["valid"], checked["valid"])
            self.assertIn("序号", data.columns)

    def test_batched_parquet_matches_full_frame(self):
        from console_data import read_table
        size = 40001
        cols = [f"sensor{i}" for i in range(103)]
        data = pd.DataFrame({c: range(size) for c in cols}, dtype="float64")
        data["clock"] = pd.date_range("2025-01-01", periods=size, freq="30s")
        data.loc[1000, cols[0]] = float("nan")
        data.loc[2000, cols[-1]] = float("nan")
        cfg = self.options | dict(columns=cols, until=str(data.clock[30000]))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wide.parquet"
            data.iloc[::-1].to_parquet(path, index=False)
            source = read_table(path)
            try:
                with patch.object(source, "select", wraps=source.select) as reads:
                    _, info = prepare(source, cfg, materialize=False)
                    self.assertTrue(all(len(call.args[0]) < len(cols) for call in reads.call_args_list))
                frame, trained = prepare(source, cfg)
            finally:
                source.close()
        self.assertEqual(info, trained)
        self.assertEqual(info["valid"], 30001 - 6 - 2 * 7)
        pd.testing.assert_frame_equal(frame, data.iloc[:30001].set_index("clock"), check_freq=False)

    def test_grid_and_cutoff(self):
        _, info = prepare(self.data, self.options)
        self.assertEqual(info["valid"], 1994)
        _, info = prepare(self.data.drop(index=150), self.options | {"until":"2020-01-01 08:00:00"})
        self.assertEqual((info["rows"], info["missing"], info["valid"]), (961, 1, 948))

    def test_invalid_inputs(self):
        for data, update in [
            (self.data.assign(flow=0), {}),
            (self.data.assign(feed=float("inf")), {}),
            (self.data.assign(clock="2020-01-01"), {}),
            (self.data, dict(columns=["state"])), (self.data, dict(interval="1min")),
            (self.data, dict(maxlag=1700)), (self.data, dict(until="not-a-date")),
        ]:
            with self.subTest(update=update), self.assertRaises(ValueError):
                prepare(data, self.options | update)

    def test_no_fixed_upload_or_grid_limits(self):
        self.assertIsNone(server.app.config["MAX_CONTENT_LENGTH"])
        d = self.data.copy()
        d.loc[d.index[-1], "clock"] = "2026-01-01 00:00:00"
        for i in range(7):
            d[f"extra{i}"] = d.flow + i
        cfg = self.options | dict(columns=list(d)[1:])
        frame, info = prepare(d, cfg, materialize=False)
        self.assertIsNone(frame)
        self.assertGreater(info["rows"], 5_000_000)
        self.assertGreater(info["rows"] * len(cfg["columns"]), 50_000_000)
        self.assertEqual(info["valid"], 1993)
        self.assertEqual(info["missing"], info["rows"] - len(d))

    def test_sparse_check_matches_training(self):
        d = self.data.drop(index=[0, 250, 251, 1500]).copy()
        d.loc[[1, 300, 302, 1201, 1999], "state"] = float("nan")
        d.clock = pd.to_datetime(d.clock)
        for lag in (1, 6, 100):
            cfg = self.options | dict(maxlag=lag)
            frame, _ = prepare(d, cfg)
            _, info = prepare(d, cfg, materialize=False)
            self.assertEqual(info["valid"], len(origins(frame.to_numpy(), lag)))
            self.assertEqual(info["missing"], frame.isna().any(axis=1).sum())

    def test_upload(self):
        for ext in ("csv", "parquet"):
            d = self.data.rename(columns={"clock":"采样时间", "state":"测量值"})
            file = io.BytesIO()
            if ext == "csv":
                d.to_csv(file, index=False, encoding="gb18030")
            else:
                d.set_index("采样时间").to_parquet(file)
            file.seek(0)
            resp = self.client.post("/api/upload", headers=HEADERS,
                                    data={"file":(file, "测量."+ext)})
            self.assertEqual(resp.status_code, 200, resp.data)
            cfg = self.focused | dict(time="采样时间", source=resp.json["key"], target="测量值")
            self.assertEqual(self.client.post("/api/check", json=cfg, headers=HEADERS).json["valid"], 1994)

    def test_local_access(self):
        self.assertEqual(self.client.post("/api/run", json=self.options).status_code, 403)
        self.assertEqual(self.client.get("/api/history", headers={"Host":"example.org"}).status_code, 403)
        self.assertEqual(self.client.get("/api/result/demo").status_code, 200)
        self.assertEqual(self.client.get("/api/result/other").status_code, 404)

    def test_sparse_upload_preview_and_refresh(self):
        def strict(response):
            self.assertEqual(response.status_code, 200, response.data[:200])
            return json.loads(response.data, parse_constant=self.fail)

        for ext in ("csv", "parquet"):
            data = self.data.copy()
            data.loc[:99, ["flow", "state", "feed", "out"]] = float("nan")
            data.loc[101, "state"] = float("nan")
            fp = io.BytesIO()
            if ext == "parquet":
                data.to_parquet(fp, index=False)
            else:
                data.to_csv(fp, index=False)
            fp.seek(0)
            meta = strict(self.client.post("/api/upload", headers=HEADERS,
                                           data={"file":(fp, "空值."+ext)}))
            self.assertEqual(strict(self.client.get("/api/source")), meta)
            cfg = self.options | dict(source=meta["key"], columns=["state","flow"])
            preview = strict(self.client.post("/api/preview", json=cfg, headers=HEADERS))
            self.assertEqual(preview["start"], 100)
            self.assertIsNone(preview["rows"][1][1])
            self.assertAlmostEqual(float(preview["rows"][0][1]), data.state[100])
            cfg.update(target="state", columns=["flow"])
            stats = strict(self.client.post("/api/check", json=cfg, headers=HEADERS))
            self.assertEqual(stats["missing"], 101)
            self.assertEqual(stats["rows"], 2000)
            self.assertEqual(stats["valid"], 1892)

    def test_output(self):
        image = b'<svg xmlns="http://www.w3.org/2000/svg"><text>demo</text></svg>'
        with tempfile.TemporaryDirectory() as temp, patch.object(server, "IMAGES", Path(temp)):
            path = "/api/image/demo/svg"
            saved = self.client.post(path, data=image, headers=HEADERS)
            self.assertEqual(saved.status_code, 200)
            with self.client.get("/api/image/" + saved.json["name"]) as response:
                self.assertEqual(response.data, image)
            self.assertEqual(self.client.post(path, data=b"not an image", headers=HEADERS).status_code, 400)
            self.assertEqual(self.client.post("/api/image/demo/png", data=image, headers=HEADERS).status_code, 400)

    def test_built_in_graph(self):
        expected = server.read_json(server.DEMO / "result" / "graph.json")
        graph = self.client.get("/api/result/demo").json
        self.assertEqual(graph["records"], expected["records"])
        self.assertEqual(sum(e["confirmed"] for e in graph["records"]), 3)
        self.assertEqual(self.client.get("/api/matrix/demo/2").status_code, 404)
        self.assertEqual(self.client.get("/api/export/demo/all.zip").status_code, 404)

    @unittest.skipUnless(os.getenv("TEST_TRAIN"), "Set TEST_TRAIN=1 to run training")
    def test_first_column_target_one_candidate(self):
        from discover import discover
        frame, _ = prepare(self.data, self.options | dict(columns=["flow", "feed"]))
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / "result"
            discover(frame, 6, dest, graph_target="flow")
            records = server.read_json(dest / "graph.json")["records"]
            self.assertEqual([(r["source"], r["target"]) for r in records], [("feed", "flow")])

    @unittest.skipUnless(os.getenv("TEST_TRAIN"), "Set TEST_TRAIN=1 to run training")
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(server,"RUNS",Path(folder)):
            for cancel in (True, False):
                result = self.client.post("/api/run", json=self.focused, headers=HEADERS)
                self.assertEqual(result.status_code, 200, result.data)
                uid = result.json["id"]
                if cancel:
                    stopped = self.client.post("/api/cancel/"+uid, headers=HEADERS)
                    self.assertEqual(stopped.json["state"], "cancelled")
                    self.assertFalse((Path(folder)/uid).exists())
                    continue
                for _ in range(180):
                    state = self.client.get("/api/job").json
                    if state["state"] != "running":
                        break
                    time.sleep(1)
                self.assertEqual(state["state"], "finished", state)
                self.assertEqual(self.client.get("/api/history").json[0]["id"], uid)
                dest = Path(folder) / uid
                expected = {"graph.json", "edges.csv", "metadata.json"}
                self.assertEqual({f.name for f in dest.iterdir()}, expected | {"run.json","run.log"})
                full = server.read_json(server.DEMO / "result" / "graph.json")
                records = [e for e in full["records"] if e["target"] == "state"]
                self.assertEqual(server.read_json(dest/"graph.json")["records"], records)
                self.assertEqual(server.read_json(dest/"metadata.json")["target"], "state")
                self.assertEqual(server.read_json(dest/"run.json")["target"], "state")
                self.assertEqual(pd.read_csv(dest/"edges.csv").target.tolist(), ["state"]*3)


if __name__ == "__main__":
    unittest.main()
