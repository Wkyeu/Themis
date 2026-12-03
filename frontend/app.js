import { STATES, SOURCE_BADGE, ACCESS, displayState, fmtDuration, esc, subscribe, makeClock, storage } from "./common.js";
import { icon, ACCESS_ICON, LANDMARK_ICON } from "./icons.js";

const $ = (id) => document.getElementById(id);
const clock = makeClock();
let snap = null;
let zoneId = storage.get("themis.zone", null);
let needs = new Set(storage.get("themis.needs", []));
let openSeat = null;

const SEAT_W = 50, SEAT_H = 38; // seat tile size in zone-map units
const SOURCE_WORDS = { Live: "Live camera", Replay: "Replay footage", Simulated: "Simulated data", Manual: "Reports only" };

// ---- static decorations ----------------------------------------------------------
$("brand-mark").innerHTML = icon("book");
$("staff-link").insertAdjacentHTML("afterbegin", icon("shield"));
$("hero-eyebrow").insertAdjacentHTML("afterbegin", icon("layers"));
document.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon); });

// ---- helpers ------------------------------------------------------------------------
const matchCount = (s) => [...needs].filter((k) => s.access?.[k]).length;
const matchesAll = (s) => matchCount(s) === needs.size;
const isFree = (s) => !s.stale && s.state === "available";
const zoneSeats = () => snap.seats.filter((s) => s.zone === zoneId);
const zoneName = (id) => snap.zones.find((z) => z.id === id)?.name ?? id;
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const since = (s) => fmtDuration(clock.now() - s.state_since);

function srcBadge(s) {
  const live = s.source === "Live" && !s.stale;
  return `<span class="src ${live ? "live" : ""}">${SOURCE_BADGE[s.source] ?? esc(s.source)}</span>`;
}

function stateLine(s) {
  const st = displayState(s);
  return `<span class="state-pill s-${st}">${STATES[st].icon} ${STATES[st].short}</span>
          <span>${s.stale ? "Camera feed offline" : `${STATES[st].short} for ${since(s)}`}</span>`;
}

function tags(s) {
  return Object.entries(ACCESS).filter(([k]) => s.access?.[k])
    .map(([k, label]) => `<span class="tag ${needs.has(k) ? "hit" : ""}">${icon(ACCESS_ICON[k])}${esc(label)}</span>`).join("");
}

// ---- needs ---------------------------------------------------------------------------
function renderNeeds() {
  $("needs").innerHTML = Object.entries(ACCESS).map(([k, label]) =>
    `<button class="chip" data-need="${k}" aria-pressed="${needs.has(k)}">${icon(ACCESS_ICON[k])}${esc(label)}</button>`).join("");
}
$("needs").addEventListener("click", (e) => {
  const k = e.target.closest("[data-need]")?.dataset.need;
  if (!k) return;
  needs.has(k) ? needs.delete(k) : needs.add(k);
  storage.set("themis.needs", [...needs]);
  renderNeeds();
  render();
});

// ---- hero ------------------------------------------------------------------------------
function renderHero() {
  const free = snap.seats.filter(isFree);
  const suitable = free.filter(matchesAll);
  if (needs.size) {
    $("hero-h").innerHTML = `<b>${suitable.length}</b> ${suitable.length === 1 ? "seat matches" : "seats match"} your needs`;
    $("hero-sub").textContent = `${plural(free.length, "free seat")} in total. Seat availability updates automatically.`;
  } else {
    $("hero-h").innerHTML = `<b>${free.length}</b> free seat${free.length === 1 ? "" : "s"} right now`;
    $("hero-sub").textContent = "Find a spot that works for you. Seat availability updates automatically.";
  }
  const sources = [...new Set(snap.seats.filter((s) => !s.stale).map((s) => s.source))];
  const dataChip = sources.length ? sources.map((s) => SOURCE_WORDS[s] ?? s).join(" + ") : "Camera feed offline";
  $("hero-chips").innerHTML =
    `<span class="hero-chip">${icon("map")}${plural(snap.zones.length, "study zone")}</span>
     <span class="hero-chip"><span class="dot"></span>${esc(dataChip)}</span>`;

  const anyLive = snap.seats.some((s) => s.source === "Live" && !s.stale);
  $("walk-tip-text").innerHTML = `Check how long a seat has been free and look for a <b style="display:inline">LIVE</b> badge.` +
    (anyLive ? "" : " Right now no seat has a live camera feed, so what you see is replay or simulated data.");
}

