"""Rule-based cleaning of branch records before enrichment (0 LLM calls).

clean(record, base) takes the classifier's (label, subtype) and returns either
("DROP", reason) or (label, subtype, flags). Every rule is a named reason so the
cleaning report can be audited rule by rule.
"""
import re

from ner_gazetteer import gkey, key, strip_paren

# Names that are real, addressable things even in concept-heavy tiers (T2/T3).
NAMED_THING = re.compile(
    r"(?i)^(công ty|tập đoàn|tổng công ty|htx|hợp tác xã|ngân hàng|quỹ|viện|trung tâm|ban quản lý|liên minh|hiệp hội|"
    r"nhà máy|cảng|mỏ|(khu )?chợ|kcn|khu (công nghiệp|kinh tế|chế xuất)|cửa khẩu|trang trại|bảo tàng)\b"
)
CRAFT_VILLAGE = re.compile(r"(?i)^(làng|cụm (công nghiệp )?làng nghề|vùng nghề|phố nghề)\s+\S")
TOURIST_NAME = re.compile(
    r"(?i)^((khu|điểm|buôn|bản) (du lịch|bảo tồn|di tích)|khu sinh thái|du lịch (sinh thái|cộng đồng)|vườn quốc gia|"
    r"khu bảo tồn|thắng cảnh|danh thắng|quần thể|di sản|suối (khoáng )?(nước )?nóng|suối khoáng)\b"
)
TOURIST_LEAF = re.compile(r"điểm du lịch được công nhận|Du lịch sinh thái & du lịch cộng đồng|wellness")
# Specialty products named after a place: "Muối Cà Ná", "Rượu Kim Sơn", "Gốm Chu Đậu", "Chỉ dẫn địa lý vải thiều Lục Ngạn".
SPECIALTY_PRODUCT = re.compile(
    r"^(?:(?:Muối|Rượu|Gốm(?: sứ)?|Nước mắm|Mắm|Lụa|Chè|Giấy dó)\s+(?:\w+\s+){0,2}[A-ZÀ-ỸĐ]|Chỉ dẫn địa lý\s|(?:Nhãn|Thương) hiệu\s)"
    r"|\((?:chỉ dẫn địa lý|đặc sản)"
)
VILLAGE = re.compile(r"^(Buôn|Bản)\s+(?:[a-zà-ỹđ]+\s+){0,3}[A-ZÀ-ỸĐ]")
LODGING_LEAF = re.compile(r"(?i)khách sạn|hotel|homestay|hostel|nhà nghỉ|lưu trú")
POWER_PLANT = re.compile(r"(?i)^(nhà máy )?(thủy điện|nhiệt điện)\s+\S")
# Parts of a plant or venue, not entities: "Tua-bin Francis thủy điện Hàm Thuận", "Đập tràn xả lũ thủy điện Bản Vẽ".
# Only inside a power plant name: "Hầm Rượu Vang Đà Lạt" and "Kệ Cafe Lạng Sơn" are real shops.
COMPONENT = re.compile(
    r"(?i)^(tua-?bin|tuabin)\b|^(tổ máy|cửa (nhận|lấy) nước|đập tràn|gian máy|hầm|phòng điều khiển)\b.*(thủy|nhiệt) điện"
)
# Captions/scenes rather than things: "Mặt tiền Rex Hotel ban đêm", "Flycam chợ nổi Cái Răng".
SCENE_START = re.compile(
    r"(?i)^(mặt tiền|sảnh|khuôn viên|lối vào|bình minh|hoàng hôn|flycam|cảnh|toàn cảnh|cận cảnh|khám phá|bối cảnh|"
    r"bến|rạch|vùng|vườn|đồi|rừng|cánh đồng|đồng lúa|bộ tem|tem|nghề|đồn điền)\b"
)
SCENE_ANY = re.compile(r"(?i)(buổi (sáng|sớm|chiều|tối)|sương mờ|sáng sớm|ban đêm|mùa (vàng|khô|mưa|lúa)|từ trên cao|nổi tiếng|tổ chức \d+)")
# Taxonomy leaves that hold species, varieties, stamps or farming activities — never named organizations.
CONCEPT_LEAF = re.compile(
    r"cảnh & hoạt động|^Tem |^Cây |Cá cảnh|^Giống |nuôi|^Nuôi |^Thu hoạch|^Thu hái|^Khai thác (nhựa|hải sản|gỗ)|"
    r"thương phẩm|Thủy cầm|Giáp xác|Nhuyễn thể|Lưỡng cư|Cua - ghẹ|^Cá nước|^Vùng nông sản"
)
# Named growing areas: "Vùng mít Gia Lai", "Vùng nguyên liệu luồng Thanh Hóa" (the place must be in the name).
PRODUCTION_AREA = re.compile(r"(?i)^vùng\s+(?:(?:trồng|nguyên liệu|chuyên canh|sản xuất|nuôi)\s+)?\S")
HONOR_LEAF = re.compile(r"(?i)\banh hùng\b")
NTM_LEAF = re.compile(r"(?i)đạt chuẩn nông thôn mới(?:\s+(nâng cao|kiểu mẫu|cơ bản))?")
CERT_CODE = re.compile(r"(?i)^(mã (số )?vùng|globalgap|vietgap)\b")
ADMIN_UNIT = re.compile(r"(?i)^(xã|phường|thị trấn|huyện|quận|thị xã|tỉnh|thành phố)\s+\S")
ADMIN_PREFIX = re.compile(r"(?i)^(thị trấn|thị xã|thành phố|xã|phường|huyện|quận|tỉnh)\s+")
ORG_PREFIX = re.compile(r"(?i)^(công ty|tập đoàn|tổng công ty|ngân hàng|htx|hợp tác xã)\b")
# Shop-like tokens that betray a mis-tiered "Person" record (e.g. "BRG Mart Vạn Hồ").
NOT_A_PERSON = re.compile(r"(?i)\b(mart|shop|store|coffee|cafe|bank|group|plaza|mall)\b")
NOT_AN_EVENT = re.compile(r"(?i)^giải\s+khát\b")
# A name made only of these is a dish/shop type, not a proper name. Multi-word terms are matched as phrases
# so their parts ("bình", "hải", "tâm") still count as proper names elsewhere.
GENERIC_PHRASES = ("giải khát", "trái cây", "ven đường", "vỉa hè", "bình dân", "hải sản", "ăn vặt", "sinh tố", "nước mía", "cửa hàng", "cà phê", "trà sữa", "bánh mì")
GENERIC = set("quán cafe bún phở cơm gà lẩu nướng chay homestay spa tiệm kem cháo xôi mì và the".split())
RELIGIOUS_HERITAGE = re.compile(r"(?i)^(chùa|đền|đình|miếu|nhà thờ|thánh thất|thánh địa|thiền viện|tòa thánh|di tích|lăng)\s")


