"""Vietnamese Text2Cypher without LLM (tier 0: gazetteer + rules + schema-graph path search).

Implements the doc "Non-LLM Vietnamese Text2Cypher Approaches":
  - Architecture 1: graph-first dictionary (names + aliases from export/nodes.json), forward maximum
    matching over syllables, accent-insensitive fallback (NFC + fold, đ -> d).
  - Architecture 4: multi-hop joins found by shortest path on the ontology schema graph, so the
    question may skip intermediate nodes ("thương hiệu nào có cửa hàng ở Đà Nẵng").
  - Compiled Cypher 5: anchors in MATCH, NOT EXISTS {} for negation, COLLECT {} + DISTINCT for
    counts (no path fan-out), every user value goes through $params, labels/types from an allowlist,
    read-only execution.

Usage:
  python src/text2cypher.py "Có bao nhiêu cửa hàng Highlands Coffee ở Hà Nội?"
  python src/text2cypher.py --run "thuong hieu nao co nhieu cua hang nhat"      # needs Neo4j
  python src/text2cypher.py --run            # interactive, one question per line
"""
import argparse
import json
import os
import re
import sys
import unicodedata
from collections import deque

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(ROOT)
ONTO_PATH = os.path.join(REPO_ROOT, "shared", "ontology", "ontology.json")
NODES_PATH = os.path.join(REPO_ROOT, "outputs", "final_graph", "nodes.json")
MAXN = 20  # longest name, in syllables, tried by maximum matching
DEFAULT_LIMIT = 25


ABBREV = {"hđqt": "hội đồng quản trị", "hdqt": "hội đồng quản trị", "tgđ": "tổng giám đốc", "tgd": "tổng giám đốc",
          "gđ": "giám đốc", "đh": "đại học", "dh": "đại học", "cđ": "cao đẳng", "cty": "công ty", "ctcp": "công ty cổ phần",
          "cp": "cổ phần", "tnhh": "trách nhiệm hữu hạn", "uỷ": "ủy", "thpt": "trung học phổ thông"}


def words(s):
    """Words as written, abbreviations spelled out ("ĐH" -> "đại học"): the same split for names and questions."""
    out = []
    for w in re.findall(r"\w+", unicodedata.normalize("NFC", s)):
        out += ABBREV[w.lower()].split() if w.lower() in ABBREV else [w]
    return out


def toks(s):
    return [w.lower() for w in words(s)]


