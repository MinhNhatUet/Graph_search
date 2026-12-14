"""Union the per-article typed_<key>/ outputs into output/typed_all/. Same entity key = same node; same (start,type,end) = one edge
(attributes unioned, `articles` lists every source, status accepted only if no article flagged it)."""
import json, sys
from collections import Counter, defaultdict

import spec_tools
from pathlib import Path

out = Path(__file__).resolve().parents[1] / "output"
prefix = sys.argv[1] if len(sys.argv) > 1 else "typed"          # "typedwide" merges the --wide runs into output/<prefix>_all
nodes, edges, kinds = {}, {}, defaultdict(Counter)
SPEC = spec_tools.load_spec()
for d in sorted(out.glob(f"{prefix}_*/")):
    if not (d / "report.json").exists() or d.name in (f"{prefix}_all", "typed_fpt_corp_v1"):
        continue
    art = d.name[len(prefix) + 1:]
    full = [x["evidence"] for x in json.loads((d / "raw.json").read_text(encoding="utf-8"))]      # older runs cut evidence at 300 chars; raw.json has the whole sentence
    seen = defaultdict(Counter)                                                            # the model's own reading of each entity (raw.json), by display name
    for x in json.loads((d / "raw.json").read_text(encoding="utf-8")):
        seen[x["subject"]][x["subject_kind"]] += 1; seen[x["object"]][x["object_kind"]] += 1
    for n in json.loads((d / "nodes.json").read_text(encoding="utf-8")):
        for form in [n["name"], *n["aliases"]]:
            kinds[n["id"]].update({k: v for k, v in seen[form].items() if k != "Other"})
        m = nodes.setdefault(n["id"], {**n, "aliases": []})
        m["aliases"] = sorted(set(m["aliases"]) | set(n["aliases"]) | ({n["name"]} - {m["name"]}))
    for r in json.loads((d / "relationships.json").read_text(encoding="utf-8")):
        r = {**r, "properties": dict(r["properties"])}
        p0 = r["properties"]
        sn, en = nodes[r["start"]]["name"], nodes[r["end"]]["name"]
        v = spec_tools.direction_from_text(r["type"], sn, en, p0.get("evidence", ""))      # the sentence says who acts: fix reversed invests_in / owns / ...
        if v == "reversed":
            r["start"], r["end"], sn, en = r["end"], r["start"], en, sn
            p0["direction_fixed"] = "text cue"
            p0["status"], p0["confidence"] = "candidate", 0.5
        ev = p0.get("evidence", "")
        if len(ev) >= 299:
            p0["evidence"] = ev = next((x for x in full if x.startswith(ev)), ev)
        if "date" in SPEC["by_name"][r["type"]]["attrs"] and not p0.get("date") and (dt := spec_tools.single_date(ev)):
            p0["date"] = dt
            p0["date_source"] = "the one date in the evidence sentence (rule)"
        tkey = ""
        if r["type"] == "holds_position" and p0.get("title"):                              # one position = one edge, whatever the wording ("Tổng giám đốc FPT" = "Tổng giám đốc")
            tkey = spec_tools.title_key(p0["title"], en)
            p0["title"] = spec_tools.clean_title(p0["title"], en)
            if not p0.get("former") and spec_tools.is_former(p0["title"], p0.get("evidence", "")):
                p0["former"] = "true"
        e = edges.setdefault((r["start"], r["type"], r["end"], tkey), {**r, "properties": {**p0, "articles": []}})
        p = e["properties"]
        p["articles"].append(art)
        for k, val in p0.items():
            p.setdefault(k, val)                                                           # fill what the first copy lacks (e.g. until=...)
        if p0["status"] == "accepted":
            p["status"] = "accepted" if "direction_fixed" not in p else p["status"]
used = {x for k in edges for x in (k[0], k[2])}
(out / f"{prefix}_all").mkdir(exist_ok=True)
(out / f"{prefix}_all" / "nodes.json").write_text(json.dumps([{**n, **({"kind": kinds[i].most_common(1)[0][0]} if kinds[i] else {})} for i, n in nodes.items() if i in used], ensure_ascii=False, indent=1), encoding="utf-8")
(out / f"{prefix}_all" / "relationships.json").write_text(json.dumps(list(edges.values()), ensure_ascii=False, indent=1), encoding="utf-8")
(out / f"{prefix}_all" / "report.json").write_text("{}")
print(len(used), "nodes,", len(edges), "edges")
