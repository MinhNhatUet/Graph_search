# Tài liệu Đặc tả Ontology Đồ thị Tri thức (Graph Ontology Document — v1.0)

> **Phiên bản:** `1.0.0` · **Tệp cấu hình máy đọc tương ứng:** `ontology/ontology.json`  
> **Phạm vi:** 3 miền nghiệp vụ trọng tâm (**People & Lifestyle**, **Economy & Production**, **Society & Events**) kết hợp lớp hạ tầng không gian hành chính Việt Nam (trước & sau sáp nhập 2025) và phân loại ngành (Taxonomy).

---

## 1. Triết lý Thiết kế & Nguyên tắc Chuẩn hóa

Bộ Ontology được thiết kế nhằm giải quyết đồng thời hai bài toán: **(1)** khai thác tối đa tín hiệu cấu trúc, địa danh, đăng ký kinh doanh (MST) và POI từ bộ dữ liệu thực tế `branch_E` (~258.074 bản ghi) mà không phụ thuộc nặng vào LLM, và **(2)** hỗ trợ truy vấn suy luận nhiều bước (**Multi-hop Query**) xuyên qua con người, tập đoàn, dự án và sự kiện xã hội.

Năm nguyên tắc cốt lõi của Ontology v1.0:

1. **Ontology đóng có kiểm soát (Closed-Schema, Open-Instance):** Tập nhãn Node (11 loại) và nhãn Relationship (30 loại thuộc 8 nhóm ngữ nghĩa) được định nghĩa chặt chẽ trong `ontology/ontology.json`. Mọi cạnh sinh ra từ Rule, Metadata, Gazetteer, NER hay LLM đều phải đi qua bộ kiểm định (`OntologyValidator`) trước khi nạp vào Graph.
2. **Không lưu cạnh nghịch đảo vật lý (Canonical Single-Direction Storage):** Mỗi mối quan hệ chỉ lưu **một chiều chuẩn (Canonical Direction)** trong Neo4j/JSON (ví dụ lưu `(Person)-[:HOLDS_POSITION]->(Organization)` thay vì lưu kép cả `:POSITION_HELD_BY`). Neo4j hỗ trợ duyệt hai chiều với chi phí $O(1)$ qua danh sách kề theo loại cạnh; quy tắc này loại bỏ 100% nguy cơ lệch trạng thái khi cập nhật và giảm 50% dung lượng cạnh. Tên quan hệ nghịch đảo (`inverse`) vẫn được định nghĩa đầy đủ trong Ontology để phục vụ tầng hiển thị và sinh câu trả lời tự nhiên.
3. **Phân biệt rạch ròi ngữ nghĩa gần nhau (Disambiguation Rules):**
   - `works_for` vs. `holds_position`: dùng `holds_position` khi biết chức danh quản trị/pháp lý cụ thể (`role` bắt buộc, ví dụ *Chủ tịch HĐQT*, *Tổng Giám đốc*, *Trưởng văn phòng luật sư*); dùng `works_for` cho quan hệ lao động/cộng tác chuyên môn chung.
   - `subsidiary_of` vs. `branch_of` vs. `brand_of`: `subsidiary_of` nối pháp nhân con → pháp nhân mẹ (`Vinhomes → Tập đoàn Vingroup`); `brand_of` nối thương hiệu → tập đoàn sở hữu (`Vinmec → Tập đoàn Vingroup`, `FPT Long Châu → Tập đoàn FPT`); `branch_of` nối cửa hàng/điểm bán (Outlet) → chuỗi thương hiệu (`Nhà thuốc FPT Long Châu Đà Nẵng → FPT Long Châu`).
   - `develops` vs. `operates` vs. `operates_in`: `develops` là chủ đầu tư/phát triển dự án (`Vinhomes → Times City`); `operates` là đơn vị quản lý vận hành (`WinCommerce → WinMart`); `operates_in` là khách thuê mặt bằng đặt tại dự án/TTTM (`WinMart Times City → Vincom Mega Mall Times City`).
   - `located_in` vs. `held_in` vs. `hosts`: `located_in` gắn thực thể tĩnh vào đơn vị hành chính (`Location`); `held_in` gắn sự kiện (`Event`) vào đơn vị hành chính; `hosts` gắn dự án/cơ sở vật chất (`Project`/`Facility`) đăng cai sự kiện (`Times City -[hosts]-> Nhạc nước Times City`).
