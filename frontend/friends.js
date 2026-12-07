// Friends and study groups. Friendships are random link codes kept on this device;
// the phone re-announces them to the server so friends can see each other's seat
// (only while checked in by QR). Groups live only on this device.
import { esc, storage, deviceId, fmtDuration, demoBar, isDemo } from "./common.js";
import { icon } from "./icons.js";

const $ = (id) => document.getElementById(id);
const DEVICE = deviceId();
demoBar(null);
document.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon); });

let myName = storage.get("themis.name", "");
let paused = storage.get("themis.sharePaused", false);
let friends = storage.get("themis.friends", []);   // [{link, name, invited, added}]
let groups = storage.get("themis.groups", []);     // [{id, name, links: []}]
let status = new Map();                            // link -> server status
let mySeat = null;
let snap = null;                                   // /api/seats, for labels and "find seats together"
const suggestions = new Map();                     // group id -> {html, n}: survives the periodic re-render

const save = () => { storage.set("themis.friends", friends); storage.set("themis.groups", groups); };
const newCode = () => {
  const b = new Uint8Array(18);
  crypto.getRandomValues(b);
  return btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
};
const seatById = (sid) => snap?.seats.find((s) => s.id === sid);
const zoneName = (zid) => snap?.zones.find((z) => z.id === zid)?.name ?? zid;
const seatText = (sid) => { const s = seatById(sid); return s ? `Seat ${s.label} · ${zoneName(s.zone)}` : `Seat ${sid}`; };
const nameOf = (f) => status.get(f.link)?.name || f.name || "Pending invite";

function toast(msg) {
  const t = $("toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), 3500);
}

// ---- server sync ----------------------------------------------------------------------
async function sync() {
  try {
    const r = await fetch("/api/friends/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Device": DEVICE },
      body: JSON.stringify({ name: myName, paused, links: friends.map((f) => f.link) }),
    });
    if (!r.ok) return;
    const d = await r.json();
    status = new Map(d.friends.map((s) => [s.link, s]));
    mySeat = d.me?.seat ?? null;
    let changed = false;
    for (const f of friends) {
      const s = status.get(f.link);
      if (s?.name && s.name !== f.name) { f.name = s.name; changed = true; }
      if (s && s.status !== "pending" && f.invited) { f.invited = false; changed = true; toast(`${s.name} accepted your invite.`); }
    }
    if (changed) save();
  } catch { /* offline: keep showing the last known state */ }
  render();
}

async function loadSeats() {
  try { snap = await (await fetch("/api/seats", { cache: "no-store" })).json(); } catch {}
}

// ---- you ----------------------------------------------------------------------------------
$("my-name").value = myName;
$("my-name").addEventListener("change", () => {
  myName = $("my-name").value.trim().slice(0, 30);
  storage.set("themis.name", myName);
  sync();
});
function renderShare() {
  $("share-toggle").setAttribute("aria-pressed", String(!paused));
  $("share-toggle").innerHTML = paused ? `${icon("eyeOff")}Paused: friends can't see your seat` : `${icon("eye")}Sharing my seat with friends`;
}
$("share-toggle").onclick = () => { paused = !paused; storage.set("themis.sharePaused", paused); renderShare(); sync(); };

// ---- invites --------------------------------------------------------------------------------
function needName() {
  if (myName) return false;
  $("my-name").focus();
  toast("Add a display name first, so your friend knows who you are.");
  return true;
}

$("new-invite").innerHTML = `${icon("plus")}Create invite`;
$("new-invite").onclick = () => {
  if (needName()) return;
  const link = newCode();
  friends.push({ link, name: "", invited: true, added: Date.now() });
  save();
  showInvite(link);
  sync();
};

function inviteUrl(link) {
  const u = new URL("/friends", location.origin);
  u.searchParams.set("invite", link);
  u.searchParams.set("from", myName);
  return u.toString();
}

