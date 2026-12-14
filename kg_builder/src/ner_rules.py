"""Rule-based NER for Vietnamese entity names: head name, house number, alley, street, ward, district, province.

Works on names such as
  'Cafe Cốt Dừa Cô Hạnh - 231 Nguyễn Khang (Quận Cầu Giấy, Hà Nội)'
  'Long Châu - 376 Lê Duẩn, P. An Phú, Tỉnh Gia Lai'
No model, no LLM.
"""
import re
from dataclasses import dataclass, field

from ner_gazetteer import CITY_PROVINCES, PROV_KEYS, ascii_fold, gkey, key, nfc, province_of, split_admin

TRAIL_PAREN = re.compile(r"\(([^()]*(?:\([^()]*\))?[^()]*)\)\s*$")
INNER_PAREN = re.compile(r"\(([^()]*)\)")
SPLIT = re.compile(r"\s+[-–—|]\s*|\s*[-–—|]\s+|\s*[,;]\s*")

NUM = r"(?:[A-Z]{1,2})?\d+[A-Za-z]?(?:\s*[/\-]\s*\d*[A-Za-z]?\d*[A-Za-z]?)*"
ALLEY_WORD = r"(?:[Nn]gõ|[Nn]gách|[Hh]ẻm|[Kk]iệt)"
HIGHWAY = r"(?:(?:[Qq]uốc [Ll]ộ|QL\.?|[Tt]ỉnh [Ll]ộ|TL\.?|ĐT\.?|[Đđ]ường [Tt]ỉnh|[Hh]ương [Ll]ộ|HL\.?)\s*\d+[A-Za-z]?)"
NUMBERED_ROAD = r"(?:[Đđ]ường\s+(?:[Ss]ố\s*)?[A-Z]{0,2}\d+[A-Za-z]?)"
DATE_ST = r"(?:\d{1,2}\s+[Tt]háng\s+\d{1,2}|\d{1,2}/\d{1,2}(?=\s*$))"
CAPW = r"[A-ZĐÀ-ỸÂĂÊÔƠƯ][\wÀ-ỹ'’.]*"
PROPER = rf"{CAPW}(?:\s+(?:{CAPW}|[Tt]háng|\d{{1,2}})){{0,5}}"
STREET = rf"(?:{HIGHWAY}|{NUMBERED_ROAD}|(?:(?:[Đđ]ường|[Pp]hố|[Đđại]{{2}} [Ll]ộ)\s+)?(?:{DATE_ST}|{PROPER}))"

HOUSE = re.compile(
    rf"^(?:(?:[Đđ]ịa chỉ|ĐC)\s*:?\s*)?(?:(?:[Ss]ố(?:\s+[Nn]hà)?|SN)\s+)?(?P<num>{NUM})\s+"
    rf"(?P<alley>(?:{ALLEY_WORD}\s+{NUM}\s+)+)?(?P<street>{STREET})$")
ALLEY = re.compile(rf"^(?P<alley>(?:{ALLEY_WORD}\s+{NUM}\s+)+)(?P<street>{STREET})$")
PREFIXED = re.compile(rf"^(?P<street>{HIGHWAY}|{NUMBERED_ROAD}|(?:[Đđ]ường|[Pp]hố|[Đđ]ại [Ll]ộ)\s+(?:{DATE_ST}|{PROPER}))$")
BARE_NUM = re.compile(rf"^(?:(?:[Ss]ố(?:\s+[Nn]hà)?|SN)\s+)?(?P<num>{NUM})$")
TAIL_ADDR = re.compile(rf"(?<=\s)(?P<num>{NUM})\s+(?P<alley>(?:{ALLEY_WORD}\s+{NUM}\s+)+)?(?P<street>{STREET})$")
HAMLET = re.compile(r"^(thôn|ấp|tổ|khu phố|kp|xóm|bản|buôn|đội|khối|km)\b", re.I)
LANDMARK = re.compile(r"^(cạnh|gần|đối diện|ngã|kế|sau|trước|bên|mặt)\b", re.I)
NOT_STREET = re.compile(
    r"\b(cafe|café|coffee|quán|nhà hàng|hotel|hostel|spa|sao|món|phút|tầng|miền|tea|food|bar|house|studio|"
    r"shop|online|mart|plaza|center|mall|travel|express|km|chi nhánh|cn|cơ sở)\b", re.I)
