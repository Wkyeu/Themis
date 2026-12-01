import { STATES, SOURCE_BADGE, ACCESS, displayState, fmtDuration, esc, subscribe, makeClock, storage } from "./common.js";

const $ = (id) => document.getElementById(id);
const clock = makeClock();
let snap = null;
let zoneId = storage.get("themis.zone", null);
let needs = new Set(storage.get("themis.needs", []));
let openSeat = null;

// ---- needs chips ----------------------------------------------------------
function renderNeeds() {
  $("needs").innerHTML = Object.entries(ACCESS).map(([k, label]) =>
    `<button class="chip" data-need="${k}" aria-pressed="${needs.has(k)}">${esc(label)}</button>`).join("");
}
$("needs").addEventListener("click", (e) => {
  const k = e.target.closest("[data-need]")?.dataset.need;
  if (!k) return;
  needs.has(k) ? needs.delete(k) : needs.add(k);
  storage.set("themis.needs", [...needs]);
  renderNeeds();
  render();
});

// ---- helpers ----------------------------------------------------------------
const matchCount = (s) => [...needs].filter((k) => s.access?.[k]).length;
const matchesAll = (s) => matchCount(s) === needs.size;
const isFree = (s) => !s.stale && s.state === "available";
const zoneSeats = () => snap.seats.filter((s) => s.zone === zoneId);

function tags(s) {
  return Object.entries(ACCESS).filter(([k]) => s.access?.[k])
    .map(([k, label]) => `<span class="tag ${needs.has(k) ? "hit" : ""}">${esc(label)}</span>`).join("");
}

function card(s) {
  const st = displayState(s);
  const since = fmtDuration(clock.now() - s.state_since);
  return `<li><button class="card s-${st}" data-seat="${esc(s.id)}">
    <div class="grow">
      <div class="name">Seat ${esc(s.label)} <span class="src-badge">${SOURCE_BADGE[s.source] ?? esc(s.source)}</span></div>
      <div class="meta">${esc(s.floor)} · ${esc(zoneName(s.zone))} · ${STATES[st].short}${s.stale ? "" : ` for ${since}`}</div>
      <div class="tags">${tags(s)}</div>
    </div>
    <span class="pill">${STATES[st].icon} ${STATES[st].short}</span>
  </button></li>`;
}

const zoneName = (id) => snap.zones.find((z) => z.id === id)?.name ?? id;

// ---- map ------------------------------------------------------------------------
function renderMap() {
  const z = snap.zones.find((z) => z.id === zoneId);
  if (!z) { $("map").innerHTML = ""; return; }
  const m = z.map || { width: 400, height: 260 };
  const W = 50, H = 38;
  const tables = (m.tables || []).map((t) =>
    `<rect class="table" x="${t.x}" y="${t.y}" width="${t.w}" height="${t.h}" rx="6"/>
     <text class="table-label" x="${t.x + t.w / 2}" y="${t.y + t.h / 2 + 3}" text-anchor="middle">${esc(t.label ?? "")}</text>`).join("");
  const marks = (m.landmarks || []).map((l) => {
    const anchor = l.x < 60 ? "start" : l.x > m.width - 60 ? "end" : "middle";
    return `<text class="landmark" x="${l.x}" y="${l.y}" text-anchor="${anchor}">${esc(l.label)}</text>`;
  }).join("");
  const seats = zoneSeats().map((s) => {
    const st = displayState(s);
    const cls = needs.size === 0 ? "" : matchesAll(s) ? (isFree(s) ? "match" : "") : "dim";
    const x = s.map.x - W / 2, y = s.map.y - H / 2;
    return `<g class="seat s-${st} ${cls}" data-seat="${esc(s.id)}" role="button" tabindex="0"
              aria-label="Seat ${esc(s.label)}, ${STATES[st].long}, source ${esc(s.source)}">
      <rect x="${x}" y="${y}" width="${W}" height="${H}" rx="8"/>
      <text x="${s.map.x}" y="${s.map.y - 2}">${esc(s.label)} ${STATES[st].icon}</text>
      <text class="src" x="${s.map.x}" y="${s.map.y + 12}">${SOURCE_BADGE[s.source] ?? esc(s.source)}</text>
    </g>`;
  }).join("");
  $("map").innerHTML = `<svg viewBox="0 0 ${m.width} ${m.height}" role="img" aria-label="Map of ${esc(z.name)}">${tables}${marks}${seats}</svg>`;
}

function renderLegend() {
  $("legend").innerHTML = ["available", "occupied", "potentially_unattended", "under_verification", "stale"]
    .map((k) => `<span class="s-${k}"><i class="sw"></i>${STATES[k].icon} ${STATES[k].short}</span>`).join("");
}