4. **Hỗ trợ song song địa giới hành chính Việt Nam trước & sau sáp nhập 2025:** Node `Location` lưu cả đơn vị hành chính hệ 63 tỉnh (`era="pre2025"`) và hệ 34 tỉnh mới (`era="post2025"`), liên kết qua quan hệ `merged_into {partial: bool}` để không làm đứt gãy dữ liệu lịch sử mà vẫn truy vấn được theo tỉnh/phường mới. Tuyến đường (`Street`) được tách theo tỉnh và **không nối cứng** lên Quận/Phường nhằm triệt tiêu lỗi suy diễn sai do đường liên quận hoặc trùng tên.
5. **Truy vết nguồn gốc & thời gian trên mọi cạnh (First-class Provenance & Temporal Validity):** Mọi Relationship bắt buộc mang `source`, `confidence`, `status` (`accepted` | `candidate`), `evidence` và `run_id`; hỗ trợ `valid_from`, `valid_to`, `role`, `share_pct`, `source_url`.

---

## 2. Sơ đồ Tổng quan Kiến trúc Ontology

```mermaid
flowchart TD
    subgraph PEOPLE["Domain 1: People & Lifestyle"]
        P["Person<br/>(Executive, Founder, Endorser, LegalPractitioner)"]
    end

    subgraph ECONOMY["Domain 2: Economy & Production"]
        ORG["Organization<br/>(Group, Company, Hospital, School, FnB, Outlet...)"]
        BR["Brand<br/>(ChainBrand, CorporateBrand)"]
        PRJ["Project<br/>(UrbanArea, Mall, IndustrialPark)"]
        FAC["Facility<br/>(Factory, Port, Market, ExhibitionCenter)"]
        PRD["Product<br/>(IndustrialProduct, SpecialtyProduct)"]
    end

    subgraph SOCIETY["Domain 3: Society & Events"]
        EVT["Event<br/>(Festival, Exhibition, Conference, Show)"]
    end

    subgraph SHARED["Shared Structural Layers (Spatial & Taxonomy)"]
        LOC["Location<br/>(Country / Province / District / Ward)"]
        ADR["Address<br/>(Số nhà, Ngõ, Đường)"]
        STR["Street<br/>(Đường/Phố theo Tỉnh)"]
        CAT["Category<br/>(Taxonomy L1 › L2 › L3)"]
    end

    P -->|"holds_position / works_for"| ORG
    P -->|"owns / invests_in"| ORG
    ORG -->|"founded_by"| P
    P -->|"endorses"| BR
    P -->|"participates_in / organizes"| EVT

    ORG -->|"subsidiary_of / acquired / partner_of / supplies"| ORG
    ORG -->|"branch_of"| BR
    BR -->|"brand_of"| ORG
    ORG -->|"develops"| PRJ
    ORG -->|"operates_in"| PRJ
    ORG -->|"operates"| FAC
    ORG -->|"produces"| PRD
    PRJ -->|"part_of"| PRJ

    ORG -->|"organizes / sponsors"| EVT
    PRJ -->|"hosts"| EVT
    FAC -->|"hosts"| EVT
    EVT -->|"held_in"| LOC

    ORG -->|"located_in"| LOC
    PRJ -->|"located_in"| LOC
    FAC -->|"located_in"| LOC
    ORG -->|"has_address"| ADR
    ADR -->|"on_street"| STR
    ADR -->|"located_in"| LOC
    LOC -->|"part_of_region / merged_into"| LOC

    ORG -->|"in_category"| CAT
    CAT -->|"subcategory_of"| CAT
```

---

## 3. Đặc tả các Loại Node (Entity Types)

Hệ thống chuẩn hóa **11 loại Node** phân bổ trên 3 Domain nghiệp vụ và 1 tầng dùng chung:

