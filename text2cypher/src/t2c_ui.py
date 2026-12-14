"""Local test UI for text2cypher: question -> Cypher + params -> rows from Neo4j.

  python src/t2c_ui.py            # then open http://127.0.0.1:8765
"""
import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from text2cypher import Gazetteer, answer, graph, text2cypher

PAGE = """<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8"><title>Text2Cypher tiếng Việt</title>
<style>
 body{font:15px system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#1f2937}
 h1{font-size:20px;margin:0 0 12px}
 form{display:flex;gap:8px}
 input[type=text]{flex:1;padding:10px 12px;font-size:16px;border:1px solid #cbd5e1;border-radius:8px}
 button{padding:10px 16px;font-size:15px;border:0;border-radius:8px;background:#2563eb;color:#fff;cursor:pointer}
 label{display:flex;align-items:center;gap:4px;white-space:nowrap}
 .ex{margin:10px 0 18px;display:flex;flex-wrap:wrap;gap:6px}
 .ex button{background:#eef2ff;color:#3730a3;padding:5px 10px;font-size:13px}
 pre{background:#0f172a;color:#e2e8f0;padding:12px;border-radius:8px;overflow:auto;white-space:pre-wrap}
 .meta{color:#64748b;font-size:13px;margin:6px 0}
 .err{background:#fef2f2;color:#991b1b;padding:10px;border-radius:8px}
 table{border-collapse:collapse;width:100%;font-size:14px}
 th,td{border-bottom:1px solid #e2e8f0;padding:6px 8px;text-align:left;vertical-align:top}
 th{background:#f8fafc;position:sticky;top:0}
 #gwrap{position:relative;border:1px solid #e2e8f0;border-radius:8px;background:#fbfdff}
 #gc{width:100%;height:560px;display:block;cursor:grab}
 #tip{position:absolute;pointer-events:none;background:#0f172a;color:#fff;font-size:12px;padding:4px 8px;border-radius:6px;display:none;max-width:360px}
 .legend{display:flex;flex-wrap:wrap;gap:10px;font-size:12px;color:#475569;margin:6px 0}
 .legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;vertical-align:middle}
</style></head><body>
<h1>Text2Cypher tiếng Việt (không LLM)</h1>
<form id="f">
 <input type="text" id="q" autofocus placeholder="Ví dụ: Có bao nhiêu cửa hàng Highlands Coffee ở Hà Nội?" aria-label="Câu hỏi">
 <label><input type="checkbox" id="run" checked> Chạy trên Neo4j</label>
 <button>Hỏi</button>
</form>
<div class="ex" id="ex"></div>
<div id="out"></div>
<div id="gsec" style="display:none">
 <div class="legend" id="legend"></div>
 <div id="gwrap"><canvas id="gc"></canvas><div id="tip"></div></div>
 <p class="meta">Kéo nút để sắp xếp · lăn chuột để phóng to · nút viền đậm là đáp án · rê chuột lên nút/cạnh để xem chi tiết</p>
</div>
<script>
const EX = ["Có bao nhiêu cửa hàng Highlands Coffee ở Hà Nội?", "thuong hieu nao co nhieu cua hang nhat",
 "Ai là chủ tịch Vingroup?", "Vingroup có những công ty con nào?", "Công ty mẹ của Vinhomes là công ty nào",
 "Top 5 tỉnh có nhiều khách sạn nhất", "Thương hiệu nào có trên 100 cửa hàng?",
 "Các thương hiệu không có cửa hàng ở Hà Nội", "Highlands Coffee thuộc tập đoàn nào?",
 "Các doanh nghiệp ngành logistics ở Hải Phòng", "Mối quan hệ giữa Phạm Nhật Vượng và Masan Group",
 "Sự kiện nào diễn ra ở Times City", "Vingroup là gì",
 "Tập đoàn nào sở hữu thương hiệu có cửa hàng ở Đà Nẵng?", "Liệt kê tất cả công ty con trực tiếp và gián tiếp của Vingroup",
 "Thương hiệu nào có cửa hàng ở Hà Nội nhưng không có cửa hàng ở Đà Nẵng?",
 "Những sự kiện nào diễn ra tại các dự án do công ty con của tập đoàn mà Phạm Nhật Vượng làm chủ tịch phát triển?",
 "Những tập đoàn nào có thương hiệu mở cửa hàng trong các dự án do công ty con của Vingroup phát triển?",
 "Ông Phạm Nhật Vượng giữ chức vụ tại tập đoàn nào, các công ty con của tập đoàn đó đã phát triển những dự án nào, và tại các dự án đó có những sự kiện gì?",
 "Top 3 trung tâm thương mại có nhiều cửa hàng của thương hiệu thuộc Golden Gate Group nhất"];
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
EX.forEach(t => { const b = document.createElement("button"); b.type = "button"; b.textContent = t;
  b.onclick = () => { $("q").value = t; ask(); }; $("ex").appendChild(b); });
$("f").onsubmit = e => { e.preventDefault(); ask(); };
async function ask() {
  const q = $("q").value.trim(); if (!q) return;
  $("out").innerHTML = '<p class="meta">Đang xử lý…</p>';
  const r = await (await fetch("/api/ask", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({question: q, run: $("run").checked})})).json();
  let h = "";
  if (r.cypher) h += `<p class="meta">intent: <b>${esc(r.intent)}</b> · dịch ${r.t2c_ms} ms` +
    (r.rows ? ` · Neo4j ${r.db_ms} ms · ${r.rows.length} dòng` : "") + `</p><pre>${esc(r.cypher)}</pre>` +
    `<p class="meta">params</p><pre>${esc(JSON.stringify(r.params, null, 1))}</pre>`;
  if (r.retried) h += '<p class="meta">0 dòng với chiều quan hệ đầu tiên → đã tự đảo chiều và chạy lại.</p>';
  if (r.error) h += `<div class="err">${esc(r.error)}</div>`;
  if (r.rows && r.rows.length) {
    const cols = Object.keys(r.rows[0]);
    h += "<table><tr>" + cols.map(c => `<th>${esc(c)}</th>`).join("") + "</tr>" +
      r.rows.map(row => "<tr>" + cols.map(c => `<td>${esc(typeof row[c] === "object" && row[c] !== null ?
        JSON.stringify(row[c]) : row[c])}</td>`).join("") + "</tr>").join("") + "</table>";
  } else if (r.rows) h += '<p class="meta">Không có kết quả.</p>';
  $("out").innerHTML = h;
  if (r.graph && r.graph.nodes.length) { $("gsec").style.display = ""; drawGraph(r.graph); }
  else $("gsec").style.display = "none";
}

// --- small force-directed graph on canvas (no external library) ---
const COLORS = {Person:"#d97706",Organization:"#2563eb",Brand:"#7c3aed",Project:"#0891b2",Facility:"#0d9488",
  Product:"#db2777",ProductionArea:"#65a30d",Event:"#059669",Location:"#6b7280",Address:"#94a3b8",
  Street:"#a8a29e",Category:"#ca8a04"};
let G = null, anim = 0;
function drawGraph(g) {
  const cv = $("gc"), dpr = devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  cv.width = W * dpr; cv.height = H * dpr;
  const byId = {};
  const nodes = g.nodes.map((n, i) => byId[n.id] = {...n, x: W/2 + Math.cos(i) * 120 * Math.random(),
    y: H/2 + Math.sin(i) * 120 * Math.random(), vx: 0, vy: 0});
  const edges = g.edges.filter(e => byId[e.from] && byId[e.to]).map(e => ({...e, s: byId[e.from], t: byId[e.to]}));
  G = {nodes, edges, view: {x: 0, y: 0, k: 1}, drag: null, hover: null};
  const used = [...new Set(nodes.map(n => n.label))];
  $("legend").innerHTML = used.map(l => `<span><i style="background:${COLORS[l]||'#334155'}"></i>${esc(l)} (${
    nodes.filter(n => n.label === l).length})</span>`).join("") + ` <span>· ${edges.length} cạnh</span>`;
  let ticks = 0; cancelAnimationFrame(anim);
  const step = () => {
    const alpha = Math.max(0.02, 1 - ticks / 300);
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j]; let dx = a.x - b.x, dy = a.y - b.y, d2 = dx*dx + dy*dy + 0.01;
      if (d2 > 90000) continue; const f = 900 / d2 * alpha;
      a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f;
    }
    for (const e of edges) { const dx = e.t.x - e.s.x, dy = e.t.y - e.s.y, d = Math.hypot(dx, dy) || 1,
      f = (d - 70) / d * 0.05 * alpha; e.s.vx += dx * f; e.s.vy += dy * f; e.t.vx -= dx * f; e.t.vy -= dy * f; }
    for (const n of nodes) { if (n === G.drag) continue;
      n.vx += (W/2 - n.x) * 0.004 * alpha; n.vy += (H/2 - n.y) * 0.004 * alpha;
      n.x += n.vx; n.y += n.vy; n.vx *= 0.6; n.vy *= 0.6; }
    paint(); if (++ticks < 400 || G.drag) anim = requestAnimationFrame(step);
  };
  G.kick = () => { ticks = Math.min(ticks, 250); cancelAnimationFrame(anim); anim = requestAnimationFrame(step); };
  step();
}
function paint() {
  const cv = $("gc"), c = cv.getContext("2d"), dpr = devicePixelRatio || 1, {x, y, k} = G.view;
  c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, cv.width, cv.height);
  c.translate(x, y); c.scale(k, k);
  const showEdgeText = G.edges.length <= 60;
  for (const e of G.edges) {
    const hot = G.hover && (G.hover === e || G.hover === e.s || G.hover === e.t);
    c.strokeStyle = hot ? "#0f172a" : "#cbd5e1"; c.lineWidth = hot ? 1.6 : 1;
    c.beginPath(); c.moveTo(e.s.x, e.s.y); c.lineTo(e.t.x, e.t.y); c.stroke();
    const dx = e.t.x - e.s.x, dy = e.t.y - e.s.y, d = Math.hypot(dx, dy) || 1, r = e.t.target ? 9 : 6;
    const ax = e.t.x - dx / d * r, ay = e.t.y - dy / d * r;  // arrow head at the end node
    c.fillStyle = c.strokeStyle; c.beginPath(); c.moveTo(ax, ay);
    c.lineTo(ax - dx/d*7 - dy/d*3.5, ay - dy/d*7 + dx/d*3.5); c.lineTo(ax - dx/d*7 + dy/d*3.5, ay - dy/d*7 - dx/d*3.5); c.fill();
    if (showEdgeText || hot) { c.fillStyle = "#64748b"; c.font = "9px system-ui";
      c.fillText(e.type, (e.s.x + e.t.x) / 2 + 3, (e.s.y + e.t.y) / 2 - 3); }
  }
  for (const n of G.nodes) {
    const r = n.target ? 9 : 6; c.fillStyle = COLORS[n.label] || "#334155";
    c.beginPath(); c.arc(n.x, n.y, r, 0, 7); c.fill();
    if (n.target) { c.strokeStyle = "#0f172a"; c.lineWidth = 2; c.stroke(); }
    if (n.target || G.hover === n || G.nodes.length <= 40) { c.fillStyle = "#1f2937"; c.font = "11px system-ui";
      c.fillText((n.name || "").slice(0, 38), n.x + r + 3, n.y + 4); }
  }
}
(() => {
  const cv = $("gc"), tip = $("tip");
  const world = ev => { const b = cv.getBoundingClientRect(), {x, y, k} = G.view;
    return [(ev.clientX - b.left - x) / k, (ev.clientY - b.top - y) / k]; };
  const pick = ev => { if (!G) return null; const [px, py] = world(ev);
    const n = G.nodes.find(n => Math.hypot(n.x - px, n.y - py) < 10); if (n) return n;
    return G.edges.find(e => { const dx = e.t.x - e.s.x, dy = e.t.y - e.s.y, L = dx*dx + dy*dy || 1,
      u = Math.max(0, Math.min(1, ((px - e.s.x) * dx + (py - e.s.y) * dy) / L));
      return Math.hypot(e.s.x + u * dx - px, e.s.y + u * dy - py) < 4; }) || null; };
  let pan = null;
  cv.onmousedown = ev => { const o = pick(ev); if (o && o.label !== undefined && !o.type) { G.drag = o; G.kick(); }
    else pan = [ev.clientX - G.view.x, ev.clientY - G.view.y]; };
  window.addEventListener("mouseup", () => { if (G) G.drag = null; pan = null; });
  cv.onmousemove = ev => { if (!G) return;
    if (G.drag) { [G.drag.x, G.drag.y] = world(ev); return; }
    if (pan) { G.view.x = ev.clientX - pan[0]; G.view.y = ev.clientY - pan[1]; paint(); return; }
    const o = pick(ev); G.hover = o; paint();
    if (!o) { tip.style.display = "none"; return; }
    const b = $("gwrap").getBoundingClientRect();
    tip.innerHTML = o.type ? `<b>${esc(o.type)}</b><br>${esc(o.s.name)} → ${esc(o.t.name)}` : `<b>${esc(o.label)}</b><br>${esc(o.name)}`;
    tip.style.left = (ev.clientX - b.left + 12) + "px"; tip.style.top = (ev.clientY - b.top + 12) + "px"; tip.style.display = "block"; };
  cv.onwheel = ev => { if (!G) return; ev.preventDefault(); const b = cv.getBoundingClientRect(),
    mx = ev.clientX - b.left, my = ev.clientY - b.top, f = ev.deltaY < 0 ? 1.15 : 1/1.15;
    G.view.x = mx - (mx - G.view.x) * f; G.view.y = my - (my - G.view.y) * f; G.view.k *= f; paint(); };
})();
</script></body></html>"""


