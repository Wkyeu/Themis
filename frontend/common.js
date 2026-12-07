// Shared by the student and staff views.
export const STATES = {
  available:              { short: "Free",           long: "Free",                                  icon: "✓", desc: "Ready to take" },
  occupied:               { short: "In use",         long: "In use",                                icon: "•", desc: "Someone is there" },
  potentially_unattended: { short: "Unattended?",    long: "Belongings only — possibly unattended", icon: "!", desc: "Belongings flagged. Don't take yet." },
  under_verification:     { short: "Staff checking", long: "Staff are checking this seat",          icon: "…", desc: "May be released soon" },
  held:                   { short: "Held",           long: "Held for a student for a few minutes",  icon: "◷", desc: "Kept for the next student in line" },
  stale:                  { short: "No feed",        long: "Camera feed offline — state unknown",   icon: "?", desc: "Camera offline. Don't rely on it." },
};

export const SOURCE_BADGE = { Live: "LIVE", Replay: "REPLAY", Simulated: "SIM", Manual: "MANUAL" };

export const ACCESS = {
  near_lift:              "Near lift",
  near_entrance:          "Near entrance",
  step_free_route:        "Step-free route",
  near_accessible_toilet: "Near accessible toilet",
  near_water:             "Near water refill",
};

export const displayState = (seat) =>
  seat.stale ? "stale" : seat.held && !seat.heldForMe && seat.state === "available" ? "held" : seat.state;

// Anonymous device ID: a random string kept on this device only. No name, no account.
// ---- demo mode ---------------------------------------------------------------------------
// While a demo runs, every "themis.*" key is stored under "themis.demo.*" instead, so the
// demo never touches a visitor's real friends, points or check-ins. Exiting wipes it.
export function isDemo() {
  try { return localStorage.getItem("themis.demo.on") === "1"; } catch { return false; }
}
const key = (k) => (isDemo() && k.startsWith("themis.") && !k.startsWith("themis.demo.") ? "themis.demo." + k.slice(7) : k);

export function deviceId() {
  const k = key("themis.device");
  let id = null;
  try { id = localStorage.getItem(k); } catch {}
  const valid = id && /^[A-Za-z0-9-]{8,64}$/.test(id) && (!isDemo() || id.startsWith("demo-"));
  if (!valid) {
    const rand = crypto.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    id = (isDemo() ? "demo-" : "") + rand;
    try { localStorage.setItem(k, id); } catch {}
  }
  return id;
}

export function fmtDuration(s) {
  s = Math.max(0, Math.round(s));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

// Live updates: server-sent events, falling back to polling if SSE fails.
export function subscribe(onSnapshot, onStatus) {
  let es, pollTimer, closed = false;
  const poll = async () => {
    try {
      const r = await fetch("/api/seats", { cache: "no-store" });
      if (r.ok) { onSnapshot(await r.json()); onStatus("polling"); }
      else onStatus("offline");
    } catch { onStatus("offline"); }
  };
  const startPolling = () => {
    if (pollTimer) return;
    poll();
    pollTimer = setInterval(poll, 3000);
  };
  // ?poll in the URL forces polling (for networks or tools that break streaming).
  if ("EventSource" in window && !new URLSearchParams(location.search).has("poll")) {
    es = new EventSource("/api/stream");
    es.onmessage = (e) => {
      onStatus("live");
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      onSnapshot(JSON.parse(e.data));
    };
    es.onerror = () => { if (!closed) { onStatus("reconnecting"); startPolling(); } };
  } else startPolling();
  return () => { closed = true; es?.close(); clearInterval(pollTimer); };
}

// Clock offset so "time in state" uses server time even if the phone's clock is off.
export function makeClock() {
  let offset = 0;
  return {
    sync(serverTime) { offset = serverTime - Date.now() / 1000; },
    now() { return Date.now() / 1000 + offset; },
  };
}

export const storage = {
  get(k, d) { try { const v = localStorage.getItem(key(k)); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(key(k), JSON.stringify(v)); } catch {} },
};

async function demoStartCall() {
  const r = await fetch("/api/demo/start", {
    method: "POST", headers: { "Content-Type": "application/json", "X-Device": deviceId() },
    body: JSON.stringify({ name: storage.get("themis.name", "You") }),
  });
  if (!r.ok) throw new Error("demo start failed");
  const d = await r.json();
  const known = storage.get("themis.friends", []);
  const links = new Set(known.map((f) => f.link));
  storage.set("themis.friends", [...known, ...d.friends.filter((f) => !links.has(f.link)).map((f) => ({ ...f, invited: false, added: Date.now() }))]);
  storage.set("themis.staffToken", d.staff_token);
  return d;
}

/** Start a demo: switch to the demo identity and get sample friends from the server. */
export async function startDemo() {
  try { localStorage.setItem("themis.demo.on", "1"); } catch {}
  if (!storage.get("themis.name", "")) storage.set("themis.name", "You");
  await demoStartCall();
}

/** Make sure the server still knows this demo (it forgets on restart). Safe to call often. */
export function ensureDemo() { return isDemo() ? demoStartCall().catch(() => null) : Promise.resolve(null); }

/** End the demo, wipe all demo data on this device, and go back to sign-in. */
export async function endDemo() {
  try { await fetch("/api/demo/end", { method: "POST", headers: { "X-Device": deviceId() } }); } catch {}
  try {
    Object.keys(localStorage).filter((k) => k.startsWith("themis.demo.")).forEach((k) => localStorage.removeItem(k));
    sessionStorage.removeItem("themis.staff");
  } catch {}
  location.href = "/signin";
}

/** The demo bar: shown at the top of every page while a demo runs. */
export function demoBar(active) {
  if (!isDemo()) return;
  ensureDemo();
  const bar = document.createElement("div");
  bar.className = "demo-bar";
  bar.setAttribute("role", "region");
  bar.setAttribute("aria-label", "Demo mode");
  const views = [["student", "/app?view=standard", "Student"], ["access", "/app?view=access", "Accessibility"], ["staff", "/staff", "Staff"]];
  bar.innerHTML = `<div class="demo-in">
      <span class="demo-badge">DEMO</span>
      <span class="demo-text">Sample friends and data. Nothing here affects real students.</span>
      <nav class="demo-views" aria-label="Try as">${views.map(([k, href, label]) =>
        `<a href="${href}" ${k === active ? 'aria-current="page"' : ""}>${label}</a>`).join("")}</nav>
      <button class="demo-exit" type="button">Exit demo</button>
    </div>`;
  bar.querySelector(".demo-exit").onclick = () => { if (confirm("Exit the demo? Demo data on this device will be cleared.")) endDemo(); };
  document.querySelector(".appbar")?.after(bar);
}

// ?theme=light forces the light palette (handy for screenshots on dark-mode machines).
if (new URLSearchParams(location.search).get("theme") === "light") document.documentElement.dataset.theme = "light";