BUILDING_CODE = re.compile(r"^(CT|HH|TT|NO)\d", re.I)        # 'CT2 Nghĩa Đô' = apartment block CT2, not house no. + street
CITY_TAIL = re.compile(r"(?<!Xa Lộ)\s+(HN|ĐN|HCM|TPHCM|SG|Hà Nội)$")      # 'Tố Hữu Hà Nội' -> 'Tố Hữu'


def _same_place(a, b):
    fa, fb = (ascii_fold(x).replace("qui", "quy").replace("-", " ") for x in (a, b))
    return fa == fb or fa.startswith(fb + " ") or fb.startswith(fa + " ")


BRANCH_TAIL = re.compile(r"\s+(?:CN|Chi [Nn]hánh|Cơ [Ss]ở|CS)\s*\d*\b.*$")


@dataclass
class Mention:
    name: str
    head: str = ""
    house_no: str = None
    alley: str = None
    street: str = None            # display form
    street_how: str = None        # house | alley | prefixed | lexicon | tail
    ward: tuple = None            # (type, base)
    district: tuple = None        # (type, base)   type may be ''
    province: str = None
    geo_source: dict = field(default_factory=dict)   # level -> paren|inline|where|suffix
    landmarks: list = field(default_factory=list)
    leftovers: list = field(default_factory=list)    # unrecognised paren content
    rejected_number: str = None
    unit: object = None           # vn_admin.Ward when the ward matched the official list
    body_district: str = None     # bare district name written right after the address in the name
    district_conflict: tuple = None   # (stated district, district the street evidence points to)


def street_display(s):
    s = " ".join(s.split())
    m = re.match(r"^(?:[Đđ]ường|[Pp]hố)\s+(?!(?:[Ss]ố|[Tt]ỉnh)\b)(?![A-Z]{0,2}\d+[A-Za-z]?$)(.+)$", s)
    return m.group(1) if m else s


def street_key(s):
    return key(street_display(s))


def plausible_street(s):
    return not NOT_STREET.search(s) and len(street_display(s)) > 2 and len(s.split()) <= 7


