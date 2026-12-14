"""Street -> district evidence mined from Overture POI addresses (no LLM, no hand-written street lists).

Every POI in the enrichment CSV carries its own raw_address + district + province. Counting
(province, street) -> district over ~25k POIs with a real house number gives, per street, where it
actually runs. The parser uses this to catch district labels that contradict the street.
"""
import csv
import json
import re
from collections import Counter, defaultdict

from ner_gazetteer import ascii_fold, key, province_of
from ner_rules import ALLEY, BUILDING_CODE, HOUSE, street_display

MIN_EVIDENCE = 3          # POIs on a street before its district spread is used at all
MIN_COVERAGE = 50         # POIs in a district before "street never seen there" means "street is not there"
COMMON_PROVINCES = 10     # a street name in >= this many provinces (Trần Phú, Lê Lợi...) exists in most towns
NUMBERED = re.compile(r"(?i)^((đường|hẻm)\s+)?(số\s*)?\d")   # 'Đường Số 8' repeats in every district


def dkey(d):
    """'Quận 2' / 'Tp. Thủ Đức' / 'Cao Lãnh thành phố' -> comparable district key."""
    k = re.sub(r"^(quan|huyen|thi xa|thanh pho|tp\.?|q\.)\s+|\s+thanh pho$", "", ascii_fold(d or "").lower()).strip()
    return {"2": "thu duc", "9": "thu duc"}.get(k, k)      # HCMC Districts 2 and 9 merged into Thủ Đức (2021)


class StreetEvidence:
    def __init__(self, poi_csv_path=None):
        self.by_street = defaultdict(Counter)   # (province, street_key) -> Counter(district_key)
        self.coverage = Counter()                # (province, district_key) -> POIs with a numbered address
        self.provinces_of = defaultdict(set)     # street_key -> provinces
        self.surface = defaultdict(Counter)      # street_key -> written forms
        if poi_csv_path:
            self._mine(poi_csv_path)

    def _mine(self, path):
        csv.field_size_limit(20 * 1024 * 1024)
        seen = set()
        with open(path, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                for col in ("poi_attributes_json", "poi_variant_exact_attributes_json", "poi_fuzzy_attributes_json"):
                    for p in json.loads(row.get(col) or "[]"):
                        sid = p.get("source_id")
                        if sid in seen:
                            continue
                        seen.add(sid)
                        self.add(p.get("raw_address"), p.get("district"), p.get("province"))

    def add(self, raw_address, district, province):
        prov, dk = province_of(province or ""), dkey(district)
        first = (raw_address or "").split(",")[0].strip()
        x = HOUSE.match(first)
        if x and (BUILDING_CODE.match(x["num"]) or not x["num"][:1].isdigit()):
            x = None                                         # block codes are not house numbers
        x = x or ALLEY.match(first)
        if not (prov and dk and x):
            return
        if re.search(r"\d", x["street"]):
            return                                           # 'Lô 22 Lê Hồng Phong', 'Quốc lộ 1': not a reusable street name
        sk = key(street_display(x["street"]))
        self.by_street[(prov, sk)][dk] += 1
        self.coverage[(prov, dk)] += 1
        self.provinces_of[sk].add(prov)
        self.surface[sk][street_display(x["street"])] += 1

    def lexicon(self):
        """Streets seen with a house number on >= MIN_EVIDENCE POIs: street_key -> most common written form."""
        tot = Counter()
        for (_, sk), c in self.by_street.items():
            tot[sk] += sum(c.values())
        return {sk: self.surface[sk].most_common(1)[0][0] for sk, n in tot.items() if n >= MIN_EVIDENCE}

    def only_province(self, street, min_pois=5):
        """The single province a numbered street name was ever seen in (>= min_pois POIs there), else None."""
        sk = key(street_display(street))
        ps = self.provinces_of.get(sk, set())
        if len(ps) != 1:
            return None
        p = next(iter(ps))
        return p if sum(self.by_street[(p, sk)].values()) >= min_pois else None

    def counts(self, province, street):
        if not (province and street) or NUMBERED.match(street):
            return None
        c = self.by_street.get((province, key(street)))
        return c if c and sum(c.values()) >= MIN_EVIDENCE else None

    def absence_is_evidence(self, province, district, street):
        return (self.coverage[(province, dkey(district))] >= MIN_COVERAGE
                and len(self.provinces_of[key(street)]) < COMMON_PROVINCES)

    def judge(self, province, street, district, body_district=None):
        """-> ('keep', None) | ('switch', body_district) | ('drop', most likely district)."""
        c = self.counts(province, street)
        if not c or not district or c[dkey(district)]:
            return "keep", None
        if body_district and c[dkey(body_district)]:
            return "switch", body_district                  # name text and POI evidence agree
        if self.absence_is_evidence(province, district, street):
            return "drop", c.most_common(1)[0][0]
        return "keep", None


if __name__ == "__main__":
    ev = StreetEvidence()
    for _ in range(4):
        ev.add("614 Lạc Long Quân", "Tây Hồ", "Hà Nội")
    ev.add("Ngõ 12 Lạc Long Quân", "Cầu Giấy", "Hà Nội")
    ev.add("CT2 Nghĩa Đô", "Cầu Giấy", "Hà Nội")             # block code: ignored
    c = ev.counts("Hà Nội", "Lạc Long Quân")
    assert c == {"tay ho": 4, "cau giay": 1}, c
    assert ev.counts("Hà Nội", "Nghĩa Đô") is None
    assert ev.counts("Hồ Chí Minh", "Đường Số 8") is None
    assert dkey("Quận 2") == dkey("Tp. Thủ Đức") == "thu duc"
    for _ in range(60):
        ev.add("1 Phố Khác", "Sóc Sơn", "Hà Nội")              # Sóc Sơn well covered, Lạc Long Quân never there
    assert ev.judge("Hà Nội", "Lạc Long Quân", "Huyện Sóc Sơn", "Tây Hồ") == ("switch", "Tây Hồ")
    assert ev.judge("Hà Nội", "Lạc Long Quân", "Huyện Sóc Sơn") == ("drop", "tay ho")
    assert ev.judge("Hà Nội", "Lạc Long Quân", "Quận Tây Hồ") == ("keep", None)
    assert ev.judge("Hà Nội", "Lạc Long Quân", "Quận Hoàng Mai") == ("keep", None)   # Hoàng Mai not covered: no verdict
    assert ev.only_province("Lạc Long Quân") == "Hà Nội"            # 5 POIs, all in Hà Nội
    for _ in range(5):
        ev.add("9 Lạc Long Quân", "Quận 11", "Hồ Chí Minh")
    assert ev.only_province("Lạc Long Quân") is None                # now in two provinces
    assert ev.only_province("Phố Khác") == "Hà Nội"
    print("street_evidence self-check OK")
