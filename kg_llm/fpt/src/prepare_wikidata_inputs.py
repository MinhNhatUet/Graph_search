"""Step 2: Clean and prepare per-article inputs from fpt_wikidata_texts.json for kg-gen."""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
DATA_DIR = HERE / "data"

TRAILING_SECTION_RE = re.compile(
    r"\n+(?:Xem thêm|Tham khảo|Nguồn trích dẫn|Liên kết ngoài|Chú thích|"
    r"See also|References|External links|Notes)\s*\n.*",
    re.DOTALL,
)

FACT_LABELS_VI = {
    "instance_of": "Loại hình",
    "inception": "Thành lập",
    "founded_by": "Nhà sáng lập",
    "ceo": "Tổng giám đốc",
    "headquarters": "Trụ sở chính",
    "country": "Quốc gia",
    "industry": "Ngành nghề",
    "parent_organization": "Tổ chức mẹ",
    "subsidiaries": "Công ty/đơn vị trực thuộc",
    "owned_by": "Sở hữu bởi",
    "official_website": "Website chính thức",
    "employees": "Số nhân viên",
    "ticker_symbol": "Mã chứng khoán",
    "stock_exchange": "Sàn giao dịch",
}


def clean_wiki_body(text: str) -> str:
    """Remove trailing Wikipedia reference/see-also stub sections and collapse extra blank lines."""
    if not text:
        return ""
    # Only strip if the heading appears after at least 40% of the article
    m = TRAILING_SECTION_RE.search(text)
    if m and m.start() >= len(text) * 0.4:
        text = text[: m.start()]
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def format_article_input(pkey: str, prof: dict) -> dict:
    """Combine Wikidata structured facts and cleaned Wikipedia text into one kg-gen document."""
    title = prof.get("label_vi") or prof.get("label_en") or pkey
    qid = prof.get("wikidata_id") or ""
    viwiki = prof.get("viwiki_url")
    lang = "vi" if viwiki else "en"

    header_lines = [f"Thực thể: {title} (Wikidata: {qid})"]
    if prof.get("label_en") and prof.get("label_vi") and prof["label_en"] != prof["label_vi"]:
        header_lines.append(f"Tên tiếng Anh: {prof['label_en']}")
    if prof.get("description"):
        header_lines.append(f"Mô tả ngắn: {prof['description']}")

    for fk, vals in prof.get("facts", {}).items():
        if vals:
            label = FACT_LABELS_VI.get(fk, fk)
            header_lines.append(f"{label}: {', '.join(vals)}")

    body = clean_wiki_body(prof.get("full_text") or prof.get("intro_text") or "")
    full_input = "\n".join(header_lines) + "\n\n" + body

    return {
        "profile_key": pkey,
        "title": title,
        "wikidata_id": qid,
        "wikipedia_url": prof.get("wikipedia_url"),
        "language": lang,
        "context": f"Thông tin từ Wikidata và Wikipedia về {title} thuộc hệ sinh thái Tập đoàn FPT",
        "char_len": len(full_input),
        "text": full_input,
    }


def main() -> None:
    src = DATA_DIR / "fpt_wikidata_texts.json"
    data = json.loads(src.read_text(encoding="utf-8"))
    profiles = data["wikidata_profiles"]

    articles = [format_article_input(pkey, prof) for pkey, prof in profiles.items()]
    out_path = DATA_DIR / "fpt_wikidata_articles.json"
    out_path.write_text(json.dumps(articles, ensure_ascii=False, indent=2), encoding="utf-8")

    for art in articles:
        print(f"{art['profile_key']:15s} | lang={art['language']} | chars={art['char_len']:5d} | {art['title']}")
    print(f"Total articles: {len(articles)}, total chars: {sum(a['char_len'] for a in articles)}")


if __name__ == "__main__":
    main()
