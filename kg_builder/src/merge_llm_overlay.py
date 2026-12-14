"""Final graph = POC rule graph (export_rule/, 0 LLM) + the human-reviewed kg-gen (LLM) FPT expansion laid over it.

The POC stays authoritative for everything the rules already produce (locations, addresses, streets, categories, brands).
From the LLM graph only three things are taken:
  1. the semantic edges extracted by kg-gen (source "kg-gen-typed"), re-labelled source="llm", extractor="kg-gen-typed",
     and kept only if OntologyValidator accepts them (rejects go to rejected_edges.jsonl);
  2. Wikidata properties (wikidata_*, wd_*) on nodes the POC already has;
  3. the node merges reviewed "y" in merge_decisions.csv, applied to the whole graph.
LLM nodes (kg:*) are matched to a POC node by its id, its source_ids, or a unique (label, name/alias) match; otherwise
they are added with status="candidate", source="llm". Rule-made edges of the LLM graph are dropped: the POC has its own.

  python src/merge_llm_overlay.py          # export_rule/ + FPT overlay -> export/
"""
import argparse
import csv
import json
import os
import shutil
import sys
import time
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from kg_pipeline import export_sample_subgraph  # noqa: E402
from ner_gazetteer import slug  # noqa: E402
from ontology_validator import OntologyValidator  # noqa: E402

ROOT = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(ROOT)
FPT_OUT = os.path.join(os.path.dirname(ROOT), "kg_llm", "fpt", "output")
PREFIX = {"Person": "person", "Organization": "org", "Brand": "brand", "Project": "proj", "Facility": "fac",
          "Product": "prod", "Event": "event", "Location": "loc"}
EDGE_RENAME = {"title": "role", "since": "valid_from", "until": "valid_to"}  # kg-gen attribute -> ontology prop
WD_KEYS = ("wikidata_", "wd_")


def load(d):
    return (json.load(open(os.path.join(d, "nodes.json"), encoding="utf-8")),
            json.load(open(os.path.join(d, "relationships.json"), encoding="utf-8")))


