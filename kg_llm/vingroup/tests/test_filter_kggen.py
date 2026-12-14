import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import filter_kggen as f


class TestFilter(unittest.TestCase):
    def test_norm_drops_legal_prefix_and_alias(self):
        self.assertEqual(f.norm("Công ty Cổ phần Bán lẻ Kỹ thuật số FPT (FPT Retail)"), f.norm("Bán lẻ Kỹ thuật số FPT"))

    def test_values_are_not_entities(self):
        for v in ("2006", "8 tháng 9 năm 2006", "24/10/2022", "5 năm", "Năm học 2022-2023"):
            self.assertTrue(f.VALUE.match(v.casefold()), v)
        self.assertFalse(f.VALUE.match("fpt software"))

    def test_predicate_mapping_is_closed(self):
        cues = f.load_map(Path(__file__).resolve().parents[1] / "config" / "predicate_map.json")
        self.assertEqual(f.map_predicate("là đơn vị thành viên trực thuộc", cues)[0], "subsidiary_of")
        self.assertIsNone(f.map_predicate("được vinh danh vào 12/2022 là", cues))   # awards are outside the ontology

    def test_evidence_needs_both_names_in_one_sentence(self):
        s = f.sentences("FPT Telecom thuộc Tập đoàn FPT. Trụ sở ở Hà Nội.")
        self.assertIsNotNone(f.in_sentence(s, f.norm("FPT Telecom"), f.norm("Tập đoàn FPT")))
        self.assertIsNone(f.in_sentence(s, f.norm("FPT Telecom"), f.norm("Hà Nội")))


if __name__ == "__main__":
    unittest.main()