| Node Label | Domain | Ý nghĩa & Phân loại con (`subtype`) | Thuộc tính bắt buộc | Thuộc tính mở rộng tiêu biểu | Nguồn ánh xạ chính |
|---|---|---|---|---|---|
| **`Person`** | People & Lifestyle | Cá nhân thực: `Executive`, `Founder`, `Endorser`, `LegalPractitioner`, `Researcher`, `Individual` | `id`, `name`, `domain` | `subtype`, `aliases`, `role_summary`, `description`, `source_ids` | `tier=T1` (47 endorser), văn bản mô tả (`desc_rule`), tên trưởng VP luật sư, `verified_seed` |
| **`Organization`** | Economy & Production | Pháp nhân, tập đoàn, doanh nghiệp, HTX, trường/viện, hộ KD, chi nhánh/cửa hàng (`Group`, `Company`, `Cooperative`, `Bank`, `Hospital`, `Clinic`, `School`, `PostOffice`, `LegalOffice`, `Lodging`, `FnB`...) | `id`, `name`, `domain` | `subtype`, `tax_code` (MST), `legal_form`, `operating_status`, `registered_date`, `phone`, `website`, `lat`, `lon`, `address_text`, `tier`, `source_url` | `branch_E.jsonl` + đối soát `company_data` (MST, tình trạng) + `poi_data` (tọa độ, SĐT, địa chỉ) |
| **`Brand`** | Economy & Production | Thương hiệu hoặc chuỗi cửa hàng (`ChainBrand`, `CorporateBrand`, `ProductBrand`) | `id`, `name`, `domain` | `aliases`, `description` | Từ điển `brands.csv`, `attrs.brand`, gom cụm chuỗi đa tỉnh |
| **`Project`** | Economy & Production | Khu đô thị, trung tâm thương mại, khu công nghiệp, tổ hợp (`UrbanArea`, `Mall`, `IndustrialPark`, `Complex`) | `id`, `name`, `domain` | `subtype`, `aliases`, `lat`, `lon`, `address_text`, `description` | Nhánh TTTM/KCN trong `attrs.path`, mẫu `Tenant - Project`, `verified_seed` |
| **`Facility`** | Economy & Production | Nhà máy, cảng cá/biển, chợ truyền thống, đồng muối, trạm điện, trung tâm triển lãm | `id`, `name`, `domain` | `subtype`, `lat`, `lon`, `address_text`, `description` | `dang=Địa danh/Danh thức`, ngành hạ tầng/năng lượng/chợ |
| **`Product`** | Economy & Production | Sản phẩm công nghiệp, thương mại, đặc sản (`IndustrialProduct`, `SpecialtyProduct`, `DigitalProduct`) | `id`, `name`, `domain` | `subtype`, `description`, `source_ids` | `dang=Danh phẩm` (119 SP) + trích xuất dòng sản phẩm (VinFast VF 8, Vsmart...) |
| **`Event`** | Society & Events | Lễ hội, hội chợ, triển lãm, chương trình biểu diễn/nhạc nước, hội nghị, giải thưởng (`Festival`, `Exhibition`, `Conference`, `Show`, `Competition`) | `id`, `name`, `domain` | `subtype`, `start_date`, `end_date`, `frequency`, `description` | `dang=Danh sự/Danh lễ`, nhánh MICE & Sự kiện khởi nghiệp, `verified_seed` |
| **`Location`** | Shared (Spatial) | Đơn vị hành chính 4 cấp (`country`, `province`, `district`, `ward`) | `id`, `name`, `domain`, `level` | `code`, `era` (`pre2025`/`post2025`), `province`, `verified`, `dissolved`, `open_data_portal` | Gazetteer hành chính chuẩn (`pre2025`, `mid2024`, `post2025`) + cổng dữ liệu mở tỉnh |
| **`Address`** | Shared (Spatial) | Cụm địa chỉ chi tiết gắn số nhà / ngõ / đường | `id`, `name`, `domain` | `full`, `house_number`, `alley`, `lat`, `lon` | Rule tách địa chỉ từ tên, `attrs.where`, `poi_data` & `company_data` |
| **`Street`** | Shared (Spatial) | Tên đường/phố chuẩn hóa phân tách theo từng Tỉnh/Thành | `id`, `name`, `domain`, `province` | — | Lexicon đường phố học từ dữ liệu + từ điển đường |
| **`Category`** | Shared (Taxonomy) | Cây phân loại ngành nghề 3 cấp (`L1`, `L2`, `L3`) | `id`, `name`, `domain`, `level` | — | Tách trực tiếp từ `attrs.path` (`E › L1 › L2 › L3`) |

> [!NOTE]
> **Quy tắc lọc nhiễu đầu vào (Non-Entity Filtering):** Các bản ghi mang `tier="Tskip"` (10.905 khái niệm chung như *"Nhà hàng hải sản buffet"*), `tier="T4"` (8 mẫu logo), `dang="Danh chủng"` (110 giống cây/vật nuôi), hoặc tiền tố `[AutoGenerated]` được loại bỏ khỏi tập Node thực thể và xuất riêng ra danh sách kiểm toán để giữ đồ thị sạch.

---

## 4. Danh mục Đầy đủ 30 Loại Relationship theo 8 Nhóm Ngữ nghĩa

Bảng dưới đây định nghĩa toàn bộ 30 loại quan hệ chuẩn, bao gồm nhóm ngữ nghĩa, miền nguồn (`Source`), miền đích (`Target`), chiều chuẩn, tên quan hệ nghịch đảo (`Inverse`) và các ràng buộc toàn vẹn:

### 4.1. Nhóm Social (Quan hệ Xã hội, Nghề nghiệp & Đại diện)

