"""Unified Knowledge Graph Ingestion & Enrichment Pipeline (Ontology v1.0).

Supports:
1. Full build from branch_E.jsonl + POI/Company matched CSV + VN Admin Gazetteer + Verified Seed.
2. Rule-based NLP extraction on entity descriptions & legal offices + Optional Controlled LLM (`--enable-llm`).
3. Incremental upsert & deduplication (`--incremental-jsonl <delta.jsonl> --existing-export <dir>`).
4. Strict Ontology Validation (domain/range, provenance, cardinality, DAG acyclicity) and JSON export.
"""
import argparse
import csv
import hashlib
import html
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from entity_cleaner import CRAFT_VILLAGE, ORG_PREFIX, TOURIST_NAME, VILLAGE, clean as clean_record  # noqa: E402
from desc_extractor import extract_from_description, extract_geo_from_description, extract_lawyer_person  # noqa: E402
from llm_extractor import ControlledLLMExtractor  # noqa: E402
from ner_gazetteer import (
    ascii_fold,
    CITY_PROVINCES,
    AdminGazetteer,
    BrandDict,
    brand_key,
    gkey,
    key,
    nfc,
    province_of,
    slug,
    split_admin,
    strip_paren,
    unit_name,
)
from ner_rules import (  # noqa: E402
    INNER_PAREN,
    SPLIT,
    STYLE_BEFORE,
    TRAIL_PAREN,
    Parser,
    street_key,
    suffix_district,
    suffix_province,
)
from ontology_validator import OntologyValidator  # noqa: E402
from street_evidence import StreetEvidence
from poi_company_enricher import PoiCompanyEnricher, load_portal_metadata  # noqa: E402
from vn_admin import VnAdmin  # noqa: E402

PRODUCTION_PREFIX = re.compile(r"(?i)^vùng\s+((trồng|nguyên liệu|chuyên canh|sản xuất|nuôi)\s+)?")
GEO_LABELS = ("Organization", "Facility", "Project", "Event", "Product", "ProductionArea")
STAMP = re.compile(r"(?i)^(bộ\s+)?tem\s")
STOP_BRAND_PAREN = {"tvc", "mv", "pg", "quảng cáo", "tvc quảng cáo"}

EVENT_NAME = re.compile(r"^(lễ hội|festival|ngày hội|hội chợ|triển lãm|hội nghị|cuộc thi|giải\b|chương trình)", re.I)
FAC_L1 = {
    "Năng lượng & khai khoáng",
    "Khu công nghiệp & khu chế xuất",
    "Diêm nghiệp & muối biển",
    "Nghề biển & kinh tế biển",
    "Viễn thông & hạ tầng kết nối",
    "Đóng tàu & công nghiệp hàng hải",
}
FAC_NAME = re.compile(
    r"^(nhà máy|cảng|chợ|trạm|đồng muối|khu công nghiệp|mỏ|đài|tuyến|bãi|điện (gió|mặt trời)|trung tâm hội chợ)", re.I
)
# Name heads that settle the type on their own; used to learn which taxonomy branches hold events.
EVENT_WORD = re.compile(r"(?i)^(lễ|festival|ngày hội|hội chợ|triển lãm|hội nghị|hội thảo|diễn đàn|đại hội|hội thao|hội diễn|"
                        r"liên hoan|cuộc thi|giải\b|chương trình|vô địch|vụ\b|trận\b|chiến dịch|ngập|lũ\b|bão\b|động đất|sạt lở)")
ORG_WORD = re.compile(r"(?i)^(công ty|tập đoàn|tổng công ty|htx|hợp tác xã|ngân hàng|bảo hiểm|quỹ|trường|bệnh viện|văn phòng|hội\b|"
                      r"hiệp hội|liên đoàn|câu lạc bộ|clb|ubnd|hđnd|công an|sở|bộ\b|cục|viện|trung tâm|báo|đài|tạp chí|nhà|trạm|"
                      r"thư viện|công viên|sân|bể bơi)")
ORG_NAME = re.compile(
    r"^(công ty|tập đoàn|tổng công ty|htx|hợp tác xã|ngân hàng|bảo hiểm|quỹ|trường|bệnh viện|văn phòng)", re.I
)
SUBTYPES = [
    (re.compile(r"^(tập đoàn|tổng công ty)", re.I), "Group"),
    (re.compile(r"^công ty|\bcông ty\b", re.I), "Company"),
    (re.compile(r"^(htx|hợp tác xã)", re.I), "Cooperative"),
    (re.compile(r"ngân hàng|quỹ tín dụng", re.I), "Bank"),
    (re.compile(r"bệnh viện", re.I), "Hospital"),
    (re.compile(r"phòng khám|nha khoa", re.I), "Clinic"),
    (re.compile(r"^trường|mầm non|trung tâm (ngoại ngữ|tin học|giáo dục)", re.I), "School"),
    (re.compile(r"bưu (điện|cục)|bđvhx", re.I), "PostOffice"),
    (re.compile(r"văn phòng (luật|công chứng)|công chứng", re.I), "LegalOffice"),
    (re.compile(r"khách sạn|resort|homestay|nhà nghỉ|hostel", re.I), "Lodging"),
    (re.compile(r"cà phê|coffee|trà sữa|tea|nhà hàng|quán|bar\b|lẩu|bún|phở|cơm|bánh", re.I), "FnB"),
]
PROJECT_RE = re.compile(
    r"^(vincom|vinhomes|aeon\s*mall|lotte\s*(mall|center|mart)|crescent\s*mall|diamond\s*plaza|takashimaya|"
    r"gigamall|sunrise city|royal city|times city|ocean park|smart city|landmark\s*\d*|grand world|"
    r"saigon centre|pearl plaza|parkson|bitexco|keangnam|aeon|go!|big c|central premium|estella|"
    r"the manor|thiso mall|sc vivocity|nowzone|paragon|ecopark|phú mỹ hưng|ciputra|gamuda|celadon\s*city|"
    r"waterpoint|aqua\s*city|novaworld|sun\s*grand|tttm\b|trung tâm thương mại\b|khu đô thị\b|kđt\b|"
    r"khu công nghiệp\b|kcn\b|khu chế xuất\b|tòa nhà\b|chung cư\b)",
    re.I,
)
FACILITY_HOST_RE = re.compile(
    r"^(sân bay|cảng hàng không|nhà ga|ga\s+[A-ZĐÀ-Ỹ]|bến xe|chợ\s+[A-ZĐÀ-Ỹ]|bệnh viện\s+[A-ZĐÀ-Ỹ])",
    re.I,
)
EMBEDDED_TENANT_RE = re.compile(
    r"^(?:nhà thuốc|quầy thuốc|căng tin|nhà ăn|bãi giữ xe)\s+(?P<host>bệnh viện\s+[A-ZĐÀ-Ỹ][\wÀ-ỹ\s]{3,60})$",
    re.I,
)
SUB_FACILITY_RE = re.compile(
    r"^.+?\b(?P<parent>(?:nhà máy|sân bay|cảng hàng không|khu liên hợp)\s+[A-ZĐÀ-Ỹa-zà-ỹ][\wÀ-ỹ\s\-]{3,60})$",
    re.I,
)
CORP_BRANCH_RE = re.compile(
    r"^(?:chi nhánh|văn phòng đại diện|vpđd|xí nghiệp)\b[^-–()]*?(?:[-–]\s*|\s+)"
    r"(?P<parent>(?:công ty|tập đoàn|tổng công ty)\s+[A-ZĐÀ-Ỹ][\wÀ-ỹ\s&.,\-]{4,90})$",
    re.I,
)
PAREN_ALIAS_SKIP = re.compile(
    r"(?i)\b(startup|mua lại|thuộc|từng|cơ sở|chi nhánh|cũ|mới|giải thể|sáp nhập|tầng|lô|kiốt|ki-ốt|"
    r"quận|huyện|thị xã|phường|xã|tỉnh|thành phố|tp\.|khu vực|đối diện|cạnh|gần|ngã|số\s*\d|tvc|quảng cáo)\b"
)
SOCIAL_HOST = re.compile(r"facebook|google|goo\.gl|shopee|instagram|tiktok|zalo|grab|foody|linktr|bit\.ly|business\.site|youtube|lazada|tiki")
GENERIC_WORDS = set(
    """nhà hàng quán khách sạn nghỉ cà phê cafe trà sữa bún phở cơm bánh mì gà lẩu nướng hải sản chay ăn vặt
phòng khám nha khoa trường mầm non văn luật sư công chứng trung tâm bưu cục điểm htx hợp tác xã chợ homestay hostel villa bar pub
spa tiệm cửa hàng kem nước mía sinh tố bò heo cá tôm cua ốc cháo xôi hủ tiếu canh tráng đa miến nem và the
test tiểu học ngoại ngữ điểm tâm sáng tem xèo bèo riêu lòng trộn cuốn chiên rán tấm sườn chả huế nóng hấp xào kho nấu sài gòn miền tây""".split()
)
INSTITUTION = re.compile(
    r"^(công ty|bệnh viện|liên minh|trung tâm|văn phòng|quỹ|htx|hợp tác xã|bưu điện|bưu cục|"
    r"điểm|trường|sở|chi cục|chi nhánh|ban quản lý|phòng giao dịch)\b"
)


def get_path(attrs: dict) -> list[str]:
    p = (attrs or {}).get("path")
    return [x.strip() for x in p.split(" › ")][1:] if p else []


