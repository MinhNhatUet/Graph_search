# Knowledge Graph POC: Đa miền Việt Nam (`branch_E`)

Dựng **Knowledge Graph đa miền** (*Economy & Production*, *People & Lifestyle*, *Society & Events*) từ `data/branch_E.jsonl` bằng pipeline thuần luật (**0 LLM**), làm giàu địa điểm thực tế (POI Overture SQLite + CSV fuzzy), đối soát doanh nghiệp (MST) và danh mục hành chính Việt Nam trước/sau sáp nhập 2025 (63 tỉnh cũ → 34 tỉnh mới), sau đó phủ thêm lớp quan hệ ngữ nghĩa LLM (`kg-gen`) đã duyệt, nạp vào **Neo4j 5** và hỏi đáp tiếng Việt → Cypher không dùng LLM.

> **Lưu ý về đánh giá:** Hiện lớp phủ LLM (`kg-gen`) mới hoàn tất và duyệt cho cụm **FPT** (104 cạnh `source="llm"`), cụm **Vingroup** đang triển khai. Ở phần Text2Cypher, các bộ câu hỏi đã dùng để tinh chỉnh luật không còn là tập giữ kín; con số khách quan nhất là lần chạy đầu của `t2c_multihop_holdout2.jsonl` (**91,7%** EA trên 12 câu đa bước).

## 1. Luồng xử lý

```text
data/branch_E.jsonl + POI (SQLite/CSV) + Danh mục hành chính 63→34 tỉnh + shared/
  └─ build rule   kg_builder/src/kg_pipeline.py        (0 LLM) → outputs/rule_graph/ (283.957 node, 569.078 cạnh)
      └─ phủ LLM  kg_builder/src/merge_llm_overlay.py  (+ kg_llm/fpt đã duyệt) → outputs/final_graph/ (284.012 node, 569.155 cạnh)
          ├─ kiểm định  kg_builder/src/eval_consistency.py → outputs/final_graph/eval_report.json (0 vi phạm)
          ├─ nạp        graph_db/src/neo4j_loader.py       → Neo4j 5.26 (bolt://127.0.0.1:7689)
          ├─ benchmark  graph_db/src/query_runner.py       → 16 kịch bản Multi-hop (1–6 bước)
          ├─ trực quan  visualization/src/make_viz.py      → outputs/viz/index.html
          └─ hỏi đáp    text2cypher/src/text2cypher.py / t2c_ui.py (0 LLM) → Cypher tham số hóa + bảng & đồ thị (http://127.0.0.1:8765)
```

Mỗi bước xuất kết quả JSON/JSONL rõ ràng vào `outputs/`; bản cuối đang nạp vào Neo4j nằm tại `outputs/final_graph/`. Chi tiết ontology và phạm vi truy vấn xem tại `docs/deliverables/`.

## 2. Tình trạng

Số đo trên bản cuối `outputs/final_graph/` (run `run-20261208-170520`, 08/12/2026):

| Bước | Trạng thái | Kết quả chính | Tài liệu / Báo cáo |
|---|---|---|---|
| Pipeline rule (0 LLM) | xong | 283.957 node, 569.078 cạnh (`outputs/rule_graph/`); loại 14.723 thực thể nhiễu, làm giàu 12.294 POI SQLite + 1.358 doanh nghiệp (MST); độ phủ không gian 76,52% | `outputs/rule_graph/stats.json`, `05_Demo_and_Evaluation_Report.md` |
| Lớp LLM `kg-gen` (FPT) | xong, đã duyệt tay | +73 node, +104 cạnh ngữ nghĩa (`source="llm"`), gộp 18 cặp node theo review, làm giàu Wikidata cho 2.615 node | `docs/kg_llm/09_quy_trinh_mo_rong_graph_fpt.md` |
| Lớp LLM `kg-gen` (Vingroup) | đang làm | Pipeline trích xuất & giao diện duyệt (`kg_llm/vingroup/src/review_server.py`, `templates/review_ui.html`) | `kg_llm/vingroup/README.md` |
| Kiểm định toàn vẹn | xong | **284.012 node**, **569.155 cạnh**; 0 invalid node, 0 dangling edge, 0 duplicate triple, 0 vi phạm ontology/cardinality/DAG | `outputs/final_graph/eval_report.json` |
| Neo4j 5 & Benchmark Multi-hop | xong | Chạy Neo4j 5.26.0 Community qua Docker; nạp toàn bộ đồ thị trong ~179s; 16 kịch bản truy vấn 1–6 bước | `02_Graph_Query_Scope_Document.md`, `05_Demo_and_Evaluation_Report.md` |
| Hỏi đáp Text2Cypher (0 LLM) | xong | Cây gắn kết + tìm đường trên `schema_triples.json`; lần chạy đầu `t2c_multihop_holdout2` đạt **91,7%** EA (sau sửa: 100% trên cả 5 bộ) | `kg_builder/README.md`, `Non-LLM Vietnamese Text2Cypher Approaches.txt` |

