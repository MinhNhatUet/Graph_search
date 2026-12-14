"""Self-contained Vietnamese normalization, administrative gazetteer, and brand dictionary."""
import csv
import os
import re
import unicodedata
from collections import Counter, defaultdict


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def key(s):
    s = nfc(s).casefold()
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


def slug(s):
    s = unicodedata.normalize("NFD", nfc(s).casefold().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


TRAIL_PAREN = re.compile(r"\(([^()]+)\)\s*$")


def strip_paren(name):
    return TRAIL_PAREN.sub("", name or "").strip()


PROVINCES = {
    "Hà Nội": ["hà nội", "hn", "thủ đô hà nội"],
    "TP.HCM": ["hcm", "hồ chí minh", "sài gòn", "tphcm", "tp hcm", "tp hồ chí minh", "thành phố hồ chí minh"],
    "Hải Phòng": ["tp hải phòng"],
    "Đà Nẵng": ["tp đà nẵng"],
    "Cần Thơ": ["tp cần thơ"],
    "An Giang": [],
    "Bà Rịa - Vũng Tàu": ["bà rịa vũng tàu", "vũng tàu", "bà rịa", "br vt", "brvt"],
    "Bắc Giang": [],
    "Bắc Kạn": ["bắc cạn"],
    "Bạc Liêu": [],
    "Bắc Ninh": [],
    "Bến Tre": [],
    "Bình Định": [],
    "Bình Dương": [],
    "Bình Phước": [],
    "Bình Thuận": [],
    "Cà Mau": [],
    "Cao Bằng": [],
    "Đắk Lắk": ["đăk lăk", "dak lak", "đắk lăk", "đắc lắk", "đắc lăk", "đắk lắc", "daklak"],
    "Đắk Nông": ["đăk nông", "dak nong"],
    "Điện Biên": [],
    "Đồng Nai": [],
    "Đồng Tháp": [],
    "Gia Lai": [],
    "Hà Giang": [],
    "Hà Nam": [],
    "Hà Tĩnh": [],
    "Hải Dương": [],
    "Hậu Giang": [],
    "Hòa Bình": ["hoà bình"],
    "Hưng Yên": [],
    "Khánh Hòa": ["khánh hoà"],
    "Kiên Giang": [],
    "Kon Tum": [],
    "Lai Châu": [],
    "Lâm Đồng": [],
    "Lạng Sơn": [],
    "Lào Cai": [],
    "Long An": [],
    "Nam Định": [],
    "Nghệ An": [],
    "Ninh Bình": [],
    "Ninh Thuận": [],
    "Phú Thọ": [],
    "Phú Yên": [],
    "Quảng Bình": [],
    "Quảng Nam": [],
    "Quảng Ngãi": [],
    "Quảng Ninh": [],
    "Quảng Trị": [],
    "Sóc Trăng": [],
    "Sơn La": [],
    "Tây Ninh": [],
    "Thái Bình": [],
    "Thái Nguyên": [],
    "Thanh Hóa": ["thanh hoá"],
    "Thừa Thiên Huế": ["huế", "thừa thiên huế", "tt huế", "thừa thiên", "thành phố huế", "tp huế"],
    "Tiền Giang": [],
    "Trà Vinh": [],
    "Tuyên Quang": [],
    "Vĩnh Long": [],
    "Vĩnh Phúc": [],
    "Yên Bái": [],
}

PROV_KEYS = {}
for _p, _al in PROVINCES.items():
    PROV_KEYS[key(_p)] = _p
    for _a in _al:
        PROV_KEYS[key(_a)] = _p

PROV_PREFIX = re.compile(r"^(tỉnh|thành phố|thủ đô|tp\s*\.|tp(?=\s))\s*", re.I)
ADMIN_PREFIX = [
    ("district", "Quận", re.compile(r"^(quận\s+|q\s*\.\s*)", re.I)),
    ("district", "Huyện", re.compile(r"^(huyện\s+|huyên\s+|h\s*\.\s*)", re.I)),
    ("district", "Thị xã", re.compile(r"^(thị xã\s+|tx\s*\.\s*|tx\s+)", re.I)),
    ("district", "Thành phố", re.compile(r"^(thành phố\s+|tp\s*\.\s*|tp\s+)", re.I)),
    ("ward", "Phường", re.compile(r"^(phường\s+|p\s*\.\s*|p(?=\d))", re.I)),
    ("ward", "Xã", re.compile(r"^(xã\s+|x\s*\.\s*)", re.I)),
    ("ward", "Thị trấn", re.compile(r"^(thị trấn\s+|tt\s*\.\s*)", re.I)),
    ("ward", "Đặc khu", re.compile(r"^(đặc khu\s+)", re.I)),
]

CITY_PROVINCES = {"Hà Nội", "TP.HCM", "Đà Nẵng", "Hải Phòng", "Cần Thơ"}
TONES = "\u0300\u0301\u0309\u0303\u0323"


def _tone_last(s):
    out = []
    for w in key(s).split():
        d = unicodedata.normalize("NFD", w)
        tone = "".join(f"_{TONES.index(c)}" for c in d if c in TONES)
        w = unicodedata.normalize("NFC", "".join(c for c in d if c not in TONES)) + tone
        out.append(str(int(w)) if w.isdecimal() else w)
    return " ".join(out)


UNIT_ALIASES = {_tone_last(a): _tone_last(b) for a, b in (
    ("sapa", "sa pa"), ("qui nhơn", "quy nhơn"), ("lagi", "la gi"),
    ("mù cang chải", "mù căng chải"), ("krông pắk", "krông pắc"),
)}


def gkey(s):
    k = _tone_last(s)
    return UNIT_ALIASES.get(k, k)


def ascii_fold(s):
    d = unicodedata.normalize("NFD", re.sub(r"_\d", "", gkey(s)).replace("đ", "d"))
    return "".join(c for c in d if not unicodedata.combining(c))


def province_of(seg):
    if not seg:
        return None
    cleaned = re.sub(r"\([^)]*\)", "", seg).strip()
    for candidate in (seg.strip(), cleaned):
        k = key(candidate)
        if k in PROV_KEYS:
            return PROV_KEYS[k]
        s = PROV_PREFIX.sub("", candidate).strip()
        if key(s) in PROV_KEYS:
            return PROV_KEYS[key(s)]
    return None


def split_admin(seg):
    s = (seg or "").strip(" .")
    for level, typ, rx in ADMIN_PREFIX:
        m = rx.match(s)
        if m:
            base = re.sub(r"\s*\([^)]*\)?", "", s[m.end():]).strip(" .")
            if level == "district":
                base = re.sub(r"(?i)^đảo\s+", "", base)
                inner = split_admin(base)
                if inner and inner[0] == "district":
                    return inner
            if base and len(base.split()) <= 5:
                return level, typ, base
    return None


def unit_name(typ, base):
    return f"{typ} {base}".strip()


class AdminGazetteer:
    def __init__(self):
        self.districts = defaultdict(Counter)
        self.by_base = defaultdict(Counter)
        self.wards = defaultdict(Counter)
        self.user_file = False
        self.official = None
        self.codes = {}
        self.usage = defaultdict(Counter)
        self.localities = {}
        self.attested = Counter()

    def add_district(self, prov, typ, base, n=1):
        bk = gkey(base)
        self.districts[(prov, bk)][(typ, base)] += n
        self.by_base[bk][prov] += n

    def add_usage(self, prov, typ, base, n):
        self.add_district(prov, typ, base, n)
        self.usage[gkey(base)][prov] += n

    def add_ward(self, prov, typ, base, dist_bk, n=1):
        self.wards[(prov, gkey(base))][(typ, base, dist_bk)] += n

    def load_official(self, adm):
        self.official = adm
        for prov, typ, base, code in adm.districts:
            self.add_district(prov, typ, base, 1000)
            self.codes[(prov, gkey(base), typ)] = code

    def known_district(self, base):
        return gkey(base) in self.by_base

    def district_code(self, prov, d):
        return self.codes.get((prov, gkey(d[1]), d[0]))

    def district(self, prov, base, typ=""):
        c = self.districts.get((prov, gkey(base)))
        if not c and base.isascii() and not base.isdigit():
            f = ascii_fold(base)
            hits = [k for p, k in self.districts if p == prov and ascii_fold(k) == f]
            c = self.districts[(prov, hits[0])] if len(hits) == 1 else None
        if not c:
            sq = gkey(base).replace(" ", "")
            hits = [k for p, k in self.districts if p == prov and k.replace(" ", "") == sq]
            c = self.districts[(prov, hits[0])] if len(hits) == 1 else None
        if not c:
            return None
        same = Counter({k: v for k, v in c.items() if typ and k[0] == typ})
        pool = same or c
        if not typ or not same:
            typed = Counter({k: v for k, v in pool.items() if k[0]})
            pool = typed or pool
        t, _ = pool.most_common(1)[0][0]
        return t, Counter({k[1]: v for k, v in c.items() if k[0] == t}).most_common(1)[0][0]

    def provinces_of_district(self, base, typ="", min_share=0.95):
        k = gkey(base)
        c = self.by_base.get(k)
        if not c:
            return None, 0
        provs = {p for p in c if not typ or any(t == typ for t, _ in self.districts[(p, k)])} or set(c)
        if len(provs) == 1:
            p = next(iter(provs))
            return (p if c[p] >= 2 else None), 1
        use = Counter({p: n for p, n in self.usage.get(k, {}).items() if p in provs})
        if use:
            p, n = use.most_common(1)[0]
            if n >= 20 and n / sum(use.values()) >= min_share:
                return p, len(provs)
        return None, len(provs)


CAFE = re.compile(r"\b(cà phê|café|cafe|coffee|caphe)\b")
TYPE_PREFIX = re.compile(
    r"^(?:(?:chuỗi|hệ thống|cửa hàng|nhà thuốc|hiệu thuốc|quầy thuốc|trung tâm tiêm chủng|công ty cổ phần|công ty cp|"
    r"công ty tnhh(?: mtv| một thành viên)?|công ty|tập đoàn|siêu thị|bệnh viện(?: đa khoa)?|phòng khám(?: đa khoa)?|"
    r"trường|cafe)\s+)*"
)


def brand_key(s):
    return CAFE.sub("cafe", key(s))


class BrandDict:
    """Loads brands.csv with both parent_org (Organization) and parent_brand (Brand)."""

    def __init__(self, path):
        self.parent_org = {}
        self.parent_brand = {}
        self.source = {}
        self.strong = []
        self.weak = []
        if not os.path.exists(path):
            return
        with open(path, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                name = r["name"].strip()
                self.parent_org[name] = (r.get("parent_org") or "").strip() or None
                self.parent_brand[name] = (r.get("parent_brand") or "").strip() or None
                self.source[name] = (r.get("source") or "curated").strip()
                for a in filter(None, (r.get("aliases") or "").split("|")):
                    self.strong.append((brand_key(a), name))
                cats = [key(x) for x in (r.get("weak_category") or "").split("|") if x]
                for a in filter(None, (r.get("weak_aliases") or "").split("|")):
                    self.weak.append((brand_key(a), name, cats))
        self.strong.sort(key=lambda x: -len(x[0]))
        self.weak.sort(key=lambda x: -len(x[0]))

    def match(self, head, path):
        k = brand_key(head)
        padded = f" {k} "
        # The leftmost alias is the outlet's own brand; a later one is the venue ('Katinat FPT Software', 'Lotteria - CoopMart'). Ties: longest.
        best = None
        for a, name in self.strong:
            i = padded.find(f" {a} ")
            if i >= 0 and (best is None or i < best[0]):
                best = (i, name)
        if best:
            return best[1], "gazetteer", None
        pk = key(path or "")
        rest = k[TYPE_PREFIX.match(k).end():]
        blocked = None
        for a, name, cats in self.weak:
            for cand in (k, rest):
                if cand == a or cand.startswith(a + " "):
                    if not cats or any(c in pk for c in cats):
                        return name, "gazetteer", None
                    blocked = name
        return None, None, blocked
