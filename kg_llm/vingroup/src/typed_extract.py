"""Typed relation extraction on top of kg-gen. Step 1 (entities) is kg-gen's own; step 2 is replaced:
 - the prompt is generated from relation_spec.json (definition, source/target types, direction hint, attributes, example)
 - the model must answer with a predicate from the spec's closed list, a verbatim evidence quote and attributes (title, role, since...)
 - code then fixes/validates direction by type signature, checks the quote against the source, cleans attributes.
Output = same files as filter_kggen (nodes.json / relationships.json) so merge_expand.py can use it."""
from __future__ import annotations
import argparse, hashlib, json, os, re, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from collections import Counter, defaultdict
from pathlib import Path

import litellm
from dotenv import load_dotenv
from kg_gen.steps._1_get_entities import get_entities

import filter_kggen as fk
import spec_tools

HERE = Path(__file__).resolve().parents[1]
usage = Counter()
WIDE = False   # --wide: list every plausible relation with a certainty flag, allow names outside the entity list when they appear verbatim in the text
KINDS = ["Person", "Organization", "Brand", "Project", "Facility", "Product", "Event", "Location", "Other"]


def retry(fn, *a, **k):
    for attempt in range(7):                       # the proxy sometimes drops the connection, returns 504 or says "overloaded": wait 10, 20 ... 60 s (a 40k-character article is ~20 calls, one failure must not kill it)
        try:
            return fn(*a, **k)
        except Exception:                           # noqa: BLE001
            if attempt == 6:
                raise
            time.sleep(10 * (attempt + 1))


CACHE: dict = {}
LOCK = threading.Lock()
CACHE_F: Path | None = None


def cached(parts: list, fn):
    """Every finished LLM answer is appended to a jsonl file: a run that dies (provider overload, session killed) is resumed by running the same command again."""
    k = hashlib.sha1(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if k not in CACHE:
        v = fn()
        with LOCK:
            CACHE[k] = v
            with CACHE_F.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"k": k, "v": v}, ensure_ascii=False) + "\n")
    return CACHE[k]


def respond(**k):
    last = None
    for attempt in range(7):                       # the proxy sometimes returns 504 on big prompts / is overloaded
        try:
            r = litellm.responses(**k)
            u = getattr(r, "usage", None)
            usage["in"] += getattr(u, "input_tokens", 0) or 0
            usage["out"] += getattr(u, "output_tokens", 0) or 0
            usage["calls"] += 1
            return r.output[-1].content[0].text
        except Exception as e:                      # noqa: BLE001
            last = e
            time.sleep(10 * (attempt + 1))
    raise last


def raw_sentences(text: str) -> list[str]:
    """Sentences with their ORIGINAL casing/punctuation (the model must see the real text; filter_kggen.sentences lowercases)."""
    return [x.strip() for x in re.split(r"(?<=[.!?;])\s+|\n+", text) if x.strip()]


def chunks(text: str, size: int) -> list[str]:
    out, cur = [], ""
    for s in raw_sentences(text):
        if cur and len(cur) + len(s) > size:
            out.append(cur); cur = ""
        cur += s + "\n"
    return out + ([cur] if cur.strip() else [])


WIDE_RULES = """10. `certainty`: `high` khi văn bản nêu thẳng quan hệ, đúng chiều, đúng kiểu; `low` khi còn nghi ngờ về chiều, kiểu hoặc chi tiết. Chỉ bỏ khi văn bản KHÔNG nêu quan hệ đó hoặc quan hệ chắc chắn sai.
11. "X là thương hiệu thuộc Y", "X thuộc công ty Y" với X là thương hiệu/chuỗi → (X, brand_of, Y). Chi nhánh/cửa hàng/văn phòng cụ thể của một chuỗi (có số, địa chỉ, tên phố) → (chi nhánh, branch_of, chuỗi) và (chi nhánh, located_in, địa danh) nếu có địa danh.
12. Chức vụ: mỗi chức danh của một người tại một tổ chức là MỘT quan hệ holds_position riêng với `title` đúng nguyên văn (Chủ tịch HĐQT, Tổng Giám đốc, Ủy viên HĐQT, Trưởng ban…). Một người giữ nhiều chức danh/nhiều tổ chức thì ra nhiều quan hệ; thêm since/until nếu văn bản nêu mốc thời gian; "nguyên …" nghĩa là đã thôi giữ chức.
13. produces chỉ dùng cho sản phẩm/dịch vụ/chương trình CÓ TÊN RIÊNG do tổ chức hoặc thương hiệu sản xuất, ra mắt hoặc cung cấp (ví dụ "FPT Play Box", "FPT Play IQ", "Shopping TV"). KHÔNG dùng cho gói cước, nhóm kênh, danh sách kênh, tính năng, số lượng ("200 kênh", "gói V.VIP", "Multi-audio"), mô tả chung chung, hay xe/thiết bị của bên khác."""


