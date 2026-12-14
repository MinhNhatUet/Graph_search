# Tài liệu Đặc tả Phạm vi Truy vấn Đồ thị (Graph Query Scope Document — v1.0)

> **Phiên bản:** `1.0.0` · **Tệp truy vấn Cypher đi kèm:** `queries/multi_hop_scenarios.cypher` · **Bộ thực thi tự động:** `src/query_runner.py`  
> **Mục tiêu:** Xác định rõ các nhóm câu hỏi nghiệp vụ mà Knowledge Graph hỗ trợ (đặc biệt là truy vấn suy luận nhiều bước **Multi-hop Query** xuyên 3 Domain), chuỗi Relationship tương ứng, mẫu truy vấn Cypher chuẩn và các giới hạn hiện tại.

---

## 1. Phân loại các Nhóm Câu hỏi Hỗ trợ (Supported Query Taxonomy)

Dựa trên cấu trúc Ontology v1.0 (11 loại Node, 30 loại Relationship), hệ thống hỗ trợ **8 nhóm câu hỏi chính**, trải dài từ tra cứu lân cận 1 bước (1-hop) đến suy luận liên miền 4–6 bước (Multi-hop):

| Mã nhóm | Tên nhóm câu hỏi | Miền liên quan | Độ sâu (Hops) | Mức độ đáp ứng trên dữ liệu hiện có |
|---|---|---|---:|---|
| **Q1** | Tra cứu Cá nhân, Chức vụ, Nhà sáng lập & Đại sứ thương hiệu | People ↔ Economy | 1–2 | Tốt cho nhóm Tập đoàn lớn, KOL/Endorser (`tier=T1`) và Trưởng VP Luật sư (~1.200+ cá nhân) |
| **Q2** | Cấu trúc Tập đoàn, Công ty con, Sở hữu vốn & Hệ thống Chuỗi | Economy ↔ Economy | 1–3 | Rất mạnh cho chuỗi bán lẻ/F&B/Dược (>25.000 chi nhánh) và các hệ sinh thái Tập đoàn (Vingroup, FPT, Masan...) |
| **Q3** | Hệ sinh thái Dự án BĐS, Hạ tầng & Mạng lưới Khách thuê (Tenants) | Economy (Project/Business) | 1–3 | Rất tốt (~2.600+ kết nối `operates_in` vào TTTM/Khu đô thị, phân cấp `part_of`) |
| **Q4** | Sự kiện, Lễ hội, Hoạt động Xã hội & Đơn vị Tổ chức/Đăng cai | Society ↔ Economy/People | 1–3 | Đáp ứng cho danh mục lễ hội/sự kiện khởi nghiệp (~200 sự kiện) và các sự kiện gắn với dự án lớn |
| **Q5** | **Truy vấn Suy luận Đa miền Nhiều bước (Cross-Domain Multi-hop)** | **People → Economy → Society** | **3–6** | **Trọng tâm POC** — kết nối liền mạch từ Lãnh đạo → Tập đoàn → Công ty con → Dự án → Sự kiện / Chuỗi đối tác |
| **Q6** | Truy vấn Không gian Đa cấp & Chuyển đổi Địa giới Hành chính 2025 | Shared Spatial ↔ All Domains | 2–4 | Rất mạnh (>185.000 thực thể có địa danh; 98,9% phường/xã cũ nối sang hệ 34 tỉnh mới qua `merged_into`) |
| **Q7** | Tra cứu Pháp nhân (MST, Tình trạng hoạt động) & Dữ liệu POI (GPS) | Economy ↔ Spatial | 1–3 | Mới bổ sung từ nguồn đối soát `company_data` & `poi_data` (MST, trạng thái pháp lý, tọa độ, địa chỉ chi tiết) |
| **Q8** | Truy vấn Có Kiểm chứng Nguồn & Lọc Độ tin cậy (Provenance-aware) | Toàn đồ thị | 1–6 | Đầy đủ 100% cạnh có `confidence`, `source`, `status` và `evidence` |

