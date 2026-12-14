# Vietnam Multi-Domain Knowledge Graph Builder (`kg_builder`)

Hệ thống nghiên cứu, thiết kế **Relationship Ontology v1.0** và xây dựng **Knowledge Graph đa miền** (*People & Lifestyle*, *Economy & Production*, *Society & Events*) tích hợp đối soát dữ liệu Doanh nghiệp (MST), Địa điểm thực tế (POI Overture) và Danh mục Hành chính Việt Nam trước/sau sáp nhập 2025.

## Cấu trúc Thư mục Bàn giao (Deliverables)

- `../docs/deliverables/01_Graph_Ontology_Document.md` — **Deliverable 1:** Tài liệu đặc tả Relationship Ontology v1.0 (11 loại Node, 30 loại Relationship, ma trận liên miền, ràng buộc DAG/Cardinality và phân tích hạn chế LLM).
- `../docs/deliverables/02_Graph_Query_Scope_Document.md` — **Deliverable 2:** Tài liệu phạm vi truy vấn & 16 kịch bản Multi-hop (1–6 bước) kèm giới hạn hệ thống.
- `../outputs/final_graph/` — **Deliverable 3 (bản cuối, đang nạp trong Neo4j):** bản rule + lớp LLM (kg-gen FPT) đã duyệt — **284.012 node, 569.155 cạnh** (104 cạnh `source="llm"`).
- `../outputs/rule_graph/` — Bản trung gian do `src/kg_pipeline.py` build (0 LLM, 283.957 node / 569.078 cạnh); đầu vào của `src/merge_llm_overlay.py`.
- `../shared/` — Tài nguyên dùng chung: `ontology/ontology.json`, `gazetteer/` (`vn_admin/`, `brands.csv`), `seed/verified_seed.json`.
- `eval/` — Đánh giá luật làm sạch (`eval/scripts/`, `eval/datasets/`). (Bộ đánh giá Text2Cypher nằm tại `../text2cypher/eval/`.)
- `../outputs/viz/index.html` — Trình xem đồ thị offline (sinh bằng `../visualization/src/make_viz.py`).
- `src/`, `tests/`, `../docker/Dockerfile`, `../docker-compose.yml` — **Deliverable 4:** Mã nguồn Ingestion, Làm giàu POI/Company, Xử lý trùng lặp, Cập nhật tăng trưởng (`--incremental-jsonl`), Kiểm định Ontology & Đóng gói Docker + Neo4j 5.
- `../docs/deliverables/05_Demo_and_Evaluation_Report.md` — **Deliverable 5:** Báo cáo Demo thực nghiệm nạp Neo4j, kết quả benchmark truy vấn Cypher Multi-hop, đánh giá chất lượng và lộ trình mở rộng.
- `../docs/deliverables/Non-LLM Vietnamese Text2Cypher Approaches.txt` — Tài liệu nghiên cứu nền tảng cho hệ thống Text2Cypher tiếng Việt không dùng LLM (`src/text2cypher.py`).

## Hướng dẫn Chạy Nhanh (Quickstart)

### 1. Chạy Kiểm thử Đơn vị & Tích hợp (Unit Tests)
```bash
python3 -m unittest discover -s tests -v
```

### 2. Build Graph: bản rule (0 LLM) rồi phủ lớp LLM đã duyệt
```bash
python3 src/kg_pipeline.py \
  --input-jsonl ../data/branch_E.jsonl \
  --poi-company-csv ../data/branch_E_with_poi_company_fuzzy_strict.csv \
  --old-prov-csv ../data/cong_du_lieu_63_tinh_cu-v3.csv \
  --new-prov-csv ../data/cong_du_lieu_34_tinh_moi-v3.csv \
  --out-dir export_rule
python3 src/merge_llm_overlay.py          # export_rule/ + kg-gen FPT (fpt_wide3_dedup, merge_decisions.csv) -> export/
python3 src/eval_consistency.py           # -> export/eval_report.json
```
`merge_llm_overlay.py` giữ bản rule làm nguồn chính; từ đồ thị kg-gen chỉ lấy cạnh ngữ nghĩa (`source="llm"`, `extractor="kg-gen-typed"`,
qua `OntologyValidator`), thuộc tính Wikidata và các gộp node đã duyệt "y". Chi tiết: `../docs/deliverables/05_Demo_and_Evaluation_Report.md` mục 2.7.
(`docker compose --profile pipeline run --rm build` chạy cả hai bước.)