def classify_record(r: dict) -> tuple[str, str] | None:
    a = r.get("attrs") or {}
    t, d, name = a.get("tier"), a.get("dang"), r["canonical_name"]
    if t in ("Tskip", "T4") or d == "Danh chủng" or name.startswith("[AutoGenerated]"):
        return None
    if t == "T1":
        return "Person", "Endorser"
    parts = get_path(a)
    l1, l2 = (parts + ["", ""])[:2]
    leaf = parts[-1] if parts else ""
    if d == "Danh phẩm":
        return "Product", "SpecialtyProduct"
    if d in ("Danh sự", "Danh lễ"):
        return "Event", "Festival" if d == "Danh lễ" else "Event"
    if l2 == "Sự kiện khởi nghiệp & pitching" or (EVENT_NAME.match(name) and not ORG_NAME.match(name)):
        return "Event", "Event"
    if (
        l2 == "Trung tâm thương mại"
        or leaf.startswith("Trung tâm thương mại")
        or (l1 == "Khu công nghiệp & khu chế xuất" and not ORG_NAME.match(name))
    ):
        return "Project", "Mall" if "thương mại" in leaf.lower() else "IndustrialPark"
    if d in ("Danh thức", "Danh tục") and not ORG_NAME.match(name) and not (
        FAC_NAME.match(name) or CRAFT_VILLAGE.match(name) or VILLAGE.match(name) or TOURIST_NAME.match(name)
    ):
        return None     # a costume, custom or performance genre ('Áo dài cưới', 'Múa rối đầu gỗ'), not a place
    if d in ("Địa danh", "Danh thức", "Danh tục", "Danh hiệu") and not ORG_NAME.match(name):
        return "Facility", "Facility"
    if (l1 in FAC_L1 or l2 in ("Chợ truyền thống", "Bãi rác & điểm trung chuyển rác thải")) and FAC_NAME.match(name) and not ORG_NAME.match(name):
        return "Facility", "Market" if "chợ" in name.lower() else "Facility"
    for rx, st in SUBTYPES:
        if rx.search(name):
            return "Organization", st
    return "Organization", "Organization"


def record_hash(r: dict) -> str:
    payload = json.dumps(
        {"name": r.get("canonical_name"), "desc": r.get("description"), "attrs": r.get("attrs"), "aliases": r.get("aliases")},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


class GraphStore:
    def __init__(self, validator: OntologyValidator, run_id: str, timestamp: str):
        self.validator = validator
        self.run_id = run_id
        self.timestamp = timestamp
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str, str], dict] = {}
        self.rejected: list[dict] = []
        self.alias_to_id: dict[tuple[str, str], str] = {}
        self.tax_to_id: dict[str, str] = {}
        self.single_out_index: dict[tuple[str, str], str] = {}

    def register_aliases(self, nid: str, label: str, name: str, aliases: list[str] | None = None):
        nk = (label, key(name))
        if nk not in self.alias_to_id or nid.startswith(("org:", "person:", "proj:", "event:")):
            self.alias_to_id[nk] = nid
        for al in aliases or []:
            if al and key(al):
                self.alias_to_id.setdefault((label, key(al)), nid)

    def upsert_node(self, nid: str, label: str, name: str, **props) -> str:
        clean_props = {k: v for k, v in props.items() if v not in (None, "", [])}
        # Tax code deduplication for Organizations
        mst = clean_props.get("tax_code")
        if label == "Organization" and mst and mst in self.tax_to_id and self.tax_to_id[mst] in self.nodes:
            nid = self.tax_to_id[mst]

        existing = self.nodes.get(nid)
        if existing is None:
            node = {
                "id": nid,
                "labels": [label],
                "properties": {
                    "name": name,
                    "domain": self.validator.domain_of(label),
                    "updated_at": self.timestamp,
                    **clean_props,
                },
            }
            ok, err = self.validator.validate_node(node)
            if not ok:
                self.rejected.append({"node_id": nid, "reason": err, "node": node})
                return nid
            self.nodes[nid] = node
        else:
            ep = existing["properties"]
            # Merge source_ids and aliases cleanly without losing history
            for list_field in ("source_ids", "aliases"):
                if list_field in clean_props:
                    merged = list(dict.fromkeys((ep.get(list_field) or []) + list(clean_props.pop(list_field))))
                    if merged:
                        ep[list_field] = merged
            for k, v in clean_props.items():
                if k not in ep or ep[k] in (None, "") or k in ("content_hash", "operating_status", "tax_code", "lat", "lon", "address_text", "phone", "website"):
                    ep[k] = v
            ep["updated_at"] = self.timestamp

        if label == "Organization" and mst:
            self.tax_to_id[mst] = nid
        self.register_aliases(nid, label, self.nodes[nid]["properties"]["name"], self.nodes[nid]["properties"].get("aliases"))
        return nid

    def merge_nodes(self, into: dict[str, str]):
        """Fold each node `drop` into `into[drop]` (resolving transitive chains B->A->C to B->C, A->C)."""
        if not into:
            return
        flat_into = {}
        for drop in into:
            cur, seen = into[drop], {drop}
            while cur in into and cur not in seen:
                seen.add(cur)
                cur = into[cur]
            if cur != drop and drop in self.nodes and cur in self.nodes:
                flat_into[drop] = cur
        into = flat_into
        for drop, keep in into.items():
            dp, kp = self.nodes.pop(drop)["properties"], self.nodes[keep]["properties"]
            for f, extra in (("aliases", [dp["name"]]), ("source_ids", [])):
                v = list(dict.fromkeys((kp.get(f) or []) + (dp.get(f) or []) + extra))
                if v:
                    kp[f] = v
        keep_set = set(into.values())
        kept_single = {(s, t) for s, t, _ in self.edges if s in keep_set and self.validator.rel_specs[t].get("max_out_per_source") == 1}
        for s, t, d in [e for e in self.edges if e[0] in into or e[2] in into]:
            props = self.edges.pop((s, t, d))
            s, d = into.get(s, s), into.get(d, d)
            if s == d or (self.validator.rel_specs[t].get("max_out_per_source") == 1 and (s, t) in kept_single):
                continue                    # the kept node's own located_in / branch_of wins
            if self.validator.rel_specs[t].get("max_out_per_source") == 1:
                kept_single.add((s, t))
                self.single_out_index[(s, t)] = d
            self.edges.setdefault((s, t, d), props)
        for keep in set(into.values()):
            kp = self.nodes[keep]["properties"]
            self.register_aliases(keep, self.nodes[keep]["labels"][0], kp["name"], kp.get("aliases"))

    def upsert_edge(self, src: str, rel_type: str, dst: str, source: str, confidence: float, evidence: str, **props):
        src, dst = self.validator.normalize_symmetric_endpoints(src, rel_type, dst)
        edge_props = {
            "source": source,
            "confidence": round(float(confidence), 4),
            "status": props.pop("status", "accepted"),
            "evidence": str(evidence)[:240],
            "run_id": self.run_id,
            "updated_at": self.timestamp,
            **{k: v for k, v in props.items() if v is not None and v != ""},
        }
        ok, err = self.validator.validate_edge(self.nodes.get(src), rel_type, self.nodes.get(dst), edge_props)
        if not ok:
            self.rejected.append({"start": src, "type": rel_type, "end": dst, "reason": err, "properties": edge_props})
            return False

        # O(1) single-cardinality replacement (e.g. located_in, branch_of, has_address)
        rspec = self.validator.rel_specs[rel_type]
        is_single = rspec.get("max_out_per_source") == 1
        if is_single:
            prev_dst = self.single_out_index.get((src, rel_type))
            if prev_dst is not None and prev_dst != dst:
                ep = self.edges.get((src, rel_type, prev_dst))
                if ep is not None:
                    if edge_props.get("force_replace") or edge_props["confidence"] >= ep.get("confidence", 0.0):
                        del self.edges[(src, rel_type, prev_dst)]
                    else:
                        return False
        edge_props.pop("force_replace", None)

        k = (src, rel_type, dst)
        old = self.edges.get(k)
        if old:
            old_rank = (old.get("status") == "accepted", old.get("confidence", 0.0))
            new_rank = (edge_props.get("status") == "accepted", edge_props["confidence"])
            if old_rank > new_rank:
                return True
        self.edges[k] = edge_props
        if is_single:
            self.single_out_index[(src, rel_type)] = dst
        return True


def event_branches(records, min_decided=10, min_share=0.8) -> set[str]:
    """Taxonomy branches (L1 › L2) whose self-describing names are >= 80% events, learned from the data:
    a name starting 'Lễ/Giải/Vụ/Trận…' is an event, 'Công ty/Hội/Trường…' an organization, the rest undecided."""
    votes = defaultdict(Counter)
    for r in records:
        base = classify_record(r)
        if base and base[0] == "Organization":
            n = r["canonical_name"]
            v = "org" if ORG_WORD.match(n) else "event" if EVENT_WORD.match(n) else None
            if v:
                votes[" › ".join(get_path(r.get("attrs") or {})[:2])][v] += 1
    return {k for k, c in votes.items() if sum(c.values()) >= min_decided and c["event"] / sum(c.values()) >= min_share}


def load_and_dedup_records(src_path: str, pre_aliases: dict[tuple[str, str], str], decisions: list | None = None, admin_names: set | None = None) -> tuple[list[dict], Counter]:
    raw_recs = []
    drop_reasons = Counter()
    with open(src_path, encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]
    for r in records:
        name = html.unescape(nfc(r["canonical_name"]))
        name = re.sub(r"(?<=[a-zà-ỹ])Điện(?=\s*,)", "", name)
        r["canonical_name"] = " ".join(name.split())
    # shortcut: learned from the file being loaded, so an incremental delta learns little; persist the set if deltas grow
    event_nodes = event_branches(records)
    for r in records:
        a = r.get("attrs") or {}
        base = classify_record(r)
        if base and base[0] == "Organization" and " › ".join(get_path(a)[:2]) in event_nodes and not ORG_WORD.match(r["canonical_name"]):
            base = ("Event", "Event")       # taxonomy branch learned to hold events: 'Vụ cháy chung cư…', 'Liveshow…'
        c = clean_record(r, base, admin_names)
        if c[0] == "DROP":
            reason = c[1]
            if base is None:
                reason = (
                    "tier_Tskip" if a.get("tier") == "Tskip"
                    else "tier_T4" if a.get("tier") == "T4"
                    else "dang_Danh_chung" if a.get("dang") == "Danh chủng"
                    else "custom_or_costume_not_a_place" if a.get("dang") in ("Danh thức", "Danh tục")
                    else "auto_generated"
                )
            drop_reasons[reason] += 1
            if decisions is not None:
                decisions.append({"id": r["id"], "name": r["canonical_name"], "tier": a.get("tier"), "action": "drop", "reason": reason})
            continue
        r["_label"], r["_sub"], r["_flags"] = c
        if decisions is not None and (base[0] != c[0] or c[2]):
            decisions.append({"id": r["id"], "name": r["canonical_name"], "tier": a.get("tier"),
                              "action": "relabel" if base[0] != c[0] else "flag",
                              "reason": f"{base[0]}->{c[0]}" if base[0] != c[0] else "", **c[2]})
        raw_recs.append(r)

    groups = defaultdict(list)
    for r in raw_recs:
        ck = (r["_label"], key(r["canonical_name"]))
        # Map onto canonical seed ID if exact name/alias matches
        seed_id = pre_aliases.get(ck)
        gkey_id = ("SEED", seed_id) if seed_id else ck
        groups[gkey_id].append(r)

    deduped = []
    for gkey_id, g in groups.items():
        g.sort(key=lambda x: (not (x.get("description") or (x.get("attrs") or {}).get("description")), not (x.get("attrs") or {}).get("where"), x["id"]))
        primary = g[0]
        if gkey_id[0] == "SEED":
            primary["id"] = gkey_id[1]
        primary["_src_ids"] = list(dict.fromkeys(x["id"] for x in g))
        primary["_paths"] = sorted({(x.get("attrs") or {}).get("path") or "" for x in g} - {""})
        descs = [x.get("description") or (x.get("attrs") or {}).get("description") or "" for x in g]
        primary["_full_desc"] = max(descs, key=len).strip() if descs else ""
        aliases = set()
        for x in g:
            for al in (x.get("aliases") or []) + ((x.get("attrs") or {}).get("aka") or []):
                if isinstance(al, str) and al.strip():
                    aliases.add(al.strip())
        primary["_aliases"] = sorted(aliases)
        primary["_hash"] = record_hash(primary)
        deduped.append(primary)
    return deduped, drop_reasons