def fold(s):
    s = unicodedata.normalize("NFD", s.lower().replace("đ", "d"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


# ---------------------------------------------------------------- schema (allowlist)
ONTO = json.load(open(ONTO_PATH, encoding="utf-8"))
LABELS = {n["id"] for n in ONTO["nodes"]}
EDGES = [(r["type"].upper(), f, t) for r in ONTO["relationships"] for f in r["from"] for t in r["to"]]
REL_TYPES = {e[0] for e in EDGES}  # allowlist = ontology
SYMMETRIC = {r["type"].upper() for r in ONTO["relationships"] if r.get("symmetric")}  # PARTNER_OF: no direction
# path finding only walks (label, type, label) triples that have data (written by --refresh-schema);
# the ontology alone allows paths that can only ever return 0 rows
SCHEMA_PATH = os.path.join(REPO_ROOT, "outputs", "final_graph", "schema_triples.json")
if os.path.exists(SCHEMA_PATH):
    EDGES = [(r, f, t) for r, f, t, _ in json.load(open(SCHEMA_PATH, encoding="utf-8"))
             if r in REL_TYPES and f in LABELS and t in LABELS]
HUBS = {"Location", "Category", "Address", "Street"}  # never used as intermediate hops
HIERARCHY = {  # rel into the hub -> chain that rolls the hub node up to its ancestors
    "Location": ("LOCATED_IN", "HELD_IN", "-[:PART_OF_REGION*0..3]->(:Location)-[:MERGED_INTO*0..1]->"),
    "Category": ("IN_CATEGORY", None, "-[:SUBCATEGORY_OF*0..2]->"),
}
PATH_RELS = sorted(REL_TYPES - {"IN_CATEGORY", "SUBCATEGORY_OF", "LOCATED_IN", "HELD_IN", "PART_OF_REGION",
                                "MERGED_INTO", "HAS_ADDRESS", "ON_STREET"})


# no relation word: an organisation and a brand are owner / operator; outlets always come with "cửa hàng, chi nhánh"
DEFAULT_RELS = {frozenset(("Organization", "Brand")): {"BRAND_OF", "OPERATES"}}


def rels_between(x, y):
    return [r for r, f, t in EDGES if f == x and t == y], [r for r, f, t in EDGES if f == y and t == x]


def neighbours(x):
    out = []
    for _, f, t in EDGES:
        if f == x and t not in out:
            out.append(t)
        if t == x and f not in out:
            out.append(f)
    return out


def bfs_path(a, b):
    """Shortest label path a..b on the schema graph; hub labels only as endpoints."""
    if a == b:
        return [a]
    prev, q = {a: None}, deque([a])
    while q:
        x = q.popleft()
        for y in neighbours(x):
            if y in prev:
                continue
            prev[y] = x
            if y == b:
                path = [b]
                while prev[path[-1]] is not None:
                    path.append(prev[path[-1]])
                return path[::-1]
            if y not in HUBS:
                q.append(y)
    return None


def find_path(src, dst, hint):
    """Label path src..dst; with a hint, the path must use one hinted edge. Returns (labels, hint_hop)."""
    best = None
    for rel, _ in hint or []:
        for r, f, t in EDGES:
            if r != rel:
                continue
            for x, y in ((f, t), (t, f)):
                p1, p2 = bfs_path(src, x), bfs_path(y, dst)
                if p1 and p2 and (best is None or len(p1) + len(p2) < len(best[0])):
                    best = (p1 + p2, len(p1) - 1)
    if best:
        return best
    if src == dst and rels_between(src, dst)[0]:
        return [src, dst], None
    if src == dst:  # no X-X relation (Brand, Event…): go through a neighbour, "brand -> owner <- brand"
        paths = [p + [dst] for p in (bfs_path(src, y) for y in neighbours(src) if y not in HUBS) if p]
        return (min(paths, key=len) if paths else None), None
    return bfs_path(src, dst), None


def hop(x, y, hint=None, x_subject=True, rec=None, cc=None):
    """Render one relationship hop from the x side to the y side."""
    fwd, bwd = rels_between(x, y)
    if hint:
        alts = [(r, inv) for r, inv in hint if r in fwd or r in bwd]
        if x == y:  # same label: direction comes from who is the subject in the sentence
            rec_s = "{%d,%d}" % rec if rec else ""  # "gián tiếp / mọi cấp": bounded recursion, never open-ended
            sym = [r for r, _ in alts if r in SYMMETRIC]
            if sym and len(sym) == len(alts):  # "đối tác của X": stored one way, true both ways
                return "-[:%s]-" % "|".join(dict.fromkeys(sym)) + rec_s
            dirs = [(r, "->" if x_subject != inv else "<-") for r, inv in alts]
            d0 = dirs[0][1]
            types = [r for r, d in dirs if d == d0]
            h = ("-[:%s]->" if d0 == "->" else "<-[:%s]-") % "|".join(types)
            h += rec_s
            if cc is not None:
                cc.flips.append(h)
            return h
        fwd, bwd = [r for r, _ in alts if r in fwd], [r for r, _ in alts if r in bwd]
    if x == y:
        return "-[:%s]-" % "|".join(fwd)
    if not hint and DEFAULT_RELS.get(frozenset((x, y))):
        keep = DEFAULT_RELS[frozenset((x, y))]
        fwd, bwd = [r for r in fwd if r in keep], [r for r in bwd if r in keep]
    types = "|".join(dict.fromkeys(fwd + bwd))
    if fwd and not bwd:
        return "-[:%s]->" % types
    if bwd and not fwd:
        return "<-[:%s]-" % types
    return "-[:%s]-" % types


def render_path(labels, end_node, hint=None, hint_hop=None, x_subject=True, rec=None, cc=None):
    """Pattern text after the start node: hops + intermediate nodes + end_node."""
    out = ""
    for i in range(len(labels) - 1):
        x, y = labels[i], labels[i + 1]
        h = hop(x, y, hint if (hint_hop is None or i == hint_hop) else None, x_subject, rec, cc)
        last = i == len(labels) - 2
        if i == 0 and x in HIERARCHY and y != x and HIERARCHY[x][0] in h + (HIERARCHY[x][1] or "#"):
            out += _reverse_chain(HIERARCHY[x][2]) + f"(:{x})"  # start node is the hub: walk down first
        out += h
        if y in HIERARCHY and x != y and (HIERARCHY[y][0] in h or (HIERARCHY[y][1] or "#") in h) and last:
            out += f"(:{y})" + HIERARCHY[y][2] + end_node
        else:
            out += end_node if last else f"(:{y})"
    return out


def _reverse_chain(chain):
    # "-[:A*0..3]->(:L)-[:B*0..1]->" read from the far end: "<-[:B*0..1]-(:L)<-[:A*0..3]-"
    hops = re.findall(r"-\[(:[^\]]+)\]->", chain)
    nodes = re.findall(r"\((:[^)]+)\)", chain)
    out = ""
    for i, h in enumerate(reversed(hops)):
        out += f"<-[{h}]-"
        if i < len(nodes):
            out += f"({nodes[::-1][i]})"
    return out


# ---------------------------------------------------------------- Vietnamese lexicon
def _n(label, subtype=None, hint=None, level=None):
    return {"kind": "noun", "label": label, "subtype": subtype, "hint": hint, "level": level}


BRANCH = [("BRANCH_OF", False)]
NOUNS = {
    ("công ty", "doanh nghiệp", "nhà thuốc", "đơn vị"): _n("Organization"),
    ("tập đoàn",): _n("Organization", "Group"),
    ("ngân hàng",): _n("Organization", "Bank"),
    ("bệnh viện",): _n("Organization", "Hospital"),
    ("phòng khám", "nha khoa"): _n("Organization", "Clinic"),
    ("trường", "trường học"): _n("Organization", "School"),
    ("bưu điện", "bưu cục"): _n("Organization", "PostOffice"),
    ("văn phòng luật", "văn phòng luật sư", "công ty luật"): _n("Organization", "LegalOffice"),
    ("khách sạn", "nhà nghỉ", "homestay", "resort"): _n("Organization", "Lodging"),
    ("nhà hàng", "quán ăn", "quán cà phê", "quán cafe", "quán nước"): _n("Organization", "FnB"),
    ("hợp tác xã", "htx"): _n("Organization", "Cooperative"),
    ("trang trại",): _n("Organization", "Farm"),
    ("cửa hàng", "chi nhánh", "cơ sở", "điểm bán", "đại lý", "cửa hiệu", "outlet"): _n("Organization", hint=BRANCH),
    ("công ty con", "đơn vị thành viên", "công ty thành viên", "doanh nghiệp thành viên"): _n("Organization", hint=[("SUBSIDIARY_OF", False)]),
    ("công ty mẹ",): _n("Organization", hint=[("SUBSIDIARY_OF", True)]),
    ("thương hiệu", "chuỗi", "nhãn hàng"): _n("Brand"),
    ("dự án",): _n("Project"),
    ("khu đô thị",): _n("Project", "UrbanArea"),
    ("trung tâm thương mại", "tttm", "mall"): _n("Project", "Mall"),
    ("khu công nghiệp", "kcn"): _n("Project", "IndustrialPark"),
    ("nhà máy", "cơ sở hạ tầng"): _n("Facility"),
    ("cảng",): _n("Facility", "Port"),
    ("chợ",): _n("Facility", "Market"),
    ("nhà máy điện",): _n("Facility", "PowerPlant"),
    ("làng nghề",): _n("Facility", "CraftVillage"),
    ("điểm du lịch", "khu du lịch"): _n("Facility", "TouristSite"),
    ("vùng sản xuất", "vùng nguyên liệu", "vùng chuyên canh", "vùng trồng"): _n("ProductionArea"),
    ("sản phẩm",): _n("Product"),
    ("đặc sản",): _n("Product", "SpecialtyProduct"),
    ("sự kiện", "hội chợ"): _n("Event"),
    ("lễ hội",): _n("Event", "Festival"),
    ("triển lãm",): _n("Event", "Exhibition"),
    ("hội nghị",): _n("Event", "Conference"),
    ("người", "cá nhân", "nhân vật"): _n("Person"),
    ("luật sư",): _n("Person", "LegalPractitioner"),
    ("đại sứ thương hiệu", "người nổi tiếng", "người mẫu"): _n("Person", hint=[("ENDORSES", False)]),
    ("người sáng lập", "nhà sáng lập", "nhà đồng sáng lập"): _n("Person", hint=[("FOUNDED_BY", True)]),
    ("lãnh đạo", "ban lãnh đạo", "sếp", "người đứng đầu", "người điều hành"): _n("Person", hint=[("HOLDS_POSITION", False)]),
    ("founder", "co-founder", "đồng sáng lập", "người đồng sáng lập"): _n("Person", hint=[("FOUNDED_BY", True)]),
    ("nhà đầu tư", "quỹ đầu tư", "cổ đông"): _n("Organization", hint=[("INVESTS_IN", False), ("OWNS", False)]),
    ("đối tác",): _n("Organization", hint=[("PARTNER_OF", False)]),
    ("đơn vị trực thuộc",): _n("Organization", hint=[("SUBSIDIARY_OF", False)]),
    ("tỉnh", "thành phố", "tỉnh thành", "tp"): _n("Location", level="province"),
    ("quận", "huyện", "quận huyện", "thị xã"): _n("Location", level="district"),
    ("phường", "xã", "phường xã", "thị trấn"): _n("Location", level="ward"),
    ("đường", "phố", "tuyến đường", "con đường"): _n("Street"),
    ("địa chỉ",): _n("Address"),
    ("ngành", "lĩnh vực", "ngành nghề", "danh mục"): _n("Category"),
}


# title word -> (text the HOLDS_POSITION role must contain, text it must not contain)
ROLE_WORDS = {
    ("chủ tịch", "phó"): ("chủ tịch", "chủ tịch hội đồng quản trị", "chủ tịch hội đồng thành viên", "chủ tịch hđqt"),
    ("phó chủ tịch", None): ("phó chủ tịch", "phó chủ tịch hội đồng quản trị", "phó chủ tịch hđqt"),
    ("tổng giám đốc", "phó"): ("tổng giám đốc", "ceo", "tgđ", "giám đốc điều hành", "tổng gđ"),
    ("phó tổng giám đốc", None): ("phó tổng giám đốc", "phó tgđ", "deputy ceo"),
    ("giám đốc", "phó"): ("giám đốc",),
    ("hiệu trưởng", None): ("hiệu trưởng", "rector"),
    ("ủy viên", None): ("ủy viên", "uỷ viên", "ủy viên hội đồng quản trị", "uỷ viên hội đồng quản trị", "ủy viên hđqt",
                        "uỷ viên hđqt", "thành viên hội đồng quản trị", "thành viên hđqt"),
}
ROLE_ALSO = {"tổng giám đốc": ["tgđ", "ceo"], "ủy viên": ["uỷ viên", "thành viên hđqt", "thành viên hội đồng quản trị"],
             "hiệu trưởng": ["rector"]}  # other spellings of the title inside r.role (matched lower-cased)


def _r(*alts):
    return {"kind": "rel", "hint": [(a, False) if isinstance(a, str) else a for a in alts]}


RELS = {
    ("điều hành", "chức vụ", "đại diện pháp luật", "giữ chức", "đứng đầu", "nắm quyền",
     "dẫn dắt", "chèo lái", "cầm lái"): _r("HOLDS_POSITION"),
    **{tuple(ws): dict(_r("HOLDS_POSITION"), role=role) for role, ws in ROLE_WORDS.items()},
    ("làm việc", "công tác", "nhân viên"): _r("WORKS_FOR", "HOLDS_POSITION"),
    ("đại sứ", "quảng cáo", "gương mặt đại diện"): _r("ENDORSES"),
    ("sáng lập", "thành lập", "đồng sáng lập", "lập ra", "lập nên", "khai sinh", "sáng lập ra", "thành lập nên",
     "gây dựng"): _r(("FOUNDED_BY", True)),
    ("sở hữu", "nắm giữ", "chủ sở hữu", "nắm cổ phần", "nắm cổ phần chi phối", "góp cổ phần", "cổ phần",
     "nắm quyền sở hữu"): _r("OWNS", ("BRAND_OF", True), ("SUBSIDIARY_OF", True)),
    ("đầu tư", "rót vốn", "góp vốn", "bơm vốn", "đổ vốn", "đầu tư vốn", "rót tiền", "đổ tiền"): _r("INVESTS_IN"),
    ("chủ đầu tư",): _r("DEVELOPS", "INVESTS_IN"),
    ("mua lại", "thâu tóm", "thôn tính", "mua đứt", "mua toàn bộ", "thâu tóm lại"): _r("ACQUIRED"),
    ("sáp nhập",): _r("MERGED_INTO", "ACQUIRED"),
    ("hợp tác", "liên doanh", "bắt tay", "liên kết hợp tác", "ký kết hợp tác", "bắt tay hợp tác",
     "liên minh", "cộng tác", "ký kết", "hợp tác chiến lược"): _r("PARTNER_OF"),
    ("cung cấp", "cung ứng", "nhà cung cấp"): _r("SUPPLIES"),
    ("phát triển", "xây dựng"): _r("DEVELOPS"),
    ("vận hành", "quản lý", "khai thác"): _r("OPERATES"),
    ("thuê mặt bằng", "nằm trong", "đặt trong"): _r("OPERATES_IN", "PART_OF"),
    ("sản xuất", "ra mắt", "cho ra mắt", "phát hành", "chế tạo", "làm ra", "tung ra"): _r("PRODUCES"),
    ("tổ chức",): _r("ORGANIZES"),
    ("đăng cai",): _r(("HOSTS", True)),
    ("diễn ra", "tổ chức tại", "tổ chức ở", "diễn ra tại", "diễn ra ở"): _r("HELD_IN", ("HOSTS", True)),
    ("tài trợ", "nhà tài trợ"): _r("SPONSORS"),
    ("tham gia",): _r("PARTICIPATES_IN"),
    ("thành viên", "sinh viên", "học viên", "hội viên"): _r("MEMBER_OF"),
    ("thuộc", "trực thuộc"): _r("SUBSIDIARY_OF", "BRANCH_OF", "BRAND_OF", "PART_OF", "PART_OF_REGION"),
}
WORDS = {
    ("nào",): {"kind": "which"},
    ("gì",): {"kind": "what"},
    ("ai",): {"kind": "who"},
    ("ở đâu", "đâu", "nơi nào", "chỗ nào"): {"kind": "where"},
    ("bao nhiêu", "mấy", "số lượng", "đếm", "tổng số"): {"kind": "count"},
    ("những", "các", "liệt kê", "danh sách", "kể tên"): {"kind": "list"},
    ("không", "chưa", "không có", "chưa có", "chưa từng", "ngoại trừ", "trừ"): {"kind": "neg"},
    ("trên", "hơn", "nhiều hơn", "lớn hơn", "quá"): {"kind": "cmp", "op": ">"},
    ("ít nhất", "tối thiểu", "từ"): {"kind": "cmp", "op": ">="},
    ("dưới", "ít hơn", "nhỏ hơn"): {"kind": "cmp", "op": "<"},
    ("tối đa", "không quá", "nhiều nhất là"): {"kind": "cmp", "op": "<="},
    ("đúng", "bằng"): {"kind": "cmp", "op": "="},
    ("nhiều",): {"kind": "most", "dir": "DESC"},
    ("ít",): {"kind": "most", "dir": "ASC"},
    ("nhất",): {"kind": "sup"},
    ("top",): {"kind": "top"},
    ("ở", "tại", "trong địa bàn"): {"kind": "cue", "label": "Location"},
    ("quan hệ", "liên quan", "kết nối", "liên kết", "mối liên hệ", "đường đi"): {"kind": "path"},
    ("được", "bị", "bởi", "do", "mà"): {"kind": "passive"},  # open a relative / passive clause
    ("gián tiếp",): {"kind": "indirect"},
    ("và", "nhưng", "hoặc", "đồng thời"): {"kind": "conj"},
    ("trực tiếp",): {"kind": "direct"},
    ("tất cả các cấp", "mọi cấp", "các cấp", "đệ quy", "nhiều cấp"): {"kind": "allLevels"},
}
NUMBER_WORDS = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "tư": 4, "năm": 5, "sáu": 6, "bảy": 7,
                "tám": 8, "chín": 9, "mười": 10, "trăm": 100, "nghìn": 1000, "ngàn": 1000}
NUMBER_WORDS_F = {fold(k): v for k, v in NUMBER_WORDS.items()}
PROVINCE_ALIASES = {"TP.HCM": ["hồ chí minh", "thành phố hồ chí minh", "tp hồ chí minh", "tphcm", "tp hcm",
                               "hcm", "sài gòn"],
                    "Thừa Thiên Huế": ["huế"]}

CORP_WORDS = re.compile(r"^(tập đoàn|công ty (cổ phần|cp|tnhh|trách nhiệm hữu hạn)( một thành viên| mtv)?|công ty|ctcp"
                        r"|ngân hàng tmcp|trường)\s+|\s+(group|corporation|corp|jsc|holdings?|co\.?,? ltd\.?)$", re.I)


BRACKET = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")


def name_variants(nm, own=()):
    """'Công ty CP Viễn thông FPT (FPT Telecom)' -> + 'Công ty CP Viễn thông FPT', 'FPT Telecom', 'Viễn thông FPT'.
    A bracket is a name only if it starts with a capital/digit: '(xuất khẩu phần mềm)' is a description.
    Returns (variant, weak): the part before a bracket is weak unless the bracket is the node's own name —
    'Công ty CP Viễn thông FPT (FPT Play)' is FPT Play, 'FPT Telecom (dịch vụ hạ tầng)' is one side of it;
    a weak reading is dropped when another node is plainly called that. 'X (own name)' is a plain gloss."""
    out = [(nm, False)]
    m = BRACKET.match(nm)
    if m:
        named = m.group(2)[:1].isupper() or m.group(2)[:1].isdigit()
        out.append((m.group(1), " ".join(toks(m.group(2))) not in own))
        if named:
            out.append((m.group(2), False))
    return out + [(CORP_WORDS.sub("", v).strip(), w) for v, w in out]


LEX_A, LEX_F = {}, {}
for table in (NOUNS, RELS, WORDS):
    for phrases, entry in table.items():
        for ph in phrases:
            key = " ".join(toks(ph))
            LEX_A.setdefault(key, entry)
            LEX_F.setdefault(fold(key), entry)

ENTITY_PRIORITY = ["Organization:group", "Brand", "Location:province", "Organization:big", "Location:district",
                   "Person", "Project",
                   "Facility", "Event", "Product", "ProductionArea", "Category", "Organization",
                   "Location:ward", "Street"]
SINGLE_TOKEN_OK = {"Organization:group", "Brand", "Organization:big", "Project", "Location:province"}


def bucket(label, props):
    if label == "Location":
        return "Location:" + str(props.get("level"))
    if label == "Organization" and props.get("subtype") == "Group":
        return "Organization:group"
    if label == "Organization" and props.get("subtype") in ("Company", "Bank"):
        return "Organization:big"
    return label


class Gazetteer:
    """Accent-exact and accent-folded name -> {bucket: set(canonical names)} built from graph nodes."""

    def __init__(self, nodes):
        self.acc, self.fold, self.categories = {}, {}, []
        one_word = []  # one-word names of other kinds: kept only when a trusted kind has the same word
        pending = []   # (key, bucket, name, weak)
        for n in nodes:
            label, p = n["labels"][0], n["properties"]
            if label in ("Address",) or not p.get("name"):
                continue
            b = bucket(label, p)
            if label == "Category":
                self.categories.append((" " + fold(" ".join(toks(p["name"]))) + " ", p["name"]))
            names = [p["name"]] + list(p.get("aliases") or [])
            if label == "Category":  # "Cà phê & quán đồ uống (coffee shop...)" -> "cà phê", "quán đồ uống"
                names += [s for s in re.split(r"[&,;()/]| - ", p["name"]) if len(toks(s)) >= 2]
            if b == "Location:province":
                names += PROVINCE_ALIASES.get(p["name"], [])
            # reviewed nodes (kg-gen overlay, Wikidata-linked): their aliases are trusted, one-word ones ("FSoft") too
            curated = p.get("source") == "llm" or any(k.startswith(("wd_", "wikidata_")) for k in p)
            own = {" ".join(toks(p["name"]))}
            if curated or b in ("Organization:group", "Organization:big"):
                names = [v for nm in names for v in name_variants(nm, own)]
            else:  # any node: an alias glossed with the node's own name, 'Công ty CP Viễn thông FPT (FPT Telecom)'
                names = [(nm, False) for nm in names] + [
                    v for nm in names if (m := BRACKET.match(nm)) and " ".join(toks(m.group(2))) in own
                    for v in name_variants(nm, own)[1:]]
            for nm, weak in names:
                key = " ".join(toks(nm))
                if not key or key.replace(" ", "").isdigit() or key in LEX_A:
                    continue
                if " " not in key and (b not in SINGLE_TOKEN_OK or len(key) < 3) and not (curated and len(key) >= 3):
                    one_word.append((key, b, p["name"]))
                    continue
                pending.append((key, b, p["name"], weak))
        strong = {}
        for key, b, name, weak in pending:
            if not weak:
                strong.setdefault(key, set()).add(name)
        for key, b, name, weak in pending:  # a weak reading yields to a plain name of another node
            if not (weak and strong.get(key, set()) - {name}):
                self._add(key, b, name)
        for key, b, name in one_word:  # "Acecook" the brand is trusted, so "Acecook" the company is a reading too
            if len(key) >= 3 and any(x in SINGLE_TOKEN_OK for x in self.acc.get(key, ())):
                self._add(key, b, name)

    def _add(self, key, b, name):
        for d, k in ((self.acc, key), (self.fold, fold(key))):
            d.setdefault(k, {}).setdefault(b, set()).add(name)

    @classmethod
    def from_export(cls, path=NODES_PATH):
        return cls(json.load(open(path, encoding="utf-8")))


# ---------------------------------------------------------------- parsing
def tokenize_spans(question, gaz):
    tk = toks(question)
    fk = [fold(t) for t in tk]
    plain = tk == fk  # typed without diacritics: only then match the accent-folded lexicon / names ("cho" ≠ "chợ")
    spans, i = [], 0
    while i < len(tk):
        hit = None
        for n in range(min(MAXN, len(tk) - i), 0, -1):
            a, f = " ".join(tk[i:i + n]), " ".join(fk[i:i + n])
            lex = LEX_A.get(a) or (LEX_F.get(f) if plain else None)
            if lex:
                hit = dict(lex, start=i, end=i + n, text=a)
                break
            ent = gaz.acc.get(a) or (gaz.fold.get(f) if plain else None)  # "đó đã" must not match "đồ da"
            if ent and set(ent) == {"Category"} and any(
                    LEX_A.get(" ".join(tk[i:i + m])) for m in range(1, n)):  # "tổ chức sự kiện": verb + noun
                ent = None
            if ent:
                hit = {"kind": "ent", "cands": ent, "start": i, "end": i + n, "text": a}
                for m in range(1, n):  # "Cửa hàng Highlands Coffee": a type word + a known name beats the outlet name
                    head, head_f = " ".join(tk[i:i + m]), " ".join(fk[i:i + m])
                    rest_a, rest_f = " ".join(tk[i + m:i + n]), " ".join(fk[i + m:i + n])
                    noun = LEX_A.get(head) or (LEX_F.get(head_f) if plain else None) or {}
                    own_kind = any(b.split(":")[0] == noun.get("label") for b in ent)
                    if noun.get("kind") == "noun" and (noun["hint"] or not own_kind) \
                            and (gaz.acc.get(rest_a) or (gaz.fold.get(rest_f) if plain else None)):
                        hit = dict(noun, start=i, end=i + m, text=head)
                        break
                break
        if hit is None:
            t = tk[i]
            num = int(t) if t.isdigit() else NUMBER_WORDS.get(t) or (NUMBER_WORDS_F.get(t) if plain else None)
            hit = {"kind": "num", "value": num} if num else {"kind": "word"}
            hit.update(start=i, end=i + 1, text=t)
        spans.append(hit)
        i = hit["end"]
    return spans


def resolve_anchor(span, prefer=None, level=None):
    """All label readings of a name, best first (cue word, then priority); one per label."""
    cands = span["cands"]
    order = ENTITY_PRIORITY
    if prefer:
        order = [b for b in ENTITY_PRIORITY if b.split(":")[0] == prefer and (not level or b.endswith(level))]
    alts = []
    for b in order:
        label, _, lvl = b.partition(":")
        if b in cands and label not in [x["label"] for x in alts]:
            alts.append({"label": label, "level": lvl if label == "Location" else None, "names": sorted(cands[b])})
    alts = alts or resolve_anchor(span)["alts"]
    return dict(alts[0], alts=alts)


def pick_reading(anchor, other_label, hint):
    """Choose the label reading the relation fits: a valid hinted edge first, then the shortest schema path."""
    def score(i_alt):  # the verb's first sense wins: "nắm cổ phần" = OWNS (Organization) before BRAND_OF (Brand)
        i, alt = i_alt
        direct = next((k for k, h in enumerate(hint or []) if _valid([h], other_label, alt["label"])), 99)
        path = find_path(other_label, alt["label"], None)[0]
        return direct, len(path) if path else 99, i
    best = min(enumerate(anchor["alts"]), key=score)[1]
    return dict(best, alts=anchor["alts"])


def prepare(question, gaz):
    """Spans shared by both parsers: names, category phrases, cue words, predicate nouns, target."""
    spans = tokenize_spans(question, gaz)
    orig = words(question)
    for s in spans:
        s["orig"] = " ".join(orig[s["start"]:s["end"]])
    # "ngành logistics": free words after a category noun select every category whose name contains them
    for k, s in enumerate(spans):
        if s["kind"] == "noun" and s["label"] == "Category":
            j = k + 1
            while j < len(spans) and spans[j]["kind"] == "word":
                j += 1
            phrase = " " + " ".join(fold(w["text"]) for w in spans[k + 1:j]) + " "
            names = {nm for key, nm in gaz.categories if phrase in key} if j > k + 1 else set()
            if names:
                spans[k + 1:j] = [{"kind": "ent", "cands": {"Category": names}, "start": spans[k + 1]["start"],
                                   "end": spans[j - 1]["end"], "text": phrase.strip(),
                                   "orig": " ".join(w["orig"] for w in spans[k + 1:j])}]
    # nouns/cues right before a name only say what the name is: "tỉnh Phú Thọ", "thương hiệu Vincom"
    for k, s in enumerate(spans[:-1]):
        nxt = spans[k + 1]
        if nxt["kind"] == "ent":
            if s["kind"] == "noun" and any(b.split(":")[0] == s["label"] for b in nxt["cands"]) and not s["hint"]:
                nxt["prefer"], nxt["level"] = s["label"], s["level"]
                s["kind"] = "absorbed"
            elif s["kind"] == "cue":
                nxt.setdefault("prefer", s["label"])
    for s in spans:
        if s["kind"] == "ent":
            s.update(anchor=resolve_anchor(s, s.get("prefer"), s.get("level")))
    return spans


def find_target(spans):
    """Noun before "nào/gì" > "ai" > noun after "bao nhiêu/những" > "ở đâu" > first noun."""
    sig = [s for s in spans if s["kind"] not in ("word", "absorbed")]

    def after(s):
        k = sig.index(s)
        return sig[k + 1] if k + 1 < len(sig) else {"kind": None}

    for s in reversed(sig):  # several "nào" ("… tập đoàn nào, … dự án nào, … sự kiện gì"): the last one is asked
        if s["kind"] == "noun" and after(s)["kind"] in ("which", "what"):
            return s
    for kind, label in (("who", "Person"),):
        w = next((s for s in sig if s["kind"] == kind), None)
        if w:
            return dict(w, kind="noun", label=label, subtype=None, hint=None, level=None, synthetic=True)
    t = next((after(s) for s in sig if s["kind"] in ("count", "list") and after(s)["kind"] == "noun"), None)
    if t:
        return t
    w = next((s for s in sig if s["kind"] == "where"), None)
    if w:
        return dict(w, kind="noun", label="Location", subtype=None, hint=None, level=None, synthetic=True)
    nouns = [s for s in sig if s["kind"] == "noun"]
    if nouns and not (any(s["kind"] == "ent" for s in sig) and any(s["kind"] == "what" for s in sig)):
        return nouns[0]
    return None


def node_of(s):
    if s["kind"] == "ent":
        a = s["anchor"]
        return {"kind": "ent", "label": a["label"], "level": a["level"], "names": a["names"], "alts": a["alts"],
                "pos": s["start"], "subtype": None, "hint": None}
    return {"kind": "noun", "label": s["label"], "subtype": s["subtype"], "level": s["level"], "hint": s["hint"],
            "pos": s["start"]}


def parse(question, gaz):
    spans = prepare(question, gaz)
    sig = [s for s in spans if s["kind"] not in ("word", "absorbed")]
    limit = DEFAULT_LIMIT
    for k, s in enumerate(sig[:-1]):
        if s["kind"] == "top" and sig[k + 1]["kind"] == "num":
            limit = sig[k + 1]["value"]
    base = {"limit": limit, "spans": spans}
    kinds = {s["kind"] for s in sig}
    base["recursive"] = ((2, 5) if "indirect" in kinds and "direct" not in kinds else (1, 5)) \
        if kinds & {"indirect", "allLevels"} else None
    anchors = [s for s in sig if s["kind"] == "ent"]
    if "path" in kinds and len(anchors) >= 2:
        return dict(base, intent="path", anchors=[a["anchor"] for a in anchors[:2]])
    target = find_target(spans)
    if not target:
        if anchors:
            return dict(base, intent="info", anchors=[anchors[0]["anchor"]])
        return dict(base, intent="unknown")
    # "X là công ty con của ...": a hinted noun of the target's own kind is a relation word, not a node
    for k, s in enumerate(spans):
        if s is not target and s["kind"] == "noun" and s["hint"] and s["label"] == target["label"]:
            before = spans[k - 1]["text"] if k else ""
            after = spans[k + 1]["text"] if k + 1 < len(spans) else ""
            # "Những ai đồng sáng lập FPT": right after "ai" the noun is what the person did
            if before in ("là", "làm") or (before == "ai" and target.get("synthetic")) or \
                    (after == "của" and any(x["text"] == "là" for x in spans[k:])):
                s.update(kind="rel", from_noun=True)
    nodes, links = build_tree(spans, target, "sup" in kinds)
    return dict(base, intent="count" if "count" in kinds else "list", target=target, nodes=nodes, links=links)


def build_tree(spans, target, superlative):
    """Attach every noun / name to the node it modifies, reading left to right.

    Vietnamese noun phrases are head-first, so a new node modifies the node just before it, with three
    exceptions: after a name (a leaf) it modifies what the name hangs on; a relative / passive clause
    ("do X phát triển", "mà X làm chủ tịch") is closed by its trailing verb, after which the next node
    modifies the clause's head; after "và / nhưng" it starts a sibling of the earlier node of the same kind
    (or a new branch of the target). A node the schema cannot reach directly climbs to an ancestor that can
    ("cửa hàng của thương hiệu X tại Đà Nẵng": a brand has no location, its outlets do).
    """
    nodes, links, parent = [], [], {}   # parent: node id -> (parent id, link) as attached while reading
    frames = []                         # open clauses: {"head", "link", "gap"}
    gap = _new_gap()
    carry = []                          # relation words not consumed yet (no node to attach to)
    seq = [s for s in spans if s["kind"] != "absorbed"]
    t_id = None
    last = None                         # last mentioned node: {"id", "ref", "ap"}

    def common(n):
        return n["kind"] == "noun"

    def climb(ap, node):
        labels = [x["label"] for x in node.get("alts") or [node]]  # a name may be read as any of its labels
        a = ap
        while a is not None and not any(_direct(nodes[a]["label"], lb) for lb in labels):
            a = parent.get(a, (None,))[0]
        return ap if a is None else a

    for k, s in enumerate(seq):
        kind = s["kind"]
        if s["start"] == target["start"]:
            kind = "node"
        if kind == "passive":
            if not gap["marker"] and nodes:
                frames.append({"head": len(nodes) - 1, "link": None, "gap": gap["n"]})
            gap["marker"] = True
        elif kind == "rel":
            open_here = next((f for f in frames if f["gap"] == gap["n"]), None)
            closable = next((f for f in reversed(frames) if f["link"] is not None and f["gap"] != gap["n"]), None)
            if open_here:  # "được tổ chức tại …": verb right after the marker = this link's relation
                gap["hints"].append(s)
                frames.remove(open_here)
            elif closable and frames[-1] is closable:  # "… do X phát triển": verb closes the clause
                closable["link"]["hints"].insert(0, s)
                frames.pop()
                gap["popped"] = closable["head"]
            else:
                gap["hints"].append(s)
        elif kind in ("neg", "most", "conj"):
            gap[kind] = s.get("dir", True)
        elif kind == "cmp" and k + 1 < len(seq) and seq[k + 1]["kind"] == "num":
            gap["cmp"] = (s["op"], seq[k + 1]["value"])
        elif kind in ("which", "what"):
            gap["wh"] = True
            if nodes and nodes[-1]["kind"] == "noun":
                nodes[-1]["wh"] = True
        elif kind == "list" and gap["wh"] and not gap["hints"]:
            gap["newseg"] = True  # "… tập đoàn nào, các công ty con của …": a new noun phrase starts
        elif kind == "word" and s["text"] == "của":
            gap["gen"] = True
        elif kind in ("noun", "ent", "node"):
            if kind == "node":
                node = dict(node_of(dict(target, kind="noun")), pos=s["start"])
                t_id = len(nodes)
            else:
                node = node_of(s)
            nxt = seq[k + 1]["text"] if k + 1 < len(seq) else ""
            ref = None
            if node["kind"] == "noun" and nxt in COREF:  # "tập đoàn đó" = the earlier tập đoàn
                ref = next((i for i in range(len(nodes) - 1, -1, -1) if nodes[i]["kind"] == "noun" and
                            (nodes[i]["label"], nodes[i]["subtype"]) == (node["label"], node["subtype"])), None)
            prev = last["id"] if last else None
            # choose the attachment point
            ap = None
            if prev is None or gap["newseg"]:
                ap = None
            elif gap["conj"]:
                same = next((i for i in range(prev, -1, -1) if nodes[i]["label"] == node["label"]), None)
                if ref is not None:
                    ap = None
                elif same is not None and same in parent:
                    ap = parent[same][0]
                    node["split"] = True  # "ở cả Hà Nội và TP.HCM": its own copy of the path above
                else:
                    ap = t_id if t_id is not None else prev
            elif gap["popped"] is not None:
                ap = gap["popped"]
                up = parent.get(ap)
                if up and up[1]["gen"] and up[1]["child"] == ap:  # "công ty con của [tập đoàn do X lập]"
                    ap = up[0]
            elif last["ref"]:  # "của tập đoàn đó" acts like a name; "và các dự án đó …" re-opens the referent
                ap = last["ap"] if last["ap"] is not None else prev
            elif common(nodes[prev]) or gap["gen"]:  # "Hảo Hảo của Acecook": a name takes a possessor too
                ap = prev
            else:
                ap = parent[prev][0] if prev in parent else prev
            if ref is not None:
                node_id = ref
                nodes[ref]["coref_seen"] = True
            else:
                node_id = len(nodes)
                node["id"] = node_id
                nodes.append(node)
            if ap is not None and ap != node_id:
                ap = climb(ap, node)
                link = {"a": ap, "b": node_id, "child": node_id, "hints": carry + gap["hints"],
                        "marker": gap["marker"], "gen": (gap["gen"] and not gap["hints"]) or
                        any(h["text"] in ("thuộc", "trực thuộc") for h in gap["hints"]),  # "X thuộc Y" = "X của Y"
                        "neg": gap["neg"], "cmp": gap["cmp"], "most": gap["most"] if superlative else None,
                        "split": node.get("split") and node_id != ref}
                carry = []
                links.append(link)
                if node_id not in parent:
                    parent[node_id] = (ap, link)
                f = next((f for f in frames if f["gap"] == gap["n"] and f["link"] is None), None)
                if f:
                    f["link"] = link
            else:
                carry += gap["hints"]
                frames = [f for f in frames if f["gap"] != gap["n"]]
            last = {"id": node_id, "ref": ref is not None, "ap": ap if ap != node_id else None}
            gap = _new_gap(gap["n"] + 1)
    if t_id is None:  # synthetic target ("ai", "ở đâu") with no position in the walk
        t_id = len(nodes)
        nodes.append(dict(node_of(dict(target, kind="noun")), pos=target["start"], id=t_id))
    for n in nodes:
        n["is_target"] = n["id"] == t_id
    return nodes, links


def _new_gap(n=0):
    return {"n": n, "hints": [], "marker": False, "popped": None, "neg": False, "cmp": None, "most": None,
            "conj": False, "wh": False, "newseg": False, "gen": False}


COREF = {"đó", "này", "ấy"}


def _direct(a, b):
    return any((f == a and t == b) or (f == b and t == a) for _, f, t in EDGES)


def root_tree(parsed):
    """Orient the attachment links away from the target; unattached nodes hang on the target."""
    nodes, links = parsed["nodes"], parsed["links"]
    t_id = next(n["id"] for n in nodes if n["is_target"])
    adj = {n["id"]: [] for n in nodes}
    for ln in links:
        adj[ln["a"]].append((ln["b"], ln))
        adj[ln["b"]].append((ln["a"], ln))
    children, seen, q = {i: [] for i in adj}, {t_id}, deque([t_id])
    while q:
        x = q.popleft()
        for y, ln in adj[x]:
            if y not in seen:
                seen.add(y)
                children[x].append((y, ln))
                q.append(y)
    for n in nodes:
        if n["id"] not in seen and n["kind"] == "ent":
            ln = {"a": t_id, "b": n["id"], "child": n["id"], "hints": [], "marker": False, "gen": False,
                  "neg": False, "cmp": None, "most": None, "split": False}
            children[t_id].append((n["id"], ln))
    # "ở cả Hà Nội và TP.HCM": a split node gets its own copy of the path from the target
    par = {y: (x, ln) for x in children for y, ln in children[x]}
    for x in list(children):
        for y, ln in list(children[x]):
            if not ln.get("split") or x == t_id:
                continue
            chain = [x]
            while par[chain[-1]][0] != t_id:
                chain.append(par[chain[-1]][0])
            new = {}
            for c in chain:
                new[c] = len(nodes)
                nodes.append(dict(nodes[c], id=new[c], is_target=False, wh=False))

            def remap(link):
                return dict(link, a=new.get(link["a"], link["a"]), b=new.get(link["b"], link["b"]),
                            child=new.get(link["child"], link["child"]))
            children[new[x]] = [(y, remap(ln))]
            for lower, upper in zip(chain, chain[1:]):
                children[new[upper]] = [(new[lower], remap(par[lower][1]))]
            children[x].remove((y, ln))
            children[t_id].append((new[chain[-1]], remap(par[chain[-1]][1])))
    return t_id, children


# ---------------------------------------------------------------- compiling
class Compiled:
    def __init__(self):
        self.params, self.n, self.flips = {}, 0, []

    def param(self, prefix, value):
        name = f"{prefix}{self.n}"
        self.n += 1
        self.params[name] = value
        return "$" + name


def node_filter(var, sub=None, level=None, names=None, cc=None):
    conds = []
    if names:
        conds.append(f"{var}.name IN {cc.param('name', names)}")
    if sub:
        conds.append(f"{var}.subtype = {cc.param('subtype', sub)}")
    if level:
        conds.append(f"{var}.level = {cc.param('level', level)}")
    return conds


def _var(n):
    return "t" if n["is_target"] else (f"a{n['id']}" if n["kind"] == "ent" else f"v{n['id']}")


def edge_hint(ln, x, y):
    """Relation for the hop x -> y and whether x is its subject: verb on the link, else a relational noun."""
    for h in ln["hints"]:
        if _valid(h["hint"], x["label"], y["label"]):
            if h.get("from_noun"):  # "X là công ty con của Y" / "công ty mẹ của Y là X": the noun describes X
                holder = ln["a"] if h["start"] > _pos(x, y, ln["a"]) else ln["b"]
                return h["hint"], holder == x["id"], h.get("role")
            first = ln["a"] if not ln["marker"] else ln["b"]  # active: earlier node acts; after do/bởi/mà: later
            return h["hint"], first == x["id"], h.get("role")
    if y["kind"] == "noun" and _valid(y["hint"], x["label"], y["label"]):
        return y["hint"], False, None   # "cửa hàng" BRANCH_OF: the noun is the subject of its own relation
    if x["kind"] == "noun" and _valid(x["hint"], x["label"], y["label"]):
        return x["hint"], True, None
    return None, True, None


def role_filter(piece, role, cc):
    """"tổng giám đốc của X": name the HOLDS_POSITION edge and keep only roles containing the title."""
    if not role or "[:HOLDS_POSITION" not in piece:
        return piece, []
    must, must_not = role
    rv = f"r{cc.n}"
    cc.n += 1
    conds = [f"any(w IN {cc.param('role', [must] + ROLE_ALSO.get(must, []))} WHERE toLower({rv}.role) CONTAINS w)"]
    if must_not:
        conds.append(f"NOT toLower({rv}.role) CONTAINS {cc.param('notrole', must_not)}")
    return piece.replace("[:HOLDS_POSITION", f"[{rv}:HOLDS_POSITION", 1), conds


def _pos(x, y, i):
    return x["pos"] if x["id"] == i else y["pos"]


def compile_edge(parsed, children, x, y_id, ln, cc):
    """Hop x -> y plus y's subtree: (pieces, conds, most); a negated / counted y comes back as one condition."""
    y = parsed["nodes"][y_id]
    hint, xs, role = edge_hint(ln, x, y)
    if y["kind"] == "ent" and not y.get("resolved"):
        y.update(pick_reading(y, x["label"], hint or next((h["hint"] for h in ln["hints"]), None)))
        y["resolved"] = True
        hint, xs, role = edge_hint(ln, x, y)
    yv = _var(y)
    labels, hh = find_path(x["label"], y["label"], hint)
    if labels is None:
        raise ValueError(f"Lược đồ không có đường nối {x['label']} – {y['label']}.")
    piece, rconds = role_filter(f"({_var(x)})" + render_path(labels, f"({yv}:{y['label']})", hint, hh, xs,
                                                             parsed.get("recursive"), cc), role, cc)
    pieces = [piece]
    conds = rconds + node_filter(yv, sub=y.get("subtype") if y["kind"] == "noun" else None, level=y["level"],
                                 names=y.get("names") if y["kind"] == "ent" else None, cc=cc)
    most = (yv, ln["most"]) if ln["most"] else None
    for z_id, ln2 in children.get(y_id, []):
        p, c, m = compile_edge(parsed, children, y, z_id, ln2, cc)
        pieces += p or []
        conds += c
        most = most or m
    body = f"MATCH {', '.join(_merge(pieces))}" + (f" WHERE {' AND '.join(conds)}" if conds else "")
    if ln["neg"]:
        return None, [f"NOT EXISTS {{ {body} }}"], None
    if ln["cmp"]:
        op, n = ln["cmp"]
        return None, [f"size(COLLECT {{ {body} RETURN DISTINCT {yv} }}) {op} {cc.param('n', n)}"], None
    return pieces, conds, most


def _merge(pieces):
    """'(a)-..->(b:L)', '(b)-..->(c:M)' -> '(a)-..->(b:L)-..->(c:M)': linear chains read as one path."""
    out = []
    for p in pieces:
        m = re.match(r"^\((\w+)\)", p)
        if out and m and re.search(r"\(" + m.group(1) + r":[\w|]+\)$", out[-1]):
            out[-1] += p[m.end():]
        else:
            out.append(p)
    return out


def compile_query(parsed):
    cc = Compiled()
    intent = parsed["intent"]
    if intent == "unknown":
        raise ValueError("Không nhận ra thực thể hay loại đối tượng nào trong câu hỏi.")
    cc.params["limit"] = parsed["limit"]
    if intent == "info":
        a = parsed["anchors"][0]
        where = " AND ".join(node_filter("n", level=a["level"], names=a["names"], cc=cc))
        q = (f"MATCH (n:{a['label']}) WHERE {where}\nOPTIONAL MATCH (n)-[r]-(m)\n"
             f"RETURN n.name AS ten, type(r) AS quan_he, "
             f"CASE WHEN startNode(r) = n THEN '->' ELSE '<-' END AS chieu, "
             f"labels(m)[0] AS nhan, m.name AS doi_tuong, r.role AS vai_tro\nLIMIT $limit")
        g = f"MATCH (n:{a['label']}) WHERE {where}\nOPTIONAL MATCH p = (n)-[r]-(m)\nRETURN n, p\nLIMIT $limit"
        return {"cypher": q, "params": cc.params, "graph_cypher": g}
    if intent == "path":
        a, b = parsed["anchors"]
        names = lambda x: sorted({n for alt in x["alts"] for n in alt["names"]})  # noqa: E731
        labels = lambda x: "|".join(alt["label"] for alt in x["alts"])  # noqa: E731
        where = " AND ".join(node_filter("a", names=names(a), cc=cc) + node_filter("b", names=names(b), cc=cc))
        head = (f"MATCH (a:{labels(a)}), (b:{labels(b)}) WHERE {where}\n"
                f"MATCH p = SHORTEST 1 (a)-[:{'|'.join(PATH_RELS)}]-{{1,8}}(b)\n")
        return {"cypher": head + "RETURN [x IN nodes(p) | x.name] AS chuoi_thuc_the, "
                                 "[r IN relationships(p) | type(r)] AS chuoi_quan_he\n"
                                 "ORDER BY size(chuoi_quan_he)\nLIMIT $limit",  # several anchor pairs: shortest first
                "params": cc.params, "graph_cypher": head + "RETURN p\nORDER BY length(p)\nLIMIT $limit"}

    t_id, children = root_tree(parsed)
    t = parsed["nodes"][t_id]
    tl = t["label"]
    where = node_filter("t", sub=t["subtype"], level=t["level"], cc=cc)
    if tl == "Location" and t["level"] == "province":
        where.append("t.era <> 'pre2025'")  # 34 provinces after the 2025 merger; old ones roll up via MERGED_INTO
    matches, order = [], None
    for y_id, ln in children[t_id]:  # one block per branch of the target
        pieces, conds, most = compile_edge(parsed, children, t, y_id, ln, cc)
        if pieces is None:  # negated / counted branch
            where += conds
            continue
        body = ", ".join(_merge(pieces)) + (f" WHERE {' AND '.join(conds)}" if conds else "")
        if most and order is None:
            order = (f"size(COLLECT {{ MATCH {body} RETURN DISTINCT {most[0]} }})", most[1], pieces, conds)
        elif any(parsed["nodes"][i]["kind"] == "ent" or parsed["nodes"][i].get("wh")
                 for i in _subtree(children, y_id)):
            matches.append((_merge(pieces), conds))  # named branches stay MATCHes: their paths feed the graph view
        else:
            where.append(f"EXISTS {{ MATCH {body} }}")
    head = f"MATCH (t:{tl})" + (f"\nWHERE {' AND '.join(where)}" if where else "")
    body = "".join(f"\nMATCH {', '.join(p)}" + (f"\nWHERE {' AND '.join(w)}" if w else "") for p, w in matches)
    shows = [n for n in parsed["nodes"] if n.get("wh") and not n["is_target"] and
             any(re.search(r"\(" + _var(n) + r"[:)]", ", ".join(p)) for p, _ in matches)]
    extra = "".join(f", collect(DISTINCT {_var(n)}.name)[..20] AS {n['label'].lower()}_{n['id']}" for n in shows)
    q = head + body
    if intent == "count":
        q += "\nRETURN count(DISTINCT t) AS so_luong"
    elif order:
        q += (f"\nWITH DISTINCT t\nWITH t, {order[0]} AS so_luong\nORDER BY so_luong {order[1]}\n"
              f"RETURN t.name AS ten, t.id AS id, so_luong\nLIMIT $limit")
    elif extra:
        q += f"\nRETURN t.name AS ten, t.id AS id{extra}\nLIMIT $limit"
    elif tl == "Location":
        q += "\nRETURN DISTINCT t.name AS ten, t.level AS cap, t.id AS id\nLIMIT $limit"
    else:
        q += "\nRETURN DISTINCT t.name AS ten, t.id AS id\nLIMIT $limit"
    # graph view: for listed answers redraw only their ids (cheap); for counts, a sample of the matched paths
    named = [f"p{i}_{j} = {pc}" for i, (p, _) in enumerate(matches) for j, pc in enumerate(p)]
    gwhere = "".join(f"\nMATCH {', '.join(f'p{i}_{j} = {pc}' for j, pc in enumerate(p))}" +
                     (f"\nWHERE {' AND '.join(w)}" if w else "") for i, (p, w) in enumerate(matches))
    pvars = ", ".join(v.split(" = ")[0] for v in named)
    ret = f"\nRETURN t{', ' + pvars if pvars else ''}"
    g = head + gwhere + ret + "\nLIMIT 150"
    if order:
        op = _merge(order[2])
        ow = f" WHERE {' AND '.join(order[3])}" if order[3] else ""
        gi = (f"MATCH (t:{tl}) WHERE t.id IN $ids\nOPTIONAL MATCH " + ", ".join(f"q{j} = {pc}" for j, pc in
                                                                            enumerate(op)) + ow +
              "\nRETURN t, " + ", ".join(f"collect(q{j})[..20] AS qs{j}" for j in range(len(op))))
    else:
        gi = f"MATCH (t:{tl}) WHERE t.id IN $ids" + gwhere + ret + "\nLIMIT 300"
    if intent == "count":
        cc.params.pop("limit")
    out = {"cypher": q, "params": cc.params, "graph_cypher": g}
    if intent != "count":
        out["graph_ids_cypher"] = gi
    if cc.flips:  # same-label hops whose direction came from word order: a flipped copy for the 0-row retry
        for key in [k for k in ("cypher", "graph_cypher", "graph_ids_cypher") if k in out]:
            alt = out[key]
            for h in set(cc.flips):
                alt = alt.replace(h, flip(h))
            out[key + "_alt"] = alt
    return out


def _subtree(children, x):
    out = [x]
    for y, _ in children.get(x, []):
        out += _subtree(children, y)
    return out


def _valid(hint, a, b):
    fwd, bwd = rels_between(a, b)
    return any(r in fwd or r in bwd for r, _ in hint or [])


def flip(h):
    left, body, right, q = re.match(r"^(<?)-\[(.*)\]-(>?)(\{\d+,\d+\})?$", h).groups()
    return ("<" if right else "") + f"-[{body}]-" + (">" if left else "") + (q or "")


WRITE_RE = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV|FOREACH)\b|\bCALL\s+(apoc|dbms|db)\.",
                      re.I)