GENERIC_PRODUCT = re.compile(r"^(gói|goi|kênh|kenh|nhóm|nhom|tính năng|tinh nang|mục|muc|các|một|bộ sưu tập|\d)", re.I)


def nk(s: str) -> str:
    """Like filter_kggen.norm but KEEPS bracketed text: '(FPT Telecom)' in the source must match the name 'FPT Telecom'."""
    return fk.norm(s.replace("(", " ").replace(")", " "))


def system_prompt(spec: dict) -> str:
    rels = [r for r in spec["relations"] if r.get("extract", True) or r["name"] == "located_in"]
    lines = []
    for r in rels:
        attrs = ", ".join(f"{k}{' (BẮT BUỘC)' if v.get('required') else ''}" for k, v in r["attrs"].items()) or "không có"
        lines.append(f"- {r['name']} [{r['group']}] — {r['definition']}\n    subject ∈ {{{', '.join(r['from'])}}}; object ∈ {{{', '.join(r['to'])}}}\n"
                     f"    Chiều: {r.get('direction_hint', 'subject đứng ở đầu `from`, object ở đầu `to` như trên.')}\n    Thuộc tính: {attrs}. Ví dụ: {r['example']}")
    return f"""Bạn trích xuất quan hệ giữa các thực thể từ văn bản tiếng Việt để xây dựng đồ thị tri thức doanh nghiệp. {"Ưu tiên đồ thị SẠCH, ĐÚNG CHIỀU, TIN CẬY hơn là nhiều." if not WIDE else "Hãy trích ĐẦY ĐỦ mọi quan hệ mà văn bản nêu; độ chắc chắn được ghi ở `certainty`, người dùng sẽ duyệt sau."}

Mỗi thực thể trong danh sách có kèm kiểu: `Tên | Kiểu`. {"Chỉ dùng thực thể trong danh sách." if not WIDE else "Ưu tiên thực thể trong danh sách; được dùng thêm thực thể ngoài danh sách (công ty, người, chi nhánh, cửa hàng có địa chỉ, địa danh) NẾU tên đó xuất hiện NGUYÊN VĂN trong văn bản."}

## Các quan hệ được phép (danh sách đóng, dùng đúng tên, KHÔNG dùng tên chiều ngược)
{chr(10).join(lines)}

## Quy tắc
1. Chỉ trích xuất khi MỘT hoặc HAI câu liền nhau trong văn bản nêu rõ quan hệ; `evidence` là trích dẫn NGUYÊN VĂN câu đó, chứa cả hai thực thể (hoặc cách gọi của chúng).
2. Kiểu của subject và object PHẢI nằm trong chữ ký của quan hệ. Nếu không khớp thì không trích. Địa danh chỉ xuất hiện trong located_in.
3. Chiều: làm theo mục "Chiều" của từng quan hệ. Trước khi ghi, tự hỏi "subject có thực sự là bên đó không?".
4. `attributes`: điền chức danh, vai trò, thời gian (since/until, năm hoặc ngày đúng như văn bản), tỷ lệ, số tiền khi văn bản nêu; để trống nếu không có. Không bịa.
5. Không trích: giải thưởng, xếp hạng, doanh thu, số liệu, ngày tháng làm thực thể, ý kiến, câu phủ định, suy đoán.
6. `subject_kind`/`object_kind`: loại THẬT của từng đầu theo văn bản. Mạng/hệ thống công nghệ, tuyến cáp, ý tưởng, khái niệm, mục lục → `Other` (sẽ bị bỏ). Công ty/quỹ đầu tư là Organization dù tên có "Ventures", "Capital".
7. Câu nói về MỘT cửa hàng/cơ sở cụ thể (có số nhà, địa chỉ) thì không gắn quan hệ đó cho cả chuỗi/thương hiệu.
8. Số tiền/tỷ lệ chung cho nhiều bên chỉ ghi khi con số nằm đúng trong câu bằng chứng của quan hệ đó; không sao chép cho bên khác.
9. Danh sách nhiều người: mỗi chức danh thuộc về người đứng ĐÚNG dòng đó, không lấy chức danh của dòng trên/dưới.
{"10. Không chắc → bỏ. Một thực thể không có quan hệ hợp lệ thì để cô lập." if not WIDE else WIDE_RULES}"""


