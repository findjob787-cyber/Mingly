requireAuth();
refreshChrome();

const HINTS = {
  received: ["These people already like you", "Accept to match instantly — once it's mutual they move to Chats."],
  sent: ["People you liked", "Status stays pending until they like you back. Then you'll find them in Chats."],
  blocked: ["People you blocked", "They can't see you or message you. Unblock anytime."],
};
let data = { received: [], sent: [], blocked: [] };
let loaded = false;
let tab = new URLSearchParams(location.search).get("tab") || "received";
if (!HINTS[tab]) tab = "received";

const wrap = () => $("#likes");

function setTab(t) {
  tab = t;
  $$("#like-tabs [data-tab]").forEach((b) => { b.classList.toggle("on", b.dataset.tab === t); b.setAttribute("aria-selected", b.dataset.tab === t); });
  $("#hint-title").textContent = HINTS[t][0];
  $("#hint-sub").textContent = HINTS[t][1];
  history.replaceState(null, "", t === "received" ? "/likes" : `/likes?tab=${t}`);
  render();
}
$$("#like-tabs [data-tab]").forEach((b) => (b.onclick = () => setTab(b.dataset.tab)));

function counts() {
  $("#n-received").textContent = data.received.length;
  $("#n-sent").textContent = data.sent.length;
  $("#n-blocked").textContent = data.blocked.length;
  setBadge("likes", data.received.length);
}

function emptyState() {
  const E = {
    received: [icon("heart"), "No pending likes yet", "Complete your profile and add more photos — it's the fastest way to get noticed.", `<a class="btn btn-primary" href="/profile/edit">Improve my profile</a>`],
    sent: [icon("send"), "No pending likes", "Like people in Discover — they'll show up here as pending until they like you back.", `<a class="btn btn-primary" href="/home">Go to Discover</a>`],
    blocked: [icon("shield"), "You haven't blocked anyone", "Blocked people can't see your profile or message you.", ""],
  }[tab];
  return `<div class="empty" style="grid-column:1/-1"><div class="empty-art">${E[0]}</div><h3>${E[1]}</h3><p class="muted">${E[2]}</p>${E[3] ? `<div class="btn-stack">${E[3]}</div>` : ""}</div>`;
}

function tile(p) {
  const url = safeUrl(p.photos && p.photos[0]);
  const badge = p.super_like ? `<span class="badge badge-super">${icon("star", "icon-fill")}Super Like</span>`
    : p.compatibility ? `<span class="badge badge-match">${p.compatibility}%</span>` : "";
  const pill = tab === "received"
    ? `<span class="status-pill st-likes">${icon("heart")}Likes you &middot; Pending</span>`
    : `<span class="status-pill st-pending">${icon("zap")}Pending</span>`;
  return `<button class="like-tile" data-id="${esc(p.id)}" style="${url ? `background-image:url('${url}');background-position:${photoFocus(url)}` : ""}">
    ${url ? "" : `<span class="lt-initial">${esc((p.display_name || "?")[0])}</span>`}
    ${badge}
    <div class="lt-status">${pill}</div>
    <div class="lt-info"><div class="lt-name">${esc(p.display_name || "Someone")}${p.age ? `, ${p.age}` : ""}</div>
      <div class="faint" style="color:#e5d3ea">${p.distance_km != null ? `${p.distance_km} km away` : esc(p.city || "")}</div></div>
  </button>`;
}

function blockedRow(p) {
  return `<div class="blocked-row" style="grid-column:1/-1">
    ${avatar(p.profile_photo_key, p.display_name, "avatar-md")}
    <div class="grow"><div style="font-weight:700">${esc(p.display_name || "Someone")}${p.age ? `, ${p.age}` : ""}</div>
      <span class="status-pill st-blocked" style="margin-top:6px">${icon("ban")}Blocked</span></div>
    <button class="btn btn-ghost btn-sm btn-auto" data-unblock="${esc(p.id)}">Unblock</button>
  </div>`;
}

