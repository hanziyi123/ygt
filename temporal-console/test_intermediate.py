"""Tests for optional graph orchestration. No site data required."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import console_app as server
from console_links import build_links, top_count, save_rules, read_rules
from process_constraints import Evidence


class IntermediateTests(unittest.TestCase):
    def setUp(self):
        self.sample = server.sources["demo"][0]
        self.graph = server.read_json(server.DEMO / "result" / "graph.json")
        self.evidence = Evidence()
        self.evidence.table([["Source","Target"],["flow","state"],["feed","state"],["flow","feed"]],"p1")
        self.opts = dict(source="demo", time="clock", columns=["out","flow","feed"],
                         target="state", interval="30s", maxlag=6, until="")
        self.client = server.app.test_client()

    def test_disabled_and_default(self):
        self.assertIsNone(top_count({"topN": 2}))
        self.assertIsNone(top_count({"intermediate": False, "topN": 3}))
        self.assertEqual(top_count({"intermediate": True}), 7)
        for n in [0,-1,True,None,"3",2.5]:
            with self.assertRaises(ValueError):
                top_count({"intermediate": True, "topN": n})
        cfg = self.client.post("/api/check", json=self.opts, headers={"X-Console":"local"}).json
        self.assertNotIn("intermediate", cfg)
        self.assertNotIn("topN", cfg)

    def test_rank_and_direction(self):
        calls = []
        def record(data, lag, folder, *, graph_target):
            calls.append((list(data), graph_target, lag))
            return dict(records=[dict(source=s,target=graph_target) for s in data if s!=graph_target])
        graph = dict(records=[dict(source=s, target="state", weight=w, confirmed=w>0)
                              for s,w in [("out",20), ("feed",30), ("flow",50)]])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            opts = self.opts | dict(mode="data", topN=2)
            build_links(p,p,self.sample,opts,graph,record)
            self.assertEqual(calls, [(["flow","feed"],"flow",6),(["flow","feed"],"feed",6)])
            self.assertEqual(graph["records"][0]["weight"],20)
            calls.clear()
            save_rules(self.evidence, p/"rules.json")
            self.assertEqual(read_rules(p/"rules.json").screen("feed",["flow"]),self.evidence.screen("feed",["flow"]))
            build_links(p,p,self.sample,opts|dict(mode="process"),graph,record)
            self.assertEqual(calls, [(["flow","feed"],"feed",6)])
            calls.clear()
            for count in [0,1]:
                build_links(p,p,self.sample,opts,dict(records=graph["records"][:count]),record)
                result = server.read_json(p/"intermediate.json")
                self.assertEqual(len(result["nodes"]),count)
                self.assertFalse(result["records"])
            self.assertFalse(calls)

    @unittest.skipUnless(os.getenv("TEST_TRAIN"), "Enable TEST_TRAIN for the training worker")
    def test_process_job(self):
        # /api/source returns the most recently uploaded dataset. Isolate this demo run.
        self.enterContext(patch.dict(server.sources, {"demo": server.sources["demo"]}, clear=True))
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,"RUNS",Path(tmp)), \
                patch.object(server,"job",{}), patch.dict(server.documents,{"docs":("demo",self.evidence)}):
            cfg = self.opts | dict(process="docs", mode="process", intermediate=True)
            r = self.client.post("/api/run", json=cfg, headers={"X-Console":"local"})
            self.assertEqual(r.status_code,200,r.data)
            state=r.json
            self.assertEqual(self.client.get("/api/source").json["resumeConfig"]["topN"],7)
            for _ in range(180):
                if state["state"]!="running":
                    break
                time.sleep(1)
                state=self.client.get("/api/job").json
            self.assertEqual(state["state"],"finished",state)
            data=self.client.get("/api/result/"+state["id"]).json
            network=data["intermediate"]
            self.assertEqual(network["requested"],7)
            self.assertEqual(set(network["nodes"]),{"feed","flow"})
            self.assertEqual([(e["source"],e["target"]) for e in network["records"]],[("flow","feed")])
            self.assertIn("feed",network["excluded"]["flow"])


if __name__ == "__main__":
    unittest.main()
