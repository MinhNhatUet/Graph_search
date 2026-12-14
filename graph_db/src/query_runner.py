"""Executes the 16 Graph Query Scope Scenarios on both exported JSON and live Neo4j 5 Cypher."""
import argparse
import json
import os
import time
from collections import defaultdict


CYPHER_SCENARIOS = [
    {
        "id": "MH-01",
        "group": "Q5-MultiHop",
        "hops": 4,
        "expect_supported": True,
        "question": "Phạm Nhật Vượng giữ chức vụ tại tập đoàn nào -> công ty con -> dự án phát triển -> sự kiện/hoạt động?",
        "chain": "Person -HOLDS_POSITION-> Org <-SUBSIDIARY_OF*0..2- Org -DEVELOPS-> Project -HOSTS-> Event",
        "cypher": (
            "MATCH (p:Person {name: 'Phạm Nhật Vượng'})-[hp:HOLDS_POSITION]->(grp:Organization)"
            "<-[:SUBSIDIARY_OF*0..2]-(sub:Organization)-[:DEVELOPS]->(prj:Project)-[:HOSTS]->(ev:Event) "
            "RETURN p.name + ' (' + hp.role + ') -> ' + grp.name + ' -> ' + sub.name + ' -> ' + prj.name + ' -> ' + ev.name AS item"
        ),
    },
    {
        "id": "MH-02",
        "group": "Q5-MultiHop",
        "hops": 5,
        "expect_supported": True,
        "question": "Từ Phạm Nhật Vượng -> Vingroup -> công ty con -> khu đô thị -> TTTM/phân khu -> cửa hàng thuê mặt bằng?",
        "chain": "Person -HOLDS_POSITION-> Org <-SUBSIDIARY_OF- Org -DEVELOPS-> Project <-PART_OF*0..1- Project <-OPERATES_IN- Org",
        "cypher": (
            "MATCH (p:Person {name: 'Phạm Nhật Vượng'})-[:HOLDS_POSITION]->(grp:Organization)"
            "<-[:SUBSIDIARY_OF*0..2]-(sub:Organization)-[:DEVELOPS]->(prj:Project)"
            "<-[:PART_OF*0..1]-(venue:Project)<-[:OPERATES_IN]-(tenant:Organization) "
            "RETURN DISTINCT prj.name + ' / ' + venue.name + ' <- ' + tenant.name AS item"
        ),
    },
    {
        "id": "MH-03",
        "group": "Q5-MultiHop",
        "hops": 6,
        "expect_supported": True,
        "question": "Tập đoàn ngoài nào vận hành chuỗi cửa hàng thuê mặt bằng ngay trong các dự án thuộc hệ sinh thái ông Phạm Nhật Vượng?",
        "chain": "Person -> Org <- Org -> Project <- Project <- Tenant -BRANCH_OF-> Brand -BRAND_OF-> ExternalGroup",
        "cypher": (
            "MATCH (p:Person {name: 'Phạm Nhật Vượng'})-[:HOLDS_POSITION]->(grp:Organization)"
            "<-[:SUBSIDIARY_OF*0..2]-(dev:Organization)-[:DEVELOPS]->(prj:Project)"
            "<-[:PART_OF*0..1]-(venue:Project)<-[:OPERATES_IN]-(tenant:Organization)"
            "-[:BRANCH_OF]->(br:Brand)-[:BRAND_OF]->(ext_grp:Organization) "
            "WHERE ext_grp.id <> grp.id "
            "RETURN DISTINCT ext_grp.name + ' (qua ' + br.name + ' -> ' + tenant.name + ' tại ' + venue.name + ')' AS item"
        ),
    },
    {
        "id": "MH-04",
        "group": "Q5-MultiHop",
        "hops": 3,
        "expect_supported": True,
        "question": "Dịch vụ vận tải do ông Phạm Nhật Vượng sáng lập dùng xe của hãng nào cung ứng và dòng sản phẩm cụ thể nào?",
        "chain": "Person <-FOUNDED_BY- Org <-SUPPLIES- Org -PRODUCES-> Product",
        "cypher": (
            "MATCH (p:Person {name: 'Phạm Nhật Vượng'})<-[:FOUNDED_BY]-(mob)"
            "<-[:SUPPLIES]-(maker:Organization)-[:PRODUCES]->(prod:Product) "
            "RETURN p.name + ' -> ' + mob.name + ' <- ' + maker.name + ' -> ' + prod.name AS item"
        ),
    },
    {
        "id": "MH-05",
        "group": "Q6-SpatialMerger",
        "hops": 4,
        "expect_supported": True,
        "question": "Các đơn vị bưu điện/bưu cục thuộc địa bàn Tỉnh Phú Thọ mới (sau sáp nhập Vĩnh Phúc, Hòa Bình, Phú Thọ năm 2025)?",
        "chain": "Category <-SUBCATEGORY_OF*- Category <-IN_CATEGORY- Org -LOCATED_IN-> Loc -PART_OF_REGION*0..2-> Prov -MERGED_INTO*0..1-> NewProv",
        "cypher": (
            "MATCH (cat:Category {name: 'Bưu điện & dịch vụ bưu chính công'})<-[:SUBCATEGORY_OF*0..2]-(leaf:Category)"
            "<-[:IN_CATEGORY]-(org:Organization)-[:LOCATED_IN]->(loc:Location)"
            "-[:PART_OF_REGION*0..2]->(prov:Location {level: 'province'})"
            "-[:MERGED_INTO*0..1]->(new_prov:Location {name: 'Phú Thọ', level: 'province'}) "
            "RETURN DISTINCT org.name + ' [' + prov.name + ' -> ' + new_prov.name + ']' AS item"
        ),
    },
    {
        "id": "MH-06",
        "group": "Q2-ConglomerateChain",
        "hops": 3,
        "expect_supported": True,
        "question": "Tập đoàn FPT sở hữu chuỗi nhà thuốc nào và có những cơ sở nào tại Đà Nẵng?",
        "chain": "Org <-BRAND_OF- Brand <-BRANCH_OF- Org -LOCATED_IN-> Loc -PART_OF_REGION*0..2-> Đà Nẵng",
        "cypher": (
            "MATCH (fpt:Organization {name: 'Tập đoàn FPT'})<-[:BRAND_OF]-(br:Brand)"
            "<-[:BRANCH_OF]-(outlet:Organization)-[:LOCATED_IN]->(loc:Location)"
            "-[:PART_OF_REGION*0..2]->(dn:Location {name: 'Đà Nẵng', level: 'province'}) "
            "WHERE br.name CONTAINS 'Long Châu' "
            "RETURN DISTINCT outlet.name + ' (' + loc.name + ')' AS item"
        ),
    },
    {
        "id": "SC-01",
        "group": "Q1-People",
        "hops": 1,
        "expect_supported": True,
        "question": "Danh sách lãnh đạo, nhà khoa học và trưởng văn phòng luật sư đang giữ chức vụ tại các tổ chức?",
        "chain": "Person -HOLDS_POSITION-> Organization",
        "cypher": (
            "MATCH (p:Person)-[r:HOLDS_POSITION]->(o:Organization) "
            "RETURN p.name + ' [' + r.role + '] -> ' + o.name AS item"
        ),
    },
    {
        "id": "SC-02",
        "group": "Q1-Endorser",
        "hops": 1,
        "expect_supported": True,
        "question": "Những nghệ sĩ / KOL nào làm đại sứ thương hiệu (endorser) cho các nhãn hàng?",
        "chain": "Person -ENDORSES-> Brand",
        "cypher": "MATCH (p:Person)-[:ENDORSES]->(b:Brand) RETURN p.name + ' -> ' + b.name AS item",
    },
    {
        "id": "SC-03",
        "group": "Q2-OwnershipMA",
        "hops": 1,
        "expect_supported": True,
        "question": "Các thương vụ mua lại (M&A) và quan hệ nắm giữ cổ phần đã xác thực trong Graph?",
        "chain": "Org -ACQUIRED|OWNS-> Org",
        "cypher": (
            "MATCH (a:Organization)-[r:ACQUIRED|OWNS]->(b) "
            "RETURN a.name + ' -[' + type(r) + coalesce(' ' + toString(r.share_pct) + '%', '') + ']-> ' + b.name AS item"
        ),
    },
    {
        "id": "SC-04",
        "group": "Q2-ChainAddress",
        "hops": 3,
        "expect_supported": True,
        "question": "Các cơ sở Highlands Coffee tại Hà Nội có địa chỉ đường phố chi tiết?",
        "chain": "Brand <-BRANCH_OF- Org -LOCATED_IN-> Loc -PART_OF_REGION*0..2-> Hà Nội + HAS_ADDRESS -> Address",
        "cypher": (
            "MATCH (b:Brand {name: 'Highlands Coffee'})<-[:BRANCH_OF]-(o:Organization)"
            "-[:LOCATED_IN]->(loc:Location)-[:PART_OF_REGION*0..2]->(:Location {name: 'Hà Nội', level: 'province'}) "
            "MATCH (o)-[:HAS_ADDRESS]->(addr:Address)-[:ON_STREET]->(st:Street) "
            "RETURN DISTINCT o.name + ' @ ' + addr.name + ' (' + loc.name + ')' AS item"
        ),
    },
    {
        "id": "SC-05",
        "group": "Q3-UrbanProject",
        "hops": 1,
        "expect_supported": True,
        "question": "Các bệnh viện, trường học, cửa hàng đang vận hành bên trong các đại đô thị Vinhomes (Smart City, Central Park, Ocean Park)?",
        "chain": "Organization -OPERATES_IN-> Project",
        "cypher": (
            "MATCH (o:Organization)-[:OPERATES_IN]->(p:Project) "
            "WHERE p.name CONTAINS 'Vinhomes' "
            "RETURN o.name + ' -> ' + p.name AS item"
        ),
    },
    {
        "id": "SC-06",
        "group": "Q4-Events",
        "hops": 2,
        "expect_supported": True,
        "question": "Các sự kiện, giải thưởng, lễ hội được tổ chức/tài trợ bởi doanh nghiệp kèm địa phương diễn ra?",
        "chain": "Organization -ORGANIZES|SPONSORS-> Event -HELD_IN-> Location",
        "cypher": (
            "MATCH (o:Organization)-[r:ORGANIZES|SPONSORS]->(ev:Event)-[:HELD_IN]->(loc:Location) "
            "RETURN o.name + ' -[' + type(r) + ']-> ' + ev.name + ' @ ' + loc.name AS item"
        ),
    },
    {
        "id": "SC-07",
        "group": "Q6-StreetAddress",
        "hops": 2,
        "expect_supported": True,
        "question": "Các cơ sở có địa chỉ số nhà cụ thể trên đường Nguyễn Khang (Hà Nội) và đơn vị hành chính tương ứng?",
        "chain": "Organization -HAS_ADDRESS-> Address -ON_STREET-> Street {name:'Nguyễn Khang'}",
        "cypher": (
            "MATCH (st:Street {name: 'Nguyễn Khang', province: 'Hà Nội'})<-[:ON_STREET]-(addr:Address)<-[:HAS_ADDRESS]-(org:Organization) "
            "OPTIONAL MATCH (addr)-[:LOCATED_IN]->(loc:Location) "
            "RETURN org.name + ' | ĐC: ' + addr.name + ' | Khu vực: ' + coalesce(loc.name, '') AS item"
        ),
    },
    {
        "id": "SC-08",
        "group": "Q7-EnrichedRegistry",
        "hops": 2,
        "expect_supported": True,
        "question": "Các doanh nghiệp đã đối soát Mã số thuế (MST) từ dữ liệu đăng ký kinh doanh kèm ngành nghề & địa phương?",
        "chain": "Organization {tax_code IS NOT NULL} -LOCATED_IN-> Location",
        "cypher": (
            "MATCH (org:Organization)-[:LOCATED_IN]->(loc:Location) "
            "WHERE org.tax_code IS NOT NULL "
            "RETURN org.name + ' (MST: ' + org.tax_code + ', ' + coalesce(org.operating_status, '') + ') @ ' + loc.name AS item"
        ),
    },
    {
        "id": "UN-01",
        "group": "Out-of-Scope",
        "hops": 1,
        "expect_supported": False,
        "question": "[Giới hạn dữ liệu] Ai là Tổng Giám đốc của Công ty Cổ phần Du lịch và Sự kiện Crown Travel?",
        "chain": "Person -HOLDS_POSITION-> Organization (Không có dữ liệu người đại diện SMEs)",
        "cypher": (
            "MATCH (p:Person)-[r:HOLDS_POSITION]->(o:Organization) "
            "WHERE o.name CONTAINS 'Crown Travel' "
            "RETURN p.name AS item"
        ),
    },
    {
        "id": "UN-02",
        "group": "Out-of-Scope",
        "hops": 1,
        "expect_supported": False,
        "question": "[Giới hạn dữ liệu] Công ty nào cung ứng nguyên liệu cà phê cho Cafe Cốt Dừa Cô Hạnh?",
        "chain": "Organization -SUPPLIES-> Organization (Không có dữ liệu giao thương nội bộ hộ KD)",
        "cypher": (
            "MATCH (sup:Organization)-[:SUPPLIES]->(o:Organization) "
            "WHERE o.name CONTAINS 'Cafe Cốt Dừa Cô Hạnh' "
            "RETURN sup.name AS item"
        ),
    },
]


