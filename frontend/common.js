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
export function deviceId() {
  let id = null;
  try { id = localStorage.getItem("themis.device"); } catch {}
  if (!id || !/^[A-Za-z0-9-]{8,64}$/.test(id)) {
    id = (crypto.randomUUID?.() ?? `d-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`);
    try { localStorage.setItem("themis.device", id); } catch {}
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
  get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};

// ?theme=light forces the light palette (handy for screenshots on dark-mode machines).
if (new URLSearchParams(location.search).get("theme") === "light") document.documentElement.dataset.theme = "light";
