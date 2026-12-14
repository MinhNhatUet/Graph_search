import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import json, tempfile, unittest
from pathlib import Path

import review_server as rs


class T(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        rs.OUT, rs.REV = self.t / "output", self.t / "review"
        rs.P = {k: rs.OUT / v for k, v in {"typed": "typedwide_all", "expanded": "ex", "merged": "ex_merged", "reviewed": "rev", "dup": "dup_check", "final": "final", "viz": "v.html"}.items()}
        rs.P.update(wiki=self.t / "wiki_candidates.json", articles=self.t / "articles.json"); rs.WIKI_DEC = rs.REV / "wiki_decisions.json"
        for g in ("ex", "ex_merged"): (rs.OUT / g).mkdir(parents=True)

    def graph(self):
        nodes = [{"id": "a", "labels": ["Organization"], "properties": {"name": "Vingroup"}}, {"id": "kg:b", "labels": ["Person"], "properties": {"name": "Phạm Nhật Vượng"}}]
        rels = [{"id": "kg_1", "start": "kg:b", "end": "a", "type": "holds_position", "properties": {"title": "Chủ tịch", "since": "1993", "evidence": "Ông Vượng là Chủ tịch Vingroup", "status": "candidate"}},
                {"id": "r9", "start": "a", "end": "kg:b", "type": "founded_by", "properties": {"source": "rule"}}]
        (rs.P["merged"] / "nodes.json").write_text(json.dumps(nodes)); (rs.P["merged"] / "relationships.json").write_text(json.dumps(rels))

    def test_edge_decisions(self):
        self.graph()
        [e] = rs.edge_items()                                        # only kg edges are reviewed
        self.assertEqual((e["s"], e["r"], e["o"], e["attrs"]), ("Phạm Nhật Vượng", "holds_position", "Vingroup", {"title": "Chủ tịch", "since": "1993"}))
        with self.assertRaises(ValueError): rs.decide("edges", "", e["id"], {"decision": "n"})                                   # n needs a reason
        with self.assertRaises(ValueError): rs.decide("edges", "", e["id"], {"decision": "n", "reason": "wrong_attribute"})      # ... and the attribute
        with self.assertRaises(ValueError): rs.decide("edges", "", e["id"], {"decision": "s"})                                   # s does not exist for edges
        rs.decide("edges", "", e["id"], {"decision": "n", "reason": "wrong_attribute", "bad_attr": "since"})
        self.assertEqual(rs.edge_items()[0]["bad_attr"], "since")
        rows = rs.edge_rows_to_decisions()                                                                                      # -> the format apply_reviews.py / merge_expand.py read
        self.assertEqual([(r["s"], r["r"], r["o"], r["title"], r["decision"], r["reason"], r["bad_attr"]) for r in rows], [("Phạm Nhật Vượng", "holds_position", "Vingroup", "Chủ tịch", "n", "wrong_attribute", "since")])
        self.assertEqual(rows[0]["key"], ["phạm nhật vượng", "holds_position", "vingroup"])
        rs.decide("edges", "", e["id"], {"decision": ""})                                                                       # undo
        self.assertEqual(rs.edge_items()[0]["decision"], "")

    def test_merge_decisions_and_status(self):
        rs.csv_save(rs.P["expanded"] / "merge_review.csv", [{"group": "k", "keep_id": "k", "keep_name": "A", "keep_label": "Organization", "drop_id": "d", "drop_name": "B", "drop_label": "Organization", "abbreviation": "", "rule": "x", "keep_edges": "1", "drop_edges": "1", "decision": ""}])
        self.assertEqual(rs.status()["merge"]["state"], "new")
        rs.decide("merge", "", "k>d", {"decision": "s"})
        self.assertEqual([r["decision"] for r in rs.merge_items()], ["s"])
        self.assertEqual(rs.status()["merge"]["decided"], 1)
        rs.mark("merge"); self.assertEqual(rs.status()["merge"]["state"], "applied")
        rs.decide("merge", "", "k>d", {"decision": "n"}); self.assertEqual(rs.status()["merge"]["state"], "changed")        # edited after applying
        rs.save_merge_pairs([{"keep_id": "k", "drop_id": "d", "decision": "s"}])
        self.assertEqual(rs.csv_load(rs.OUT / "merge_decisions.csv"), [{"keep_id": "d", "drop_id": "k", "decision": "y"}])    # s is remembered as y in the swapped direction
        with self.assertRaises(ValueError): rs.decide("merge", "", "k>d", {"decision": "x"})


    def test_wiki_review(self):
        cands = [{"id": "vi:WinMart", "key": "w_winmart", "lang": "vi", "title": "WinMart"}, {"id": "vi:Vinh", "key": "w_vinh", "lang": "vi", "title": "Vinh"}]
        rs.P["wiki"].write_text(json.dumps(cands))
        rs.P["articles"].write_text(json.dumps([{"profile_key": "vingroup"}, {"profile_key": "w_winmart"}]))
        (rs.OUT / "typedwide_vingroup").mkdir(); (rs.OUT / "typedwide_vingroup" / "raw.json").write_text("{}")
        self.assertEqual(rs.status()["wiki"]["state"], "new")
        with self.assertRaises(ValueError): rs.decide("wiki", "", "vi:WinMart", {"decision": "s"})                              # y / n only
        rs.decide("wiki", "", "vi:WinMart", {"decision": "y"}); rs.decide("wiki", "", "vi:Vinh", {"decision": "n"})
        self.assertEqual([r["decision"] for r in rs.wiki_items()], ["y", "n"])
        import fetch_articles as fa
        fa.HERE = self.t; (self.t / "data").mkdir(); (self.t / "data" / "wiki_candidates.json").write_text(json.dumps(cands))
        self.assertEqual(fa.approved_articles(rs.WIKI_DEC), {"w_winmart": [("vi", "WinMart")]})                                   # only y is fetched
        self.assertEqual(rs.status()["_extract"]["waiting"], ["w_winmart"])                                                       # fetched, not yet extracted
        rs.mark("wiki"); rs.mark("merge"); rs.mark("wiki")
        self.assertIn("merge", json.loads((rs.REV / "applied.json").read_text()))                                                  # new articles do not make later steps stale

if __name__ == "__main__":
    unittest.main()
