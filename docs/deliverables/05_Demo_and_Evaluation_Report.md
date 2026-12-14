# Báo cáo Thực nghiệm Demo & Đánh giá Chất lượng Hệ thống (Demo & Evaluation Report)

> **Phiên bản POC:** `v1.0.0` · **Ngày chạy thực nghiệm:** `2026-12-05` · **Mã phiên chạy:** `run-20261205-183354`  
> **Cơ sở dữ liệu Đồ thị:** Neo4j `5.26.0-community` (Docker Compose) · **Tổng số lệnh gọi LLM mặc định:** `0`

---

## 1. Lựa chọn Graph Database & Kiến trúc Hệ thống

### 1.1. So sánh & Lý do Lựa chọn Neo4j 5 Community
Để đáp ứng yêu cầu truy vấn nhiều bước (**Multi-hop Query** 3–6 bước), kiểm soát ràng buộc định danh duy nhất và đóng gói Docker gọn nhẹ cho POC quy mô ~300k Node / ~560k Relationship, nhóm đã đối chiếu các phương án Graph Database phổ biến:

| Tiêu chí | **Neo4j 5 Community (Lựa chọn)** | Memgraph | KuzuDB (Embedded) | PostgreSQL + Apache AGE |
|---|---|---|---|---|
| **Mô hình dữ liệu** | Labeled Property Graph chuẩn | Labeled Property Graph (In-memory) | Embedded Property Graph | Quan hệ + Mở rộng Graph |
| **Ngôn ngữ truy vấn** | **Cypher chuẩn công nghiệp** | OpenCypher | Cypher | OpenCypher lồng trong SQL |
| **Hiệu năng Multi-hop (3–6 hop)** | **Index-free Adjacency** (`2–46 ms`) | Rất nhanh nhưng tốn RAM lớn | Nhanh cho phân tích cục bộ | Tốn phép `JOIN` khi tăng số hop |
| **Idempotent Upsert & Constraint** | `UNIQUE CONSTRAINT` + `UNWIND MERGE` mạnh | Hỗ trợ hạn chế hơn | Đọc/ghi đơn tiến trình | Tốt nhưng cú pháp phức tạp |
| **Hệ sinh thái & Trực quan hóa** | **Neo4j Browser có sẵn (`:7476`)**, Driver chuẩn | Memgraph Lab | Cần cài UI riêng | Không có Graph UI sẵn |

**Kết luận:** **Neo4j 5 (`neo4j:5.26.0-community`)** phù hợp tối ưu nhất cho cả vận hành thực tế lẫn trình diễn trực quan (Demo) nhờ cơ chế *Index-free Adjacency*, hỗ trợ ràng buộc toàn vẹn cấp cơ sở dữ liệu và đóng gói 1 lệnh qua `docker compose`.

### 1.2. Luồng Xử lý Dữ liệu Đầu-Cuối (End-to-End Ingestion Architecture)

```mermaid
flowchart LR
    A["branch_E.jsonl<br/>(258.074 bản ghi)"] --> B["Lọc Nhiễu &<br/>Entity Resolution"]
    P["POI & Company CSV<br/>(Overture + ĐKKD MST)"] --> C["POI/Company Enricher<br/>+ Province Conflict Guard"]
    G["VN Admin Gazetteer<br/>(63 tỉnh cũ ↔ 34 tỉnh mới)"] --> D["Trích xuất Địa giới,<br/>Địa chỉ, Đường & Chuỗi"]
    S["verified_seed.json<br/>( Đa miền có URL nguồn )"] --> E["Tích hợp Đa miền &<br/>Trích xuất Mô tả NLP"]
    B --> C --> D --> E
    E --> L["Opt-in LLM Extractor<br/>(Quote-Grounded, Tắt mặc định)"]
    E --> V["OntologyValidator v1.0<br/>(Domain/Range, Cardinality, DAG)"]
    L -.-> V
    V --> R["export_rule/<br/>(283.957 Nodes · 569.078 Rels, 0 LLM)"]
    K["kg-gen FPT (LLM, người duyệt)<br/>fpt_wide3_dedup + merge_decisions"] --> M["merge_llm_overlay.py<br/>(qua lại OntologyValidator)"]
    R --> M --> J["export/ — bản cuối<br/>(284.012 Nodes · 569.155 Rels)"]
    J --> N["Neo4j 5 Loader<br/>(Batched UNWIND MERGE)"]
```

---

## 2. Demo Quá trình Ingest, Cập nhật & Truy vấn trên Docker

### 2.1. Quy trình Khởi chạy & Tái lập Thực nghiệm
Toàn bộ hệ thống được đóng gói trong thư mục `kg_rule/` và thực thi thực tế trên máy chủ Linux qua chuỗi lệnh sau:

```bash
cd /home/tts/Projects/Graph/kg_rule

# Bước 1: Chạy bộ kiểm thử tự động (Ontology, DAG Cycle, Conflict Guard, LLM Guard, Incremental Upsert)
python3 -m unittest discover -s tests -v
# -> Ran 7 tests — OK (gồm self-check luật làm sạch)

# Bước 2: Build toàn bộ Knowledge Graph & xuất JSON (không tốn phí LLM)
python3 src/kg_pipeline.py \
  --input-jsonl ../data/branch_E.jsonl \
  --poi-company-csv ../data/branch_E_with_poi_company_fuzzy_strict.csv \
  --old-prov-csv ../data/cong_du_lieu_63_tinh_cu-v3.csv \
  --new-prov-csv ../data/cong_du_lieu_34_tinh_moi-v3.csv \
  --out-dir export_rule
# -> Hoàn tất trong 93.78 giây: 283.957 Nodes, 569.078 Relationships (sau bước làm sạch, 0 LLM)

# Bước 2b: Phủ lớp LLM đã duyệt (kg-gen FPT) lên bản rule -> export/ (bản cuối, xem mục 2.7)
python3 src/merge_llm_overlay.py
# -> 284.012 Nodes, 569.155 Relationships (+104 cạnh LLM, +73 node, 18 node gộp theo duyệt)

# Bước 3: Kiểm định toàn vẹn & tính nhất quán tự động trên tập JSON xuất ra
python3 src/eval_consistency.py --export-dir export --ontology ontology/ontology.json --out export/eval_report.json
# -> all_consistency_checks_passed = true

# Bước 4: Khởi chạy Neo4j 5 container, nạp toàn bộ Graph & đo Benchmark 16 kịch bản Cypher
docker compose up -d neo4j
docker compose --profile pipeline build
docker compose --profile pipeline run --rm ingest
docker compose --profile pipeline run --rm evaluate
```

