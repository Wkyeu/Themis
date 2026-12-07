// Friends-only study leaderboard. Uses the same friendship links as the Friends tab.
import { esc, storage, deviceId, demoBar, isDemo } from "./common.js";
import { icon } from "./icons.js";

const $ = (id) => document.getElementById(id);
const DEVICE = deviceId();
demoBar(null);
document.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon); });

let period = storage.get("themis.boardPeriod", "daily");
let onBoard = storage.get("themis.onBoard", true);
let data = null;

const fmtMins = (m) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`);

async function load() {
  try {
    const r = await fetch("/api/leaderboard", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Device": DEVICE },
      body: JSON.stringify({
        name: storage.get("themis.name", ""),
        paused: storage.get("themis.sharePaused", false),
        board: onBoard,
        links: storage.get("themis.friends", []).map((f) => f.link),
      }),
    });
    if (r.ok) data = await r.json();
  } catch { /* keep the last render */ }
  render();
}

function render() {
  renderToggle();
  document.querySelectorAll("#board-tabs [data-period]").forEach((b) =>
    b.setAttribute("aria-selected", String(b.dataset.period === period)));
  if (!data) return;
  const meDay = data.daily.find((r) => r.me), meWeek = data.weekly.find((r) => r.me);
  $("pts-today").textContent = meDay.points;
  $("pts-week").textContent = `${meWeek.points} this week`;
  $("pts-streak").textContent = meDay.streak ? `${meDay.streak}-day streak` : "No streak yet";
  const m = data.me;
  $("pts-status").innerHTML = m.flagged
    ? `${icon("clock")} Points paused: your seat is flagged as possibly unattended. ${m.pending_minutes} min will count if staff confirm you're using it.`
    : m.earning ? `${icon("check")} Earning now. Keep going!`
    : isDemo() ? `${icon("pin")} Open a free seat on the Seats tab and tap “Check in here (demo)” to start earning.`
    : `${icon("pin")} Scan the QR code on your desk to start earning.`;

  const rows = data[period];
  const top = Math.max(1, ...rows.map((r) => r.points));
  $("board-sub").textContent = rows.length > 1
    ? `You and ${rows.length - 1} friend${rows.length === 2 ? "" : "s"}. Nobody else can see it.`
    : "Just you for now. Add friends on the Friends tab to compete.";
  $("board").innerHTML = rows.map((r, i) => `
    <li class="board-row ${r.me ? "me" : ""}">
      <span class="rank r${i + 1}">${i + 1}</span>
      <span class="avatar" aria-hidden="true">${esc((r.name[0] || "?").toUpperCase())}</span>
      <span class="grow">
        <b>${esc(r.name)}${r.me ? ' <span class="you">You</span>' : ""}</b>
        <span class="fine-line">${fmtMins(r.minutes)} studied${r.streak ? ` · ${icon("flame")} ${r.streak}-day streak` : ""}</span>
        <span class="board-bar"><span style="width:${(100 * r.points) / top}%"></span></span>
      </span>
      <span class="board-pts"><b>${r.points}</b><small>pts</small></span>
    </li>`).join("");
}

function renderToggle() {
  $("board-toggle").setAttribute("aria-pressed", String(onBoard));
  $("board-toggle").innerHTML = onBoard ? `${icon("eye")}Friends can see my points` : `${icon("eyeOff")}Hidden from friends' boards`;
}
$("board-toggle").onclick = () => { onBoard = !onBoard; storage.set("themis.onBoard", onBoard); load(); };
$("board-tabs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-period]");
  if (!b) return;
  period = b.dataset.period;
  storage.set("themis.boardPeriod", period);
  render();
});

load();
setInterval(() => { if (!document.hidden) load(); }, 15000);