def build_admin_gazetteer(recs: list[dict], vn_dir: str) -> AdminGazetteer:
    gaz = AdminGazetteer()
    if os.path.isdir(vn_dir):
        gaz.load_official(VnAdmin(vn_dir))
    dist, ward = Counter(), Counter()

    def scan(segs):
        if len(segs) < 2:
            return
        prov = province_of(segs[-1])
        if not prov:
            return
        dbk = None
        for pos, seg in enumerate(reversed(segs[:-1])):
            sp = split_admin(seg)
            if sp:
                level, typ, base = sp
                if province_of(base) == prov and prov in CITY_PROVINCES:
                    continue
                if level == "district":
                    if base.lower() == "tân":
                        continue
                    dist[(prov, typ, base)] += 1
                    dbk = key(base)
                else:
                    ward[(prov, typ, base, dbk)] += 1
            elif pos == 0 and not province_of(seg) and 1 <= len(seg.split()) <= 4 and not any(c.isdigit() for c in seg):
                dist[(prov, "", seg)] += 1
                dbk = key(seg)
            else:
                break

    for r in recs:
        name = r["canonical_name"]
        m = TRAIL_PAREN.search(name)
        if m:
            scan([s.strip() for s in m.group(1).split(",") if s.strip()])
            name = name[: m.start()]
        scan([s.strip() for s in SPLIT.split(INNER_PAREN.sub(" ", name)) if s.strip()])
        w = (r.get("attrs") or {}).get("where")
        if w and ";" not in w:
            scan([s.strip() for s in w.split(",") if s.strip()])

    total = Counter()
    for (p, t, b), n in dist.items():
        total[(p, gkey(b))] += n
    for (p, t, b), n in dist.items():
        k = (p, gkey(b))
        if gaz.official:
            d = gaz.district(p, b, t)
            if d:
                gaz.add_usage(p, d[0], d[1], n)
            elif t and total[k] >= 3:
                gaz.add_usage(p, t, b, n)
    for (p, t, b, d), n in ward.items():
        gaz.add_ward(p, t, b, d, n)
    if gaz.official:
        for r in recs:
            x = TRAIL_PAREN.search(r["canonical_name"])
            segs = [s.strip() for s in x.group(1).split(",") if s.strip()] if x else []
            prov = province_of(segs[-1]) if len(segs) > 1 else None
            if prov:
                for s in segs[:-1]:
                    if not split_admin(s):
                        gaz.attested[(prov, gkey(s))] += 1
    return gaz


def build_street_lexicon(recs: list[dict], gaz: AdminGazetteer) -> dict[str, str]:
    first = Parser(gaz)
    heads, total, surface = defaultdict(set), Counter(), defaultdict(Counter)
    for r in recs:
        m = first.parse(r["canonical_name"], (r.get("attrs") or {}).get("where"))
        if m.street and m.street_how in ("house", "alley", "prefixed"):
            k = key(m.street)
            heads[k].add(brand_key(m.head)[:20])
            total[k] += 1
            surface[k][m.street] += 1
    return {k: surface[k].most_common(1)[0][0] for k in total if total[k] >= 3 and len(heads[k]) >= 2}


def find_chains(parsed: list[tuple[dict, object]], enricher=None) -> dict[str, tuple[str, float, int]]:
    """Name clusters that are one business, graded only by evidence mined from the data:
    - a website spelling the name, or one phone, used in >= 2 provinces  -> 0.90 accepted
    - member names carry >= 2 different house-number addresses          -> 0.80 accepted
    - >= 3 members name a street and it is always the same street       -> one shop listed again, not a chain
    - the name is a dish/trade phrase: it shows up as the descriptor of >= 3 unrelated shops
      ('Cô Ba - Bún Đậu Mắm Tôm'), or it is the members' own taxonomy branch ('Xi măng') -> not a brand
    - same name in >= 5 provinces with a rare word, or >= 3 distinctive words -> 0.55 candidate
      (name alone cannot tell a chain from shops that happen to share a name: 'Romance Cafe')
    """
    cnt, surface, places, provs, members = Counter(), defaultdict(Counter), defaultdict(set), defaultdict(set), defaultdict(list)
    heads_by_tok, desc_of, paths, addrs = defaultdict(set), defaultdict(set), defaultdict(Counter), defaultdict(set)
    streets = defaultdict(Counter)
    for r, m in parsed:
        if r["_label"] != "Organization":
            continue
        k = brand_key(m.head)
        cnt[k] += 1
        surface[k][m.head] += 1
        places[k].add((m.province, m.district, m.street))
        if m.house_no and m.street:
            addrs[k].add((key(m.house_no), key(m.street)))
        if m.street:
            streets[k][key(m.street)] += 1
        members[k].extend(r.get("_src_ids") or [r["id"]])
        paths[k].update(key(p) for p in r.get("_paths") or [])
        if m.province:
            provs[k].add(m.province)
        toks = set(k.split())
        for t in toks:
            heads_by_tok[t].add(k)
        for seg in SPLIT.split(INNER_PAREN.sub(" ", strip_paren(r["canonical_name"])))[1:]:
            sk = brand_key(seg)
            if sk and not toks & set(sk.split()):
                desc_of[sk].add(k)

    def rare_outside(t, k):                 # how many other names use this word
        return sum(1 for h in heads_by_tok[t] if h != k and not h.startswith(k + " ")) < 20

    def shared_contact(k):
        """One owner behind the name: a website whose domain spells the name, or one phone number,
        used across provinces: domain in >= 2, a 1900/1800 hotline in >= 2, any other phone in >= 3."""
        if not enricher:
            return False
        name_parts = {ascii_fold(t) for t in k.split() if len(t) >= 3 and t not in GENERIC_WORDS}
        doms, phones = defaultdict(set), defaultdict(set)
        for eid in members[k]:
            for p in (enricher.by_id.get(eid) or {}).get("pois", []):
                d = re.search(r"https?://(?:www\.)?([^/]+)", p.get("website") or "")
                if d and not SOCIAL_HOST.search(d.group(1)) and any(t in d.group(1).lower() for t in name_parts):
                    doms[d.group(1).lower()].add(p.get("province"))
                if p.get("phone"):
                    phones[re.sub(r"\D", "", p["phone"])].add(p.get("province"))
        # a mobile number in 2 provinces is often one shop geocoded twice; a 1900/1800 hotline is a company line
        return (any(len(v) >= 2 for v in doms.values())
                or any(len(v) >= (2 if re.match(r"(84)?(1900|1800)", ph) else 3) for ph, v in phones.items()))

    chains = {}
    for k, n in cnt.items():
        toks = k.split()
        rare = [t for t in toks if t not in GENERIC_WORDS and not t.isdigit()]
        if n < 5 or len(places[k]) < 3 or not rare or len(k) < 4 or INSTITUTION.match(k):
            continue
        disp = surface[k].most_common(1)[0][0]
        branch = set(paths[k].most_common(1)[0][0].split()) if paths[k] else set()
        if len(desc_of[k]) >= 3 or set(toks) <= branch:
            continue                         # a dish/trade phrase, or the name of the members' own taxonomy branch
        name_ok = (len(provs[k]) >= 5 and any(rare_outside(t, k) for t in rare)) or len(rare) >= 3
        if shared_contact(k):
            chains[k] = (disp, 0.90, n)
        elif name_ok and len(addrs[k]) >= 2:
            chains[k] = (disp, 0.80, n)      # the names themselves list >= 2 different branch addresses
        elif len(streets[k]) == 1 and sum(streets[k].values()) >= 3:
            continue                         # every located record is on one street: one shop listed repeatedly
        elif name_ok:
            chains[k] = (disp, 0.55, n)      # same name in many places, but nothing shows one owner
    return chains