// ---- main render -------------------------------------------------------------
function render() {
  if (!snap) return;
  if (!snap.zones.some((z) => z.id === zoneId)) zoneId = snap.zones[0]?.id;

  $("tabs").innerHTML = snap.zones.map((z) => {
    const free = snap.seats.filter((s) => s.zone === z.id && isFree(s)).length;
    return `<button class="tab" role="tab" data-zone="${esc(z.id)}" aria-selected="${z.id === zoneId}">${esc(z.name)} (${free} free)</button>`;
  }).join("");

  const free = snap.seats.filter(isFree);
  const suitable = free.filter(matchesAll);
  $("summary").innerHTML = needs.size
    ? `<b>${suitable.length}</b> free seat${suitable.length === 1 ? "" : "s"} match what you need (${free.length} free in total)`
    : `<b>${free.length}</b> free seat${free.length === 1 ? "" : "s"} right now`;

  renderMap();

  // Best seats: across all zones, full matches first, then partial matches.
  const ranked = free.slice().sort((a, b) => matchCount(b) - matchCount(a) || a.label.localeCompare(b.label));
  let best = ranked.filter(matchesAll);
  let note = "";
  if (needs.size && !best.length && ranked.length) {
    best = ranked.slice(0, 3);
    note = `<li class="empty">No free seat matches everything you picked. Closest options:</li>`;
  }
  $("best").innerHTML = best.length ? note + best.slice(0, 5).map(card).join("")
    : `<li class="empty">No free seats right now. This page updates by itself.</li>`;

  $("all").innerHTML = zoneSeats().map(card).join("");
  if (openSeat) showSeat(openSeat, false);
}

// ---- seat sheet ------------------------------------------------------------------
function showSeat(id, open = true) {
  const s = snap?.seats.find((x) => x.id === id);
  if (!s) return;
  openSeat = id;
  const st = displayState(s);
  const canReport = !s.stale && (s.state === "occupied" || s.state === "available");
  $("sheet-body").innerHTML = `
    <h3 id="sheet-title">Seat ${esc(s.label)}</h3>
    <div class="s-${st}"><span class="pill">${STATES[st].icon} ${STATES[st].long}</span>
      ${s.stale ? "" : `<span class="fine"> for ${fmtDuration(clock.now() - s.state_since)}</span>`}</div>
    <p class="meta">${esc(s.floor)} · ${esc(zoneName(s.zone))} · source <span class="src-badge">${SOURCE_BADGE[s.source] ?? esc(s.source)}</span></p>
    <div class="tags">${tags(s) || '<span class="fine">No accessibility details recorded for this seat.</span>'}</div>
    ${canReport ? `
      <p class="fine" style="margin-top:16px">Only belongings here and nobody around for a while? You can ask staff to check.
      Nobody is moved or penalised automatically.</p>` : ""}
    <div class="row">
      ${canReport ? `<button class="btn warn" id="report">Ask staff to check this seat</button>` : ""}
      <button class="btn" id="close">Close</button>
    </div>`;
  $("close").onclick = () => $("sheet").close();
  if (canReport) $("report").onclick = () => report(s.id);
  if (open && !$("sheet").open) $("sheet").showModal();
}
$("sheet").addEventListener("close", () => { openSeat = null; });
$("sheet").addEventListener("click", (e) => { if (e.target === $("sheet")) $("sheet").close(); });

async function report(id) {
  $("report").disabled = true;
  const r = await fetch(`/api/seats/${encodeURIComponent(id)}/report`, { method: "POST" }).catch(() => null);
  const msg = r?.ok ? "Thanks. Staff will check this seat." : (await r?.json().catch(() => null))?.detail ?? "Couldn't send. Try again.";
  toast(msg);
  $("sheet").close();
}

function toast(msg) {
  const t = $("toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), 3500);
}

// ---- events -----------------------------------------------------------------------
document.addEventListener("click", (e) => {
  const tab = e.target.closest("[data-zone]");
  if (tab) { zoneId = tab.dataset.zone; storage.set("themis.zone", zoneId); render(); return; }
  const seat = e.target.closest("[data-seat]");
  if (seat && !e.target.closest("dialog")) showSeat(seat.dataset.seat);
});
document.addEventListener("keydown", (e) => {
  const seat = e.target.closest?.("g[data-seat]");
  if (seat && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); showSeat(seat.dataset.seat); }
});

const CONN = { live: "Live updates", polling: "Updating every 3 s", reconnecting: "Reconnecting…", offline: "Offline" };
subscribe((s) => { snap = s; clock.sync(s.server_time); render(); },
  (status) => { $("conn").className = `conn ${status}`; $("conn-text").textContent = CONN[status]; });

renderNeeds();
renderLegend();
setInterval(render, 5000); // refresh "for N min" labels
