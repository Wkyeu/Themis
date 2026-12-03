import { STATES, SOURCE_BADGE, displayState, fmtDuration, esc, subscribe, makeClock } from "./common.js";
import { icon } from "./icons.js";

const $ = (id) => document.getElementById(id);
const clock = makeClock();
let pass = "";
try { pass = sessionStorage.getItem("themis.staff") || ""; } catch {}
let data = null;
let refreshing = false;

// ---- static decorations ----------------------------------------------------------
$("brand-mark").innerHTML = icon("shield");
$("student-link").insertAdjacentHTML("afterbegin", icon("arrowLeft"));
$("dl").insertAdjacentHTML("afterbegin", icon("download"));
$("signout").innerHTML = `${icon("logout")}Sign out`;
document.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon); });

const api = (path, opts = {}) =>
  fetch(path, { ...opts, headers: { ...(opts.headers || {}), "X-Staff-Passcode": pass } });

async function signIn(p) {
  const r = await fetch("/api/staff/login", { method: "POST", headers: { "X-Staff-Passcode": p } }).catch(() => null);
  if (!r?.ok) { $("login-err").textContent = r?.status === 401 ? "Wrong passcode." : "Server unreachable."; return false; }
  pass = p;
  try { sessionStorage.setItem("themis.staff", p); } catch {}
  return true;
}

function showApp(on) { $("login").hidden = on; $("app").hidden = !on; $("app").style.display = on ? "contents" : "none"; }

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

const src = (s) => `<span class="src ${s.source === "Live" && !s.stale ? "live" : ""}">${SOURCE_BADGE[s.source] ?? esc(s.source)}</span>`;
const pill = (st) => `<span class="state-pill s-${st}">${STATES[st].icon} ${STATES[st].short}</span>`;
const facts = (s) => s.stale ? "Camera feed offline"
  : `Person ${s.person ? "detected" : "not detected"} · Belongings ${s.belongings ? "detected" : "not detected"}`;

function flagCard(s) {
  const st = displayState(s);
  const btns = s.stale ? "" : (ACTIONS[s.state] || [])
    .map(([a, label, cls]) => `<button class="btn ${cls}" data-act="${a}" data-seat="${esc(s.id)}">${label}</button>`).join("");
  return `<div class="flag-card s-${st}">
    <div class="top"><span class="nm">Seat ${esc(s.label)}</span>${src(s)}${pill(st)}</div>
    <div class="facts">${esc(s.floor)} · ${STATES[st].long} for <b>${fmtDuration(clock.now() - s.state_since)}</b></div>
    <div class="facts">${facts(s)}</div>
    ${btns ? `<div class="actions">${btns}</div>` : ""}
  </div>`;
}

function miniCard(s) {
  const st = displayState(s);
  return `<div class="mini">
    <div class="top"><span class="nm">${esc(s.label)}</span>${src(s)}</div>
    <div>${pill(st)}</div>
    <div class="facts">${facts(s)}</div>
  </div>`;
}

function render(log) {
  const seats = data.seats;
  const count = (f) => seats.filter(f).length;
  const flagged = seats
    .filter((s) => s.state === "potentially_unattended" || s.state === "under_verification")
    .sort((a, b) => a.state_since - b.state_since);
  $("stats").innerHTML = [
    ["s-potentially_unattended", count((s) => s.state === "potentially_unattended"), "Unattended?"],
    ["s-under_verification", count((s) => s.state === "under_verification"), "Staff checking"],
    ["s-available", count((s) => !s.stale && s.state === "available"), "Free"],
    ["s-occupied", count((s) => !s.stale && s.state === "occupied"), "In use"],
    ["s-stale", count((s) => s.stale), "No feed"],
  ].map(([c, n, l]) => `<div class="stat ${c}"><b>${n}</b><span>${l}</span></div>`).join("");

  $("flagged").innerHTML = flagged.length ? flagged.map(flagCard).join("")
    : `<p class="empty">Nothing flagged right now.</p>`;
  $("seats").innerHTML = seats.map(miniCard).join("");
  const label = (id) => seats.find((s) => s.id === id)?.label ?? id;
  const name = (st) => STATES[st]?.short ?? st;
  $("log").innerHTML = log.length ? log.map((r) => `<tr>
    <td>${new Date(r.ts * 1000).toLocaleTimeString()}</td><td><b>${esc(label(r.seat_id))}</b></td>
    <td>${esc(name(r.old_state))}</td><td>${esc(name(r.new_state))}</td><td>${esc(r.reason)}</td><td>${esc(r.source)}</td>
  </tr>`).join("") : `<tr><td colspan="6" class="empty">No changes yet.</td></tr>`;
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
  subscribe(() => refresh(), (status) => { $("conn").className = `status ${status}`; $("conn-text").textContent = CONN[status]; });
  setInterval(refresh, 5000);
  refresh();
}

(async () => {
  if (pass && (await signIn(pass))) { showApp(true); start(); }
  else showApp(false);
})();
