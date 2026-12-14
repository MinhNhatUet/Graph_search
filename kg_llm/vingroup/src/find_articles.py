"""Find Wikipedia articles worth adding to the Vingroup cluster -> data/wiki_candidates.json (a human approves them in the review UI, then fetch_articles.py --approved).

  python find_articles.py [--top-search 60] [--no-links]

Where candidates come from (all by full-text rules, no LLM):
  exact / redirect  the node's name (or alias) IS the article title (vi, en; redirects followed)  -- cheap, batched 20 titles per request
  words             Wikipedia search for the most-connected nodes that had no exact hit; kept only if the title contains all the content words of the node name
  link              a page linked from an article we already have whose title starts with a Vin brand word (entities the graph may not have yet)
Dropped: disambiguation pages, articles we already hold (same title or Wikidata id), empty intros. One row per Wikidata item (vi preferred over en).
`mentions_vin` = the article intro names a Vin brand: when false the match is probably a same-name stranger, so the row sorts last and the UI flags it."""
import argparse, json, re, sys, urllib.parse
from pathlib import Path

import fetch_articles as fa
import filter_kggen as fk
from build_vingroup_cluster import WORDS
from dedup_review import STOP

HERE = Path(__file__).resolve().parents[1]
LABELS = {"Organization", "Project", "Brand", "Facility", "Event"}
RANK = {"exact": 0, "redirect": 1, "words": 2, "link": 3}
VIN = re.compile(rf"\b(?:{WORDS})\b")
LINK_START = re.compile(rf"^(?:{WORDS})\b")
EXTRACT = dict(prop="extracts|pageprops", exintro=1, explaintext=1, exchars=500, exlimit="max", ppprop="wikibase_item|disambiguation")
skipped = 0
CACHE_F = HERE / "data" / ".wiki_cache.json"                # a re-run (after a 429 storm or a crash) does not repeat finished requests
CACHE = json.loads(CACHE_F.read_text(encoding="utf-8")) if CACHE_F.exists() else {}


def words(s: str) -> set[str]:
    return set(fk.norm(s).split()) - STOP


def call(lang: str, **q) -> dict:
    global skipped
    key = json.dumps([lang, q], sort_keys=True)
    if key not in CACHE:
        try:
            CACHE[key] = fa.api(f"{lang}.wikipedia.org", action="query", **q).get("query", {})
        except SystemExit:                                   # Wikipedia keeps answering 429: skip this batch, say so at the end
            skipped += 1
            return {}
        if len(CACHE) % 10 == 0:
            CACHE_F.write_text(json.dumps(CACHE, ensure_ascii=False), encoding="utf-8")
    return CACHE[key]


def lookup(lang: str, titles: list[str]) -> dict[str, dict]:
    """requested title -> page (redirects resolved); only pages that exist and are not disambiguation."""
    out = {}
    for i in range(0, len(titles), 20):
        batch = titles[i:i + 20]
        d = call(lang, titles="|".join(batch), redirects=1, **EXTRACT)
        hop = {x["from"]: x["to"] for x in d.get("normalized", [])}
        red = {x["from"]: x["to"] for x in d.get("redirects", [])}
        pages = {p["title"]: p for p in d.get("pages", {}).values() if "missing" not in p and "invalid" not in p and "disambiguation" not in p.get("pageprops", {}) and p.get("extract")}
        for t in batch:
            f = red.get(hop.get(t, t), hop.get(t, t))
            if f in pages:
                out[t] = pages[f]
    return out