---

## 2. Đặc tả Kịch bản Truy vấn Thực tế & Chuỗi Relationship (16 Kịch bản Kiểm thử Chuẩn)

Bảng dưới đây mô tả chi tiết từng kịch bản truy vấn thực tế được cài đặt tự động trong `src/query_runner.py` và `queries/multi_hop_scenarios.cypher`:

### 2.1. Nhóm Truy vấn Liên miền Nhiều bước (Multi-hop Core Scenarios: 3–6 Hops)

#### Kịch bản `MH-01` (4 Hops — Kịch bản chuẩn theo đề bài: People → Economy → Project → Society)
- **Câu hỏi người dùng:** *"Ông Phạm Nhật Vượng giữ chức vụ tại tập đoàn nào, các công ty con của tập đoàn đó đã phát triển những dự án nào, và tại các dự án đó có những sự kiện hay hoạt động gì?"*
- **Chuỗi Relationship:**
  ```text
  (Person {name: "Phạm Nhật Vượng"})
    ─[:HOLDS_POSITION]─▶ (Organization {name: "Tập đoàn Vingroup"})
    ◀─[:SUBSIDIARY_OF*0..2]─ (Organization: Vinhomes)
    ─[:DEVELOPS]─▶ (Project: Times City / Vinhomes Ocean Park...)
    ─[:HOSTS]─▶ (Event: Nhạc nước Times City / Hội chợ...)
  ```
- **Truy vấn Cypher:**
  ```cypher
  MATCH (p:Person {name: 'Phạm Nhật Vượng'})-[hp:HOLDS_POSITION]->(grp:Organization)
        <-[:SUBSIDIARY_OF*0..2]-(sub:Organization)
        -[:DEVELOPS]->(prj:Project)
        -[:HOSTS]->(ev:Event)
  RETURN p.name AS person, hp.role AS role, grp.name AS group_name,
         sub.name AS developer, prj.name AS project, ev.name AS event;
  ```

#### Kịch bản `MH-02` (5 Hops — Từ Lãnh đạo Tập đoàn tới các Cửa hàng Thuê mặt bằng trong Đại đô thị)
- **Câu hỏi người dùng:** *"Những nhà hàng, siêu thị hoặc cửa hàng nào đang hoạt động bên trong các trung tâm thương mại thuộc khu đô thị do công ty con của tập đoàn mà ông Phạm Nhật Vượng làm Chủ tịch phát triển?"*
- **Chuỗi Relationship:**
  ```text
  (Person) ─[:HOLDS_POSITION]─▶ (Organization: Tập đoàn)
    ◀─[:SUBSIDIARY_OF]─ (Organization: Vinhomes)
    ─[:DEVELOPS]─▶ (Project: Times City)
    ◀─[:PART_OF]─ (Project: Vincom Mega Mall Times City)
    ◀─[:OPERATES_IN]─ (Organization: Tenant Outlet)
  ```

#### Kịch bản `MH-03` (6 Hops — Giao thoa Liên Tập đoàn: Vingroup ↔ Masan qua Hệ sinh thái Mặt bằng Bán lẻ)
- **Câu hỏi người dùng:** *"Những tập đoàn bên ngoài nào đang vận hành chuỗi cửa hàng thuê mặt bằng ngay bên trong các đại dự án thuộc hệ sinh thái của ông Phạm Nhật Vượng?"*
- **Chuỗi Relationship:**
  ```text
  (Person: Phạm Nhật Vượng) ─[:HOLDS_POSITION]─▶ (Org: Vingroup)
    ◀─[:SUBSIDIARY_OF]─ (Org: Vinhomes) ─[:DEVELOPS]─▶ (Project)
    ◀─[:PART_OF*0..1]─ (Project: Mall) ◀─[:OPERATES_IN]─ (Org: WinMart Times City)
    ─[:BRANCH_OF]─▶ (Brand: WinMart) ─[:BRAND_OF]─▶ (Org: Masan Group)
  ```