def validate(cypher):
    """Allowlist gate: every label / relationship type must come from the ontology; no write clauses."""
    assert not WRITE_RE.search(cypher), "write clause in generated query"
    for labs in re.findall(r"\(\w*:([\w|]+)", cypher):
        for lab in labs.split("|"):
            assert lab in LABELS, f"unknown label {lab}"
    for types in re.findall(r"\[\w*:([\w|]+)", cypher):
        for typ in types.split("|"):
            assert typ in REL_TYPES, f"unknown relationship {typ}"
    return cypher


def text2cypher(question, gaz):
    parsed = parse(question, gaz)
    out = compile_query(parsed)
    for key in [k for k in out if "cypher" in k]:
        if key in out:
            validate(out[key])
    return {"question": question, "intent": parsed["intent"], **out}


_DRIVERS = {}


def _session(uri, user, password):
    from neo4j import GraphDatabase, READ_ACCESS
    if uri not in _DRIVERS:  # ontology types with no edges yet (MEMBER_OF, RELATED_TO) only raise warnings
        _DRIVERS[uri] = GraphDatabase.driver(uri, auth=(user, password), notifications_min_severity="OFF")
    return _DRIVERS[uri].session(default_access_mode=READ_ACCESS)


def run(cypher, params, uri, user, password):
    with _session(uri, user, password) as session:
        return session.execute_read(lambda tx: [r.data() for r in tx.run(cypher, params)])