class Parser:
    def __init__(self, gaz, lexicon=None, evidence=None):
        self.gaz = gaz
        self.lexicon = lexicon or {}      # street_key -> display
        self.evidence = evidence          # street_evidence.StreetEvidence mined from POI addresses

    # ---------------- admin units
    def _set(self, m, level, value, src):
        if getattr(m, level) is None:
            setattr(m, level, value)
            m.geo_source[level] = src

    def _paren(self, m, content, src="paren"):
        """Segments of the trailing parenthesis, read right to left: [ward,] [district,] province."""
        segs = [s.strip() for s in content.split(",") if s.strip()]
        if not segs:
            return
        p = province_of(segs[-1])
        if p:
            self._set(m, "province", p, src)
            segs = segs[:-1]
        for seg in reversed(segs):
            sp = split_admin(seg)
            if sp:
                level, typ, base = sp
                if province_of(base) == m.province and m.province in CITY_PROVINCES:
                    continue                                   # '(Thành phố Hồ Chí Minh, TP.HCM)'
                if not m.province and province_of(base) in CITY_PROVINCES:
                    self._set(m, "province", province_of(base), src)
                    continue
                self._set(m, level, (typ, base), src)
            elif m.province and self.gaz.district(m.province, seg):
                self._set(m, "district", ("", seg), src)
            elif not m.province and self.gaz.known_district(seg):
                self._set(m, "district", ("", seg), src)
            elif province_of(seg):
                pass                                               # '(Đồng Nai, TP.HCM)': a province, never a street
            elif street_key(seg) in self.lexicon or HOUSE.match(seg) or PREFIXED.match(seg):
                self._address(m, seg, in_paren=True)
            else:
                m.leftovers.append(seg)

    # ---------------- address segments
    def _take(self, m, num, street, how, alley=None):
        if m.street is not None:
            if how == "lexicon" and self.gaz.known_district(street):
                self._set(m, "district", ("", street), "inline")   # 'Yên Hòa, Cầu Giấy': second name is the district
                return
            # a bare name (no house number) gives way to a numbered address or follows a district/province name:
            # 'Thảo Điền, 27 Nguyễn Bá Lân', 'Biên Hòa – Võ Thị Sáu'
            cur_admin = self.gaz.known_district(m.street) or province_of(m.street)
            if not (m.street_how == "lexicon" and (cur_admin or how in ("house", "alley", "prefixed"))):
                return
            if m.district is None and self.gaz.known_district(m.street):
                self._set(m, "district", ("", m.street), "inline")
            m.street = None
        st = street_display(street)
        if num and BUILDING_CODE.match(num):
            if key(st) not in self.lexicon:
                return
            num = None                                          # 'CT2A Lưu Hữu Phước': keep the street, drop the block code
        if key(st) not in self.lexicon:
            st = CITY_TAIL.sub("", st)
        p = province_of(st)
        if p and (p == m.province or (how == "tail" and not m.province)):
            return                                              # 'Phở Số 1 Hà Nội' / a street named after its own city
        if re.match(r"(?i)^(đại học|tp\.?)(\s|$)", st):
            return                                              # 'TP. HCM', 'Đại Học Hà Nội' ('P. Bà Triệu' = phố, kept)
        m.house_no = num.replace(" ", "") if num else None
        m.alley = " ".join(alley.split()) if alley else None
        m.street, m.street_how = st, how

    def _override_district(self, m, base, typ=""):
        """Business's own address text beats the aggregator's parenthesis when they name different districts."""
        if (m.district and m.geo_source.get("district") == "paren" and m.province
                and self.gaz.district(m.province, base) and not _same_place(base, m.district[1])):
            m.district, m.geo_source["district"] = (typ, base), "inline_override"
            if m.geo_source.get("ward") == "paren":
                m.ward = None
                m.geo_source.pop("ward")
                m.unit = None

    def _address(self, m, seg, in_paren=False, pending_num=None):
        """Try to read one segment as an address. -> True when consumed."""
        x = HOUSE.match(seg)
        if x and re.match(DATE_ST, f"{x['num']} {x['street']}"):
            x = None                                             # '30 Tháng 4' is a street name
        if x and plausible_street(x["street"]):
            self._take(m, x["num"], x["street"], "house", x["alley"])
            return True
        x = ALLEY.match(seg)
        if x and plausible_street(x["street"]):
            self._take(m, pending_num, x["street"], "alley", x["alley"])
            return True
        x = PREFIXED.match(seg)
        if x and plausible_street(x["street"]):
            self._take(m, pending_num, x["street"], "prefixed")
            return True
        if pending_num and re.match(rf"^{PROPER}$", seg) and street_key(seg) in self.lexicon:
            self._take(m, pending_num, seg, "house")
            return True
        if street_key(seg) in self.lexicon:
            self._take(m, None, self.lexicon[street_key(seg)], "lexicon")
            return True
        return False

    def tail_address(self, m, seg):
        """Address written without delimiter at the end of a segment. -> the segment without it"""
        rest, dist = self._strip_tail_district(m, seg)
        x = TAIL_ADDR.search(rest)
        if x and re.search(r"(?i)\bsố\s*$", rest[:x.start()]):
            x = None                                             # 'Phở Số 1 Hà Nội' is a brand, not house 1
        if x and street_key(x["street"]) in self.lexicon and not re.match(DATE_ST, f"{x['num']} {x['street']}"):
            self._take(m, x["num"], x["street"], "tail", x["alley"])
            if dist:
                self._set(m, "district", ("", dist), "suffix")
            return rest[:x.start()].strip()
        if x and plausible_street(x["street"]):
            m.rejected_number = f"{x['num']} {x['street']}"
        return seg

    def _strip_tail_district(self, m, seg):
        """'43 Nguyễn Khang Cầu Giấy' -> ('43 Nguyễn Khang', district Cầu Giấy)."""
        toks = seg.split()
        for n in (4, 3, 2):
            if len(toks) <= n + 1:
                continue
            base = " ".join(toks[-n:])
            rest = " ".join(toks[:-n])
            if self.gaz.known_district(base):
                x = TAIL_ADDR.search(" " + rest)
                if x and street_key(x["street"]) in self.lexicon:
                    return rest, base
        return seg, None

    def parse(self, name, where=None):
        name = " ".join(nfc(name).split())
        m = Mention(name=name)
        body, paren = name, None
        x = TRAIL_PAREN.search(body)
        if x:
            body, paren = body[:x.start()].strip(), x.group(1)
        for inner in INNER_PAREN.findall(body):
            (m.landmarks if LANDMARK.match(inner.strip()) else m.leftovers).append(inner.strip())
        body = " ".join(INNER_PAREN.sub(" ", body).split())
        if paren:
            self._paren(m, paren)
        if where:
            self._where(m, where)

        segs = [s.strip(" .") if not re.match(r"^[PQXH]\.", s.strip()) else s.strip()
                for s in SPLIT.split(body) if s.strip(" .")]
        head_end = len(segs)
        pending = addr_i = None
        for i, seg in enumerate(segs):
            if i == 0:
                continue
            sp = split_admin(seg)
            if sp and street_key(seg) not in self.lexicon:             # 'Xã Đàn' is a street in Hà Nội
                level, typ, base = sp
                prov = province_of(base)
                if prov and level == "district" and (prov in CITY_PROVINCES or i == len(segs) - 1):
                    self._set(m, "province", prov, "inline")
                else:
                    self._set(m, level, (typ, base), "inline")
                    if level == "district":
                        self._override_district(m, base, typ)
                head_end = min(head_end, i)
                continue
            if province_of(seg) and (i == len(segs) - 1 or seg.lower().startswith("tỉnh")):
                self._set(m, "province", province_of(seg), "inline")
                head_end = min(head_end, i)
                continue
            if LANDMARK.match(seg) or HAMLET.match(seg):
                m.landmarks.append(seg)
                head_end = min(head_end, i)
                continue
            n = BARE_NUM.match(seg)
            if n:
                pending, head_end = n["num"], min(head_end, i)
                continue
            if self._address(m, seg, pending_num=pending):
                head_end = min(head_end, i)
                pending = None
                addr_i = i
                continue
            if addr_i is not None and i == addr_i + 1 and m.street and key(seg) != key(m.street):
                m.body_district = seg                            # judged against street evidence below
            x = HOUSE.match(seg)
            if x:
                m.rejected_number = seg
            if i == len(segs) - 1 and m.district is None and self.gaz.known_district(seg) and head_end < len(segs):
                self._set(m, "district", ("", seg), "inline")

        # address / geography glued to the end of the last or only segment, without delimiter
        if m.street is None and segs:
            segs[-1] = self.tail_address(m, segs[-1])

        head = segs[0] if segs else body
        m.head = BRANCH_TAIL.sub("", head).strip() or head
        self._street_or_ward(m)
        if self.evidence and m.district and m.geo_source.get("district") == "paren":
            self._check_district(m)
        return m

    def _street_or_ward(self, m):
        """'Yên Hòa, Cầu Giấy': a bare name that is an official ward of the stated district is the ward, not a street."""
        adm = self.gaz.official
        if not (adm and m.street and m.street_how == "lexicon" and m.ward is None and m.district):
            return
        prov = m.province or self.gaz.provinces_of_district(m.district[1], m.district[0])[0]
        w, _ = adm.find_ward(prov, m.street, "", ("", m.district[1])) if prov else (None, None)
        if w:
            m.ward, m.unit, m.street, m.street_how = (w.type, w.base), w, None, None
            m.geo_source["ward"] = "inline"

    def _check_district(self, m):
        verdict, other = self.evidence.judge(m.province, m.street, m.district[1], m.body_district)
        if verdict == "switch":
            m.district, m.geo_source["district"] = ("", other), "street_evidence"
        elif verdict == "drop":
            m.district_conflict = (m.district[1], other)
            m.district = None
            m.geo_source.pop("district", None)
        if verdict != "keep" and m.geo_source.get("ward") == "paren":
            m.ward, m.unit = None, None
            m.geo_source.pop("ward")

    def _where(self, m, where):
        """attrs.where is a real postal address: '50A Hùng Vương, P. Phú Nhuận, TP Huế, Thừa Thiên Huế'."""
        segs = [s.strip() for s in INNER_PAREN.sub(" ", nfc(where)).split(",") if s.strip()]
        if not segs or ";" in where or " và " in where:
            return                                             # several locations -> do not guess
        if province_of(segs[-1]) is None and key(segs[-1]) == "việt nam":
            segs = segs[:-1]
        if not segs or province_of(segs[-1]) is None:
            return
        self._set(m, "province", province_of(segs[-1]), "where")
        for seg in reversed(segs[:-1]):
            sp = split_admin(seg)
            if sp:
                self._set(m, sp[0], (sp[1], sp[2]), "where")
            elif self.gaz.district(m.province, seg):
                self._set(m, "district", ("", seg), "where")
            else:
                x = HOUSE.match(seg)
                if x and plausible_street(x["street"]):
                    self._take(m, x["num"], x["street"], "house", x["alley"])