function render() {
  if (!loaded) return;
  counts();
  const list = data[tab];
  const el = wrap();
  el.className = "likes-grid";
  if (!list.length) { el.innerHTML = emptyState(); return; }
  if (tab === "blocked") {
    el.innerHTML = list.map(blockedRow).join("");
    $$("[data-unblock]", el).forEach((b) => (b.onclick = () => unblock(b.dataset.unblock, b)));
    return;
  }
  el.innerHTML = list.map(tile).join("");
  $$(".like-tile", el).forEach((t) => (t.onclick = () => open(t.dataset.id)));
}

async function open(id) {
  try {
    const p = await api(`/api/discovery/profile/${encodeURIComponent(id)}`);
    let actions;
    if (p.status === "LIKED_YOU") {
      actions = `<div class="decision-bar">
        <button class="btn btn-ghost" data-d="PASS">${icon("x")}Decline</button>
        <button class="btn btn-primary" data-d="LIKE">${icon("heart")}Accept</button></div>`;
    } else if (p.status === "PENDING") {
      actions = `<div class="status-line"><span class="status-pill st-pending">${icon("zap")}Liked &middot; Pending</span>
        <button class="btn btn-ghost btn-sm btn-auto" data-d="PASS">Withdraw like</button></div>`;
    } else if (p.status === "MATCHED") {
      actions = `<a class="btn btn-primary" style="margin-top:20px" href="/chat/${esc(p.match_id)}">${icon("send")}Open chat</a>`;
    } else {
      actions = `<div class="decision-bar"><button class="btn btn-ghost" data-d="PASS">${icon("x")}Pass</button>
        <button class="btn btn-primary" data-d="LIKE">${icon("heart")}Like</button></div>`;
    }
    const card = openModal(`
      <button class="icon-btn modal-close" data-close aria-label="Close">${icon("x")}</button>
      ${profileDetailHtml(p)}
      ${actions}`);
    $$("[data-d]", card).forEach((b) => (b.onclick = () => respond(p, b.dataset.d, b)));
    const removeAll = (ok) => { if (ok) { closeModal(); load(); } };
    const rep = $('[data-act="report"]', card), blk = $('[data-act="block"]', card);
    if (rep) rep.onclick = async () => removeAll(await reportUser(p.id, p.display_name));
    if (blk) blk.onclick = async () => removeAll(await blockUser(p.id, p.display_name));
  } catch (err) { showError(err); }
}

async function respond(p, decision, btn) {
  setLoading(btn, true);
  try {
    const r = await api("/api/discovery/swipe", { method: "POST", body: { target_user_id: p.id, decision } });
    closeModal();
    if (r.matched) {
      data.received = data.received.filter((x) => x.id !== p.id);
      data.sent = data.sent.filter((x) => x.id !== p.id);
      render();
      confetti();
      openModal(`<div class="match-modal"><h1 class="display-italic">It's a match!</h1>
        <p class="subtitle">You and ${esc(p.display_name)} can chat now. Their contact details are unlocked on their profile.</p>
        <div class="btn-stack"><a class="btn btn-primary" href="/chat/${esc(r.match_id)}">${icon("send")}Say hi</a>
        <a class="btn btn-ghost" href="/u/${esc(p.id)}">View full profile</a></div></div>`);
    } else {
      toast.success(r.message);
      load();
    }
  } catch (err) { setLoading(btn, false); showError(err); }
}

async function unblock(id, btn) {
  setLoading(btn, true);
  try {
    const r = await api("/api/discovery/unblock", { method: "POST", body: { user_id: id } });
    toast.success(r.message);
    data.blocked = data.blocked.filter((x) => x.id !== id);
    render();
  } catch (err) { setLoading(btn, false); showError(err); }
}

async function load() {
  try {
    const r = await api("/api/discovery/likes");
    data = { received: r.received || [], sent: r.sent || [], blocked: r.blocked || [] };
    loaded = true;
    render();
  } catch (err) {
    showError(err);
    wrap().innerHTML = `<div class="empty" style="grid-column:1/-1"><h3>Couldn't load likes</h3><p class="muted">Please refresh the page.</p></div>`;
  }
}
setTab(tab);
load();