#### Kịch bản `MH-04` (3 Hops — Chuỗi Sáng lập, Cung ứng Công nghệ & Sản xuất Công nghiệp)
- **Câu hỏi người dùng:** *"Dịch vụ vận tải do ông Phạm Nhật Vượng sáng lập sử dụng phương tiện do hãng nào cung ứng và cụ thể là dòng sản phẩm nào?"*
- **Chuỗi Relationship:**
  ```text
  (Person: Phạm Nhật Vượng) ◀─[:FOUNDED_BY]─ (Brand/Org: Xanh SM)
    ◀─[:SUPPLIES]─ (Organization: VinFast) ─[:PRODUCES]─▶ (Product: VinFast VF 8)
  ```

#### Kịch bản `MH-05` (4 Hops — Truy vấn Chuyển đổi Địa giới Sáp nhập Tỉnh 2025 kết hợp Phân loại Ngành)
- **Câu hỏi người dùng:** *"Liệt kê các đơn vị bưu điện / bưu cục đang hoạt động trên toàn địa bàn Tỉnh Phú Thọ mới (sau đợt sáp nhập Vĩnh Phúc, Hòa Bình và Phú Thọ năm 2025)?"*
- **Chuỗi Relationship:**
  ```text
  (Category {name: "Bưu điện & dịch vụ bưu chính công"})
    ◀─[:SUBCATEGORY_OF*0..2]─ (Category) ◀─[:IN_CATEGORY]─ (Organization)
    ─[:LOCATED_IN]─▶ (Location) ─[:PART_OF_REGION*0..2]─▶ (Location: Tỉnh cũ/mới)
    ─[:MERGED_INTO*0..1]─▶ (Location {name: "Phú Thọ", level: "province"})
  ```

#### Kịch bản `MH-06` (3 Hops — Hệ sinh thái Tập đoàn FPT → Thương hiệu Chuỗi Dược → Mạng lưới Chi nhánh theo Tỉnh)
- **Câu hỏi người dùng:** *"Tập đoàn FPT sở hữu chuỗi nhà thuốc nào và chuỗi đó có những cơ sở nào tại Đà Nẵng?"*
- **Chuỗi Relationship:**
  ```text
  (Organization: Tập đoàn FPT) ◀─[:BRAND_OF]─ (Brand: FPT Long Châu)
    ◀─[:BRANCH_OF]─ (Organization: Chi nhánh)
    ─[:LOCATED_IN]─▶ (Location) ─[:PART_OF_REGION*0..2]─▶ (Location {name: "Đà Nẵng"})
  ```

---

### 2.2. Nhóm Kịch bản Chuyên biệt theo Từng Miền (1–3 Hops)

