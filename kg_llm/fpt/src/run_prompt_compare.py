"""Run kg-gen on ONE article with a chosen prompt set and record tokens/time. Usage:
    KGGEN_PROMPTS_DIR=<dir> python run_prompt_compare.py <old|new> [profile_key]"""
import json, os, sys, time
from pathlib import Path
import litellm
from dotenv import load_dotenv
from kg_gen import KGGen
from kg_gen.steps._3_deduplicate import DeduplicateMethod

HERE = Path(__file__).resolve().parents[1]
tag, key = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "fpt_corp")
load_dotenv(HERE.parent / "kg-gen" / ".env")
usage = {"input": 0, "output": 0, "calls": 0}
_orig = litellm.responses


def counted(*a, **k):
    r = _orig(*a, **k)
    u = getattr(r, "usage", None)
    if u:
        usage["input"] += getattr(u, "input_tokens", 0) or 0
        usage["output"] += getattr(u, "output_tokens", 0) or 0
    usage["calls"] += 1
    return r


litellm.responses = counted
art = next(a for a in json.loads((HERE / "data/fpt_wikidata_articles.json").read_text(encoding="utf-8")) if a["profile_key"] == key)
kg = KGGen(model=os.getenv("LLM_MODEL"), temperature=float(os.getenv("LLM_TEMPERATURE", "1.0")),
           api_key=os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY"), api_base=os.getenv("BASE_URL"))
t0 = time.time()
g = kg.generate(input_data=art["text"], context=art["context"], chunk_size=2000, deduplication_method=DeduplicateMethod.SEMHASH, no_dspy=True)
out = HERE / "output" / f"compare_{tag}"
out.mkdir(parents=True, exist_ok=True)
g.to_file(str(out / f"{key}.json"))
(out / "run.json").write_text(json.dumps({**usage, "total": usage["input"] + usage["output"], "seconds": round(time.time() - t0, 1),
    "prompts_dir": os.environ.get("KGGEN_PROMPTS_DIR"), "model": os.getenv("LLM_MODEL")}, indent=1))
print(tag, usage, round(time.time() - t0, 1), len(g.entities), len(g.relations))
