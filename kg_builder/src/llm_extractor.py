"""Controlled Opt-in LLM Relationship Extractor with 5 Anti-Hallucination & Cost Safeguards.

Safeguards implemented:
1. Context Starvation Guard: Refuses records without rich text (`len(description) >= min_chars`).
2. Closed-Schema Prompting: Constrains output strictly to node labels & relationship types in `ontology.json`.
3. Verbatim Quote Grounding: Rejects any extracted edge whose `evidence_quote` is not a literal substring of the input text.
4. SHA-256 Disk Cache: Prevents duplicate token spend and guarantees deterministic re-runs.
5. Budget Cap & Confidence Thresholding: Enforces `--llm-max-records` and downgrades `< 0.80` edges to `candidate`.
"""
import hashlib
import json
import os
import urllib.request
from collections import Counter

from ner_gazetteer import key, nfc, slug


class ControlledLLMExtractor:
    def __init__(
        self,
        ontology_spec: dict,
        api_base: str | None = None,
        api_key: str | None = None,
        model: str = "gpt-4o-mini",
        cache_path: str | None = None,
        max_records: int = 100,
        min_chars: int = 60,
        mock_fn=None,
    ):
        self.allowed_labels = sorted(n["id"] for n in ontology_spec["nodes"] if n["domain"] != "shared")
        self.allowed_rels = sorted(
            r["type"] for r in ontology_spec["relationships"] if "llm" in r.get("allowed_sources", [])
        )
        self.api_base = (api_base or os.getenv("LLM_API_BASE") or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key or os.getenv("LLM_API_KEY") or ""
        self.model = model
        self.cache_path = cache_path
        self.max_records = max_records
        self.min_chars = min_chars
        self.mock_fn = mock_fn
        self.stats = Counter()
        self.cache = {}
        if cache_path and os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        row = json.loads(line)
                        self.cache[row["hash"]] = row["response"]

    def _build_prompt(self, entity_name: str, entity_label: str, description: str) -> str:
        return (
            "Trích xuất các mối quan hệ có thật trong đoạn mô tả dưới đây theo JSON schema đóng.\n"
            f"Thực thể gốc: {entity_name} (Label: {entity_label})\n"
            f"Allowed Target Labels: {', '.join(self.allowed_labels)}\n"
            f"Allowed Relationship Types: {', '.join(self.allowed_rels)}\n"
            "YÊU CẦU BẮT BUỘC:\n"
            "1. KHÔNG suy diễn ngoài văn bản. Mỗi cạnh phải trích nguyên văn `evidence_quote` xuất hiện trong Mô tả.\n"
            "2. Trả về JSON dạng: {\"relations\": [{\"direction\": \"out|in\", \"rel_type\": \"...\", "
            "\"other_name\": \"...\", \"other_label\": \"...\", \"role\": null, \"confidence\": 0.85, "
            "\"evidence_quote\": \"...\"}]}\n\n"
            f"Mô tả:\n{description}"
        )

    @staticmethod
    def _is_verbatim_grounded(quote: str, text: str) -> bool:
        q = " ".join(nfc(quote or "").casefold().split())
        t = " ".join(nfc(text or "").casefold().split())
        return len(q) >= 10 and q in t

    def _call_api(self, prompt: str) -> dict:
        if self.mock_fn is not None:
            return self.mock_fn(prompt)
        if not self.api_key:
            raise RuntimeError("LLM_API_KEY is required when --enable-llm is active without a mock_fn.")
        payload = json.dumps({
            "model": self.model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "You are a strict Knowledge Graph relation extraction engine. Output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.api_base}/chat/completions",
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = body["choices"][0]["message"]["content"]
        return json.loads(content)

    def extract_for_entity(self, entity_id: str, entity_label: str, entity_name: str, description: str) -> dict:
        """Extracts and validates grounded triples for a single entity description."""
        out = {"nodes": [], "edges": []}
        text = (description or "").strip()
        if len(text) < self.min_chars:
            self.stats["skipped_short_or_empty_text"] += 1
            return out
        if self.stats["api_or_cache_processed"] >= self.max_records:
            self.stats["skipped_budget_cap"] += 1
            return out

        h = hashlib.sha256(f"{self.model}|{entity_name}|{entity_label}|{text}".encode("utf-8")).hexdigest()
        if h in self.cache:
            raw = self.cache[h]
            self.stats["cache_hits"] += 1
        else:
            prompt = self._build_prompt(entity_name, entity_label, text)
            try:
                raw = self._call_api(prompt)
                self.stats["api_calls"] += 1
            except Exception:
                self.stats["api_errors"] += 1
                return out
            self.cache[h] = raw
            if self.cache_path:
                os.makedirs(os.path.dirname(os.path.abspath(self.cache_path)), exist_ok=True)
                with open(self.cache_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"hash": h, "response": raw}, ensure_ascii=False) + "\n")

        self.stats["api_or_cache_processed"] += 1
        for item in (raw or {}).get("relations") or []:
            rel_type = item.get("rel_type")
            other_name = (item.get("other_name") or "").strip()
            other_label = item.get("other_label")
            quote = item.get("evidence_quote") or ""
            if rel_type not in self.allowed_rels or other_label not in self.allowed_labels or not other_name:
                self.stats["rejected_schema_violation"] += 1
                continue
            if not self._is_verbatim_grounded(quote, text):
                self.stats["rejected_hallucinated_quote"] += 1
                continue
            if key(other_name) == key(entity_name):
                self.stats["rejected_self_reference"] += 1
                continue

            prefix = other_label.lower()[:4]
            oid = f"{prefix}:{slug(other_name)}"
            out["nodes"].append({"id": oid, "label": other_label, "name": other_name, "props": {}})
            conf = round(min(0.85, max(0.4, float(item.get("confidence") or 0.7))), 3)
            status = "accepted" if conf >= 0.80 else "candidate"
            src, dst = (entity_id, oid) if item.get("direction", "out") == "out" else (oid, entity_id)
            props = {"status": status}
            if item.get("role"):
                props["role"] = str(item["role"]).strip()
            out["edges"].append({
                "from": src,
                "type": rel_type,
                "to": dst,
                "source": "llm",
                "confidence": conf,
                "evidence": quote[:200],
                "props": props,
            })
            self.stats["accepted_grounded_triples"] += 1

        return out
