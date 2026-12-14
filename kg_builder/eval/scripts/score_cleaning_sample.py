"""Precision per cleaning rule from the labeled sample. human_label wins over model_label when filled."""
import csv, sys
from collections import Counter, defaultdict
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8-sig")))
c, pop = defaultdict(Counter), {}
for r in rows:
    c[r["stratum"]][(r["human_label"] or r["model_label"]).strip()] += 1
    pop[r["stratum"]] = int(r["population"])
print(f"{'stratum':42} {'pop':>7} {'n':>3} {'ok':>3} {'wrong':>5} {'debat':>5} {'precision':>9}")
for s in sorted(c):
    k = c[s]; n = sum(k.values())
    print(f"{s:42} {pop[s]:7} {n:3} {k['correct']:3} {k['wrong']:5} {k['debatable']:5} {k['correct'] / max(1, n - k['debatable']):9.0%}")