### 2.2. Kết quả Quy mô Đồ thị & Hiệu năng Nạp Neo4j Thực tế

| Hạng mục đo lường | Giá trị thực tế | Ghi chú kỹ thuật |
|---|---:|---|
| Bản ghi đầu vào (`branch_E.jsonl`) | `258.074` | Loại bỏ `15.765` bản ghi qua bước làm sạch (xem mục 2.3) |
| Thực thể sau Entity Resolution (gộp trùng tên/alias/MST) | `241.962` | Bảo toàn đầy đủ mảng `source_ids` và `aliases` |
| Node / Relationship của bản rule (`export_rule/`, 0 LLM) | `283.957` / `569.078` | Đầu vào của bước phủ LLM (mục 2.7) |
| **Tổng số Node xuất ra & nạp vào Neo4j (`export/`, bản cuối)** | **`284.012`** | Khớp chính xác 100% giữa `nodes.json` (`92 MB`) và Neo4j |
| **Tổng số Relationship xuất ra & nạp vào Neo4j (`export/`, bản cuối)** | **`569.155`** | Khớp chính xác 100% giữa `relationships.json` (`178 MB`) và Neo4j |
| Thời gian Build toàn bộ Pipeline (1 nhân Python) | **`89,85 giây`** | Sử dụng chỉ mục bậc ra $O(1)$ (`single_out_index`) |
| Thời gian Nạp vào Neo4j 5 (`UNWIND MERGE` lô 5.000) | **`67,9 giây`** (gồm xóa DB cũ, `--wipe`) | Relationship: `32,83s` |

#### Phân bố Node theo Miền & Loại Thực thể:
- **Economy & Production (`242.789` Node):** `Organization` (`236.621`), `Facility` (`4.306` — gồm làng nghề, điểm du lịch, nhà máy điện), `Project` (`949`), `Brand` (`683`), `Product` (`230` — gồm đặc sản có chỉ dẫn địa lý).
- **People & Lifestyle (`345` Node):** `Person` (`345` — tăng **+621%** so với bản nháp đầu tiên chỉ có 48 người, nhờ trích xuất `293` Trưởng văn phòng luật sư có họ tên chuẩn Việt Nam, `47` KOL/Endorser và các Chủ tịch/Nhà sáng lập/Giám đốc khoa học từ văn bản mô tả).
- **Society & Events (`129` Node):** `Event` (`129` lễ hội, hội chợ, triển lãm, chương trình nhạc nước, hội nghị công nghệ).
- **Shared Spatial & Taxonomy (`40.515` Node):** `Address` (`16.690`), `Location` (`15.194` — gồm đầy đủ cây hành chính 63 tỉnh cũ & 34 tỉnh mới), `Street` (`7.939`), `Category` (`692`).

#### Phân bố Relationship theo Nguồn Trích xuất:
- `rule` (phân tích địa danh, địa chỉ, chuỗi, tenant-project, luật sư): **`247.199`** cạnh
- `taxonomy` (`attrs.path`): **`242.629`** cạnh
- `gazetteer` (cây hành chính chuẩn, `merged_into` 2025, từ điển thương hiệu): **`36.485`** cạnh
- `poi_enrichment` (bổ sung từ Overture POI đã qua lọc xung đột tỉnh): **`20.500`** cạnh
- `company_registry` (bổ sung từ dữ liệu ĐKKD có Mã số thuế): **`3.110`** cạnh
- `metadata` (`attrs.where`, `attrs.brand`): **`420`** cạnh
- `desc_rule` (NLP trích xuất từ văn bản mô tả có trích dẫn nguyên văn): **`97`** cạnh
- `seed_verified` (hạt giống đa miền có URL chính thức): **`43`** cạnh


### 2.3. Bước 0 — Làm sạch dữ liệu nhánh E trước khi làm giàu (`src/entity_cleaner.py`, 0 LLM call)

Dữ liệu được thu thập rồi xếp vào cây taxonomy, nên có bản ghi không phải thực thể (cảnh, loài cây/cá, bộ tem, hoạt động canh tác) hoặc bị gán sai loại. Mỗi bản ghi đi qua bộ luật xác định dựa trên **tier + nhánh lá taxonomy (`attrs.path`) + mẫu tên**; mọi quyết định được ghi vào `export/cleaning_decisions.jsonl` kèm lý do.

**Nguyên tắc:** ở tier khái niệm (T2/T3) chỉ *loại* khi có bằng chứng là cảnh/khái niệm (nhánh lá chứa giống loài, cây cảnh, tem, "cảnh & hoạt động"; hoặc tên bắt đầu bằng "Vùng/Vườn/Đồi/Mặt tiền/Flycam…"), còn lại *giữ và gán nhãn theo nhánh lá* (điểm du lịch → `Facility/TouristSite`, khách sạn → `Lodging`, "Muối/Rượu/Gốm X", "Chỉ dẫn địa lý…" → `Product/SpecialtyProduct`). Gộp trùng vẫn dùng khóa tên đầy đủ kèm địa danh nên "Trường THCS Nguyễn Trãi" ở hai tỉnh không bị gộp nhầm.

#### Kết quả và precision từng luật

Precision đo trên mẫu phân tầng cố định (≤50 bản ghi/luật, seed theo từng luật: `eval/make_cleaning_sample.py`). **Toàn bộ 932 bản ghi mẫu đã được người duyệt** (cột `human_label` trong `eval/cleaning_sample_v3.csv`); tính bằng `eval/score_cleaning_sample.py`. Precision = đúng / (đúng + sai); bản ghi "chưa rõ" không tính vào mẫu số và được đếm riêng. Cột "Sau sửa" là precision trên cùng mẫu sau khi sửa luật theo các lỗi người duyệt chỉ ra (xem dưới).

