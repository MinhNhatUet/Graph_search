"""Full-text duplicate check for a graph. Input: a graph folder (nodes.json + relationships.json).
Output: dup_nodes.csv (node pairs to review/merge) and dup_edges.csv (edge pairs to review/merge). Nothing is merged here.

  python dup_check.py --graph output/fpt_wide3_reviewed [--out DIR] [--labels A,B] [--decisions output/merge_decisions.csv]
  python dup_check.py apply --graph output/fpt_wide3_reviewed --review DIR [--out OUT] [--decisions output/merge_decisions.csv]   (the last one also saves the answers)
Decision column of both csv files: y = merge/remove the `drop` side into/behind `keep`, s = swap (keep the `drop` side instead), n or empty = leave as it is.

Node rules (strongest first; names are compared as whole text, never by fuzzy similarity; digits must match):
  exact            same text after lower-casing, removing accents and punctuation
  connectors       same after dropping connector words (va / and)
  core             same after also dropping generic type words (cong ty, tnhh, co phan, tap doan, trung tam, truong ...)
  same words       same set of words in any order, brackets included (FPT Aptech = Aptech FPT)
  bracket = name   text inside a bracket equals another node's whole name, and the bracket shares a word with the rest of the name
  bracket dropped  equal once brackets are removed and the two brackets do not contradict (one empty, or one inside the other)
  The first four are grouped (a group is merged into one node); the two bracket rules only list pairs, never chain.
  Not found by design (needs a dictionary, not text): abbreviations (FPT Retail = Ban le Ky thuat so FPT) and translations (University = Dai hoc).
Edge rules (computed after the node groups are applied, so edges that become identical after a node merge are found too):
  same edge        same type + direction, attributes equal (an edge with no attributes is covered by one that has them)
  inverse          same fact written the other way round (subsidiary_of(A,B) == owns(B,A), owned_by, has_subsidiary)
  implied          a weaker fact next to a stronger one on the same pair and direction (acquired covers owns, invests_in)
"""
import argparse, csv, json, re, unicodedata
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]

SKIP_LABELS = {"Address", "Street", "Location"}   # same name is legal in different places: needs the parent, not text alone
CONNECT = {"va", "and"}
TYPEWORDS = re.compile(r"\b(cong ty|tnhh|co phan|cp|tap doan|tong cong ty|trung tam|truong|mtv)\b")
SIMILAR = {"Organization", "Product", "Project", "Facility"}   # labels that may describe the same thing (Brand vs company is a deliberate split)
TIER = {"exact": 0, "connectors": 1, "core": 2, "same words": 3, "bracket = name": 4, "bracket dropped": 5}
STRONG = 3
META = {"source", "confidence", "evidence", "status", "run_id", "articles", "reviewed_fix", "date_source", "unverified_attrs", "raw_predicates", "legacy_type", "id"}
CANON = {"subsidiary_of": ("owns", True), "owned_by": ("owns", True), "has_subsidiary": ("owns", False), "founder_of": ("founded_by", True)}   # -> (type, swap)
IMPLIES = {"acquired": {"owns", "invests_in"}}
PREFER = {"subsidiary_of": 0, "has_subsidiary": 1, "owns": 2, "owned_by": 3}      # which spelling of the same fact to keep


def fold(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s).casefold().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def conn(s): return " ".join(w for w in fold(s).split() if w not in CONNECT)
def core(s): return re.sub(r"\s+", " ", TYPEWORDS.sub(" ", conn(s))).strip() or conn(s)
def brackets(s): return re.findall(r"[(\[]([^()\[\]]+)[)\]]", s)
def plain(s): return re.sub(r"\s+", " ", re.sub(r"[(\[][^()\[\]]*[)\]]", " ", s)).strip()


def words(s): return frozenset(conn(s).split())


