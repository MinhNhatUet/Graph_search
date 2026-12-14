// ============================================================================
// BỘ TRUY VẤN CYPHER CHUẨN CHO NEO4J 5 (ONTOLOGY v1.0)
// Neo4j Browser: http://127.0.0.1:7476  |  Bolt: bolt://127.0.0.1:7689
// Auth: neo4j / kgpassword
// Chạy toàn bộ file bằng CLI:
// docker exec -i kg_poc_neo4j cypher-shell -u neo4j -p kgpassword < queries/multi_hop_scenarios.cypher
// ============================================================================


// ----------------------------------------------------------------------------
// NHÓM 1: KHÁM PHÁ TỔNG QUAN SCHEMA & THỐNG KÊ ĐỒ THỊ
// ----------------------------------------------------------------------------

// [Q1.1] Thống kê số lượng Node theo từng loại (Label) và Miền (Domain)
MATCH (n)
RETURN labels(n)[0] AS node_label, n.domain AS domain, count(n) AS total
ORDER BY total DESC;

// [Q1.2] Thống kê số lượng cạnh theo từng loại Relationship & tỷ lệ Accepted
MATCH ()-[r]->()
RETURN type(r) AS relationship_type,
       count(r) AS total_edges,
       sum(CASE WHEN r.status = 'accepted' THEN 1 ELSE 0 END) AS accepted_edges,
       round(avg(r.confidence), 3) AS avg_confidence
ORDER BY total_edges DESC;


// ----------------------------------------------------------------------------
// NHÓM 2: TRUY VẤN ĐA MIỀN NHIỀU BƯỚC (MULTI-HOP QUERIES 3 - 7 HOPS)
// ----------------------------------------------------------------------------

// [Q2.1 - Trực quan hóa Đồ thị trên Neo4j Browser]
// 4-Hop: Phạm Nhật Vượng -> Tập đoàn -> Công ty con -> Dự án -> Sự kiện / Hoạt động
MATCH path = (p:Person {name: 'Phạm Nhật Vượng'})-[:HOLDS_POSITION]->(grp:Organization)
             <-[:SUBSIDIARY_OF*0..2]-(sub:Organization)
             -[:DEVELOPS]->(prj:Project)
             -[:HOSTS]->(ev:Event)
RETURN path;

// [Q2.1b - Dạng bảng] Chi tiết chuỗi 4-Hop People -> Economy -> Project -> Society
MATCH (p:Person {name: 'Phạm Nhật Vượng'})-[hp:HOLDS_POSITION]->(grp:Organization)
      <-[:SUBSIDIARY_OF*0..2]-(sub:Organization)
      -[:DEVELOPS]->(prj:Project)
      -[:HOSTS]->(ev:Event)
RETURN p.name AS person, hp.role AS role, grp.name AS group_name,
       sub.name AS developer, prj.name AS project, ev.name AS event;

// [Q2.2] 5-Hop: Từ Chủ tịch Tập đoàn -> Công ty con -> Khu đô thị -> TTTM -> Cửa hàng thuê mặt bằng
MATCH (p:Person {name: 'Phạm Nhật Vượng'})-[:HOLDS_POSITION]->(grp:Organization)
      <-[:SUBSIDIARY_OF*0..2]-(sub:Organization)
      -[:DEVELOPS]->(prj:Project)
      <-[:PART_OF*0..1]-(venue:Project)
      <-[:OPERATES_IN]-(tenant:Organization)
RETURN prj.name AS urban_area, venue.name AS venue, tenant.name AS tenant_store
LIMIT 30;

// [Q2.3] 6-Hop: Giao thoa Liên Tập đoàn (Tập đoàn ngoài thuê mặt bằng trong dự án của Vingroup)
MATCH path = (p:Person {name: 'Phạm Nhật Vượng'})-[:HOLDS_POSITION]->(grp:Organization)
             <-[:SUBSIDIARY_OF*0..2]-(dev:Organization)
             -[:DEVELOPS]->(prj:Project)
             <-[:PART_OF*0..1]-(venue:Project)
             <-[:OPERATES_IN]-(tenant:Organization)
             -[:BRANCH_OF]->(br:Brand)
             -[:BRAND_OF]->(ext_grp:Organization)
WHERE ext_grp.id <> grp.id
RETURN p.name AS host_chairman, venue.name AS host_venue,
       tenant.name AS store, br.name AS brand, ext_grp.name AS external_conglomerate
LIMIT 25;

// [Q2.4] 3-Hop: Nhà sáng lập -> Dịch vụ di chuyển xanh <- Hãng cung ứng xe -> Dòng xe sản xuất
MATCH path = (p:Person {name: 'Phạm Nhật Vượng'})<-[:FOUNDED_BY]-(mob)
             <-[:SUPPLIES]-(maker:Organization)-[:PRODUCES]->(prod:Product)