def _concept_tier(core: str, leaf: str, sub: str, name: str):
    """T2/T3 records the classifier left as generic Organization/FnB/Lodging. Returns (label, sub) or a drop reason."""
    if CRAFT_VILLAGE.match(core):
        return "Facility", "CraftVillage"
    if RELIGIOUS_HERITAGE.match(core):
        return "misbranch_to_G_heritage_site"
    if SCENE_ANY.search(core):
        return "scene_caption"
    if TOURIST_LEAF.search(leaf) or TOURIST_NAME.match(core):
        return "Facility", "TouristSite"
    if POWER_PLANT.match(core):
        return "Facility", "PowerPlant"
    if re.match(r"(?i)^gốm sứ\s", core):  # "Gốm sứ Minh Long/Cường Phát" are companies; "Gốm X" is the place-named ware
        return "Organization", "Company"
    if SPECIALTY_PRODUCT.search(name):
        return "Product", "SpecialtyProduct"
    if VILLAGE.match(core):
        return "Facility", "Village"
    if SCENE_START.match(core):
        return "scene_caption"
    if LODGING_LEAF.search(leaf):
        return "Organization", "Lodging"
    if re.match(r"(?i)^(nông|lâm) trường\s", core):
        return "Organization", "Farm"
    if CONCEPT_LEAF.search(leaf):
        return "concept_leaf"
    if NAMED_THING.match(core):
        return "Organization", sub
    if leaf.startswith("Nhà hàng"):  # tourist places misfiled under the restaurant leaf ("Bạch Dinh", "Vịnh Vĩnh Hy")
        return "Facility", "TouristSite"
    return "concept_unrecognized"