| Relationship | Source Entity | Target Entity | Chiều | Inverse Relationship | Thuộc tính đặc thù | Ràng buộc & Điều kiện kết nối |
|---|---|---|---|---|---|---|
| `works_for` | `Person` | `Organization` | Directed (`→`) | `employs` | `role`, `valid_from`, `valid_to` | Không tự tham chiếu; dùng khi làm việc/công tác mà không nêu chức vụ quản trị cấp cao |
| `holds_position` | `Person` | `Organization` | Directed (`→`) | `position_held_by` | **`role` (bắt buộc)**, `valid_from`, `valid_to` | Bắt buộc có `role` (VD: *Chủ tịch HĐQT*, *Giám đốc khoa học*, *Trưởng văn phòng*) |
| `endorses` | `Person` | `Brand` | Directed (`→`) | `endorsed_by` | `valid_from`, `valid_to` | Cá nhân là KOL/nghệ sĩ đại diện quảng cáo cho thương hiệu |
| `related_to` | `Person` | `Person` | Symmetric (`↔`) | `related_to` | **`role` (bắt buộc)** | Không tự nối chính mình (`no_self_loop`); lưu 1 cạnh chuẩn theo thứ tự từ điển `id` |

### 4.2. Nhóm Organizational (Cấu trúc Tập đoàn, Chuỗi & Tổ chức)

| Relationship | Source Entity | Target Entity | Chiều | Inverse Relationship | Thuộc tính đặc thù | Ràng buộc & Điều kiện kết nối |
|---|---|---|---|---|---|---|
| `subsidiary_of` | `Organization` | `Organization` | Directed (`→`) | `has_subsidiary` | `valid_from`, `valid_to` | **DAG không chu trình (`acyclic=true`)**, không tự tham chiếu; chỉ nối giữa các pháp nhân/đơn vị tổ chức |
| `branch_of` | `Organization` | `Brand` \| `Organization` | Directed (`→`) | `has_branch` | — | **Ràng buộc bậc ra `max_out_per_source = 1`** (mỗi cửa hàng/chi nhánh thuộc tối đa 1 chuỗi chính), DAG |
| `brand_of` | `Brand` | `Organization` \| `Brand` | Directed (`→`) | `owns_brand` | `valid_from`, `valid_to` | DAG không chu trình; phản ánh thương hiệu thuộc tập đoàn hoặc hệ sinh thái thương hiệu mẹ |
| `member_of` | `Person` \| `Organization` | `Organization` | Directed (`→`) | `has_member` | `valid_from`, `valid_to` | Target phải là hiệp hội, liên minh HTX hoặc tổ chức thành viên |

### 4.3. Nhóm Ownership (Sở hữu, Sáng lập, Đầu tư & M&A)

| Relationship | Source Entity | Target Entity | Chiều | Inverse Relationship | Thuộc tính đặc thù | Ràng buộc & Điều kiện kết nối |
|---|---|---|---|---|---|---|
| `owns` | `Person` \| `Organization` | `Organization` \| `Project` \| `Facility` \| `Brand` | Directed (`→`) | `owned_by` | `share_pct` `(0, 100]`, `valid_from`, `valid_to` | Nếu có `share_pct` thì phải thỏa `0 < share_pct <= 100`; không tự sở hữu chính mình |
| `founded_by` | `Organization` \| `Brand` | `Person` \| `Organization` | Directed (`→`) | `founder_of` | `valid_from` (ngày/năm sáng lập) | Chỉ sinh từ nguồn có bằng chứng văn bản (`desc_rule`), `seed_verified` hoặc `llm` đã xác thực trích dẫn |
| `invests_in` | `Person` \| `Organization` | `Organization` \| `Project` \| `Facility` | Directed (`→`) | `invested_by` | `valid_from`, `valid_to` | Phản ánh quan hệ rót vốn / chủ đầu tư tài chính |
| `acquired` | `Organization` | `Organization` \| `Brand` | Directed (`→`) | `acquired_by` | `valid_from` (thời điểm M&A) | **DAG không chu trình**; ghi nhận thương vụ mua lại/sáp nhập doanh nghiệp (VD: *Nvidia → VinBrain*) |

### 4.4. Nhóm Business (Hoạt động Kinh doanh, Đối tác & Chuỗi cung ứng)