**Việc còn mở:** hoàn tất duyệt và ghép lớp LLM cho cụm Vingroup; mở rộng tập kiểm thử giữ kín (holdout) độc lập cho Text2Cypher; bổ sung độ phủ tọa độ/địa chỉ cho các thực thể `Project` (39,25%) và `Event` (19,85%).

## 3. Cấu trúc repo (tách theo chức năng)

| Thư mục / File | Chức năng |
|---|---|
| `kg_builder/` | Dựng Knowledge Graph thuần luật (0 LLM), phủ lớp LLM đã duyệt và kiểm định toàn vẹn (`src/`, `eval/`, `tests/`) |
| `kg_llm/` | Trích xuất quan hệ ngữ nghĩa bằng LLM (`kg-gen`), gồm thư viện `kg-gen/` và 2 cụm độc lập `fpt/`, `vingroup/` |
| `graph_db/` | Nạp đồ thị vào Neo4j 5 (`src/neo4j_loader.py`) và chạy benchmark 16 kịch bản Multi-hop (`src/query_runner.py`, `queries/`) |
| `text2cypher/` | Hệ thống hỏi đáp tiếng Việt → Cypher không dùng LLM (`src/text2cypher.py`), Web UI (`src/t2c_ui.py`), bộ đánh giá (`eval/`) và `tests/` |
| `visualization/` | Trình sinh giao diện xem đồ thị offline (`src/make_viz.py`, `templates/viz_template.html`) |
| `shared/` | Tài nguyên miền dùng chung cho mọi module: `ontology/ontology.json`, `gazetteer/` (hành chính VN + thương hiệu), `seed/` |
| `outputs/` | Kết quả sinh ra giữa các bước: `rule_graph/` (bản rule), `final_graph/` (bản cuối nạp Neo4j), `viz/` (HTML đồ thị) |
| `data/` | Dữ liệu thô đầu vào (ignored bởi Git): `branch_E.jsonl`, POI SQLite/CSV, danh mục 63→34 tỉnh |
| `docker/` & `docker-compose.yml` | Đóng gói Docker (`docker/Dockerfile`) và điều phối Neo4j 5, Text2Cypher Web UI, pipeline (`build`, `ingest`, `evaluate`) |
| `docs/` | Tài liệu bàn giao (`docs/deliverables/`, `docs/slide/`) và nhật ký nghiên cứu LLM (`docs/kg_llm/`) |
| `archives/` | Lưu trữ file `.zip` và bản backup cũ (ignored bởi Git) |

## 4. Cài đặt và chạy

### 4.1. Chạy nhanh bằng Docker Compose (Khuyến nghị)
Yêu cầu **Docker** và **Docker Compose v2**. Chạy tại thư mục gốc của dự án:

```bash
# 1. Build image và khởi động Neo4j 5 + Text2Cypher Web UI
docker compose up -d --build

# 2. Nạp dữ liệu Knowledge Graph (kg_rule/export/) vào Neo4j (~3 phút cho 284k node / 569k cạnh)
docker compose --profile pipeline run --rm ingest

# 3. (Tuỳ chọn) Chạy bộ benchmark 16 kịch bản Multi-hop trên Neo4j
docker compose --profile pipeline run --rm evaluate

# 4. (Tuỳ chọn) Build lại toàn bộ graph từ dữ liệu thô data/ + phủ lớp LLM
docker compose --profile pipeline run --rm build
```

Sau khi khởi động:
- **Text2Cypher Web UI (hỏi đáp tiếng Việt → Cypher + bảng + đồ thị):** `http://127.0.0.1:8765`
- **Neo4j Browser:** `http://127.0.0.1:7476` (mặc định: `neo4j` / `kgpassword`)
- **Neo4j Bolt URI:** `bolt://127.0.0.1:7689`

Tuỳ chỉnh cổng/tài khoản qua biến môi trường: `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_HTTP_PORT`, `NEO4J_BOLT_PORT`, `T2C_UI_PORT`.
Dừng hệ thống: `docker compose down` (thêm `-v` nếu muốn xoá volume dữ liệu Neo4j `kg_poc_kg_poc_neo4j_data`).

### 4.2. Cài đặt môi trường Python (Chạy local không qua Docker)
Yêu cầu **Python 3.10+**.

```bash
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
```

Chạy pipeline, hỏi đáp Text2Cypher và kiểm thử (từ thư mục gốc dự án):

