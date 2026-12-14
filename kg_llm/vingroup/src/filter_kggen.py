"""Post-filter for kg-gen output: keep only edges that are (1) evidenced in the source sentence,
(2) mapped to a closed relation set (predicate_map.json), and (3) between real entities.
Values (dates, numbers) become attributes of the subject instead of nodes. No LLM.

    python vingroup/filter_kggen.py            # reads output/per_article/*.json
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import spec_tools

HERE = Path(__file__).resolve().parents[1]
LEGAL = re.compile(r"\b(công ty|tập đoàn|cổ phần|cp|tnhh|trách nhiệm hữu hạn|tổng công ty)\b")
VALUE = re.compile(
    r"^(năm\s+|tháng\s+|ngày\s+|quý\s+)?\d[\d./\- ]*(tháng \d+( năm \d+)?)?(\s*(tỷ|triệu|nghìn|năm|tháng|ngày|usd|vnđ|đồng|%|người|nhân viên|cửa hàng|nhà thuốc)\b.*)?$"
    r"|^(năm học|tháng|quý)\s.*\d"
)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s).casefold()
    s = re.sub(r"\([^)]*\)", " ", s)          # '(FPT Retail)' is an alias, not part of the name
    s = LEGAL.sub(" ", s)
    return " ".join(re.sub(r"[^\w\s]", " ", s).split())


def sentences(text: str) -> list[str]:
    return [norm(x) for x in re.split(r"(?<=[.!?;])\s+|\n+", text) if x.strip()]


def in_sentence(sents: list[str], *keys: str) -> str | None:
    """A sentence holding every key (the evidence), else None. Keys are matched on token boundaries."""
    for s in sents:
        padded = f" {s} "
        if all(k and f" {k} " in padded for k in keys):
            return s
    return None


CLOSED = {"subsidiary_of", "owns", "invests_in", "acquired", "founded_by", "holds_position", "works_for", "partner_of",
          "organizes", "sponsors", "participates_in", "develops", "operates", "produces", "located_in", "part_of"}


def official_places(d: Path) -> set[str]:
    out: set[str] = set()
    f = d / "post2025.json"
    if f.exists():
        out |= {norm(p["Name"]) for p in json.loads(f.read_text(encoding="utf-8"))}
    return out


ORG_ANY = re.compile(r"\b(cong ty|tap doan|ngan hang|hiep hoi|tong cong ty|hoi dong|co phan|tnhh|jsc|corp|inc|ltd|group|university|bank|fund|capital|holdings?|trung tam)\b|\.vn$|\.com$")
ORG_START = re.compile(r"^(fpt|vcci|vingroup|vinfast|vinhomes|vincom|vinmec|vinpearl|vinschool|vinuni|vinwonders|vinai|vines|vinbigdata|vinid|vinsmart|vinbus|vinhms|vinmart|vinplus|vincommerce|winmart|wincommerce)\b")
ORG_START_ACC = re.compile(r"^(trường|đại học|học viện|viện|quỹ|sở|bộ|ủy ban)\b")   # accent-sensitive: "Trường" (school) vs "Trương" (surname)
EVENT_CUES = re.compile(r"\b(giai (bong da|dau|vo dich|thuong|chay)|hoi nghi|hoi thao|giai thuong|cuoc thi|le hoi|summit|techday|festival|awards?)\b")
PERSON = re.compile(r"^[a-z]+( [a-z]+){1,3}$")


def fold(s: str) -> str:
    return unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D")).encode("ascii", "ignore").decode().lower()


def infer_type(name: str, key: str, places: set[str]) -> str:
    """General, rule-based node type (no LLM): official place list, org/event cue words, else a short capitalised name = person."""
    f = fold(key)
    if key in places:
        return "Location"
    if EVENT_CUES.search(f):
        return "Event"
    if ORG_ANY.search(f) or ORG_START.search(f) or ORG_START_ACC.search(key) or any(ch.isdigit() for ch in f):
        return "Organization"
    return "Person" if PERSON.match(f) and all(w[:1].isupper() for w in name.split()) else "Organization"


def load_map(path: Path):
    m = json.loads(path.read_text(encoding="utf-8"))
    cues = [(c, r, False) for c, r in m["relations"].items()] + [(c, a, True) for c, a in m["attributes"].items()]
    cues.sort(key=lambda x: -len(x[0]))
    return [(re.compile(c), r, is_attr) for c, r, is_attr in cues]


def map_predicate(pred: str, cues):
    p = " ".join(pred.casefold().split())
    if p in CLOSED:                              # the new prompt already answers in the closed set
        return p, False
    for rx, target, is_attr in cues:
        if rx.search(p):
            return target, is_attr
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-article", default=str(HERE / "output" / "per_article"))
    ap.add_argument("--articles", default=str(HERE / "data" / "vingroup_wikidata_articles.json"))
    ap.add_argument("--map", default=str(HERE / "config" / "predicate_map.json"))
    ap.add_argument("--out", default=str(HERE / "output" / "kggen_filtered"))
    args = ap.parse_args()

    cues = load_map(Path(args.map))
    texts = {a["profile_key"]: sentences(a["text"]) for a in json.loads(Path(args.articles).read_text(encoding="utf-8"))}
    drop, unmapped = Counter(), Counter()
    surface = defaultdict(Counter)                 # entity key -> display forms
    edges: dict[tuple, dict] = {}
    attrs: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    n_in = 0
    spec = spec_tools.load_spec()
    known_places = official_places(HERE.parents[1] / "shared" / "gazetteer" / "vn_admin")
    ambiguous: set = set()

    for f in sorted(Path(args.per_article).glob("*.json")):
        art, g = f.stem, json.loads(f.read_text(encoding="utf-8"))
        sents = texts.get(art, [])
        for s, p, o in g["relations"]:
            n_in += 1
            ks, ko = norm(s), norm(o)
            if not ks or not ko or ks == ko:
                drop["self_or_empty"] += 1
                continue
            m = map_predicate(p, cues)
            if m is None:
                drop["predicate_not_in_closed_set"] += 1
                unmapped[p] += 1
                continue
            target, is_attr = m
            o_is_value = bool(VALUE.match(o.casefold().strip()))
            if is_attr or o_is_value:
                if not is_attr:
                    drop["value_object_without_attribute_mapping"] += 1
                    continue
                ev = in_sentence(sents, ks)
                if not ev:
                    drop["no_evidence_sentence"] += 1
                    continue
                surface[ks][s] += 1
                attrs[ks][target].add(o.strip())
                continue
            if o_is_value or VALUE.match(s.casefold().strip()):
                drop["value_as_entity"] += 1
                continue
            if len(s.split()) > 10 or len(o.split()) > 10:
                drop["clause_as_entity"] += 1
                continue
            ev = in_sentence(sents, ks, ko)
            if not ev:
                drop["no_evidence_sentence"] += 1
                continue
            rel, _, extra = target.partition(":")
            if extra == "reverse":
                ks, ko, s, o = ko, ks, o, s
            if rel in spec["by_name"] and not spec["by_name"][rel].get("extract", True) and rel != "located_in":
                drop["relation_not_extractable"] += 1
                continue
            if rel in spec["by_name"]:                  # direction/type check from relation_spec.json (type signature decides direction)
                types = {ks: infer_type(s, ks, known_places), ko: infer_type(o, ko, known_places)}
                n = spec_tools.normalize(spec, rel, ks, ko, types)
                if not n["ok"]:
                    drop[n["why"].split(":")[0] + ":" + n["why"].split(":", 1)[-1] if ":" in n["why"] else n["why"]] += 1
                    continue
                if n["fixed"] and n["s"] != ks:
                    s, o = o, s
                    drop["direction_fixed_by_type_signature"] += 1   # counted for the report, the edge is kept
                ks, ko, rel = n["s"], n["o"], n["rel"]
                if n["ambiguous"]:
                    ambiguous.add((ks, rel, ko))
            surface[ks][s] += 1
            surface[ko][o] += 1
            e = edges.setdefault((ks, rel, ko), {"articles": set(), "evidence": ev, "predicates": set(), "title": extra if rel == "holds_position" else None})
            e["articles"].add(art)
            e["predicates"].add(p)

    # Whole cycles of an acyclic relation are contradictory: remove them.
    for rname, rr in spec["by_name"].items():
        if "acyclic" in rr.get("constraints", []):
            for e in spec_tools.find_cycles(set(edges), rname):
                drop["cycle"] += 1
                edges.pop(e, None)
    # A place is not an organisation, product or owner: only located_in/part_of may touch it. Places are learned from the
    # data itself (objects of a 'where' predicate) plus the official province list.
    places = {k for (a, r, k) in edges if r == "located_in"} | official_places(HERE.parents[1] / "shared" / "gazetteer" / "vn_admin")
    for key in list(edges):
        if key[1] not in ("located_in", "part_of") and (key[0] in places or key[2] in places):
            drop["place_used_as_organisation_or_product"] += 1
            del edges[key]
    # Contradictory direction (A owns B and B owns A): keep neither; reliability over volume.
    for key in list(edges):
        a, r, b = key
        if r in ("subsidiary_of", "owns", "invests_in", "acquired") and (b, r, a) in edges:
            drop["contradictory_direction"] += 1
            edges.pop(key, None)
    # Importance: keep what is within 2 hops of the subject each article is about; places are leaves, never bridges
    # (otherwise 'Hà Nội' would tie every unrelated entity to the seeds).
    articles = json.loads(Path(args.articles).read_text(encoding="utf-8"))
    seeds = {norm(a["title"]) for a in articles}
    adj = defaultdict(set)
    for (a, r, b) in edges:
        if r != "located_in":
            adj[a].add(b)
            adj[b].add(a)
    reach, frontier = set(seeds), set(seeds)
    for _ in range(2):
        frontier = {y for x in frontier for y in adj[x]} - reach
        reach |= frontier
    for key in list(edges):
        if key[0] not in reach and key[2] not in reach:
            drop["off_topic_not_within_2_hops_of_article_subject"] += 1
            del edges[key]
        elif key[1] == "located_in" and key[0] not in reach:
            drop["off_topic_not_within_2_hops_of_article_subject"] += 1
            del edges[key]

    name = {k: c.most_common(1)[0][0] for k, c in surface.items()}
    deg = Counter()
    for (a, _, b) in edges:
        deg[a] += 1
        deg[b] += 1
    nodes = [
        {"id": k, "name": name[k], "aliases": sorted(set(surface[k]) - {name[k]}), "attrs": {a: sorted(v) for a, v in attrs.get(k, {}).items()}}
        for k in name
        if deg[k] or attrs.get(k)
    ]
    rels = [
        {"start": a, "type": r, "end": b, "properties": {
            "source": "kg-gen", "status": "candidate" if ((a, r, b) in ambiguous or spec_tools.clean_attrs(spec, r, {k: v for k, v in (("title", e["title"]),) if v})[1]) else "accepted",
            "confidence": round(min(0.9, 0.6 + 0.15 * (len(e["articles"]) - 1)), 2),   # more articles agreeing -> more trust
            "evidence": e["evidence"][:300], "raw_predicates": sorted(e["predicates"]), "articles": sorted(e["articles"]),
            **({"title": e["title"]} if e["title"] else {}),
        }}
        for (a, r, b), e in edges.items()
    ]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "nodes.json").write_text(json.dumps(nodes, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "relationships.json").write_text(json.dumps(rels, ensure_ascii=False, indent=1), encoding="utf-8")
    report = {
        "relations_in": n_in, "edges_out": len(rels), "nodes_out": len(nodes),
        "edges_by_type": Counter(r["type"] for r in rels), "dropped": drop,
        "top_unmapped_predicates": unmapped.most_common(40),
    }
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