| Relationship | Source Entity | Target Entity | Chiều | Inverse Relationship | Thuộc tính đặc thù | Ràng buộc & Điều kiện kết nối |
|---|---|---|---|---|---|---|
| `operates_in` | `Organization` | `Project` \| `Facility` | Directed (`→`) | `hosts_tenant` | `valid_from`, `valid_to` | Kết nối cửa hàng/tenant đặt bên trong TTTM, khu đô thị hoặc nhà ga/sân bay |
| `partner_of` | `Organization` | `Organization` | Symmetric (`↔`) | `partner_of` | `role`, `valid_from`, `valid_to` | Đối xứng, không tự tham chiếu; lưu canonical theo thứ tự `start_id < end_id` |
| `supplies` | `Organization` | `Organization` \| `Brand` | Directed (`→`) | `supplied_by` | `valid_from`, `valid_to` | Quan hệ cung ứng phương tiện/nguyên liệu/nền tảng B2B (VD: *VinFast → Xanh SM*) |

### 4.5. Nhóm Production (Phát triển Dự án, Vận hành & Sản xuất)

| Relationship | Source Entity | Target Entity | Chiều | Inverse Relationship | Thuộc tính đặc thù | Ràng buộc & Điều kiện kết nối |
|---|---|---|---|---|---|---|
| `develops` | `Organization` | `Project` \| `Product` | Directed (`→`) | `developed_by` | `valid_from`, `valid_to` | Chủ đầu tư phát triển khu đô thị/TTTM/KCN hoặc R&D dòng sản phẩm |
| `operates` | `Organization` | `Facility` \| `Project` \| `Brand` | Directed (`→`) | `operated_by` | `valid_from`, `valid_to` | Pháp nhân trực tiếp quản lý, vận hành cơ sở hạ tầng hoặc chuỗi (VD: *WinCommerce → WinMart*) |
| `produces` | `Organization` \| `Facility` \| `Brand` | `Product` | Directed (`→`) | `produced_by` | `valid_from`, `valid_to` | Nối đơn vị sản xuất / nhà máy / thương hiệu tới sản phẩm đầu ra |
| `part_of` | `Project` \| `Facility` | `Project` \| `Facility` | Directed (`→`) | `has_part` | — | **DAG không chu trình**; biểu diễn cấu trúc phân khu/hạng mục trong đại dự án (*Vincom Mega Mall Times City → Times City*) |

### 4.6. Nhóm Event (Tổ chức, Đăng cai, Tài trợ & Tham gia Sự kiện)

| Relationship | Source Entity | Target Entity | Chiều | Inverse Relationship | Thuộc tính đặc thù | Ràng buộc & Điều kiện kết nối |
|---|---|---|---|---|---|---|
| `organizes` | `Organization` \| `Person` | `Event` | Directed (`→`) | `organized_by` | `role`, `valid_from` | Đơn vị/cá nhân chủ trì hoặc đồng tổ chức sự kiện |
| `hosts` | `Project` \| `Facility` | `Event` | Directed (`→`) | `hosted_at` | `valid_from`, `valid_to` | Dự án KĐT / TTTM / Trung tâm triển lãm là không gian diễn ra sự kiện/hoạt động |
| `participates_in` | `Person` \| `Organization` | `Event` | Directed (`→`) | `has_participant` | `role`, `valid_from` | Cá nhân/tổ chức tham dự, biểu diễn, thuyết trình hoặc dự thi |
| `sponsors` | `Organization` \| `Brand` \| `Person` | `Event` | Directed (`→`) | `sponsored_by` | `role` (Kim cương/Vàng...), `valid_from` | Nhà tài trợ cho chương trình/giải thưởng/lễ hội |
| `held_in` | `Event` | `Location` | Directed (`→`) | `hosts_event` | `valid_from` | **Bậc ra tối đa `max_out_per_source = 1`** tới đơn vị hành chính chi tiết nhất của sự kiện |

### 4.7. Nhóm Spatial & Administrative (Không gian Địa lý & Cải cách Hành chính)

| Relationship | Source Entity | Target Entity | Chiều | Inverse Relationship | Thuộc tính đặc thù | Ràng buộc & Điều kiện kết nối |
|---|---|---|---|---|---|---|
| `located_in` | `Organization` \| `Project` \| `Facility` \| `Product` \| `Address` | `Location` | Directed (`→`) | `contains_entity` | — | **`max_out_per_source = 1`**; luôn gắn vào cấp hành chính nhỏ nhất xác định được (`ward` > `district` > `province`) |
| `part_of_region` | `Location` | `Location` | Directed (`→`) | `has_subregion` | — | **Cây phân cấp hành chính nghiêm ngặt (`acyclic=true`, `max_out=1`)** |
| `merged_into` | `Location` | `Location` | Directed (`→`) | `merged_from` | **`partial` (bool, bắt buộc)**, `valid_from` | **DAG không chu trình**; ánh xạ đơn vị hành chính `pre2025` sang `post2025` |
| `has_address` | `Organization` \| `Project` \| `Facility` | `Address` | Directed (`→`) | `address_of` | — | `max_out_per_source = 1`; nối thực thể tới node địa chỉ chuẩn hóa |
| `on_street` | `Address` \| `Organization` \| `Project` \| `Facility` | `Street` | Directed (`→`) | `has_place_on_street` | — | `max_out_per_source = 1`; chỉ tạo khi xác định được Tỉnh/Thành phố để phân tách tên đường trùng |

