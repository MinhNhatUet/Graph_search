import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import csv, json, tempfile, unittest
from pathlib import Path
import dup_check as d


def N(i, name, lab="Organization"): return {"id": i, "labels": [lab], "properties": {"name": name}}
def R(i, s, t, e, **p): return {"id": i, "start": s, "end": e, "type": t, "properties": p}


def nodes(*names, lab="Organization"):
    ns = [N(str(i), n, lab) for i, n in enumerate(names)]
    rows, _ = d.find_duplicates(ns, [])
    return {(r["keep_name"], r["drop_name"]) for r in rows} | {(r["drop_name"], r["keep_name"]) for r in rows}


class T(unittest.TestCase):
    def test_full_text_rules(self):
        self.assertIn(("Trường Tiểu học, THCS và THPT FPT (Đà Nẵng)", "Trường Tiểu học - THCS - THPT FPT Đà Nẵng"), nodes("Trường Tiểu học, THCS và THPT FPT (Đà Nẵng)", "Trường Tiểu học - THCS - THPT FPT Đà Nẵng"))
        self.assertIn(("Trung tâm tiêm chủng Long Châu", "Tiêm Chủng Long Châu"), nodes("Trung tâm tiêm chủng Long Châu", "Tiêm Chủng Long Châu"))   # core
        self.assertIn(("FPT Aptech", "Aptech FPT"), nodes("FPT Aptech", "Aptech FPT"))                                                      # same words
        self.assertIn(("FPT Software", "Công ty TNHH Phần mềm FPT (FPT Software)"), nodes("FPT Software", "Công ty TNHH Phần mềm FPT (FPT Software)"))

    def test_no_false_pairs(self):
        self.assertFalse(nodes("Phân hiệu ĐH FPT (Hà Nội)", "Phân hiệu ĐH FPT (Đà Nẵng)"))      # two different brackets
        self.assertFalse(nodes("Nhà thuốc Long Châu 576", "Nhà thuốc Long Châu 673"))           # digits differ
        self.assertFalse(nodes("Công ty CP Phần mềm Akabot (FPT)", "FPT"))                      # bracket names the parent, no shared word
        self.assertFalse(nodes("Viện Dược liệu", "Viễn thông FPT"))                              # vien (institute) vs vien (telecom)
        self.assertFalse(nodes("Quận 1", "Quận 11", lab="Location"))                              # Location is skipped; digits differ anyway
        ns = [N("a", "FPT", "Organization"), N("b", "FPT", "Brand")]
        self.assertFalse(d.find_duplicates(ns, [])[0])                                          # company vs brand is a deliberate split

    def test_edges(self):
        ns = [N("a", "FPT"), N("b", "Đại học FPT Hà Nội"), N("c", "Intellinet")]
        rs = [R("1", "b", "subsidiary_of", "a"), R("2", "a", "owns", "b"), R("3", "a", "acquired", "c"), R("4", "a", "owns", "c"),
              R("5", "a", "holds_position", "b", title="CEO"), R("6", "a", "holds_position", "b", title="CTO"),
              R("7", "a", "partner_of", "c"), R("8", "a", "partner_of", "c")]
        _, e = d.find_duplicates(ns, rs)
        self.assertEqual({(x["keep_edge"], x["drop_edge"], x["rule"]) for x in e}, {("1", "2", "inverse"), ("3", "4", "implied"), ("7", "8", "same edge")})   # different titles stay two facts

    def test_edges_after_node_merge(self):
        ns = [N("a", "FPT Aptech"), N("b", "Aptech FPT"), N("c", "X")]
        _, e = d.find_duplicates(ns, [R("1", "a", "partner_of", "c"), R("2", "b", "partner_of", "c")])
        self.assertEqual([x["rule"] for x in e], ["same edge (after node merge)"])

    def test_apply_y_s_n(self):
        ns = [N("a", "FPT Aptech"), N("b", "Aptech FPT"), N("c", "X"), N("d", "Intellinet"), N("e", "Intertec")]
        rs = [R("1", "a", "partner_of", "c"), R("2", "b", "partner_of", "c"), R("3", "c", "acquired", "d"), R("4", "c", "owns", "d", share_pct="5"), R("5", "c", "acquired", "e"), R("6", "c", "invests_in", "e")]
        for node_d, edge_d, kept_node, kept_edges in (("y", "y", "a", {"1", "3", "5", "6"}), ("s", "s", "b", {"1", "4", "6", "2"}), ("n", "n", None, {"1", "2", "3", "4", "5", "6"})):
            with tempfile.TemporaryDirectory() as t:
                t = Path(t); (t / "nodes.json").write_text(json.dumps(ns)); (t / "relationships.json").write_text(json.dumps(rs))
                nr, er = d.find_duplicates(ns, rs)
                for name, rows, col in (("dup_nodes.csv", nr, node_d), ("dup_edges.csv", er, edge_d)):
                    for r in rows: r["decision"] = col if (name == "dup_nodes.csv" or r["keep_edge"] in ("1", "3")) else "n"
                    with open(t / name, "w", encoding="utf-8-sig", newline="") as f:
                        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
                dec = t / "dec.csv"; d.apply(t, t / "out", t / "dup_nodes.csv", t / "dup_edges.csv", dec)
                out_n = {n["id"] for n in json.loads((t / "out" / "nodes.json").read_text())}; out_r = {r["id"] for r in json.loads((t / "out" / "relationships.json").read_text())}
                self.assertEqual({"a", "b"} & out_n, {kept_node} if kept_node else {"a", "b"})
                if node_d == "n": self.assertEqual(out_r, kept_edges)
                if edge_d == "s": self.assertIn("4", out_r); self.assertNotIn("3", out_r)
                if edge_d == "y": self.assertIn("3", out_r); self.assertNotIn("4", out_r)
                if node_d == "s": self.assertIn(("b", "a", "y"), {(r["keep_id"], r["drop_id"], r["decision"]) for r in csv.DictReader(dec.open(encoding="utf-8-sig"))})

    def test_relation_names(self):
        ns = [N("p", "A", "Person"), N("o", "B"), N("l", "L", "Location"), N("m", "M", "Location"), N("x", "X"), N("y", "Y")]
        rs = [R("1", "o", "part_of", "l"), R("2", "o", "partof", "m"), R("3", "o", "location_in", "l"), R("4", "o", "located_in", "m"), R("5", "o", "Sub-Category", "l"),
              R("6", "o", "subcategory_of", "m"), R("7", "x", "owns", "y"), R("8", "y", "subsidiary_of", "x"), R("9", "o", "street", "l"), R("10", "o", "on_street", "m"), R("11", "o", "works_for", "l"), R("12", "p", "in_category", "o"), R("13", "y", "owns", "o"), R("14", "o", "subsidiary_of", "y")]
        got = {frozenset((r["keep_type"], r["drop_type"])): (r["rule"], r["reverse"]) for r in d.find_relation_duplicates(ns, rs)}
        self.assertEqual(got[frozenset(("part_of", "partof"))][0], "spelling")
        self.assertEqual(got[frozenset(("location_in", "located_in"))][0], "same stem")
        self.assertEqual(got[frozenset(("Sub-Category", "subcategory_of"))][0], "function words")
        self.assertEqual(got[frozenset(("street", "on_street"))][0], "function words")
        self.assertEqual(got[frozenset(("owns", "subsidiary_of"))], ("same edges", "yes"))       # same pairs, written the other way round
        self.assertNotIn(frozenset(("works_for", "in_category")), got)

    def test_relation_ontology_and_apply(self):
        onto = [{"type": "part_of_region", "from": ["Location"], "to": ["Location"], "description": "x"}, {"type": "part_of", "from": ["Organization"], "to": ["Project"], "description": "y"}]
        ns = [N("l", "L", "Location"), N("m", "M", "Location")]
        rs = [R("1", "l", "part_of", "m", source="rule")]
        rows = d.find_relation_duplicates(ns, rs, onto)
        self.assertEqual([(r["keep_type"], r["drop_type"], r["fits_ontology"]) for r in rows], [("part_of_region", "part_of", "yes")])      # the name the data fits is kept
        rows[0]["decision"] = "y"
        out, ren = d.apply_relations(rs, rows)
        self.assertEqual((out[0]["type"], out[0]["properties"]["legacy_type"], ren), ("part_of_region", "part_of", {"part_of": "part_of_region"}))
        rows[0]["decision"] = "s"
        self.assertEqual(d.apply_relations(rs, rows)[0][0]["type"], "part_of")                                                                   # s = other way round
        rv = [{"keep_type": "subsidiary_of", "drop_type": "owns", "reverse": "yes", "decision": "y"}]
        o, _ = d.apply_relations([R("1", "a", "owns", "b"), R("2", "b", "subsidiary_of", "a")], rv)
        self.assertEqual([(x["start"], x["type"], x["end"]) for x in o], [("b", "subsidiary_of", "a")])                                            # reversed, then the two identical edges merge


if __name__ == "__main__":
    unittest.main()
