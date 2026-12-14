"""Idempotent, Batched Neo4j 5 Ingestion & Incremental Update Loader.

Features:
- Creates UNIQUE constraints on `id` for all 11 Ontology node labels.
- Creates lookup indexes on `name`, `tax_code`, `level`, and `era` for millisecond multi-hop anchor lookup.
- Uses `UNWIND ... MERGE` batches (default 5,000 rows/tx) for high throughput and idempotency.
- Cleans superseded single-cardinality relationships (`LOCATED_IN`, `HELD_IN`, `BRANCH_OF`, `HAS_ADDRESS`) on incremental updates.
"""
import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict

from neo4j import GraphDatabase

LABELS = [
    "Person", "Organization", "Brand", "Project", "Facility",
    "Product", "ProductionArea", "Event", "Location", "Address", "Street", "Category",
]
SINGLE_OUT_RELS = {"LOCATED_IN", "HELD_IN", "BRANCH_OF", "HAS_ADDRESS"}


def flat_props(p: dict) -> dict:
    out = {}
    for k, v in p.items():
        if v is None or isinstance(v, dict):
            continue
        if isinstance(v, list):
            out[k] = [str(x) for x in v if x is not None]
        else:
            out[k] = v
    return out


def wait_for_neo4j(driver, retries: int = 60, delay: float = 2.0):
    for _ in range(retries):
        try:
            driver.verify_connectivity()
            return
        except Exception:
            time.sleep(delay)
    sys.exit("ERROR: Neo4j is not reachable after waiting.")


def load_to_neo4j(uri: str, user: str, password: str, export_dir: str, batch_size: int = 5000, wipe_first: bool = False) -> dict:
    t0 = time.time()
    nodes = json.load(open(os.path.join(export_dir, "nodes.json"), encoding="utf-8"))
    rels = json.load(open(os.path.join(export_dir, "relationships.json"), encoding="utf-8"))

    driver = GraphDatabase.driver(uri, auth=(user, password))
    wait_for_neo4j(driver)

    with driver.session() as session:
        if wipe_first:
            while True:
                deleted = session.run("MATCH (n) WITH n LIMIT 25000 DETACH DELETE n RETURN count(*) AS c").single()["c"]
                if deleted == 0:
                    break

        # 1. Schema Constraints & Indexes
        for lb in LABELS:
            session.run(f"CREATE CONSTRAINT {lb.lower()}_id_uniq IF NOT EXISTS FOR (n:{lb}) REQUIRE n.id IS UNIQUE").consume()
            session.run(f"CREATE INDEX {lb.lower()}_name_idx IF NOT EXISTS FOR (n:{lb}) ON (n.name)").consume()
        session.run("CREATE INDEX org_tax_code_idx IF NOT EXISTS FOR (n:Organization) ON (n.tax_code)").consume()
        session.run("CREATE INDEX loc_level_idx IF NOT EXISTS FOR (n:Location) ON (n.level)").consume()

        # 2. Batched Node Upsert (MERGE on id)
        t_nodes = time.time()
        by_label = defaultdict(list)
        for n in nodes:
            by_label[n["labels"][0]].append({"id": n["id"], "props": flat_props(n["properties"])})
        for lb, rows in by_label.items():
            for i in range(0, len(rows), batch_size):
                session.run(
                    f"UNWIND $rows AS r MERGE (n:{lb} {{id: r.id}}) SET n += r.props",
                    rows=rows[i : i + batch_size],
                ).consume()
        node_secs = round(time.time() - t_nodes, 2)

        # 3. Batched Relationship Upsert (grouped by type + endpoint labels to hit unique indexes)
        t_rels = time.time()
        label_of = {n["id"]: n["labels"][0] for n in nodes}
        by_triple_type = defaultdict(list)
        pair_n = Counter((r["start"], r["type"], r["end"]) for r in rels)
        for r in rels:
            s_lb, e_lb = label_of.get(r["start"]), label_of.get(r["end"])
            if s_lb and e_lb:
                by_triple_type[(r["type"].upper(), s_lb, e_lb)].append(
                    {"s": r["start"], "e": r["end"], "props": flat_props(r["properties"]),
                     "id": r["id"] if pair_n[(r["start"], r["type"], r["end"])] > 1 else None}
                )

        for (rt, s_lb, e_lb), rows in by_triple_type.items():
            for i in range(0, len(rows), batch_size):
                chunk = rows[i : i + batch_size]
                if rt in SINGLE_OUT_RELS:
                    session.run(
                        f"UNWIND $rows AS r "
                        f"MATCH (a:{s_lb} {{id: r.s}}) "
                        f"OPTIONAL MATCH (a)-[old:{rt}]->(other) WHERE other.id <> r.e "
                        f"DELETE old "
                        f"WITH a, r "
                        f"MATCH (b:{e_lb} {{id: r.e}}) "
                        f"MERGE (a)-[x:{rt}]->(b) SET x += r.props",
                        rows=chunk,
                    ).consume()
                else:
                    session.run(
                        f"UNWIND $rows AS r "
                        f"MATCH (a:{s_lb} {{id: r.s}}) "
                        f"MATCH (b:{e_lb} {{id: r.e}}) "
                        f"WITH a, b, r WHERE r.id IS NULL "
                        f"MERGE (a)-[x:{rt}]->(b) SET x += r.props",
                        rows=chunk,
                    ).consume()
                    # several edges on one pair (one person, two titles at the same company): keyed by edge id
                    session.run(
                        f"UNWIND $rows AS r "
                        f"MATCH (a:{s_lb} {{id: r.s}}) "
                        f"MATCH (b:{e_lb} {{id: r.e}}) "
                        f"WITH a, b, r WHERE r.id IS NOT NULL "
                        f"MERGE (a)-[x:{rt} {{id: r.id}}]->(b) SET x += r.props",
                        rows=chunk,
                    ).consume()
        rel_secs = round(time.time() - t_rels, 2)

        db_nodes = session.run("MATCH (n) RETURN count(n) AS c").single()["c"]
        db_rels = session.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]

    driver.close()
    report = {
        "neo4j_uri": uri,
        "exported_nodes": len(nodes),
        "exported_relationships": len(rels),
        "neo4j_nodes": db_nodes,
        "neo4j_relationships": db_rels,
        "node_load_seconds": node_secs,
        "relationship_load_seconds": rel_secs,
        "total_seconds": round(time.time() - t0, 2),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main():
    ap = argparse.ArgumentParser(description="Load exported Knowledge Graph JSON into Neo4j 5.")
    ap.add_argument("--uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7689"))
    ap.add_argument("--user", default=os.getenv("NEO4J_USER", "neo4j"))
    ap.add_argument("--password", default=os.getenv("NEO4J_PASSWORD", "kgpassword"))
    ap.add_argument("--export-dir", default=os.getenv("EXPORT_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "outputs", "final_graph")))
    ap.add_argument("--batch-size", type=int, default=int(os.getenv("BATCH_SIZE", "5000")))
    ap.add_argument("--wipe", action="store_true", help="Clear database before initial clean load")
    args = ap.parse_args()
    load_to_neo4j(args.uri, args.user, args.password, args.export_dir, args.batch_size, args.wipe)


if __name__ == "__main__":
    main()