| Luật | Số bản ghi | Mẫu | Sai | Chưa rõ | Precision | Sau sửa |
|---|---:|---:|---:|---:|---:|---:|
| Loại `tier_Tskip` (cảnh, hành động) | 10.987 | 50 | 0 | 1 | 100% | |
| Loại `tier_T3_concept_leaf` (loài cây/cá/vật nuôi) | 1.929 | 50 | 0 | 1 | 100% | |
| Loại `tier_T2/T3_scene_caption` (vùng, vườn, đồi, tem, caption) | 1.515 | 100 | 0 | 39 | 100% | |
| Loại `tier_T2_concept_leaf` | 199 | 50 | 1 | 17 | 97% | |
| Loại `tier_T2/T3_concept_unrecognized` | 33 | 33 | 3 | 11 | 86% | |
| Loại `admin_unit_already_in_gazetteer` | 485 | 50 | 0 | 0 | 100% | |
| Loại `generic_name` ("Quán Cơm Bình Dân") | 150 | 50 | 0 | 2 | 100% | |
| Loại `misbranch_to_G_heritage_site` (chùa/đền/di tích) | 135 | 50 | 0 | 0 | 100% | |
| Loại `component_or_scene` (tổ máy, đập tràn, tuabin) | 91 | 50 | 0 | 0 | 100% | |
| Loại `certification_or_code` (mã vùng trồng, VietGAP) | 34 | 34 | 0 | 0 | 100% | |
| Loại `dang = Danh chủng` (đã có) | 110 | 50 | 1 | 0 | 98% | |
| Đổi nhãn `Organization → Facility` (làng nghề, điểm du lịch, thủy điện) | 2.504 | 50 | 1 | 1 | 98% | |
| Đổi nhãn `Organization → Product` (đặc sản) | 129 | 50 | 1 | 3 | 98% | 100% |
| Đổi nhãn `Event → Organization` ("Giải Khát …") | 50 | 50 | 4 | 4 | 91% | 100% |
| **Giữ lại** T2/T3 | 811 | 50 | 3 | 0 | 94% | 98% |
| **Giữ lại** T5/T6 | 11.294 | 50 | 3 | 1 | 94% | 96% |
| **Giữ lại** Tlast | 227.553 | 50 | 0 | 2 | 100% | |
| *Kiểm tra độc lập: giữ lại T2–T6, seed khác (mô hình chấm)* | — | 80 | 2 | 0 | *97,5%* | |

**Sửa luật sau khi người duyệt** (8/17 lỗi được sửa; 9 lỗi còn lại là trường hợp lẻ, viết luật riêng sẽ overfit):
- Chợ có tên dưới nhánh lá "chợ…" chuyển `Organization → Facility/Market` (212 bản ghi, vd. Chợ Đồng Xuân, chợ nổi Ngã Bảy, chợ đầu mối Đà Nẵng). Chợ dưới nhánh nhà hàng ("Chợ Hải Sản Tuấn Ghẹ") vẫn là quán ăn.
- "Giải Khát / Vỉa Hè / Ven Đường / Trái Cây" thêm vào danh sách cụm từ chung: loại thêm 40 tên không định danh ("Giải Khát Vỉa Hè", "Cafe & Giải Khát"); giữ "Giải Khát Dì Liên".
- "Gốm sứ X" giữ là công ty (Minh Long, Cường Phát, Tân Việt Mỹ…), không đổi thành đặc sản.

Tổng: loại **15.765** bản ghi, đổi nhãn **2.888** bản ghi.

**Quá trình (đã ghi lại vì có ý nghĩa với hướng tiếp cận):** phiên bản luật đầu tiên loại mọi bản ghi T2/T3 "không giống tổ chức" — đo ra precision chỉ **69% (T2)** và **86% (T3)**: loại nhầm khách sạn ("Hotel Continental Saigon"), nông trường, đặc sản ("Muối Cà Ná", "Rượu Kim Sơn"), điểm du lịch được công nhận. Luật gắn cờ `suspected_domain = society` cho bưu điện/trường học đo ra **0%** (trường trong nhánh E đều là trường tư; bưu điện thuộc VNPost là doanh nghiệp) và đã bị bỏ. Chuyển sang luật dựa trên nhánh lá taxonomy cho kết quả trên.

**Giới hạn của phép đo:**
- Người duyệt chấm chặt hơn mô hình ở 25/932 dòng (chủ yếu: chợ đầu mối phải là `Facility`, tên "Giải Khát …" không định danh). Cột "Sau sửa" đo trên cùng mẫu đã dùng để tìm lỗi nên lạc quan; cần mẫu mới để đo độc lập.
- Nhóm "chưa rõ" lớn nhất là **vùng nguyên liệu/đặc sản vùng** ("Vùng thanh long Châu Thành"). **Đã xử lý:** thêm loại node `ProductionArea` (xem mục 2.5). Các tên chỉ là sản phẩm mà không có chữ "Vùng" ("Gạo Bao thai Chợ Đồn") vẫn bị loại.
- Xã "đạt chuẩn nông thôn mới" không tạo node mới. **Đã xử lý:** mức chuẩn được gắn thành thuộc tính `ntm_level` của node xã chính thức (xem mục 2.5).

### 2.4. Khai phá dữ liệu thay cho luật tay: đường phố & chuỗi cửa hàng (0 LLM call)

**Bằng chứng đường → quận (`src/street_evidence.py`).** Đếm (tỉnh, đường) → quận trên các POI Overture có số nhà thật trong `raw_address`, sau đó dùng kết quả cho hai việc:
- **Từ điển đường phố khai phá**: tên đường xuất hiện kèm số nhà ở ≥ 3 POI. Nhờ đó khoảng 4.000 bản ghi nhận được tên đường. Kiểm tay 40 mẫu thì khoảng 38 đúng.
- **Kiểm tra quận ghi trong ngoặc**: một quận bị **gỡ bỏ** khi đủ cả ba điều kiện: (a) đã có ≥ 3 POI trên đường đó nhưng chưa POI nào thuộc quận này; (b) quận có ≥ 50 POI, đủ dày để "không thấy" mang ý nghĩa "không có"; (c) tên đường có ở < 10 tỉnh (loại các tên phổ biến như Trần Phú, Lê Lợi). Quận bị gỡ được lưu lại ở thuộc tính `district_conflict`. Có 924 quận bị gỡ, kiểm tay mẫu đúng khoảng 95%. Ví dụ: "56 Nguyễn Trọng Tuyển" không nằm ở Quận 7. Tên phường trùng tên đường (Yên Hòa, Thảo Điền) được xác định lại bằng cây hành chính chính thức.

**Lọc chuỗi cửa hàng (`find_chains`).** Hàm này gom các tên cửa hàng giống nhau và nối từng cửa hàng tới node Brand bằng cạnh `BRANCH_OF`. Trước đây cách gom chỉ dựa vào tên nên sinh ra Brand giả, ví dụ "Bún Đậu Mắm Tôm", "Nhậu Bình Dân", "Loan". Nay mỗi cụm được chấm bằng bằng chứng khai phá:

| Tín hiệu (khai phá từ dữ liệu) | Kết quả |
|---|---|
| Cụm tên trùng với phần mô tả của ≥ 3 cửa hàng khác tên ("Cô Ba - **Bún Đậu Mắm Tôm**"), hoặc trùng chính nhánh taxonomy của các thành viên ("Xi măng") | Không phải brand → bỏ |
| Website có tên miền chứa tên brand dùng ở ≥ 2 tỉnh, hotline 1900/1800 ở ≥ 2 tỉnh, hoặc số điện thoại khác ở ≥ 3 tỉnh (từ dữ liệu POI) | `accepted`, conf 0.90 |
| Tên cửa hàng trong cụm ghi ≥ 2 địa chỉ số nhà khác nhau ("Maycha - 12 Lê Lợi", "Maycha - 30 Trần Phú"), với cụm đã đủ điều kiện tên bên dưới | `accepted`, conf 0.80 |
| ≥ 3 cửa hàng trong cụm có ghi tên đường và tất cả cùng một đường (một quán bị ghi lặp: "Vỹ Dạ Xưa", "Nhà Hàng Sân Vườn Pacific") | Không phải chain → bỏ |
| Chỉ trùng tên (≥ 5 tỉnh có từ hiếm, hoặc ≥ 3 từ đặc trưng) | `candidate`, conf 0.55 |

Đếm theo node Brand đích của cạnh `BRANCH_OF` loại chain:
- Trước: **591** Brand được tạo từ chain, chỉ dựa vào tên; trong đó các cụm trải ≥ 5 tỉnh được `accepted` dù không có bằng chứng.
- Sau: **62** Brand `accepted` có bằng chứng, ví dụ Burger King, Phê La, The Alley, Pizza 4P's, Nha khoa Việt Mỹ. Một số di động ở chỉ 2 tỉnh thường là một quán bị Overture định vị hai lần (An Cafe, Layla, Gạch Cafe), nên không đủ. Đổi lại, vài chuỗi thật như Phở Thìn, Soya Garden cũng bị hạ về `candidate`.
- Sau: **50** Brand `accepted` nhờ địa chỉ chi nhánh (KOI Thé, Starbucks, Shynh House, Trà Sữa Yi He Tang…). 26 cụm bị loại vì là một quán ghi lặp. Còn **478** Brand `candidate`.
- Đã đọc tay cả 50 cụm 0.80: 49 cụm đúng. Cụm sai duy nhất là "Phúc Lộc Thọ", gộp chung hai doanh nghiệp trùng tên (cơm gà ở Vũng Tàu và lẩu nướng ở Hạ Long).
- **Nhãn người** trên 60 cụm candidate ngẫu nhiên (`eval/chain_candidate_sample.csv`, gán nhãn trước khi có luật địa chỉ):
  - Tổng: 38 chain, 16 không phải chain, 6 chưa rõ. Precision của candidate là 38/54 = **70%** (không tính "chưa rõ").
  - Luật địa chỉ nâng hạng 6 cụm, cả 6 đều là chain (0 nhầm). Đây là số đo trên chính mẫu đã dùng để tìm ra luật nên lạc quan; cần mẫu mới để đo độc lập.
  - Không phải chain có hai kiểu: (a) cùng một quán bị ghi nhiều lần (Đèn Lồng Đỏ, Vỹ Dạ Xưa); (b) tên quán phổ biến, mỗi nơi một chủ (Say Cafe, Today Coffee, Leng Keng). Kiểu (a) nay đã bị loại bằng luật "cùng một đường". Với kiểu (b), đã thử thêm hai tín hiệu: số điện thoại POI khác nhau, và mức đồng nhất taxonomy giữa các cửa hàng trong cụm. Cả hai đều không tách được, nên nhóm 0.55 vẫn giữ `candidate`.
  - **Mẫu độc lập** `eval/chain_sample_v2.csv` gồm 80 cụm chưa từng xem: 25 cụm 0.90, 25 cụm 0.80, 30 cụm 0.55, xáo trộn và ẩn tầng. Tầng thật nằm trong `chain_sample_v2_tiers.json`. Mẫu đã được gán nhãn. Kết quả:

| Tầng | Chain | Không phải | Chưa rõ | Precision (bỏ "chưa rõ") |
|---|---:|---:|---:|---:|
| 0.90 – số điện thoại / website | 21 | 3 | 1 | **87,5%** |
| 0.80 – ≥ 2 địa chỉ chi nhánh | 24 | 1 | 0 | **96%** |
| 0.55 – `candidate` | 21 | 5 | 4 | **81%** |
| Gộp hai tầng `accepted` | 45 | 4 | 1 | **91,8%** |

  - 3 lỗi ở tầng 0.90 (Xưởng Cà Phê, Khánh Ngọc Spa, Nhà Hàng Hương Rừng) đều chỉ dựa vào một tên miền xuất hiện ở đúng 2 tỉnh. Nếu nâng ngưỡng lên ≥ 3 tỉnh thì mất 8 chain đúng (Texas Chicken, Sushi World, San Fu Lou…) để bỏ 3 cụm sai, nên giữ nguyên ngưỡng 2 tỉnh.
  - Lỗi duy nhất ở tầng 0.80 là "Phúc Lộc Thọ" (gộp hai doanh nghiệp trùng tên), khớp với kết quả đọc tay ở trên.
- Có 127 tên chung chung đã bị loại.

Với người (Person) có dạng "Tên (X)":
- Cạnh `ENDORSES` chỉ được tạo khi taxonomy của người đó thuộc nhánh **quảng cáo**.
- Tên brand được tách theo brand đã biết: "Mascara Maybelline" → Maybelline; "Acecook Hảo Hảo" → Hảo Hảo, kèm `BRAND_OF` Acecook.
- Tiền tố "TVC" bị bỏ, và những trường hợp như "(TVC ngân hàng)" không tạo cạnh.

**Gộp người trùng tên.** Chỉ gộp khi đủ cả ba điều kiện:
- tên dài là phần mở rộng của tên ngắn;
- tên dài không phải tên cặp đôi (không chứa ` - `, `&`, `và`);
- hai node có chung ít nhất một hàng xóm trong đồ thị (category, brand).