| Mã | Nhóm | Câu hỏi nghiệp vụ | Chuỗi Relationship | Số Hop |
|---|---|---|---|---:|
| `SC-01` | Q1 (People) | Các nhà khoa học / lãnh đạo / trưởng văn phòng gắn với tổ chức trong Graph? | `(Person)-[:HOLDS_POSITION\|WORKS_FOR]->(Organization)` | 1 |
| `SC-02` | Q1 (People→Brand) | Nghệ sĩ / KOL nào làm đại sứ thương hiệu cho Heineken hoặc Sunsilk? | `(Person)-[:ENDORSES]->(Brand)` | 1 |
| `SC-03` | Q2 (Ownership/M&A) | Các thương vụ mua lại (M&A) và sở hữu cổ phần trong hệ sinh thái công nghệ? | `(Org)-[:ACQUIRED\|OWNS]->(Org)` | 1 |
| `SC-04` | Q2 (Chain) | Các cơ sở Highlands Coffee tại Hà Nội kèm địa chỉ đường phố chi tiết? | `(Brand)<-[:BRANCH_OF]-(Org)-[:LOCATED_IN]->(Loc)-[:PART_OF_REGION*0..2]->(HN)` + `[:HAS_ADDRESS]->(Address)-[:ON_STREET]->(Street)` | 3 |
| `SC-05` | Q3 (Project) | Toàn bộ bệnh viện, trường học và cửa hàng vận hành trong khu đô thị Vinhomes Smart City / Central Park? | `(Org)-[:OPERATES_IN]->(Project)` | 1 |
| `SC-06` | Q4 (Society/Event) | Những sự kiện, giải thưởng, lễ hội nào được tổ chức/tài trợ bởi doanh nghiệp hoặc diễn ra tại Hà Nội / Bạc Liêu? | `(Org)-[:ORGANIZES\|SPONSORS]->(Event)-[:HELD_IN]->(Loc)` | 2 |
| `SC-07` | Q6 (Spatial/Address) | Tìm các cơ sở có địa chỉ số nhà cụ thể trên đường Nguyễn Khang (Hà Nội) và quận/phường tương ứng? | `(Org)-[:HAS_ADDRESS]->(Address)-[:ON_STREET]->(Street {name: "Nguyễn Khang"})` + `(Address)-[:LOCATED_IN]->(Loc)` | 2 |
| `SC-08` | Q7 (Registry/POI) | Các doanh nghiệp lữ hành hoặc sản xuất đã đối soát Mã số thuế (`tax_code`) và có tọa độ GPS thực địa? | `(Org {tax_code IS NOT NULL})-[:IN_CATEGORY]->(Category)` | 1–2 |
| `UN-01` | Unsupported | Ai là Tổng Giám đốc hiện tại của *Công ty Cổ phần Du lịch và Sự kiện Crown Travel*? | `(Person)-[:HOLDS_POSITION]->(Org)` *(Trống — không có nguồn dữ liệu)* | 1 |
| `UN-02` | Unsupported | Doanh thu năm 2025 của chuỗi Phúc Long là bao nhiêu tỷ đồng? | *(Ngoài phạm vi Ontology — dữ liệu chuỗi thời gian tài chính)* | — |

---

## 3. Phân tích Khả năng Truy vấn Nhiều bước (Multi-hop Capabilities)

1. **Độ dài đường đi biến thiên (Variable-length Path Traversal):**
   - Các quan hệ phân cấp có tính bắc cầu (`subsidiary_of`, `part_of`, `part_of_region`, `subcategory_of`, `merged_into`) đều được kiểm tra **không chu trình (`acyclic = true`)** lúc nạp dữ liệu.
   - Nhờ tính chất DAG đã được bảo chứng bởi `OntologyValidator`, truy vấn Cypher sử dụng toán tử lặp có cận trên (ví dụ `[:PART_OF_REGION*0..2]`, `[:SUBSIDIARY_OF*0..3]`) luôn dừng hữu hạn, không bao giờ rơi vào vòng lặp vô tận và không cần khử chu trình tốn kém lúc truy vấn.
2. **Kết hợp Lọc Độ tin cậy Dọc theo Đường đi (Path-level Confidence Aggregation):**
   - Trong truy vấn $k$-hop $e_1, e_2, \dots, e_k$, hệ thống hỗ trợ tính điểm tin cậy tích lũy của toàn chuỗi:
     $$\text{PathConfidence}(P) = \prod_{i=1}^{k} \text{confidence}(e_i) \quad \text{hoặc} \quad \min_{1 \le i \le k} \text{confidence}(e_i)$$
   - Chế độ mặc định (**Strict Mode**) chỉ duyệt qua các cạnh `status = 'accepted'`, đảm bảo kết quả trả về có độ chính xác cao; chế độ khám phá (**Discovery Mode**) cho phép mở rộng sang `status IN ['accepted', 'candidate']` để tăng độ phủ (ví dụ với các chuỗi gom cụm tự động hoặc NER).
