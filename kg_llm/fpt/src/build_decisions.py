"""Turn the human reviews into output/review_decisions.json so the same mistakes are not shown again.
Only 'n' for a WRONG CONTENT reason is a blacklist entry (not duplicates, not a bad attribute, not a wrong node link: those are fixed elsewhere)."""
import csv, json, re, sys
from pathlib import Path

import filter_kggen as fk

H = Path(__file__).resolve().parents[1]
out = H / "output"
dec = []
# 1st review: ids in fpt_expanded_all + the reason groups saved at that time
rej = json.loads((out / "review_rejected_edges.json").read_text(encoding="utf-8"))
N = {n["id"]: n["properties"]["name"] for n in json.loads((out / "fpt_expanded_all/nodes.json").read_text(encoding="utf-8"))}
for r in json.loads((out / "fpt_expanded_all/relationships.json").read_text(encoding="utf-8")):
    if r["id"].startswith("kg_"):
        why = rej.get(r["id"])
        dec.append({"s": N[r["start"]], "r": r["type"], "o": N[r["end"]], "title": None, "decision": "n" if why else "y",
                    "reason": {"wrong_subject_or_relation": "wrong_content", "wrong_entity_type_or_level": "wrong_content"}.get(why, why or "")})
# 2nd and 3rd review (same CSV layout)
for path in (H.parent.parent / "data" / "review_edges_wide_reviewed.csv", out / "review_edges_wide2_new_reviewed.csv"):
    for x in csv.DictReader(open(path, encoding="utf-8-sig")):
        d, note = x["decision (y/n)"].strip().lower(), x["note"]
        why = ""
        if d == "n":
            why = "duplicate" if re.match(r"(?i)^(trùng|link nhầm|thừa)", note) else "wrong_attribute" if re.match(r"(?i)^(sai|thiếu) thuộc tính", note) else "wrong_content"
        title = next((a.split("=", 1)[1] for a in x["attributes"].split("; ") if a.startswith("title=")), "")
        bad = re.match(r"(?i)^sai thuộc tính (\w+)", note)                                   # "Sai thuộc tính since=2020": the edge is fine, that attribute is not
        dec.append({"s": x["subject"], "r": x["relation"], "o": x["object"], "title": title, "decision": d, "reason": why, "bad_attr": bad.group(1) if bad else ""})
for x in dec:
    x["key"] = [fk.norm(x["s"]), x["r"], fk.norm(x["o"])]
(out / "review_decisions.json").write_text(json.dumps(dec, ensure_ascii=False, indent=1), encoding="utf-8")
bl = [x for x in dec if x["decision"] == "n" and x["reason"] == "wrong_content"]
print(len(dec), "decisions;", sum(x["decision"] == "y" for x in dec), "y;", len(bl), "blacklisted (wrong content)")
