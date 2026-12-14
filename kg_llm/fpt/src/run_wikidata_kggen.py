"""Step 3: Run KGGen.generate() on the prepared FPT Wikidata/Wikipedia articles."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from kg_gen import Graph, KGGen
from kg_gen.steps._3_deduplicate import DeduplicateMethod

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
DATA_DIR = HERE / "data"
OUT_DIR = HERE / "output"
PER_ARTICLE_DIR = OUT_DIR / "per_article"


def load_config() -> dict:
    load_dotenv(ROOT / "kg-gen" / ".env")
    load_dotenv(ROOT / ".env")

    model = os.getenv("LLM_MODEL", "openai/gpt-4o-mini").strip()
    temp = float(os.getenv("LLM_TEMPERATURE", "0.0"))
    api_key = (
        os.getenv("LLM_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or os.getenv("GEMINI_API_KEY")
        or os.getenv("ANTHROPIC_API_KEY")
        or ""
    ).strip() or None
    api_base = (
        os.getenv("LLM_API_BASE")
        or os.getenv("OPENAI_API_BASE")
        or os.getenv("OPENAI_BASE_URL")
        or os.getenv("BASE_URL")
        or ""
    ).strip() or None
    return {
        "model": model,
        "temperature": temp,
        "api_key": api_key,
        "api_base": api_base,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run kg-gen on FPT Wikidata/Wikipedia articles.")
    parser.add_argument(
        "--articles",
        default=str(DATA_DIR / "fpt_wikidata_articles.json"),
        help="Path to prepared articles JSON",
    )
    parser.add_argument("--only", nargs="*", help="Subset of profile_keys to run (e.g. pilot)")
    parser.add_argument("--chunk-size", type=int, default=3500, help="Chunk size in characters")
    parser.add_argument("--model", default=None, help="Override LLM_MODEL from .env")
    parser.add_argument("--temperature", type=float, default=None, help="Override LLM_TEMPERATURE")
    parser.add_argument("--no-dspy", action="store_true", help="Use litellm.responses + prompts/*.txt directly")
    parser.add_argument("--no-dedup", action="store_true", help="Skip per-article SemHash deduplication")
    parser.add_argument("--skip-existing", action="store_true", help="Reuse cached per_article/*.json")
    parser.add_argument("--out-name", default="fpt_wikidata_kggen_raw.json", help="Combined output filename")
    args = parser.parse_args()

    cfg = load_config()
    model = args.model or cfg["model"]
    temperature = args.temperature if args.temperature is not None else cfg["temperature"]

    articles = json.loads(Path(args.articles).read_text(encoding="utf-8"))
    if args.only:
        wanted = set(args.only)
        articles = [a for a in articles if a["profile_key"] in wanted]

    if not articles:
        raise ValueError("No matching articles found to process.")

    PER_ARTICLE_DIR.mkdir(parents=True, exist_ok=True)

    kg = KGGen(
        model=model,
        temperature=temperature,
        api_key=cfg["api_key"],
        api_base=cfg["api_base"],
    )

    print(
        f"Running KGGen | model={model} | temp={temperature} | no_dspy={args.no_dspy} | "
        f"chunk_size={args.chunk_size} | articles={len(articles)}",
        flush=True,
    )

    graphs: list[Graph] = []
    run_log: list[dict] = []

    for idx, art in enumerate(articles, 1):
        pkey = art["profile_key"]
        art_out = PER_ARTICLE_DIR / f"{pkey}.json"

        if args.skip_existing and art_out.exists():
            g = Graph.from_file(str(art_out))
            graphs.append(g)
            print(
                f"[{idx}/{len(articles)}] CACHED {pkey}: "
                f"entities={len(g.entities)}, edges={len(g.edges)}, relations={len(g.relations)}",
                flush=True,
            )
            run_log.append(
                {
                    "profile_key": pkey,
                    "title": art["title"],
                    "cached": True,
                    "entities": len(g.entities),
                    "edges": len(g.edges),
                    "relations": len(g.relations),
                }
            )
            continue

        kg.reset_token_usage()
        t0 = time.time()
        g = kg.generate(
            input_data=art["text"],
            context=art["context"],
            chunk_size=args.chunk_size,
            deduplication_method=None if args.no_dedup else DeduplicateMethod.SEMHASH,
            no_dspy=args.no_dspy,
        )
        dt = round(time.time() - t0, 2)
        usage = kg.extract_token_usage_from_history()

        g.to_file(str(art_out))
        graphs.append(g)

        print(
            f"[{idx}/{len(articles)}] {pkey} ({art['char_len']} chars, {dt}s): "
            f"entities={len(g.entities)}, edges={len(g.edges)}, relations={len(g.relations)}, "
            f"tokens={usage['total_tokens']}",
            flush=True,
        )
        run_log.append(
            {
                "profile_key": pkey,
                "title": art["title"],
                "char_len": art["char_len"],
                "seconds": dt,
                "entities": len(g.entities),
                "edges": len(g.edges),
                "relations": len(g.relations),
                "token_usage": usage,
                "cached": False,
            }
        )

    combined = kg.aggregate(graphs)
    combined_path = OUT_DIR / args.out_name
    combined.to_file(str(combined_path))

    report = {
        "model": model,
        "temperature": temperature,
        "no_dspy": args.no_dspy,
        "chunk_size": args.chunk_size,
        "articles_processed": len(articles),
        "combined_stats": {
            "entities": len(combined.entities),
            "edges": len(combined.edges),
            "relations": len(combined.relations),
        },
        "total_tokens": sum(r.get("token_usage", {}).get("total_tokens", 0) for r in run_log),
        "per_article": run_log,
    }
    report_path = OUT_DIR / "fpt_wikidata_kggen_run_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== COMBINED RESULT ===")
    combined.stats("Combined FPT Wikidata Graph")
    print(f"Saved combined graph: {combined_path}")
    print(f"Saved run report: {report_path}")


if __name__ == "__main__":
    main()