def run_on_neo4j(uri: str, user: str, password: str, out_path: str) -> dict:
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(uri, auth=(user, password))
    driver.verify_connectivity()
    results = []
    with driver.session() as session:
        # Warm up query planner connection
        session.run("RETURN 1").consume()
        for sc in CYPHER_SCENARIOS:
            t0 = time.perf_counter()
            rows = [rec["item"] for rec in session.run(sc["cypher"])]
            cold_ms = round((time.perf_counter() - t0) * 1000, 2)

            t1 = time.perf_counter()
            rows = [rec["item"] for rec in session.run(sc["cypher"])]
            warm_ms = round((time.perf_counter() - t1) * 1000, 2)

            results.append({
                "id": sc["id"],
                "group": sc["group"],
                "hops": sc["hops"],
                "question": sc["question"],
                "chain": sc["chain"],
                "expect_supported": sc["expect_supported"],
                "actual_supported": len(rows) > 0,
                "expectation_met": (len(rows) > 0) == sc["expect_supported"],
                "result_count": len(rows),
                "cold_ms": cold_ms,
                "warm_ms": warm_ms,
                "sample_answers": rows[:8],
            })
    driver.close()

    summary = {
        "engine": "Neo4j 5 Community (Bolt Cypher)",
        "total_scenarios": len(results),
        "expectations_met": sum(1 for r in results if r["expectation_met"]),
        "supported_scenarios_passing": sum(1 for r in results if r["expect_supported"] and r["actual_supported"]),
        "avg_warm_latency_ms": round(sum(r["warm_ms"] for r in results) / len(results), 2),
        "max_warm_latency_ms": max(r["warm_ms"] for r in results),
        "scenarios": results,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in summary.items() if k != "scenarios"}, ensure_ascii=False, indent=2))
    for r in results:
        status = "PASS" if r["expectation_met"] else "FAIL"
        print(f"[{status}] {r['id']} ({r['hops']} hops, {r['warm_ms']}ms): count={r['result_count']} | {r['sample_answers'][:2]}")
    return summary


