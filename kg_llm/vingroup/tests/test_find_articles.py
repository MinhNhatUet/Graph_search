import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import unittest

import find_articles as f


def page(title, extract="Vingroup là tập đoàn", **props):
    return {"title": title, "extract": extract, "pageprops": props}


class T(unittest.TestCase):
    def test_lookup_resolves_redirects_and_drops_disambiguation_and_missing(self):
        reply = {"normalized": [{"from": "vinmart", "to": "Vinmart"}], "redirects": [{"from": "Vinmart", "to": "WinMart"}],
                 "pages": {"1": page("WinMart", wikibase_item="Q1"), "2": page("Vinh (định hướng)", disambiguation=""), "3": {"title": "Nope", "missing": ""}}}
        orig, f.call = f.call, lambda lang, **q: reply
        try:
            got = f.lookup("vi", ["vinmart", "Vinh (định hướng)", "Nope"])
        finally:
            f.call = orig
        self.assertEqual({t: p["title"] for t, p in got.items()}, {"vinmart": "WinMart"})

    def test_words_rule_ignores_legal_words_and_accents(self):
        self.assertTrue(f.words("Công ty CP Vinhomes") <= f.words("Vinhomes Times City"))
        self.assertFalse(f.words("Vinmec") <= f.words("Vinschool"))

    def test_vin_mention_flag(self):
        self.assertTrue(f.VIN.search("WinMart là chuỗi siêu thị của tập đoàn vingroup"))
        self.assertFalse(f.VIN.search("vinh là thành phố thuộc nghệ an"))             # "Vinh" is not a Vin brand


if __name__ == "__main__":
    unittest.main()
