"""Convert kg-gen Graph JSON (fpt_wikidata_kggen_raw.json) into nodes.json / relationships.json for src/graph_ui.py."""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
DATA_DIR = HERE / "data"
OUT_DIR = HERE / "output"
UI_DATA_DIR = OUT_DIR / "kggen_ui_data"

ORG_PAT = re.compile(
    r"\b(FPT|Công ty|Tập đoàn|Trường|Đại học|Học viện|Ngân hàng|Bộ|Sở|UBND|Bệnh viện|Sendo|"
    r"Nhà thuốc|Tổ chức|Viện|Trung tâm|Tòa án|Kênh|Đài|Liên doanh|Quỹ|Hội|Cục|Chi nhánh)\b",
    re.I,
)
LOC_PAT = re.compile(
    r"\b(Việt Nam|Hà Nội|TP\.?\s*HCM|Hồ Chí Minh|Đà Nẵng|Cần Thơ|Hải Phòng|Nhật Bản|Mỹ|Hoa Kỳ|"
    r"Singapore|Châu Âu|Đông Nam Á|Thế giới|Phường|Quận|Huyện|Tỉnh|Thành phố|Quốc gia|Khu công nghệ)\b",
    re.I,
)
EVENT_PAT = re.compile(r"\b(Giải|Hội nghị|Sự kiện|Kỷ niệm|Thành lập|Niêm yết|Thanh tra|Khởi công|Ra mắt)\b", re.I)
TIME_PAT = re.compile(r"^(\d{1,2}\s+tháng\s+\d{1,2}\s+năm\s+\d{4}|năm\s+\d{4}|\d{4}|Cuối năm|\d{1,2}/\d{1,2}/\d{4})$", re.I)


def infer_label(name: str, out_deg: int, in_deg: int) -> str:
    if name in {"FPT", "Tập đoàn FPT", "FPT Corporation"}:
        return "Brand"
    if ORG_PAT.search(name):
        return "Organization"
    if LOC_PAT.search(name):
        return "Location"
    if EVENT_PAT.search(name):
        return "Event"
    if TIME_PAT.match(name.strip()):
        return "Event"
    if out_deg > 0 and in_deg == 0:
        return "Organization"
    return "Product"


def main() -> None:
    raw_path = OUT_DIR / "fpt_wikidata_kggen_raw.json"
    raw = json.loads(raw_path.read_text(encoding="utf-8"))

    # Load Wikidata profile metadata to enrich matching entity nodes
    wd_by_name: dict[str, dict] = {}
    wd_path = DATA_DIR / "fpt_wikidata_texts.json"
    if wd_path.exists():
        wd_data = json.loads(wd_path.read_text(encoding="utf-8"))
        for prof in wd_data.get("wikidata_profiles", {}).values():
            for key in (prof.get("label_vi"), prof.get("label_en")):
                if key:
                    wd_by_name[key.casefold()] = prof

    entities: set[str] = set(raw.get("entities", []))
    out_deg: dict[str, int] = {}
    in_deg: dict[str, int] = {}
    relations = raw.get("relations", [])
    for s, _, o in relations:
        entities.add(s)
        entities.add(o)
        out_deg[s] = out_deg.get(s, 0) + 1
        in_deg[o] = in_deg.get(o, 0) + 1

    sorted_entities = sorted(entities, key=lambda x: x.casefold())
    id_map = {name: f"kggen:{idx}" for idx, name in enumerate(sorted_entities, 1)}

    nodes = []
    for name in sorted_entities:
        label = infer_label(name, out_deg.get(name, 0), in_deg.get(name, 0))
        props: dict = {
            "name": name,
            "source_ids": ["kg-gen"],
            "out_degree": out_deg.get(name, 0),
            "in_degree": in_deg.get(name, 0),
        }
        prof = wd_by_name.get(name.casefold())
        if prof:
            if prof.get("wikidata_id"):
                props["wikidata_id"] = prof["wikidata_id"]
            if prof.get("wikidata_url"):
                props["wikidata_url"] = prof["wikidata_url"]
            if prof.get("wikipedia_url"):
                props["wikipedia_url"] = prof["wikipedia_url"]
            if prof.get("description"):
                props["wikidata_description"] = prof["description"]

        nodes.append(
            {
                "id": id_map[name],
                "labels": [label],
                "properties": props,
            }
        )

    relationships = []
    seen_rels: set[tuple[str, str, str]] = set()
    for s, p, o in relations:
        key = (id_map[s], p, id_map[o])
        if key in seen_rels:
            continue
        seen_rels.add(key)
        relationships.append(
            {
                "start": id_map[s],
                "type": p,
                "end": id_map[o],
                "properties": {
                    "source": "kg-gen (gpt-6-luna)",
                    "confidence": 1.0,
                    "status": "extracted",
                    "evidence": f"{s} -> {p} -> {o}",
                },
            }
        )

    UI_DATA_DIR.mkdir(parents=True, exist_ok=True)
    (UI_DATA_DIR / "nodes.json").write_text(
        json.dumps(nodes, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (UI_DATA_DIR / "relationships.json").write_text(
        json.dumps(relationships, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Exported {len(nodes)} nodes and {len(relationships)} relationships to {UI_DATA_DIR}")


if __name__ == "__main__":
    main()