def clean(r: dict, base, admin_names=None):
    """base: (label, subtype) from classify_record, or None when it already dropped the record."""
    if base is None:
        return "DROP", "classifier_non_entity"
    label, sub = base
    a = r.get("attrs") or {}
    tier, name = a.get("tier"), r["canonical_name"]
    core = strip_paren(name)
    leaf = (a.get("path") or "").split(" › ")[-1].strip()

    k = f" {key(core)} "
    for ph in GENERIC_PHRASES:
        k = k.replace(f" {ph} ", "  ")
    if key(core).replace(" ", "").isdigit() or set(k.split()) <= GENERIC:
        return "DROP", "generic_name"
    # A commune "đạt chuẩn NTM" is a fact about an official ward, not a new entity: the pipeline sets it on that ward.
    x = NTM_LEAF.search(leaf)
    if x and ADMIN_UNIT.match(core):
        return "Location", "NTMCommune", {"ntm_level": x.group(1) or "đạt chuẩn"}
    if ADMIN_UNIT.match(core) and HONOR_LEAF.search(leaf):   # 'Xã Trừ Văn Thố (Bàu Bàng, Bình Dương) Anh hùng'
        return "Location", "HonoredUnit", {"honor": re.sub(r"\s*\(.*", "", leaf)}   # value comes from the taxonomy leaf, not a fixed list
    # Drop only a name that IS an official unit ('Thành phố Hà Nội'), not a shop that starts with one ('Phường Cà Phê Phú Nhuận').
    if ADMIN_UNIT.match(core) and label == "Organization" and (admin_names is None or gkey(ADMIN_PREFIX.sub("", core)) in admin_names):
        return "DROP", "admin_unit_already_in_gazetteer"
    if COMPONENT.match(core) or (label == "Event" and core.lower().startswith("bối cảnh")):
        return "DROP", "component_or_scene"

    if CERT_CODE.match(core):
        return "DROP", "certification_or_code"
    if label == "Organization" and PRODUCTION_AREA.match(core) and not SCENE_ANY.search(core):
        return "ProductionArea", "ProductionArea", {}
    if tier in ("T2", "T3") and label == "Organization" and sub in ("Organization", "FnB", "Lodging", "School"):
        got = _concept_tier(core, leaf, sub, name)
        if isinstance(got, str):
            return "DROP", f"tier_{tier}_{got}" if got.startswith("concept") or got == "scene_caption" else got
        label, sub = got

    # Label repairs for known classifier mistakes (any tier).
    if label == "Event" and NOT_AN_EVENT.match(core):
        label, sub = "Organization", "FnB"
    elif label in ("Product", "Person", "Event") and ORG_PREFIX.match(core):
        label, sub = "Organization", "Company"
    elif label == "Person" and NOT_A_PERSON.search(core):
        label, sub = "Organization", "Organization"
    elif label == "Organization" and POWER_PLANT.match(core):
        label, sub = "Facility", "PowerPlant"
    elif label == "Organization" and re.match(r"(?i)^chợ\s", core) and "chợ" in leaf.lower():
        label, sub = "Facility", "Market"
    elif label == "Organization" and re.match(r"(?i)^(khu|điểm) du lịch\b", core):
        label, sub = "Facility", "TouristSite"
    elif label == "Organization" and sub == "FnB" and tier in ("T2", "T3") and CRAFT_VILLAGE.match(core):
        label, sub = "Facility", "CraftVillage"
    return label, sub, {}


