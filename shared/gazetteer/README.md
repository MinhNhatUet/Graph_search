# Gazetteer – nơi đặt dữ liệu của bạn

Pipeline (`src/extract_relations.py`) tự đọc các file dưới đây. File CSV dùng UTF-8, nhiều giá trị trong một ô ngăn bằng `|`.

## `vn_admin/` (danh mục hành chính, đã có)
Đơn vị trước và sau sáp nhập 2025 cùng mô tả sáp nhập, lấy từ `thanglequoc/vietnamese-provinces-database`; xem `vn_admin/SOURCE.md`. Đây là nguồn chuẩn cho tỉnh, quận/huyện, phường/xã. Đơn vị chỉ thấy trong dataset mà không có ở đây mang thuộc tính `verified=false`.

## `locations.csv` — tùy chọn, bổ sung hoặc thêm alias ngoài danh mục trên
```csv
id,name,level,parent_id,aliases
p1,Hà Nội,province,,HN|TP Hà Nội
d1,Quận Cầu Giấy,district,p1,
w1,Phường Yên Hòa,ward,d1,Phường Yên Hoà
w2,Phường An Phú,ward,p9,
```
- `level`: `province` | `district` | `ward`. Sau sáp nhập 2025 phường/xã có thể trỏ thẳng vào tỉnh (`w2`).
- Nếu xoá `vn_admin/` và không có file này, quận/huyện và phường/xã được học từ chính dataset (xem `export_ner/gazetteer_learned/locations.csv`).

## `streets.csv` (đường → quận) — tùy chọn
```csv
street,district,province
Nguyễn Khang,Quận Cầu Giấy,Hà Nội
```
Nếu có, tên đường được đưa vào từ điển đường. Graph **không** nối đường lên địa giới; cột quận chỉ được dùng khi chạy với `--infer-from-street` (mặc định tắt).

## `brands.csv` (thương hiệu → tập đoàn / công ty mẹ) — đang là **seed tạm, chưa xác minh**
Thay bằng dữ liệu của bạn.

| Cột | Ý nghĩa |
|---|---|
| `name` | Tên chuẩn của brand/công ty con |
| `parent` | Brand/tập đoàn cấp trên (tạo cạnh `sub_category`), để trống nếu là gốc |
| `aliases` | Tên **đặc trưng**, khớp ở bất kỳ đâu trong phần tên chính |
| `weak_aliases` | Tên **dễ nhầm** (vd. `long châu`), chỉ khớp ở đầu tên (sau từ loại hình) |
| `weak_category` | Chuỗi phải có trong `attrs.path` thì weak alias mới được chấp nhận |
| `source` | `seed` → cạnh `sub_category` mang `status=candidate`; giá trị khác → `accepted` |
