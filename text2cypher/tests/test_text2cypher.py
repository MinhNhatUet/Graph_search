"""Text2Cypher (no LLM): parsing + compiling on a tiny gazetteer; no Neo4j needed."""
import os
import re
import sys
import unittest

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path.insert(0, SRC)

from text2cypher import Gazetteer, flip, text2cypher, validate  # noqa: E402


def node(label, name, **props):
    return {"id": name, "labels": [label], "properties": {"name": name, **props}}


GAZ = Gazetteer([
    node("Organization", "Tập đoàn Vingroup", subtype="Group", aliases=["Vingroup"]),
    node("Brand", "Vingroup"),
    node("Organization", "Vinhomes", subtype="Company"),
    node("Organization", "Masan Group", subtype="Group"),
    node("Organization", "Cửa hàng Highlands Coffee", subtype="FnB"),
    node("Brand", "Highlands Coffee"),
    node("Person", "Phạm Nhật Vượng"),
    node("Location", "Hà Nội", level="province", era="both"),
    node("Location", "Quận Cầu Giấy", level="district"),
    node("Street", "Cầu Giấy"),
    node("Category", "Vận tải, logistics & bưu chính tư nhân", level="L1"),
    node("Location", "Đà Nẵng", level="province", era="both"),
])


def t2c(q):
    """Variables renamed a<n> -> a, v<n> -> v: tests check shape, not numbering."""
    res = text2cypher(q, GAZ)
    return {k: re.sub(r"\b([av])\d+(?:_\d+)?\b", r"\1", v) if "cypher" in k else v for k, v in res.items()}