def make_handler(gaz, neo):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/":
                self._send(200, PAGE, "text/html")
            else:
                self._send(404, "not found", "text/plain")

        def do_POST(self):
            if self.path != "/api/ask":
                return self._send(404, "not found", "text/plain")
            out = {}
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                t0 = time.time()
                out.update(text2cypher(str(req.get("question", ""))[:500], gaz))
                out["t2c_ms"] = round((time.time() - t0) * 1000, 1)
                if req.get("run"):
                    t0 = time.time()
                    out["rows"] = answer(out, *neo)
                    out["db_ms"] = round((time.time() - t0) * 1000, 1)
                    out["graph"] = graph(out, *neo)
            except Exception as e:  # shown in the page; the server keeps running
                out["error"] = f"{type(e).__name__}: {e}"
            out = {k: v for k, v in out.items() if not k.endswith("_alt") and k not in ("ids",)}
            self._send(200, json.dumps(out, ensure_ascii=False, default=str), "application/json")

        def log_message(self, fmt, *args):
            pass

    return Handler


def main():
    ap = argparse.ArgumentParser(description="Local web UI to test text2cypher.")
    ap.add_argument("--host", default=os.getenv("T2C_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--uri", default=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7689"))
    ap.add_argument("--user", default=os.getenv("NEO4J_USER", "neo4j"))
    ap.add_argument("--password", default=os.getenv("NEO4J_PASSWORD", "kgpassword"))
    args = ap.parse_args()
    print("Đang nạp từ điển thực thể từ export/nodes.json…", flush=True)
    gaz = Gazetteer.from_export()
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(gaz, (args.uri, args.user, args.password)))
    print(f"Mở http://{args.host}:{args.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
