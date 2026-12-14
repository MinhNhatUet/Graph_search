"""Official administrative units, before and after the 2025 reorganisation, and the old -> new mapping.

Data: data/gazetteer/vn_admin/ (thanglequoc/vietnamese-provinces-database, see SOURCE.md there).
    pre2025.json      63 provinces -> districts -> wards (last list before the reorganisation)
    mid2024.json      2024 snapshot, used only for units dissolved before pre2025.json ('Thành phố Huế')
    post2025.json     34 provinces -> wards
    merge_notes.json  per new unit, a free-text list of the units it was formed from
"""
import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from ner_gazetteer import ascii_fold, gkey, province_of, split_admin

WARD_TYPES = r"(?:phường|xã|thị trấn)"
DISTRICT_NOTE = re.compile(r"^\s*(?:thuộc\s+)?(?:huyện|quận|thị xã|thành phố|tp\.?)\s+(.+)$", re.I)


@dataclass(frozen=True)
class Ward:
    era: str                     # 'old' (pre-2025) | 'new' (post-2025)
    code: str
    type: str                    # Phường | Xã | Thị trấn | Đặc khu
    base: str
    prov: str                    # canonical province name
    district: tuple = None       # (type, base), old wards only
    historical: bool = False     # dissolved before the last pre-2025 list


ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6"}


def loose_key(s):
    """Spelling variants between the two sources: 'Chư Krey' / 'Chư Krêy', 'Quí' / 'Quý', "M’Rông" / "M'Rông"."""
    k = gkey(s)
    return re.sub(r"[^a-z0-9]", "", ascii_fold(ROMAN.get(k, k))).replace("y", "i")


def _split_full(full, name):
    sp = split_admin(full)
    if sp:
        return sp[1], sp[2]
    return "", name


