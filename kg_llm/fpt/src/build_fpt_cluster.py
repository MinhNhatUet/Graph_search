"""Extract the original (unmerged) FPT cluster directly from export_ner/."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPORT_NER = ROOT / "export_ner"
OUT_DIR = Path(__file__).resolve().parents[1] / "data"

FPT_CORE_BRANDS = {
    "brand:fpt",
    "brand:fpt-long-chau",
    "brand:fpt-shop",
    "brand:fpt-telecom",
    "brand:fpt-software",
    "brand:fpt-play",
}

FPT_TEXT_RE = re.compile(r"\bfpt\b", re.I)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    with open(EXPORT_NER / "nodes.json", "r", encoding="utf-8") as f:
        all_nodes = json.load(f)
    with open(EXPORT_NER / "relationships.json", "r", encoding="utf-8") as f:
        all_rels = json.load(f)

    node_map = {n["id"]: n for n in all_nodes}
    out_edges: dict[str, list[dict]] = defaultdict(list)
    in_edges: dict[str, list[dict]] = defaultdict(list)
    for r in all_rels:
        out_edges[r["start"]].append(r)
        in_edges[r["end"]].append(r)

    # 1. Existing FPT cluster members already linked via belong_to in export_ner
    linked_member_ids: set[str] = set()
    for bid in FPT_CORE_BRANDS:
        for r in in_edges[bid]:
            if r["type"] == "belong_to":
                linked_member_ids.add(r["start"])

    # 2. Unlinked FPT-named Organization/Event nodes from export_ner (kept as-is, NO synthetic edges)
    unlinked_fpt_nodes: list[dict] = []
    unlinked_member_ids: set[str] = set()
    for n in all_nodes:
        nid = n["id"]
        lbl = n["labels"][0]
        if lbl not in ("Organization", "Event") or nid in linked_member_ids:
            continue
        name = n.get("properties", {}).get("name", "")
        if FPT_TEXT_RE.search(name):
            unlinked_member_ids.add(nid)
            cats = [
                node_map[r["end"]]["properties"]["name"].split("(")[0].strip()
                for r in out_edges[nid]
                if r["type"] == "in_category" and r["end"] in node_map
            ]
            unlinked_fpt_nodes.append(
                {"id": nid, "label": lbl, "name": name, "categories": cats}
            )

    all_member_ids = linked_member_ids | unlinked_member_ids

    # 3. Collect induced subgraph using ONLY original export_ner nodes and edges
    cluster_node_ids: set[str] = set(FPT_CORE_BRANDS) | all_member_ids
    cluster_edges: list[dict] = []
    seen_edge_ids: set[str] = set()

    def add_edge(r: dict) -> None:
        if r["id"] not in seen_edge_ids:
            seen_edge_ids.add(r["id"])
            cluster_edges.append(r)

    addr_ids: set[str] = set()
    loc_ids: set[str] = set()
    cat_ids: set[str] = set()

    for nid in all_member_ids:
        for r in out_edges[nid]:
            add_edge(r)
            cluster_node_ids.add(r["end"])
            end_lbl = node_map[r["end"]]["labels"][0]
            if end_lbl == "Address":
                addr_ids.add(r["end"])
            elif end_lbl == "Location":
                loc_ids.add(r["end"])
            elif end_lbl == "Category":
                cat_ids.add(r["end"])

    for bid in FPT_CORE_BRANDS:
        for r in out_edges[bid]:
            if r["end"] in FPT_CORE_BRANDS:
                add_edge(r)

    for aid in addr_ids:
        for r in out_edges[aid]:
            add_edge(r)
            cluster_node_ids.add(r["end"])
            if node_map[r["end"]]["labels"][0] == "Location":
                loc_ids.add(r["end"])

    q_loc = deque(loc_ids)
    seen_loc = set(loc_ids)
    while q_loc:
        cur = q_loc.popleft()
        for r in out_edges[cur]:
            if r["type"] == "part_of":
                add_edge(r)
                cluster_node_ids.add(r["end"])
                if r["end"] not in seen_loc:
                    seen_loc.add(r["end"])
                    q_loc.append(r["end"])

    q_cat = deque(cat_ids)
    seen_cat = set(cat_ids)
    while q_cat:
        cur = q_cat.popleft()
        for r in out_edges[cur]:
            if r["type"] == "subcategory_of":
                add_edge(r)
                cluster_node_ids.add(r["end"])
                if r["end"] not in seen_cat:
                    seen_cat.add(r["end"])
                    q_cat.append(r["end"])

    cluster_nodes = [node_map[nid] for nid in sorted(cluster_node_ids)]

    for fname, payload in (
        ("fpt_nodes.json", cluster_nodes),
        ("nodes.json", cluster_nodes),
        ("fpt_relationships.json", cluster_edges),
        ("relationships.json", cluster_edges),
    ):
        with open(OUT_DIR / fname, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    # 4. Build kg-gen Graph format (full and compact core view)
    def display_label(node: dict) -> str:
        lbl = node["labels"][0]
        name = node["properties"]["name"]
        if lbl == "Category":
            return f"[Cat] {name.split('(')[0].strip()}"
        if lbl == "Brand":
            return f"[Brand] {name}"
        if lbl == "Location":
            return f"[Loc] {name}"
        if lbl == "Event":
            return f"[Event] {name}"
        return name

    def export_kggen(target_path: Path, keep_ids: set[str], allowed_rels: set[str] | None = None) -> dict:
        entities: set[str] = set()
        edges: set[str] = set()
        relations: set[tuple[str, str, str]] = set()
        entity_clusters: dict[str, set[str]] = defaultdict(set)
        entity_metadata: dict[str, set[str]] = defaultdict(set)
        id_to_disp: dict[str, str] = {}

        for nid in sorted(keep_ids):
            node = node_map[nid]
            disp = display_label(node)
            if disp in id_to_disp.values():
                disp = f"{disp} [{nid[:6]}]"
            id_to_disp[nid] = disp
            entities.add(disp)
            entity_metadata[disp].add(f"label:{node['labels'][0]}")

        for r in cluster_edges:
            if allowed_rels and r["type"] not in allowed_rels:
                continue
            if r["start"] not in id_to_disp or r["end"] not in id_to_disp:
                continue
            s, p, o = id_to_disp[r["start"]], r["type"], id_to_disp[r["end"]]
            edges.add(p)
            relations.add((s, p, o))
            if p == "belong_to":
                entity_clusters[o].add(s)

        payload = {
            "entities": sorted(entities),
            "edges": sorted(edges),
            "relations": [list(t) for t in sorted(relations)],
            "entity_clusters": {k: sorted(v) for k, v in sorted(entity_clusters.items())},
            "edge_clusters": None,
            "entity_metadata": {k: sorted(v) for k, v in sorted(entity_metadata.items())},
        }
        with open(target_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return payload

    full_kggen = export_kggen(OUT_DIR / "fpt_kggen_graph.json", cluster_node_ids)

    non_lc_keep = set(FPT_CORE_BRANDS) | unlinked_member_ids
    for nid in linked_member_ids:
        is_lc = any(
            r["type"] == "belong_to" and r["end"] == "brand:fpt-long-chau"
            for r in out_edges[nid]
        )
        if not is_lc:
            non_lc_keep.add(nid)
    lc_sample = [nid for nid in sorted(linked_member_ids) if nid not in non_lc_keep][:30]
    core_ids = non_lc_keep | set(lc_sample)
    # Also include direct categories of core_ids for compact viz
    core_cat_ids = {
        r["end"]
        for nid in core_ids
        for r in out_edges[nid]
        if r["type"] == "in_category" and r["end"] in node_map
    }
    core_kggen = export_kggen(
        OUT_DIR / "fpt_kggen_core_graph.json",
        core_ids | core_cat_ids,
        allowed_rels={"belong_to", "sub_category", "in_category"},
    )

    brand_counts = Counter()
    for nid in linked_member_ids:
        for r in out_edges[nid]:
            if r["type"] == "belong_to" and r["end"] in FPT_CORE_BRANDS:
                brand_counts[node_map[r["end"]]["properties"]["name"]] += 1

    report = {
        "summary": {
            "mode": "original_unmerged_from_export_ner",
            "fpt_brands": len(FPT_CORE_BRANDS),
            "linked_fpt_members": len(linked_member_ids),
            "unlinked_fpt_named_entities": len(unlinked_fpt_nodes),
            "total_cluster_nodes": len(cluster_nodes),
            "total_cluster_relationships": len(cluster_edges),
            "kggen_full_entities": len(full_kggen["entities"]),
            "kggen_full_relations": len(full_kggen["relations"]),
            "kggen_core_entities": len(core_kggen["entities"]),
            "kggen_core_relations": len(core_kggen["relations"]),
        },
        "linked_by_brand": dict(brand_counts),
        "unlinked_fpt_entities": unlinked_fpt_nodes,
    }
    with open(OUT_DIR / "fpt_unlinked_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    old_merged_report = OUT_DIR / "fpt_matched_missing_report.json"
    if old_merged_report.exists():
        old_merged_report.unlink()

    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print("Linked by brand:", report["linked_by_brand"])


if __name__ == "__main__":
    main()