def answer(res, uri, user, password):
    """Run read-only; if 0 rows and a same-label direction was guessed, retry once with it flipped."""
    rows = run(res["cypher"], res["params"], uri, user, password)
    empty = not rows or (len(rows) == 1 and rows[0].get("so_luong") == 0)
    if empty and res.get("cypher_alt"):
        alt = run(res["cypher_alt"], res["params"], uri, user, password)
        if alt and not (len(alt) == 1 and alt[0].get("so_luong") == 0):
            res["cypher"], res["retried"], rows = res["cypher_alt"], True, alt
            res["graph_cypher"] = res["graph_cypher_alt"]
            res["graph_ids_cypher"] = res.get("graph_ids_cypher_alt", res.get("graph_ids_cypher"))
    res["ids"] = [r["id"] for r in rows if r.get("id")]
    return rows


def graph(res, uri, user, password):
    """Nodes/edges of the answer subgraph for the UI."""
    from neo4j.graph import Node, Path, Relationship
    nodes, edges = {}, {}

    def add(v):
        if isinstance(v, Node):
            nodes[v.element_id] = {"id": v.element_id, "label": next(iter(v.labels), ""),
                                   "name": v.get("name", ""), "target": False}
        elif isinstance(v, Relationship):
            add(v.start_node), add(v.end_node)
            edges[v.element_id] = {"from": v.start_node.element_id, "to": v.end_node.element_id, "type": v.type}
        elif isinstance(v, Path):
            for n in v.nodes:
                add(n)
            for r in v.relationships:
                add(r)
        elif isinstance(v, list):
            for x in v:
                add(x)

    with _session(uri, user, password) as session:
        def work(tx):
            if res.get("graph_ids_cypher") and res.get("ids"):
                cursor = tx.run(res["graph_ids_cypher"], {**res["params"], "ids": res["ids"]})
            else:
                cursor = tx.run(res["graph_cypher"], res["params"])
            for rec in cursor:
                for key, v in rec.items():
                    add(v)
                    if key in ("t", "n") and isinstance(v, Node):
                        nodes[v.element_id]["target"] = True
        session.execute_read(work)
    return {"nodes": list(nodes.values()), "edges": list(edges.values())}


