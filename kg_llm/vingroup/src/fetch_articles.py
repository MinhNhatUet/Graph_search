"""Download the Wikipedia articles about the Vingroup cluster (vi first, en when vi has no article) into data/vingroup_wikidata_articles.json.
Same record format as the FPT run: {profile_key, title, wikidata_id, wikipedia_url, language, context, char_len, text}.
  python fetch_articles.py
Articles are kept whole (no length cap; the LLM reads them in 2000-character chunks, so cost grows with the text: ~7 calls per 12k characters)."""
import json, re, time, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
# profile_key -> [(language, title), ...] tried in order
ARTICLES = {                      # Wikipedia has no stand-alone article for Vinmec, Vincom Retail, Vinpearl, Vinschool, VinWonders, WinCommerce (vi and en): they appear only inside these
    "vingroup": [("vi", "Tập đoàn Vingroup")],
    "vingroup_en": [("en", "Vingroup")],
    "vinfast": [("vi", "VinFast")],
    "vinhomes": [("vi", "Vinhomes")],
    "vinhomes_times_city": [("vi", "Vinhomes Times City")],
    "vinhomes_ocean_park": [("vi", "Vinhomes Ocean Park")],
    "landmark_81": [("vi", "Landmark 81")],
    "vincom_dong_khoi": [("en", "Vincom Center Đồng Khởi")],
    "vinuni": [("vi", "Trường Đại học VinUni")],
    "pham_nhat_vuong": [("vi", "Phạm Nhật Vượng")],
}
TRAIL = re.compile(r"\n+(?:Xem thêm|Tham khảo|Nguồn trích dẫn|Liên kết ngoài|Chú thích|See also|References|External links|Notes|Further reading)\s*\n.*", re.S)
H = {"User-Agent": "kg-poc/0.1 (research prototype)"}


def api(host: str, **q) -> dict:
    url = f"https://{host}/w/api.php?" + urllib.parse.urlencode({"format": "json", "redirects": 1, **q})
    for wait in (5, 15, 40, 90):
        try:
            time.sleep(2.0)
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=40))
        except Exception as e:                                             # 429 / network: back off and retry
            print("  retry", wait, e)
            time.sleep(wait)
    raise SystemExit(f"giving up on {url}")


def clean(text: str) -> str:
    m = TRAIL.search(text)
    if m and m.start() >= len(text) * 0.4:
        text = text[: m.start()]
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"^=+\s*(.*?)\s*=+$", r"\1", text, flags=re.M)).strip()
    return text


def approved_articles(decisions: Path) -> dict:
    """data/wiki_candidates.json rows the human marked y in the review UI -> {profile_key: [(lang, title)]}"""
    dec = json.loads(decisions.read_text(encoding="utf-8")) if decisions.exists() else {}
    cands = json.loads((HERE / "data" / "wiki_candidates.json").read_text(encoding="utf-8"))
    return {c["key"]: [(c["lang"], c["title"])] for c in cands if dec.get(c["id"], {}).get("decision") == "y"}


def main(extra: dict | None = None, refresh: bool = False) -> None:
    """Fetch ARTICLES + `extra`; whatever is already in the output file is kept and not downloaded again (keyed by profile_key)."""
    f = HERE / "data" / "vingroup_wikidata_articles.json"
    out = json.loads(f.read_text(encoding="utf-8")) if f.exists() and not refresh else []
    have = {x["profile_key"] for x in out}
    used = {x["title"] for x in out}
    for key, options in {k: v for k, v in {**ARTICLES, **(extra or {})}.items() if k not in have}.items():
        for lang, title in options:
            d = api(f"{lang}.wikipedia.org", action="query", prop="extracts|pageprops", explaintext=1, ppprop="wikibase_item", titles=title)
            page = next(iter(d["query"]["pages"].values()))
            body = clean(page.get("extract", "") or "")
            if page.get("title") in used:                                   # a redirect to an article we already have
                print(f"{key}: {lang}:{title} redirects to {page['title']} (already taken)"); continue
            if "missing" in page or len(body) < 800:
                print(f"{key}: {lang}:{title} missing or too short ({len(body)})"); continue
            qid = page.get("pageprops", {}).get("wikibase_item", "")
            lab = {}
            if qid:
                ent = api("www.wikidata.org", action="wbgetentities", ids=qid, props="labels|descriptions", languages="vi|en").get("entities", {}).get(qid, {})   # labels are a nicety: no Wikidata answer = no header lines
                lab = {"en": ent.get("labels", {}).get("en", {}).get("value", ""), "desc": (ent.get("descriptions", {}).get("vi") or ent.get("descriptions", {}).get("en") or {}).get("value", "")}
            real = page["title"]; used.add(real)
            head = [f"Thực thể: {real} (Wikidata: {qid})"] + ([f"Tên tiếng Anh: {lab['en']}"] if lab.get("en") and lab["en"] != real else []) + ([f"Mô tả ngắn: {lab['desc']}"] if lab.get("desc") else [])
            text = "\n".join(head) + "\n\n" + body
            out.append({"profile_key": key, "title": real, "wikidata_id": qid, "wikipedia_url": f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(real.replace(" ", "_")),
                        "language": lang, "context": f"Thông tin từ Wikidata và Wikipedia về {real} thuộc hệ sinh thái Vingroup", "char_len": len(text), "text": text})
            print(f"{key}: {lang}:{real} {len(text)} chars, {qid}")
            break
        else:
            print(f"{key}: NO ARTICLE")
    (HERE / "data").mkdir(exist_ok=True)
    f.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(len(out), "articles,", sum(a["char_len"] for a in out), "characters")
    new = [k for k in (extra or {}) if k in {x["profile_key"] for x in out} and k not in have]
    if new:
        print(f"\n{len(new)} new article(s). Extract them (LLM) and combine:\n  printf '%s\\n' {' '.join(new)} | xargs -P 3 -I{{}} python typed_extract.py {{}} --wide\n  python combine_typed.py typedwide")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="download everything again (ignore the records already in the output file)")
    ap.add_argument("--approved", metavar="DECISIONS_JSON", help="also fetch the candidates marked y in this file (review/wiki_decisions.json)")
    a = ap.parse_args()
    main(approved_articles(Path(a.approved)) if a.approved else None, a.refresh)