class VnAdmin:
    def __init__(self, folder):
        load = lambda f: json.load(open(os.path.join(folder, f), encoding="utf-8-sig"))
        pre, post, notes = load("pre2025.json"), load("post2025.json"), load("merge_notes.json")

        self.old_provinces, self.new_provinces = [], []
        self.districts = []                      # (prov, type, base, code)
        self.wards = {}                          # (era | 'hist', code) -> Ward
        self.dissolved = set()                   # codes of historical districts
        eras = ("old", "new", "hist")
        self.by_prov = {e: defaultdict(list) for e in eras}   # (prov, base_key) -> [Ward]
        self.by_name = {e: defaultdict(list) for e in eras}   # base_key -> [Ward]

        for p in pre:
            prov = self._province(p["Name"])
            self.old_provinces.append(prov)
            for d in p.get("District") or []:
                dt, db = _split_full(d["FullName"], d["Name"])
                self.districts.append((prov, dt, db, d["Code"]))
                for w in d.get("Ward") or []:
                    t, b = _split_full(w["FullName"], w["Name"])
                    self._add(Ward("old", w["Code"], t, b, prov, (dt, db)))
        have_d = {(p, gkey(b)) for p, _, b, _ in self.districts}
        have_w = {(w.prov, gkey(w.district[1]), w.type, gkey(w.base)) for w in self.wards.values()}
        for p in load("mid2024.json"):
            prov = self._province(p["Name"])
            for d in p.get("District") or []:
                dt, db = _split_full(d["FullName"], d["Name"])
                if (prov, gkey(db)) not in have_d:
                    self.districts.append((prov, dt, db, d["Code"]))
                    self.dissolved.add(d["Code"])
                for w in d.get("Ward") or []:
                    t, b = _split_full(w["FullName"], w["Name"])
                    if (prov, gkey(db), t, gkey(b)) not in have_w:
                        self._add(Ward("old", w["Code"], t, b, prov, (dt, db), True))
        for p in post:
            prov = self._province(p["Name"])
            self.new_provinces.append(prov)
            for w in p["Wards"]:
                t, b = _split_full(w["FullName"], w["Name"])
                self._add(Ward("new", w["Code"], t, b, prov))

        self.province_merges = []                 # (old province, new province)
        self.ward_merges = []                     # (old Ward, new Ward, partial)
        self.merge_report = Counter()
        self.merge_unparsed = []
        self._merges(notes)

    @staticmethod
    def _province(name):
        p = province_of(name)
        if p is None:
            raise ValueError(f"province in the official list is unknown to PROVINCES: {name!r}")
        return p

    def _add(self, w):
        slot = "hist" if w.historical else w.era
        self.wards[(slot, w.code)] = w
        k = gkey(w.base)
        self.by_prov[slot][(w.prov, k)].append(w)
        self.by_name[slot][k].append(w)

    # ---------------------------------------------------------------- lookup
    def find_ward(self, prov, base, typ="", district=None, prefer="new"):
        """-> (Ward, None) or (None, 'ward_ambiguous' | 'ward_not_in_official')"""
        k = gkey(base)
        old = self.by_prov["old"].get((prov, k), [])
        hist = self.by_prov["hist"].get((prov, k), [])
        if district:                                       # a district exists only before 2025
            inside = lambda ws: [w for w in ws if gkey(w.district[1]) == gkey(district[1])]
            pool = inside(old) or inside(hist)
            same = [w for w in pool if w.type == typ] or pool
            if len(same) == 1:
                return same[0], None
            return None, "ward_ambiguous" if same else "ward_not_in_official"
        new = self.by_prov["new"].get((prov, k), [])
        old = old or hist
        if not new and not old:                            # '(Phường Bạc Liêu, Bạc Liêu)': a new ward of Cà Mau
            new = [w for t in self.merged_provinces(prov) for w in self.by_prov["new"].get((t, k), [])]
        order = (new, old) if prefer == "new" else (old, new)
        for pool in order:                                 # first pass: type must match
            same = [w for w in pool if not typ or w.type == typ]
            if len(same) == 1:
                return same[0], None
            if len(same) > 1:
                return None, "ward_ambiguous"
        for pool in order:                                 # second pass: type differs ('X.' for a new 'Phường')
            if len(pool) == 1:
                return pool[0], None
        return None, "ward_ambiguous" if old or new else "ward_not_in_official"

    def merged_provinces(self, prov):
        return [n for o, n in self.province_merges if o == prov]

    def find_ward_anywhere(self, base, typ=""):
        """A ward written without any province: accept only a name that exists once in the country."""
        k = gkey(base)
        for era in ("old", "new"):
            pool = self.by_name[era].get(k, []) or (self.by_name["hist"].get(k, []) if era == "old" else [])
            pool = [w for w in pool if not typ or w.type == typ]
            if len(pool) == 1:
                other = self.by_name["new" if era == "old" else "old"].get(k, [])
                same_area = {pool[0].prov, *self.merged_provinces(pool[0].prov)}
                if era == "new" or all(o.prov in same_area for o in other):
                    return pool[0]
            if len(pool) > 1:
                return None
        return None

    # ---------------------------------------------------------------- old -> new
    def _merges(self, notes):
        code_prov = {}
        for r in notes:
            if r["magoc"] == "0":
                prov = province_of(re.sub(r"(?i)^thủ đô\s+", "", r["ten"]))
                code_prov[r["ma"]] = prov
        sources = {}                                       # new province -> old provinces it is made of
        for r in notes:
            if r["magoc"] != "0":
                continue
            new = code_prov[r["ma"]]
            text = r["truocsapnhap"].split(". ")[0]
            olds = {new}
            for tok in re.split(r",| và ", text):
                p = province_of(tok.strip())
                if p:
                    olds.add(p)
                elif tok.strip() and "giữ nguyên" not in tok.lower():
                    self.merge_unparsed.append((r["ten"], tok.strip()))
            sources[new] = olds
            self.province_merges += [(o, new) for o in sorted(olds - {new})]

        loose = defaultdict(list)
        for w in self.wards.values():
            if w.era == "old" and not w.historical:
                loose[(w.prov, loose_key(w.base))].append(w)
        for r in notes:
            if r["magoc"] == "0":
                continue
            new = self.wards.get(("new", r["ma"]))
            if new is None:
                self.merge_report["new_ward_code_unknown"] += 1
                continue
            olds = sources[new.prov]
            text = r["truocsapnhap"].strip()
            if re.search(r"(?i)giữ nguyên|không (thực hiện )?sáp nhập|không sắp xếp", text):
                w = self.wards.get(("old", r["ma"]))
                if w is None or gkey(w.base) != gkey(new.base):
                    pool = [x for o in olds for x in self.by_prov["old"].get((o, gkey(new.base)), [])]
                    w = pool[0] if len(pool) == 1 else None
                if w:
                    self.ward_merges.append((w, new, False))
                    self.merge_report["kept"] += 1
                else:
                    self.merge_report["kept_unmatched"] += 1
                continue
            found, pending = [], []
            for typ, base, note, partial in self._tokens(text):
                base = re.sub(r"(?i)^(xã|phường|thị trấn)\s+", "", base)
                pool = [x for o in olds for x in self.by_prov["old"].get((o, gkey(base)), [])]
                if not pool:                                 # only a spelling that is unique among the sources
                    pool = [x for o in olds for x in loose.get((o, loose_key(base)), [])]
                    pool = [x for x in pool if x.type.lower() == typ]
                    if len(pool) == 1:
                        self.merge_report["linked_by_loose_spelling"] += 1
                    else:
                        pool = []
                pool = [x for x in pool if x.type.lower() == typ] or pool
                if note:
                    pool = [x for x in pool if gkey(x.district[1]) == gkey(note)] or pool
                if len(pool) == 1:
                    found.append((pool[0], partial))
                elif pool:
                    pending.append((pool, partial, f"{typ} {base}"))
                else:
                    self.merge_report["token_not_found"] += 1
                    self.merge_unparsed.append((r["ten"], f"{typ} {base}"))
            for pool, partial, label in pending:           # same name twice: take the one next to the others
                for attr in (lambda x: (x.prov, x.district), lambda x: x.prov):
                    near = {attr(w) for w, _ in found}
                    cand = [x for x in pool if attr(x) in near]
                    if len(cand) == 1:
                        found.append((cand[0], partial))
                        break
                else:
                    self.merge_report["token_ambiguous"] += 1
                    self.merge_unparsed.append((r["ten"], label))
            for w, partial in found:
                self.ward_merges.append((w, new, partial))
                self.merge_report["linked"] += 1

        targets = defaultdict(list)                        # a ward that only changed district keeps its code
        for old, new, partial in self.ward_merges:
            targets[old.code].append((new, partial))
        for w in [w for w in self.wards.values() if w.historical]:
            self.ward_merges += [(w, new, partial) for new, partial in targets.get(w.code, [])]

    @staticmethod
    def _tokens(text):
        """'Phường Bưởi và Phường Phú Thượng (phần còn lại ...), Xã Bình Phú (huyện Càng Long)'
        -> (type, base, district note, partial)"""
        notes = []

        def paren(m):
            inner = m.group(1)
            d = DISTRICT_NOTE.match(inner)
            if d:
                notes.append(d.group(1).strip())
                return f" @@{len(notes) - 1} "
            return " @@P " if "phần" in inner.lower() else " "

        text = re.sub(r"\(([^()]*(?:\([^()]*\)[^()]*)*)\)", paren, text)
        prev = None
        for tok in re.split(r"[,;]|\s+và\s+", text):
            partial = "@@P" in tok or "phần" in tok.lower()
            d = re.search(r"@@(\d+)", tok)
            note = notes[int(d.group(1))] if d else None
            tok = " ".join(re.sub(r"@@(\d+|P)", " ", tok).split()).strip(" .")
            m = re.search(rf"(?i)\b({WARD_TYPES})\s+(.+)$", tok)
            if m:
                prev, base = m.group(1).lower(), m.group(2)
            elif prev and tok and (tok[0].isupper() or tok[0].isdigit()) and len(tok.split()) <= 4:
                base = tok                                 # 'Phường 1, 2'
            else:
                continue
            base = re.split(r"(?i)\s+(?:thuộc|sau khi|của)\s+", base)[0].strip(" .")
            if base:
                yield prev, base, note, partial
