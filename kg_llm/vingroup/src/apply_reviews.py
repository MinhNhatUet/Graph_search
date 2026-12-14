"""Apply the human edge decisions (output/review_decisions.json) to a merged graph: edges a human marked n (and never y) are removed,
new nodes left without edges are dropped.   python apply_reviews.py --graph output/vingroup_expanded_wide2_merged --out output/vingroup_reviewed"""
import argparse, json, re
from collections import defaultdict
from pathlib import Path

import filter_kggen as fk
import spec_tools

HERE = Path(__file__).resolve().parents[1]


def nn(s: str) -> str:
    return re.sub(r"^trường ", "", fk.norm(s))                  # "Trường Đại học FPT" and "Đại học FPT" are one school in the text


def key(s: str, r: str, o: str, title: str = "") -> tuple:
    return (nn(s), r, nn(o), spec_tools.title_key(title, o) if r == "holds_position" else "")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--decisions", default=str(HERE / "output" / "review_decisions.json"))
    a = ap.parse_args()
    rows = defaultdict(list)
    for x in json.loads(Path(a.decisions).read_text(encoding="utf-8")):
        if x["r"] == "holds_position" and x.get("title") is None:
            continue                                            # the first review did not record titles: it cannot decide a position edge
        rows[key(x["s"], x["r"], x["o"], x.get("title") or "")].append(x)
    nodes = json.loads((Path(a.graph) / "nodes.json").read_text(encoding="utf-8"))
    rels = json.loads((Path(a.graph) / "relationships.json").read_text(encoding="utf-8"))
    byid = {n["id"]: n for n in nodes}
    variants = lambda i: [byid[i]["properties"]["name"], *byid[i]["properties"].get("aliases", [])]      # a name a human saw may now be an alias of the merged node
    bad, fixed = set(), 0
    for r in rels:
        if not r["id"].startswith("kg_"):
            continue
        t = r["properties"].get("title", "")
        got = [x for sv in variants(r["start"]) for ov in variants(r["end"]) for x in rows.get(key(sv, r["type"], ov, t), [])]
        if not got or any(x["decision"] == "y" for x in got) and not any(x.get("bad_attr") for x in got):
            continue
        for x in got:
            if x.get("bad_attr") and x["bad_attr"] in r["properties"]:
                r["properties"].pop(x["bad_attr"]); r["properties"]["reviewed_fix"] = f"{x['bad_attr']} removed: human marked it wrong"; fixed += 1
        if all(x["decision"] == "n" for x in got) and not all(x.get("bad_attr") for x in got):
            bad.add(r["id"])
    rels = [r for r in rels if r["id"] not in bad]
    used = {x for r in rels for x in (r["start"], r["end"])}
    nodes = [n for n in nodes if not n["id"].startswith("kg:") or n["id"] in used]
    o = Path(a.out); o.mkdir(parents=True, exist_ok=True)
    (o / "nodes.json").write_text(json.dumps(nodes, ensure_ascii=False), encoding="utf-8")
    (o / "relationships.json").write_text(json.dumps(rels, ensure_ascii=False), encoding="utf-8")
    print(f"removed {len(bad)} edges marked n, {fixed} wrong attributes dropped; kg edges {sum(r['id'].startswith('kg_') for r in rels)}, new nodes {sum(n['id'].startswith('kg:') for n in nodes)}, nodes {len(nodes)}")