def run_on_json(export_dir: str, out_path: str) -> dict:
    """Lightweight offline verification over exported nodes.json & relationships.json when Neo4j is not used."""
    nodes = {n["id"]: n for n in json.load(open(os.path.join(export_dir, "nodes.json"), encoding="utf-8"))}
    rels = json.load(open(os.path.join(export_dir, "relationships.json"), encoding="utf-8"))
    out = defaultdict(lambda: defaultdict(list))
    inc = defaultdict(lambda: defaultdict(list))
    for r in rels:
        out[r["start"]][r["type"]].append((r["end"], r["properties"]))
        inc[r["end"]][r["type"]].append((r["start"], r["properties"]))

    # Verify MH-01 4-hop chain directly on JSON
    t0 = time.perf_counter()
    mh01 = []
    p_id = "person:pham-nhat-vuong"
    if p_id in nodes:
        for grp_id, hp in out[p_id].get("holds_position", []):
            subs = {grp_id} | {s for s, _ in inc[grp_id].get("subsidiary_of", [])}
            for sub_id in subs:
                for prj_id, _ in out[sub_id].get("develops", []):
                    for ev_id, _ in out[prj_id].get("hosts", []):
                        mh01.append(
                            f"{nodes[p_id]['properties']['name']} ({hp.get('role')}) -> "
                            f"{nodes[grp_id]['properties']['name']} -> {nodes[sub_id]['properties']['name']} -> "
                            f"{nodes[prj_id]['properties']['name']} -> {nodes[ev_id]['properties']['name']}"
                        )
    summary = {
        "engine": "In-Memory JSON Verifier",
        "mh01_count": len(mh01),
        "mh01_ms": round((time.perf_counter() - t0) * 1000, 2),
        "mh01_samples": mh01,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--export-dir", default=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "outputs", "final_graph"))
    ap.add_argument("--neo4j", action="store_true")
    ap.add_argument("--uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7689"))
    ap.add_argument("--user", default=os.getenv("NEO4J_USER", "neo4j"))
    ap.add_argument("--password", default=os.getenv("NEO4J_PASSWORD", "kgpassword"))
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "outputs", "final_graph", "query_benchmark.json"))
    args = ap.parse_args()
    if args.neo4j:
        run_on_neo4j(args.uri, args.user, args.password, args.out)
    else:
        run_on_json(args.export_dir, args.out)


if __name__ == "__main__":
    main()
