import { esc } from "./common.js";
import { icon } from "./icons.js";

document.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon); });

// ---- motion (CSS only runs it when the device doesn't ask to reduce motion) -----------------
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
document.documentElement.classList.add("motion");
const stagger = (els, start, step, cls = "anim") => els.forEach((el, i) => {
  if (!el) return;
  el.classList.add(cls);
  el.style.setProperty("--d", `${(start + i * step).toFixed(2)}s`);
});
const hero = document.querySelector(".landing-hero .hero-text");
stagger([...hero.children], 0.05, 0.12);
// Sections fade up as they scroll into view.
const io = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
  for (const e of entries) if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
}, { threshold: 0.15 }) : null;
function reveal(els, step = 0.08) {
  els.forEach((el, i) => {
    el.classList.add("reveal");
    el.style.setProperty("--d", `${(i * step).toFixed(2)}s`);
    io ? io.observe(el) : el.classList.add("in");
  });
}
reveal([...document.querySelectorAll(".section-head")], 0);
reveal([...document.querySelectorAll(".step")]);
reveal([document.querySelector(".notice-plain")]);
// The illustrative preview map comes alive: seats switch between free and in use.
const pvSeats = [...document.querySelectorAll(".pv-seat")];
if (!calm) setInterval(() => {
  const s = pvSeats[Math.floor(Math.random() * pvSeats.length)];
  const free = !s.classList.contains("free");
  if (!free && pvSeats.filter((x) => x.classList.contains("free")).length <= 1) return;  // keep one free
  s.classList.toggle("free", free);
  s.textContent = free ? "✓" : "•";
  s.classList.add("flip");
  setTimeout(() => s.classList.remove("flip"), 600);
}, 2200);

// Count figures up from zero the first time they appear.
let counted = false;
function countUp(el, to) {
  if (calm || to === 0) { el.textContent = to; return; }
  const t0 = performance.now(), dur = 900;
  const step = (t) => {
    const k = Math.min(1, (t - t0) / dur);
    el.textContent = Math.round(to * (1 - Math.pow(1 - k, 3)));
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

const SOURCE_WORDS = { Live: "live camera", Replay: "replayed test footage", Simulated: "simulated seats", Manual: "staff reports" };

async function load() {
  let d;
  try {
    const r = await fetch("/api/seats", { cache: "no-store" });
    d = await r.json();
  } catch {
    document.getElementById("glance-src").textContent = "Couldn't reach the server. Try again in a moment.";
    return;
  }
  const live = d.seats.filter((s) => !s.stale);
  const free = live.filter((s) => s.state === "available");
  const prio = free.filter((s) => s.access?.priority_seat);
  const tiles = [
    ["Free seats", free.length, `of ${d.seats.length} seats`],
    ["Priority seats free", prio.length, "For students who need them"],
    ["Study zones", d.zones.length, "With seat maps"],
  ];
  document.getElementById("glance").innerHTML = tiles.map(([label, v, sub]) =>
    `<div class="kpi"><span class="kpi-label">${label}</span><b class="kpi-value" data-v="${v}">${counted ? v : 0}</b><span class="kpi-sub">${sub}</span></div>`).join("");
  if (!counted) {
    counted = true;
    const kpis = [...document.querySelectorAll("#glance .kpi")];
    reveal(kpis);
    kpis.forEach((k) => { const b = k.querySelector(".kpi-value"); countUp(b, Number(b.dataset.v)); });
  }
  const srcs = [...new Set(live.map((s) => s.source))].map((s) => SOURCE_WORDS[s] ?? s);
  document.getElementById("glance-src").innerHTML = srcs.length
    ? `Based on ${esc(srcs.join(" and "))}. Updates automatically.`
    : "No seat feed is running right now.";
}

load();
setInterval(load, 10000);