RETURN p.name AS founder, mob.name AS service, maker.name AS supplier, prod.name AS product;

// [Q2.5] Semantic Shortest Path (7-Hop): Tìm đường liên kết nghiệp vụ ngắn nhất giữa Phạm Nhật Vượng và Masan Group
// (Loại trừ các node trung gian đại trà như Location/Category để chỉ đi qua quan hệ kinh tế - xã hội)
MATCH path = shortestPath(
  (a:Person {name: 'Phạm Nhật Vượng'})
  -[:HOLDS_POSITION|SUBSIDIARY_OF|DEVELOPS|PART_OF|OPERATES_IN|BRANCH_OF|BRAND_OF|OPERATES|FOUNDED_BY|OWNS|ACQUIRED|PARTNER_OF*..8]-
  (b:Organization {name: 'Masan Group'})
)
RETURN [n IN nodes(path) | n.name] AS entity_chain,
       [r IN relationships(path) | type(r)] AS relationship_chain;


// ----------------------------------------------------------------------------
// NHÓM 3: TẬP ĐOÀN, THƯƠNG HIỆU CHUỖI, SỞ HỮU VỐN & M&A (ECONOMY & PRODUCTION)
// ----------------------------------------------------------------------------

// [Q3.1] Toàn cảnh hệ sinh thái Tập đoàn Vingroup (Công ty con, Thương hiệu, Sở hữu vốn, Đầu tư, Đối tác, Sự kiện)
MATCH path = (v:Organization {name: 'Tập đoàn Vingroup'})-[r:SUBSIDIARY_OF|BRAND_OF|OWNS|INVESTS_IN|PARTNER_OF|SPONSORS|FOUNDED_BY]-(other)
RETURN v.name AS center, type(r) AS rel_type, labels(other)[0] AS neighbor_label,
       other.name AS neighbor_name, r.share_pct AS share_pct, r.role AS role
LIMIT 50;

// [Q3.2] Top 20 chuỗi thương hiệu (Brand) có nhiều cửa hàng/chi nhánh nhất trên Graph
MATCH (outlet:Organization)-[:BRANCH_OF]->(b:Brand)
OPTIONAL MATCH (b)-[:BRAND_OF]->(owner:Organization)
RETURN b.name AS brand, owner.name AS parent_group, count(outlet) AS branch_count
ORDER BY branch_count DESC
LIMIT 20;

// [Q3.3] 3-Hop: Tập đoàn FPT -> Chuỗi nhà thuốc FPT Long Châu -> Các cơ sở tại Đà Nẵng
MATCH (fpt:Organization {name: 'Tập đoàn FPT'})<-[:BRAND_OF]-(br:Brand)
      <-[:BRANCH_OF]-(outlet:Organization)
      -[:LOCATED_IN]->(loc:Location)
      -[:PART_OF_REGION*0..2]->(dn:Location {name: 'Đà Nẵng', level: 'province'})
WHERE br.name CONTAINS 'Long Châu'
RETURN br.name AS brand, outlet.name AS pharmacy_outlet, loc.name AS ward_or_district
LIMIT 30;

// [Q3.4] Các thương vụ Mua lại (M&A), Sở hữu cổ phần (OWNS) & Đối tác chiến lược (PARTNER_OF)
MATCH (a:Organization)-[r:ACQUIRED|OWNS|PARTNER_OF]->(b)
RETURN a.name AS source_org, type(r) AS relation, b.name AS target_entity,
       r.share_pct AS share_pct, r.valid_from AS effective_date, r.evidence AS evidence;


// ----------------------------------------------------------------------------
// NHÓM 4: ĐỊA LÝ ĐA CẤP, ĐƯỜNG PHỐ & SÁP NHẬP HÀNH CHÍNH 2025 (SPATIAL)
// ----------------------------------------------------------------------------

// [Q4.1] 4-Hop Xuyên Sáp nhập Tỉnh 2025: Thống kê Bưu điện trên Tỉnh Phú Thọ mới (Phú Thọ + Vĩnh Phúc + Hòa Bình)
MATCH (cat:Category {name: 'Bưu điện & dịch vụ bưu chính công'})
      <-[:SUBCATEGORY_OF*0..2]-(leaf:Category)
      <-[:IN_CATEGORY]-(org:Organization)
      -[:LOCATED_IN]->(loc:Location)
      -[:PART_OF_REGION*0..2]->(prov:Location {level: 'province'})
      -[:MERGED_INTO*0..1]->(new_prov:Location {name: 'Phú Thọ', level: 'province'})
RETURN prov.name AS pre2025_province, new_prov.name AS post2025_province,
       count(DISTINCT org) AS post_office_count
ORDER BY post_office_count DESC;

