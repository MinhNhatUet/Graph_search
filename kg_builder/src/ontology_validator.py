"""Strict Ontology Validator enforcing schema, domain/range, cardinality, provenance, and DAG constraints."""
from collections import defaultdict
import json


class OntologyValidator:
    def __init__(self, ontology_path: str):
        with open(ontology_path, encoding="utf-8") as f:
            self.spec = json.load(f)
        self.node_specs = {n["id"]: n for n in self.spec["nodes"]}
        self.rel_specs = {r["type"]: r for r in self.spec["relationships"]}
        self.prov_spec = self.spec["provenance_schema"]
        self.allowed_sources = set(self.prov_spec["allowed_sources"])
        self.allowed_statuses = set(self.prov_spec["allowed_statuses"])

    def domain_of(self, label: str) -> str:
        if label not in self.node_specs:
            raise ValueError(f"Unknown node label: {label!r}")
        return self.node_specs[label]["domain"]

    def validate_node(self, node: dict) -> tuple[bool, str | None]:
        nid = node.get("id")
        labels = node.get("labels") or []
        props = node.get("properties") or {}
        if not nid or not labels:
            return False, "missing_id_or_labels"
        primary = labels[0]
        nspec = self.node_specs.get(primary)
        if not nspec:
            return False, f"unknown_node_label:{primary}"
        for req in nspec.get("required_props", []):
            if req == "id":
                continue
            if props.get(req) in (None, ""):
                return False, f"missing_node_prop:{primary}.{req}"
        return True, None

    def normalize_symmetric_endpoints(self, src: str, rel_type: str, dst: str) -> tuple[str, str]:
        rspec = self.rel_specs.get(rel_type)
        if rspec and rspec.get("symmetric") and src > dst:
            return dst, src
        return src, dst

    def validate_edge(self, src_node: dict | None, rel_type: str, dst_node: dict | None, props: dict) -> tuple[bool, str | None]:
        if src_node is None or dst_node is None:
            return False, "dangling_endpoint"
        rspec = self.rel_specs.get(rel_type)
        if not rspec:
            return False, f"unknown_relationship_type:{rel_type}"

        src_id, dst_id = src_node["id"], dst_node["id"]
        if rspec.get("no_self_loop", True) and src_id == dst_id:
            return False, "self_loop_forbidden"

        src_label = src_node["labels"][0]
        dst_label = dst_node["labels"][0]
        if src_label not in rspec["from"]:
            return False, f"invalid_domain:{src_label}_not_in_{rspec['from']}"
        if dst_label not in rspec["to"]:
            return False, f"invalid_range:{dst_label}_not_in_{rspec['to']}"

        for req in self.prov_spec["required"]:
            if props.get(req) in (None, ""):
                return False, f"missing_provenance:{req}"
        if props["source"] not in self.allowed_sources:
            return False, f"disallowed_provenance_source:{props['source']}"
        if props["source"] not in rspec["allowed_sources"]:
            return False, f"source_not_allowed_for_{rel_type}:{props['source']}"
        if props["status"] not in self.allowed_statuses:
            return False, f"invalid_status:{props['status']}"

        conf = props.get("confidence")
        if not isinstance(conf, (int, float)) or not (0.0 <= float(conf) <= 1.0):
            return False, f"invalid_confidence:{conf}"

        if "share_pct" in props and props["share_pct"] is not None:
            sp = float(props["share_pct"])
            if not (0.0 < sp <= 100.0):
                return False, f"invalid_share_pct:{sp}"

        for req_p in rspec.get("required_props", []):
            if props.get(req_p) in (None, ""):
                return False, f"missing_required_edge_prop:{rel_type}.{req_p}"

        return True, None

    def enforce_global_constraints(self, nodes: dict, edges: dict) -> list[dict]:
        """Enforces max_out_per_source and DAG acyclicity across the full edge map.
        Modifies `edges` in-place and returns a list of rejected edge records.
        """
        rejected = []

        # 1. Cardinality: max_out_per_source
        by_src_rel = defaultdict(list)
        for (s, t, d), p in list(edges.items()):
            rspec = self.rel_specs.get(t)
            if rspec and rspec.get("max_out_per_source") is not None:
                by_src_rel[(s, t)].append((d, p))

        level_rank = {"ward": 3, "district": 2, "province": 1, "country": 0}
        for (s, t), items in by_src_rel.items():
            max_out = self.rel_specs[t]["max_out_per_source"]
            if len(items) <= max_out:
                continue

            def rank_item(item):
                dst_id, prop = item
                status_score = 1 if prop.get("status") == "accepted" else 0
                granularity = 0
                if t in ("located_in", "held_in") and dst_id in nodes:
                    granularity = level_rank.get(nodes[dst_id]["properties"].get("level", ""), 0)
                return (status_score, granularity, float(prop.get("confidence", 0.0)), dst_id)

            items.sort(key=rank_item, reverse=True)
            for dst_id, prop in items[max_out:]:
                del edges[(s, t, dst_id)]
                rejected.append({
                    "start": s,
                    "type": t,
                    "end": dst_id,
                    "reason": f"exceeded_max_out_per_source:{max_out}",
                    "properties": prop,
                })

        # 2. Acyclicity (DAG check) for acyclic relationship types
        for rel_type, rspec in self.rel_specs.items():
            if not rspec.get("acyclic"):
                continue
            rel_edges = [(s, d, edges[(s, rel_type, d)]) for (s, t, d) in list(edges.keys()) if t == rel_type]
            if not rel_edges:
                continue
            # Insert edges from highest to lowest confidence, rejecting any edge that creates a path dst ->* src
            rel_edges.sort(key=lambda x: (x[2].get("status") == "accepted", float(x[2].get("confidence", 0.0))), reverse=True)
            adj = defaultdict(list)
            for s, d, prop in rel_edges:
                if self._can_reach(adj, d, s):
                    del edges[(s, rel_type, d)]
                    rejected.append({
                        "start": s,
                        "type": rel_type,
                        "end": d,
                        "reason": f"cycle_detected:{rel_type}",
                        "properties": prop,
                    })
                else:
                    adj[s].append(d)

        return rejected

    @staticmethod
    def _can_reach(adj: dict, start: str, target: str) -> bool:
        if start == target:
            return True
        stack = [start]
        visited = {start}
        while stack:
            curr = stack.pop()
            for nxt in adj.get(curr, ()):
                if nxt == target:
                    return True
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        return False