def merge(base_dir, fpt_dir, decisions_path, ontology_path):
    run_id = time.strftime("run-%Y%m%d-%H%M%S")
    ts = time.strftime("%Y-%m-%dT%H:%M:%S+07:00")
    val = OntologyValidator(ontology_path)
    bn, br = load(base_dir)
    fn, fr = load(fpt_dir)
    N = {n["id"]: n for n in bn}
    F = {n["id"]: n for n in fn}
    st = Counter()

    by_src = {}
    by_name = defaultdict(set)
    for i, n in N.items():
        p = n["properties"]
        for s in p.get("source_ids") or []:
            by_src.setdefault(s, i)
        for nm in [p.get("name", "")] + list(p.get("aliases") or []):
            if nm:
                by_name[(n["labels"][0], slug(nm))].add(i)

    new_nodes = {}

    def resolve(fid):
        """FPT id -> POC id (existing) or a new id for an LLM-only node."""
        if fid in N:
            return fid
        if fid in by_src:
            return by_src[fid]
        f = F.get(fid)
        if f is None:
            return None
        lab, name = f["labels"][0], f["properties"].get("name", "")
        hits = set()
        for nm in [name] + list(f["properties"].get("aliases") or []):
            hits |= by_name.get((lab, slug(nm)), set())
        if len(hits) == 1:
            return hits.pop()
        nid = f"{PREFIX.get(lab, lab.lower())}:{slug(name)}"
        if nid in N and N[nid]["labels"][0] != lab:
            nid += "-llm"
        if nid not in N and nid not in new_nodes:
            p = {k: v for k, v in f["properties"].items() if k in ("name", "aliases") or k.startswith(WD_KEYS)}
            p.update(domain=val.domain_of(lab), updated_at=ts, source="llm", status="candidate",
                     extractor="kg-gen-typed", source_ids=[fid])
            new_nodes[nid] = {"id": nid, "labels": [lab], "properties": p}
        return nid

    # 3. reviewed merges -> redirect map over POC ids
    red = {}
    with open(decisions_path, encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            if row["decision"].strip().lower() != "y":
                continue
            d, k = resolve(row["drop_id"]), resolve(row["keep_id"])
            if d and k and d != k:
                red[d] = k

    def final(i):
        seen = set()
        while i in red and i not in seen:
            seen.add(i)
            i = red[i]
        return i

    for d in list(red):
        k = final(d)
        if d == k:
            continue
        src = N.pop(d, None) or new_nodes.pop(d, None)
        tgt = N.get(k) or new_nodes.get(k)
        if src is None or tgt is None:
            continue
        sp, tp = src["properties"], tgt["properties"]
        al = list(dict.fromkeys(list(tp.get("aliases") or []) + [sp.get("name")] + list(sp.get("aliases") or [])))
        tp["aliases"] = [a for a in al if a and a != tp.get("name")]
        tp["source_ids"] = list(dict.fromkeys(list(tp.get("source_ids") or []) + list(sp.get("source_ids") or [d])))
        st["nodes_merged_by_review"] += 1

    # 2. Wikidata properties onto POC nodes
    for fid, f in F.items():
        r = final(resolve(fid))
        if r in N:
            p = N[r]["properties"]
            add = {k: v for k, v in f["properties"].items() if k.startswith(WD_KEYS) and k not in p}
            if add:
                p.update(add)
                st["nodes_enriched_wikidata"] += 1

    # base edges, rewritten through the merges
    edges, ids, rejected = {}, {}, []
    for e in br:
        s, d = final(e["start"]), final(e["end"])
        if s == d:
            st["base_edges_dropped_self_after_merge"] += 1
            continue
        key = (s, e["type"], d)
        if key in edges:
            st["base_edges_collapsed_after_merge"] += 1
            continue
        edges[key], ids[key] = e["properties"], e["id"]

    # 1. LLM edges
    node = lambda i: N.get(i) or new_nodes.get(i)
    used_new = set()
    for e in fr:
        p0 = e["properties"]
        if p0.get("source") != "kg-gen-typed":
            st["llm_graph_rule_edges_skipped"] += 1
            continue
        s, d = final(resolve(e["start"]) or ""), final(resolve(e["end"]) or "")
        p = {EDGE_RENAME.get(k, k): v for k, v in p0.items() if k != "source"}
        p.update(source="llm", extractor="kg-gen-typed", run_id=run_id, updated_at=ts, llm_edge_id=e["id"])
        if isinstance(p.get("share_pct"), str):  # kg-gen writes "55%"
            p["share_pct"] = float(p["share_pct"].strip().rstrip("%").replace(",", "."))
        ok, why = val.validate_edge(node(s), e["type"], node(d), p)
        if not ok:
            rejected.append({"from": s, "type": e["type"], "to": d, "reason": why, "properties": p})
            st[f"llm_rejected:{why.split(':')[0]}"] += 1
            continue
        key = (s, e["type"], d)
        if key in edges:
            st["llm_edges_already_in_poc"] += 1
            continue
        edges[key] = p
        used_new.update(i for i in (s, d) if i in new_nodes)
        st[f"llm_added:{e['type']}"] += 1
    for i in used_new:
        N[i] = new_nodes[i]
    st["llm_nodes_added"] = len(used_new)

    g_rej = val.enforce_global_constraints(N, edges)
    rejected += g_rej
    st["global_constraint_rejects"] = len(g_rej)

    nxt = 1 + max(int(i.split(":")[1]) for i in ids.values() if i.startswith("rel:") and i.split(":")[1].isdigit())
    rels = []
    for key, p in edges.items():
        if key not in ids:
            ids[key] = f"rel:{nxt}"
            nxt += 1
        rels.append({"id": ids[key], "type": key[1], "start": key[0], "end": key[2], "properties": p})
    return list(N.values()), rels, rejected, st, run_id


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default=os.path.join(REPO_ROOT, "outputs", "rule_graph"))
    ap.add_argument("--fpt", default=os.path.join(FPT_OUT, "fpt_wide3_dedup"))
    ap.add_argument("--decisions", default=os.path.join(FPT_OUT, "merge_decisions.csv"))
    ap.add_argument("--ontology", default=os.path.join(REPO_ROOT, "shared", "ontology", "ontology.json"))
    ap.add_argument("--out", default=os.path.join(REPO_ROOT, "outputs", "final_graph"))
    a = ap.parse_args()
    nodes, rels, rejected, st, run_id = merge(a.base, a.fpt, a.decisions, a.ontology)

    os.makedirs(a.out, exist_ok=True)
    json.dump(nodes, open(os.path.join(a.out, "nodes.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    json.dump(rels, open(os.path.join(a.out, "relationships.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(a.out, "rejected_edges.jsonl"), "w", encoding="utf-8") as f:
        for line in open(os.path.join(a.base, "rejected_edges.jsonl"), encoding="utf-8"):
            f.write(line)
        for r in rejected:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    shutil.copy(os.path.join(a.base, "cleaning_decisions.jsonl"), a.out)

    meta = json.load(open(os.path.join(a.base, "stats.json"), encoding="utf-8"))
    meta.update({
        "base_run_id": meta.get("run_id"), "run_id": run_id, "mode": "rule_build+llm_overlay",
        "llm_overlay": {"base_dir": os.path.relpath(a.base, ROOT), "llm_graph": os.path.relpath(a.fpt, ROOT),
                        "merge_decisions": os.path.relpath(a.decisions, ROOT), **dict(sorted(st.items()))},
        "total_nodes": len(nodes), "total_relationships": len(rels),
        "rejected_count": meta.get("rejected_count", 0) + len(rejected),
        "nodes_by_domain": dict(Counter(n["properties"]["domain"] for n in nodes)),
        "nodes_by_label": dict(Counter(n["labels"][0] for n in nodes)),
        "relationships_by_type": dict(Counter(r["type"] for r in rels)),
        "relationships_by_source": dict(Counter(r["properties"]["source"] for r in rels)),
        "relationships_by_status": dict(Counter(r["properties"]["status"] for r in rels)),
    })
    json.dump(meta, open(os.path.join(a.out, "stats.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    spec = json.load(open(a.ontology, encoding="utf-8"))
    export_sample_subgraph({n["id"]: n for n in nodes}, rels, spec, meta, os.path.join(a.out, "graph_export_sample.json"))
    print(json.dumps({k: meta[k] for k in ("total_nodes", "total_relationships", "rejected_count", "llm_overlay")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
