"""Review UI for the Vingroup pipeline: every step that needs a human is a page, decisions are written straight into the files the scripts read.
  python review_server.py [--port 8780]      then open http://127.0.0.1:8780
Steps (a step opens only when the one before it was applied):
  1 expand  merge_expand.py + dedup_review.py propose        (no human)         -> output/vingroup_expanded
  2 merge   node merges proposed by dedup_review.py          y / n / s          -> output/vingroup_expanded_merged
  3 edges   new kg-gen edges: right / wrong (+ reason)       y / n (+reason)    -> output/vingroup_reviewed
  4 dup     dup_check.py: duplicate nodes + relation names   y / n / s          -> output/vingroup_dedup
  5 viz     make_viz.py                                      (no human)         -> output/vingroup_dedup_viz.html
Decision meaning: y = do it as proposed, n = leave, s = do it the other way round (keep and drop swapped).
Edge review: y = the edge is right; n + reason (duplicate / wrong_attribute + the attribute / wrong_content). Only wrong_content blocks the edge in later runs."""
from __future__ import annotations
import argparse, csv, hashlib, json, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import filter_kggen as fk
import spec_tools

HERE = Path(__file__).resolve().parents[1]
SRC = HERE / "src"
OUT = HERE / "output"
REV = HERE / "review"
P = {"typed": OUT / "typedwide_all", "expanded": OUT / "vingroup_expanded", "merged": OUT / "vingroup_expanded_merged", "reviewed": OUT / "vingroup_reviewed",
     "dup": OUT / "dup_check", "final": OUT / "vingroup_dedup", "viz": OUT / "vingroup_dedup_viz.html", "wiki": HERE / "data" / "wiki_candidates.json", "articles": HERE / "data" / "vingroup_wikidata_articles.json"}
WIKI_DEC = REV / "wiki_decisions.json"
VIZ_SCRIPT = HERE.parents[1] / "visualization" / "src" / "make_viz.py"
LOCK = threading.Lock()
META = {"source", "confidence", "evidence", "status", "run_id", "articles", "reviewed_fix", "date_source", "unverified_attrs", "raw_predicates", "certainty"}
STEPS = [("wiki", "0. Chọn bài Wikipedia", True), ("expand", "1. Mở rộng graph nền", False), ("merge", "2. Duyệt gộp node", True), ("edges", "3. Duyệt cạnh mới", True), ("dup", "4. Duyệt trùng lặp", True), ("viz", "5. Xem graph", False)]
DUP_LISTS = {"nodes": ("dup_nodes.csv", ("keep_id", "drop_id")), "relations": ("dup_relations.csv", ("keep_type", "drop_type")), "edges": ("dup_edges.csv", ("keep_edge", "drop_edge"))}