3. **Chiến lược Đánh chỉ mục Tối ưu cho Multi-hop trên Neo4j 5:**
   - Ràng buộc duy nhất (`UNIQUE CONSTRAINT`) trên `id` cho toàn bộ 11 nhãn Node.
   - Chỉ mục tìm kiếm (`RANGE INDEX` & `TEXT INDEX`) trên `name`, `tax_code`, `level`, `era` giúp neo điểm bắt đầu (Anchor Node) trong `< 2 ms`, sau đó phép nhảy kề (Index-free Adjacency) duyệt 4–6 bước trong vài mili-giây.

---

## 4. Những Trường hợp Graph Chưa thể Hỗ trợ & Nguyên nhân Gốc rễ

Việc xác định rõ ranh giới **những gì Graph KHÔNG trả lời được** là yếu tố then chốt để tránh ảo giác khi tích hợp với hệ thống Hỏi-Đáp (GraphRAG / QA Agent):

| Nhóm câu hỏi chưa hỗ trợ | Ví dụ cụ thể | Nguyên nhân gốc rễ | Hướng khắc phục khả thi |
|---|---|---|---|
| **1. Nhân sự chủ chốt / Chủ sở hữu của SMEs đại trà** | *"Ai là Giám đốc của Công ty TNHH Du lịch Quốc tế Việt Nhật?"* | `branch_E.jsonl` và dữ liệu mở doanh nghiệp TP.HCM chỉ cung cấp MST, địa chỉ, loại hình và tình trạng hoạt động; **không có trường người đại diện theo pháp luật**. | Bổ sung nguồn Cổng thông tin Quốc gia về Đăng ký Doanh nghiệp (`dangkykinhdoanh.gov.vn`) cho trường Người đại diện. |
| **2. Dữ liệu tài chính định lượng & Chuỗi thời gian kinh doanh** | *"Doanh thu, lợi nhuận sau thuế quý 4 của Vinhomes là bao nhiêu?"* | Property Graph được thiết kế cho mạng lưới thực thể & quan hệ cấu trúc, không phải kho dữ liệu OLAP / Time-series tài chính; dữ liệu nguồn cũng không chứa báo cáo tài chính. | Kết hợp kiến trúc Hybrid: lưu khóa mã chứng khoán (`ticker`) trên Node `Organization` và nối sang SQL/Timeseries DB báo cáo tài chính. |
| **3. Chuỗi cung ứng B2B (`supplies`) của hộ kinh doanh nhỏ** | *"Quán Cafe Cốt Dừa Cô Hạnh nhập nguyên liệu cà phê từ nhà cung cấp nào?"* | Quan hệ giao thương tư nhân không công khai trên dữ liệu danh bạ/POI mở. | Chỉ thu thập `supplies` / `partner_of` đối với doanh nghiệp niêm yết hoặc công bố thông cáo báo chí chính thức. |
| **4. Phân định phường mới khi phường cũ bị chia tách (`partial=true`) mà thiếu tọa độ GPS** | *"Một cơ sở chỉ ghi Phường 15 cũ (nơi bị chia vào 2 phường mới năm 2025) nay thuộc chính xác phường mới nào?"* | Có ~169 phường/xã cũ bị tách địa giới theo ranh giới đường/tổ dân phố (`partial=true`). Nếu thực thể chưa khớp được tọa độ `lat/lon` từ `poi_data`, chỉ dựa vào tên phường cũ không đủ kết luận duy nhất. | Sử dụng truy vấn không gian Point-in-Polygon (GIS `gadm` / ranh giới phường mới) kết hợp Geocoding địa chỉ số nhà để chốt 1-1. |
| **5. Trạng thái vận hành thời gian thực của Sự kiện / Địa điểm** | *"Tối nay chương trình Nhạc nước Times City mấy giờ bắt đầu và còn hoạt động không?"* | Graph lưu tri thức bán tĩnh (semi-static knowledge), không đồng bộ lịch vận hành theo giờ. | Bổ sung API tra cứu lịch sự kiện/vé thời gian thực ở tầng ứng dụng khi người dùng hỏi thông tin tức thời. |
