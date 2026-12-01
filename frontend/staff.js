import { STATES, SOURCE_BADGE, displayState, fmtDuration, esc, subscribe, makeClock } from "./common.js";

const $ = (id) => document.getElementById(id);
const clock = makeClock();
let pass = sessionStorage.getItem("themis.staff") || "";
let data = null;
let refreshing = false;

const api = (path, opts = {}) =>
  fetch(path, { ...opts, headers: { ...(opts.headers || {}), "X-Staff-Passcode": pass } });

async function signIn(p) {
  const r = await fetch("/api/staff/login", { method: "POST", headers: { "X-Staff-Passcode": p } }).catch(() => null);
  if (!r?.ok) { $("login-err").textContent = r?.status === 401 ? "Wrong passcode." : "Server unreachable."; return false; }
  pass = p;
  try { sessionStorage.setItem("themis.staff", p); } catch {}
  return true;
}

function showApp(on) { $("login").hidden = on; $("app").hidden = !on; }

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (await signIn($("pass").value)) { showApp(true); start(); }
});
$("signout").onclick = () => { try { sessionStorage.removeItem("themis.staff"); } catch {} location.reload(); };

async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const [r, l] = await Promise.all([api("/api/staff/seats"), fetch("/api/log?limit=30")]);
    if (r.status === 401) { showApp(false); return; }
    data = await r.json();
    clock.sync(data.server_time);
    render(await l.json());
  } catch { /* connection status shows the problem */ }
  finally { refreshing = false; }
}

const ACTIONS = {
  potentially_unattended: [["verify", "I'm checking it", "primary"]],
  under_verification: [["confirm", "Owner is here (in use)", ""], ["release", "Release seat", "danger"]],
};

function seatCard(s, withActions) {
  const st = displayState(s);
  const since = fmtDuration(clock.now() - s.state_since);
  const facts = s.stale ? "Camera feed offline"
    : `Person ${s.person ? "detected" : "not detected"} · Belongings ${s.belongings ? "detected" : "not detected"}`;
  const btns = withActions && !s.stale ? (ACTIONS[s.state] || [])
    .map(([a, label, cls]) => `<button class="btn ${cls}" data-act="${a}" data-seat="${esc(s.id)}">${label}</button>`).join("") : "";
  return `<li><div class="card s-${st}" style="cursor:default">
    <div class="grow">
      <div class="name">Seat ${esc(s.label)} <span class="src-badge">${SOURCE_BADGE[s.source] ?? esc(s.source)}</span></div>
      <div class="meta">${esc(s.floor)} · ${STATES[st].long} · for ${since}</div>
      <div class="meta">${facts}</div>
      ${btns ? `<div class="row">${btns}</div>` : ""}
    </div>
    <span class="pill">${STATES[st].icon} ${STATES[st].short}</span>
  </div></li>`;
}

function render(log) {
  const flagged = data.seats
    .filter((s) => s.state === "potentially_unattended" || s.state === "under_verification")
    .sort((a, b) => a.state_since - b.state_since);
  $("flag-count").textContent = flagged.length ? `(${flagged.length})` : "";
  $("flagged").innerHTML = flagged.length ? flagged.map((s) => seatCard(s, true)).join("")
    : `<li class="empty">Nothing flagged. New flags appear here automatically.</li>`;
  $("seats").innerHTML = data.seats.map((s) => seatCard(s, false)).join("");
  const label = (id) => data.seats.find((s) => s.id === id)?.label ?? id;
  const name = (st) => STATES[st]?.short ?? st;
  $("log").innerHTML = log.map((r) => `<tr>
    <td>${new Date(r.ts * 1000).toLocaleTimeString()}</td><td>${esc(label(r.seat_id))}</td>
    <td>${esc(name(r.old_state))}</td><td>${esc(name(r.new_state))}</td><td>${esc(r.reason)}</td><td>${esc(r.source)}</td>
  </tr>`).join("");
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  b.disabled = true;
  const r = await api(`/api/staff/${encodeURIComponent(b.dataset.seat)}/${b.dataset.act}`, { method: "POST" }).catch(() => null);
  if (!r?.ok) toast((await r?.json().catch(() => null))?.detail ?? "Action failed.");
  refresh();
});

function toast(msg) {
  const t = $("toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), 3500);
}

let started = false;
const CONN = { live: "Live updates", polling: "Updating every 3 s", reconnecting: "Reconnecting…", offline: "Offline" };
function start() {
  if (started) return;
  started = true;
  subscribe(() => refresh(), (status) => { $("conn").className = `conn ${status}`; $("conn-text").textContent = CONN[status]; });
  setInterval(refresh, 5000);
  refresh();
}

(async () => {
  if (pass && (await signIn(pass))) { showApp(true); start(); }
  else showApp(false);
})();