### 4.8. Nhóm Taxonomy (Phân loại Ngành nghề)

| Relationship | Source Entity | Target Entity | Chiều | Inverse Relationship | Thuộc tính đặc thù | Ràng buộc & Điều kiện kết nối |
|---|---|---|---|---|---|---|
| `in_category` | `Person` \| `Organization` \| `Brand` \| `Project` \| `Facility` \| `Product` \| `Event` | `Category` | Directed (`→`) | `category_of` | — | Gắn thực thể vào Category lá (hỗ trợ đa nhãn nếu thực thể gộp từ 2 path khác nhau khi Entity Resolution) |
| `subcategory_of` | `Category` | `Category` | Directed (`→`) | `has_subcategory` | — | **Cây phân cấp nghiêm ngặt (`acyclic=true`, `max_out=1`)**: `L3 → L2 → L1` |

---

## 5. Ma trận Ánh xạ Quan hệ Nội miền (Intra-domain) & Liên miền (Cross-domain)

Bảng ma trận dưới đây tổng hợp toàn bộ các đường kết nối giữa **3 Domain trọng tâm** và lớp **Shared Spatial/Taxonomy**, làm cơ sở trực tiếp cho việc lập kế hoạch truy vấn Multi-hop:

| Miền Nguồn (Source) \ Miền Đích (Target) | **1. People & Lifestyle** (`Person`) | **2. Economy & Production** (`Organization`, `Brand`, `Project`, `Facility`, `Product`) | **3. Society & Events** (`Event`) | **Shared Layers** (`Location`, `Address`, `Street`, `Category`) |
|---|---|---|---|---|
| **1. People & Lifestyle** | **Nội miền People:**<br/>• `related_to` (`Person ↔ Person`) | **Liên miền People → Economy:**<br/>• `works_for` (`Person → Org`)<br/>• `holds_position` (`Person → Org`)<br/>• `owns` (`Person → Org/Project`)<br/>• `invests_in` (`Person → Org/Project`)<br/>• `endorses` (`Person → Brand`)<br/>• `member_of` (`Person → Org`) | **Liên miền People → Society:**<br/>• `participates_in` (`Person → Event`)<br/>• `organizes` (`Person → Event`)<br/>• `sponsors` (`Person → Event`) | `in_category` (`Person → Category`) |
| **2. Economy & Production** | **Liên miền Economy → People:**<br/>• `founded_by` (`Org/Brand → Person`)<br/>*(cùng chiều ngược của `holds_position`, `works_for`, `owns`)* | **Nội miền Economy:**<br/>• `subsidiary_of`, `branch_of`, `brand_of`, `member_of`<br/>• `owns`, `founded_by`, `invests_in`, `acquired`<br/>• `operates_in`, `partner_of`, `supplies`<br/>• `develops`, `operates`, `produces`, `part_of` | **Liên miền Economy → Society:**<br/>• `organizes` (`Org → Event`)<br/>• `hosts` (`Project/Facility → Event`)<br/>• `sponsors` (`Org/Brand → Event`)<br/>• `participates_in` (`Org → Event`) | • `located_in` (`→ Location`)<br/>• `has_address` (`→ Address`)<br/>• `on_street` (`→ Street`)<br/>• `in_category` (`→ Category`) |
| **3. Society & Events** | *(Duyệt ngược qua `participates_in`, `organizes`, `sponsors`)* | *(Duyệt ngược qua `hosts`, `organizes`, `sponsors`, `participates_in`)* | *(Mở rộng tương lai: `sub_event_of` nếu phát sinh chuỗi sự kiện con)* | • `held_in` (`Event → Location`)<br/>• `in_category` (`Event → Category`) |
| **Shared Layers** | — | — | — | • `part_of_region` (`Location → Location`)<br/>• `merged_into` (`Location → Location`)<br/>• `on_street` (`Address → Street`)<br/>• `located_in` (`Address → Location`)<br/>• `subcategory_of` (`Category → Category`) |

---

## 6. Chuẩn Thuộc tính Bổ sung (Provenance, Temporal & Confidence Schema)