Kết quả: gộp "Sơn Tùng" vào "Sơn Tùng M-TP", và gộp 2 node "Hồ Ngọc Hà". Hai cặp "Lê Thị Hồng" / "Lê Thị Hồng Nhung" và "Hari Won" / "Hari Won - Trấn Thành" được giữ riêng.

**Chưa làm:**
- Cạnh `WORKS_FOR` từ "(Tinhvan)": có 14 Organization mang tên Tinh Vân, không xác định được người này làm ở đơn vị nào, nên không nối.
- Đo độ chính xác độc lập của 552 candidate.


### 2.5. Vùng sản xuất (`ProductionArea`) & xã đạt chuẩn nông thôn mới (0 LLM call)

**`ProductionArea`** là loại node mới thuộc domain economy.
- **Cách nhận diện:** tên có dạng "Vùng (trồng | nguyên liệu | chuyên canh | nuôi)? <cây/con> <địa danh>". Địa danh ở cuối tên được tra theo tỉnh đã biết, để tách thành cạnh `located_in` (tới huyện hoặc tỉnh) và thuộc tính `crop`. Ví dụ "Vùng nhãn Châu Thành (Đồng Tháp)" → `crop` = "nhãn", nằm ở Huyện Châu Thành.
- **Kết quả:** 500 vùng, đều có `located_in` (326 ở cấp huyện, 174 ở cấp tỉnh). 86 tên chỉ nói vùng chung chung ("Vùng nấm rơm ĐBSCL") bị loại vì không gắn được vào đơn vị hành chính nào.
- **Liên kết chéo `PRODUCES`:** vùng được nối tới sản phẩm `SpecialtyProduct` khi cùng loại cây và cùng tỉnh; nếu cả hai đều đã gắn tới cấp huyện thì phải cùng huyện. Có 37 cạnh, ví dụ "Vùng vải thiều Lục Ngạn" → "Chỉ dẫn địa lý vải thiều Lục Ngạn". Đọc tay cả 37 cạnh đều đúng.

**Xã đạt chuẩn nông thôn mới:**
- 468 bản ghi nhánh "Xã & khu dân cư đạt chuẩn nông thôn mới" không tạo node mới. Mỗi bản ghi được tìm đúng node xã trong cây hành chính chính thức qua `find_ward` (dùng tỉnh và huyện ghi trong ngoặc), rồi gắn thuộc tính `ntm_level`.
- Kết quả: 460 xã được gắn (nâng cao 236, kiểu mẫu 218, cơ bản 4). 8 xã không tìm thấy trong danh mục chính thức nên không gắn.

**Sửa ontology kèm theo:** cho phép nguồn `rule` với cạnh `brand_of` và `works_for`. Trước đó, cạnh "Hảo Hảo -BRAND_OF-> Acecook" tách ra từ tên "Acecook Hảo Hảo" bị validator loại một cách âm thầm.


### 2.6. Chạy thử gộp 3 nhánh E + B + G (chưa nạp Neo4j, E vẫn là đồ thị chính)

- **Dữ liệu và kết quả:** pipeline dùng nguyên luật của E, chạy trên 467.505 bản ghi (E 258k, B 111k, G 98k). Kết quả: 443.070 node, 772.652 cạnh, mất 152 giây, dùng 2,5 GB RAM. 
- **Liên kết chéo nhánh:**
  - 434 cạnh trực tiếp nối hai nhánh khác nhau, chủ yếu là `works_for` từ người (B) tới doanh nghiệp (E/G), ví dụ "Mai Kiều Liên → Vinamilk", "GS Nguyễn Thanh Liêm → Vinmec".
  - 61 node chung (Brand/Organization/Project) được nối từ ≥ 2 nhánh, ví dụ Vingroup, Vinmec, Highlands Coffee.
  - Đọc tay 30 cạnh `works_for`: khoảng 26 đúng. Các lỗi đến từ G xếp sự kiện, chương trình TV hoặc chức danh thành Organization ("AFF Cup 2008", "Tổng Thư ký Quốc hội").
- **Lỗi lộ ra khi gộp và đã sửa trong code chung:**
  - Gộp người theo tiền tố tên chỉ còn áp dụng khi phần thêm là nghệ danh viết hoa (`M-TP`). Lý do: ở B, "Nguyễn Thị Vân" và "Nguyễn Thị Vân Anh" là hai người khác nhau.
  - Tên trùng hệt nhau chỉ được gộp khi chung một hàng xóm không phải category.
  - Bước gộp chạy một lượt, không còn O(n²).
  - Tên tỉnh trong ngoặc ("Mẹ VNAH X (Đồng Nai)") không còn bị nối thành `works_for`.
- **Đã sửa 2 lỗi phân loại của B/G** (0 LLM call; trên E chỉ loại 2 bản ghi "Dịch vụ …" vốn bị xếp nhầm thành `Facility`, không node E nào đổi nhãn):
  - *Trang phục, phong tục, tiết mục biểu diễn* (`dang` = Danh thức/Danh tục): chỉ thành `Facility` khi tên trông như một nơi chốn (Làng/Chợ/Khu du lịch/Đồng muối…). Kết quả: Facility của B giảm từ 1.891 xuống 67, đọc 15 mẫu thì đều là làng nghề hoặc chợ thật.
  - *Sự kiện học từ taxonomy* (`event_branches`): nhánh L1 › L2 mà ≥ 80% tên tự mô tả là sự kiện ("Lễ/Giải/Vụ/Trận…", tối thiểu 10 tên) được học là nhánh sự kiện. Các tên chưa rõ loại trong nhánh đó chuyển thành `Event`, trừ tên có đầu tổ chức ("Công ty/Hội/Trường…"). Event của G tăng từ 14.237 lên 23.324, Organization giảm từ 67.422 xuống 60.187. Đọc 50 tên bị đổi nhãn thì cả 50 đều đúng. Trên E không học ra nhánh nào.
- **Còn lại chưa sửa:**
  - Tên người dính chức danh hoặc chú thích ảnh ("Ảnh nhà thơ Hữu Thỉnh viết bên bàn làm việc").
  - Một số Event của B là loại nghi lễ chung chung chứ không phải sự kiện cụ thể ("Lễ thành hôn (lễ cưới chính)").
  - Show truyền hình vẫn là Organization ("Người mẫu Việt Nam").
  - Khoảng 1.465 xã "Anh hùng LLVTND" vẫn bị loại.

