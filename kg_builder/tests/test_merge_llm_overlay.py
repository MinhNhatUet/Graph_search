import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
from merge_llm_overlay import merge  # noqa: E402


def node(i, label, name, **p):
    return {"id": i, "labels": [label], "properties": {"name": name, "domain": "economy", **p}}


def edge(i, t, s, d, **p):
    return {"id": i, "type": t, "start": s, "end": d, "properties": p}


class MergeOverlayTest(unittest.TestCase):
    def test_overlay(self):
        rule = {"source": "rule", "confidence": 0.9, "status": "accepted", "evidence": "x", "run_id": "r"}
        base_n = [node("org:fpt", "Organization", "Tập đoàn FPT", aliases=["FPT"], source_ids=["u-fpt"]),
                  node("s1", "Organization", "Shop 1", source_ids=["s1"]),
                  node("s2", "Organization", "Shop 1 dup", source_ids=["s2"]),
                  node("loc:p:ha-noi", "Location", "Hà Nội", domain="shared")]
        base_r = [edge("rel:0", "located_in", "s1", "loc:p:ha-noi", **rule),
                  edge("rel:1", "located_in", "s2", "loc:p:ha-noi", **rule)]
        llm = {"source": "kg-gen-typed", "confidence": 0.7, "status": "accepted", "evidence": "câu"}
        fpt_n = [node("u-fpt", "Organization", "FPT", wikidata_id="Q1"),
                 node("kg:trương gia bình", "Person", "Trương Gia Bình"),
                 node("kg:mila", "Organization", "Mila")]
        fpt_r = [edge("kg_0", "holds_position", "kg:trương gia bình", "u-fpt", title="Chủ tịch", **llm),
                 edge("kg_1", "partner_of", "u-fpt", "kg:mila", **llm),
                 edge("kg_2", "located_in", "u-fpt", "loc:p:ha-noi", **llm),
                 edge("x", "located_in", "u-fpt", "loc:p:ha-noi", **rule)]
        with tempfile.TemporaryDirectory() as tmp:
            for d, n, r in (("base", base_n, base_r), ("fpt", fpt_n, fpt_r)):
                os.makedirs(os.path.join(tmp, d))
                json.dump(n, open(os.path.join(tmp, d, "nodes.json"), "w"))
                json.dump(r, open(os.path.join(tmp, d, "relationships.json"), "w"))
            dec = os.path.join(tmp, "dec.csv")
            open(dec, "w").write("keep_id,drop_id,decision\ns1,s2,y\n")
            nodes, rels, rejected, st, _ = merge(os.path.join(tmp, "base"), os.path.join(tmp, "fpt"), dec,
                                                 os.path.join(REPO_ROOT, "shared", "ontology", "ontology.json"))
        N = {n["id"]: n for n in nodes}
        types = {(r["start"], r["type"], r["end"]): r["properties"] for r in rels}
        self.assertNotIn("s2", N)                                        # reviewed merge applied
        self.assertIn("Shop 1 dup", N["s1"]["properties"]["aliases"])
        self.assertEqual(N["org:fpt"]["properties"]["wikidata_id"], "Q1")  # Wikidata copied via source_ids
        hp = types[("person:truong-gia-binh", "holds_position", "org:fpt")]
        self.assertEqual((hp["source"], hp["role"]), ("llm", "Chủ tịch"))   # title -> role
        self.assertIn(("org:fpt", "partner_of", "org:mila"), types)
        self.assertEqual(N["org:mila"]["properties"]["status"], "candidate")
        self.assertNotIn(("org:fpt", "located_in", "loc:p:ha-noi"), types)  # llm located_in rejected, rule copy skipped
        self.assertEqual(len(rejected), 1)
        self.assertEqual(st["llm_graph_rule_edges_skipped"], 1)
        self.assertEqual(sum(1 for k in types if k[1] == "located_in"), 1)  # s1/s2 duplicates collapsed


if __name__ == "__main__":
    unittest.main()