def export_sample_subgraph(nodes: dict, rels: list[dict], ontology_spec: dict, meta: dict, out_path: str):
    """Exports a self-contained, human-readable Deliverable 3 JSON sample covering multi-hop chains & all 3 domains."""
    priority_ids = {
        nid for nid, n in nodes.items()
        if nid.startswith(("person:pham-nhat-vuong", "person:truong-gia-binh", "person:nguyen-dang-quang", "org:vingroup", "org:vinhomes", "org:vinfast", "org:fpt", "org:masan-group", "org:wincommerce", "proj:times-city", "proj:vincom-times-city", "event:"))
        or n["labels"][0] in ("Event", "Product")
    }
    # Expand 1 hop around core showcase IDs (capped per type)
    chosen_rels = []
    per_type_cap = Counter()
    for r in rels:
        s, d, t = r["start"], r["end"], r["type"]
        if (s in priority_ids and d in priority_ids) or (
            (s in priority_ids or d in priority_ids) and per_type_cap[t] < 25
        ):
            chosen_rels.append(r)
            per_type_cap[t] += 1
        elif per_type_cap[t] < 8:
            chosen_rels.append(r)
            per_type_cap[t] += 1

    used_node_ids = {r["start"] for r in chosen_rels} | {r["end"] for r in chosen_rels}
    sample_doc = {
        "metadata": {
            "title": "Vietnam Multi-Domain Knowledge Graph — Representative Export Subgraph",
            "ontology_version": ontology_spec["version"],
            "full_graph_totals": {
                "total_nodes": len(nodes),
                "total_relationships": len(rels),
                "nodes_by_label": meta["nodes_by_label"],
                "relationships_by_type": meta["relationships_by_type"],
            },
            "sample_totals": {
                "sample_nodes": len(used_node_ids),
                "sample_relationships": len(chosen_rels),
            },
            "full_files_in_same_directory": ["nodes.json", "relationships.json", "stats.json"],
        },
        "nodes": [nodes[nid] for nid in sorted(used_node_ids) if nid in nodes],
        "relationships": chosen_rels,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(sample_doc, f, ensure_ascii=False, indent=2)


def run_pipeline(args):
    t0 = time.time()
    os.makedirs(args.out_dir, exist_ok=True)
    run_id = time.strftime("run-%Y%m%d-%H%M%S")
    ts = time.strftime("%Y-%m-%dT%H:%M:%S+07:00")

    validator = OntologyValidator(args.ontology)
    G = GraphStore(validator, run_id, ts)
    stats = Counter()

    # Load existing graph first if running incremental upsert mode
    is_incremental = bool(args.existing_export and args.incremental_jsonl)
    if is_incremental:
        with open(os.path.join(args.existing_export, "nodes.json"), encoding="utf-8") as fn:
            ex_nodes = json.load(fn)
        with open(os.path.join(args.existing_export, "relationships.json"), encoding="utf-8") as fr:
            ex_rels = json.load(fr)
        for n in ex_nodes:
            G.nodes[n["id"]] = n
            lb = n["labels"][0]
            G.register_aliases(n["id"], lb, n["properties"]["name"], n["properties"].get("aliases"))
            if lb == "Organization" and n["properties"].get("tax_code"):
                G.tax_to_id[n["properties"]["tax_code"]] = n["id"]
        for r in ex_rels:
            G.edges[(r["start"], r["type"], r["end"])] = r["properties"]
            if validator.rel_specs.get(r["type"], {}).get("max_out_per_source") == 1:
                G.single_out_index[(r["start"], r["type"])] = r["end"]
        stats["loaded_existing_nodes"] = len(G.nodes)
        stats["loaded_existing_edges"] = len(G.edges)

    # Pre-load verified seed alias table so branch_E records map onto canonical seed IDs
    if args.seed and os.path.exists(args.seed):
        with open(args.seed, encoding="utf-8") as fs:
            seed_data = json.load(fs)
    else:
        seed_data = {"nodes": [], "edges": []}
    pre_aliases = dict(G.alias_to_id)
    for sn in seed_data.get("nodes", []):
        s_aliases = [sn["name"]] + (sn.get("props", {}).get("aliases") or [])
        for al in s_aliases:
            pre_aliases[(sn["label"], key(al))] = sn["id"]

    input_jsonl = args.incremental_jsonl if is_incremental else args.input_jsonl
    decisions = []
    official = VnAdmin(args.vn_admin_dir) if os.path.isdir(args.vn_admin_dir) else None
    admin_names = None if official is None else (
        {gkey(b) for _, _, b, _ in official.districts} | {gkey(w.base) for w in official.wards.values()}
        | {gkey(p) for p in official.old_provinces + official.new_provinces})
    recs, drop_reasons = load_and_dedup_records(input_jsonl, pre_aliases, decisions, admin_names)
    with open(os.path.join(args.out_dir, "cleaning_decisions.jsonl"), "w", encoding="utf-8") as fd:
        for d in decisions:
            fd.write(json.dumps(d, ensure_ascii=False) + "\n")
    stats["cleaning_relabeled"] = sum(d["action"] == "relabel" for d in decisions)
    stats["input_entities_after_er"] = len(recs)
    stats["dropped_non_entities"] = sum(drop_reasons.values())

    gaz = build_admin_gazetteer(recs, args.vn_admin_dir)
    adm = gaz.official
    street_ev = StreetEvidence(args.poi_company_csv)
    lex = {**street_ev.lexicon(), **build_street_lexicon(recs, gaz)}
    parser = Parser(gaz, lex, street_ev)
    brands = BrandDict(args.brands_csv)
    portals = load_portal_metadata(args.old_prov_csv, args.new_prov_csv)
    enricher = PoiCompanyEnricher(args.poi_company_csv, adm=adm, poi_sqlite_path=args.poi_sqlite)

    # Helper builders for shared nodes
    G.upsert_node("loc:c:vn", "Location", "Việt Nam", level="country", verified=True)

    def prov_node(p: str) -> str:
        i = "loc:p:" + slug(p)
        if i not in G.nodes:
            era = "both" if (adm and p in adm.new_provinces) else "pre2025"
            G.upsert_node(i, "Location", p, level="province", era=era, verified=True, open_data_portal=portals.get(p))
            G.upsert_edge(i, "part_of_region", "loc:c:vn", "gazetteer", 1.0, "official_province_list")
        return i

    def dist_node(p: str, d: tuple[str, str]) -> str:
        nm = unit_name(*d)
        i = f"loc:d:{slug(p)}:{slug(nm)}"
        if i not in G.nodes:
            code = gaz.district_code(p, d)
            extra = {"code": code, "era": "pre2025", "verified": bool(code)}
            if code and adm and code in adm.dissolved:
                extra["dissolved"] = True
            G.upsert_node(i, "Location", nm, level="district", province=p, **extra)
            st = "accepted" if code else "candidate"
            G.upsert_edge(i, "part_of_region", prov_node(p), "gazetteer" if code else "rule", 1.0 if code else 0.90, "vn_admin_hierarchy", status=st)
        return i

    def unit_node(w) -> str:
        i = f"loc:w:{'hist' if w.historical else w.era}:{w.code}"
        if i not in G.nodes:
            G.upsert_node(
                i, "Location", unit_name(w.type, w.base),
                level="ward", province=w.prov, code=w.code,
                era="pre2025" if w.era == "old" else "post2025",
                verified=True, dissolved=True if w.historical else None,
            )
            parent = dist_node(w.prov, w.district) if w.district else prov_node(w.prov)
            G.upsert_edge(i, "part_of_region", parent, "gazetteer", 1.0, "vn_admin_official")
        return i

    def ward_node(p: str, d: tuple[str, str] | None, w: tuple[str, str], unit=None) -> str | None:
        if unit:
            return unit_node(unit)
        if w[1].isdigit() and d is None:
            return None
        nm = unit_name(*w)
        i = f"loc:w:{slug(p)}:{slug(unit_name(*d)) if d else '-'}:{slug(nm)}"
        if i not in G.nodes:
            G.upsert_node(i, "Location", nm, level="ward", province=p, verified=False)
            parent = dist_node(p, d) if d else prov_node(p)
            G.upsert_edge(i, "part_of_region", parent, "rule", 0.85, "parsed_from_address", status="candidate")
        return i

    def street_node(p: str, s: str) -> str:
        i = f"street:{slug(p)}:{slug(s)}"
        if i not in G.nodes:
            G.upsert_node(i, "Street", lex.get(street_key(s), s), province=p)
        return i

    def ensure_cat(parts: list[str]) -> str | None:
        parent = None
        for idx, seg in enumerate(parts):
            cid = "cat:" + "/".join(slug(x)[:60] for x in parts[: idx + 1])
            if cid not in G.nodes:
                G.upsert_node(cid, "Category", seg, level=f"L{min(idx + 1, 3)}")
                if parent:
                    G.upsert_edge(cid, "subcategory_of", parent, "taxonomy", 1.0, "attrs.path")
            parent = cid
        return parent

    def ensure_brand_hierarchy(bname: str) -> str:
        bid = "brand:" + slug(bname)
        if bid not in G.nodes:
            G.upsert_node(bid, "Brand", bname)
        p_org = brands.parent_org.get(bname)
        if p_org:
            oid = G.alias_to_id.get(("Organization", key(p_org))) or f"org:{slug(p_org)}"
            G.upsert_node(oid, "Organization", p_org, subtype="Group")
            G.upsert_edge(bid, "brand_of", oid, "gazetteer", 0.95, "data/gazetteer/brands.csv")
        p_brand = brands.parent_brand.get(bname)
        if p_brand:
            pbid = ensure_brand_hierarchy(p_brand)
            G.upsert_edge(bid, "brand_of", pbid, "gazetteer", 0.95, "data/gazetteer/brands.csv")
        return bid

    # Materialize official VN admin tree + 2025 merged_into links on full builds
    if adm and not is_incremental:
        for p in adm.old_provinces:
            prov_node(p)
        for p in adm.new_provinces:
            prov_node(p)
        for p, t, b, _ in adm.districts:
            dist_node(p, (t, b))
        for w in adm.wards.values():
            unit_node(w)
        for old_p, new_p in adm.province_merges:
            G.upsert_edge(prov_node(old_p), "merged_into", prov_node(new_p), "gazetteer", 1.0, "2025_province_merger", partial=False, valid_from="2025")
        for old_w, new_w, partial in adm.ward_merges:
            G.upsert_edge(unit_node(old_w), "merged_into", unit_node(new_w), "gazetteer", 0.95, "2025_ward_merger_notes", partial=bool(partial), valid_from="2025")

    # Insert verified seed nodes first so everything links cleanly
    for sn in seed_data.get("nodes", []):
        nid = G.upsert_node(sn["id"], sn["label"], sn["name"], **(sn.get("props") or {}))
        if sn.get("category_path"):
            cid = ensure_cat(sn["category_path"])
            if cid:
                G.upsert_edge(nid, "in_category", cid, "seed_verified", 1.0, "verified_seed_taxonomy")
        if sn.get("located_in_province"):
            G.upsert_edge(nid, "located_in", prov_node(sn["located_in_province"]), "seed_verified", 0.95, "verified_seed")
        if sn.get("held_in_province"):
            G.upsert_edge(nid, "held_in", prov_node(sn["held_in_province"]), "seed_verified", 0.95, "verified_seed")

    # Parse entity names & resolve administrative signals
    parsed = []
    for r in recs:
        m = parser.parse(r["canonical_name"], (r.get("attrs") or {}).get("where"))
        if r["_label"] in GEO_LABELS:
            brand_hit = brands.match(m.head, " ".join(r["_paths"]))[0] is not None
            # District / Province resolution
            if m.street and m.street_how == "lexicon":
                is_dist = gaz.district(m.province, m.street) if m.province else gaz.known_district(m.street)
                if is_dist or province_of(m.street):
                    if not (m.district and gkey(m.district[1]) != gkey(m.street)):
                        if m.district is None and is_dist:
                            m.district, m.geo_source["district"] = ("", m.street), "inline"
                        m.street = None
            if m.district and province_of(m.district[1]) in CITY_PROVINCES:
                m.district = None
            if m.district and not m.province:
                p, _ = gaz.provinces_of_district(m.district[1], m.district[0])
                if p:
                    m.province, m.geo_source["province"] = p, "district_unique"
            if m.district and m.province:
                d = gaz.district(m.province, m.district[1], m.district[0])
                if d:
                    m.district = d
            # Trailing suffix province/district
            if not m.province and not m.district and not STAMP.match(m.head):
                p, before, styled = suffix_province(m.head)
                if p and (not styled or brand_hit):
                    m.province, m.geo_source["province"], m.head = p, "suffix", before
                elif not m.ward:
                    x = suffix_district(m.head, gaz)
                    if x and (not x[3] or brand_hit):
                        m.province, m.district, m.head = x[0], x[1], x[2]
                        m.geo_source["province"] = m.geo_source["district"] = "suffix_district"
            if not m.province and m.street and m.house_no:
                p = street_ev.only_province(m.street)      # '8C1 Phan Xích Long': a street name seen in one province only
                if p:
                    m.province, m.geo_source["province"] = p, "street_unique"
            if r["_label"] == "ProductionArea" and m.province:
                # peel place names off the tail, looked up inside the known province:
                # 'Vùng nhãn Châu Thành (Đồng Tháp)' -> district Châu Thành; 'Vùng điều Đồng Nai (...)' -> crop 'điều'
                toks, cut = m.head.split(), True
                while cut and len(toks) > 2:
                    cut = False
                    for n in (3, 2, 1):
                        tail = " ".join(toks[-n:])
                        d = gaz.district(m.province, tail) if len(toks) > n + 1 else None
                        if province_of(tail) == m.province or d:
                            if d and not m.district:
                                m.district = d
                            toks, cut = toks[:-n], True
                            break
                m.head = " ".join(toks)
            if STAMP.match(m.name) and m.province and m.geo_source.get("province") != "paren":
                m.province = m.district = m.ward = None
            # Official ward resolution
            if adm and m.ward and m.province:
                w, _ = adm.find_ward(m.province, m.ward[1], m.ward[0], m.district)
                if w:
                    m.unit, m.ward = w, (w.type, w.base)
                    if w.era == "old" and not m.district:
                        m.district, m.geo_source["district"] = w.district, "ward"
        parsed.append((r, m))

    enricher.prepare_head_index([m.head for r, m in parsed if r["_label"] in ("Organization", "Project", "Facility")])
    chains = find_chains(parsed, enricher) if not is_incremental else {}
    proj_by_key = {key(strip_paren(n["properties"]["name"])): nid for nid, n in G.nodes.items() if n["labels"][0] == "Project"}
    fac_by_key = {key(strip_paren(n["properties"]["name"])): nid for nid, n in G.nodes.items() if n["labels"][0] == "Facility"}
    for r, _ in parsed:
        if r["_label"] == "Project":
            proj_by_key.setdefault(key(strip_paren(r["canonical_name"])), r["id"])
        elif r["_label"] == "Facility":
            fac_by_key.setdefault(key(strip_paren(r["canonical_name"])), r["id"])

    llm_engine = None
    if args.enable_llm:
        llm_engine = ControlledLLMExtractor(
            validator.spec,
            api_base=args.llm_api_base,
            model=args.llm_model,
            cache_path=os.path.join(args.out_dir, "llm_cache.jsonl"),
            max_records=args.llm_max_records,
        )

    SRC_CONF = {"paren": 0.95, "where": 0.95, "inline": 0.90, "district_unique": 0.85, "suffix": 0.80, "suffix_district": 0.80, "street_unique": 0.75}

    # Main entity ingestion loop
    person_links = []          # (person id, name in parenthesis, person sits in the advertising branch)
    for r, m in parsed:
        label = r["_label"]
        a = r.get("attrs") or {}
        if label == "Location":
            # 'Xã Lê Thanh (Mỹ Đức, Hà Nội)' đạt chuẩn NTM / 'Huyện Đức Hòa (Long An) Anh hùng': a fact about an
            # official unit, so it is set on that unit's node; nothing new is created
            m = parser.parse(re.sub(r"(?i)\s+(-\s.*|anh hùng.*)$", "", r["canonical_name"]), None)  # place paren before the honor tail
            sp = split_admin(m.head)
            target = None
            if adm and sp and m.province and sp[0] == "ward":
                d = m.district and gaz.district(m.province, m.district[1], m.district[0])
                w = adm.find_ward(m.province, sp[2], sp[1], d or None)[0]
                target = unit_node(w) if w else None
            elif sp and m.province and sp[0] == "district":
                d = gaz.district(m.province, sp[2], sp[1])
                target = dist_node(m.province, d) if d else None
            if target:
                G.nodes[target]["properties"].update(r["_flags"])
            stats[f"{r['_sub']}_annotated" if target else f"{r['_sub']}_unresolved"] += 1
            continue
        if label == "ProductionArea":
            if not m.province:        # 'Vùng nấm rơm ĐBSCL': no administrative place, nothing reliable to attach
                stats["production_area_without_place"] += 1
                continue
            r["_flags"] = {"crop": PRODUCTION_PREFIX.sub("", m.head).strip() or None}
        enr = (
            enricher.enrich(
                r["_src_ids"],
                m.province,
                head_name=m.head,
                stated_district=m.district,
                stated_street=m.street,
                stated_house_no=m.house_no,
            )
            if label != "ProductionArea"
            else {"node_props": {}, "geo": None, "source": None}
        )
        # Fallback to geographic location explicitly stated inside description text (e.g. craft villages, Vincom malls)
        if not enr.get("geo") and not m.province and r["_full_desc"]:
            dgeo = extract_geo_from_description(r["_full_desc"])
            if dgeo:
                enr["geo"] = dgeo
                enr["source"] = "desc_rule"
                enr["confidence"] = 0.88
                enr["evidence"] = dgeo["evidence"]

        # Extract clean non-location parenthetical aliases OR parent-group links (e.g. 'VinSmart (Tập đoàn Vingroup)')
        merged_aliases = list(r["_aliases"])
        paren_parent_orgs = []
        known_parent_orgs = {key(v) for v in brands.parent_org.values() if v}
        # '(FPT)' is how 'Tập đoàn FPT' is written inside another name: also match a parent without its org-type word.
        short_parent = {key(ORG_PREFIX.sub("", v).strip()): key(v) for v in brands.parent_org.values() if v}
        for left in getattr(m, "leftovers", ()) or ():
            lf = left.strip()
            lfk = key(lf)
            existing_org = G.alias_to_id.get(("Organization", lfk)) or G.alias_to_id.get(("Organization", short_parent.get(lfk, "")))
            if (existing_org or lfk in known_parent_orgs) and lfk != key(m.head):
                if label == "Organization" and existing_org and existing_org != r["id"]:
                    paren_parent_orgs.append((existing_org, lf))
                continue
            if (
                2 <= len(lf) <= 65
                and lf[:1].isupper()
                and "," not in lf
                and not PAREN_ALIAS_SKIP.search(lf)
                and not province_of(lf)
                and not gaz.known_district(lf)
                and lf not in merged_aliases
            ):
                merged_aliases.append(lf)
                stats["parenthetical_aliases_extracted"] += 1

        node_props = {
            "subtype": r["_sub"],
            "source_ids": r["_src_ids"],
            "aliases": merged_aliases,
            "tier": a.get("tier"),
            "description": r["_full_desc"] or None,
            "landmark": "; ".join(m.landmarks)[:200] if m.landmarks else None,
            "address_text": a.get("where"),
            "content_hash": r["_hash"],
            **r["_flags"],
            **enr["node_props"],
        }
        if m.district_conflict:
            node_props["district_conflict"] = f"stated {m.district_conflict[0]}; street evidence: {m.district_conflict[1]}"
            stats["district_dropped_by_street_evidence"] += 1
        if m.geo_source.get("district") == "street_evidence":
            stats["district_switched_by_street_evidence"] += 1
        if a.get("sources") and isinstance(a["sources"], list) and a["sources"]:
            node_props.setdefault("source_url", a["sources"][0])

        display_name = strip_paren(r["canonical_name"]) if label == "Person" else r["canonical_name"]
        rid = G.upsert_node(r["id"], label, display_name, **node_props)
        for p_oid, p_raw in paren_parent_orgs:
            if p_oid != rid:
                G.upsert_edge(rid, "subsidiary_of", p_oid, "rule", 0.88, f"parenthetical group '({p_raw})'")
                stats["paren_subsidiary_linked"] += 1

        # 1. Taxonomy edges
        for p in r["_paths"]:
            parts = [x.strip() for x in p.split(" › ")][1:]
            if len(parts) >= 2 and parts[-1] == parts[-2]:
                parts = parts[:-1]
            if parts:
                cid = ensure_cat(parts)
                if cid:
                    G.upsert_edge(rid, "in_category", cid, "taxonomy", 1.0, "attrs.path")

        # 2. Endorsers (Domain People & Lifestyle)
        if label == "Person":
            x = TRAIL_PAREN.search(r["canonical_name"])
            # '(TVC Pepsi)' is an ad for brand Pepsi; '(TVC ngân hàng)' names no brand -> no edge
            bname = re.sub(r"(?i)^(tvc|mv|quảng cáo)\s+", "", x.group(1).strip()) if x else ""
            in_ads = "quảng cáo" in key(" ".join(r["_paths"]))   # taxonomy says: advertising talent
            for bname in re.split(r"\s*[,&/]\s*|\s+và\s+", bname):     # '(TVC Pepsi, Tiki)' -> two brands
                if x and key(bname) not in STOP_BRAND_PAREN and bname[:1].isupper():
                    person_links.append((rid, bname, in_ads))
            continue

        # 3. Spatial & POI/Company Geo Upgrade
        geo_rel = "held_in" if label == "Event" else "located_in"
        had_stated_loc = bool(m.province)
        geo_source_tag = "rule"
        geo_conf = 0.85
        geo_ev = "parsed_name"

        # Apply POI/Company enrichment to fill missing location OR refine province -> district/ward
        if enr["geo"]:
            eg = enr["geo"]
            if not m.province:
                m.province = eg["province"]
                geo_source_tag = enr["source"]
                geo_conf = enr["confidence"]
                geo_ev = enr["evidence"]
                stats[f"location_recovered_by_{enr['source']}"] += 1
            if m.province == eg["province"]:
                if not m.district and eg.get("district_raw"):
                    sp_d = split_admin(eg["district_raw"])
                    d_base = sp_d[2] if sp_d else eg["district_raw"]
                    d_typ = sp_d[1] if sp_d else ""
                    d_hit = gaz.district(m.province, d_base, d_typ)
                    if d_hit:
                        m.district = d_hit
                        if had_stated_loc:
                            stats["district_refined_by_enrichment"] += 1
                if not m.ward and eg.get("ward_raw") and adm:
                    sp_w = split_admin(eg["ward_raw"])
                    w_base = sp_w[2] if sp_w else eg["ward_raw"]
                    w_typ = sp_w[1] if sp_w else ""
                    w_hit, _ = adm.find_ward(m.province, w_base, w_typ, m.district)
                    if w_hit:
                        m.unit, m.ward = w_hit, (w_hit.type, w_hit.base)
                        if w_hit.era == "old" and not m.district:
                            m.district = w_hit.district
                        if had_stated_loc:
                            stats["ward_refined_by_enrichment"] += 1
                if not m.street and eg.get("raw_address"):
                    pm_addr = parser.parse(f"{display_name} - {eg['raw_address']}")
                    if pm_addr.street:
                        m.street, m.house_no, m.alley, m.street_how = (
                            pm_addr.street, pm_addr.house_no, pm_addr.alley, pm_addr.street_how
                        )
                        stats["street_recovered_by_enrichment"] += 1

        if m.province:
            loc_nid = None
            if m.ward:
                loc_nid = ward_node(m.province, m.district, m.ward, m.unit)
            if loc_nid is None and m.district:
                loc_nid = dist_node(m.province, m.district)
            if loc_nid is None:
                loc_nid = prov_node(m.province)

            if had_stated_loc:
                how = m.geo_source.get("ward") or m.geo_source.get("district") or m.geo_source.get("province") or "paren"
                geo_source_tag = "metadata" if how == "where" else "rule"
                geo_conf = SRC_CONF.get(how, 0.85)
                geo_ev = f"{how}:{G.nodes[loc_nid]['properties']['level']}"

            st = "accepted" if G.nodes[loc_nid]["properties"].get("verified", True) else "candidate"
            G.upsert_edge(rid, geo_rel, loc_nid, geo_source_tag, geo_conf, geo_ev, status=st, force_replace=is_incremental)

            # Address & Street edges (only when province is known so streets don't collide across provinces)
            if m.street and label in ("Organization", "Project", "Facility"):
                sid = street_node(m.province, m.street)
                addr_src = enr["source"] if (not had_stated_loc and enr["source"]) else "rule"
                if m.house_no:
                    dkey = "+".join(slug(unit_name(*u)) for u in (m.district, m.ward) if u) or "-"
                    aid = (
                        f"addr:{slug(m.province)}:{dkey}:{slug(m.street)}:{slug(m.alley or '-')}:"
                        f"{slug(m.house_no)}-{hashlib.md5(m.house_no.encode()).hexdigest()[:4]}"
                    )
                    phrase = " ".join(x for x in (m.house_no, m.alley, lex.get(street_key(m.street), m.street)) if x)
                    full = ", ".join(
                        x for x in (
                            phrase,
                            unit_name(*m.ward) if m.ward else None,
                            unit_name(*m.district) if m.district else None,
                            m.province,
                        ) if x
                    )
                    G.upsert_node(
                        aid, "Address", phrase,
                        full=full, house_number=m.house_no, alley=m.alley,
                        lat=node_props.get("lat"), lon=node_props.get("lon"),
                    )
                    G.upsert_edge(rid, "has_address", aid, addr_src, 0.90, f"address:{m.street_how}", force_replace=is_incremental)
                    G.upsert_edge(aid, "on_street", sid, addr_src, 0.90, f"street:{m.street_how}")
                    G.upsert_edge(aid, "located_in", loc_nid, addr_src, 0.88, "address_admin_attachment")
                else:
                    G.upsert_edge(rid, "on_street", sid, addr_src, 0.82, f"street_only:{m.street_how}")

        # 4. Organization Brand/Chain, Tenant->Project & Legal Practitioner extraction
        if label == "Organization":
            path_str = " ".join(r["_paths"])
            bname, bhow, _ = brands.match(m.head, path_str)
            attr_brand = a.get("brand")
            if bname:
                bid = ensure_brand_hierarchy(bname)
                G.upsert_edge(rid, "branch_of", bid, bhow, 0.94, f"gazetteer:{bname}")
            elif isinstance(attr_brand, str) and attr_brand.strip():
                bid = ensure_brand_hierarchy(attr_brand.strip())
                G.upsert_edge(rid, "branch_of", bid, "metadata", 0.90, "attrs.brand")
            else:
                ck = brand_key(m.head)
                if ck in chains:
                    disp, cconf, cn = chains[ck]
                    bid = "brand:" + slug(disp)
                    G.upsert_node(bid, "Brand", disp)
                    st = "accepted" if cconf >= 0.80 else "candidate"
                    G.upsert_edge(rid, "branch_of", bid, "rule", cconf, f"chain_cluster n={cn}", status=st)

            # Tenant -> Mall / Urban Project / Industrial Park / Airport / Hospital / Market
            linked_host = False
            for seg in strip_paren(r["canonical_name"]).split(" - ")[1:]:
                seg = seg.strip()
                seg_clean = re.sub(r"^(?:tầng\s+[A-Za-z0-9]+\s*[,/-]?\s*|lô\s+[A-Za-z0-9\-]+\s*[,/-]?\s*)+", "", seg, flags=re.I).strip()
                if PROJECT_RE.match(seg_clean):
                    pk = key(seg_clean)
                    if "vincom" in pk and "times city" in pk:
                        pid, pname, psub = "proj:vincom-times-city", "Vincom Mega Mall Times City", "Mall"
                    else:
                        pid = proj_by_key.get(pk) or ("proj:" + slug(seg_clean))
                        is_ip = bool(re.match(r"^(khu công nghiệp|kcn|khu chế xuất)\b", seg_clean, re.I))
                        psub = "IndustrialPark" if is_ip else ("Mall" if ("vincom" in pk or "mall" in pk or "tttm" in pk or "thương mại" in pk) else "Complex")
                        pname = seg_clean
                    proj_by_key[pk] = pid
                    G.upsert_node(pid, "Project", pname, subtype=psub)
                    if pid != rid:
                        G.upsert_edge(rid, "operates_in", pid, "rule", 0.86, "pattern 'Tenant - Project'")
                        linked_host = True
                    break
                if FACILITY_HOST_RE.match(seg_clean):
                    fk = key(seg_clean)
                    fid = fac_by_key.get(fk) or ("fac:" + slug(seg_clean))
                    fac_by_key[fk] = fid
                    fsub = "Market" if seg_clean.lower().startswith("chợ") else "Facility"
                    G.upsert_node(fid, "Facility", seg_clean, subtype=fsub)
                    if fid != rid:
                        G.upsert_edge(rid, "operates_in", fid, "rule", 0.84, "pattern 'Tenant - Facility'")
                        stats["tenant_linked_to_facility"] += 1
                        linked_host = True
                    break

            if not linked_host:
                emb = EMBEDDED_TENANT_RE.match(strip_paren(r["canonical_name"]).split(" - ")[0].strip())
                if emb:
                    hname = emb.group("host").strip()
                    fk = key(hname)
                    fid = fac_by_key.get(fk) or ("fac:" + slug(hname))
                    fac_by_key[fk] = fid
                    G.upsert_node(fid, "Facility", hname, subtype="Facility")
                    if fid != rid:
                        G.upsert_edge(rid, "operates_in", fid, "rule", 0.85, "pattern 'Service inside Hospital'")
                        stats["tenant_linked_to_facility"] += 1

            # Corporate Branch / Representative Office -> Parent Organization
            if (rid, "branch_of") not in G.single_out_index:
                cb = CORP_BRANCH_RE.match(strip_paren(r["canonical_name"]))
                if cb:
                    pname = cb.group("parent").strip()
                    pk = key(pname)
                    poid = G.alias_to_id.get(("Organization", pk)) or f"org:{slug(pname)}"
                    if poid != rid:
                        G.upsert_node(poid, "Organization", pname, subtype="Company")
                        G.upsert_edge(rid, "branch_of", poid, "rule", 0.88, "pattern 'Chi nhánh/VPĐD -> Công ty mẹ'")
                        stats["corp_branch_linked_to_parent"] += 1

            # Legal & Notary office head practitioner extraction (Domain: People & Lifestyle -> Economy)
            if r["_sub"] == "LegalOffice":
                lw = extract_lawyer_person(r["canonical_name"])
                if lw:
                    pid, pname, prole = lw
                    G.upsert_node(pid, "Person", pname, subtype="LegalPractitioner", role_summary=prole)
                    G.upsert_edge(pid, "holds_position", rid, "rule", 0.86, f"pattern '{prole} <Họ Tên>'", role=prole)
                    stats["lawyer_persons_extracted"] += 1

        # 4b. Facility / Project structural relations (part_of IndustrialPark / parent plant)
        elif label in ("Facility", "Project"):
            bare_fp = strip_paren(r["canonical_name"])
            for seg in bare_fp.split(" - ")[1:]:
                seg = seg.strip()
                if re.match(r"^(khu công nghiệp|kcn|khu chế xuất|khu kinh tế)\b", seg, re.I):
                    pk = key(seg)
                    pid = proj_by_key.get(pk) or ("proj:" + slug(seg))
                    proj_by_key[pk] = pid
                    G.upsert_node(pid, "Project", seg, subtype="IndustrialPark")
                    if pid != rid:
                        G.upsert_edge(rid, "part_of", pid, "rule", 0.88, "pattern 'Facility - IndustrialPark'")
                        stats["facility_part_of_project"] += 1
                    break
                if ORG_NAME.match(seg):
                    ok = key(seg)
                    oid = G.alias_to_id.get(("Organization", ok)) or f"org:{slug(seg)}"
                    G.upsert_node(oid, "Organization", seg, subtype="Company")
                    G.upsert_edge(oid, "operates", rid, "rule", 0.86, "pattern 'Facility - Operating Org'")
                    stats["org_operates_facility"] += 1
                    break
            else:
                sf = SUB_FACILITY_RE.match(bare_fp)
                if sf and label == "Facility":
                    par_name = sf.group("parent").strip()
                    if key(par_name) != key(bare_fp):
                        fk = key(par_name)
                        fid = fac_by_key.get(fk) or ("fac:" + slug(par_name))
                        fac_by_key[fk] = fid
                        G.upsert_node(fid, "Facility", par_name, subtype="Factory" if "nhà máy" in fk else "Facility")
                        if fid != rid:
                            G.upsert_edge(rid, "part_of", fid, "rule", 0.84, "pattern 'Sub-unit of parent facility'")
                            stats["facility_part_of_facility"] += 1

        # 5. Description Rule-based NLP Extraction (0 LLM cost)
        if r["_full_desc"]:
            dex = extract_from_description(rid, label, r["canonical_name"], r["_full_desc"])
            for dn in dex["nodes"]:
                G.upsert_node(dn["id"], dn["label"], dn["name"], **(dn.get("props") or {}))
            for de in dex["edges"]:
                G.upsert_edge(de["from"], de["type"], de["to"], de["source"], de["confidence"], de["evidence"], **(de.get("props") or {}))
                stats[f"desc_rule:{de['type']}"] += 1

            # 6. Optional Controlled LLM Extraction (`--enable-llm`)
            if llm_engine:
                lex_out = llm_engine.extract_for_entity(rid, label, r["canonical_name"], r["_full_desc"])
                for ln in lex_out["nodes"]:
                    G.upsert_node(ln["id"], ln["label"], ln["name"], **(ln.get("props") or {}))
                for le in lex_out["edges"]:
                    G.upsert_edge(le["from"], le["type"], le["to"], le["source"], le["confidence"], le["evidence"], **(le.get("props") or {}))

    # Same outlet written twice ('Kichi Kichi - Times City' / '… (Quận Hai Bà Trưng)'): same name + same mall, or same
    # name head + same numbered address, is one place. A mall sits in one district, so conflicting district labels
    # are noise: the majority wins, and on a tie only the province is kept (no guess).
    loc_of = {s_: d_ for s_, t_, d_ in G.edges if t_ == "located_in"}
    up_of = {s_: d_ for s_, t_, d_ in G.edges if t_ == "part_of_region"}
    has_addr = {s_ for s_, t_, _ in G.edges if t_ == "has_address"}

    def district_of(nid):
        loc = loc_of.get(nid)
        lvl = G.nodes.get(loc, {}).get("properties", {}).get("level")
        return loc if lvl == "district" else up_of.get(loc) if lvl == "ward" else None

    anchored = defaultdict(list)
    for s_, t_, d_ in list(G.edges):
        if t_ in ("operates_in", "has_address") and G.nodes[s_]["labels"][0] == "Organization":
            nm = strip_paren(G.nodes[s_]["properties"]["name"])
            anchored[(d_, key(nm) if t_ == "operates_in" else key(nm.split(" - ")[0]))].append(s_)
    outlet_into = {}
    for ids in anchored.values():
        ids = [i for i in dict.fromkeys(ids) if i not in outlet_into]
        if len(ids) < 2:
            continue
        votes = Counter(district_of(i) for i in ids if district_of(i)).most_common(2)
        best = votes[0][0] if votes and (len(votes) == 1 or votes[0][1] > votes[1][1]) else None
        keep = max(ids, key=lambda i: (district_of(i) == best, i in has_addr, -len(G.nodes[i]["properties"]["name"])))
        for i in ids:
            if i != keep:
                outlet_into[i] = keep
        if best is None and district_of(keep):           # tie between districts: fall back to the province
            prov = up_of.get(district_of(keep))
            G.edges.pop((keep, "located_in", loc_of[keep]), None)
            G.single_out_index.pop((keep, "located_in"), None)
            G.upsert_edge(keep, "located_in", prov, "rule", 0.85, "outlet district labels conflict; province only")
            G.nodes[keep]["properties"]["district_conflict"] = "same outlet listed under different districts"
            stats["outlet_district_conflict_province_only"] += 1
    G.merge_nodes(outlet_into)
    stats["outlet_merged_same_mall_or_address"] = len(outlet_into)

    # P4: De-fragment non-outlet corporate/startup variants onto canonical existing Organization nodes
    # Strict guard: NEVER collapse distinct local shops whose parenthesis is a geographic disambiguator across provinces!
    loc_curr = {s_: d_ for s_, t_, d_ in G.edges if t_ == "located_in"}
    up_curr = {s_: d_ for s_, t_, d_ in G.edges if t_ == "part_of_region"}

    def prov_of_node(nid):
        cur = loc_curr.get(nid)
        while cur and G.nodes.get(cur, {}).get("properties", {}).get("level") in ("ward", "district"):
            cur = up_curr.get(cur)
        return cur if (cur and G.nodes.get(cur, {}).get("properties", {}).get("level") == "province") else None

    outlet_srcs = {s_ for s_, t_, _ in G.edges if t_ in ("operates_in", "has_address", "branch_of")}
    canonical_corps = {}
    for nid, n in G.nodes.items():
        if n["labels"][0] == "Organization" and nid not in outlet_srcs:
            nm = n["properties"]["name"]
            if "(" not in nm and "/" not in nm and len(key(nm)) >= 6 and key(nm) not in GENERIC_WORDS:
                # Only allow corporate legal entities, seeded groups, or nodes with rich descriptions/aliases as merge targets
                if ORG_NAME.match(nm) or nid.startswith("org:") or n["properties"].get("description") or n["properties"].get("aliases"):
                    canonical_corps.setdefault(key(nm), nid)
                    for al in n["properties"].get("aliases") or []:
                        if len(key(al)) >= 6:
                            canonical_corps.setdefault(key(al), nid)

    candidates_for_target = defaultdict(list)
    for nid, n in list(G.nodes.items()):
        if n["labels"][0] != "Organization" or nid in outlet_srcs:
            continue
        nm = n["properties"]["name"]
        cand_keys = []
        pm = TRAIL_PAREN.search(nm)
        if pm:
            p_inside = pm.group(1).strip()
            # Only strip parenthesis if it is NOT a multi-part district/province disambiguator, OR it's a single-HQ corporate entity
            is_geo_paren = bool(province_of(p_inside.split(",")[-1].strip()))
            if not is_geo_paren or ORG_NAME.match(nm) or n["properties"].get("description"):
                cand_keys.append(key(strip_paren(nm)))
        if "/" in nm:
            for part in nm.split("/"):
                pt = key(strip_paren(part))
                if pt:
                    cand_keys.append(pt)
                    if len(pt.split()[0]) >= 7:
                        cand_keys.append(pt.split()[0])
        for ck in filter(None, cand_keys):
            target_id = canonical_corps.get(ck)
            if target_id and target_id != nid:
                mst_a = n["properties"].get("tax_code")
                mst_b = G.nodes[target_id]["properties"].get("tax_code")
                pa, pb = prov_of_node(nid), prov_of_node(target_id)
                if (mst_a and mst_b and mst_a != mst_b) or (pa and pb and pa != pb):
                    continue
                candidates_for_target[target_id].append((nid, pa))
                break

    corp_into = {}
    for target_id, items in candidates_for_target.items():
        distinct_provs = {pa for _, pa in items if pa}
        pb = prov_of_node(target_id)
        if pb:
            distinct_provs.add(pb)
        # If multiple provinces appear, these are regional branches/namesakes, NOT one single entity!
        if len(distinct_provs) <= 1:
            for nid, _ in items:
                if target_id not in corp_into:
                    corp_into[nid] = target_id
    if corp_into:
        G.merge_nodes(corp_into)
        stats["corporate_variants_merged"] = len(corp_into)

    # ProductionArea -produces-> SpecialtyProduct of the same crop in the same place
    # ('Vùng vải thiều Lục Ngạn' -> 'Chỉ dẫn địa lý vải thiều Lục Ngạn'). Same province required; when both
    # sit at district level the districts must match too (xoài Mai Sơn is not xoài Yên Châu).
    loc_of = {s_: d_ for s_, t_, d_ in G.edges if t_ == "located_in"}
    up_of = {s_: d_ for s_, t_, d_ in G.edges if t_ == "part_of_region"}

    def place(nid):
        loc = loc_of.get(nid)
        lvl = G.nodes.get(loc, {}).get("properties", {}).get("level")
        return (up_of.get(loc) if lvl == "district" else loc), (loc if lvl == "district" else None)

    specialties = [(nid, f" {key(n['properties']['name'])} ", place(nid)) for nid, n in G.nodes.items()
                   if n["labels"][0] == "Product" and n["properties"].get("subtype") == "SpecialtyProduct" and nid in loc_of]
    for nid, n in list(G.nodes.items()):
        crop = n["properties"].get("crop") if n["labels"][0] == "ProductionArea" else None
        if not crop:
            continue
        (prov, dist), ck = place(nid), f" {key(crop)} "
        for pid, pname, (pprov, pdist) in specialties:
            if ck in pname and prov == pprov and not (dist and pdist and dist != pdist):
                G.upsert_edge(nid, "produces", pid, "rule", 0.80, f"same crop '{crop}' and place")
                stats["production_area_linked_to_specialty"] += 1

    # Same person under a short and a long name ('Sơn Tùng' / 'Sơn Tùng M-TP'): fold when the long name
    # extends the short one, is not a pair ('Hari Won - Trấn Thành'), and both share a graph neighbour
    # (category, brand). 'Lê Thị Hồng' vs 'Lê Thị Hồng Nhung' share nothing, so they stay apart.
    nbrs = defaultdict(set)
    for s_, t_, d_ in G.edges:
        if G.nodes.get(s_, {}).get("labels", [""])[0] == "Person":
            nbrs[s_].add((t_, d_))
    people = defaultdict(list)
    for nid, n in G.nodes.items():
        if n["labels"][0] == "Person":
            people[key(n["properties"]["name"])].append(nid)
    merged_into = {}
    for kl in sorted(people, key=len, reverse=True):          # longest names first, so a kept node is never folded later
        toks = kl.split()
        for long_id in people[kl]:
            if long_id in merged_into or re.search(r"\s[-&,/]\s|\svà\s", G.nodes[long_id]["properties"]["name"]):
                continue
            for n_tok in range(len(toks), 1, -1):              # the name itself, then shorter prefixes of >= 2 words
                ks = " ".join(toks[:n_tok])
                for short_id in people.get(ks, []):
                    if short_id == long_id or short_id in merged_into:
                        continue
                    extra = G.nodes[long_id]["properties"]["name"].split()[n_tok:]
                    # 'Nguyễn Thị Vân' + 'Anh' is another person; only a stage tag ('M-TP', 'BTS') extends a name
                    if ks != kl and not all(re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]+", t) for t in extra):
                        continue
                    shared = nbrs[long_id] & nbrs[short_id]
                    if ks == kl:   # identical names: two footballers called 'Nguyễn Văn Hùng' share a category, not a person
                        shared = {e for e in shared if e[0] != "in_category"}
                    if shared:
                        merged_into[short_id] = long_id
    G.merge_nodes(merged_into)
    stats["person_merged_by_name_and_neighbour"] = len(merged_into)

    # Person '(X)' links, resolved once every Organization/Brand exists
    by_key = defaultdict(dict)
    for nid, n in G.nodes.items():
        by_key[n["labels"][0]].setdefault(key(n["properties"]["name"]), nid)
    ad_names = {key(b) for _, b, ads in person_links if ads}

    def known_brand(k):
        return by_key["Brand"].get(k) or (k if k in ad_names else None)

    for pid, bname, in_ads in person_links:
        pid, k = merged_into.get(pid, pid), key(bname)
        if province_of(bname) or gaz.known_district(bname):
            continue           # 'Mẹ Việt Nam Anh hùng X (Đồng Nai)': a place, not an employer or a brand
        if not in_ads:     # '(Tinhvan)' under software outsourcing = employer, not an endorsement
            oid = by_key["Organization"].get(k) or G.alias_to_id.get(("Organization", k))
            if oid:
                G.upsert_edge(pid, "works_for", oid, "rule", 0.80, "pattern 'Name (Org)', non-advertising taxonomy")
            continue
        toks = k.split()
        # 'Mascara Maybelline' / 'Acecook Hảo Hảo' -> the shortest known brand at the end of the name
        cut = next((i for i in range(len(toks) - 1, 0, -1) if known_brand(" ".join(toks[i:]))), None)
        target = bname if cut is None else " ".join(bname.split()[cut:])
        bid = by_key["Brand"].get(key(target)) or ensure_brand_hierarchy(target)
        by_key["Brand"].setdefault(key(target), bid)
        if cut is not None:
            owner = by_key["Organization"].get(" ".join(toks[:cut]))
            if owner:
                G.upsert_edge(bid, "brand_of", owner, "rule", 0.80, f"'{bname}' = owner + brand")
        G.upsert_edge(pid, "endorses", bid, "rule", 0.88, "pattern 'Name (Brand)', advertising taxonomy")

    # Link verified seed edges (connecting canonical seed nodes + real dataset nodes)
    alias_links = {}
    for target_alias_id, cand_names in (seed_data.get("link_existing_by_name") or {}).items():
        matched = None
        for cname in cand_names:
            for lb in ("Project", "Organization", "Brand", "Event"):
                hit = G.alias_to_id.get((lb, key(cname)))
                if hit:
                    matched = hit
                    break
            if matched:
                break
        if matched:
            alias_links[target_alias_id] = matched
        elif target_alias_id not in G.nodes:
            lb = "Project" if target_alias_id.startswith("proj:") else "Organization"
            G.upsert_node(target_alias_id, lb, cand_names[0])

    # Ensure brand targets referenced by seed exist
    for se in seed_data.get("edges", []):
        for ep_key in ("from", "to"):
            eid = se[ep_key]
            if eid.startswith("brand:") and eid not in G.nodes:
                b_disp = eid.split(":", 1)[1].replace("-", " ").title()
                G.upsert_node(eid, "Brand", b_disp)

    for se in seed_data.get("edges", []):
        s_id = alias_links.get(se["from"], se["from"])
        d_id = alias_links.get(se["to"], se["to"])
        G.upsert_edge(
            s_id, se["type"], d_id, "seed_verified", se["confidence"], se["evidence"],
            source_url=se.get("source_url"), **(se.get("props") or {}),
        )

    # Global Ontology Validation (Cardinality + DAG Cycle Elimination)
    global_rejected = validator.enforce_global_constraints(G.nodes, G.edges)
    G.rejected.extend(global_rejected)

    # Export Deliverables
    nodes_list = list(G.nodes.values())
    rels_list = [
        {"id": f"rel:{i}", "type": t, "start": s, "end": d, "properties": p}
        for i, ((s, t, d), p) in enumerate(G.edges.items())
    ]

    with open(os.path.join(args.out_dir, "nodes.json"), "w", encoding="utf-8") as f:
        json.dump(nodes_list, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(args.out_dir, "relationships.json"), "w", encoding="utf-8") as f:
        json.dump(rels_list, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(args.out_dir, "rejected_edges.jsonl"), "w", encoding="utf-8") as f:
        for rej in G.rejected:
            f.write(json.dumps(rej, ensure_ascii=False) + "\n")

    located_entities = {s for (s, t, _) in G.edges if t in ("located_in", "held_in")}
    geo_entity_ids = [nid for nid, n in G.nodes.items() if n["labels"][0] in GEO_LABELS]

    meta = {
        "run_id": run_id,
        "mode": "incremental_upsert" if is_incremental else "full_build",
        "elapsed_seconds": round(time.time() - t0, 2),
        "llm_enabled": bool(args.enable_llm),
        "llm_stats": dict(llm_engine.stats) if llm_engine else {"api_calls": 0},
        "total_nodes": len(nodes_list),
        "total_relationships": len(rels_list),
        "rejected_count": len(G.rejected),
        "dropped_non_entities_by_reason": dict(drop_reasons),
        "enrichment_stats": dict(enricher.stats),
        "pipeline_counters": dict(stats),
        "spatial_coverage_on_geo_entities": round(
            sum(1 for nid in geo_entity_ids if nid in located_entities) / max(len(geo_entity_ids), 1), 4
        ),
        "nodes_by_domain": dict(Counter(n["properties"]["domain"] for n in nodes_list)),
        "nodes_by_label": dict(Counter(n["labels"][0] for n in nodes_list)),
        "relationships_by_type": dict(Counter(r["type"] for r in rels_list)),
        "relationships_by_source": dict(Counter(r["properties"]["source"] for r in rels_list)),
        "relationships_by_status": dict(Counter(r["properties"]["status"] for r in rels_list)),
    }
    with open(os.path.join(args.out_dir, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    export_sample_subgraph(
        G.nodes, rels_list, validator.spec, meta, os.path.join(args.out_dir, "graph_export_sample.json")
    )
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return meta


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Build or incrementally update the Multi-Domain Knowledge Graph.")
    ap.add_argument("--input-jsonl", default=os.path.join(os.path.dirname(ROOT), "data", "branch_E.jsonl"))
    ap.add_argument("--poi-company-csv", default=os.path.join(os.path.dirname(ROOT), "data", "branch_E_with_poi_company_fuzzy_strict.csv"))
    ap.add_argument("--poi-sqlite", default=os.path.join(os.path.dirname(ROOT), "data", "poi_data", "vn_places_offline.db"))
    ap.add_argument("--old-prov-csv", default=os.path.join(os.path.dirname(ROOT), "data", "cong_du_lieu_63_tinh_cu-v3.csv"))
    ap.add_argument("--new-prov-csv", default=os.path.join(os.path.dirname(ROOT), "data", "cong_du_lieu_34_tinh_moi-v3.csv"))
    ap.add_argument("--ontology", default=os.path.join(REPO_ROOT, "shared", "ontology", "ontology.json"))
    ap.add_argument("--vn-admin-dir", default=os.path.join(REPO_ROOT, "shared", "gazetteer", "vn_admin"))
    ap.add_argument("--brands-csv", default=os.path.join(REPO_ROOT, "shared", "gazetteer", "brands.csv"))
    ap.add_argument("--seed", default=os.path.join(REPO_ROOT, "shared", "seed", "verified_seed.json"))
    ap.add_argument("--out-dir", default=os.path.join(REPO_ROOT, "outputs", "rule_graph"))
    ap.add_argument("--existing-export", default=None, help="Existing export folder for incremental upsert mode")
    ap.add_argument("--incremental-jsonl", default=None, help="Delta JSONL records to upsert into existing graph")
    ap.add_argument("--enable-llm", action="store_true", help="Opt-in controlled LLM extraction on rich descriptions")
    ap.add_argument("--llm-api-base", default=None)
    ap.add_argument("--llm-model", default="gpt-4o-mini")
    ap.add_argument("--llm-max-records", type=int, default=100)
    return ap.parse_args(argv)


if __name__ == "__main__":
    run_pipeline(parse_args())