# ---------- files ----------
def jload(p: Path, default=None):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def jsave(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def csv_load(p: Path) -> list[dict]:
    return list(csv.DictReader(p.open(encoding="utf-8-sig"))) if p.exists() else []


def csv_save(p: Path, rows: list[dict]) -> None:
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def edge_key(s: str, r: str, o: str, title: str = "") -> str:
    return "|".join((s, r, o, title or ""))


# ---------- items of each review list ----------
def wiki_items() -> list[dict]:
    dec = jload(WIKI_DEC, {})
    return [{**c, "decision": dec.get(c["id"], {}).get("decision", "")} for c in jload(P["wiki"], [])]


def merge_items() -> list[dict]:
    return [{**r, "id": f"{r['keep_id']}>{r['drop_id']}"} for r in csv_load(P["expanded"] / "merge_review.csv")]


def dup_items(which: str) -> list[dict]:
    f, (a, b) = DUP_LISTS[which]
    return [{**r, "id": f"{r[a]}>{r[b]}"} for r in csv_load(P["dup"] / f) if "empty" not in r]


def edge_items() -> list[dict]:
    g = P["merged"]
    if not (g / "relationships.json").exists():
        return []
    nodes = {n["id"]: n for n in jload(g / "nodes.json")}
    saved = jload(REV / "edge_decisions.json", {})
    out = []
    for r in jload(g / "relationships.json"):
        if not r["id"].startswith("kg_"):
            continue
        pr, s, o = r["properties"], nodes[r["start"]], nodes[r["end"]]
        title = pr.get("title", "")
        k = edge_key(s["properties"]["name"], r["type"], o["properties"]["name"], title)
        d = saved.get(k, {})
        out.append({"id": k, "edge": r["id"], "s": s["properties"]["name"], "s_label": s["labels"][0], "s_new": s["id"].startswith("kg:"), "r": r["type"],
                    "o": o["properties"]["name"], "o_label": o["labels"][0], "o_new": o["id"].startswith("kg:"), "status": pr.get("status", ""),
                    "attrs": {a: v for a, v in pr.items() if a not in META}, "unverified": pr.get("unverified_attrs", ""), "evidence": pr.get("evidence", ""),
                    "articles": pr.get("articles", ""), "decision": d.get("decision", ""), "reason": d.get("reason", ""), "bad_attr": d.get("bad_attr", ""), "note": d.get("note", "")})
    return out


def items(step: str, which: str = "") -> list[dict]:
    return {"wiki": wiki_items, "merge": merge_items, "edges": edge_items}[step]() if step in ("wiki", "merge", "edges") else dup_items(which or "nodes")


# ---------- saving a decision ----------
def decide(step: str, which: str, id_: str, body: dict) -> dict:
    d = (body.get("decision") or "").strip().lower()
    ok = ("y", "n", "") if step in ("edges", "wiki") else ("y", "n", "s", "")
    if d not in ok:
        raise ValueError(f"decision must be one of {ok}")
    with LOCK:
        if step == "wiki":
            saved = jload(WIKI_DEC, {})
            saved.pop(id_, None)
            if d:
                saved[id_] = {"decision": d, "time": int(time.time())}
            jsave(WIKI_DEC, saved)
            return {"ok": True}
        if step == "edges":
            reason = body.get("reason", "") if d == "n" else ""
            if d == "n" and reason not in ("duplicate", "wrong_attribute", "wrong_content"):
                raise ValueError("n needs a reason: duplicate / wrong_attribute / wrong_content")
            if reason == "wrong_attribute" and not body.get("bad_attr"):
                raise ValueError("wrong_attribute needs the attribute name")
            saved = jload(REV / "edge_decisions.json", {})
            if d:
                saved[id_] = {"decision": d, "reason": reason, "bad_attr": body.get("bad_attr", "") if reason == "wrong_attribute" else "", "note": body.get("note", ""), "time": int(time.time())}
            else:
                saved.pop(id_, None)
            jsave(REV / "edge_decisions.json", saved)
            return {"ok": True}
        path, keys = (P["expanded"] / "merge_review.csv", ("keep_id", "drop_id")) if step == "merge" else (P["dup"] / DUP_LISTS[which][0], DUP_LISTS[which][1])
        rows = csv_load(path)
        hit = [r for r in rows if f"{r[keys[0]]}>{r[keys[1]]}" == id_]
        if not hit:
            raise KeyError(id_)
        hit[0]["decision"] = d
        csv_save(path, rows)
        return {"ok": True}


# ---------- status ----------
def digest(obj) -> str:
    return hashlib.md5(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:10]


def decisions_state(step: str) -> list[dict]:
    if step == "wiki":
        return [{"i": r["id"], "d": r["decision"]} for r in wiki_items()]
    if step == "merge":
        return [{"i": r["id"], "d": r["decision"]} for r in merge_items()]
    if step == "edges":
        return [{"i": r["id"], "d": r["decision"], "r": r["reason"], "b": r["bad_attr"]} for r in edge_items()]
    return [{"w": w, "i": r["id"], "d": r["decision"]} for w in DUP_LISTS for r in dup_items(w)]


def status() -> dict:
    applied = jload(REV / "applied.json", {})
    typed = len(list(OUT.glob("typedwide_*/raw.json")))
    ready = {"wiki": P["wiki"].exists(), "expand": (P["typed"] / "relationships.json").exists(), "merge": (P["expanded"] / "merge_review.csv").exists(), "edges": (P["merged"] / "relationships.json").exists(),
             "dup": (P["dup"] / "dup_nodes.csv").exists() and (P["reviewed"] / "relationships.json").exists(), "viz": (P["final"] / "relationships.json").exists()}
    res = {}
    for sid, title, human in STEPS:
        st = decisions_state(sid) if human and ready[sid] else []
        decided = sum(1 for x in st if x["d"])
        a = applied.get(sid)
        state = "blocked" if not ready[sid] else "new" if not a else "changed" if human and a["digest"] != digest(st) else "applied"
        res[sid] = {"title": title, "human": human, "state": state, "total": len(st), "decided": decided, "applied_at": a["time"] if a else None}
    keys = [x["profile_key"] for x in jload(P["articles"], [])]
    res["_extract"] = {"articles_done": typed, "waiting": [k for k in keys if not (OUT / f"typedwide_{k}" / "raw.json").exists()], "command": "python src/typed_extract.py <key> --wide   (rồi)   python src/combine_typed.py typedwide"}
    for l in DUP_LISTS:
        res.setdefault("_dup_counts", {})[l] = {"total": len(dup_items(l)), "decided": sum(1 for r in dup_items(l) if r["decision"])} if (P["dup"] / DUP_LISTS[l][0]).exists() else {"total": 0, "decided": 0}
    return res


# ---------- running steps ----------
def sh(*cmd: str) -> tuple[int, str]:
    script = str(SRC / cmd[0]) if cmd and cmd[0].endswith(".py") and not Path(cmd[0]).is_absolute() else cmd[0]
    p = subprocess.run([sys.executable, script, *cmd[1:]], cwd=HERE, capture_output=True, text=True, timeout=900)
    return p.returncode, f"$ python {' '.join(cmd)}\n{p.stdout}{p.stderr}"


def mark(step: str) -> None:
    a = jload(REV / "applied.json", {})
    a[step] = {"digest": digest(decisions_state(step)) if dict((s, h) for s, _, h in STEPS)[step] else "", "time": int(time.time())}
    order = [s for s, _, _ in STEPS]
    for later in order[order.index(step) + 1:] if step != "wiki" else []:   # everything after is stale now (new articles change nothing until they are extracted and combined)
        a.pop(later, None)
    jsave(REV / "applied.json", a)


def edge_rows_to_decisions() -> list[dict]:
    """review/edge_decisions.json -> output/review_decisions.json (what merge_expand.py and apply_reviews.py read). Old rows with another key stay."""
    saved, path = jload(REV / "edge_decisions.json", {}), OUT / "review_decisions.json"
    rows = {tuple(x["key"]) + (spec_tools.title_key(x.get("title") or "", x["o"]) if x["r"] == "holds_position" else "",): x for x in jload(path, [])}
    for k, v in saved.items():
        s, r, o, title = k.split("|", 3)
        rows[(fk.norm(s), r, fk.norm(o), spec_tools.title_key(title, o) if r == "holds_position" else "")] = {"s": s, "r": r, "o": o, "title": title, "decision": v["decision"], "reason": v["reason"],
                                                                                                          "bad_attr": v["bad_attr"], "key": [fk.norm(s), r, fk.norm(o)]}
    out = list(rows.values())
    jsave(path, out)
    return out


def save_merge_pairs(rows: list[dict]) -> None:
    """remember answered node pairs (a swapped pair is stored as y in the swapped direction) so a later propose pre-fills them"""
    f = OUT / "merge_decisions.csv"
    old = {(r["keep_id"], r["drop_id"]): r["decision"] for r in csv_load(f)}
    for r in rows:
        d = r["decision"].strip().lower()
        if d in ("y", "n"): old[(r["keep_id"], r["drop_id"])] = d
        elif d == "s": old[(r["drop_id"], r["keep_id"])] = "y"
    if old:
        csv_save(f, [{"keep_id": k, "drop_id": d, "decision": v} for (k, d), v in old.items()])


def run(step: str) -> dict:
    log = ""
    with LOCK:
        if step == "wiki":
            rc, log = sh("fetch_articles.py", "--approved", str(WIKI_DEC))
            if rc: return {"ok": False, "log": log}
        elif step == "expand":
            for cmd in (("merge_expand.py", "--kg", str(P["typed"]), "--out", str(P["expanded"])), ("dedup_review.py", "propose", "--graph", str(P["expanded"]))):
                rc, t = sh(*cmd); log += t
                if rc: return {"ok": False, "log": log}
        elif step == "merge":
            rows = csv_load(P["expanded"] / "merge_review.csv"); save_merge_pairs(rows)
            rc, log = sh("dedup_review.py", "apply", "--graph", str(P["expanded"]))
            if rc: return {"ok": False, "log": log}
        elif step == "edges":
            n = len(edge_rows_to_decisions()); log = f"{n} edge decisions written to output/review_decisions.json\n"
            rc, t = sh("apply_reviews.py", "--graph", str(P["merged"]), "--out", str(P["reviewed"])); log += t
            if rc: return {"ok": False, "log": log}
            rc, t = sh("dup_check.py", "--graph", str(P["reviewed"]), "--out", str(P["dup"]), "--decisions", str(OUT / "merge_decisions.csv"), "--what", "nodes,relations"); log += t
            if rc: return {"ok": False, "log": log}
        elif step == "dup":
            save_merge_pairs(csv_load(P["dup"] / "dup_nodes.csv"))
            rc, log = sh("dup_check.py", "apply", "--graph", str(P["reviewed"]), "--review", str(P["dup"]), "--out", str(P["final"]), "--decisions", str(OUT / "merge_decisions.csv"))
            if rc: return {"ok": False, "log": log}
        elif step == "viz":
            rc, log = sh(str(VIZ_SCRIPT), "--export-dir", str(P["final"]), "--out", str(P["viz"]), "--skip", "Address,Street")
            if rc: return {"ok": False, "log": log}
            P["viz"].write_text(P["viz"].read_text(encoding="utf-8").replace("Đồ thị nhánh Kinh tế", "Đồ thị cụm Vingroup"), encoding="utf-8")   # make_viz is shared with kg_rule: retitle only our copy
        else:
            raise KeyError(step)
        mark(step)
    return {"ok": True, "log": log}


# ---------- http ----------
class H(BaseHTTPRequestHandler):
    def send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8") -> None:
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)

    def js(self, obj, code: int = 200) -> None:
        self.send(code, json.dumps(obj, ensure_ascii=False).encode())

    def do_GET(self) -> None:
        u = urlparse(self.path); parts = [x for x in u.path.split("/") if x]
        q = dict(x.split("=", 1) for x in u.query.split("&") if "=" in x)
        try:
            if not parts:
                self.send(200, (HERE / "templates" / "review_ui.html").read_bytes(), "text/html; charset=utf-8")
            elif parts == ["api", "status"]:
                self.js(status())
            elif parts[:2] == ["api", "items"] and len(parts) == 3:
                self.js(items(parts[2], q.get("list", "")))
            elif parts == ["viz"] and P["viz"].exists():
                self.send(200, P["viz"].read_bytes(), "text/html; charset=utf-8")
            else:
                self.js({"error": "not found"}, 404)
        except Exception as e:
            self.js({"error": str(e)}, 500)

    def do_POST(self) -> None:
        parts = [x for x in urlparse(self.path).path.split("/") if x]
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if parts[:2] == ["api", "decide"]:
                self.js(decide(body["step"], body.get("list", ""), body["id"], body))
            elif parts[:2] == ["api", "run"] and len(parts) == 3:
                self.js(run(parts[2]))
            else:
                self.js({"error": "not found"}, 404)
        except (ValueError, KeyError) as e:
            self.js({"error": f"bad request: {e}"}, 400)
        except Exception as e:
            self.js({"error": str(e)}, 500)

    def log_message(self, *a) -> None:
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8780)
    a = ap.parse_args()
    print(f"Review UI: http://127.0.0.1:{a.port}")
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
