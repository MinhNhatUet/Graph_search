"""Link FPT nodes in fpt/data to Wikidata & Wikipedia and fetch text/facts."""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
DATA_DIR = HERE / "data"
UA = "BuildGraphFPT/1.0 (https://github.com/stair-lab/kg-gen)"

# Known exact Wikidata QIDs and/or Wikipedia titles for FPT ecosystem entities.
# All labels, descriptions, structured claims, and text extracts are fetched live from Wikidata/Wikipedia.
WIKIDATA_PROFILES: dict[str, dict] = {
    "fpt_corp": {
        "qid": "Q610241",
        "viwiki": "Tập đoàn FPT",
        "enwiki": "FPT Corporation",
    },
    "fpt_software": {
        "qid": "Q25230564",
        "viwiki": None,
        "enwiki": "FPT Software",
    },
    "fpt_retail": {
        "qid": "Q109438508",
        "viwiki": "FPT Retail",
        "enwiki": None,
    },
    "fpt_long_chau": {
        "qid": "Q128095886",
        "viwiki": "Nhà thuốc Long Châu",
        "enwiki": None,
    },
    "fpt_shop": {
        "qid": None,
        "parent_qid": "Q109438508",
        "viwiki": "FPT Shop",
        "enwiki": None,
    },
    "fpt_telecom": {
        "qid": None,
        "parent_qid": "Q610241",
        "viwiki": "FPT Telecom",
        "enwiki": None,
    },
    "fpt_play": {
        "qid": "Q126049899",
        "viwiki": "FPT Play",
        "enwiki": None,
    },
    "fpt_university": {
        "qid": "Q610220",
        "viwiki": "Trường Đại học FPT",
        "enwiki": "FPT University",
    },
    "fpt_education": {
        "qid": "Q109434090",
        "viwiki": "Tổ chức Giáo dục FPT",
        "enwiki": None,
    },
    "sendo": {
        "qid": "Q20984297",
        "viwiki": None,
        "enwiki": "Sendo.vn",
    },
}

# Property labels for structured Wikidata claims we extract
PROP_NAMES = {
    "P31": "instance_of",
    "P571": "inception",
    "P112": "founded_by",
    "P169": "ceo",
    "P159": "headquarters",
    "P17": "country",
    "P452": "industry",
    "P749": "parent_organization",
    "P355": "subsidiaries",
    "P127": "owned_by",
    "P856": "official_website",
    "P1128": "employees",
    "P249": "ticker_symbol",
    "P414": "stock_exchange",
}

NOISE_RE = re.compile(
    r"\biCandy\b|Căng tin|Canteen|Trees Tea & Coffee|Omely|Tiệm Chay RAGAI|Highlands Coffee",
    re.I,
)


def fetch_json(url: str, retries: int = 3) -> dict:
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt < retries - 1:
                wait = int(e.headers.get("Retry-After", 2)) + attempt
                time.sleep(wait)
                continue
            raise