Mỗi cạnh trong Knowledge Graph bắt buộc tuân thủ cấu trúc thuộc tính kiểm toán sau:

| Thuộc tính | Kiểu dữ liệu | Bắt buộc | Giải thích & Quy ước giá trị |
|---|---|---|---|
| `source` | `string` (enum) | Có | Phương thức trích xuất: `taxonomy` \| `metadata` \| `rule` \| `gazetteer` \| `poi_enrichment` \| `company_registry` \| `desc_rule` \| `ner` \| `seed_verified` \| `llm` |
| `confidence` | `float` `[0.0, 1.0]` | Có | Độ tin cậy định lượng đã hiệu chỉnh: `1.0` (taxonomy/danh mục hành chính chính thức), `0.90–0.95` (ngoặc địa danh chuẩn, MST doanh nghiệp, từ điển thương hiệu, seed có URL gốc), `0.80–0.88` (rule mô tả văn bản, POI khớp cùng tỉnh, tenant-project), `0.50–0.74` (gom cụm chuỗi tự động, NER thống kê, POI khác ngữ cảnh → hạ xuống `candidate`) |
| `status` | `string` (enum) | Có | `accepted` (đạt ngưỡng chất lượng cao, dùng mặc định cho truy vấn chuẩn) hoặc `candidate` (cần con người duyệt hoặc bật cờ mở rộng khi truy vấn) |
| `evidence` | `string` | Có | Bằng chứng truy vết cụ thể: tên mẫu regex, trích đoạn văn bản gốc trong `description`, hoặc khóa đối soát MST/POI |
| `source_url` | `string` | Không | Đường dẫn URL nguồn xác thực (từ `attrs.sources`, Cổng dữ liệu mở doanh nghiệp, hoặc báo cáo thường niên trong `verified_seed`) |
| `role` | `string` | Tùy loại cạnh | Bắt buộc với `holds_position` và `related_to`; tùy chọn cho `works_for`, `participates_in`, `sponsors`, `partner_of` |
| `share_pct` | `float` | Không | Tỷ lệ sở hữu cổ phần `%` trong `(0, 100]` đối với cạnh `owns` (VD: `99.0` với VinBigData, `49.74` với VinBrain) |
| `valid_from` / `valid_to` | `string` (ISO) | Không | Hiệu lực thời gian của mối quan hệ (VD: `VinSmart` hoạt động `2018`–`2021`; `Nvidia` mua lại `VinBrain` `valid_from="2024-12"`) |
| `partial` | `boolean` | Có (`merged_into`) | `false` nếu sáp nhập nguyên trạng đơn vị hành chính cũ sang đơn vị mới; `true` nếu một phường/xã cũ bị chia tách vào nhiều phường/xã mới |
| `run_id` | `string` | Có | Mã phiên chạy pipeline (VD: `run-20261205-...`) phục vụ kiểm toán và cập nhật tăng trưởng |

---

## 7. Ví dụ Minh họa Cụ thể trên Dữ liệu Thực tế

### Ví dụ 1: Chuỗi Đa miền 4–5 Bước (People → Economy → Project → Society/Business)
```text
(Person: Phạm Nhật Vượng)
  ─[holds_position {role: "Chủ tịch HĐQT", source: "desc_rule", confidence: 0.95}]─▶ (Organization: Tập đoàn Vingroup)
  ◀─[subsidiary_of {source: "seed_verified", confidence: 0.95}]─ (Organization: Vinhomes)
  ─[develops {source: "seed_verified", confidence: 0.95}]─▶ (Project: Times City)
      ├── ─[hosts {source: "seed_verified"}]─▶ (Event: Nhạc nước Times City)
      ├── ─[hosts {source: "seed_verified"}]─▶ (Event: Hội chợ Xuân Times City)
      └── ◀─[part_of {source: "rule"}]─ (Project: Vincom Mega Mall Times City)
              └── ◀─[operates_in {source: "desc_rule"}]─ (Organization: WinMart Times City)
                      └── ─[branch_of]─▶ (Brand: WinMart) ◀─[operates]─ (Organization: WinCommerce) ─[subsidiary_of]─▶ (Organization: Masan Group)
```