def node_pairs(nodes, labels):
    """-> {(id_a, id_b): rule} for every pair of nodes whose whole-text keys agree."""
    ids = [n for n in nodes if n["labels"][0] in labels]
    name = {n["id"]: n["properties"].get("name", "") for n in ids}
    keyf = [fold, conn, core, lambda x: words(x) if len(words(x)) > 1 else None]
    out = {}

    def put(a, b, rule):
        if a == b: return
        k = tuple(sorted((a, b)))
        if k not in out or TIER[rule] < TIER[out[k]]: out[k] = rule

    for t, f in enumerate(keyf):                                  # strong rules: equal keys
        idx = defaultdict(list)
        for i, nm in name.items():
            k = f(nm)
            if k: idx[k].append(i)
        for g in idx.values():
            for x in range(len(g)):
                for y in range(x + 1, len(g)): put(g[x], g[y], list(TIER)[t])
    whole = defaultdict(list)                                     # weak: bracket = whole name of another node
    for i, nm in name.items(): whole[conn(nm)].append(i)
    for i, nm in name.items():
        rest = set(conn(plain(nm)).split())
        for b in brackets(nm):
            if rest & set(conn(b).split()):
                for o in whole.get(conn(b), ()): put(i, o, "bracket = name")
    bykey = defaultdict(list)                                     # weak: equal once brackets are removed
    for i, nm in name.items():
        if core(plain(nm)): bykey[core(plain(nm))].append(i)
    for g in bykey.values():
        for x in range(len(g)):
            for y in range(x + 1, len(g)):
                bx, by = [set(w for b in brackets(name[i]) for w in conn(b).split()) for i in (g[x], g[y])]
                if not bx or not by or bx <= by or by <= bx: put(g[x], g[y], "bracket dropped")
    return out


def compatible(la, lb): return la == lb or (la in SIMILAR and lb in SIMILAR)


def groups(pairs, N, deg):
    """union-find over the pairs; representative = old graph node first, then most edges."""
    par = {}
    def find(x):
        par.setdefault(x, x)
        while par[x] != x: par[x] = par[par[x]]; x = par[x]
        return x
    for a, b in pairs: par[find(a)] = find(b)
    comp = defaultdict(list)
    for x in list(par): comp[find(x)].append(x)
    best = lambda i: (i.startswith("kg:"), -deg.get(i, 0), i)
    return {x: min(m, key=best) for m in comp.values() for x in m}


def attrs(r): return {k: fold(v) for k, v in (r.get("properties") or {}).items() if k not in META and v not in ("", None)}
def canon(r, rep):
    s, e, t = rep.get(r["start"], r["start"]), rep.get(r["end"], r["end"]), r["type"]
    if t in CANON:
        t, sw = CANON[t]
        if sw: s, e = e, s
    return t, s, e


def edge_pairs(rels, rep):
    by = defaultdict(list)
    for r in rels:
        s, e = rep.get(r["start"], r["start"]), rep.get(r["end"], r["end"])
        if s != e: by[frozenset((s, e))].append(r)
    out = []
    for g in by.values():
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                a, b = g[i], g[j]; ca, cb = canon(a, rep), canon(b, rep)
                aa, ab = attrs(a), attrs(b)
                if ca == cb:
                    if aa and ab and aa != ab: continue                       # e.g. two different titles: two facts
                    rule = "same edge" if a["type"] == b["type"] and rep.get(a["start"], a["start"]) == rep.get(b["start"], b["start"]) else "inverse"
                    keep, drop = sorted((a, b), key=lambda r: (-len(attrs(r)), PREFER.get(r["type"], 0), r["id"]))
                elif ca[1:] == cb[1:] and (cb[0] in IMPLIES.get(ca[0], ()) or ca[0] in IMPLIES.get(cb[0], ())):
                    rule = "implied"; keep, drop = (a, b) if cb[0] in IMPLIES.get(ca[0], ()) else (b, a)
                else:
                    continue
                if (a["start"], a["end"]) != (b["start"], b["end"]) and {a["start"], a["end"]} != {b["start"], b["end"]}: rule += " (after node merge)"
                out.append((keep, drop, rule))
    return out


