"""Rule-based NLP relationship & location extractor on Vietnamese descriptions and legal/notary office names."""
import re
from ner_gazetteer import key, province_of, slug, split_admin, strip_paren

NON_PERSON_VPLS = {
    "quốc", "tế", "thành", "phố", "công", "lý", "châu", "á", "đông", "tây", "nam", "bắc", "việt", "tín",
    "luật", "sư", "đoàn", "liên", "danh", "hợp", "thái", "bình", "dương", "thăng", "long", "sài", "gòn",
    "hà", "nội", "đà", "nẵng", "miền", "trung", "tâm", "pháp", "định", "gia", "bảo", "nghĩa", "chứng",
    "nhân", "dân", "hưng", "thịnh", "vượng", "phát", "đạt", "an", "minh", "trí", "đức", "tâm", "số",
    "phòng", "chi", "nhánh",
}

VN_SURNAMES = {
    "nguyễn", "trần", "lê", "phạm", "hoàng", "huỳnh", "phan", "vũ", "võ", "đặng", "bùi", "đỗ", "hồ",
    "ngô", "dương", "lý", "đinh", "đoàn", "lương", "trương", "trịnh", "đào", "mai", "cao", "lâm",
    "hà", "tạ", "phùng", "tô", "vương", "kiều", "quách", "tống", "châu", "diệp", "lưu", "từ", "đàm",
}

LEGAL_HEAD_RE = re.compile(
    r"(?i)^(?P<kind>văn phòng luật sư|văn phòng công chứng|công ty luật(?:\s+tnhh)?)\s+"
    r"(?P<name>[A-ZĐÀ-Ỹ][\wÀ-ỹ]+(?:\s+[A-ZĐÀ-Ỹ][\wÀ-ỹ]+){2,3})$"
)

SHARE_PCT_RE = re.compile(
    r"(?P<holder>Vingroup|Tập đoàn Vingroup|Masan|FPT)\s+(?:góp|nắm(?:\s+giữ)?(?:\s+khoảng)?|sở hữu)\s+"
    r"(?P<pct>\d{1,3}(?:[.,]\d{1,2})?)\s*%",
    re.I,
)
ACQUIRED_RE = re.compile(
    r"(?P<buyer>Nvidia|Masan(?:\s+Group)?|Tập đoàn Masan|WinCommerce|Thaco|Jollibee)\s+"
    r"(?:đã\s+)?mua lại(?:\s+vào)?(?:\s+tháng)?\s*(?P<date>\d{1,2}/\d{4}|\d{4})?",
    re.I,
)
FOUNDED_BY_PERSON_RE = re.compile(
    r"do\s+(?:doanh nhân|ông|bà|nhà sáng lập|bếp trưởng|Chủ tịch(?:\s+Tập đoàn\s+Vingroup)?)\s+"
    r"(?P<person>[A-ZĐÀ-Ỹ][\wÀ-ỹ]+(?:\s+[A-ZĐÀ-Ỹ][\wÀ-ỹ]+){1,3})\s+(?:sáng lập|thành lập)",
)
CREATED_BY_CHAIRMAN_RE = re.compile(
    r"thành lập(?:\s+ngày\s+(?P<date>\d{1,2}/\d{1,2}/\d{4}))?\s+bởi\s+"
    r"(?P<role>Chủ tịch(?:\s+HĐQT)?)\s+(?P<org>Tập đoàn\s+[A-ZĐÀ-Ỹ][\wÀ-ỹ]+)\s+"
    r"(?P<person>[A-ZĐÀ-Ỹ][\wÀ-ỹ]+(?:\s+[A-ZĐÀ-Ỹ][\wÀ-ỹ]+){1,3})"
)
SCIENTIFIC_LEAD_RE = re.compile(
    r"(?:với|do)\s+(?P<honorific>GS\.|PGS\.|TS\.)\s*(?P<person>[A-ZĐÀ-Ỹ][\wÀ-ỹ]+(?:\s+[A-ZĐÀ-Ỹ][\wÀ-ỹ]+){1,3})"
    r"(?:\s*\([^)]+\))?\s*(?:làm\s+(?P<role>Giám đốc(?:\s+khoa học)?|Viện trưởng)|[–\-]\s*cựu)"
)
LOCATED_IN_URBAN_RE = re.compile(
    r"(?:trong|tại(?:\s+tầng\s+[A-Z0-9]+\s*(?:của)?)?)\s+"
    r"(?P<kind>khu đô thị|đại đô thị|khu phức hợp|khu thương mại(?:\s+ngầm)?|trung tâm thương mại|tttm)?\s*"
    r"(?P<proj>(?:Vinhomes|Vincom(?:\s+(?:Mega\s+Mall|Plaza|Center))?|Times City|Royal City|Phú Quốc United Center)"
    r"(?:\s+[A-ZĐÀ-Ỹa-zà-ỹ0-9][\wÀ-ỹ]*){0,4})",
    re.I,
)
VINCOM_OPERATED_RE = re.compile(r"thuộc\s+(?:hệ thống|dòng\s+[\w\s]+của)\s+Vincom Retail", re.I)
INVESTED_BY_RE = re.compile(r"do\s+(?P<inv>Tập đoàn Vingroup|Vingroup|Sun Group|Masan Group|Becamex)\s+đầu tư", re.I)
MANAGED_PARTNER_RE = re.compile(
    r"do\s+(?P<inv>Vingroup|Tập đoàn Vingroup)\s+đầu tư,\s*"
    r"(?P<partner>[A-Z][\w]+(?:\s+[A-Z][\w]+){1,4})\s+quản lý"
)
DESC_GEO_CLAUSE_RE = re.compile(
    r"(?:tọa lạc tại|đặt tại|nằm tại|nằm ở|thuộc)\s+(?P<clause>[^.;\n]{6,140})"
)


