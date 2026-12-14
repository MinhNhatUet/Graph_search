"""Run kg-gen workflows on the extracted & matched FPT graph cluster."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
KG_GEN_SRC = ROOT / "kg-gen" / "src"
DATA_DIR = HERE / "data"
OUT_DIR = HERE / "output"


def _load_kggen_viz_modules():
    """Load kg_gen.models and kg_gen.utils.visualize_kg without requiring heavy LLM/ML deps."""
    try:
        sys.path.insert(0, str(KG_GEN_SRC))
        from kg_gen.models import Graph  # type: ignore
        from kg_gen.utils.visualize_kg import visualize  # type: ignore
        return Graph, visualize, True
    except ImportError:
        # Register lightweight stub packages so models.py and visualize_kg.py can load standalone
        pkg = types.ModuleType("kg_gen")
        pkg.__path__ = [str(KG_GEN_SRC / "kg_gen")]
        sys.modules["kg_gen"] = pkg

        utils_pkg = types.ModuleType("kg_gen.utils")
        utils_pkg.__path__ = [str(KG_GEN_SRC / "kg_gen" / "utils")]
        sys.modules["kg_gen.utils"] = utils_pkg

        models_spec = importlib.util.spec_from_file_location(
            "kg_gen.models", KG_GEN_SRC / "kg_gen" / "models.py"
        )
        models_mod = importlib.util.module_from_spec(models_spec)
        sys.modules["kg_gen.models"] = models_mod
        assert models_spec and models_spec.loader
        models_spec.loader.exec_module(models_mod)

        viz_spec = importlib.util.spec_from_file_location(
            "kg_gen.utils.visualize_kg", KG_GEN_SRC / "kg_gen" / "utils" / "visualize_kg.py"
        )
        viz_mod = importlib.util.module_from_spec(viz_spec)
        sys.modules["kg_gen.utils.visualize_kg"] = viz_mod
        assert viz_spec and viz_spec.loader
        viz_spec.loader.exec_module(viz_mod)

        return models_mod.Graph, viz_mod.visualize, False


def main() -> None:
    parser = argparse.ArgumentParser(description="Test kg-gen using the FPT cluster graph as input.")
    parser.add_argument(
        "--graph",
        default=str(DATA_DIR / "fpt_kggen_core_graph.json"),
        help="Path to kg-gen Graph JSON input (default: data/fpt_kggen_core_graph.json)",
    )
    parser.add_argument(
        "--mode",
        choices=["viz", "dedup", "retrieve", "generate_aggregate"],
        default="viz",
        help="viz: render HTML with kg-gen visualizer; dedup/retrieve/generate_aggregate require full kg-gen deps",
    )
    parser.add_argument("--query", default="FPT Software AI và giáo dục", help="Query for retrieve mode")
    parser.add_argument("--model", default="openai/gpt-4o-mini", help="LiteLLM model for generate_aggregate mode")
    args = parser.parse_args()

    Graph, visualize, full_pkg_available = _load_kggen_viz_modules()
    graph = Graph.from_file(args.graph)
    graph.stats("Input FPT Graph")

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    if args.mode == "viz":
        out_html = OUT_DIR / "fpt_cluster_viz.html"
        visualize(graph, str(out_html), open_in_browser=False)
        print(f"Generated interactive kg-gen HTML visualization: {out_html}")
        return

    if not full_pkg_available:
        raise RuntimeError(
            "Full kg-gen dependencies (dspy, semhash, sentence-transformers, etc.) are not installed "
            "in the active Python environment. Install them with: pip install -e ./kg-gen"
        )

    from kg_gen import KGGen  # type: ignore
    from kg_gen.steps._3_deduplicate import DeduplicateMethod  # type: ignore

    if args.mode == "dedup":
        kg = KGGen()
        deduped = kg.deduplicate(graph, method=DeduplicateMethod.SEMHASH)
        deduped.stats("SemHash Deduplicated FPT Graph")
        out_json = OUT_DIR / "fpt_deduped_semhash.json"
        deduped.to_file(str(out_json))
        visualize(deduped, str(OUT_DIR / "fpt_deduped_semhash.html"), open_in_browser=False)
        print(f"Saved deduplicated graph to {out_json}")

    elif args.mode == "retrieve":
        kg = KGGen(retrieval_model="sentence-transformers/all-MiniLM-L6-v2")
        nx_graph = kg.to_nx(graph)
        node_embeds, _ = kg.generate_embeddings(nx_graph)
        top_nodes, context, context_text = kg.retrieve(
            query=args.query,
            node_embeddings=node_embeds,
            graph=nx_graph,
            k=8,
            verbose=True,
        )
        print("Top nodes:", top_nodes)
        print("Retrieved context count:", len(context))

    elif args.mode == "generate_aggregate":
        sample_text = (
            "FPT Corporation operates FPT Software, FPT Telecom, FPT Retail (FPT Shop and FPT Long Chau), "
            "and FPT Education (FPT University and FPT Polytechnic). FPT IS focuses on system integration."
        )
        kg = KGGen(model=args.model)
        new_graph = kg.generate(input_data=sample_text, context="FPT Group ecosystem")
        combined = kg.aggregate([graph, new_graph])
        combined.stats("Aggregated FPT Graph")
        out_json = OUT_DIR / "fpt_aggregated.json"
        combined.to_file(str(out_json))
        print(f"Saved aggregated graph to {out_json}")


if __name__ == "__main__":
    main()