def seed_links(lang: str, title: str) -> list[str]:
    out, cont = [], {}
    for _ in range(6):
        d = fa.api(f"{lang}.wikipedia.org", action="query", titles=title, prop="links", pllimit="max", plnamespace=0, **cont)
        out += [l["title"] for p in d["query"]["pages"].values() for l in p.get("links", [])]
        if "continue" not in d:
            break
        cont = d["continue"]
    return [t for t in out if LINK_START.match(fk.fold(t))]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top-search", type=int, default=60, help="how many of the most-connected nodes without an exact hit get a Wikipedia search")
    ap.add_argument("--no-links", action="store_true")
    a = ap.parse_args()
    nodes = json.loads((HERE / "data/vingroup_nodes.json").read_text(encoding="utf-8"))
    rels = json.loads((HERE / "data/vingroup_relationships.json").read_text(encoding="utf-8"))
    deg: dict[str, int] = {}
    for r in rels:
        for k in (r["start"], r["end"]):
            deg[k] = deg.get(k, 0) + 1
    have = json.loads((HERE / "data/vingroup_wikidata_articles.json").read_text(encoding="utf-8"))
    have_titles, have_qids = {x["title"] for x in have}, {x["wikidata_id"] for x in have if x["wikidata_id"]}

    by_title: dict[str, dict] = {}                           # title variant -> {node names, degree}
    for n in nodes:
        if n["labels"][0] not in LABELS:
            continue
        nm = n["properties"]["name"]
        for t in {re.sub(r"\s*\([^)]*\)", "", nm).strip(), *n["properties"].get("aliases", [])}:
            if t:
                e = by_title.setdefault(t, {"nodes": set(), "deg": 0}); e["nodes"].add(nm); e["deg"] = max(e["deg"], deg.get(n["id"], 0))
    print(len(by_title), "title variants from", len({m for e in by_title.values() for m in e['nodes']}), "nodes", file=sys.stderr)

    hits = []                                                # (lang, requested title, page, rule, node info)
    exact_nodes = set()
    for lang in ("vi", "en"):
        for t, p in lookup(lang, list(by_title)).items():
            rule = "exact" if fk.norm(p["title"]) == fk.norm(t) else "redirect"
            hits.append((lang, t, p, rule, by_title[t])); exact_nodes |= by_title[t]["nodes"]
        print(lang, "exact lookup done,", len(hits), "hits so far", file=sys.stderr)

    todo = sorted((e["deg"], t) for t, e in by_title.items() if not (e["nodes"] & exact_nodes))[::-1][:a.top_search]
    for i, (_, t) in enumerate(todo):
        print(f"  search {i + 1}/{len(todo)} {t}", file=sys.stderr, flush=True)
        for lang in ("vi", "en"):
            for h in call(lang, list="search", srsearch=t, srlimit=3, srnamespace=0).get("search", []):
                w, tw = words(t), words(h["title"])
                if w and w <= tw:                                     # the title must contain the whole node name: the other way round matches places ("Hà Tĩnh" for "VinFast Hà Tĩnh")
                    got = lookup(lang, [h["title"]])
                    if h["title"] in got:
                        hits.append((lang, t, got[h["title"]], "words", by_title[t]))
    print("search done,", len(hits), "hits so far", file=sys.stderr)

    if not a.no_links:
        for key, opts in fa.ARTICLES.items():
            lang, title = opts[0]
            links = [t for t in seed_links(lang, title) if t not in by_title]
            for t, p in lookup(lang, links).items():
                hits.append((lang, t, p, "link", {"nodes": {f"← link trong bài “{title}”"}, "deg": 0}))
        print("links done,", len(hits), "hits", file=sys.stderr)

    CACHE_F.write_text(json.dumps(CACHE, ensure_ascii=False), encoding="utf-8")
    rows: dict[str, dict] = {}                               # one row per Wikidata item (or per title when there is none)
    for lang, t, p, rule, info in hits:
        qid = p.get("pageprops", {}).get("wikibase_item", "")
        if p["title"] in have_titles or (qid and qid in have_qids):
            continue
        k = qid or f"{lang}:{p['title']}"
        r = rows.get(k)
        if r and (r["lang"] == "vi" or lang == "en") and RANK[r["rule"]] <= RANK[rule]:      # keep the vi article, and the better rule
            r["nodes"] |= info["nodes"]; r["degree"] = max(r["degree"], info["deg"]); continue
        rows[k] = {"lang": lang, "title": p["title"], "qid": qid, "rule": rule, "nodes": set(info["nodes"]) | (r["nodes"] if r else set()), "degree": max(info["deg"], r["degree"] if r else 0),
                   "mentions_vin": bool(VIN.search(fk.fold(p["extract"]))), "extract": p["extract"].replace("\n", " ")}
    out = []
    for r in rows.values():
        slug = re.sub(r"[^a-z0-9]+", "_", fk.fold(r["title"])).strip("_")[:40]
        out.append({"id": f"{r['lang']}:{r['title']}", "key": "w_" + slug, **{k: r[k] for k in ("lang", "title", "qid", "rule", "degree", "mentions_vin", "extract")},
                    "nodes": sorted(r["nodes"])[:6], "url": f"https://{r['lang']}.wikipedia.org/wiki/" + urllib.parse.quote(r["title"].replace(" ", "_"))})
    out.sort(key=lambda r: (not r["mentions_vin"], RANK[r["rule"]], -r["degree"]))
    (HERE / "data/wiki_candidates.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    from collections import Counter
    print(f"{len(out)} candidate articles -> data/wiki_candidates.json | by rule {dict(Counter(r['rule'] for r in out))} | mention a Vin brand: {sum(r['mentions_vin'] for r in out)} | skipped batches (429): {skipped}")


if __name__ == "__main__":
    main()