def extract_lawyer_person(canonical_name: str) -> tuple[str, str, str] | None:
    """Extracts (person_id, full_name, role_title) from legal or notary office names."""
    bare = strip_paren(canonical_name).split(" - ")[0].strip()
    m = LEGAL_HEAD_RE.match(bare)
    if not m:
        return None
    full_name = m.group("name").strip()
    toks = [t.casefold() for t in full_name.split()]
    if toks[0] not in VN_SURNAMES:
        return None
    if any(t in {"quốc", "thành", "công", "luật", "số", "chi", "liên", "đoàn", "chứng"} for t in toks[1:]):
        return None
    if all(t in NON_PERSON_VPLS for t in toks[1:]):
        return None
    kind = m.group("kind").lower()
    role = "Trưởng văn phòng công chứng" if "công chứng" in kind else ("Giám đốc công ty luật" if "công ty" in kind else "Trưởng văn phòng luật sư")
    return f"person:{slug(full_name)}", full_name, role


def extract_geo_from_description(text: str) -> dict | None:
    """Parses administrative location (province, district, ward, raw_address) from description text when missing in name."""
    if not text or len(text) < 20:
        return None
    for m in DESC_GEO_CLAUSE_RE.finditer(text):
        clause = m.group("clause").strip()
        segs = [s.strip(" ,.") for s in clause.split(",") if s.strip(" ,.")]
        prov = None
        prov_idx = -1
        for i in range(len(segs) - 1, -1, -1):
            if key(segs[i]) in ("việt nam", "viet nam"):
                continue
            p = province_of(segs[i])
            if p:
                prov = p
                prov_idx = i
                break
        if not prov:
            continue
        dist_raw, ward_raw, raw_addr = "", "", ""
        for seg in segs[:prov_idx]:
            sp = split_admin(seg)
            if sp:
                if sp[0] == "district" and not dist_raw:
                    dist_raw = seg
                elif sp[0] == "ward" and not ward_raw:
                    ward_raw = seg
            elif not raw_addr and any(ch.isdigit() for ch in seg):
                raw_addr = seg
        return {
            "province": prov,
            "district_raw": dist_raw,
            "ward_raw": ward_raw,
            "raw_address": raw_addr,
            "evidence": m.group(0)[:160],
        }
    return None


