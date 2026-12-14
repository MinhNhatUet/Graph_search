# Vietnam Multi-Domain Knowledge Graph & Graph Search (`Graph_search`)

Hệ thống xây dựng **Knowledge Graph đa miền Việt Nam** (*Economy & Production*, *People & Lifestyle*, *Society & Events*) bằng pipeline thuần luật (**0 LLM**), làm giàu địa điểm thực tế (POI Overture SQLite + CSV fuzzy), đối soát doanh nghiệp (MST) và danh mục hành chính Việt Nam trước/sau sáp nhập 2025 (63 tỉnh cũ → 34 tỉnh mới), kết hợp lớp phủ quan hệ ngữ nghĩa LLM (`kg-gen`) đã duyệt tay, nạp vào **Neo4j 5** và hỏi đáp **tiếng Việt → Cypher không dùng LLM**.

> **Lưu ý về đánh giá:** Lớp phủ LLM (`kg-gen`) hiện đã hoàn tất và duyệt cho cụm **FPT** (104 cạnh `source="llm"`), cụm **Vingroup** đang triển khai. Ở phần Text2Cypher, con số khách quan nhất trên tập giữ kín lần chạy đầu (`t2c_multihop_holdout2.jsonl`, 12 câu đa bước) đạt **91,7% EA**.

---

## 1. Kiến trúc & Luồng xử lý

Dự án được tách thành các **module độc lập theo chức năng** (không import chéo giữa các module). Tài nguyên miền dùng chung nằm tại `shared/` và dữ liệu bàn giao giữa các bước đi qua `outputs/`:

```text
data/ (raw inputs) + shared/ (ontology, gazetteer, seed)
  │
  ├─► [kg_builder]    Dựng KG thuần luật (0 LLM)      ──► outputs/rule_graph/   (283.957 node, 569.078 cạnh)
  ├─► [kg_llm]        Trích xuất ngữ nghĩa (kg-gen)   ──► kg_llm/<cluster>/output/
  ├─► [kg_builder]    Phủ lớp LLM + Kiểm định         ──► outputs/final_graph/  (284.012 node, 569.155 cạnh)
  │
  ├─► [graph_db]      Nạp Neo4j 5 & Benchmark 16 kịch bản Multi-hop (1–6 bước)
  ├─► [text2cypher]   Hỏi đáp tiếng Việt → Cypher (0 LLM) + Web UI (http://127.0.0.1:8765)
  └─► [visualization] Sinh giao diện xem đồ thị offline ──► outputs/viz/index.html
```

---

## 2. Cấu trúc thư mục

```text
Graph_search/
├── shared/                 # Tài nguyên miền dùng chung cho mọi module
│   ├── ontology/           # Relationship Ontology v1.0 (ontology.json)
│   ├── gazetteer/          # Danh mục hành chính VN 63→34 tỉnh (vn_admin/) & thương hiệu (brands.csv)
│   └── seed/               # Dữ liệu hạt giống đã xác minh (verified_seed.json)
│
├── kg_builder/             # [Chức năng 1] Dựng KG thuần luật, phủ lớp LLM & kiểm định toàn vẹn
│   ├── src/                # kg_pipeline.py, ner_*, vn_admin.py, entity_cleaner.py, merge_llm_overlay.py, eval_consistency.py
│   ├── eval/               # scripts/ & datasets/ đánh giá luật làm sạch
│   └── tests/              # Unit & integration tests
│
├── kg_llm/                 # [Chức năng 2] Mở rộng quan hệ ngữ nghĩa bằng LLM (kg-gen) & duyệt tay
│   ├── kg-gen/             # Thư viện kg-gen (cài editable khi chạy trích xuất LLM)
│   ├── fpt/                # Cụm FPT: src/, config/, tests/, output/
│   └── vingroup/           # Cụm Vingroup: src/, config/, templates/ (review UI), tests/, output/, review/
│
├── graph_db/               # [Chức năng 3] Nạp Neo4j 5 & Benchmark truy vấn Multi-hop
│   ├── src/                # neo4j_loader.py, query_runner.py
│   └── queries/            # multi_hop_scenarios.cypher (16 kịch bản 1–6 bước)
│
├── text2cypher/            # [Chức năng 4] Hỏi đáp tiếng Việt → Cypher (0 LLM) & Web UI
│   ├── src/                # text2cypher.py, t2c_ui.py
│   ├── eval/               # scripts/t2c_eval.py, datasets/ (t2c_*.jsonl), reports/
│   └── tests/              # Unit tests Text2Cypher
│
├── visualization/          # [Chức năng 5] Trình sinh đồ thị HTML offline độc lập
│   ├── src/                # make_viz.py
│   └── templates/          # viz_template.html
│
├── outputs/                # Kết quả giữa các bước (rule_graph/, final_graph/, viz/)
├── docker/                 # Dockerfile chung cho các service Python
├── docker-compose.yml      # Điều phối Neo4j 5, Text2Cypher Web UI & pipeline (build/ingest/evaluate)
├── requirements.txt        # Thư viện Python cho pipeline chính
└── docs/deliverables/      # Tài liệu đặc tả Ontology, Query Scope, Báo cáo đánh giá & Text2Cypher
```

