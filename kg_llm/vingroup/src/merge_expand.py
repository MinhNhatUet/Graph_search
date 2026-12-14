"""Expand the existing rule-built FPT graph with kg-gen edges. Base graph is kept untouched; kg-gen only ADDS.
Matched entity -> base node (type from base). Unmatched -> new node kg:<key> (type inferred, status candidate)."""
from __future__ import annotations
import argparse, json, re
from collections import Counter, defaultdict
from pathlib import Path

import filter_kggen as fk
import spec_tools

HERE = Path(__file__).resolve().parents[1]
LEGAL = re.compile(r"^(cong ty (co phan|tnhh|trach nhiem huu han)?|tap doan|truong|ctcp)\s+|\s*\([^)]*\)\s*$")


def keys(name: str) -> set[str]:
    k = fk.norm(name)
    short = LEGAL.sub("", fk.fold(re.sub(r"\([^)]*\)", "", name)).strip()).strip()
    return {k, fk.norm(short)} - {""}


ADMIN = re.compile(r"^(thanh pho|tinh|quan|huyen|thi xa|thi tran|phuong|xa)\s+")
LEVEL = {"c": 0, "p": 1, "d": 2, "w": 3}                      # loc:<level>:... ids of the old graph: country, province, district/city, ward
LOC_ALIAS = {"hochiminh": "tphcm"}                             # shortcut: the old graph calls the city "TP.HCM"


def loc_parts(name: str) -> tuple[str, str]:
    """('thi tran', 'dilinh'): admin prefix + the name with accents, spaces and punctuation removed, so 'Hanoi' = 'Hà Nội' and 'Vietnam' = 'Việt Nam'."""
    f = fk.fold(re.sub(r"\([^)]*\)", " ", name)).strip()
    m = ADMIN.match(f)
    core = re.sub(r"[^a-z0-9]", "", ADMIN.sub("", f))
    return (m.group(1) if m else ""), LOC_ALIAS.get(core, core)


def resolve_loc(name: str, loc_idx: dict):
    """Old-graph Location for a place name: same core name, compatible prefix, best level wins; two equally good = ambiguous = no match.
    A ward/commune only matches when the text itself says phường/xã/thị trấn (a bare 'Mỹ' must not become some 'Xã Mỹ')."""
    p, c = loc_parts(name)
    cand = [n for bp, n in loc_idx.get(c, []) if (not p or not bp or p == bp) and (n["id"].split(":")[1] != "w" or p in ("phuong", "xa", "thi tran"))]
    if not cand:
        return None
    best = min(LEVEL[n["id"].split(":")[1]] for n in cand)
    top = [n for n in cand if LEVEL[n["id"].split(":")[1]] == best]
    return top[0] if len(top) == 1 else None


# Old rule-built graph names -> ontology names. Applied only when EVERY edge of that old type fits the ontology's from/to node types.
LEGACY = {"location_in": "located_in", "address": "has_address", "street": "on_street", "belong_to": "branch_of", "part_of": "part_of_region"}


def rename_legacy(rels: list[dict], label: dict, allowed: dict) -> tuple[list[dict], Counter, dict]:
    """Return (rels with ontology names, renamed counts, {old type: reason it was left alone})."""
    skipped, done = {}, Counter()
    for old, new in LEGACY.items():
        fr, to = allowed.get(new, (set(), set()))
        bad = {(label[r["start"]], label[r["end"]]) for r in rels if r["type"] == old} - {(a, b) for a in fr for b in to}
        if bad:
            skipped[old] = f"node types {sorted(bad)} not allowed for {new}"
    out = []
    for r in rels:
        new = LEGACY.get(r["type"])
        if new and r["type"] not in skipped:
            done[f'{r["type"]}->{new}'] += 1
            r = {**r, "type": new, "properties": {**r["properties"], "legacy_type": r["type"]}}
        out.append(r)
    return out, done, skipped


