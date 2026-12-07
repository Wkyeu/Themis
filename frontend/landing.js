import { esc } from "./common.js";
import { icon } from "./icons.js";

document.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon); });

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
    `<div class="kpi"><span class="kpi-label">${label}</span><b class="kpi-value">${v}</b><span class="kpi-sub">${sub}</span></div>`).join("");
  const srcs = [...new Set(live.map((s) => s.source))].map((s) => SOURCE_WORDS[s] ?? s);
  document.getElementById("glance-src").innerHTML = srcs.length
    ? `Based on ${esc(srcs.join(" and "))}. Updates automatically.`
    : "No seat feed is running right now.";
}

load();
setInterval(load, 10000);