### 2.7. Lớp LLM đã duyệt (kg-gen, cụm FPT) phủ lên bản rule — `src/merge_llm_overlay.py`
Bản cuối `export/` = bản rule `export_rule/` + đồ thị kg-gen FPT đã qua người duyệt
(`kg_llm/fpt/output/fpt_wide3_dedup`, quy trình ở `docs/kg_llm/09_quy_trinh_mo_rong_graph_fpt.md`).
Bản rule vẫn là nguồn chính cho địa giới, địa chỉ, đường, danh mục, thương hiệu; từ đồ thị LLM chỉ lấy:

| Hạng mục | Số lượng | Ghi chú |
|---|---:|---|
| Cạnh ngữ nghĩa kg-gen đưa vào (`source="llm"`, `extractor="kg-gen-typed"`) | **`104`** | `holds_position` 19, `subsidiary_of` 17, `branch_of` 15, `partner_of` 13, `invests_in` 9, `founded_by` 8, `member_of` 6, `owns` 5, `acquired` 4, `produces` 3, `brand_of` 2, `develops`/`organizes`/`participates_in` 1 |
| Cạnh kg-gen đã có sẵn trong bản rule | `5` | Giữ bản rule |
| Cạnh kg-gen bị `OntologyValidator` loại | `26` | Đều là `located_in` từ LLM (ontology không cho nguồn `llm` với `located_in`), ghi ở `export/rejected_edges.jsonl` |
| Node mới do LLM tạo (`status="candidate"`, `source="llm"`) | `73` | Chỉ thêm node có cạnh được chấp nhận; các node khác khớp vào node sẵn có qua id, `source_ids` hoặc tên/alias duy nhất (vd. `kg:trương gia bình` → `person:truong-gia-binh`, FPT → `org:fpt`) |
| Node gộp theo quyết định duyệt (`merge_decisions.csv`, "y") | `18` | Tên node bị gộp chuyển thành `aliases`; `source_ids` hợp nhất |
| Node được bổ sung thuộc tính Wikidata (`wikidata_*`, `wd_*`) | `2.615` | Chỉ thêm khóa chưa có |
| Cạnh rule của đồ thị kg-gen bị bỏ qua | `14.614` | Bản rule ngày 04/12, đã được bản POC thay thế |

Sau khi phủ, `eval_consistency` vẫn sạch (0 cạnh treo, 0 trùng, 0 vi phạm schema/bậc ra/chu trình), 16/16 kịch bản Neo4j đạt kỳ vọng,
và Text2Cypher đạt EA 100% trên cả 5 bộ câu hỏi (sau khi sửa thứ tự kết quả của truy vấn đường đi ngắn nhất: `ORDER BY` độ dài).
Tỷ lệ cạnh LLM trong đồ thị: `104 / 569.155` (~0,02%).

---

## 3. Đánh giá Chất lượng Làm giàu Dữ liệu (POI & Company Registry) & Tính Nhất quán

### 3.1. Hiệu quả Tích hợp Dữ liệu POI & Đăng ký Doanh nghiệp (kèm Chốt chặn Xung đột)
Một phát hiện quan trọng trong quá trình nghiên cứu là dữ liệu khớp tên thô giữa `branch_E` và `poi_data` có hiện tượng **trùng tên khác tỉnh** (ví dụ: cơ sở *"Line Coffee (Tp. Quảng Ngãi, Quảng Ngãi)"* bị khớp nhầm sang quán *"Line Coffee"* tại Quận Bình Thạnh, TP.HCM sau khi cắt hậu tố ngoặc). Bộ lọc **`PoiCompanyEnricher` (Province Conflict Guard)** đã giải quyết triệt để vấn đề này:

| Chỉ số Làm giàu & Kiểm soát Nhiễu | Số lượng | Tác động lên Chất lượng Graph |
|---|---:|---|
| Bản ghi POI bị chặn do **lệch Tỉnh/Thành** với tên gốc (`poi_province_conflict_blocked`) | **`7.182`** | Ngăn chặn hoàn toàn việc gắn sai tọa độ GPS và địa chỉ của cơ sở trùng tên ở tỉnh khác |
| Bản ghi Doanh nghiệp bị chặn do lệch Tỉnh/Thành (`company_province_conflict_blocked`) | **`220`** | Đảm bảo không gắn nhầm Mã số thuế của pháp nhân trùng tên khác địa phương |
| Bản ghi POI đa nghĩa thiếu tỉnh bị bỏ qua an toàn (`poi_ambiguous_without_province_skipped`) | **`17.151`** | Ưu tiên Độ chính xác (Precision) hơn Độ phủ mù quáng |
| Doanh nghiệp được làm giàu **Mã số thuế (`tax_code`), loại hình & tình trạng pháp lý** | **`1.368`** | Bổ sung định danh pháp nhân chính thức và URL nguồn cổng dữ liệu mở |
| Thực thể được làm giàu **Tọa độ GPS (`lat/lon`), SĐT, Website, Địa chỉ thực địa** | **`12.346`** | Sẵn sàng cho bài toán bản đồ số và giải quyết sáp nhập phường chia tách (`partial=true`) |
| Thực thể khôi phục mới hoàn toàn cạnh `located_in` (trước đó mồ côi địa lý) | **`+7.457`** | Nâng độ phủ địa lý của `Organization` lên **`74,94%`** (`201.047` cạnh `located_in`) |
| Thực thể được tinh chỉnh chi tiết hơn từ cấp Tỉnh xuống cấp **Quận/Huyện & Phường/Xã** | **`+6.484`** | `1.594` quận/huyện + `4.890` phường/xã chính thức |
| Tổng số Node Địa chỉ chi tiết (`Address`) sau tích hợp | **`16.727`** | **Tăng gấp 2,18 lần** so với bản trước khi tích hợp POI/Company (`7.655` node) |