// ---- map ---------------------------------------------------------------------------------
function renderTabs() {
  $("tabs").innerHTML = snap.zones.map((z) => {
    const free = snap.seats.filter((s) => s.zone === z.id && isFree(s)).length;
    return `<button class="seg" role="tab" data-zone="${esc(z.id)}" aria-selected="${z.id === zoneId}">
      ${esc(z.name)} <span class="count">${free} free</span></button>`;
  }).join("");
  const z = snap.zones.find((z) => z.id === zoneId);
  $("floor-pill").hidden = !z?.floor;
  if (z?.floor) $("floor-pill").innerHTML = `${icon("layers")}${esc(z.floor)}`;
}

function renderMap() {
  const z = snap.zones.find((z) => z.id === zoneId);
  if (!z) { $("map").innerHTML = ""; return; }
  const m = z.map || { width: 400, height: 260 };
  const px = (v) => `${(100 * v) / m.width}%`;
  const py = (v) => `${(100 * v) / m.height}%`;
  $("map").style.aspectRatio = `${m.width} / ${m.height}`;

  const tables = (m.tables || []).map((t) =>
    `<div class="tbl" style="left:${px(t.x)};top:${py(t.y)};width:${px(t.w)};height:${py(t.h)}"><span>${esc(t.label ?? "")}</span></div>`).join("");

  const marks = (m.landmarks || []).map((l) => {
    const tx = l.x < m.width * 0.2 ? "0%" : l.x > m.width * 0.8 ? "-100%" : "-50%";
    const ty = l.y < m.height * 0.2 ? "0%" : l.y > m.height * 0.8 ? "-100%" : "-50%";
    return `<div class="lm" style="left:${px(l.x)};top:${py(l.y)};transform:translate(${tx},${ty})">${icon(LANDMARK_ICON[l.type] || "info")}${esc(l.label)}</div>`;
  }).join("");

  const seats = zoneSeats().map((s) => {
    const st = displayState(s);
    const cls = needs.size === 0 ? "" : matchesAll(s) ? (isFree(s) ? "match" : "") : "dim";
    return `<button class="seat s-${st} ${cls}" data-seat="${esc(s.id)}"
        style="left:${px(s.map.x)};top:${py(s.map.y)};width:${px(SEAT_W)};height:${py(SEAT_H)}"
        aria-label="Seat ${esc(s.label)}, ${STATES[st].long}, source ${esc(s.source)}">
      <span class="nm">${esc(s.label)} ${STATES[st].icon}</span>${srcBadge(s)}</button>`;
  }).join("");

  $("map").innerHTML = tables + marks + seats + `<div class="note mono">SCHEMATIC · NOT TO SCALE</div>`;
}

function renderLegend() {
  $("legend").innerHTML = ["available", "occupied", "potentially_unattended", "under_verification", "stale"].map((k) =>
    `<div class="legend-item s-${k}"><span class="state-ico">${STATES[k].icon}</span>
      <div><b>${STATES[k].short}</b><small>${STATES[k].desc}</small></div></div>`).join("");
}

// ---- best seats -----------------------------------------------------------------------------
function bestRow(s) {
  const st = displayState(s);
  return `<li><button class="row-btn s-${st}" data-seat="${esc(s.id)}">
    <span class="state-ico">${icon("check")}</span>
    <span class="grow">
      <span class="nm">${esc(s.label)} ${srcBadge(s)}</span>
      <span class="meta" style="display:block">${esc(zoneName(s.zone))}</span>
      <span class="since">Free for ${since(s)}</span>
    </span>${icon("chevron")}</button></li>`;
}

