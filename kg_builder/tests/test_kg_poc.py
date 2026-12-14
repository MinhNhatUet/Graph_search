"""Unit & Integration Tests for Ontology Validation, Dedup, Conflict Guard, LLM Safeguards & Incremental Upsert."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(ROOT)
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from desc_extractor import extract_from_description, extract_lawyer_person  # noqa: E402
from kg_pipeline import parse_args, run_pipeline  # noqa: E402
from llm_extractor import ControlledLLMExtractor  # noqa: E402
from ontology_validator import OntologyValidator  # noqa: E402
from poi_company_enricher import PoiCompanyEnricher  # noqa: E402


ONTO_PATH = os.path.join(REPO_ROOT, "shared", "ontology", "ontology.json")


class TestOntologyAndPipeline(unittest.TestCase):
    def setUp(self):
        self.validator = OntologyValidator(ONTO_PATH)

    def test_domain_range_and_required_role(self):
        person = {"id": "p1", "labels": ["Person"], "properties": {"name": "Ông A", "domain": "people"}}
        org = {"id": "o1", "labels": ["Organization"], "properties": {"name": "Công ty B", "domain": "economy"}}
        base_prov = {"source": "seed_verified", "confidence": 0.9, "status": "accepted", "evidence": "test", "run_id": "r1"}

        # Missing required `role` on holds_position -> rejected
        ok, err = self.validator.validate_edge(person, "holds_position", org, dict(base_prov))
        self.assertFalse(ok)
        self.assertIn("missing_required_edge_prop", err)

        # Valid holds_position with role -> accepted
        ok2, _ = self.validator.validate_edge(person, "holds_position", org, {**base_prov, "role": "Chủ tịch"})
        self.assertTrue(ok2)

        # Reversed domain/range (Org -> holds_position -> Person) -> rejected
        ok3, err3 = self.validator.validate_edge(org, "holds_position", person, {**base_prov, "role": "Chủ tịch"})
        self.assertFalse(ok3)
        self.assertIn("invalid_domain", err3)

    def test_dag_cycle_detection_and_max_out(self):
        nodes = {
            "o1": {"id": "o1", "labels": ["Organization"], "properties": {"name": "A", "domain": "economy"}},
            "o2": {"id": "o2", "labels": ["Organization"], "properties": {"name": "B", "domain": "economy"}},
            "o3": {"id": "o3", "labels": ["Organization"], "properties": {"name": "C", "domain": "economy"}},
            "l1": {"id": "l1", "labels": ["Location"], "properties": {"name": "Hà Nội", "domain": "shared", "level": "province"}},
            "l2": {"id": "l2", "labels": ["Location"], "properties": {"name": "Cầu Giấy", "domain": "shared", "level": "district"}},
        }
        edges = {
            ("o1", "subsidiary_of", "o2"): {"source": "rule", "confidence": 0.95, "status": "accepted", "evidence": "e1", "run_id": "r"},
            ("o2", "subsidiary_of", "o3"): {"source": "rule", "confidence": 0.90, "status": "accepted", "evidence": "e2", "run_id": "r"},
            ("o3", "subsidiary_of", "o1"): {"source": "llm", "confidence": 0.60, "status": "candidate", "evidence": "e3", "run_id": "r"},
            ("o1", "located_in", "l1"): {"source": "rule", "confidence": 0.90, "status": "accepted", "evidence": "prov", "run_id": "r"},
            ("o1", "located_in", "l2"): {"source": "rule", "confidence": 0.90, "status": "accepted", "evidence": "dist", "run_id": "r"},
        }
        rejected = self.validator.enforce_global_constraints(nodes, edges)
        self.assertEqual(len(rejected), 2)
        # Weak cycle-inducing edge o3 -> o1 must be removed
        self.assertNotIn(("o3", "subsidiary_of", "o1"), edges)
        # Finer granularity district l2 kept over province l1
        self.assertIn(("o1", "located_in", "l2"), edges)
        self.assertNotIn(("o1", "located_in", "l1"), edges)

    def test_poi_cross_province_conflict_guard(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8-sig") as tf:
            tf.write(
                "id,canonical_name,poi_match_count,poi_attributes_json,company_match_count,company_attributes_json,"
                "poi_variant_exact_match_count,poi_variant_exact_attributes_json,company_variant_exact_match_count,company_variant_exact_attributes_json\n"
            )
            poi_json = json.dumps([{"name": "Line Coffee", "province": "Hồ Chí Minh", "district": "Bình Thạnh", "lat": "10.79", "lon": "106.70", "_match_method": "exact_after_removing_E_location_suffix"}]).replace('"', '""')
            tf.write(f'e1,"Line Coffee (Tp. Quảng Ngãi, Quảng Ngãi)",1,"{poi_json}",0,[],0,[],0,[]\n')
            csv_path = tf.name
        try:
            enricher = PoiCompanyEnricher(csv_path)
            res = enricher.enrich(["e1"], stated_province="Quảng Ngãi")
            self.assertNotIn("lat", res["node_props"])
            self.assertEqual(enricher.stats["poi_province_conflict_blocked"], 1)
        finally:
            os.remove(csv_path)

    def test_description_and_lawyer_extraction(self):
        lw = extract_lawyer_person("Văn phòng luật sư Lê Đăng Liệu (Quận 1, TP.HCM)")
        self.assertIsNotNone(lw)
        self.assertEqual(lw[1], "Lê Đăng Liệu")
        vpcc = extract_lawyer_person("Văn phòng công chứng Nguyễn Văn Bảy (Cầu Giấy, Hà Nội)")
        self.assertIsNotNone(vpcc)
        self.assertEqual(vpcc[2], "Trưởng văn phòng công chứng")
        self.assertIsNone(extract_lawyer_person("Văn phòng luật sư Quốc Tế Á Châu (Hà Nội)"))

        desc = (
            "Xanh SM là thương hiệu dịch vụ gọi xe taxi điện đầu tiên tại Việt Nam, "
            "được thành lập ngày 6/3/2023 bởi Chủ tịch Tập đoàn Vingroup Phạm Nhật Vượng."
        )
        out = extract_from_description("org:xanh-sm", "Organization", "Xanh SM", desc)
        rel_types = {e["type"] for e in out["edges"]}
        self.assertIn("holds_position", rel_types)
        self.assertIn("founded_by", rel_types)

    def test_controlled_llm_hallucination_guard(self):
        text = "Công ty Cổ phần VinBigData được thành lập tháng 9/2021 với vốn điều lệ 470,8 tỷ đồng, thuộc Tập đoàn Vingroup."

        def fake_llm(_prompt):
            return {
                "relations": [
                    {
                        "direction": "out",
                        "rel_type": "subsidiary_of",
                        "other_name": "Tập đoàn Vingroup",
                        "other_label": "Organization",
                        "confidence": 0.85,
                        "evidence_quote": "thuộc Tập đoàn Vingroup",
                    },
                    {
                        "direction": "in",
                        "rel_type": "holds_position",
                        "other_name": "Nguyễn Văn Ảo Giác",
                        "other_label": "Person",
                        "role": "CEO",
                        "confidence": 0.95,
                        "evidence_quote": "Ông Nguyễn Văn Ảo Giác là CEO hiện tại",
                    },
                ]
            }

        ext = ControlledLLMExtractor(self.validator.spec, mock_fn=fake_llm)
        res = ext.extract_for_entity("org:vinbigdata", "Organization", "Công ty CP VinBigData", text)
        self.assertEqual(len(res["edges"]), 1)
        self.assertEqual(res["edges"][0]["type"], "subsidiary_of")
        self.assertEqual(ext.stats["rejected_hallucinated_quote"], 1)

    def test_incremental_upsert_and_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            init_jsonl = os.path.join(tmp, "init.jsonl")
            delta_jsonl = os.path.join(tmp, "delta.jsonl")
            out_dir = os.path.join(tmp, "export")

            recs = [
                {
                    "id": "u1",
                    "canonical_name": "Cafe Cốt Dừa Cô Hạnh - 231 Nguyễn Khang (Quận Cầu Giấy, Hà Nội)",
                    "description": None,
                    "attrs": {"path": "E › Dịch vụ lưu trú & ăn uống › Cà phê & quán đồ uống", "tier": "Tlast"},
                    "aliases": [],
                },
                {
                    "id": "u2",
                    "canonical_name": "Cafe Cốt Dừa Cô Hạnh - 231 Nguyễn Khang (Quận Cầu Giấy, Hà Nội)",
                    "description": None,
                    "attrs": {"path": "E › Dịch vụ lưu trú & ăn uống › Cà phê & quán đồ uống", "tier": "Tlast"},
                    "aliases": ["Cô Hạnh Cafe"],
                },
            ]
            with open(init_jsonl, "w", encoding="utf-8") as f:
                for r in recs:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")

            args1 = parse_args([
                "--input-jsonl", init_jsonl,
                "--poi-company-csv", "",
                "--poi-sqlite", "",
                "--old-prov-csv", "",
                "--new-prov-csv", "",
                "--vn-admin-dir", "",
                "--out-dir", out_dir,
            ])
            run_pipeline(args1)
            nodes1 = {n["id"]: n for n in json.load(open(os.path.join(out_dir, "nodes.json"), encoding="utf-8"))}
            self.assertIn("u1", nodes1)
            self.assertNotIn("u2", nodes1)
            self.assertEqual(set(nodes1["u1"]["properties"]["source_ids"]), {"u1", "u2"})

            # Incremental update: relocate u1 to Đà Nẵng and verify single located_in edge is replaced cleanly
            updated = {
                "id": "u1",
                "canonical_name": "Cafe Cốt Dừa Cô Hạnh (Đà Nẵng)",
                "description": "Cơ sở mới chuyển về thành phố Đà Nẵng.",
                "attrs": {"path": "E › Dịch vụ lưu trú & ăn uống › Cà phê & quán đồ uống", "tier": "Tlast"},
                "aliases": [],
            }
            with open(delta_jsonl, "w", encoding="utf-8") as f:
                f.write(json.dumps(updated, ensure_ascii=False) + "\n")

            args2 = parse_args([
                "--existing-export", out_dir,
                "--incremental-jsonl", delta_jsonl,
                "--poi-company-csv", "",
                "--poi-sqlite", "",
                "--old-prov-csv", "",
                "--new-prov-csv", "",
                "--vn-admin-dir", "",
                "--out-dir", out_dir,
            ])
            run_pipeline(args2)
            rels2 = json.load(open(os.path.join(out_dir, "relationships.json"), encoding="utf-8"))
            loc_edges = [r for r in rels2 if r["start"] == "u1" and r["type"] == "located_in"]
            self.assertEqual(len(loc_edges), 1)
            self.assertEqual(loc_edges[0]["end"], "loc:p:da-nang")


class TestLearnedEventBranches(unittest.TestCase):
    def test_branch_of_mostly_events_relabels_undecided_names(self):
        from kg_pipeline import event_branches
        def rec(n, branch):
            return {"id": n, "canonical_name": n, "attrs": {"path": f"G › {branch} › x", "tier": "T5"}}
        fires = [rec(f"Vụ cháy số {i}", "Hỏa hoạn") for i in range(12)] + [rec("Kho xăng Đức Giang bốc cháy", "Hỏa hoạn")]
        firms = [rec(f"Công ty Số {i}", "Doanh nghiệp") for i in range(12)] + [rec("Kho xăng Đức Giang", "Doanh nghiệp")]
        nodes = event_branches(fires + firms)
        self.assertIn("Hỏa hoạn › x", nodes)               # get_path drops the branch letter
        self.assertNotIn("Doanh nghiệp › x", nodes)


class TestProductionAreaAndNTM(unittest.TestCase):
    def test_area_links_specialty_and_ntm_sets_ward_attribute(self):
        gi = "E › Nông nghiệp › Vùng nông sản & chỉ dẫn địa lý (GI) nông nghiệp"
        recs = [
            {"id": "a1", "canonical_name": "Vùng vải thiều Lục Ngạn Bắc Giang", "attrs": {"path": gi, "tier": "T2"}},
            {"id": "a2", "canonical_name": "Vùng trồng nấm rơm ĐBSCL", "attrs": {"path": gi, "tier": "T2"}},
            {"id": "p1", "canonical_name": "Chỉ dẫn địa lý vải thiều Lục Ngạn", "attrs": {"path": gi, "tier": "T2"}},
            {"id": "n1", "canonical_name": "Xã Lê Thanh (Mỹ Đức, Hà Nội)",
             "attrs": {"path": "E › Phát triển nông thôn › Xã & khu dân cư đạt chuẩn nông thôn mới › Xã đạt chuẩn nông thôn mới kiểu mẫu", "tier": "T6"}},
            {"id": "h1", "canonical_name": "Xã Trừ Văn Thố (Bàu Bàng, Bình Dương) Anh hùng",
             "attrs": {"path": "G › Danh hiệu › Tập thể được phong Anh hùng Lực lượng vũ trang nhân dân (đơn vị, địa phương)", "tier": "T6"}},
            {"id": "o1", "canonical_name": "Bia Hơi Hà Nội - 7A Quốc Tử Giám (Quận Đống Đa, Hà Nội)", "attrs": {"path": "E › Ẩm thực › Quán bia", "tier": "T5"}},
            {"id": "o2", "canonical_name": "Bia Hơi Hà Nội - 7A Quốc Tử Giám (Quận Đống Đa)", "attrs": {"path": "E › Ẩm thực › Quán bia", "tier": "T5"}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "in.jsonl")
            with open(src, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in recs)
            run_pipeline(parse_args(["--input-jsonl", src, "--poi-company-csv", "", "--poi-sqlite", "", "--old-prov-csv", "",
                                     "--new-prov-csv", "", "--out-dir", os.path.join(tmp, "out")]))
            nodes = {n["id"]: n for n in json.load(open(os.path.join(tmp, "out", "nodes.json"), encoding="utf-8"))}
            rels = json.load(open(os.path.join(tmp, "out", "relationships.json"), encoding="utf-8"))
        self.assertEqual(nodes["a1"]["labels"], ["ProductionArea"])
        self.assertEqual(nodes["a1"]["properties"]["crop"], "vải thiều")
        self.assertNotIn("a2", nodes)                                  # no administrative place
        self.assertIn(("a1", "produces", "p1"), {(r["start"], r["type"], r["end"]) for r in rels})
        ntm = [n for n in nodes.values() if n["properties"].get("ntm_level")]
        self.assertEqual([(n["properties"]["name"], n["properties"]["ntm_level"]) for n in ntm], [("Xã Lê Thanh", "kiểu mẫu")])
        self.assertNotIn("n1", nodes)                                  # annotates the official ward, no new node
        honored = [n["properties"]["name"] for n in nodes.values() if n["properties"].get("honor")]
        self.assertEqual(honored, ["Xã Trừ Văn Thố"])                  # place paren sits before the honor tail
        self.assertEqual(len({"o1", "o2"} & set(nodes)), 1)            # same outlet at the same address: one node


class TestSqlitePoiEnrichment(unittest.TestCase):
    def _enricher(self, tmp, rows):
        import sqlite3
        db = os.path.join(tmp, "p.db")
        c = sqlite3.connect(db)
        c.execute("create table places (name, name_norm, raw_address, ward, district, province, phone, website, confidence, lat, lon, source_id)")
        c.executemany("insert into places values (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        c.commit(); c.close()
        return PoiCompanyEnricher(None, poi_sqlite_path=db)

    def test_street_anchor_gives_poi_but_name_alone_gives_province_only(self):
        row = lambda n, addr, prov, i: (n, n.lower(), addr, "Phường A", "Quận B", prov, "0123", "", 0.9, 10.1, 106.1, i)
        with tempfile.TemporaryDirectory() as tmp:
            e = self._enricher(tmp, [row("Quán Hương Lài", "12 Lê Lợi", "Hà Nội", "1"), row("Bánh Ướt Cô Sáu", "3 Hai Bà Trưng", "Đà Nẵng", "2"),
                                     *[row(f"Quán {i}", "x", "Hà Nội", f"f{i}") for i in range(30)]])
            e.prepare_head_index(["Quán Hương Lài", "Bánh Ướt Cô Sáu"] + [f"Quán {i}" for i in range(30)])
            r = e.enrich([], None, head_name="Quán Hương Lài", stated_street="Lê Lợi", stated_house_no="12")
            self.assertEqual((r["geo"]["province"], r["node_props"].get("lat")), ("Hà Nội", 10.1))
            r = e.enrich([], None, head_name="Bánh Ướt Cô Sáu")                 # no address anchor: province only
            self.assertEqual((r["geo"]["province"], "lat" in r["node_props"]), ("Đà Nẵng", False))
            self.assertIn("quan", e.generic_tokens)                             # mined: in most heads, so not distinctive
            self.assertNotIn("sau", e.generic_tokens)


if __name__ == "__main__":
    unittest.main()


class TestBrandIsLeftmost(unittest.TestCase):
    def test_venue_after_brand_does_not_win(self):
        from ner_gazetteer import BrandDict
        b = BrandDict(os.path.join(REPO_ROOT, "shared", "gazetteer", "brands.csv"))
        self.assertEqual(b.match("Katinat FPT Software", "")[0], "Katinat")
        self.assertEqual(b.match("Lotteria - CoopMart Bảo Lộc", "")[0], "Lotteria")


class TestEntityCleaner(unittest.TestCase):
    def test_cleaning_rules(self):
        import runpy
        runpy.run_path(os.path.join(SRC, "entity_cleaner.py"), run_name="__main__")  # asserts inside


class TestAddressParserFixes(unittest.TestCase):
    def test_building_code_city_tail_and_district_override(self):
        import kg_pipeline as K
        from ner_rules import Parser
        gaz = K.build_admin_gazetteer([], os.path.join(REPO_ROOT, "shared", "gazetteer", "vn_admin"))
        from ner_gazetteer import key
        from street_evidence import StreetEvidence
        ev = StreetEvidence()
        for _ in range(5):
            ev.add("614 Lạc Long Quân", "Tây Hồ", "Hà Nội")
        for _ in range(60):
            ev.add("1 Phố Khác", "Sóc Sơn", "Hà Nội")
        p = Parser(gaz, {}, ev)
        m = p.parse("Highlands Coffee - 614 Lạc Long Quân - Tây Hồ (Huyện Sóc Sơn, Hà Nội)")
        self.assertEqual(m.district[1], "Tây Hồ")
        m = p.parse("Highlands Coffee - CT2 Nghĩa Đô HN (Quận Bắc Từ Liêm, Hà Nội)")
        self.assertIsNone(m.street)
        m = p.parse("Highlands Coffee - 24H Phố Tố Hữu Hà Nội (Quận Hà Đông, Hà Nội)")
        self.assertEqual(m.street, "Tố Hữu")
        m = p.parse("Miến Trộn Cô Chín - Hai Bà Trưng (Quận Hoàn Kiếm, Hà Nội)")
        self.assertEqual(m.district[1], "Hoàn Kiếm")       # bare name without address = street, keep paren
        m = p.parse("Trà Sữa - 12 Lạc Long Quân (Huyện Sóc Sơn, Hà Nội)")
        self.assertIsNone(m.district)                       # street never in a well-covered district: drop, flag
        self.assertEqual(m.district_conflict, ("Sóc Sơn", "tay ho"))
        p.lexicon.update({key(x): x for x in ("Yên Hòa", "Cầu Giấy")})
        m = p.parse("Mầm Non X - Yên Hòa, Cầu Giấy")
        self.assertEqual((m.street, key(m.ward[1]), m.district[1]), (None, key("Yên Hoà"), "Cầu Giấy"))
        p.lexicon.update({key(x): x for x in ("Thảo Điền", "Nguyễn Bá Lân")})
        m = p.parse("Nha khoa - Thảo Điền, 27 Nguyễn Bá Lân (Tp. Thủ Đức, TP.HCM)")
        self.assertEqual((m.house_no, m.street), ("27", "Nguyễn Bá Lân"))
        p.lexicon.update({key(x): x for x in ("Huế", "Lưu Hữu Phước", "Lạc Long Quân", "Tố Hữu")})
        m = p.parse("AHA Cafe 125 Phố Huế (Hai Bà Trưng, Hà Nội)")
        self.assertEqual(m.street, "Huế")                   # street named after another province is real
        self.assertIsNone(p.parse("Phở Số 1 Hà Nội").street)
        m = p.parse("Bánh Đa - CT2A Lưu Hữu Phước (Quận Nam Từ Liêm, Hà Nội)")
        self.assertEqual((m.house_no, m.street), (None, "Lưu Hữu Phước"))


class TestChainEvidence(unittest.TestCase):
    def test_find_chains_uses_mined_evidence(self):
        from types import SimpleNamespace as NS
        from kg_pipeline import find_chains
        provs = ["Hà Nội", "Đà Nẵng", "Huế", "Cần Thơ", "Nghệ An", "Lào Cai"]
        parsed, by_id = [], {}

        def add(head, full, i, prov, phone=None, house=None):
            rid = f"{head}-{i}"
            parsed.append(({"_label": "Organization", "id": rid, "canonical_name": full, "_paths": ["Ẩm thực"]},
                           NS(head=head, province=prov, district=f"D{i}", street="Lê Lợi" if house else f"S{i}", house_no=house)))
            by_id[rid] = {"pois": [{"phone": phone, "province": prov}] if phone else []}

        for i, p in enumerate(provs):
            add("Zuzu Tea", "Zuzu Tea", i, p, phone="0900000001")            # one hotline in many provinces
            add("Romance Cafe", "Romance Cafe", i, p)                         # same name, nothing shared
            add("Layla", "Layla", i, p, phone="0900000002" if i < 2 else None)  # mobile in 2 provinces: not enough
            add("Mì Cay Naga", f"Mì Cay Naga - {i % 2 + 1} Lê Lợi", i, p, house=str(i % 2 + 1))  # 2 branch addresses
            add("Vỹ Dạ Xưa Quán", "Vỹ Dạ Xưa Quán", i, p, house=None)          # one shop listed 6 times...
            parsed[-1][1].street = "Nguyễn Sinh Cung"                          # ...always on the same street
            add("Bún Đậu Mắm Tôm", "Bún Đậu Mắm Tôm", i, p)                   # a dish, used as a descriptor below
            add(f"Cô {i}", f"Cô {i} - Bún Đậu Mắm Tôm", i, p)
        ch = find_chains(parsed, NS(by_id=by_id))
        self.assertEqual(ch["zuzu tea"][1], 0.90)
        self.assertEqual(ch["romance cafe"][1], 0.55)
        self.assertNotIn("bún đậu mắm tôm", ch)
        self.assertEqual(ch["layla"][1], 0.55)
        self.assertEqual(ch["mì cay naga"][1], 0.80)
        self.assertNotIn("vỹ dạ xưa quán", ch)

    def test_merge_node_moves_edges_and_keeps_alias(self):
        from kg_pipeline import GraphStore
        G = GraphStore(OntologyValidator(ONTO_PATH), "t", "now")
        G.upsert_node("p1", "Person", "Sơn Tùng M-TP")
        G.upsert_node("p2", "Person", "Sơn Tùng")
        G.upsert_node("b1", "Brand", "Pepsi")
        G.upsert_edge("p2", "endorses", "b1", "rule", 0.88, "t")
        G.merge_nodes({"p2": "p1"})
        self.assertNotIn("p2", G.nodes)
        self.assertIn(("p1", "endorses", "b1"), G.edges)
        self.assertEqual(G.nodes["p1"]["properties"]["aliases"], ["Sơn Tùng"])
        # Verify transitive merge chain p4 -> p3 -> p1
        G.upsert_node("p3", "Person", "M-TP")
        G.upsert_node("p4", "Person", "Nguyễn Thanh Tùng")
        G.merge_nodes({"p4": "p3", "p3": "p1"})
        self.assertNotIn("p3", G.nodes)
        self.assertNotIn("p4", G.nodes)
        self.assertIn("p1", G.nodes)
