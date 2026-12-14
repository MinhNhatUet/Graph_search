"""Everything that depends on relation_spec.json: prompt text, direction fixing, type/attribute validation. No LLM here."""
from __future__ import annotations

import json
import re
from pathlib import Path

SPEC_PATH = Path(__file__).resolve().parents[1] / "config" / "relation_spec.json"


def load_spec(path: Path = SPEC_PATH) -> dict:
    spec = json.loads(path.read_text(encoding="utf-8"))
    spec["by_name"] = {r["name"]: r for r in spec["relations"]}
    spec["by_inverse"] = {r["inverse"]: r for r in spec["relations"] if r["inverse"] != r["name"]}
    return spec


def allowed_for(spec: dict, types: set[str]) -> list[dict]:
    """Relations whose signature fits at least one ordered pair of the given node types (keeps the prompt short)."""
    return [r for r in spec["relations"] if any(a in r["from"] and b in r["to"] for a in types for b in types)]


def relation_prompt(spec: dict, rels: list[dict]) -> str:
    lines = []
    for r in rels:
        attrs = ", ".join(f"{k}{'*' if v.get('required') else ''}" for k, v in r["attrs"].items() if k not in ("since", "until")) or "-"
        lines.append(f"- {r['name']} [{r['group']}]: {r['definition']} Nguồn: {'/'.join(r['from'])}. Đích: {'/'.join(r['to'])}. "
                     f"Chiều ngược (KHÔNG dùng làm tên): {r['inverse']} = {r['inverse_definition']} Thuộc tính: {attrs}. Ví dụ: {r['example']}")
    return "\n".join(lines)


def normalize(spec: dict, rel: str, s: str, o: str, types: dict[str, str]) -> dict:
    """-> {"ok": True, "rel","s","o","fixed","ambiguous"} or {"ok": False, "why": ...}. Direction comes from the type signature."""
    swapped = False
    if rel in spec["by_inverse"]:                          # the model answered with the inverse name: swap and rename
        rel, s, o, swapped = spec["by_inverse"][rel]["name"], o, s, True
    r = spec["by_name"].get(rel)
    if r is None:
        return {"ok": False, "why": "relation_not_in_spec"}
    ts, to = types.get(s), types.get(o)
    if not ts or not to:
        return {"ok": False, "why": "untyped_entity"}
    if s == o:
        return {"ok": False, "why": "self_loop"}
    fwd = ts in r["from"] and to in r["to"]
    rev = to in r["from"] and ts in r["to"]
    if fwd and rev:                                         # same-type pair: the type cannot tell the direction
        return {"ok": True, "rel": rel, "s": s, "o": o, "fixed": swapped, "ambiguous": bool(r.get("needs_direction_check")) and not r.get("symmetric")}
    if fwd:
        return {"ok": True, "rel": rel, "s": s, "o": o, "fixed": swapped, "ambiguous": False}
    if rev:
        return {"ok": True, "rel": rel, "s": o, "o": s, "fixed": True, "ambiguous": False}
    return {"ok": False, "why": f"type_signature_violation:{ts}-{rel}-{to}"}


def clean_attrs(spec: dict, rel: str, attrs: dict) -> tuple[dict, list[str]]:
    """Keep only declared attributes; report missing required ones (the edge then stays a candidate)."""
    decl = {**spec["by_name"][rel]["attrs"]}
    kept = {k: v for k, v in attrs.items() if k in decl and v not in ("", None)}
    missing = [k for k, v in decl.items() if v.get("required") and k not in kept]
    return kept, missing


def find_cycles(edges: set[tuple[str, str, str]], rel: str) -> set[tuple[str, str, str]]:
    """Edges of `rel` that close a cycle (A->B and B->...->A): the whole cycle is contradictory, so all of it is returned."""
    adj: dict[str, set[str]] = {}
    for s, r, o in edges:
        if r == rel:
            adj.setdefault(s, set()).add(o)
    bad = set()
    for s in adj:
        seen, stack = set(), [*adj[s]]
        while stack:
            x = stack.pop()
            if x == s:
                bad.add(s)
                break
            if x not in seen:
                seen.add(x)
                stack.extend(adj.get(x, ()))
    return {e for e in edges if e[1] == rel and e[0] in bad and e[2] in bad}


def is_former(title: str, evidence: str) -> bool:
    """'nguyên Chủ tịch FPT Software' in the evidence = the title was held in the past."""
    t = re.escape(title.replace("HĐQT", "").strip()[:40])      # cut BEFORE escaping: cutting after can leave a lone backslash = invalid regex
    return bool(t) and bool(re.search(r"(?i)nguyên\s+" + t, evidence))