def schema_for(spec: dict, entities: list[str]) -> dict:
    preds = [r["name"] for r in spec["relations"] if r.get("extract", True) or r["name"] == "located_in"]
    attr_names = sorted({k for r in spec["relations"] for k in r["attrs"]})
    item = {"type": "object", "additionalProperties": False, "required": ["subject", "predicate", "object", "attributes", "evidence", "subject_kind", "object_kind"] + (["certainty"] if WIDE else []),
            "properties": {"subject": {"type": "string", **({} if WIDE else {"enum": entities})}, "predicate": {"type": "string", "enum": preds},
                           "object": {"type": "string", **({} if WIDE else {"enum": entities})}, "evidence": {"type": "string"},
                           **({"certainty": {"type": "string", "enum": ["high", "low"]}} if WIDE else {}),
                           "subject_kind": {"type": "string", "enum": KINDS}, "object_kind": {"type": "string", "enum": KINDS},
                           "attributes": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["name", "value"],
                                          "properties": {"name": {"type": "string", "enum": attr_names}, "value": {"type": "string"}}}}}}
    return {"type": "object", "additionalProperties": False, "required": ["relations"], "properties": {"relations": {"type": "array", "items": item}}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("key", nargs="?", default="vingroup")
    ap.add_argument("--chunk-size", type=int, default=2000)
    ap.add_argument("--base-nodes", default=str(HERE / "data" / "vingroup_nodes.json"))
    ap.add_argument("--out", default="")
    ap.add_argument("--wide", action="store_true")
    ap.add_argument("--workers", type=int, default=4, help="chunks sent to the LLM at the same time")
    a = ap.parse_args()
    global WIDE
    WIDE = a.wide
    load_dotenv(HERE.parent / "kg-gen" / ".env")
    model, key_ = os.getenv("LLM_MODEL"), os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    base, temp = os.getenv("BASE_URL"), float(os.getenv("LLM_TEMPERATURE", "1.0"))
    spec = spec_tools.load_spec()
    art = next(x for x in json.loads((HERE / "data/vingroup_wikidata_articles.json").read_text(encoding="utf-8")) if x["profile_key"] == a.key)
    places = fk.official_places(HERE.parents[1] / "shared" / "gazetteer" / "vn_admin")
    known = {}                                      # types from the existing rule-built graph win over rule inference
    for n in json.loads(Path(a.base_nodes).read_text(encoding="utf-8")):
        if n["labels"][0] in ("Organization", "Location", "Person", "Project", "Facility", "Event"):
            known.setdefault(fk.norm(n["properties"].get("name", "")), n["labels"][0])
    sysmsg = system_prompt(spec)
    global CACHE_F
    CACHE_F = HERE / "output" / f".llm_cache_{a.key}.jsonl"
    CACHE_F.parent.mkdir(exist_ok=True)
    if CACHE_F.exists():
        CACHE.update({r["k"]: r["v"] for r in map(json.loads, CACHE_F.read_text(encoding="utf-8").splitlines()) if r})
    raw, edges, drop = [], {}, Counter()
    surface = defaultdict(Counter)
    parts = chunks(art["text"], a.chunk_size)
    def ask(ic):                                    # the two LLM calls for one chunk; chunks are independent, so they run in parallel
        i, ch = ic
        ents = list(dict.fromkeys(e.strip() for e in cached(["ents", model, ch], lambda: retry(get_entities, ch, use_litellm_prompt=True, model=model, api_key=key_, api_base=base, temperature=temp)) if e and e.strip() and not e.strip().endswith(":")))
        types = {e: known.get(fk.norm(e)) or fk.infer_type(e, fk.norm(e), places) for e in ents}
        if len(ents) < 2:
            return None
        user = "<entities>\n" + "\n".join(f"{e} | {types[e]}" for e in ents) + f"\n</entities>\n\n<text>\n{ch}\n</text>"
        out = cached(["rel", model, sysmsg, user], lambda: respond(model=model, input=[{"role": "system", "content": sysmsg}, {"role": "user", "content": user}], temperature=temp, api_key=key_, api_base=base,
                     text={"format": {"type": "json_schema", "name": "typed_relations", "schema": schema_for(spec, ents), "strict": True}}))
        print(f"chunk {i + 1}/{len(parts)} done ({len(CACHE)} answers cached)", file=sys.stderr, flush=True)
        return out

    with ThreadPoolExecutor(a.workers) as ex:
        answers = list(ex.map(ask, enumerate(parts)))
    for i, (ch, out) in enumerate(zip(parts, answers)):
        if out is None:
            continue
        for r in json.loads(out).get("relations", []):
            raw.append({**r, "chunk": i})
            s, o = r["subject"], r["object"]
            ks, ko = fk.norm(s), fk.norm(o)
            if ks == ko:
                drop["self_loop"] += 1; continue
            if WIDE and not all(f" {k} " in f" {nk(ch)} " for k in (ks, ko)):
                drop["name_not_in_text"] += 1; continue
            ev = nk(r["evidence"])
            sents = [nk(x) for x in raw_sentences(ch)]
            at = next((j for j, x in enumerate(sents) if ev and ev in x), None)       # evidence must be (part of) a real sentence
            if at is None:
                drop["evidence_not_verbatim"] += 1; continue
            near = " " + " ".join(sents[max(0, at - 1):at + 2]) + " "                  # both entities within the evidence sentence +-1
            held = f" {sents[at]} "
            if not (f" {ks} " in near and f" {ko} " in near) or not (f" {ks} " in held or f" {ko} " in held):
                drop["entities_not_near_evidence"] += 1; continue
            if "Other" in (r["subject_kind"], r["object_kind"]):
                drop["entity_is_not_a_node_type"] += 1; continue
            ts = known.get(ks) or r["subject_kind"]                                   # old graph's type wins, then the model's reading, rule guess only as the prompt hint
            to = known.get(ko) or r["object_kind"]
            if r["predicate"] == "produces" and GENERIC_PRODUCT.match(o.strip()):
                drop["produces_object_is_generic"] += 1; continue
            if known.get(ks) in ("Organization", "Brand") and r["subject_kind"] in ("Organization", "Brand"):
                ts = r["subject_kind"]                                                # Organization vs Brand is fuzzy in the old graph: the sentence ("là thương hiệu của") decides
            if known.get(ko) in ("Organization", "Brand") and r["object_kind"] in ("Organization", "Brand"):
                to = r["object_kind"]
            n = spec_tools.normalize(spec, r["predicate"], ks, ko, {ks: ts, ko: to})
            if not n["ok"]:
                drop[n["why"]] += 1; continue
            if n["s"] != ks:
                drop["direction_fixed_by_code"] += 1; s, o = o, s
            ks, ko, rel = n["s"], n["o"], n["rel"]
            av = {x["name"]: x["value"].strip() for x in r["attributes"] if x["value"].strip()}
            if av.get("title") and not av.get("former") and spec_tools.is_former(av["title"], r["evidence"]):
                av["former"] = "true"
            if av.get("title", "").lower().startswith("nguyên "):                       # "nguyên Tổng giám đốc" = former holder
                av["title"], av["former"] = av["title"][7:].strip(), "true"
            unverified = [k for k, v in av.items() if k in ("share_pct", "amount", "date", "since", "until") and fk.norm(v) not in (held if k in ("share_pct", "amount") else near)]
            for k in unverified:                                                       # a number/date that is not in the evidence is not trusted
                av.pop(k)
            attrs, missing = spec_tools.clean_attrs(spec, rel, av)
            if av.get("former"):
                attrs["former"] = "true"
            surface[ks][s] += 1; surface[ko][o] += 1
            e = edges.setdefault((ks, rel, ko, attrs.get("title", "") if WIDE and rel == "holds_position" else ""), {"evidence": r["evidence"], "attrs": {}, "missing": set(), "amb": False, "n": 0})
            e["n"] += 1; e["unv"] = e.get("unv", set()) | set(unverified); e["attrs"].update(attrs); e["missing"] |= set(missing); e["amb"] |= n["ambiguous"] or r.get("certainty") == "low"
    name = {k: c.most_common(1)[0][0] for k, c in surface.items()}
    rels = [{"start": s, "type": r, "end": o, "properties": {
        "source": "kg-gen-typed", "status": "candidate" if (e["amb"] or e["missing"] or e.get("unv")) else "accepted", "confidence": 0.7 if not (e["amb"] or e["missing"] or e.get("unv")) else 0.5,
        "evidence": e["evidence"], **e["attrs"], **({"missing_required": sorted(e["missing"])} if e["missing"] else {}), **({"unverified_attrs": sorted(e["unv"])} if e.get("unv") else {})}} for (s, r, o, _t), e in edges.items()]
    used = {x for r in rels for x in (r["start"], r["end"])}
    nodes = [{"id": k, "name": name[k], "aliases": sorted(set(surface[k]) - {name[k]}), "attrs": {}} for k in name if k in used]
    out = Path(a.out or HERE / "output" / f"{'typedwide' if WIDE else 'typed'}_{a.key}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "raw.json").write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "nodes.json").write_text(json.dumps(nodes, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "relationships.json").write_text(json.dumps(rels, ensure_ascii=False, indent=1), encoding="utf-8")
    rep = {"raw_relations": len(raw), "edges": len(rels), "nodes": len(nodes), "dropped": drop, "by_type": Counter(r["type"] for r in rels),
           "status": Counter(r["properties"]["status"] for r in rels), "tokens": dict(usage)}
    (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
