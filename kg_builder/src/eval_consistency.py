"""Automated Consistency, Ontology Compliance, Coverage & Stratified Sampling Evaluator."""
import argparse
import json
import os
import random
from collections import Counter, defaultdict

import sys
HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from ontology_validator import OntologyValidator  # noqa: E402


def has_cycle(edges_of_type: list[tuple[str, str]]) -> bool:
    adj = defaultdict(list)
    indeg = Counter()
    vertices = set()
    for s, d in edges_of_type:
        adj[s].append(d)
        indeg[d] += 1
        vertices.add(s)
        vertices.add(d)
    q = [v for v in vertices if indeg[v] == 0]
    visited = 0
    while q:
        u = q.pop()
        visited += 1
        for nxt in adj[u]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)
    return visited != len(vertices)


def evaluate_export(export_dir: str, ontology_path: str, out_path: str) -> dict:
    validator = OntologyValidator(ontology_path)
    nodes_list = json.load(open(os.path.join(export_dir, "nodes.json"), encoding="utf-8"))
    rels_list = json.load(open(os.path.join(export_dir, "relationships.json"), encoding="utf-8"))

    nodes = {n["id"]: n for n in nodes_list}
    node_errors = 0
    for n in nodes_list:
        ok, _ = validator.validate_node(n)
        if not ok:
            node_errors += 1

    dangling = 0
    duplicate_triples = 0
    seen_triples = set()
    schema_errors = 0
    out_degree_by_rel = defaultdict(Counter)
    edges_by_type = defaultdict(list)

    for r in rels_list:
        s, t, d = r["start"], r["type"], r["end"]
        if (s, t, d) in seen_triples:
            duplicate_triples += 1
        seen_triples.add((s, t, d))

        if s not in nodes or d not in nodes:
            dangling += 1
            continue
        ok, _ = validator.validate_edge(nodes[s], t, nodes[d], r["properties"])
        if not ok:
            schema_errors += 1
        out_degree_by_rel[t][s] += 1
        edges_by_type[t].append((s, d))

    cardinality_violations = {}
    for rel_type, rspec in validator.rel_specs.items():
        mx = rspec.get("max_out_per_source")
        if mx is not None:
            viol = sum(1 for _, c in out_degree_by_rel[rel_type].items() if c > mx)
            cardinality_violations[rel_type] = viol

    dag_cycle_checks = {}
    for rel_type, rspec in validator.rel_specs.items():
        if rspec.get("acyclic"):
            dag_cycle_checks[rel_type] = has_cycle(edges_by_type[rel_type])

    # Domain & Entity Attribute Coverage
    by_label = defaultdict(list)
    for n in nodes_list:
        by_label[n["labels"][0]].append(n)

    org_nodes = by_label["Organization"]
    located_sources = {r["start"] for r in rels_list if r["type"] in ("located_in", "held_in")}
    branch_sources = {r["start"] for r in rels_list if r["type"] == "branch_of"}
    addr_sources = {r["start"] for r in rels_list if r["type"] == "has_address"}

    coverage_by_label = {}
    for lb in ("Organization", "Project", "Facility", "Event", "Product", "ProductionArea"):
        items = by_label[lb]
        coverage_by_label[lb] = {
            "count": len(items),
            "spatial_attached_pct": round(100.0 * sum(1 for x in items if x["id"] in located_sources) / max(len(items), 1), 2),
        }

    org_enrichment_summary = {
        "organizations_total": len(org_nodes),
        "with_branch_of": sum(1 for x in org_nodes if x["id"] in branch_sources),
        "with_street_address": sum(1 for x in org_nodes if x["id"] in addr_sources),
        "with_tax_code_mst": sum(1 for x in org_nodes if x["properties"].get("tax_code")),
        "with_gps_coordinates": sum(1 for x in org_nodes if x["properties"].get("lat") is not None),
        "with_phone": sum(1 for x in org_nodes if x["properties"].get("phone")),
        "with_website": sum(1 for x in org_nodes if x["properties"].get("website")),
    }

    # Stratified sample across relationship types for audit transparency
    rng = random.Random(42)
    samples_by_type = {}
    grouped_rels = defaultdict(list)
    for r in rels_list:
        grouped_rels[r["type"]].append(r)
    for rt, items in sorted(grouped_rels.items()):
        picks = rng.sample(items, min(5, len(items)))
        samples_by_type[rt] = [
            {
                "start_name": nodes[p["start"]]["properties"]["name"],
                "type": rt,
                "end_name": nodes[p["end"]]["properties"]["name"],
                "source": p["properties"]["source"],
                "confidence": p["properties"]["confidence"],
                "status": p["properties"]["status"],
                "evidence": p["properties"]["evidence"],
            }
            for p in picks
        ]

    all_passed = (
        node_errors == 0
        and dangling == 0
        and duplicate_triples == 0
        and schema_errors == 0
        and all(v == 0 for v in cardinality_violations.values())
        and not any(dag_cycle_checks.values())
    )

    report = {
        "all_consistency_checks_passed": all_passed,
        "integrity_checks": {
            "invalid_nodes": node_errors,
            "dangling_edges": dangling,
            "duplicate_triples": duplicate_triples,
            "ontology_schema_violations": schema_errors,
            "cardinality_violations": cardinality_violations,
            "cycles_detected_in_dags": dag_cycle_checks,
        },
        "spatial_coverage_by_label": coverage_by_label,
        "organization_enrichment": org_enrichment_summary,
        "stratified_edge_samples": samples_by_type,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in report.items() if k != "stratified_edge_samples"}, ensure_ascii=False, indent=2))
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--export-dir", default=os.path.join(REPO_ROOT, "outputs", "final_graph"))
    ap.add_argument("--ontology", default=os.path.join(REPO_ROOT, "shared", "ontology", "ontology.json"))
    ap.add_argument("--out", default=os.path.join(REPO_ROOT, "outputs", "final_graph", "eval_report.json"))
    args = ap.parse_args()
    evaluate_export(args.export_dir, args.ontology, args.out)


if __name__ == "__main__":
    main()