def main():
    ap = argparse.ArgumentParser(description="Vietnamese question -> Cypher (no LLM).")
    ap.add_argument("question", nargs="?", help="omit for interactive mode (one question per line)")
    ap.add_argument("--run", action="store_true", help="execute read-only on Neo4j")
    ap.add_argument("--uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7689"))
    ap.add_argument("--user", default=os.getenv("NEO4J_USER", "neo4j"))
    ap.add_argument("--password", default=os.getenv("NEO4J_PASSWORD", "kgpassword"))
    ap.add_argument("--nodes", default=NODES_PATH)
    ap.add_argument("--refresh-schema", action="store_true",
                    help=f"rewrite {SCHEMA_PATH} from the (label, type, label) triples in Neo4j, then exit")
    args = ap.parse_args()
    if args.refresh_schema:
        rows = run("MATCH (a)-[r]->(b) RETURN labels(a)[0] AS f, type(r) AS r, labels(b)[0] AS t, count(*) AS n "
                   "ORDER BY r, f, t", {}, args.uri, args.user, args.password)
        json.dump([[x["r"], x["f"], x["t"], x["n"]] for x in rows], open(SCHEMA_PATH, "w", encoding="utf-8"))
        print(f"{len(rows)} triples -> {SCHEMA_PATH}")
        return
    gaz = Gazetteer.from_export(args.nodes)
    questions = [args.question] if args.question else (line.strip() for line in sys.stdin)
    for q in questions:
        if not q:
            continue
        try:
            res = text2cypher(q, gaz)
        except (ValueError, AssertionError) as e:
            print(json.dumps({"question": q, "error": str(e)}, ensure_ascii=False))
            continue
        print(f"-- {q}\n{res['cypher']}\n-- params: {json.dumps(res['params'], ensure_ascii=False)}")
        if args.run:
            rows = answer(res, args.uri, args.user, args.password)
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        print()


if __name__ == "__main__":
    main()
