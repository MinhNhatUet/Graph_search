"""Propose duplicate nodes by the abbreviation in parentheses, for a human to review. Nothing is merged here.
  python dedup_review.py propose [--graph output/vingroup_expanded_typed]   -> <graph>/merge_review.csv  (fill the `decision` column with y / n)
  python dedup_review.py apply   [--graph ...]                         -> <graph>_merged/ using only the rows marked y
Rule: node A "Công ty Cổ phần Bán lẻ ... FPT (FPT Retail)" and node B named "FPT Retail" are the same when B's name / alias equals A's parenthesised abbreviation (or both share it).
Rule 2 ("words"): same label and the same set of words after dropping legal/generic words and mapping Vietnamese to English
("Tổ chức Giáo dục FPT" = "FPT Education" = "FPT Edu"; "Trường Đại học FPT" = "Đại học FPT" = "FPT University"). This one also proposes pairs of two old-graph nodes, marked in the `rule` column.
Nothing is merged without a human `y`."""
from __future__ import annotations
import argparse, csv, json, re
from pathlib import Path

import filter_kggen as fk

HERE = Path(__file__).resolve().parents[1]
PAREN = re.compile(r"\(([^()]{2,40})\)")
FIELDS = ["group", "keep_id", "keep_name", "keep_label", "drop_id", "drop_name", "drop_label", "abbreviation", "rule", "keep_edges", "drop_edges", "decision"]


def names(n: dict) -> list[str]:
    return [n["properties"].get("name", "")] + list(n["properties"].get("aliases") or [])


def abbrs(n: dict) -> set[str]:
    """What stands in brackets after the name and is an alias of it: an abbreviation / another name that shares a word with the rest ("... FPT (FPT Retail)") or a short
    upper-case acronym ("(FTI)"). A bracket that shares nothing with the rest names the PARENT ("Adayroi (Vingroup)"): it is not an alias, so it is left out."""
    out = set()
    for nm in names(n):
        outer = set(fk.fold(PAREN.sub(" ", nm)).split())
        for m in PAREN.findall(nm):
            if set(fk.fold(m).split()) & outer or (m.isupper() and len(m) <= 6):
                out.add(fk.norm(m))
    return out - {""}


def full_keys(n: dict) -> set[str]:
    return {fk.norm(nm) for nm in names(n)} - {""}


STOP = {"cong", "ty", "co", "phan", "cp", "tnhh", "trach", "nhiem", "huu", "han", "to", "chuc", "tap", "doan", "truong", "cua", "company", "corporation", "joint", "stock", "limited", "jsc", "ltd"}
WORDS = [("giao duc", "education"), ("edu", "education"), ("dai hoc", "university"), ("vien thong", "telecom"), ("phan mem", "software"), ("ban le", "retail"), ("duoc pham", "pharma")]


def word_key(name: str) -> frozenset:
    """Order-free word set of an organisation name, brackets included: "(FPT Software)" repeats words already there (same set), "(Wi-Fi nhà)" adds new ones (different entity). Fewer than 2 words = too generic."""
    s = " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", fk.fold(name)).split()) + " "
    for vi, en in WORDS:
        s = re.sub(rf"(?<=\s){vi}(?=\s)", en, s)
    k = frozenset(s.split()) - STOP
    return k if len(k) >= 2 else frozenset()