// [Q4.2] Tra cứu bảng ánh xạ Sáp nhập Tỉnh/Thành năm 2025 (63 tỉnh -> 34 tỉnh)
MATCH (old_p:Location {level: 'province'})-[m:MERGED_INTO]->(new_p:Location {level: 'province'})
RETURN old_p.name AS old_province, new_p.name AS merged_into_new_province, m.valid_from AS year
ORDER BY new_p.name, old_p.name;

// [Q4.3] Truy vấn theo Tuyến đường cụ thể (Nguyễn Khang, Hà Nội) -> Số nhà -> Cơ sở -> Quận/Phường
MATCH (st:Street {name: 'Nguyễn Khang', province: 'Hà Nội'})
      <-[:ON_STREET]-(addr:Address)
      <-[:HAS_ADDRESS]-(org:Organization)
OPTIONAL MATCH (addr)-[:LOCATED_IN]->(loc:Location)
RETURN org.name AS entity_name, addr.house_number AS house_no,
       addr.name AS street_address, loc.name AS admin_unit
ORDER BY addr.house_number
LIMIT 25;

// [Q4.4] Các cơ sở Highlands Coffee tại Hà Nội kèm số nhà, tên đường và quận/phường
MATCH (b:Brand {name: 'Highlands Coffee'})<-[:BRANCH_OF]-(o:Organization)
      -[:LOCATED_IN]->(loc:Location)-[:PART_OF_REGION*0..2]->(:Location {name: 'Hà Nội', level: 'province'})
MATCH (o)-[:HAS_ADDRESS]->(addr:Address)-[:ON_STREET]->(st:Street)
RETURN o.name AS outlet, addr.name AS address, st.name AS street, loc.name AS district_or_ward
LIMIT 25;


// ----------------------------------------------------------------------------
// NHÓM 5: CON NGƯỜI, SỰ KIỆN XÃ HỘI & DỮ LIỆU LÀM GIÀU MST / GPS
// ----------------------------------------------------------------------------

// [Q5.1] Cá nhân giữ chức vụ Lãnh đạo, Nhà khoa học, Nhà sáng lập & Trưởng VP Luật sư
MATCH (p:Person)-[r:HOLDS_POSITION|FOUNDED_BY]-(o)
RETURN p.name AS person, p.subtype AS person_type, type(r) AS relation,
       r.role AS role, o.name AS organization_or_brand, r.source AS source
LIMIT 30;

// [Q5.2] Nghệ sĩ / KOL làm Đại sứ thương hiệu (ENDORSES)
MATCH (p:Person)-[r:ENDORSES]->(b:Brand)
RETURN p.name AS celebrity, b.name AS endorsed_brand, r.confidence AS confidence
ORDER BY p.name;

// [Q5.3] Sự kiện & Lễ hội: Đơn vị tổ chức, Nhà tài trợ, Dự án đăng cai & Địa phương diễn ra
MATCH (ev:Event)
OPTIONAL MATCH (actor)-[r1:ORGANIZES|SPONSORS|HOSTS|PARTICIPATES_IN]->(ev)
OPTIONAL MATCH (ev)-[:HELD_IN]->(loc:Location)
WHERE actor IS NOT NULL OR loc IS NOT NULL
RETURN ev.name AS event_name, ev.subtype AS event_type,
       type(r1) AS actor_relation, actor.name AS related_entity, loc.name AS location
LIMIT 30;

// [Q5.4] Doanh nghiệp đã đối soát Mã số thuế (MST) kèm Tình trạng hoạt động & Tọa độ GPS
MATCH (org:Organization)-[:IN_CATEGORY]->(cat:Category)
WHERE org.tax_code IS NOT NULL
OPTIONAL MATCH (org)-[:LOCATED_IN]->(loc:Location)
RETURN org.name AS company_name, org.tax_code AS mst,
       org.legal_form AS legal_form, org.operating_status AS status,
       org.lat AS lat, org.lon AS lon, loc.name AS area, cat.name AS category
LIMIT 25;


// ----------------------------------------------------------------------------
// NHÓM 6: KIỂM TOÁN ĐỘ TIN CẬY & TRUY VẾT BẰNG CHỨNG (PROVENANCE FILTER)
// ----------------------------------------------------------------------------

// [Q6.1] Lọc nghiêm ngặt chỉ lấy các quan hệ trích xuất từ mô tả văn bản (desc_rule) kèm câu trích dẫn gốc
MATCH (a)-[r]->(b)
WHERE r.source = 'desc_rule' AND r.status = 'accepted' AND r.confidence >= 0.88
RETURN a.name AS source_entity, type(r) AS relation, b.name AS target_entity,
       r.confidence AS confidence, r.evidence AS verbatim_evidence
LIMIT 30;