def fetch_wikidata_entities(qids: list[str]) -> dict[str, dict]:
    """Batch-fetch Wikidata entities + labels for referenced QIDs."""
    if not qids:
        return {}
    url = "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(
        {
            "action": "wbgetentities",
            "ids": "|".join(qids),
            "languages": "vi|en",
            "props": "labels|descriptions|aliases|claims|sitelinks",
            "format": "json",
        }
    )
    entities = fetch_json(url).get("entities", {})

    # Collect referenced QIDs from claims so we can resolve their human-readable labels
    ref_qids: set[str] = set()
    for ent in entities.values():
        for pid in PROP_NAMES:
            for claim in ent.get("claims", {}).get(pid, []):
                dv = claim.get("mainsnak", {}).get("datavalue", {})
                if dv.get("type") == "wikibase-entityid":
                    ref_qids.add(dv["value"]["id"])

    ref_labels: dict[str, str] = {}
    ref_list = sorted(ref_qids - set(qids))
    for i in range(0, len(ref_list), 50):
        batch = ref_list[i : i + 50]
        r_url = "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(
            {
                "action": "wbgetentities",
                "ids": "|".join(batch),
                "languages": "vi|en",
                "props": "labels",
                "format": "json",
            }
        )
        r_ents = fetch_json(r_url).get("entities", {})
        for rqid, rent in r_ents.items():
            lbls = rent.get("labels", {})
            val = (lbls.get("vi") or lbls.get("en") or {}).get("value")
            if val:
                ref_labels[rqid] = val
        time.sleep(0.25)

    for qid, ent in entities.items():
        lbls = ent.get("labels", {})
        val = (lbls.get("vi") or lbls.get("en") or {}).get("value")
        if val:
            ref_labels[qid] = val

    parsed: dict[str, dict] = {}
    for qid, ent in entities.items():
        lbls = ent.get("labels", {})
        descs = ent.get("descriptions", {})
        aliases_vi = [a["value"] for a in ent.get("aliases", {}).get("vi", [])]
        aliases_en = [a["value"] for a in ent.get("aliases", {}).get("en", [])]
        sitelinks = ent.get("sitelinks", {})

        facts: dict[str, list[str]] = {}
        for pid, pname in PROP_NAMES.items():
            vals: list[str] = []
            for claim in ent.get("claims", {}).get(pid, []):
                dv = claim.get("mainsnak", {}).get("datavalue", {})
                dtype = dv.get("type")
                if dtype == "wikibase-entityid":
                    rqid = dv["value"]["id"]
                    vals.append(ref_labels.get(rqid, rqid))
                elif dtype == "time":
                    tval = dv["value"]["time"].lstrip("+")
                    vals.append(tval[:10])
                elif dtype == "quantity":
                    vals.append(dv["value"]["amount"].lstrip("+"))
                elif dtype == "string":
                    vals.append(dv["value"])
            if vals:
                # Deduplicate while preserving order
                facts[pname] = list(dict.fromkeys(vals))

        parsed[qid] = {
            "wikidata_id": qid,
            "wikidata_url": f"https://www.wikidata.org/wiki/{qid}",
            "label_vi": lbls.get("vi", {}).get("value"),
            "label_en": lbls.get("en", {}).get("value"),
            "description_vi": descs.get("vi", {}).get("value"),
            "description_en": descs.get("en", {}).get("value"),
            "aliases": list(dict.fromkeys(aliases_vi + aliases_en)),
            "facts": facts,
            "viwiki_title": sitelinks.get("viwiki", {}).get("title"),
            "enwiki_title": sitelinks.get("enwiki", {}).get("title"),
        }
    return parsed


def fetch_wikipedia_extracts(lang: str, titles: list[str]) -> dict[str, dict]:
    """Fetch full text extracts from Wikipedia API (one page per call to avoid exlimit=1 truncation)."""
    out: dict[str, dict] = {}
    for orig in titles:
        url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
            {
                "action": "query",
                "titles": orig,
                "redirects": 1,
                "prop": "extracts|info",
                "inprop": "url",
                "explaintext": 1,
                "exsectionformat": "plain",
                "format": "json",
            }
        )
        data = fetch_json(url)
        for page in data.get("query", {}).get("pages", {}).values():
            if "missing" in page:
                continue
            extract = (page.get("extract") or "").strip()
            # Drop trailing reference/external-link stub headings
            extract = re.split(
                r"\n+(?:Xem thêm|Tham khảo|Nguồn trích dẫn|Liên kết ngoài|Chú thích|See also|References|External links)\s*\n*$",
                extract,
            )[0].strip()
            intro = next((p.strip() for p in extract.split("\n") if p.strip()), "")
            out[orig] = {
                "title": page["title"],
                "url": page.get("fullurl"),
                "intro": intro,
                "full_text": extract,
            }
            break
        time.sleep(0.15)
    return out