# ---------------------------------------------------------------- toponym at the end of a name without parenthesis
STYLE_BEFORE = re.compile(
    r"\b(phở|bún(?: bò| chả| đậu| cá| riêu)?|bánh(?: mì| canh| xèo| bèo| bột lọc| cuốn)?|mì|nem(?: nướng| chua)?|"
    r"cơm(?: tấm| gà| hến)?|chè|lẩu|vịt(?: quay)?|gà|bò(?: tơ)?|hủ tiếu|cao lầu|đặc sản|hương vị|món|ẩm thực|"
    r"quán|vị|người|gốc|nhớ|xứ|bia|muối|nước mắm|lụa|gốm|đi|đường|xa lộ|chủ tịch|bác)\s*$", re.I)


def suffix_province(head):
    """'Nhà thuốc FPT Long Châu Đà Nẵng' -> ('Đà Nẵng', prefix_before_it, styled?)"""
    toks = head.split()
    for n in (6, 5, 4, 3, 2, 1):
        if len(toks) <= n:
            continue
        tail = " ".join(toks[-n:])
        k = key(tail)
        p = PROV_KEYS.get(k) or (province_of(tail) if re.match(r"(?i)^(tp|thành phố|tỉnh)", tail) else None)
        if p and len(k) >= 3:
            before = " ".join(toks[:-n])
            if p == "Bình Dương" and re.search(r"(?i)\bthái$", before):
                return None, None, False                       # 'Thái Bình Dương' = Pacific
            before = re.sub(r"(?i)\s+(tp\.?|thành phố|tỉnh|tại|ở)$", "", before)
            return p, before, bool(STYLE_BEFORE.search(before))
    return None, None, False


WARD_BEFORE = re.compile(r"(?i)(?<!\w)(xã|phường)\s*$")        # 'thị trấn Tứ Kỳ' is the seat of that district


def suffix_district(head, gaz):
    """'La Mer Nha Trang' -> (province, (type, base), prefix, styled?) when the district name is unique to one province."""
    toks = head.split()
    for n in (4, 3, 2, 1):
        if len(toks) <= n:
            continue
        tail = " ".join(toks[-n:])
        sp = split_admin(tail)
        if sp and sp[0] == "district":
            typ, base = sp[1], sp[2]
        elif n >= 2 and tail[:1].isupper():
            typ, base = "", tail
        else:
            continue
        prov = gaz.provinces_of_district(base, typ)[0]
        if not prov or province_of(base):
            continue
        d = gaz.district(prov, base, typ)
        if not d:
            continue
        before = " ".join(toks[:-n])
        if WARD_BEFORE.search(before):                         # 'HTX ... xã Tân Sơn' names a commune
            continue
        return prov, d, before, bool(STYLE_BEFORE.search(before))
    return None