def find_duplicates(nodes, rels, labels=None, decided=None):
    N = {n["id"]: n for n in nodes}
    deg = defaultdict(int)
    for r in rels: deg[r["start"]] += 1; deg[r["end"]] += 1
    labels = set(labels) if labels else {n["labels"][0] for n in nodes} - SKIP_LABELS
    pairs = {k: v for k, v in node_pairs(nodes, labels).items() if compatible(N[k[0]]["labels"][0], N[k[1]]["labels"][0])}
    rep = groups({k: v for k, v in pairs.items() if TIER[v] <= STRONG}, N, deg)
    rows = []
    best = lambda i: (i.startswith("kg:"), -deg.get(i, 0), i)
    todo = [(r, x, min((v for k, v in pairs.items() if x in k and TIER[v] <= STRONG), key=TIER.get)) for x, r in sorted(rep.items()) if x != r]
    todo += [(min(k, key=best), max(k, key=best), v) for k, v in pairs.items() if TIER[v] > STRONG and rep.get(k[0], k[0]) != rep.get(k[1], k[1])]
    for r, x, rule in todo:
        if N[x]["labels"][0] != N[r]["labels"][0]: rule += " (different label)"
        rows.append({"group": r, "keep_id": r, "keep_name": N[r]["properties"]["name"], "keep_label": N[r]["labels"][0], "drop_id": x, "drop_name": N[x]["properties"]["name"],
                     "drop_label": N[x]["labels"][0], "abbreviation": "; ".join(brackets(N[x]["properties"]["name"]) + brackets(N[r]["properties"]["name"])) if TIER[rule.split(" (")[0]] > STRONG else "", "rule": rule, "keep_edges": deg[r], "drop_edges": deg[x],
                     "decision": (decided or {}).get((r, x)) or {"y": "s"}.get((decided or {}).get((x, r)), (decided or {}).get((x, r), ""))})
    nm = lambda i: N[i]["properties"]["name"] if i in N else i
    erows = [{"keep_edge": k["id"], "keep": f'{nm(k["start"])} -{k["type"]}-> {nm(k["end"])}', "drop_edge": d["id"], "drop": f'{nm(d["start"])} -{d["type"]}-> {nm(d["end"])}', "rule": rule,
              "keep_evidence": (k.get("properties") or {}).get("evidence", "")[:200], "drop_evidence": (d.get("properties") or {}).get("evidence", "")[:200], "decision": ""} for k, d, rule in edge_pairs(rels, rep)]
    return rows, erows


FUNC = {"of", "in", "to", "is", "has", "by", "on", "at", "for", "from", "with", "a", "the"}
RTIER = {"spelling": 0, "function words": 1, "same stem": 2, "contained": 3, "same edges": 4}
NFIELDS = ["group", "keep_id", "keep_name", "keep_label", "drop_id", "drop_name", "drop_label", "abbreviation", "rule", "keep_edges", "drop_edges", "decision"]
EFIELDS = ["keep_edge", "keep", "drop_edge", "drop", "rule", "keep_evidence", "drop_evidence", "decision"]
RFIELDS = ["group", "keep_type", "drop_type", "rule", "reverse", "keep_edges", "drop_edges", "keep_signature", "drop_signature", "shared_pairs", "fits_ontology", "keep_description", "drop_description", "decision"]