PRESENCE = re.compile(r"\b(van phong|offices?|expanded|locations? in)\b")      # NOT chi nhanh/khai truong: a shop or school opened at an address is a real located_in


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kg", default=str(HERE / "output" / "kggen_filtered_spec"))
    ap.add_argument("--base-nodes", default=str(HERE / "data" / "vingroup_nodes.json"))
    ap.add_argument("--base-rels", default=str(HERE / "data" / "vingroup_relationships.json"))
    ap.add_argument("--out", default=str(HERE / "output" / "vingroup_expanded"))
    ap.add_argument("--ontology-names", action="store_true", help="also rename the old graph's relation names (location_in, belong_to, ...) to the ontology names; off = keep them as they are")
    ap.add_argument("--decisions", default=str(HERE / "output" / "review_decisions.json"), help="human reviews: edges already rejected for wrong content are not added again")
    a = ap.parse_args()
    spec = spec_tools.load_spec()
    base_n = json.loads(Path(a.base_nodes).read_text(encoding="utf-8"))
    base_r = json.loads(Path(a.base_rels).read_text(encoding="utf-8"))
    ont = json.loads((HERE.parents[1] / "shared" / "ontology" / "ontology.json").read_text(encoding="utf-8"))
    renamed, not_renamed = {}, {}
    if a.ontology_names:
        base_r, renamed, not_renamed = rename_legacy(base_r, {n["id"]: n["labels"][0] for n in base_n}, {r["type"]: (set(r["from"]), set(r["to"])) for r in ont["relationships"]})
    idx: dict[str, list[dict]] = defaultdict(list)
    for n in base_n:
        for nm in [n["properties"].get("name")] + list(n["properties"].get("aliases") or []):
            for k in keys(nm or ""):
                idx[k].append(n)
    loc_idx: dict[str, list] = defaultdict(list)
    for n in base_n:
        if n["labels"][0] == "Location" and n["id"].startswith("loc:"):
            p, c = loc_parts(n["properties"].get("name", ""))
            loc_idx[c].append((p, n))
    PRIORITY = {"Organization": 0, "Project": 1, "Facility": 1, "Person": 1, "Brand": 2, "Event": 2, "Location": 3}

    def paren(name: str) -> set[str]:
        return {fk.norm(x) for x in re.findall(r"\(([^()]{2,40})\)", name or "")} - {""}

    def resolve(name: str):
        c = {id(n): n for k in keys(name) for n in idx.get(k, [])}.values()
        pa = paren(name)
        # "(FPT Cloud - FPT Smart Cloud)" vs "(FPT Telecom)": different bracket names mean different entities; leave it to dedup_review.py
        c = [n for n in c if not (pa and paren(n["properties"].get("name")) and not (pa & paren(n["properties"].get("name"))) and fk.norm(name) != fk.norm(n["properties"].get("name", "")))]
        # tie-break must not depend on set order: type priority, then the node whose own name equals the text's name, then id
        return min(c, key=lambda n: (PRIORITY.get(n["labels"][0], 9), fk.norm(n["properties"].get("name", "")) != fk.norm(name), n["id"])) if c else None

    kn = json.loads((Path(a.kg) / "nodes.json").read_text(encoding="utf-8"))
    kr = json.loads((Path(a.kg) / "relationships.json").read_text(encoding="utf-8"))
    places = fk.official_places(HERE.parents[1] / "shared" / "gazetteer" / "vn_admin")
    dp = Path(a.decisions)
    dec = json.loads(dp.read_text(encoding="utf-8")) if dp.exists() else []
    approved = {tuple(x["key"]) for x in dec if x["decision"] == "y"}
    blacklist = {tuple(x["key"]) for x in dec if x["decision"] == "n" and x["reason"] == "wrong_content"} - approved     # a key a human approved once is never blocked (e.g. same person+company, different title)
    ref, types, new_nodes, st = {}, {}, {}, Counter()
    nname = {n["id"]: n["name"] for n in kn}
    twin_of = {}                                                       # company the old graph holds only as a Brand node (Vingroup, VinFast ...)
    for n in kn:
        b = resolve(n["name"])
        if b and b["labels"][0] == "Brand" and n.get("kind") == "Organization":
            twin_of[n["id"]] = b; b = None                              # a Brand node cannot carry subsidiary_of / owns / holds_position: make the company a new Organization node, linked to the brand below
        if not b and (n.get("kind") == "Location" or fk.infer_type(n["name"], n["id"], places) == "Location"):
            b = resolve_loc(n["name"], loc_idx)
            st["location_matched_base"] += bool(b)
        if b:
            ref[n["id"]], types[n["id"]] = b["id"], b["labels"][0]
            al = b["properties"].setdefault("aliases", [])           # keep the text's own name so duplicates can still be found by dedup_review.py
            al += [x for x in [n["name"], *n.get("aliases", [])] if x and x != b["properties"].get("name") and x not in al]
            st["matched_base"] += 1
        else:
            t = fk.infer_type(n["name"], n["id"], places)
            if n.get("kind") in ("Organization", "Person", "Location", "Brand", "Event", "Project", "Facility", "Product") and t != "Event":   # the model read the sentence; the name rule only fills gaps, except a clear event word ("Giải bóng đá ...")
                t = n["kind"]
            ref[n["id"]], types[n["id"]] = "kg:" + n["id"], t
            new_nodes[ref[n["id"]]] = {"id": ref[n["id"]], "labels": [t], "properties": {"name": n["name"], "aliases": n.get("aliases", []), "source": "kg-gen", "status": "candidate", **({"attrs": n["attrs"]} if n.get("attrs") else {})}}
            st["new_node"] += 1
    base_pairs = {(r["start"], r["type"], r["end"]) for r in base_r}
    out, drop = [], Counter()
    for e in kr:
        s, o = e["start"], e["end"]
        res = spec_tools.normalize(spec, e["type"], s, o, types)
        if res["ok"] and (fk.norm(nname[res["s"]]), res["rel"], fk.norm(nname[res["o"]])) in blacklist:
            drop["rejected_before_by_human"] += 1
            continue
        if res["ok"] and res["rel"] == "located_in" and PRESENCE.search(fk.fold(e["properties"].get("evidence", ""))):
            drop["located_in_is_presence_not_headquarters"] += 1          # "mở văn phòng tại New York" = operates_in, which is outside what we extract
            continue
        if not res["ok"] and e["type"] == "brand_of":                       # the old graph holds both an Organization and a Brand node for names like "FPT Shop"
            twin = next((b for b in idx.get(fk.norm(nname[s]), []) if b["labels"][0] == "Brand"), None)
            if twin:
                ref[s], types[s] = twin["id"], "Brand"
                res = spec_tools.normalize(spec, e["type"], s, o, types)
        if not res["ok"]:
            drop[res["why"]] += 1
            continue
        s, o = res["s"], res["o"]
        if res["fixed"] and res["s"] != e["start"]:
            st["direction_fixed_with_base_types"] += 1
        key = (ref[s], res["rel"], ref[o])
        if key in base_pairs:
            drop["already_in_base"] += 1
            continue
        p = dict(e["properties"])
        if res["ambiguous"]:
            p["status"] = "candidate"
        out.append({"id": f"kg_{len(out)}", "type": res["rel"], "start": ref[s], "end": ref[o], "properties": p})
    used = {x for r in out for x in (r["start"], r["end"])}
    for kid, brand in twin_of.items():                                  # the base graph's own convention: Organization -belong_to-> Brand
        if "kg:" + kid in used:
            out.append({"id": f"kg_{len(out)}", "type": "belong_to", "start": "kg:" + kid, "end": brand["id"], "properties": {"source": "kg-gen (name equals base brand)", "status": "candidate", "confidence": 0.8,
                        "evidence": f'Tên "{nname[kid]}" trùng thương hiệu "{brand["properties"]["name"]}" của graph nền.', "articles": []}})
            st["company_linked_to_brand"] += 1
    used = {x for r in out for x in (r["start"], r["end"])}
    keep_new = [n for i, n in new_nodes.items() if i in used]
    o = Path(a.out); o.mkdir(parents=True, exist_ok=True)
    (o / "nodes.json").write_text(json.dumps(base_n + keep_new, ensure_ascii=False), encoding="utf-8")
    (o / "relationships.json").write_text(json.dumps(base_r + out, ensure_ascii=False), encoding="utf-8")
    rep = {"base": [len(base_n), len(base_r)], "base_relation_names_changed": renamed, "base_relation_names_left": not_renamed, "added_nodes": len(keep_new), "added_edges": len(out), "kg_nodes": st, "dropped": drop,
           "added_by_type": Counter(r["type"] for r in out), "added_by_status": Counter(r["properties"]["status"] for r in out)}
    (o / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    nm = {n["id"]: n["properties"]["name"] for n in base_n + keep_new}
    for r in out:
        print(r["properties"]["status"][:4], nm[r["start"]][:40], "-", r["type"], "->", nm[r["end"]][:40])


if __name__ == "__main__":
    main()