### 3.2. Kết quả Kiểm thử Toàn vẹn & Nhất quán Tự động (`eval_report.json`)
Toàn bộ `284.012` Node và `569.155` Relationship của bản cuối (`export/`, đã gồm lớp LLM) đạt **100% tiêu chuẩn kiểm định Ontology**:
- **Cạnh treo (`dangling_edges`):** `0`
- **Cạnh trùng lặp bộ ba `(start, type, end)`:** `0`
- **Vi phạm Domain / Range / Thuộc tính bắt buộc của Ontology:** `0` (Trong quá trình build, `OntologyValidator` đã tự động phát hiện và chặn `1` cạnh sai quy tắc nguồn: một `Event` khớp nhầm vào `poi_enrichment` sinh cạnh `held_in`, được ghi nhận minh bạch tại `export/rejected_edges.jsonl`).
- **Vi phạm bậc ra tối đa (`cardinality_violations = 0` trên mọi quan hệ đơn trị):** `located_in <= 1`, `held_in <= 1`, `branch_of <= 1`, `part_of_region <= 1`, `has_address <= 1`, `on_street <= 1`, `subcategory_of <= 1`.
- **Kiểm tra Chu trình trên 8 quan hệ DAG (`cycles_detected_in_dags`):** `false` (0 chu trình trên `subsidiary_of`, `branch_of`, `brand_of`, `acquired`, `part_of`, `part_of_region`, `merged_into`, `subcategory_of`).
- **Tỷ lệ cạnh chất lượng cao (`status = "accepted"`):** **`98,99%`** (`563.382` accepted / `5.773` candidate).

---

## 4. Kết quả Đánh giá 16 Kịch bản Truy vấn Cypher trên Neo4j 5 (`neo4j_benchmark.json`)

Toàn bộ **16 / 16 kịch bản** (gồm 14 kịch bản nghiệp vụ từ 1–6 bước và 2 kịch bản kiểm chứng giới hạn chống ảo giác) đều **PASS 100%** trực tiếp trên Neo4j 5 với **độ trễ ấm trung bình chỉ `6,89 ms`** (tối đa `25,01 ms`):

| Mã | Số Hop | Tóm tắt Kịch bản Truy vấn | Số kết quả | Độ trễ ấm (ms) | Kết quả mẫu tiêu biểu từ Neo4j 5 |
|---|---:|---|---:|---:|---|
| **`MH-01`** | **4** | **Phạm Nhật Vượng → Vingroup → Công ty con → Dự án → Sự kiện** | **3** | `0,87 ms` | `Phạm Nhật Vượng (Chủ tịch HĐQT) -> Tập đoàn Vingroup -> Vinhomes -> Times City -> Nhạc nước Times City` / `Hội chợ Xuân Times City` |
| **`MH-02`** | **5** | **Phạm Nhật Vượng → Tập đoàn → Công ty con → Dự án → TTTM → Tenant** | **146** | `3,67 ms` | `Times City <- Trà Sữa Tocotoco - Times City`, `Nét Huế - Times City`, `WinMart Times City`... |
| **`MH-03`** | **6** | **Giao thoa Liên Tập đoàn qua mặt bằng đại đô thị** | **15** | `1,91 ms` | `Masan Group (qua WinMart -> WinMart Times City)`, `Golden Gate Group (qua Kichi-Kichi)`, `Jollibee Foods Corp (qua Highlands Coffee)` |
| **`MH-04`** | **3** | **Nhà sáng lập → Dịch vụ di chuyển xanh ← Cung ứng xe → Mẫu xe** | **1** | `1,20 ms` | `Phạm Nhật Vượng -> Xanh SM (GSM, taxi điện) <- VinFast -> VinFast VF 8` |
| **`MH-05`** | **4** | **Bưu điện trên toàn Tỉnh Phú Thọ mới (gộp Vĩnh Phúc + Hòa Bình + Phú Thọ)** | **381** | `22,55 ms` | Tự động gom bưu cục từ cả Phú Thọ cũ, Vĩnh Phúc và Hòa Bình qua cạnh `MERGED_INTO` |
| **`MH-06`** | **3** | **Tập đoàn FPT → Chuỗi Long Châu → Chi nhánh tại Đà Nẵng (cũ & mới)** | **89** | `10,57 ms` | `Long Châu - 18 Nguyễn Nhàn, P. Cẩm Lệ, TP. Đà Nẵng`, `P. Hội An Đông`... |
| `SC-01` | 1 | Lãnh đạo tập đoàn, nhà khoa học & trưởng VP luật sư | **856** | `15,86 ms` | `Phạm Nhật Vượng -> Tập đoàn Vingroup`, `Bùi Hải Hưng -> VinAI Research`, `Hoàng Thúc Tính -> VPLS Hoàng Thúc Tính` |
| `SC-02` | 1 | Nghệ sĩ / KOL đại sứ thương hiệu (`ENDORSES`) | **30** | `1,55 ms` | `Sơn Tùng M-TP -> Oppo`, `Văn Quyết -> Vinamilk`, `Đông Nhi -> Heineken` |
| `SC-03` | 1 | Sở hữu cổ phần (`OWNS`) & Thương vụ M&A (`ACQUIRED`) | **7** | `0,80 ms` | `Tập đoàn Vingroup -[OWNS 99.0%]-> Công ty CP VinBigData`, `Nvidia -[ACQUIRED]-> VinBrain` |
| `SC-04` | 3 | Cơ sở Highlands Coffee tại Hà Nội kèm số nhà & đường phố | **38** | `16,91 ms` | `Highlands Coffee 72A Nguyễn Trãi @ 72A Nguyễn Trãi (Quận Thanh Xuân)` |
| `SC-05` | 1 | Bệnh viện, trường học, cửa hàng trong đại đô thị Vinhomes | **175** | `4,04 ms` | `Bệnh viện Vinmec Smart City -> Vinhomes Smart City`, `Highlands -> Vinhomes Bason` |
| `SC-06` | 2 | Doanh nghiệp tổ chức/tài trợ sự kiện kèm địa phương | **3** | `0,78 ms` | `Tập đoàn Vingroup -[SPONSORS]-> Lễ trao giải VinFuture @ Hà Nội` |
| `SC-07` | 2 | Truy vấn thực thể theo tuyến đường cụ thể (`Nguyễn Khang`, Hà Nội) | **13** | `2,10 ms` | `Trà Sữa Tocotoco - 271 Nguyễn Khang | ĐC: 271 Nguyễn Khang | Khu vực: Quận Cầu Giấy` |
| `SC-08` | 2 | Doanh nghiệp đã xác thực Mã số thuế (`tax_code`) & địa phương | **1.310** | `25,01 ms` | `Công ty CP Tập đoàn Hồ Gươm (MST: 0100100181) @ Hà Nội` |
| `UN-01` | 1 | *[Kiểm chứng ngoài phạm vi]* Giám đốc SME không có dữ liệu nguồn | 0 (Đúng)** | `1,73 ms` | Trả về rỗng minh bạch, không sinh ảo giác |
| `UN-02` | 1 | *[Kiểm chứng ngoài phạm vi]* Nhà cung ứng nguyên liệu quán nhỏ | 0 (Đúng)** | `0,75 ms` | Trả về rỗng minh bạch, không sinh ảo giác |