function showInvite(link) {
  const url = inviteUrl(link);
  const box = $("invite-box");
  box.hidden = false;
  box.innerHTML = `
    <img class="invite-qr" alt="QR code for your invite link" src="/api/qr?data=${encodeURIComponent(url)}">
    <div class="grow">
      <b>Show this QR to your friend, or send them the link.</b>
      <p class="fine-line">It works once. They'll see your seat only while you're checked in, and you'll see theirs.</p>
      <input class="input mono" readonly value="${esc(url)}" aria-label="Invite link">
      <div class="row">
        <button class="btn" id="copy-invite">${icon("copy")}Copy link</button>
        ${navigator.share ? `<button class="btn" id="share-invite">${icon("share")}Share</button>` : ""}
      </div>
    </div>`;
  $("copy-invite").onclick = async () => {
    try { await navigator.clipboard.writeText(url); toast("Invite link copied."); }
    catch { box.querySelector("input").select(); }
  };
  if (navigator.share) $("share-invite").onclick = () => navigator.share({ title: "Themis invite", text: `${myName} invited you to be friends on Themis`, url }).catch(() => {});
}

// Opening someone else's invite: /friends?invite=<link>&from=<name>
function handleInvite() {
  const p = new URLSearchParams(location.search);
  const link = p.get("invite"), from = (p.get("from") || "A friend").slice(0, 30);
  if (!link) return;
  const banner = $("invite-banner");
  const done = (msg) => {
    history.replaceState(null, "", "/friends");
    banner.hidden = true;
    if (msg) toast(msg);
    render();
  };
  if (friends.some((f) => f.link === link)) {
    const own = friends.find((f) => f.link === link)?.invited;
    return done(own ? "That's your own invite. Send it to a friend." : null);
  }
  banner.hidden = false;
  banner.innerHTML = `
    <span class="tile-ico">${icon("users")}</span>
    <div class="grow">
      <b>${esc(from)} invited you to be friends on Themis</b>
      <p class="fine-line">You'll see each other's seat, but only while checked in by QR. You can pause sharing or remove each other any time.</p>
      ${myName ? "" : `<label class="field"><span>Your display name</span><input class="input" id="accept-name" maxlength="30" placeholder="What ${esc(from)} will see"></label>`}
      <div class="row"><button class="btn primary" id="accept">Accept</button><button class="btn" id="ignore">Not now</button></div>
    </div>`;
  $("accept").onclick = () => {
    if (!myName) {
      const n = $("accept-name").value.trim();
      if (!n) { $("accept-name").focus(); return; }
      myName = n.slice(0, 30); storage.set("themis.name", myName); $("my-name").value = myName;
    }
    friends.push({ link, name: from, invited: false, added: Date.now() });
    save();
    done(`You and ${from} are now friends.`);
    sync();
  };
  $("ignore").onclick = () => done();
}

// ---- friends list ---------------------------------------------------------------------------
function friendRow(f) {
  const s = status.get(f.link);
  let line, cls = "away", action = "";
  if (!s || s.status === "pending") {
    line = f.invited ? "Invite sent. Waiting for them to open it." : "Connecting…";
    cls = "pending";
    if (f.invited) action = `<button class="link-btn" data-show="${esc(f.link)}">Show invite</button>`;
  } else if (s.status === "seated") {
    line = `${esc(seatText(s.seat))} · for ${fmtDuration(Date.now() / 1000 - s.since)}`;
    cls = "seated";
    action = `<a class="btn" href="/app#seat=${encodeURIComponent(s.seat)}">${icon("pin")}Show on map</a>`;
  } else {
    line = "Not checked in right now";
  }
  return `<li class="friend ${cls}">
    <span class="avatar" aria-hidden="true">${cls === "pending" && !f.name ? icon("plus") : esc((nameOf(f)[0] || "?").toUpperCase())}</span>
    <span class="grow"><b>${esc(nameOf(f))}</b><span class="fine-line">${line}</span></span>
    ${action}<button class="icon-btn small" data-remove="${esc(f.link)}" aria-label="Remove ${esc(nameOf(f))}">${icon("x")}</button>
  </li>`;
}