def rtok(t): return [w for w in re.split(r"[^a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", t).lower()) if w]
def stem(w):
    for suf, rep in (("ies", "y"), ("ion", ""), ("ing", ""), ("ed", ""), ("es", ""), ("s", ""), ("e", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 3: return w[:-len(suf)] + rep
    return w


def find_relation_duplicates(nodes, rels, ontology=None, min_shared=2, min_ratio=0.5):
    """relation TYPE names that probably describe the same relation. `ontology` = list of {type, from, to, inverse, description} (optional)."""
    lab = {n["id"]: n["labels"][0] for n in nodes}
    onto = {o["type"]: o for o in (ontology or [])}
    cnt, sig, pairs = defaultdict(int), defaultdict(set), defaultdict(set)
    for r in rels:
        cnt[r["type"]] += 1; sig[r["type"]].add((lab.get(r["start"]), lab.get(r["end"]))); pairs[r["type"]].add((r["start"], r["end"]))
    types = set(cnt) | set(onto)
    for t in onto:
        if t not in cnt: sig[t] = {(f, x) for f in onto[t]["from"] for x in onto[t]["to"]}      # not in the graph: what the ontology allows
    allowed = lambda t, ps: t in onto and all(p[0] in onto[t]["from"] and p[1] in onto[t]["to"] for p in ps)
    flip = lambda ps: {(b, a) for a, b in ps}
    found = {}

    def put(a, b, rule):
        if a == b or (cnt[a] == 0 and cnt[b] == 0): return                  # at least one of the two must be in the graph
        k = tuple(sorted((a, b)))
        if k not in found or RTIER[rule] < RTIER[found[k]]: found[k] = rule

    for t, key in enumerate((lambda x: "".join(rtok(x)), lambda x: "".join(w for w in rtok(x) if w not in FUNC), lambda x: tuple(sorted(stem(w) for w in rtok(x) if w not in FUNC)))):
        idx = defaultdict(list)
        for x in types:
            if key(x): idx[key(x)].append(x)
        for g in idx.values():
            for a in range(len(g)):
                for b in range(a + 1, len(g)): put(g[a], g[b], list(RTIER)[t])
    for a in types:                                                           # one name is the other plus extra words, and both are used between the same kinds of nodes
        for b in types:
            sa, sb = {stem(w) for w in rtok(a) if w not in FUNC}, {stem(w) for w in rtok(b) if w not in FUNC}
            if sa and sa < sb and sig[a] & sig[b]: put(a, b, "contained")
    gt = sorted(cnt)
    for i, a in enumerate(gt):                                                # graph evidence: the same node pairs, or the same node pairs reversed
        for b in gt[i + 1:]:
            same, rev = len(pairs[a] & pairs[b]), len({(y, x) for x, y in pairs[a]} & pairs[b])
            m = min(len(pairs[a]), len(pairs[b]))
            if max(same, rev) >= min_shared and max(same, rev) / m >= min_ratio and (sig[a] == sig[b] or sig[a] == flip(sig[b])): put(a, b, "same edges")
    rows = []
    for (a, b), rule in sorted(found.items()):
        fits = lambda k, d: allowed(k, sig[d]) or allowed(k, flip(sig[d]))
        keep, drop = sorted((a, b), key=lambda t: (-int(fits(t, b if t == a else a)), t not in onto, -cnt[t], len(t), t))
        same, rev = len(pairs[keep] & pairs[drop]), len({(y, x) for x, y in pairs[keep]} & pairs[drop])
        if onto.get(keep, {}).get("inverse") == drop or onto.get(drop, {}).get("inverse") == keep: reverse = "yes"
        elif same or rev: reverse = "yes" if rev > same else "no"
        else:                                                                 # from the kinds of node at both ends
            ok, okr = (allowed(keep, sig[drop]), allowed(keep, flip(sig[drop]))) if keep in onto else (sig[drop] <= sig[keep], flip(sig[drop]) <= sig[keep])
            reverse = "no" if ok and not okr else "yes" if okr and not ok else "?"
        fit = ("yes" if allowed(keep, flip(sig[drop]) if reverse == "yes" else sig[drop]) else "no") if keep in onto else ""
        fmt = lambda t: "; ".join(f"{x}->{y}" for x, y in sorted(sig[t], key=str))[:120]
        rows.append({"group": keep, "keep_type": keep, "drop_type": drop, "rule": rule, "reverse": reverse, "keep_edges": cnt[keep], "drop_edges": cnt[drop], "keep_signature": fmt(keep), "drop_signature": fmt(drop),
                     "shared_pairs": f"same direction {same}, reversed {rev}" if (same or rev) else "", "fits_ontology": fit,
                     "keep_description": onto.get(keep, {}).get("description", "")[:140], "drop_description": onto.get(drop, {}).get("description", "")[:140], "decision": ""})
    return rows


def apply_relations(rels, rows):
    """y = rename the drop type to the keep type, s = the other way round; reverse=yes flips start/end of the renamed edges. Identical edges that result are merged."""
    ren = {}
    for r in rows:
        d = r["decision"].strip().lower()
        if d not in ("", "y", "n", "s"): raise SystemExit(f"decision must be y / n / s, got {d!r} for {r['keep_type']} / {r['drop_type']}")
        if d in ("y", "s"):
            src, dst = (r["drop_type"], r["keep_type"]) if d == "y" else (r["keep_type"], r["drop_type"])
            if src in ren and ren[src][0] != dst: raise SystemExit(f"relation {src!r} is renamed to two different names ({ren[src][0]!r}, {dst!r}): keep one y/s per type")
            ren[src] = (dst, r["reverse"] == "yes")
    def final(t, rv=False, seen=()):
        while t in ren and t not in seen:
            seen += (t,); t, f = ren[t]; rv ^= f
        return t, rv
    out, seen = [], {}
    for r in rels:
        t, rv = final(r["type"])
        if t != r["type"]:
            r = {**r, "type": t, "properties": {"legacy_type": r["type"], **r["properties"]}, **({"start": r["end"], "end": r["start"]} if rv else {})}
        at = {k: fold(v) for k, v in r["properties"].items() if k in ("title", "since", "until", "share_pct", "role", "scope", "date")}
        same = next((o for o, oa in seen.get((r["start"], r["type"], r["end"]), ()) if all(oa.get(k, v) == v for k, v in at.items()) or all(at.get(k, v) == v for k, v in oa.items())), None)
        if same:                                                  # one side's attributes are inside the other's: same fact, keep every attribute
            for k, v in r["properties"].items(): same["properties"].setdefault(k, v)
            continue
        seen.setdefault((r["start"], r["type"], r["end"]), []).append((r, at)); out.append(r)
    return out, {k: v[0] for k, v in ren.items()}


FIELDS_OF = {"nodes": NFIELDS, "relations": RFIELDS, "edges": EFIELDS}


def apply(g: Path, out: Path, nodes_csv: Path, edges_csv: Path | None, save: Path | None = None, relations_csv: Path | None = None):
    """y = merge/remove the `drop` side, s = same but the other way round, n or empty = leave. Nodes first, then edges (an edge removed by the node merge is skipped)."""
    import dedup_review as dr
    dr.apply(g, out, nodes_csv)
    if save:                                                     # remember the answers: y/n as written, s stored as the swapped y
        old = {(r["keep_id"], r["drop_id"]): r["decision"] for r in csv.DictReader(save.open(encoding="utf-8-sig"))} if save.exists() else {}
        for r in csv.DictReader(nodes_csv.open(encoding="utf-8-sig")):
            d = r["decision"].strip().lower()
            if d in ("y", "n"): old[(r["keep_id"], r["drop_id"])] = d
            elif d == "s": old[(r["drop_id"], r["keep_id"])] = "y"
        with save.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f); w.writerow(["keep_id", "drop_id", "decision"]); w.writerows((k, d, v) for (k, d), v in old.items())
    if relations_csv:
        rels = json.loads((out / "relationships.json").read_text(encoding="utf-8"))
        new, ren = apply_relations(rels, list(csv.DictReader(relations_csv.open(encoding="utf-8-sig"))))
        (out / "relationships.json").write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")
        print(f"relation types renamed: {ren}; edges {len(rels)} -> {len(new)}")
    if not edges_csv: return
    rels = json.loads((out / "relationships.json").read_text(encoding="utf-8")); byid = {r["id"]: r for r in rels}; gone = set()
    for r in csv.DictReader(edges_csv.open(encoding="utf-8-sig")):
        d = r["decision"].strip().lower()
        if d not in ("", "y", "n", "s"): raise SystemExit(f"decision must be y / n / s, got {d!r} for edge {r['keep_edge']} / {r['drop_edge']}")
        if d in ("y", "s"):
            keep, drop = (r["keep_edge"], r["drop_edge"]) if d == "y" else (r["drop_edge"], r["keep_edge"])
            if keep in byid and drop in byid:
                for k, v in byid[drop]["properties"].items(): byid[keep]["properties"].setdefault(k, v)   # do not lose an attribute only the removed edge had
                gone.add(drop)
    (out / "relationships.json").write_text(json.dumps([r for r in rels if r["id"] not in gone], ensure_ascii=False), encoding="utf-8")
    print(f"edges removed: {len(gone)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", choices=["check", "apply"], default="check")
    ap.add_argument("--graph", required=True); ap.add_argument("--out"); ap.add_argument("--labels", help="comma separated; default: all except Address,Street,Location")
    ap.add_argument("--what", default="nodes,relations", help="check: any of nodes, relations (relation TYPE names), edges (same pair listed twice)")
    ap.add_argument("--ontology", default=str(HERE.parents[1] / "shared" / "ontology" / "ontology.json"), help="optional; gives the standard names, allowed node kinds, inverse names")
    ap.add_argument("--decisions", help="merge_decisions.csv (keep_id,drop_id,decision): pairs already decided are pre-filled")
    ap.add_argument("--review", help="apply: folder holding dup_nodes.csv / dup_relations.csv / dup_edges.csv (default: --graph)")
    a = ap.parse_args(); g = Path(a.graph)
    if a.cmd == "apply":
        rv = Path(a.review or a.graph); ex = lambda n: (rv / n) if (rv / n).exists() else None
        apply(g, Path(a.out or str(g) + "_merged"), ex("dup_nodes.csv") or rv / "dup_nodes.csv", ex("dup_edges.csv"), Path(a.decisions) if a.decisions else None, ex("dup_relations.csv")); return
    out = Path(a.out or a.graph); out.mkdir(parents=True, exist_ok=True)
    nodes = json.loads((g / "nodes.json").read_text(encoding="utf-8")); rels = json.loads((g / "relationships.json").read_text(encoding="utf-8"))
    decided = {}
    if a.decisions: decided = {(r["keep_id"], r["drop_id"]): r["decision"] for r in csv.DictReader(open(a.decisions, encoding="utf-8-sig"))}
    nr, er = find_duplicates(nodes, rels, a.labels.split(",") if a.labels else None, decided)
    onto = json.loads(Path(a.ontology).read_text(encoding="utf-8"))["relationships"] if Path(a.ontology).exists() else None
    todo = {"nodes": nr, "relations": find_relation_duplicates(nodes, rels, onto), "edges": er}
    from collections import Counter
    for w in a.what.split(","):
        rows = todo[w]; name = {"nodes": "dup_nodes.csv", "relations": "dup_relations.csv", "edges": "dup_edges.csv"}[w]
        with open(out / name, "w", encoding="utf-8-sig", newline="") as f:
            ww = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else FIELDS_OF[w]); ww.writeheader(); ww.writerows(rows)
        print(f"{w} to review: {len(rows)} {dict(Counter(r['rule'] for r in rows))} -> {out / name}")
    print("decision: y = merge/remove the drop side, s = the other way round, n or empty = leave")


if __name__ == "__main__":
    main()