def propose(g: Path) -> list[dict]:
    nodes = json.loads((g / "nodes.json").read_text(encoding="utf-8"))
    rels = json.loads((g / "relationships.json").read_text(encoding="utf-8"))
    deg: dict[str, int] = {}
    for r in rels:
        for x in (r["start"], r["end"]):
            deg[x] = deg.get(x, 0) + 1
    by_key: dict[str, list[dict]] = {}
    for n in nodes:
        for k in full_keys(n):
            by_key.setdefault(k, []).append(n)
    seen, out = set(), []
    for a in nodes:
        for ab in abbrs(a):
            for b in by_key.get(ab, []):
                if b["id"] == a["id"] or b["labels"][0] != a["labels"][0]:
                    continue
                if not (a["id"].startswith("kg:") or b["id"].startswith("kg:")):
                    continue                                        # both from the old graph: leave alone
                pair = frozenset((a["id"], b["id"]))
                if pair in seen:
                    continue
                seen.add(pair)
                keep, drop = (a, b) if not a["id"].startswith("kg:") else (b, a) if not b["id"].startswith("kg:") else (a, b)   # prefer the old-graph node
                out.append({"keep_id": keep["id"], "keep_name": keep["properties"]["name"], "keep_label": keep["labels"][0],
                            "drop_id": drop["id"], "drop_name": drop["properties"]["name"], "drop_label": drop["labels"][0], "abbreviation": ab, "rule": "abbr",
                            "keep_edges": deg.get(keep["id"], 0), "drop_edges": deg.get(drop["id"], 0), "decision": ""})
    byw: dict[tuple, list[dict]] = {}
    for n in nodes:
        if n["labels"][0] in ("Organization", "Brand") and (k := word_key(n["properties"].get("name", ""))):
            byw.setdefault((n["labels"][0], k), []).append(n)
    for (label, k), grp in byw.items():
        if len(grp) < 2:
            continue
        rep = max(grp, key=lambda n: (not n["id"].startswith("kg:"), deg.get(n["id"], 0), n["id"]))     # one target per group: old-graph node with most edges
        for b in grp:
            pair = frozenset((rep["id"], b["id"]))
            if b is rep or pair in seen:
                continue
            seen.add(pair)
            both_old = not rep["id"].startswith("kg:") and not b["id"].startswith("kg:")
            out.append({"keep_id": rep["id"], "keep_name": rep["properties"]["name"], "keep_label": label,
                        "drop_id": b["id"], "drop_name": b["properties"]["name"], "drop_label": label, "abbreviation": " ".join(sorted(k)), "rule": "words (both old graph)" if both_old else "words",
                        "keep_edges": deg.get(rep["id"], 0), "drop_edges": deg.get(b["id"], 0), "decision": ""})
    # rule 3 (lower confidence): same words once descriptive (lower-case) brackets are dropped, e.g. "FPT Software (xuất khẩu phần mềm)" vs "FPT Software" -- but a bracket can also tell two
    # entities apart ("FPT Telecom (Wi-Fi nhà)"), so these rows are labelled and the human decides. A capitalised bracket (a place, a product, an abbreviation) is always kept.
    nob = lambda n: word_key(re.sub(r"\([^\W\d_A-ZÀ-Ỹ][^)]*\)", " ", n["properties"].get("name", "")))     # drop only brackets that start in lower case = descriptions
    grp3: dict[tuple, list[dict]] = {}
    for n in nodes:
        if n["labels"][0] in ("Organization", "Brand") and nob(n):
            grp3.setdefault((n["labels"][0], nob(n)), []).append(n)
    for (label, k), grp in grp3.items():
        if len(grp) < 2:
            continue
        rep = max(grp, key=lambda n: (not n["id"].startswith("kg:"), deg.get(n["id"], 0), n["id"]))
        for b in grp:
            if b is rep or frozenset((rep["id"], b["id"])) in seen:
                continue
            seen.add(frozenset((rep["id"], b["id"])))
            out.append({"keep_id": rep["id"], "keep_name": rep["properties"]["name"], "keep_label": label, "drop_id": b["id"], "drop_name": b["properties"]["name"], "drop_label": label,
                        "abbreviation": " ".join(sorted(k)), "rule": "words without brackets (check the bracket)", "keep_edges": deg.get(rep["id"], 0), "drop_edges": deg.get(b["id"], 0), "decision": ""})
    parent = {}
    def find(x):
        while parent.setdefault(x, x) != x:
            x = parent[x]
        return x
    for r in out:
        parent[find(r["drop_id"])] = find(r["keep_id"])
    for i, r in enumerate(sorted(out, key=lambda r: find(r["keep_id"])), 1):
        r["group"] = find(r["keep_id"])
    return sorted(out, key=lambda r: (r["group"], r["keep_name"]))


