"""Stratified sample of cleaning decisions (and kept records) for manual precision labeling. Seed fixed."""
import csv, json, os, random, sys
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "src"))
from kg_pipeline import classify_record  # noqa: E402
from entity_cleaner import clean  # noqa: E402

N = 50
strata = defaultdict(list)
for line in open(sys.argv[1], encoding="utf-8"):
    r = json.loads(line)
    a = r.get("attrs") or {}
    base = classify_record(r)
    c = clean(r, base)
    tier = a.get("tier")
    if c[0] == "DROP":
        reason = c[1] if base else {"Tskip": "tier_Tskip", "T4": "tier_T4"}.get(tier, "dang_Danh_chung" if a.get("dang") == "Danh chủng" else "auto_generated")
        s, out = "drop:" + reason, "DROP"
    elif base[0] != c[0]:
        s, out = f"relabel:{base[0]}->{c[0]}", c[0]
    elif c[2]:
        s, out = "flag:suspected_domain_society", c[0]
    else:
        s, out = "keep:" + ("T2_T3" if tier in ("T2", "T3") else "T5_T6" if tier in ("T5", "T6") else "Tlast_other"), c[0]
    strata[s].append({"stratum": s, "id": r["id"], "name": r["canonical_name"], "tier": tier,
                      "path": (a.get("path") or "")[-90:], "decision": out, "subtype": c[1] if out != "DROP" else ""})
rows = []
for s in sorted(strata):
    pop = sorted(strata[s], key=lambda x: x["id"])
    # Seed per stratum: a rule change in one stratum does not reshuffle the others' samples.
    for x in random.Random(f"42:{s}").sample(pop, min(N, len(pop))):
        rows.append({**x, "population": len(pop), "model_label": "", "human_label": "", "note": ""})
with open(sys.argv[2], "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader(); w.writerows(rows)
print({s: len(v) for s, v in sorted(strata.items())}, len(rows))