$("friends").addEventListener("click", (e) => {
  const rm = e.target.closest("[data-remove]")?.dataset.remove;
  const show = e.target.closest("[data-show]")?.dataset.show;
  if (show) showInvite(show);
  if (rm) {
    const f = friends.find((x) => x.link === rm);
    if (!confirm(`Remove ${nameOf(f)}? You'll both stop seeing each other's seat.`)) return;
    friends = friends.filter((x) => x.link !== rm);
    groups.forEach((g) => { g.links = g.links.filter((l) => l !== rm); });
    save(); sync();
  }
});

// ---- study groups ---------------------------------------------------------------------------
$("new-group").innerHTML = `${icon("plus")}New group`;
$("new-group").onclick = () => {
  const active = friends.filter((f) => status.get(f.link)?.status && status.get(f.link).status !== "pending");
  if (!active.length) { toast("Add a friend first. Groups are made from friends who've accepted."); return; }
  $("group-members").innerHTML = active.map((f) =>
    `<label class="chip"><input type="checkbox" value="${esc(f.link)}"> ${esc(nameOf(f))}</label>`).join("");
  $("group-form").hidden = false;
  $("group-name").focus();
};
$("group-cancel").onclick = () => { $("group-form").hidden = true; };
$("group-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const links = [...$("group-members").querySelectorAll("input:checked")].map((i) => i.value);
  if (!links.length) { toast("Pick at least one friend."); return; }
  groups.push({ id: newCode().slice(0, 10), name: $("group-name").value.trim().slice(0, 40), links });
  save();
  $("group-form").reset(); $("group-form").hidden = true;
  render();
});

const dist = (a, b) => Math.hypot(a.map.x - b.map.x, a.map.y - b.map.y);
const isFreeSeat = (s) => s.state === "available" && !s.stale && !s.held;

// Suggest n free seats close together: next to seated members if any, otherwise the tightest cluster.
function findTogether(members, n) {
  if (!snap) return { seats: [], note: "Seat data isn't loaded yet." };
  const anchors = members.map((m) => seatById(m.seat)).filter(Boolean);
  const free = snap.seats.filter(isFreeSeat);
  if (anchors.length) {
    const zoneCount = {};
    anchors.forEach((a) => { zoneCount[a.zone] = (zoneCount[a.zone] || 0) + 1; });
    const zone = Object.entries(zoneCount).sort((a, b) => b[1] - a[1])[0][0];
    const zoneAnchors = anchors.filter((a) => a.zone === zone);
    const picks = free.filter((s) => s.zone === zone)
      .sort((a, b) => Math.min(...zoneAnchors.map((x) => dist(a, x))) - Math.min(...zoneAnchors.map((x) => dist(b, x))))
      .slice(0, n);
    return { seats: picks, note: picks.length < n ? `Only ${picks.length} free near your group right now.` : `Near your group in ${zoneName(zone)}.` };
  }
  let best = null;
  for (const c of free) {
    const near = free.filter((s) => s.zone === c.zone).sort((a, b) => dist(a, c) - dist(b, c)).slice(0, n);
    const score = near.length < n ? Infinity : near.reduce((t, s) => t + dist(s, c), 0);
    if (!best || score < best.score) best = { score, near };
  }
  if (!best || best.score === Infinity) return { seats: best?.near ?? [], note: `There aren't ${n} free seats together right now.` };
  return { seats: best.near, note: `${n} free seats close together in ${zoneName(best.near[0].zone)}.` };
}

