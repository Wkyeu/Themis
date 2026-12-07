// Staff analytics: KPI tiles, seats-in-use line chart, flag-outcome stacked bars.
// Hand-built SVG. Every chart has a hover/focus tooltip and a table view.
// Names come from config and are inserted with textContent, never innerHTML.

const NS = "http://www.w3.org/2000/svg";
const OUTCOME_SLOT = { "Owner returned": 1, "Released by staff": 2, "Confirmed in use": 3, "Still open": 4, "Demo reset": 5 };
const SOURCE_BADGE = { Live: "LIVE", Replay: "REPLAY", Simulated: "SIM", Manual: "MANUAL" };

function el(tag, attrs = {}, text) {
  const svg = ["svg", "g", "path", "line", "rect", "circle", "text", "title"].includes(tag);
  const n = svg ? document.createElementNS(NS, tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
}

const fmtDur = (s) => s == null ? "–" : s < 60 ? `${Math.round(s)} s` : s < 3600 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
const fmtPct = (v) => v == null ? "–" : `${Math.round(v)}%`;
function fmtTime(ts, spanS) {
  const d = new Date(ts * 1000);
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return spanS > 86400 ? `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${hm}` : hm;
}

// ---- tooltip (one per analytics root) --------------------------------------------
function tooltip(root) {
  let tip = root.querySelector(".viz-tip");
  if (!tip) { tip = el("div", { class: "viz-tip", role: "status", hidden: "" }); root.appendChild(tip); }
  return {
    show(x, y, title, rows) {
      tip.replaceChildren(el("div", { class: "viz-tip-title" }, title));
      for (const r of rows) {
        const line = el("div", { class: "viz-tip-row" });
        const key = el("span", { class: `viz-key slot-${r.slot}` });
        line.append(key, el("b", {}, r.value), el("span", {}, r.name));
        tip.appendChild(line);
      }
      tip.hidden = false;
      const box = root.getBoundingClientRect();
      const w = tip.offsetWidth, h = tip.offsetHeight;
      let left = x - box.left + 14, top = y - box.top - h - 10;
      if (left + w > box.width - 4) left = x - box.left - w - 14;
      if (top < 4) top = y - box.top + 14;
      tip.style.left = `${Math.max(4, left)}px`;
      tip.style.top = `${top}px`;
    },
    hide() { tip.hidden = true; },
  };
}

// ---- KPI tiles ------------------------------------------------------------------
function renderKpis(box, d) {
  const k = d.kpis;
  const tiles = [
    ["Flags raised", String(k.flags), k.reports ? `${k.reports} from student reports` : "Raised by the timer"],
    ["Checked by staff", String(k.staff_checked), k.flags ? `${Math.round((100 * k.staff_checked) / k.flags)}% of flags` : "No flags yet"],
    ["Median time to check", fmtDur(k.median_check_s), "From flag to “I'm checking it”"],
    ["Seats in use", fmtPct(k.avg_utilisation), "Average across the period"],
  ];
  box.replaceChildren(...tiles.map(([label, value, sub]) => {
    const t = el("div", { class: "kpi" });
    t.append(el("span", { class: "kpi-label" }, label), el("b", { class: "kpi-value" }, value), el("span", { class: "kpi-sub" }, sub));
    return t;
  }));
}

// ---- line chart: % of seats in use per zone ---------------------------------------
function renderLine(box, d, root) {
  const tip = tooltip(root);
  const zones = d.zones.filter((z) => d.utilisation.series[z.id]);
  const ts = d.utilisation.t;
  const W = Math.max(box.clientWidth, 280), H = 220;
  const labelled = W >= 520; // room for direct end labels in a right margin
  const m = { l: 40, r: labelled ? 132 : 16, t: 12, b: 28 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const span = d.range.end - d.range.start;
  const x = (t) => m.l + (ts.length < 2 ? iw / 2 : ((t - ts[0]) / (ts[ts.length - 1] - ts[0])) * iw);
  const y = (v) => m.t + ih - (v / 100) * ih;

  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "viz-svg", tabindex: 0,
    role: "img", "aria-label": `Share of seats in use over time for ${zones.map((z) => z.name).join(", ")}. Use arrow keys to read values.` });

  for (const v of [0, 25, 50, 75, 100]) {
    svg.append(el("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), class: v === 0 ? "viz-axis" : "viz-grid" }));
    svg.append(el("text", { x: m.l - 8, y: y(v) + 4, class: "viz-tick", "text-anchor": "end" }, `${v}%`));
  }
  const nTicks = Math.min(5, ts.length);
  for (let i = 0; i < nTicks; i++) {
    const idx = Math.round((i * (ts.length - 1)) / Math.max(nTicks - 1, 1));
    const anchor = i === 0 ? "start" : i === nTicks - 1 ? "end" : "middle";
    svg.append(el("text", { x: x(ts[idx]), y: H - 8, class: "viz-tick", "text-anchor": anchor }, fmtTime(ts[idx], span)));
  }

  const ends = [];
  zones.forEach((z, zi) => {
    const vals = d.utilisation.series[z.id];
    let path = "", pen = false;
    vals.forEach((v, i) => {
      if (v == null) { pen = false; return; }
      path += `${pen ? "L" : "M"}${x(ts[i]).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    });
    svg.append(el("path", { d: path, class: `viz-line slot-${zi + 1}` }));
    const last = vals.map((v, i) => [v, i]).filter(([v]) => v != null).pop();
    if (last) ends.push({ z, zi, cx: x(ts[last[1]]), cy: y(last[0]) });
  });
  for (const e of ends) svg.append(el("circle", { cx: e.cx, cy: e.cy, r: 4, class: `viz-dot slot-${e.zi + 1}` }));
  // direct end labels in the right margin, only when they don't collide (the legend always carries identity)
  const sorted = [...ends].sort((a, b) => a.cy - b.cy);
  const apart = sorted.every((e, i) => i === 0 || e.cy - sorted[i - 1].cy >= 14);
  if (apart && labelled) {
    const short = (n) => (n.length > 18 ? `${n.slice(0, 17)}…` : n);
    for (const e of ends) {
      const v = d.utilisation.series[e.z.id].filter((x) => x != null).pop();
      const t = el("text", { x: e.cx + 10, y: e.cy + 4, class: "viz-endlabel" }, `${fmtPct(v)} ${short(e.z.name)}`);
      t.appendChild(el("title", {}, e.z.name));
      svg.append(t);
    }
  }

  // crosshair + tooltip
  const cross = el("line", { y1: m.t, y2: m.t + ih, class: "viz-cross", visibility: "hidden" });
  const hit = el("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" });
  svg.append(cross, hit);
  let cur = ts.length - 1;
  const at = (i, cx, cy) => {
    cur = Math.max(0, Math.min(ts.length - 1, i));
    const px = x(ts[cur]);
    cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
    const r = svg.getBoundingClientRect();
    tip.show(cx ?? r.left + (px / W) * r.width, cy ?? r.top + m.t, fmtTime(ts[cur], span),
      zones.map((z, zi) => ({ slot: zi + 1, name: z.name, value: fmtPct(d.utilisation.series[z.id][cur]) })));
  };
  hit.addEventListener("pointermove", (e) => {
    const r = svg.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    let best = 0;
    ts.forEach((t, i) => { if (Math.abs(x(t) - px) < Math.abs(x(ts[best]) - px)) best = i; });
    at(best, e.clientX, e.clientY);
  });
  hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); tip.hide(); });
  svg.addEventListener("focus", () => at(cur));
  svg.addEventListener("blur", () => { cross.setAttribute("visibility", "hidden"); tip.hide(); });
  svg.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { e.preventDefault(); at(cur - 1); }
    if (e.key === "ArrowRight") { e.preventDefault(); at(cur + 1); }
  });

  const legend = el("div", { class: "viz-legend" });
  zones.forEach((z, zi) => {
    const item = el("span", { class: "viz-legend-item" });
    item.append(el("span", { class: `viz-key line slot-${zi + 1}` }), document.createTextNode(`${z.name} (${z.seats} seat${z.seats === 1 ? "" : "s"})`));
    legend.appendChild(item);
  });
  box.replaceChildren(legend, svg);
}

function lineTable(d) {
  const zones = d.zones.filter((z) => d.utilisation.series[z.id]);
  const span = d.range.end - d.range.start;
  const t = el("table", { class: "log viz-table" });
  const head = el("tr");
  head.append(el("th", {}, "Time"), ...zones.map((z) => el("th", {}, `${z.name} (in use)`)));
  t.appendChild(el("thead")).appendChild(head);
  const body = t.appendChild(el("tbody"));
  d.utilisation.t.forEach((ts, i) => {
    const tr = el("tr");
    tr.append(el("td", {}, fmtTime(ts, span)), ...zones.map((z) => el("td", {}, fmtPct(d.utilisation.series[z.id][i]))));
    body.appendChild(tr);
  });
  return t;
}

// ---- stacked horizontal bars: what happened to flags, per zone ---------------------
function renderBars(box, d, root) {
  const tip = tooltip(root);
  const order = d.outcomes.order;
  const rows = d.zones.map((z) => ({ z, counts: d.outcomes.by_zone[z.id] || {} }))
    .map((r) => ({ ...r, total: order.reduce((s, o) => s + (r.counts[o] || 0), 0) }));
  const max = Math.max(1, ...rows.map((r) => r.total));
  if (rows.every((r) => r.total === 0)) {
    box.replaceChildren(el("p", { class: "empty" }, "No flags in this period."));
    return;
  }
  const W = Math.max(box.clientWidth, 280), bar = 22, gap = 26, m = { l: 8, r: 40, t: 22 };
  const iw = W - m.l - m.r;
  const H = m.t + rows.length * (bar + gap) + 4;
  const x = (v) => (v / max) * iw;
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "viz-svg", role: "img",
    "aria-label": "What happened to flagged seats, per zone" });
  rows.forEach((r, ri) => {
    const top = m.t + ri * (bar + gap);
    svg.append(el("text", { x: m.l, y: top - 7, class: "viz-rowlabel" }, `${r.z.name}`));
    svg.append(el("line", { x1: m.l, x2: m.l, y1: top - 2, y2: top + bar + 2, class: "viz-axis" }));
    let cx = m.l + 1;
    const parts = order.filter((o) => r.counts[o] > 0);
    parts.forEach((o, pi) => {
      const w = x(r.counts[o]) - (pi < parts.length - 1 ? 2 : 0); // 2px surface gap between segments
      const last = pi === parts.length - 1;
      const rad = Math.min(4, w / 2);
      const d2 = last
        ? `M${cx},${top}H${cx + w - rad}Q${cx + w},${top} ${cx + w},${top + rad}V${top + bar - rad}Q${cx + w},${top + bar} ${cx + w - rad},${top + bar}H${cx}Z`
        : `M${cx},${top}H${cx + w}V${top + bar}H${cx}Z`;
      const seg = el("path", { d: d2, class: `viz-seg slot-${OUTCOME_SLOT[o]}`, tabindex: 0,
        "aria-label": `${r.z.name}: ${o}, ${r.counts[o]}` });
      const show = (e) => {
        const b = seg.getBoundingClientRect();
        tip.show(e?.clientX ?? b.left + b.width / 2, e?.clientY ?? b.top, r.z.name,
          [{ slot: OUTCOME_SLOT[o], name: o, value: String(r.counts[o]) }]);
      };
      seg.addEventListener("pointermove", show);
      seg.addEventListener("focus", () => show());
      seg.addEventListener("pointerleave", () => tip.hide());
      seg.addEventListener("blur", () => tip.hide());
      svg.appendChild(seg);
      cx += w + (last ? 0 : 2);
    });
    svg.append(el("text", { x: cx + 6, y: top + bar / 2 + 4, class: "viz-value" }, String(r.total)));
  });

  const legend = el("div", { class: "viz-legend" });
  for (const o of order) {
    const item = el("span", { class: "viz-legend-item" });
    item.append(el("span", { class: `viz-key slot-${OUTCOME_SLOT[o]}` }), document.createTextNode(o));
    legend.appendChild(item);
  }
  box.replaceChildren(legend, svg);
}

function barsTable(d) {
  const order = d.outcomes.order;
  const t = el("table", { class: "log viz-table" });
  const head = el("tr");
  head.append(el("th", {}, "Zone"), ...order.map((o) => el("th", {}, o)), el("th", {}, "Total"));
  t.appendChild(el("thead")).appendChild(head);
  const body = t.appendChild(el("tbody"));
  for (const z of d.zones) {
    const c = d.outcomes.by_zone[z.id] || {};
    const tr = el("tr");
    tr.append(el("td", {}, z.name), ...order.map((o) => el("td", {}, String(c[o] || 0))),
      el("td", {}, String(order.reduce((s, o) => s + (c[o] || 0), 0))));
    body.appendChild(tr);
  }
  return t;
}

// ---- source note: honest about what the numbers are based on -------------------------
function renderSources(box, d) {
  const entries = Object.entries(d.sources);
  const total = entries.reduce((s, [, n]) => s + n, 0);
  box.replaceChildren();
  if (!total) { box.textContent = "No state changes logged in this period."; return; }
  box.append(document.createTextNode(`Based on ${total} state change${total === 1 ? "" : "s"}: `));
  entries.sort((a, b) => b[1] - a[1]).forEach(([src, n], i) => {
    if (i) box.append(document.createTextNode(" · "));
    box.append(el("span", { class: `src ${src === "Live" ? "live" : ""}` }, SOURCE_BADGE[src] ?? src), document.createTextNode(` ${n}`));
  });
  box.append(document.createTextNode(". The log resets when the server is redeployed."));
}

// ---- public ------------------------------------------------------------------------------
export function renderAnalytics(root, d, tables) {
  renderSources(root.querySelector("#viz-sources"), d);
  renderKpis(root.querySelector("#viz-kpis"), d);
  const lineBox = root.querySelector("#viz-line"), barBox = root.querySelector("#viz-bars");
  const asTable = (box, table) => { const w = el("div", { class: "table-wrap" }); w.appendChild(table); box.replaceChildren(w); };
  if (tables.line) asTable(lineBox, lineTable(d)); else renderLine(lineBox, d, root);
  if (tables.bars) asTable(barBox, barsTable(d)); else renderBars(barBox, d, root);
}