> **Lưu ý về dữ liệu không push lên Git:** Thư mục `data/` (dữ liệu thô đầu vào) và các file export graph dung lượng lớn (`outputs/*/nodes.json`, `outputs/*/relationships.json`) được ignore trong `.gitignore`. Khi chạy thực tế, đặt dữ liệu đầu vào vào `data/` rồi chạy bước `build` (hoặc chép `nodes.json` & `relationships.json` vào `outputs/final_graph/`).

---

## 3. Kết quả hiện tại

Số đo trên bản cuối `outputs/final_graph/` (run `run-20261208-170520`):

| Hạng mục | Trạng thái | Kết quả chính | Báo cáo / Đầu ra |
|---|---|---|---|
| Pipeline rule (0 LLM) | Hoàn tất | 283.957 node, 569.078 cạnh; loại 14.723 thực thể nhiễu; làm giàu 12.294 POI SQLite + 1.358 doanh nghiệp (MST); độ phủ không gian 76,52% | `outputs/rule_graph/stats.json` |
| Lớp LLM `kg-gen` (FPT) | Hoàn tất, đã duyệt | +73 node, +104 cạnh ngữ nghĩa (`source="llm"`), gộp 18 cặp node theo review, làm giàu Wikidata cho 2.615 node | `kg_llm/fpt/README.md` |
| Lớp LLM `kg-gen` (Vingroup) | Đang triển khai | Pipeline trích xuất & giao diện web duyệt cạnh (`kg_llm/vingroup/src/review_server.py`) | `kg_llm/vingroup/README.md` |
| Kiểm định toàn vẹn | Hoàn tất | **284.012 node**, **569.155 cạnh**; 0 invalid node, 0 dangling edge, 0 duplicate triple, 0 vi phạm ontology/cardinality/DAG | `outputs/final_graph/eval_report.json` |
| Neo4j 5 & Multi-hop | Hoàn tất | Neo4j 5.26.0 Community (Docker); nạp toàn bộ đồ thị ~179s; 16 kịch bản truy vấn 1–6 bước | `docs/deliverables/02_Graph_Query_Scope_Document.md` |
| Text2Cypher (0 LLM) | Hoàn tất | Cây gắn kết + tìm đường trên `schema_triples.json`; lần chạy đầu `t2c_multihop_holdout2` đạt **91,7% EA** (sau tinh chỉnh: 100% trên 5 bộ) | `text2cypher/eval/reports/` |

---

## 4. Cài đặt và chạy

### 4.1. Chạy nhanh bằng Docker Compose (Khuyến nghị)

Yêu cầu **Docker** và **Docker Compose v2**, chạy tại thư mục gốc:

```bash
# 1. Build image và khởi động Neo4j 5 + Text2Cypher Web UI
docker compose up -d --build

# 2. Nạp đồ thị từ outputs/final_graph/ vào Neo4j (~3 phút cho 284k node / 569k cạnh)
docker compose --profile pipeline run --rm ingest

# 3. (Tuỳ chọn) Chạy bộ benchmark 16 kịch bản Multi-hop trên Neo4j
docker compose --profile pipeline run --rm evaluate

# 4. (Tuỳ chọn) Build lại toàn bộ graph từ data/ + phủ lớp LLM
docker compose --profile pipeline run --rm build
```

Truy cập sau khi khởi động:
- **Text2Cypher Web UI (hỏi đáp tiếng Việt → Cypher + bảng + đồ thị):** `http://127.0.0.1:8765`
- **Neo4j Browser:** `http://127.0.0.1:7476` (mặc định: `neo4j` / `kgpassword`)
- **Neo4j Bolt URI:** `bolt://127.0.0.1:7689`

