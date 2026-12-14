"""Execution-accuracy benchmark of text2cypher against hand-written gold Cypher.

  python eval/scripts/t2c_eval.py --gold eval/datasets/t2c_multihop.jsonl
Writes eval/reports/<gold>_report.json.
"""
import argparse
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(EVAL_DIR), "src"))
from text2cypher import Gazetteer, answer, run, text2cypher  # noqa: E402


def same(kind, gold, got):
    if not gold:
        return not got or got[0].get("so_luong") == 0
    if kind == "count":
        return bool(got) and got[0].get("so_luong") == gold[0]["so_luong"]
    if kind == "hops":
        return bool(got) and "chuoi_quan_he" in got[0] and len(got[0]["chuoi_quan_he"]) == gold[0]["hops"]
    if any("ten" not in r for r in got):
        return False
    if kind == "ordered":  # ties at the cut-off may be broken differently: compare counts + names above the cut
        g, o = [r["so_luong"] for r in gold], [r.get("so_luong") for r in got]
        if g != o:
            return False
        cut = min(g) if g else 0
        return {r["ten"] for r in gold if r["so_luong"] > cut} == {r["ten"] for r in got if r["so_luong"] > cut}
    return {r["ten"] for r in gold} == {r["ten"] for r in got}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", default=os.path.join(EVAL_DIR, "datasets", "t2c_gold.jsonl"))
    ap.add_argument("--uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7689"))
    ap.add_argument("--user", default=os.getenv("NEO4J_USER", "neo4j"))
    ap.add_argument("--password", default=os.getenv("NEO4J_PASSWORD", "kgpassword"))
    args = ap.parse_args()
    neo = (args.uri, args.user, args.password)
    gold = [json.loads(line) for line in open(args.gold, encoding="utf-8")]
    gaz = Gazetteer.from_export()
    items, lat = [], []
    for g in gold:
        g["rows"] = run(g["gold"], {}, *neo)
        item = {"id": g["id"], "type": g["type"], "q": g["q"]}
        try:
            t0 = time.time()
            res = text2cypher(g["q"], gaz)
            lat.append((time.time() - t0) * 1000)
            if g["cmp"] == "set" and "limit" in res["params"]:
                res["params"]["limit"] = 100000  # compare whole answer sets, not the first page
            got = answer(res, *neo)
            item.update(ok=same(g["cmp"], g["rows"], got), cypher=res["cypher"], retried=res.get("retried", False),
                        got=len(got), gold=len(g["rows"]))
        except Exception as e:  # a failed question scores 0; the run goes on
            item.update(ok=False, error=f"{type(e).__name__}: {e}")
        items.append(item)
        print(f"{g['id']:5} {g['type']:9} {'✓' if item['ok'] else '✗'}  {g['q']}")
    by_type = {}
    for it in items:
        by_type.setdefault(it["type"], []).append(it["ok"])
    report = {"n": len(items), "EA": round(sum(i["ok"] for i in items) / len(items), 3),
              "EA_by_type": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(by_type.items())},
              "t2c_ms_mean": round(statistics.mean(lat), 1) if lat else None,
              "t2c_ms_max": round(max(lat), 1) if lat else None, "items": items}
    print(f"\nEA={report['EA']:.1%}  by type={report['EA_by_type']}  "
          f"dịch câu: TB {report['t2c_ms_mean']} ms, max {report['t2c_ms_max']} ms")
    out_dir = os.path.join(EVAL_DIR, "reports")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, os.path.basename(args.gold).replace(".jsonl", "_report.json"))
    json.dump(report, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