### Ví dụ 2: Chuỗi Thương hiệu, Địa chỉ Chi tiết & Đối soát Sáp nhập Hành chính 2025
```text
(Organization: Cafe Cốt Dừa Cô Hạnh - 231 Nguyễn Khang (Quận Cầu Giấy, Hà Nội))
  ├── ─[has_address]─▶ (Address: 231 Nguyễn Khang {house_number: "231"})
  │       ├── ─[on_street]─▶ (Street: Nguyễn Khang {province: "Hà Nội"})
  │       └── ─[located_in]─▶ (Location: Quận Cầu Giấy {level: "district", era: "pre2025"})
  ├── ─[located_in]─▶ (Location: Quận Cầu Giấy) ─[part_of_region]─▶ (Location: Hà Nội) ─[part_of_region]─▶ (Location: Việt Nam)
  └── ─[in_category]─▶ (Category: Cà phê & quán đồ uống) ─[subcategory_of]─▶ (Category: Dịch vụ lưu trú & ăn uống)

(Organization: Bưu điện HCC Vĩnh Phúc (Thành phố Vĩnh Yên, Vĩnh Phúc))
  └── ─[located_in]─▶ (Location: Thành phố Vĩnh Yên) ─[part_of_region]─▶ (Location: Vĩnh Phúc {era: "pre2025"})
          └── ─[merged_into {partial: false, valid_from: "2025"}]─▶ (Location: Phú Thọ {era: "post2025"})
```

---

## 8. Phân tích Hạn chế của LLM khi Xác định Relationship & Cơ chế Phòng vệ

Theo yêu cầu mục 2.2, mặc dù LLM rất hữu ích khi trích xuất quan hệ ngữ nghĩa sâu từ văn bản tự do (`description`), việc áp dụng LLM trên quy mô 258.074 thực thể bộc lộ **5 hạn chế nghiêm trọng**:

| Hạn chế của LLM | Biểu hiện thực tế trên dữ liệu `branch_E` | Giải pháp Kiến trúc & Cơ chế Kiểm soát trong Hệ thống |
|---|---|---|
| **1. Ảo giác tri thức (Hallucination)** | Với 99,5% bản ghi chỉ có tên ngắn (VD: *"Công ty TNHH Du lịch Crown Travel"*), LLM dễ bịa ra tên Giám đốc, năm thành lập hoặc công ty mẹ từ trí nhớ huấn luyện sai lệch. | **Tuyệt đối không gọi LLM trên bản ghi chỉ có tên.** Module `llm_extractor.py` chỉ cho phép chạy trên bản ghi có văn bản mô tả (`len(description) >= 60`) và bắt buộc trả về **`evidence_quote` là chuỗi con nguyên văn (exact substring)** trong văn bản đầu vào; nếu không khớp nguyên văn → tự động loại bỏ. |
| **2. Quan hệ sai lệch Schema / Ngược chiều** | LLM thường sinh nhãn tự do (`is_ceo_of`, `parent_company`, `belongs`) hoặc đảo ngược chiều `subsidiary_of` (tập đoàn mẹ → công ty con). | Ép đầu ra JSON theo **Closed Enum Schema** của `ontology.json`; kiểm tra hậu kỳ bằng `OntologyValidator` (khớp `from` domain, `to` range, `required_props` và kiểm tra chu trình DAG). |
| **3. Thiếu thông tin ngữ cảnh (Context Starvation)** | Mô tả ngắn không đủ phân biệt hai thực thể trùng tên ở hai tỉnh khác nhau (VD: hai quán *"Line Coffee"* tại Quảng Ngãi và TP.HCM). | Tầng Entity Resolution & Địa giới (`POI/Company Conflict Guard`) khóa cứng Tỉnh/Thành trước khi cho phép nối cạnh; mọi cạnh LLM thiếu định danh đích rõ ràng bị hạ xuống `status="candidate"` hoặc từ chối. |
| **4. Sinh cạnh trùng lặp & Đồng nghĩa** | Cùng một ý nhưng trích xuất thành nhiều cạnh chồng chéo (`works_for` + `holds_position`, hoặc tạo cả node `"Vingroup"` lẫn `"Tập đoàn Vingroup"`). | Chuẩn hóa khóa thực thể qua từ điển Alias (`BrandDict` + Canonical Entity Map) và cơ chế Upsert cạnh theo khóa `(start_id, rel_type, end_id)` ưu tiên giữ nguồn có `confidence` cao hơn. |
| **5. Chi phí & Độ trễ xử lý (Cost & Throughput)** | Gọi LLM cho 258.074 bản ghi tốn ~150–300 triệu token, mất nhiều giờ và không tất định (non-deterministic) khi chạy lại. | Kiến trúc **Rule & Metadata First (99,5%+ khối lượng, 0 đồng chi phí, chạy toàn bộ trong ~25 giây)**; tầng LLM thiết kế dạng **Opt-in (`--enable-llm`)** có bộ đệm đĩa theo mã băm SHA-256 (`llm_cache.jsonl`) và giới hạn ngân sách (`--llm-max-records`). |