def extract_from_description(entity_id: str, entity_label: str, canonical_name: str, text: str) -> dict:
    """Returns {'nodes': [...], 'edges': [...]} extracted deterministically from `text`."""
    nodes, edges = [], []
    if not text or len(text.strip()) < 25:
        return {"nodes": nodes, "edges": edges}

    # 1. Created by Chairman <Org> <Person>
    m = CREATED_BY_CHAIRMAN_RE.search(text)
    if m:
        person_name = m.group("person").strip()
        role = m.group("role").strip()
        org_name = m.group("org").strip()
        pid = f"person:{slug(person_name)}"
        oid = "org:vingroup" if "vingroup" in key(org_name) else f"org:{slug(org_name)}"
        nodes.append({"id": pid, "label": "Person", "name": person_name, "props": {"subtype": "Executive"}})
        nodes.append({"id": oid, "label": "Organization", "name": org_name, "props": {"subtype": "Group"}})
        snippet = m.group(0)[:180]
        edges.append({
            "from": pid, "type": "holds_position", "to": oid,
            "source": "desc_rule", "confidence": 0.95, "evidence": snippet,
            "props": {"role": role},
        })
        if entity_label in ("Organization", "Brand"):
            edges.append({
                "from": entity_id, "type": "founded_by", "to": pid,
                "source": "desc_rule", "confidence": 0.94, "evidence": snippet,
                "props": {"valid_from": m.group("date")} if m.group("date") else {},
            })

    # 2. Founded by Person
    for fm in FOUNDED_BY_PERSON_RE.finditer(text):
        person_name = fm.group("person").strip()
        pid = f"person:{slug(person_name)}"
        nodes.append({"id": pid, "label": "Person", "name": person_name, "props": {"subtype": "Founder"}})
        if entity_label in ("Organization", "Brand"):
            edges.append({
                "from": entity_id, "type": "founded_by", "to": pid,
                "source": "desc_rule", "confidence": 0.90, "evidence": fm.group(0)[:180],
                "props": {},
            })

    # 3. Scientific / Executive Lead
    for sm in SCIENTIFIC_LEAD_RE.finditer(text):
        person_name = sm.group("person").strip()
        role = (sm.group("role") or "Lãnh đạo nghiên cứu").strip()
        pid = f"person:{slug(person_name)}"
        nodes.append({
            "id": pid, "label": "Person", "name": person_name,
            "props": {"subtype": "Researcher", "role_summary": f"{sm.group('honorific')} {person_name}"},
        })
        if entity_label == "Organization":
            edges.append({
                "from": pid, "type": "holds_position", "to": entity_id,
                "source": "desc_rule", "confidence": 0.90, "evidence": sm.group(0)[:180],
                "props": {"role": role},
            })

    # 4. Equity Ownership share_pct
    for om in SHARE_PCT_RE.finditer(text):
        holder = om.group("holder")
        pct = float(om.group("pct").replace(",", "."))
        if 0.0 < pct <= 100.0 and entity_label in ("Organization", "Project", "Facility", "Brand"):
            hid = "org:vingroup" if "vingroup" in key(holder) else (
                "org:masan-group" if "masan" in key(holder) else "org:fpt"
            )
            hname = "Tập đoàn Vingroup" if hid == "org:vingroup" else ("Masan Group" if hid == "org:masan-group" else "Tập đoàn FPT")
            nodes.append({"id": hid, "label": "Organization", "name": hname, "props": {"subtype": "Group"}})
            edges.append({
                "from": hid, "type": "owns", "to": entity_id,
                "source": "desc_rule", "confidence": 0.92, "evidence": om.group(0)[:180],
                "props": {"share_pct": pct},
            })

    # 5. M&A Acquisition
    header_and_text = f"{canonical_name}. {text}"
    am = ACQUIRED_RE.search(header_and_text)
    if am and entity_label in ("Organization", "Brand"):
        buyer = am.group("buyer").strip()
        bid = "org:masan-group" if "masan" in key(buyer) else (
            "org:wincommerce" if "wincommerce" in key(buyer) else f"org:{slug(buyer)}"
        )
        if bid != entity_id:
            nodes.append({"id": bid, "label": "Organization", "name": buyer, "props": {"subtype": "Company"}})
            dt = am.group("date")
            if dt and "/" in dt:
                mm, yyyy = dt.split("/")
                dt = f"{yyyy}-{int(mm):02d}"
            edges.append({
                "from": bid, "type": "acquired", "to": entity_id,
                "source": "desc_rule", "confidence": 0.92, "evidence": am.group(0)[:180],
                "props": {"valid_from": dt} if dt else {},
            })

    # 6. Investment, Mall Operation & Management Partnership
    pm = MANAGED_PARTNER_RE.search(text)
    if pm:
        partner_name = pm.group("partner").strip()
        part_id = f"org:{slug(partner_name)}"
        nodes.append({"id": "org:vingroup", "label": "Organization", "name": "Tập đoàn Vingroup", "props": {"subtype": "Group"}})
        nodes.append({"id": part_id, "label": "Organization", "name": partner_name, "props": {"subtype": "Group"}})
        edges.append({
            "from": "org:vingroup", "type": "partner_of", "to": part_id,
            "source": "desc_rule", "confidence": 0.90, "evidence": pm.group(0)[:180],
            "props": {"role": "Đối tác đầu tư - quản lý khách sạn"},
        })

    if entity_label == "Project" and VINCOM_OPERATED_RE.search(text):
        nodes.append({"id": "org:vincom-retail", "label": "Organization", "name": "Vincom Retail", "props": {"subtype": "Company"}})
        edges.append({
            "from": "org:vincom-retail", "type": "operates", "to": entity_id,
            "source": "desc_rule", "confidence": 0.94, "evidence": VINCOM_OPERATED_RE.search(text).group(0)[:160],
            "props": {},
        })

    im = INVESTED_BY_RE.search(text)
    if im and entity_label in ("Organization", "Project", "Facility"):
        inv = im.group("inv").strip()
        iid = "org:vingroup" if "vingroup" in key(inv) else (
            "org:masan-group" if "masan" in key(inv) else f"org:{slug(inv)}"
        )
        iname = "Tập đoàn Vingroup" if iid == "org:vingroup" else inv
        if iid != entity_id:
            nodes.append({"id": iid, "label": "Organization", "name": iname, "props": {"subtype": "Group"}})
            edges.append({
                "from": iid, "type": "invests_in", "to": entity_id,
                "source": "desc_rule", "confidence": 0.90, "evidence": im.group(0)[:180],
                "props": {},
            })

    # 7. Operates inside Urban Area / Mall mentioned in description
    if entity_label == "Organization":
        um = LOCATED_IN_URBAN_RE.search(text)
        if um:
            proj_raw = um.group("proj").strip(" ,.;()")
            pk = key(proj_raw)
            if pk in ("times city", "vinhomes times city"):
                pid, pname, sub = "proj:times-city", "Times City", "UrbanArea"
            elif "vincom mega mall times city" in pk or "vincom times city" in pk:
                pid, pname, sub = "proj:vincom-times-city", "Vincom Mega Mall Times City", "Mall"
            elif "vinhomes smart city" in pk:
                pid, pname, sub = "proj:vinhomes-smart-city", "Vinhomes Smart City", "UrbanArea"
            elif "vinhomes ocean park" in pk:
                pid, pname, sub = "proj:vinhomes-ocean-park", "Vinhomes Ocean Park", "UrbanArea"
            elif "vinhomes central park" in pk:
                pid, pname, sub = "proj:vinhomes-central-park", "Vinhomes Central Park", "UrbanArea"
            else:
                pid, pname, sub = f"proj:{slug(proj_raw)}", proj_raw, ("Mall" if "vincom" in pk else "Complex")
            if pid != entity_id:
                nodes.append({"id": pid, "label": "Project", "name": pname, "props": {"subtype": sub}})
                edges.append({
                    "from": entity_id, "type": "operates_in", "to": pid,
                    "source": "desc_rule", "confidence": 0.88, "evidence": um.group(0)[:180],
                    "props": {},
                })

    return {"nodes": nodes, "edges": edges}
