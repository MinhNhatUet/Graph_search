# fpt — Cụm Graph FPT (nguyên bản từ `export_ner/`)

Thư mục này chứa cụm Knowledge Graph của **FPT** trích xuất nguyên bản từ [export_ner/](../export_ner) (chưa gộp các entity bị lọt và không tạo thêm cạnh hay sub-brand mới) để dùng làm đầu vào kiểm thử trên `kg-gen` và UI đồ thị.

## Cấu trúc thư mục

- `src/`: Mã nguồn trích xuất, lọc, khử trùng lặp và liên kết Wikidata:
  - [src/build_fpt_cluster.py](src/build_fpt_cluster.py): Trích xuất cụm FPT nguyên bản và xuất dữ liệu sang chuẩn `export` lẫn `kg_gen.models.Graph`.
  - [src/link_wikidata.py](src/link_wikidata.py): Liên kết các node thuộc hệ sinh thái FPT sang **Wikidata** & **Wikipedia**, gắn trực tiếp vào thuộc tính của `nodes.json` và xuất thêm `fpt_wikidata_texts.json` + `fpt_wikidata_corpus.txt`.
  - [src/run_kg_gen_on_fpt.py](src/run_kg_gen_on_fpt.py): Script chạy thử `kg-gen` trên cụm graph FPT.
- `config/`: Cấu hình luật và quan hệ (`predicate_map.json`, `relation_spec.json`).
- `tests/`: Bộ kiểm thử đơn vị (`python -m unittest discover -s tests -v`).
- [data/](data):
  - [nodes.json](data/nodes.json) & [relationships.json](data/relationships.json) (cũng như `fpt_nodes.json` / `fpt_relationships.json`): Subgraph nguyên bản theo schema `export_ner` (**7,348 nodes**, **14,637 relationships**).
  - [fpt_kggen_graph.json](data/fpt_kggen_graph.json): Graph đầy đủ theo schema `kg_gen.models.Graph` (**7,026 entities**, **14,637 relations**).
  - [fpt_kggen_core_graph.json](data/fpt_kggen_core_graph.json): Bản rút gọn tối ưu cho visualize (**274 entities**, **344 relations**).
  - [fpt_unlinked_report.json](data/fpt_unlinked_report.json): Danh sách **100 entity** có chữ `FPT` trong `export_ner` chưa có cạnh `belong_to`.
- [output/fpt_cluster_viz.html](output/fpt_cluster_viz.html): Bản đồ thị tương tác tạo bởi `kg-gen`.

## Thống kê cụm FPT nguyên bản

- **6 Brand FPT gốc**:
  - `FPT Long Châu`: `2,450`
  - `FPT`: `47`
  - `FPT Software`: `19`
  - `FPT Telecom`: `14`
  - `FPT Play`: `6`
  - `FPT Shop`: `3`
- **Tổng `Organization` đã nối `belong_to`**: `2,539`
- **Entity có chữ `FPT` chưa nối `belong_to`** (giữ nguyên không gộp): `100` (`98 Organization` + `2 Event`)

## Cách chạy

```bash
# 1. Trích xuất lại dữ liệu cụm FPT nguyên bản (từ thư mục kg_llm/fpt/)
python src/build_fpt_cluster.py

# 2. Chạy kiểm thử đơn vị
python -m unittest discover -s tests -v

# 3. Sinh visualization HTML độc lập bằng kg-gen (không cần API key)
python src/run_kg_gen_on_fpt.py --mode viz
```