if __name__ == "__main__":
    cases = [
        ({"canonical_name": "Giải Khát Vỉa Hè (Châu Đốc)", "attrs": {"tier": "Tlast"}}, ("Event", "Event"), "DROP"),
        ({"canonical_name": "Giải Khát Dì Liên (Tp. Huế)", "attrs": {"tier": "Tlast"}}, ("Event", "Event"), "Organization"),
        ({"canonical_name": "Chợ Đồng Xuân (chợ bán buôn, Hà Nội)", "attrs": {"tier": "T2", "path": "E › Chợ đầu mối & thương mại bán buôn"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Chợ Hải Sản Tuấn Ghẹ", "attrs": {"tier": "Tlast", "path": "E › Nhà hàng & quán ăn"}}, ("Organization", "Organization"), "Organization"),
        ({"canonical_name": "Gốm sứ Cường Phát", "attrs": {"tier": "T2", "path": "E › Gốm sứ"}}, ("Organization", "Organization"), "Organization"),
        ({"canonical_name": "Gốm Thanh Hà Hội An", "attrs": {"tier": "T2", "path": "E › Gốm sứ"}}, ("Organization", "Organization"), "Product"),
        ({"canonical_name": "Vùng mít Gia Lai", "attrs": {"tier": "T2", "path": "E › Vùng nông sản & chỉ dẫn địa lý (GI)"}}, ("Organization", "Organization"), "ProductionArea"),
        ({"canonical_name": "Xã Lê Thanh (Mỹ Đức, Hà Nội)", "attrs": {"tier": "T6", "path": "E › Xã đạt chuẩn nông thôn mới kiểu mẫu"}}, ("Organization", "Organization"), "Location"),
        ({"canonical_name": "Xã Lê Thanh (Mỹ Đức, Hà Nội)", "attrs": {"tier": "T6", "path": "E › Hành chính"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Huyện Đức Hòa (Long An) Anh hùng LLVTND", "attrs": {"tier": "T6", "path": "G › Danh hiệu › Tập thể được phong Anh hùng Lực lượng vũ trang nhân dân (đơn vị, địa phương)"}}, ("Organization", "Organization"), "Location"),
        ({"canonical_name": "Lúa xanh đẫm trước trổ đòng", "attrs": {"tier": "T3"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Đồi chè Kỳ Anh", "attrs": {"tier": "T3", "path": "E › Canh tác cây công nghiệp (cảnh & hoạt động)"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Khu du lịch quốc gia Vịnh Cam Ranh", "attrs": {"tier": "T3"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Đồi Vọng Cảnh", "attrs": {"tier": "T3", "path": "E › Du lịch › Khu du lịch quốc gia & điểm du lịch được công nhận"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Bến thuyền Tràng An buổi sớm sương mờ", "attrs": {"tier": "T3", "path": "E › Khu du lịch quốc gia & điểm du lịch được công nhận"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Muối Cà Ná", "attrs": {"tier": "T2", "path": "E › Diêm nghiệp › Sản phẩm muối biển"}}, ("Organization", "Organization"), "Product"),
        ({"canonical_name": "Muối tiêu (muối tiêu chanh)", "attrs": {"tier": "T2", "path": "E › Sản phẩm muối biển"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Hotel Continental Saigon", "attrs": {"tier": "T2", "path": "E › Khách sạn (cơ sở lưu trú xếp hạng sao)"}}, ("Organization", "Organization"), "Organization"),
        ({"canonical_name": "Mặt tiền Rex Hotel Saigon ban đêm", "attrs": {"tier": "T2", "path": "E › Khách sạn (cơ sở lưu trú)"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Cá vàng mắt lồi", "attrs": {"tier": "T3", "path": "E › Cá cảnh nước ngọt (bảy màu)"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Cây cơm nguội (sếu)", "attrs": {"tier": "T3", "path": "E › Cây bóng mát"}}, ("Organization", "FnB"), "DROP"),
        ({"canonical_name": "Làng bánh phồng Sơn Đốc", "attrs": {"tier": "T2"}}, ("Organization", "FnB"), "Facility"),
        ({"canonical_name": "Azerai La Residence Huế", "attrs": {"tier": "T2", "path": "E › Boutique hotel & khách sạn thiết kế đặc thù"}}, ("Organization", "Organization"), "Organization"),
        ({"canonical_name": "Buôn Buôr (Đắk Nông)", "attrs": {"tier": "T2", "path": "E › Làng nghề Tây Nguyên"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Nhiệt điện Thủ Đức", "attrs": {"tier": "T2", "path": "E › Nhiệt điện than & khí"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Nhãn hiệu xoài Cao Lãnh", "attrs": {"tier": "T2", "path": "E › Vùng nông sản & chỉ dẫn địa lý (GI)"}}, ("Organization", "Organization"), "Product"),
        ({"canonical_name": "Rượu táo mèo Sapa", "attrs": {"tier": "T2", "path": "E › Công ty & nhà máy rượu"}}, ("Organization", "Organization"), "Product"),
        ({"canonical_name": "Hầm Rượu Vang Đà Lạt", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "Organization"),
        ({"canonical_name": "Hầm thủy điện Đa Nhim", "attrs": {"tier": "T2", "path": "E › Thủy điện"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Cây bẹo treo hàng trên ghe", "attrs": {"tier": "T2", "path": "E › Chợ nổi miền Tây"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Bản Áng", "attrs": {"tier": "T2", "path": "E › Bản du lịch"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Buôn đan lát Kon Ktu", "attrs": {"tier": "T2", "path": "E › Đan lát"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Rong nho Khánh Hòa (đặc sản, OCOP)", "attrs": {"tier": "T2", "path": "E › Rong biển"}}, ("Organization", "Organization"), "Product"),
        ({"canonical_name": "Suối khoáng nóng Kim Bôi Hòa Bình", "attrs": {"tier": "T3", "path": "E › Du lịch chữa bệnh & wellness"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Trường sinh / Sống đời (Kalanchoe)", "attrs": {"tier": "T3", "path": "E › Cây hoa & cây cảnh"}}, ("Organization", "School"), "DROP"),
        ({"canonical_name": "Mã số vùng trồng dứa xuất khẩu", "attrs": {"tier": "T6"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Làng Restaurant - Coffee (Quận Lê Chân)", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "Organization"),
        ({"canonical_name": "Thủy điện Nậm Toóng", "attrs": {"tier": "T5"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Tua-bin Francis thủy điện Hàm Thuận", "attrs": {"tier": "T6"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Bối cảnh sự kiện Techfest Quốc gia", "attrs": {"tier": "T5"}}, ("Event", "Event"), "DROP"),
        ({"canonical_name": "Làng nghề tò he Xuân La", "attrs": {"tier": "T2"}}, ("Organization", "Organization"), "Facility"),
        ({"canonical_name": "Cơm bình dân", "attrs": {"tier": "T2"}}, ("Organization", "FnB"), "DROP"),
        ({"canonical_name": "Phở Tâm (Tp. Đồng Hới)", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "Organization"),
        ({"canonical_name": "Phở Bình (Đà Lạt)", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "Organization"),
        ({"canonical_name": "Quán Cơm Bình Dân (Tp. Quảng Ngãi)", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "DROP"),
        ({"canonical_name": "Hải Cafe", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "Organization"),
        ({"canonical_name": "Quán Ăn Vặt & Trà Sữa (Quận Ninh Kiều)", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "DROP"),
        ({"canonical_name": "Trà Sữa 298 (Quận Bình Thạnh)", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "Organization"),
        ({"canonical_name": "42 (Kon Tum)", "attrs": {"tier": "Tlast"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "GO!", "attrs": {"tier": "Tlast"}}, ("Organization", "Organization"), "Organization"),
        ({"canonical_name": "Chùa Phước Lâm", "attrs": {"tier": "T2"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Xã Tiên Hải (TP Hà Tiên, Kiên Giang)", "attrs": {"tier": "T6"}}, ("Organization", "Organization"), "DROP"),
        ({"canonical_name": "Giải Khát Phú Lai (Tp. Tây Ninh)", "attrs": {"tier": "Tlast"}}, ("Event", "Event"), "Organization"),
        ({"canonical_name": "Công ty CP Kerry Express Việt Nam", "attrs": {"tier": "Tlast"}}, ("Product", "IndustrialProduct"), "Organization"),
        ({"canonical_name": "BRG Mart Vạn Hồ (Hà Nội)", "attrs": {"tier": "T1"}}, ("Person", "Endorser"), "Organization"),
        ({"canonical_name": "Hồ Ngọc Hà (Sunsilk)", "attrs": {"tier": "T1"}}, ("Person", "Endorser"), "Person"),
        ({"canonical_name": "Highlands Coffee - Times City", "attrs": {"tier": "Tlast"}}, ("Organization", "FnB"), "Organization"),
    ]
    for rec, base, want in cases:
        got = clean(rec, base)[0]
        assert got == want, (rec["canonical_name"], got, want)
    print("entity_cleaner self-check OK")
