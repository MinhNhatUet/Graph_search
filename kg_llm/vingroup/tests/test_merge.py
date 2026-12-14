import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import unittest
from collections import defaultdict

import dedup_review as dd
import merge_expand as me


def idx(*nodes):
    ix = defaultdict(list)
    for i, name in nodes:
        p, c = me.loc_parts(name)
        ix[c].append((p, {"id": i, "properties": {"name": name}}))
    return ix


class T(unittest.TestCase):
    def test_location_english_and_level(self):
        ix = idx(("loc:p:ha-noi", "Hà Nội"), ("loc:c:vn", "Việt Nam"), ("loc:d:x:thanh-pho-quy-nhon", "Thành phố Quy Nhơn"), ("loc:w:new:1", "Phường Quy Nhơn"), ("loc:w:new:2", "Xã Mỹ"))
        self.assertEqual(me.resolve_loc("Hanoi", ix)["id"], "loc:p:ha-noi")
        self.assertEqual(me.resolve_loc("Vietnam", ix)["id"], "loc:c:vn")
        self.assertEqual(me.resolve_loc("Quy Nhơn", ix)["id"], "loc:d:x:thanh-pho-quy-nhon")     # city beats ward
        self.assertEqual(me.resolve_loc("Phường Quy Nhơn", ix)["id"], "loc:w:new:1")
        self.assertIsNone(me.resolve_loc("Mỹ", ix))                                              # a bare name never becomes a ward
        self.assertIsNone(me.resolve_loc("Quận 11", ix))

    def test_word_key(self):
        k = dd.word_key
        self.assertEqual(k("Tổ chức Giáo dục FPT"), k("FPT Edu"))
        self.assertEqual(k("Trường Đại học FPT"), k("FPT University"))
        self.assertEqual(k("Công ty TNHH Phần mềm FPT (FPT Software)"), k("FPT Software"))      # bracket repeats words
        self.assertNotEqual(k("FPT Telecom (Wi-Fi nhà)"), k("FPT Telecom"))                      # bracket adds a product
        self.assertNotEqual(k("Trường THPT FPT (Hà Nội)"), k("Trường THPT FPT (Đà Nẵng)"))

    def test_rename_legacy(self):
        allowed = {"located_in": ({"Organization", "Address"}, {"Location"}), "branch_of": ({"Organization"}, {"Brand", "Organization"}), "part_of_region": ({"Location"}, {"Location"})}
        lab = {"o": "Organization", "l": "Location", "b": "Brand", "p": "Person"}
        mk = lambda t, a, b: {"type": t, "start": a, "end": b, "properties": {}}
        out, done, skipped = me.rename_legacy([mk("location_in", "o", "l"), mk("belong_to", "o", "b"), mk("part_of", "l", "l")], lab, allowed)
        self.assertEqual([r["type"] for r in out], ["located_in", "branch_of", "part_of_region"])
        self.assertEqual(out[0]["properties"]["legacy_type"], "location_in")
        out, done, skipped = me.rename_legacy([mk("location_in", "p", "l")], lab, allowed)       # Person -> Location does not fit: left as it is, and said so
        self.assertEqual(out[0]["type"], "location_in")
        self.assertIn("location_in", skipped)


class TestAbbrBrackets(unittest.TestCase):
    def test_parent_in_brackets_is_not_an_alias(self):
        import dedup_review as d
        n = lambda name: {"properties": {"name": name}}
        self.assertEqual(d.abbrs(n("Adayroi (Vingroup)")), set())                                    # the bracket names the parent company
        self.assertEqual(d.abbrs(n("Công ty CP Bán lẻ Kỹ thuật số FPT (FPT Shop)")), {"fpt shop"})  # shares a word with the rest: alias
        self.assertEqual(d.abbrs(n("Công ty CP Viễn thông FPT (FTI)")), {"fti"})                    # short upper-case acronym


if __name__ == "__main__":
    unittest.main()