---

## 5. Tổng hợp Hạn chế Hiện tại & Lộ trình Phát triển Tiếp theo

### 5.1. Các Hạn chế Hiện tại của POC
1. **Độ lệch phân bố giữa 3 Domain (đã có hướng xử lý, chưa chốt):** Đồ thị chính trong Neo4j vẫn chỉ dùng `branch_E`. Bản chạy thử gộp E+B+G (mục 2.6) cho 441.791 node và 769.407 cạnh: khoảng 43 nghìn Person, 24 nghìn Event, 431 cạnh nối trực tiếp giữa các nhánh. Như vậy vấn đề không còn là thiếu dữ liệu mà là B/G chưa sạch bằng E. Các lỗi còn lại của B/G:
   - tên người dính chức danh hoặc chú thích ảnh;
   - show truyền hình bị xếp thành Organization.

   Độ chính xác của B/G chưa có nhãn người gán.
2. **Thiếu vị trí (Organization có `located_in`: 74,94% → 76,52%):** Thêm hai tín hiệu khai phá từ dữ liệu, độ tin cậy thấp hơn và chỉ ở cấp tỉnh:
   - *POI đồng thuận* (822 thực thể): tên khớp ≥ 2 POI và tất cả POI đó nằm cùng một tỉnh;
   - *tên đường chỉ có ở một tỉnh* (khoảng 55 thực thể): số nhà + tên đường mà trong dữ liệu POI chỉ xuất hiện ở một tỉnh, với ≥ 5 POI.

   - *Tra cứu trực tiếp SQLite POI* (969 nghìn POI, thêm bởi nhóm): khôi phục khoảng 1.000 vị trí, trong đó 404 chính xác đến phường nhờ khớp số nhà và đường. Khớp chỉ theo tên (không có địa chỉ) chỉ cho tỉnh, không lấy tọa độ/điện thoại của một POI. Token "chung chung" khi so khớp được tính từ chính dữ liệu (xuất hiện ở ≥ 0,3% tên), không dùng danh sách viết tay.

   Mã vùng điện thoại không dùng được vì dữ liệu POI hầu như không có số máy bàn. Phần còn thiếu (khoảng 55 nghìn thực thể) không có tín hiệu nào trong dữ liệu. Nhiều trường hợp là công ty online hoặc hoạt động toàn quốc, vốn không có một vị trí đúng; cố gán sẽ làm giảm độ tin cậy.
3. **Chi nhánh trùng do ghi địa chỉ khác nhau (đã xử lý):** Hai bản ghi được gộp khi có cùng tên và cùng TTTM/dự án (`operates_in`), hoặc cùng phần tên chính và cùng địa chỉ có số nhà. Ví dụ: `Kichi Kichi - Times City` và `… (Quận Hai Bà Trưng)`. Đã gộp 3.473 node (sau khi tra cứu SQLite POI bổ sung địa chỉ).
   - Khi các bản ghi của cùng một chi nhánh ghi quận mâu thuẫn nhau, lấy quận được ghi nhiều nhất.
   - Nếu hòa (156 trường hợp), chỉ giữ cấp tỉnh và đánh dấu `district_conflict`.
   - Truy vấn Q6 (tập đoàn ngoài thuê mặt bằng của Vingroup) giảm từ 15 xuống 7 dòng vì không còn cửa hàng lặp.
   - Chưa có nhãn người gán cho các cặp đã gộp; mình chỉ đọc mẫu.
4. **Phường cũ bị chia tách một phần (giữ đa trị có chủ đích):** Không có dữ liệu nào cho biết một cơ sở thuộc phần nào của phường bị chia. Vì vậy cạnh tới tất cả phường mới được giữ với `partial: true`. Chỉ thu hẹp về một phường khi có cả tọa độ và ranh giới phường mới dạng polygon (mục 5.2.3).
5. **Danh hiệu của đơn vị hành chính (mới, chỉ trên bản gộp B/G):** Cùng cách làm với NTM, danh hiệu "Anh hùng LLVTND" của xã/huyện trong G được gắn thành thuộc tính `honor` của node xã/huyện chính thức, không tạo node mới.
   - Gắn được 1.187 trên 1.378 bản ghi; đọc 40 mẫu thì đều nằm đúng huyện ghi trong ngoặc.
   - 191 bản ghi không khớp được đơn vị hành chính hiện có.

### 5.2. Đề xuất Lộ trình Mở rộng (Next Steps)
1. **Nạp bổ sung nhánh dữ liệu `branch_P` (People) & `branch_S` (Society/Events):** Pipeline `kg_pipeline.py` và `OntologyValidator` đã hỗ trợ sẵn chế độ cập nhật tăng trưởng (`--incremental-jsonl`); chỉ cần đưa file JSONL của 2 nhánh còn lại vào để lấp đầy tức thì các cạnh `works_for`, `participates_in`, `organizes` trên diện rộng.
2. **Mở rộng Cổng dữ liệu Doanh nghiệp Quốc gia toàn 34/63 tỉnh:** Bổ sung danh bạ MST và Người đại diện pháp luật toàn quốc (tận dụng danh sách URL đã tổng hợp trong `cong_du_lieu_34_tinh_moi-v3.csv`) để nâng tỷ lệ khớp MST từ `1.368` lên >`50.000` pháp nhân và tự động sinh hàng chục nghìn cạnh `holds_position {role: "Người đại diện pháp luật"}`.
3. **Đối soát Không gian GIS (Point-in-Polygon) cho Cải cách Hành chính 2025:** Kết hợp `12.346` tọa độ `lat/lon` đã trích xuất với lớp bản đồ ranh giới `poi_data/gadm41_VNM.gpkg` để chốt chính xác 1-1 phường mới cho các khu vực `partial=true`.
5. **Tích hợp Tầng Hỏi-Đáp Tự nhiên (Text-to-Cypher / GraphRAG Agent):** Kết nối trực tiếp `ontology/ontology.json` và Neo4j Bolt (`bolt://127.0.0.1:7689`) với một tầng dịch câu hỏi tiếng Việt sang Cypher có kiểm chứng `status = 'accepted'` để cung cấp giao diện hỏi đáp trực tiếp cho người dùng cuối.