def build_resolved_profiles() -> dict[str, dict]:
    """Fetch and merge Wikidata + Wikipedia payloads for all WIKIDATA_PROFILES."""
    qids = sorted(
        {
            q
            for p in WIKIDATA_PROFILES.values()
            for q in (p.get("qid"), p.get("parent_qid"))
            if q
        }
    )
    wd_map = fetch_wikidata_entities(qids)

    vi_titles: list[str] = []
    en_titles: list[str] = []
    for p in WIKIDATA_PROFILES.values():
        qid = p.get("qid")
        vt = p.get("viwiki") or (wd_map.get(qid, {}).get("viwiki_title") if qid else None)
        et = p.get("enwiki") or (wd_map.get(qid, {}).get("enwiki_title") if qid else None)
        if vt:
            vi_titles.append(vt)
        if et:
            en_titles.append(et)

    vi_wiki = fetch_wikipedia_extracts("vi", sorted(set(vi_titles)))
    en_wiki = fetch_wikipedia_extracts("en", sorted(set(en_titles)))

    resolved: dict[str, dict] = {}
    for key, cfg in WIKIDATA_PROFILES.items():
        qid = cfg.get("qid")
        parent_qid = cfg.get("parent_qid")
        wd = wd_map.get(qid) if qid else None
        parent_wd = wd_map.get(parent_qid) if parent_qid else None

        vt = cfg.get("viwiki") or (wd.get("viwiki_title") if wd else None)
        et = cfg.get("enwiki") or (wd.get("enwiki_title") if wd else None)
        vw = vi_wiki.get(vt) if vt else None
        ew = en_wiki.get(et) if et else None

        primary_wiki = vw or ew or {}
        effective_wd = wd or parent_wd or {}
        desc = (
            (wd or {}).get("description_vi")
            or (wd or {}).get("description_en")
            or (parent_wd or {}).get("description_vi")
            or (parent_wd or {}).get("description_en")
        )

        resolved[key] = {
            "profile_key": key,
            "wikidata_id": qid or (f"parent:{parent_qid}" if parent_qid else None),
            "wikidata_url": (wd or parent_wd or {}).get("wikidata_url"),
            "match_type": "exact_wikidata" if qid else "exact_wikipedia_with_parent_wikidata",
            "label_vi": (wd or {}).get("label_vi") or primary_wiki.get("title"),
            "label_en": (wd or {}).get("label_en") or (ew or {}).get("title"),
            "description": desc,
            "wikipedia_url": primary_wiki.get("url"),
            "viwiki_url": (vw or {}).get("url"),
            "enwiki_url": (ew or {}).get("url"),
            "intro_text": primary_wiki.get("intro", ""),
            "full_text": primary_wiki.get("full_text", ""),
            "facts": effective_wd.get("facts", {}),
        }
    return resolved


def resolve_node_profile(node: dict, belong_brand: str | None) -> tuple[str, str] | None:
    """Map an FPT node to (profile_key, link_basis) or None if non-FPT noise."""
    nid = node["id"]
    lbl = node["labels"][0]
    name = node.get("properties", {}).get("name", "")

    if lbl not in ("Brand", "Organization", "Event"):
        return None
    if lbl == "Brand" and not nid.startswith("brand:fpt"):
        return None
    if NOISE_RE.search(name):
        return None

    # 1. Exact Brand nodes
    brand_to_profile = {
        "brand:fpt": "fpt_corp",
        "brand:fpt-long-chau": "fpt_long_chau",
        "brand:fpt-shop": "fpt_shop",
        "brand:fpt-telecom": "fpt_telecom",
        "brand:fpt-software": "fpt_software",
        "brand:fpt-play": "fpt_play",
    }
    if nid in brand_to_profile:
        return brand_to_profile[nid], "exact_brand"

    # 2. Exact entity-level matching by name (both linked and unlinked FPT nodes)
    if re.search(r"\bFPT\s+Long\s+Châu\b|\bLong\s+Châu\b", name, re.I):
        if "FPT Retail" in name and "Long Châu" not in name:
            return "fpt_retail", "name_exact"
        return "fpt_long_chau", "brand_or_name"
    if re.search(r"Bán lẻ Kỹ thuật số FPT|\bFPT\s+Retail\b", name, re.I) and "FPT Shop" not in name:
        return "fpt_retail", "name_exact"
    if re.search(r"\bFPT\s+Shop\b", name, re.I):
        return "fpt_shop", "name_exact"
    if re.search(r"\bFPT\s+Play\b|Truyền hình FPT", name, re.I):
        return "fpt_play", "name_exact"
    if re.search(r"\bFPT\s+Telecom\b|Viễn thông FPT", name, re.I) and "FPT Play" not in name and "Cloud" not in name:
        return "fpt_telecom", "name_exact"
    if re.search(r"\bFPT\s+Software\b|Phần mềm FPT|\bFsoft\b", name, re.I):
        return "fpt_software", "name_exact"
    if re.search(r"\b(Đại học|ĐH)\s+FPT\b", name, re.I):
        return "fpt_university", "name_exact"
    if re.search(
        r"\bFPT\s+(?:Polytechnic|School|Aptech|Arena)\b|\bAptech\s+FPT\b|\bBTEC\s+FPT\b|\bFUNiX\b|\bCodeLearn\b|"
        r"(?:THPT|THCS|Tiểu học|Phổ thông|Cao đẳng|Tổ chức Giáo dục).*?\bFPT\b",
        name,
        re.I,
    ):
        return "fpt_education", "name_exact"
    if re.search(r"\bSendo\b", name, re.I):
        return "sendo", "name_exact"

    # 3. Fallback by existing belong_to brand or FPT parent corporation
    if belong_brand in brand_to_profile:
        return brand_to_profile[belong_brand], "inherited_from_brand"
    if re.search(r"\bFPT\b", name, re.I):
        return "fpt_corp", "parent_fpt_corporation"
    return None