```bash
# Kiểm thử đơn vị & tích hợp
python -m unittest discover -s kg_builder/tests -v
python -m unittest discover -s text2cypher/tests -v
python -m unittest discover -s kg_llm/fpt/tests -v
python -m unittest discover -s kg_llm/vingroup/tests -v

# Build bản rule (0 LLM) → phủ lớp LLM đã duyệt → kiểm định toàn vẹn
python kg_builder/src/kg_pipeline.py \
  --input-jsonl data/branch_E.jsonl \
  --poi-company-csv data/branch_E_with_poi_company_fuzzy_strict.csv \
  --poi-sqlite data/poi_data/vn_places_offline.db \
  --old-prov-csv data/cong_du_lieu_63_tinh_cu-v3.csv \
  --new-prov-csv data/cong_du_lieu_34_tinh_moi-v3.csv \
  --out-dir outputs/rule_graph
python kg_builder/src/merge_llm_overlay.py
python kg_builder/src/eval_consistency.py

# Nạp Neo4j & benchmark
python graph_db/src/neo4j_loader.py --wipe
python graph_db/src/query_runner.py --neo4j

# Hỏi đáp tiếng Việt → Cypher (yêu cầu Neo4j đang chạy ở cổng 7689)
python text2cypher/src/text2cypher.py --run "Có bao nhiêu cửa hàng Highlands Coffee ở Hà Nội?"
python text2cypher/src/t2c_ui.py                    # mở http://127.0.0.1:8765

# Sinh trình xem đồ thị offline
python visualization/src/make_viz.py
```

Cài thêm thư viện `kg-gen` nếu muốn chạy lại bước trích xuất LLM trong `kg_llm/` (tuỳ chọn):

```bash
pip install -e kg_llm/kg-gen
cp kg_llm/kg-gen/.env.example kg_llm/kg-gen/.env   # điền API key vào .env
```

Chi tiết lệnh cập nhật tăng trưởng (`--incremental-jsonl`), làm mới schema (`--refresh-schema`) và chấm điểm Text2Cypher xem tại `kg_builder/README.md`.

## 5. Tài liệu

| Tài liệu | Nội dung |
|---|---|
| `docs/deliverables/01_Graph_Ontology_Document.md` | Deliverable 1: Đặc tả Relationship Ontology v1.0 (11 loại Node, 30 loại Relationship, ma trận liên miền, ràng buộc DAG/Cardinality) |
| `docs/deliverables/02_Graph_Query_Scope_Document.md` | Deliverable 2: Phạm vi truy vấn & 16 kịch bản Multi-hop (1–6 bước) kèm giới hạn hệ thống |
| `docs/deliverables/05_Demo_and_Evaluation_Report.md` | Deliverable 5: Báo cáo Demo nạp Neo4j, benchmark Cypher Multi-hop, đánh giá chất lượng & lớp phủ LLM |
| `docs/deliverables/Non-LLM Vietnamese Text2Cypher Approaches.txt` | Tài liệu nghiên cứu nền tảng cho hệ thống Text2Cypher tiếng Việt không dùng LLM (`text2cypher/src/text2cypher.py`) |
| `docs/kg_llm/01`–`09_*.md` | Nhật ký nghiên cứu dữ liệu, phương pháp build graph, NER/relationship, đối soát hành chính và quy trình mở rộng `kg-gen` cụm FPT |
| `kg_builder/README.md` | Hướng dẫn chi tiết pipeline rule, Text2Cypher, bảng điểm đánh giá và cập nhật tăng trưởng |
| `kg_llm/fpt/README.md`, `kg_llm/vingroup/README.md` | Hướng dẫn chạy `kg-gen`, lọc/khử trùng lặp và duyệt cạnh cho từng cụm thực thể |

## 6. Dữ liệu và bảo mật
- Toàn bộ pipeline chính (`kg_builder/`, `graph_db/`, `text2cypher/`, `visualization/`) vận hành **100% nội bộ (on-premise, 0 LLM)**, không gửi câu hỏi hay dữ liệu đồ thị ra ngoài.
- Dữ liệu trong `data/` và `outputs/` chứa tên cá nhân, thông tin doanh nghiệp (MST) và địa điểm thực tế — cần giữ kho lưu trữ ở chế độ private và không commit file dữ liệu thô lớn lên Git công khai.
- Chỉ nhánh mở rộng tùy chọn `kg_llm/` mới gọi API LLM bên ngoài (khi chạy `kg-gen`) và truy vấn Wikidata công khai; khóa API chỉ lưu trong `kg_llm/kg-gen/.env` (đã ignore), không đưa vào mã nguồn hay log.
- Mọi cạnh sinh từ LLM (`source="llm"`) đều gắn trạng thái kiểm soát, đi qua bước duyệt tay và kiểm định `OntologyValidator` trước khi ghép vào đồ thị chính.