def decided_rows(path: Path) -> list[dict]:
    """rows to merge from a review csv: y = merge drop into keep, s = same merge the other way round (keep and drop swapped); n / empty = leave."""
    rows = []
    for r in csv.DictReader(path.open(encoding="utf-8-sig")):
        d = r["decision"].strip().lower()
        if d not in ("", "y", "n", "s"):
            raise SystemExit(f"decision must be y / n / s, got {d!r} for {r['keep_name']} <- {r['drop_name']}")
        if d == "y": rows.append(r)
        elif d == "s": rows.append({**r, "keep_id": r["drop_id"], "drop_id": r["keep_id"], "keep_name": r["drop_name"], "drop_name": r["keep_name"], "keep_label": r["drop_label"], "drop_label": r["keep_label"]})
    return rows


def apply(g: Path, out: Path, review: Path | None = None) -> None:
    rows = decided_rows(review or g / "merge_review.csv")
    redirect = {r["drop_id"]: r["keep_id"] for r in rows}
    if len(redirect) != len(rows):
        raise SystemExit("A node is marked y to be merged into more than one target: keep a single y per drop_id.")
    def final(x):
        seen = set()
        while x in redirect and x not in seen:
            seen.add(x); x = redirect[x]
        return x
    nodes = json.loads((g / "nodes.json").read_text(encoding="utf-8"))
    rels = json.loads((g / "relationships.json").read_text(encoding="utf-8"))
    byid = {n["id"]: n for n in nodes}
    for d, k in redirect.items():                                # keep the dropped name as an alias
        if d in byid and final(k) in byid:
            al = byid[final(k)]["properties"].setdefault("aliases", [])
            for nm in names(byid[d]):
                if nm and nm not in al and nm != byid[final(k)]["properties"]["name"]:
                    al.append(nm)
    seen, new_rels = set(), []
    for r in rels:
        s, e = final(r["start"]), final(r["end"])
        if s == e:
            continue
        key = (s, r["type"], e, json.dumps({k: v for k, v in r["properties"].items() if k in ("title", "since", "until", "share_pct")}, sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        new_rels.append({**r, "start": s, "end": e})
    out.mkdir(parents=True, exist_ok=True)
    (out / "nodes.json").write_text(json.dumps([n for n in nodes if n["id"] not in redirect], ensure_ascii=False), encoding="utf-8")
    (out / "relationships.json").write_text(json.dumps(new_rels, ensure_ascii=False), encoding="utf-8")
    print(f"merged {len(redirect)} nodes; edges {len(rels)} -> {len(new_rels)}; written to {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["propose", "apply"])
    ap.add_argument("--graph", default=str(HERE / "output" / "vingroup_expanded_typed"))
    a = ap.parse_args()
    g = Path(a.graph)
    if a.cmd == "propose":
        rows = propose(g)
        prev = HERE / "output" / "merge_decisions.csv"             # merges a human already decided keep their answer
        if prev.exists():
            done = {(r["keep_id"], r["drop_id"]): r["decision"] for r in csv.DictReader(prev.open(encoding="utf-8-sig"))}
            for r in rows:
                r["decision"] = done.get((r["keep_id"], r["drop_id"]), "")
        with (g / "merge_review.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader(); w.writerows(rows)
        print(f"{len(rows)} proposals -> {g / 'merge_review.csv'}")
        for r in rows:
            print(f"  {r['keep_name'][:48]:48} <= {r['drop_name'][:48]:48} [{r['abbreviation']}]")
    else:
        apply(g, g.with_name(g.name + "_merged"))