# ---- titles: one position = one edge ---------------------------------------------------------------------------------------------
_ABBR = {"hđqt": "hội đồng quản trị", "tgđ": "tổng giám đốc", "ptgđ": "phó tổng giám đốc"}
_STOP = {"công", "ty", "tnhh", "cổ", "phần", "cp", "của", "tập", "đoàn"}


def _tok(s: str) -> list[str]:
    return re.sub(r"[^\w\s]", " ", s.casefold()).split()


def clean_title(title: str, org: str) -> str:
    """'Tổng giám đốc FPT' at FPT -> 'Tổng giám đốc': drop trailing words that only repeat the organisation's name."""
    drop = set(_tok(org)) | _STOP
    words = title.split()
    while len(words) > 1 and _tok(words[-1]) and all(t in drop for t in _tok(words[-1])):
        words.pop()
    return " ".join(words)


def title_key(title: str, org: str) -> str:
    t = clean_title(re.sub(r"(?i)^nguyên\s+", "", title.strip()), org)
    return " ".join(_ABBR.get(w, w) for w in _tok(t)).replace("hđqt", "hội đồng quản trị")


# ---- direction from the sentence itself ------------------------------------------------------------------------------------------
# Each cue says who acts. ACTIVE: the first-mentioned party is the actor ("A đầu tư vào B"); PASSIVE: it is the target ("B được A đầu tư").
_CUES = {
    "invests_in": ([r"đầu tư (chiến lược )?(vào|thêm vào)", r"rót vốn (vào|cho)", r"góp vốn (vào|cho)"], [r"nhận (được )?(khoản )?đầu tư", r"được .{0,40}đầu tư", r"nhận vốn"]),
    "acquired": ([r"mua lại", r"thâu tóm", r"mua (toàn bộ|\d+%|phần)", r"sáp nhập"], [r"bị .{0,40}(mua|thâu tóm)", r"được .{0,40}mua lại"]),
    "owns": ([r"sở hữu", r"nắm (giữ )?\d*%?", r"mua (\d+%|cổ phần)"], [r"thuộc sở hữu", r"được .{0,30}sở hữu"]),
    "subsidiary_of": ([r"có công ty con", r"sở hữu", r"thành lập (công ty|trường|đơn vị)"], [r"là (công ty|đơn vị) (con|thành viên|trực thuộc) (của)?", r"trực thuộc", r"thuộc (tập đoàn|công ty)", r"thành viên (của )?(tập đoàn|công ty)"]),
    "founded_by": ([r"thành lập", r"sáng lập", r"thành viên sáng lập"], [r"do .{0,40}(thành lập|sáng lập)", r"được thành lập bởi"]),
}
# for founded_by/subsidiary_of the edge points from the founded/child to the founder/parent, so "actor first" means the OBJECT comes first
_EDGE_POINTS_TO_ACTOR = {"founded_by", "subsidiary_of"}


def direction_from_text(rel: str, subj: str, obj: str, evidence: str) -> str | None:
    """'ok' | 'reversed' | None (no usable cue). Only looks at the text between the two names."""
    if rel not in _CUES:
        return None
    ev = " ".join(re.sub(r"[^\w\s%]", " ", evidence.casefold()).split())
    s, o = " ".join(_tok(subj)), " ".join(_tok(obj))
    if not s or not o:
        return None
    hit = lambda x: [m.start() for m in re.finditer(r"(?<!\w)" + re.escape(x) + r"(?!\w)", ev)]
    hs, ho = hit(s), hit(o)
    if len(hs) != 1 or len(ho) != 1:                       # a name that appears twice (or inside the other's long name) = we cannot tell who comes first
        return None
    si, oi = hs[0], ho[0]
    first_is_subj = si < oi
    a, b = (si, oi) if first_is_subj else (oi, si)
    seg = ev[a:b + len(o if first_is_subj else s)]
    active, passive = _CUES[rel]
    pas = any(re.search(p, ev[a:]) for p in passive)      # passive verb can follow both names: "B được A đầu tư"
    act = any(re.search(p, seg) for p in active) and not pas
    if not act and not pas:
        return None
    first_is_actor = act                                   # active cue: first party acts; passive cue: first party is the target
    subj_is_actor = first_is_actor == first_is_subj
    want_subj_actor = rel not in _EDGE_POINTS_TO_ACTOR
    return "ok" if subj_is_actor == want_subj_actor else "reversed"


_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}|[Tt]háng\s+\d{1,2}(?:\s+năm|/)\s*\d{4}|[Nn]ăm\s+\d{4}")


def single_date(evidence: str) -> str | None:
    """The date of an event (founded, acquired, invested) when the evidence holds exactly one. Never used for since/until: a date in a
    sentence about a position or a partnership is when the event was REPORTED, not necessarily when the relation started (the human rejected that twice)."""
    found = {d.strip() for d in _DATE.findall(evidence)}
    return found.pop() if len(found) == 1 else None
