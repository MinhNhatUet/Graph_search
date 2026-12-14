"""Cut the Vingroup cluster (the rule-built base graph) out of export_ner/. Nothing is invented: only original nodes and edges.
  python build_vingroup_cluster.py [--export-ner DIR]   -> data/vingroup_nodes.json, data/vingroup_relationships.json, data/vingroup_cluster_report.json
Members = organisations linked by belong_to to a core Vingroup brand
        + organisations / projects / facilities NOT linked whose name STARTS with a Vingroup brand word (after a legal prefix).
          ("Highlands Coffee - Vincom Hạ Long" only mentions a mall: it is a tenant, not a Vingroup entity, so it is left out.)
Then the induced subgraph: the members' own edges, their addresses, the administrative ancestors (part_of) and the category ancestors (subcategory_of)."""
from __future__ import annotations
import argparse, json, re, unicodedata
from collections import Counter, defaultdict, deque
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
DEFAULT_EXPORT = HERE.parents[1] / "outputs" / "rule_graph"
# Vinamilk (a different company) and Cuisine De Vin (wine) are not Vingroup, although they match "vin"
CORE_BRANDS = ["brand:vingroup", "brand:vinfast", "brand:vinhomes", "brand:vincom", "brand:vinmec", "brand:vinpearl", "brand:vinschool", "brand:vinuni", "brand:vinwonders",
               "brand:vinai", "brand:vines", "brand:vinbigdata", "brand:vinid-one-mount", "brand:vincommerce-vingroup", "brand:vinfa-vingroup", "brand:winmart"]
WORDS = r"vingroup|vinfast|vinhomes|vincom|vinmec|vinpearl|vinschool|vinuni|vinwonders|vinai|vines|vinbigdata|vinid|vinsmart|vinbus|vinhms|vinmart|vinplus|vincommerce|winmart|wincommerce"
LEGAL = r"(?:(?:cong ty|tap doan|tong cong ty|ctcp|co phan|tnhh|cp|truong|dai hoc|benh vien|he thong|chuoi|trung tam|vien)\s+)*"
START = re.compile(rf"^{LEGAL}(?:{WORDS})\b")


def fold(s: str) -> str:
    return unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D")).encode("ascii", "ignore").decode().lower().strip()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--export-ner", default=str(DEFAULT_EXPORT))
    a = ap.parse_args()
    src = Path(a.export_ner)
    nodes = json.loads((src / "nodes.json").read_text(encoding="utf-8")); rels = json.loads((src / "relationships.json").read_text(encoding="utf-8"))
    nmap = {n["id"]: n for n in nodes}
    out_e, in_e = defaultdict(list), defaultdict(list)
    for r in rels:
        out_e[r["start"]].append(r); in_e[r["end"]].append(r)
    core = [b for b in CORE_BRANDS if b in nmap]
    linked = {r["start"] for b in core for r in in_e[b] if r["type"] == "belong_to"}
    unlinked = {n["id"] for n in nodes if n["labels"][0] in ("Organization", "Project", "Facility", "Event") and n["id"] not in linked and START.match(fold(n["properties"].get("name", "")))}
    members = linked | unlinked
    keep, edges, seen = set(core) | members, [], set()

    def add(r):
        if r["id"] not in seen:
            seen.add(r["id"]); edges.append(r); keep.add(r["end"]); keep.add(r["start"])
    for m in members:
        for r in out_e[m]: add(r)
    for b in core:
        for r in out_e[b]:
            if r["end"] in core: add(r)
    for lab, rel in (("Address", None), ("Location", "part_of"), ("Category", "subcategory_of")):
        q = deque(i for i in keep if nmap[i]["labels"][0] == lab); seen_n = set(q)
        while q:
            cur = q.popleft()
            for r in out_e[cur]:
                if rel is None and nmap[cur]["labels"][0] == "Address" or r["type"] == rel:
                    add(r)
                    if rel and r["end"] not in seen_n: seen_n.add(r["end"]); q.append(r["end"])
    out_nodes = [nmap[i] for i in sorted(keep)]
    d = HERE / "data"; d.mkdir(exist_ok=True)
    (d / "vingroup_nodes.json").write_text(json.dumps(out_nodes, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "vingroup_relationships.json").write_text(json.dumps(edges, ensure_ascii=False, indent=1), encoding="utf-8")
    brand_n = Counter(nmap[b]["properties"]["name"] for b in core for _ in in_e[b] if _["type"] == "belong_to")
    rep = {"nodes": len(out_nodes), "relationships": len(edges), "by_label": dict(Counter(n["labels"][0] for n in out_nodes)), "relation_types": dict(Counter(r["type"] for r in edges)),
           "core_brands": core, "linked_members": len(linked), "unlinked_members_named_vin": len(unlinked), "members_per_brand": dict(brand_n),
           "unlinked_examples": [nmap[i]["properties"]["name"] for i in sorted(unlinked)[:25]]}
    (d / "vingroup_cluster_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "unlinked_examples"}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