function groupCard(g) {
  const members = g.links.map((l) => ({ link: l, f: friends.find((f) => f.link === l), s: status.get(l) })).filter((m) => m.f);
  const seated = members.filter((m) => m.s?.status === "seated").map((m) => ({ seat: m.s.seat }));
  const sug = suggestions.get(g.id);
  const wanted = sug?.n ?? Math.max(1, members.length + 1 - seated.length - (mySeat ? 1 : 0));
  const chips = members.map((m) => `<span class="member ${m.s?.status === "seated" ? "seated" : ""}">
      <span class="avatar sm">${esc((nameOf(m.f)[0] || "?").toUpperCase())}</span>${esc(nameOf(m.f))}
      <span class="fine-line">${m.s?.status === "seated" ? esc(seatText(m.s.seat)) : "Not checked in"}</span></span>`).join("");
  return `<div class="group" data-group="${esc(g.id)}">
    <div class="group-top"><b>${esc(g.name)}</b>
      <span class="fine-line">${seated.length} of ${members.length} checked in</span>
      <button class="icon-btn small" data-delgroup="${esc(g.id)}" aria-label="Delete group ${esc(g.name)}">${icon("x")}</button></div>
    <div class="members">${chips || '<span class="fine-line">No members left in this group.</span>'}</div>
    <div class="row together">
      <label class="fine-line">Seats needed <input class="input count" type="number" min="1" max="8" value="${wanted}" data-count></label>
      <button class="btn primary" data-together>${icon("sparkles")}Find seats together</button>
    </div>
    <div class="suggest" data-suggest ${sug ? "" : "hidden"}>${sug?.html ?? ""}</div>
  </div>`;
}

$("groups").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-delgroup]")?.dataset.delgroup;
  if (del) { groups = groups.filter((g) => g.id !== del); save(); render(); return; }
  const btn = e.target.closest("[data-together]");
  if (!btn) return;
  const card = btn.closest("[data-group]");
  const g = groups.find((x) => x.id === card.dataset.group);
  await loadSeats();
  const seated = g.links.map((l) => status.get(l)).filter((s) => s?.status === "seated");
  const n = Math.min(8, Math.max(1, Number(card.querySelector("[data-count]").value) || 1));
  const { seats, note } = findTogether(seated, n);
  const box = card.querySelector("[data-suggest]");
  box.hidden = false;
  box.innerHTML = `<p class="fine-line">${esc(note)}</p>` + (seats.length ? `<div class="chips">${seats.map((s) =>
    `<a class="chip" href="/app#seat=${encodeURIComponent(s.id)}">${icon("pin")}Seat ${esc(s.label)}</a>`).join("")}</div>
    <p class="fine-line">Free right now. Open a seat to add it to your wishlist if it gets taken first.</p>` : "");
  suggestions.set(g.id, { html: box.innerHTML, n });
});

// ---- render ---------------------------------------------------------------------------------------
function render() {
  renderShare();
  $("my-status").innerHTML = mySeat
    ? `${icon("pin")} You're checked in at ${esc(seatText(mySeat))}${paused ? " (not shared)" : ""}.`
    : isDemo() ? `${icon("pin")} You're not checked in. In the demo, open a free seat on the Seats tab and tap “Check in here (demo)”.`
    : `${icon("pin")} You're not checked in. Scan the QR code on your desk so friends can find you.`;
  const accepted = friends.filter((f) => !f.invited || status.get(f.link)?.status !== "pending");
  $("fr-sub").textContent = friends.length
    ? `${accepted.filter((f) => status.get(f.link)?.status === "seated").length} of ${friends.length} checked in right now.`
    : "No friends yet. Create an invite above.";
  $("friends").innerHTML = friends.map(friendRow).join("") || `<li class="empty">Your friends will appear here.</li>`;
  $("groups").innerHTML = groups.map(groupCard).join("") || `<p class="empty">No study groups yet.</p>`;
}

handleInvite();
await loadSeats();
sync();
setInterval(() => { if (!document.hidden) sync(); }, 8000);
setInterval(() => { if (!document.hidden) loadSeats(); }, 30000);