Tuỳ chỉnh cổng/tài khoản qua biến môi trường: `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_HTTP_PORT`, `NEO4J_BOLT_PORT`, `T2C_UI_PORT`. Dừng hệ thống: `docker compose down` (thêm `-v` để xoá volume dữ liệu Neo4j).

### 4.2. Chạy local bằng Python (Python 3.10+)

```bash
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
```

Chạy từng chức năng từ thư mục gốc:

```bash
# 1. Build graph thuần luật → phủ lớp LLM → kiểm định toàn vẹn
python kg_builder/src/kg_pipeline.py \
  --input-jsonl data/branch_E.jsonl \
  --poi-company-csv data/branch_E_with_poi_company_fuzzy_strict.csv \
  --poi-sqlite data/poi_data/vn_places_offline.db \
  --old-prov-csv data/cong_du_lieu_63_tinh_cu-v3.csv \
  --new-prov-csv data/cong_du_lieu_34_tinh_moi-v3.csv \
  --out-dir outputs/rule_graph
python kg_builder/src/merge_llm_overlay.py
python kg_builder/src/eval_consistency.py

# 2. Nạp vào Neo4j & chạy benchmark Multi-hop
python graph_db/src/neo4j_loader.py --wipe
python graph_db/src/query_runner.py --neo4j

# 3. Hỏi đáp tiếng Việt → Cypher (CLI & Web UI)
python text2cypher/src/text2cypher.py --run "Có bao nhiêu cửa hàng Highlands Coffee ở Hà Nội?"
python text2cypher/src/t2c_ui.py                    # mở http://127.0.0.1:8765

# 4. Sinh trình xem đồ thị offline
python visualization/src/make_viz.py                # xuất outputs/viz/index.html
```

Chạy bộ kiểm thử đơn vị theo từng module:

```bash
(cd kg_builder && python -m unittest discover -s tests -v)
(cd text2cypher && python -m unittest discover -s tests -v)
(cd kg_llm/fpt && python -m unittest discover -s tests -v)
(cd kg_llm/vingroup && python -m unittest discover -s tests -v)
```

Cài thêm `kg-gen` nếu muốn chạy trích xuất LLM trong `kg_llm/` (tuỳ chọn):

```bash
pip install -e kg_llm/kg-gen
cp kg_llm/kg-gen/.env.example kg_llm/kg-gen/.env   # điền API key vào .env
```

---

## 5. Tài liệu chi tiết

| Tài liệu | Nội dung |
|---|---|
| `docs/deliverables/01_Graph_Ontology_Document.md` | Đặc tả Relationship Ontology v1.0 (11 loại Node, 30 loại Relationship, ràng buộc DAG/Cardinality) |
| `docs/deliverables/02_Graph_Query_Scope_Document.md` | Phạm vi truy vấn & 16 kịch bản Multi-hop (1–6 bước) kèm giới hạn hệ thống |
| `docs/deliverables/05_Demo_and_Evaluation_Report.md` | Báo cáo Demo nạp Neo4j, benchmark Multi-hop, đánh giá chất lượng & lớp phủ LLM |
| `docs/deliverables/Non-LLM Vietnamese Text2Cypher Approaches.txt` | Nền tảng thiết kế hệ thống Text2Cypher tiếng Việt không dùng LLM |
| `kg_builder/README.md` | Chi tiết pipeline rule, cập nhật tăng trưởng (`--incremental-jsonl`) và bảng đánh giá |
| `kg_llm/fpt/README.md`, `kg_llm/vingroup/README.md` | Hướng dẫn chạy `kg-gen`, lọc/khử trùng lặp và giao diện duyệt cạnh |

---

## 6. Bảo mật & Dữ liệu

- Toàn bộ luồng chính (`kg_builder/`, `graph_db/`, `text2cypher/`, `visualization/`) vận hành **100% nội bộ (on-premise, 0 LLM)**, không gửi câu hỏi hay dữ liệu đồ thị ra ngoài.
- Dữ liệu thực tế trong `data/` và các file graph đầy đủ (`outputs/*/nodes.json`, `relationships.json`) không được commit lên Git.
- Chỉ nhánh mở rộng tùy chọn `kg_llm/` gọi API LLM bên ngoài; khóa API lưu trong `kg_llm/kg-gen/.env` (đã ignore). Mọi cạnh LLM đều đi qua duyệt tay và `OntologyValidator` trước khi ghép vào đồ thị chính.
