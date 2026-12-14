"""Builds viz/index.html: pick any node from a list, see its edges.
The list holds the best-connected nodes of every label (all of them for the small labels); each listed node carries its
edges (capped per relation type, with the true total kept). No server, no network: data is embedded in the page."""
import argparse, json, os
from collections import Counter, defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("--export-dir", default=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "outputs", "final_graph"))
ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "outputs", "viz", "index.html"))
ap.add_argument("--per-label", type=int, default=1500, help="most-connected nodes listed per label")
ap.add_argument("--cap", type=int, default=8, help="edges kept per (relation type, direction) for each node")
ap.add_argument("--skip", default="Address", help="labels not listed (comma separated); they still appear as neighbours")
a = ap.parse_args()
N = {n["id"]: n for n in json.load(open(os.path.join(a.export_dir, "nodes.json"), encoding="utf-8"))}
E = json.load(open(os.path.join(a.export_dir, "relationships.json"), encoding="utf-8"))
deg = Counter()
kgn = set()
adj = defaultdict(lambda: defaultdict(list))            # node -> (dir, type) -> neighbours
for r in E:
    deg[r["start"]] += 1; deg[r["end"]] += 1
    kg = any(r.get("properties", {}).get(k, "").startswith("kg-gen") for k in ("source", "extractor"))       # edges added by kg-gen keep their status/attributes and are never capped
    pr = {k: v for k, v in r["properties"].items() if k not in ("source", "extractor", "raw_predicates", "articles", "run_id", "updated_at", "llm_edge_id")} if kg else None
    adj[r["start"]][("o", r["type"])].append((r["end"], pr)); adj[r["end"]][("i", r["type"])].append((r["start"], pr))
    if kg:
        kgn.update((r["start"], r["end"]))
lab = lambda i: N[i]["labels"][0]
KEEP = ("tax_code", "legal_form", "address_text", "description", "level", "ntm_level", "honor", "lat", "lon")

byl = defaultdict(list)
for i in N:
    if lab(i) not in a.skip.split(","):
        byl[lab(i)].append(i)
listed = list(dict.fromkeys([i for i in kgn if i in N] + [i for ids in byl.values() for i in sorted(ids, key=lambda i: (-deg[i], N[i]["properties"].get("name", "")))[:a.per_label]]))

T, tix = [], {}                                         # shared table of referenced nodes: [id, label, name]
types, typ_ix = [], {}


def ref(i):
    if i not in tix:
        tix[i] = len(T); T.append([i, lab(i), N[i]["properties"].get("name", i)[:80]])
    return tix[i]


def tref(t):
    if t not in typ_ix:
        typ_ix[t] = len(types); types.append(t)
    return typ_ix[t]


X = {}
for i in listed:
    e, c = [], {}
    for (d, t), items in adj[i].items():
        c[f"{d}{tref(t)}"] = len(items)
        items = sorted(items, key=lambda x: x[1] is None)                       # kg-gen edges first
        e += [[tref(t), d, ref(o)] + ([pr] if pr else []) for o, pr in items[:max(a.cap, sum(1 for _, pr in items if pr))]]
    X[ref(i)] = {"kg": int(i in kgn), "new": int(i.startswith("kg:")), "e": e, "c": c, "deg": deg[i], "p": {k: v for k, v in N[i]["properties"].items() if k in KEEP and v not in ("", None)}}

page = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "viz_template.html"), encoding="utf-8").read()
os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
open(a.out, "w", encoding="utf-8").write(page.replace("__DATA__", json.dumps({"T": T, "types": types, "X": X}, ensure_ascii=False, separators=(",", ":"))))
print(f"{a.out}: {len(listed)} listed {dict(Counter(lab(i) for i in listed))}; {len(T)} referenced nodes; {os.path.getsize(a.out)/1e6:.1f} MB")
