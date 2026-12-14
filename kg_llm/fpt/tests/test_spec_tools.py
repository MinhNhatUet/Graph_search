import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import unittest, json
import spec_tools as st

S = st.load_spec()
T = {"Bình": "Person", "FPT": "Organization", "Đà Nẵng": "Location", "Trường HV": "Organization", "FPT Telecom": "Organization", "Sendo": "Organization"}


class T_(unittest.TestCase):
    def test_spec_consistent(self):
        names = {r["name"] for r in S["relations"]}
        for r in S["relations"]:
            self.assertIn(r["group"], S["groups"])
            for t in r["from"] + r["to"]:
                self.assertIn(t, S["node_types"])
            self.assertTrue(r["definition"] and r["inverse"] and r["example"])
            self.assertNotIn(r["inverse"], names - {r["name"]})   # inverse name must not collide with another relation

    def test_is_former_long_title_with_punctuation(self):
        long = "Chủ tịch Hội đồng Quản trị (kiêm Tổng giám đốc) - Tập đoàn (VinUni) & hơn thế"      # escaped, then cut at 40 chars used to end on a lone backslash
        self.assertFalse(st.is_former(long, "ông là thành viên"))
        self.assertTrue(st.is_former("Chủ tịch", "nguyên Chủ tịch FPT Software"))

    def test_type_decides_direction(self):
        self.assertEqual(st.normalize(S, "holds_position", "FPT", "Bình", T)["s"], "Bình")   # reversed -> swapped
        self.assertEqual(st.normalize(S, "founded_by", "Bình", "FPT", T)["s"], "FPT")       # founded_by goes org -> person

    def test_inverse_name_is_swapped(self):
        r = st.normalize(S, "has_subsidiary", "FPT", "FPT Telecom", T)
        self.assertEqual((r["rel"], r["s"], r["o"]), ("subsidiary_of", "FPT Telecom", "FPT"))

    def test_bad_types_rejected(self):
        pass  # reversed located_in is auto-fixed below
        r = st.normalize(S, "located_in", "Đà Nẵng", "Trường HV", T)
        self.assertEqual((r["s"], r["o"]), ("Trường HV", "Đà Nẵng"))
        self.assertFalse(st.normalize(S, "held_in", "Trường HV", "Đà Nẵng", T)["ok"])     # org is not an Event
        self.assertFalse(st.normalize(S, "holds_position", "Bình", "Đà Nẵng", T)["ok"])

    def test_same_type_is_flagged_ambiguous(self):
        r = st.normalize(S, "subsidiary_of", "FPT", "Sendo", T)
        self.assertTrue(r["ok"] and r["ambiguous"])

    def test_attrs_and_cycles(self):
        k, miss = st.clean_attrs(S, "holds_position", {"title": "Chủ tịch", "junk": 1})
        self.assertEqual((k, miss), ({"title": "Chủ tịch"}, []))
        self.assertEqual(st.clean_attrs(S, "holds_position", {})[1], ["title"])
        self.assertEqual(len(st.find_cycles({("A", "subsidiary_of", "B"), ("B", "subsidiary_of", "A"), ("C", "subsidiary_of", "A")}, "subsidiary_of")), 2)

    def test_former(self):
        self.assertTrue(st.is_former("Chủ tịch", "Đỗ Cao Bảo, nguyên Phó Tổng giám đốc FPT, nguyên Chủ tịch FPT IS"))
        self.assertFalse(st.is_former("Chủ tịch", "Ông Nam là Chủ tịch HĐQT của FPT Software"))

    def test_direction_from_text(self):
        d = st.direction_from_text
        self.assertEqual(d("invests_in", "Base.vn", "FPT", "Tháng 5 năm 2021, FPT đầu tư chiến lược vào Base.vn"), "reversed")
        self.assertEqual(d("invests_in", "FPT", "Base.vn", "Tháng 5 năm 2021, FPT đầu tư chiến lược vào Base.vn"), "ok")
        self.assertEqual(d("invests_in", "Cardinal Peak", "FPT", "Cardinal Peak được FPT đầu tư"), "reversed")   # passive: Cardinal Peak is the target
        self.assertEqual(d("invests_in", "FPT", "Cardinal Peak", "Cardinal Peak được FPT đầu tư"), "ok")
        self.assertIsNone(d("subsidiary_of", "FPT Retail", "FPT", "Công ty Bán lẻ FPT (FPT Retail) là thành viên của Tập đoàn FPT"))   # FPT twice: no verdict
        self.assertEqual(d("subsidiary_of", "Công ty A", "FPT", "Công ty A là công ty con của FPT"), "ok")
        self.assertIsNone(d("invests_in", "A", "B", "A và B hợp tác"))                                  # no cue: do not touch

    def test_one_position_one_edge(self):
        k = st.title_key
        self.assertEqual(k("Tổng giám đốc FPT", "FPT"), k("Tổng Giám đốc", "FPT"))
        self.assertEqual(k("Phó Chủ tịch HĐQT", "FPT"), k("Phó chủ tịch Hội đồng quản trị", "FPT"))
        self.assertNotEqual(k("Chủ tịch", "FPT"), k("Phó Chủ tịch", "FPT"))

    def test_single_date(self):
        self.assertEqual(st.single_date("Năm 2023, FPT tiến hành 04 thương vụ"), "Năm 2023")
        self.assertIsNone(st.single_date("Năm 2018 mua, năm 2021 bán"))          # two dates: no guess
        self.assertIsNone(st.single_date("FPT đầu tư vào Base.vn"))


unittest.main() if __name__ == "__main__" else None