### 3. Khởi động Neo4j 5 bằng Docker Compose, Nạp Graph & Chạy Kịch bản Truy vấn Multi-hop
```bash
docker compose up -d neo4j
docker compose --profile pipeline run --rm ingest
docker compose --profile pipeline run --rm evaluate
```
Truy cập Neo4j Browser tại `http://127.0.0.1:7476` (`neo4j` / `kgpassword`), Bolt tại `bolt://127.0.0.1:7689`.

### 3b. Hỏi đáp tiếng Việt → Cypher (Text2Cypher, 0 LLM) — `src/text2cypher.py`
Từ điển thực thể lấy từ `export/nodes.json` (tên + aliases, khớp cả không dấu), luật tiếng Việt (nào/ai/bao nhiêu/không có/trên N/nhiều…nhất/top N), tự tìm đường đa bước trên lược đồ `ontology.json`, xuất Cypher tham số hóa có kiểm tra allowlist, chạy giao dịch chỉ đọc.
```bash
python3 src/text2cypher.py "Có bao nhiêu cửa hàng Highlands Coffee ở Hà Nội?"     # chỉ in Cypher + params
python3 src/text2cypher.py --run "tinh nao co nhieu buu dien nhat"                 # chạy trên Neo4j (bolt 7689)
python3 src/text2cypher.py --run < cau_hoi.txt                                     # mỗi dòng một câu
python3 src/t2c_ui.py                                                              # UI test: http://127.0.0.1:8765 (bảng + đồ thị)
```
Câu được đọc thành **cây gắn kết** (mỗi danh từ / tên gắn vào nút nó bổ nghĩa; ngăn xếp mệnh đề cho `do / bởi / được / mà`
— động từ cuối mệnh đề đóng mệnh đề đó; `và / nhưng` tạo nhánh anh em; "tập đoàn đó" tham chiếu ngược), rồi biên dịch cả cây thành
một mẫu Cypher liền mạch. Đường đi chỉ dùng các bộ ba (nhãn, quan hệ, nhãn) có dữ liệu thật: sau khi nạp lại đồ thị chạy
`python3 src/text2cypher.py --refresh-schema` (ghi `export/schema_triples.json`).

Đánh giá (`python3 eval/scripts/t2c_eval.py --gold eval/datasets/<tệp>`, so kết quả thực thi với Cypher viết tay, ghi báo cáo vào `eval/reports/`):

| Bộ | Số câu | Ghi chú | EA |
|---|---|---|---|
| `t2c_multihop.jsonl` | 25 (2–5 bước) | dùng để tinh chỉnh; trước khi đổi sang cây: 64% | 100% |
| `t2c_multihop_holdout.jsonl` | 14 | lần chạy đầu 78,6%; đã sửa lỗi sau đó | 100% |
| `t2c_multihop_holdout2.jsonl` | 12 | viết trước khi sửa, lần chạy đầu **91,7%**; đã sửa 1 lỗi sau đó | 100% |
| `t2c_gold.jsonl` / `t2c_holdout.jsonl` | 38 / 16 | các câu 1–2 bước cũ | 100% / 100% |

Các bộ đã dùng để sửa lỗi không còn là phép đo "chưa thấy"; con số đáng tin nhất là lần chạy đầu của holdout2 (91,7%).
Cột EA đo lại ngày 08/12 trên bản cuối `export/` (đã phủ lớp LLM), sau khi truy vấn "đường đi ngắn nhất" được sắp theo độ dài
(trước đó thứ tự dòng trả về phụ thuộc Neo4j, R04 lệch khi nạp lại).

### 4. Cập nhật Tăng trưởng (Incremental Upsert)
```bash
python3 src/kg_pipeline.py \
  --existing-export export_rule \
  --incremental-jsonl delta_updates.jsonl \
  --out-dir export_rule
python3 src/merge_llm_overlay.py          # phủ lại lớp LLM -> export/
```