def main() -> None:
    resolved = build_resolved_profiles()

    with open(DATA_DIR / "nodes.json", "r", encoding="utf-8") as f:
        nodes = json.load(f)
    with open(DATA_DIR / "relationships.json", "r", encoding="utf-8") as f:
        rels = json.load(f)

    belong_map = {r["start"]: r["end"] for r in rels if r["type"] == "belong_to"}

    link_stats = Counter()
    basis_stats = Counter()
    enriched_nodes_list: list[dict] = []

    for n in nodes:
        hit = resolve_node_profile(n, belong_map.get(n["id"]))
        if not hit:
            continue
        pkey, basis = hit
        prof = resolved[pkey]
        props = n.setdefault("properties", {})

        # Attach Wikidata/Wikipedia properties so ui/graph.html displays them directly
        if prof["wikidata_id"]:
            props["wikidata_id"] = prof["wikidata_id"]
        if prof["wikidata_url"]:
            props["wikidata_url"] = prof["wikidata_url"]
        if prof["wikipedia_url"]:
            props["wikipedia_url"] = prof["wikipedia_url"]
        if prof["description"]:
            props["wikidata_description"] = prof["description"]
        if prof["intro_text"]:
            props["wikidata_text"] = prof["intro_text"]
        props["wikidata_link_basis"] = basis

        # Attach key structured facts concisely
        facts = prof.get("facts", {})
        for fk in ("inception", "official_website", "headquarters", "founded_by", "ceo", "industry", "ticker_symbol"):
            if facts.get(fk):
                props[f"wd_{fk}"] = ", ".join(facts[fk][:5])

        link_stats[pkey] += 1
        basis_stats[basis] += 1
        enriched_nodes_list.append(
            {
                "id": n["id"],
                "label": n["labels"][0],
                "name": props.get("name"),
                "profile_key": pkey,
                "link_basis": basis,
                "wikidata_id": prof["wikidata_id"],
                "wikidata_url": prof["wikidata_url"],
                "wikipedia_url": prof["wikipedia_url"],
                "wikidata_description": prof["description"],
                "intro_text": prof["intro_text"],
            }
        )

    # Write updated nodes.json & fpt_nodes.json (keeping relationships.json unchanged)
    for fname in ("nodes.json", "fpt_nodes.json"):
        with open(DATA_DIR / fname, "w", encoding="utf-8") as f:
            json.dump(nodes, f, ensure_ascii=False, indent=2)

    # Save full Wikidata + Wikipedia text profiles and per-node link table
    payload = {
        "summary": {
            "total_linked_nodes": len(enriched_nodes_list),
            "profiles_fetched": len(resolved),
            "by_profile": dict(link_stats),
            "by_link_basis": dict(basis_stats),
        },
        "wikidata_profiles": resolved,
        "linked_nodes": enriched_nodes_list,
    }
    with open(DATA_DIR / "fpt_wikidata_texts.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    # Also write a clean plain-text corpus of the Wikipedia/Wikidata text for kg-gen input
    corpus_parts: list[str] = []
    for pkey, prof in resolved.items():
        header = f"=== {prof.get('label_vi') or prof.get('label_en') or pkey} ({prof.get('wikidata_id')}) ==="
        meta_lines = []
        if prof.get("description"):
            meta_lines.append(f"Mô tả: {prof['description']}")
        for fk, fvals in prof.get("facts", {}).items():
            meta_lines.append(f"{fk}: {', '.join(fvals)}")
        body = prof.get("full_text") or prof.get("intro_text") or ""
        corpus_parts.append("\n".join([header, *meta_lines, "", body]))

    with open(DATA_DIR / "fpt_wikidata_corpus.txt", "w", encoding="utf-8") as f:
        f.write("\n\n".join(corpus_parts))

    print(json.dumps(payload["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