class TestText2Cypher(unittest.TestCase):
    def test_count_brand_outlets_in_province_unaccented(self):
        r = t2c("co bao nhieu cua hang highlands coffee o ha noi")
        self.assertIn("(t)-[:BRANCH_OF]->(a:Brand)", r["cypher"])
        self.assertIn("-[:PART_OF_REGION*0..3]->(:Location)-[:MERGED_INTO*0..1]->(a:Location)", r["cypher"])
        self.assertIn("RETURN count(DISTINCT t)", r["cypher"])
        self.assertEqual(r["params"]["name0"], ["Highlands Coffee"])
        self.assertEqual(r["params"]["name1"], ["Hà Nội"])

    def test_who_is_chairman_picks_org_reading(self):
        r = t2c("Ai là chủ tịch Vingroup?")
        self.assertIn("MATCH (t:Person)", r["cypher"])
        self.assertIn("(t)-[:HOLDS_POSITION]->(a:Organization)", r["cypher"])
        self.assertEqual(r["params"]["name0"], ["Tập đoàn Vingroup"])

    def test_same_label_direction(self):
        self.assertIn("(t)-[:SUBSIDIARY_OF]->(a", t2c("Vingroup có những công ty con nào?")["cypher"])
        self.assertIn("(t)<-[:SUBSIDIARY_OF]-(a", t2c("Vinhomes là công ty con của công ty nào?")["cypher"])
        self.assertIn("(t)<-[:SUBSIDIARY_OF]-(a", t2c("Công ty mẹ của Vinhomes là công ty nào")["cypher"])
        self.assertIn("(t)<-[:ACQUIRED]-(a", t2c("Masan mua lại những công ty nào")["cypher"])

    def test_superlative_and_threshold(self):
        r = t2c("Top 5 thương hiệu có nhiều cửa hàng nhất")
        self.assertIn("ORDER BY so_luong DESC", r["cypher"])
        self.assertEqual(r["params"]["limit"], 5)
        r = t2c("Thương hiệu nào có trên 100 cửa hàng?")
        self.assertIn("RETURN DISTINCT v }) > $n", r["cypher"])
        self.assertIn(100, r["params"].values())

    def test_negation(self):
        r = t2c("Các thương hiệu không có cửa hàng ở Hà Nội")
        self.assertIn("WHERE NOT EXISTS { MATCH (t)<-[:BRANCH_OF]-(v:Organization)-[:LOCATED_IN]->", r["cypher"])

    def test_district_name_not_split_and_category_phrase(self):
        r = t2c("cửa hàng Highlands Coffee ở quận Cầu Giấy")
        self.assertIn(["Quận Cầu Giấy"], r["params"].values())
        r = t2c("Các doanh nghiệp ngành logistics ở Hà Nội")
        self.assertIn("-[:IN_CATEGORY]->(:Category)-[:SUBCATEGORY_OF*0..2]->(a:Category)", r["cypher"])

    def test_path_and_info(self):
        self.assertIn("SHORTEST 1", t2c("Mối quan hệ giữa Phạm Nhật Vượng và Masan Group")["cypher"])
        self.assertEqual(t2c("Vingroup là gì")["intent"], "info")

    def test_values_are_parameters_and_allowlist(self):
        r = t2c("Ai là chủ tịch Vingroup' DETACH DELETE n //")
        self.assertNotIn("Vingroup", r["cypher"])
        with self.assertRaises(AssertionError):
            validate("MATCH (n:Hacker) RETURN n")
        with self.assertRaises(AssertionError):
            validate("MATCH (n:Person) DETACH DELETE n")

    def test_relative_clause_chain(self):
        # "thương hiệu có cửa hàng ở Đà Nẵng" is one branch: group <- brand <- outlet -> place
        r = t2c("Tập đoàn nào sở hữu thương hiệu có cửa hàng ở Đà Nẵng?")
        self.assertIn("MATCH (t)<-[:BRAND_OF]-(v:Brand)<-[:BRANCH_OF]-(v:Organization)-[:LOCATED_IN]->", r["cypher"])
        r = t2c("Phạm Nhật Vượng là chủ tịch của tập đoàn sở hữu những thương hiệu nào?")
        self.assertIn("(t)-[:BRAND_OF]->(v:Organization)<-[:HOLDS_POSITION]-(a:Person)", r["cypher"])

    def test_bounded_recursion_and_flip(self):
        r = t2c("Liệt kê tất cả công ty con trực tiếp và gián tiếp của Vingroup")
        self.assertIn("(t)-[:SUBSIDIARY_OF]->{1,5}(a:Organization)", r["cypher"])
        self.assertIn("(t)<-[:SUBSIDIARY_OF]-{1,5}(a", r["cypher_alt"])
        self.assertIn("{2,5}", t2c("Những công ty con gián tiếp của Vingroup")["cypher"])
        self.assertEqual(flip("-[:A|B]->"), "<-[:A|B]-")
        self.assertEqual(flip("<-[:A]-{2,5}"), "-[:A]->{2,5}")

    def test_multi_hop_clause_stack(self):
        # nested "do … của … mà … làm chủ tịch phát triển": one 5-hop path, each verb closes its own clause
        r = t2c("Những sự kiện nào diễn ra tại các dự án do công ty con của tập đoàn mà Phạm Nhật Vượng "
                "làm chủ tịch phát triển?")
        self.assertIn("MATCH (t)<-[:HOSTS]-(v:Project)<-[:DEVELOPS]-(v:Organization)-[:SUBSIDIARY_OF]->"
                      "(v:Organization)<-[:HOLDS_POSITION]-(a:Person)", r["cypher"])
        # after the clause closes, the next verb belongs to the head of "công ty con của [tập đoàn do X lập]"
        r = t2c("Các công ty con của tập đoàn do Phạm Nhật Vượng sáng lập đã phát triển những dự án nào?")
        self.assertIn("(t)<-[:DEVELOPS]-(v:Organization)-[:SUBSIDIARY_OF]->(v:Organization)-[:FOUNDED_BY]->(a:Person)",
                      r["cypher"])

    def test_conjoined_places_get_their_own_outlet(self):
        r = t2c("Có bao nhiêu thương hiệu có cửa hàng ở cả Hà Nội và Đà Nẵng?")
        self.assertEqual(r["cypher"].count("(t)<-[:BRANCH_OF]-(v:Organization)-[:LOCATED_IN]->"), 2)

    def test_location_climbs_to_a_node_that_has_one(self):
        # a brand has no location: "tại Đà Nẵng" goes to the outlets
        r = t2c("Các cửa hàng của thương hiệu thuộc Tập đoàn Vingroup tại Đà Nẵng")
        self.assertIn("(t)-[:LOCATED_IN]->", r["cypher"])

    def test_graph_queries_are_validated(self):
        r = t2c("Tỉnh nào có nhiều cửa hàng Highlands Coffee nhất?")
        self.assertIn("WHERE t.id IN $ids", r["graph_ids_cypher"])
        validate(r["graph_cypher"])


if __name__ == "__main__":
    unittest.main()