function renderBest() {
  const free = snap.seats.filter(isFree);
  const ranked = free.slice().sort((a, b) => matchCount(b) - matchCount(a) || a.label.localeCompare(b.label));
  let best = ranked.filter(matchesAll);
  let note = "";
  if (needs.size && !best.length && ranked.length) {
    best = ranked.slice(0, 3);
    note = `<li class="empty-note">No free seat matches everything you picked. Closest options:</li>`;
  }
  $("best").innerHTML = best.length ? note + best.slice(0, 5).map(bestRow).join("")
    : `<li class="empty">No free seats right now. This page updates by itself.</li>`;
}

// ---- directory ---------------------------------------------------------------------------------
function seatCard(s) {
  return `<button class="seat-card" data-seat="${esc(s.id)}">
    <span class="top"><span class="nm">${esc(s.label)}</span>${srcBadge(s)}${icon("chevron")}</span>
    <span class="meta">${esc(s.floor)} · ${esc(zoneName(s.zone))}</span>
    <span class="state-line">${stateLine(s)}</span>
    <span class="tags">${tags(s)}</span>
  </button>`;
}

function renderDirectory() {
  const seats = zoneSeats();
  $("all-sub").textContent = `${zoneName(zoneId)} · ${plural(seats.length, "seat")}`;
  $("all").innerHTML = seats.map(seatCard).join("") || `<p class="empty">No seats in this zone.</p>`;
}

// ---- main render ------------------------------------------------------------------------------
function render() {
  if (!snap) return;
  if (!snap.zones.some((z) => z.id === zoneId)) zoneId = snap.zones[0]?.id;
  renderHero();
  renderTabs();
  renderMap();
  renderBest();
  renderDirectory();
  if (openSeat) showSeat(openSeat, false);
}

// ---- seat sheet ----------------------------------------------------------------------------------
function showSeat(id, open = true) {
  const s = snap?.seats.find((x) => x.id === id);
  if (!s) return;
  openSeat = id;
  const canReport = !s.stale && (s.state === "occupied" || s.state === "available");
  const reportBtn = $("report");
  const reportBusy = reportBtn?.disabled;
  $("sheet-body").innerHTML = `
    <div class="sheet-top">
      <h3 id="sheet-title">Seat ${esc(s.label)}</h3>${srcBadge(s)}
      <button class="icon-btn" id="close" aria-label="Close">${icon("x")}</button>
    </div>
    <div class="state-line">${stateLine(s)}</div>
    <dl class="kv">
      <dt>Floor</dt><dd>${esc(s.floor) || "—"}</dd>
      <dt>Zone</dt><dd>${esc(zoneName(s.zone))}</dd>
      <dt>Source</dt><dd>${esc(SOURCE_WORDS[s.source] ?? s.source)}</dd>
    </dl>
    <div class="tags">${tags(s) || '<span class="empty">No accessibility details recorded for this seat.</span>'}</div>
    ${canReport ? `<div class="report-box">
      Only belongings here and nobody around for a while? You can ask staff to check. Nobody is moved or penalised automatically.
      <button class="btn warn" id="report" ${reportBusy ? "disabled" : ""}>${icon("flag")}Ask staff to check this seat</button>
    </div>` : ""}`;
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

// ---- events --------------------------------------------------------------------------------------
document.addEventListener("click", (e) => {
  const tab = e.target.closest("[data-zone]");
  if (tab) { zoneId = tab.dataset.zone; storage.set("themis.zone", zoneId); render(); return; }
  const seat = e.target.closest("[data-seat]");
  if (seat && !e.target.closest("dialog")) showSeat(seat.dataset.seat);
});

const CONN = { live: "Live updates", polling: "Updating every 3 s", reconnecting: "Reconnecting…", offline: "Offline" };
subscribe((s) => { snap = s; clock.sync(s.server_time); render(); },
  (status) => { $("conn").className = `status ${status}`; $("conn-text").textContent = CONN[status]; });

renderNeeds();
renderLegend();
setInterval(render, 5000); // refresh "for N min" labels
