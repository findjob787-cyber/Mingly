requireAuth();
refreshChrome();

const root = $("#matches-root");

function render(items) {
  if (!items.length) {
    root.innerHTML = `<div class="empty"><div class="empty-art">${icon("chat")}</div><h3>No matches yet</h3>
      <p class="muted">When you and someone like each other, you'll be able to chat here.</p>
      <div class="btn-stack"><a class="btn btn-primary" href="/home">Start discovering</a></div></div>`;
    return;
  }
  const fresh = items.filter((m) => !m.last_message);
  const convos = items.filter((m) => m.last_message);
  root.innerHTML = `
    ${fresh.length ? `<div class="section-title"><h3>New matches</h3><span class="badge badge-match">${fresh.length}</span></div>
      <div class="new-matches">${fresh.map((m) => `
        <a class="nm-item" href="/chat/${esc(m.match_id)}"><span class="avatar-ring">${avatar(m.other_user.profile_photo_key, m.other_user.display_name, "")}</span>
        <span>${esc(m.other_user.display_name || "Someone")}</span></a>`).join("")}</div>` : ""}
    <div class="section-title"><h3>Messages</h3></div>
    ${convos.length ? convos.map((m) => {
      const lm = m.last_message;
      return `<a class="convo ${m.unread ? "unread" : ""}" href="/chat/${esc(m.match_id)}">
        ${avatar(m.other_user.profile_photo_key, m.other_user.display_name, "")}
        <div class="grow">
          <div class="nm"><span>${esc(m.other_user.display_name || "Someone")}${m.other_user.face_verified ? ` <svg class="icon" style="width:15px;height:15px;color:#8fcaff"><use href="#i-badge"/></svg>` : ""}</span><time>${timeAgo(lm.created_at)}</time></div>
          <div class="last">${lm.mine ? "You: " : ""}${esc(lm.body)}</div>
          ${!lm.mine && !m.unread ? "" : !lm.mine ? `<span class="your-turn">Your turn</span>` : ""}
        </div>
        ${m.unread ? `<span class="unread-dot" aria-label="${m.unread} unread"></span>` : ""}
      </a>`;
    }).join("") : `<p class="muted">Tap a new match above to start a conversation.</p>`}`;
}

let lastSig = "";
async function refresh(first = false) {
  try {
    const r = await api("/api/discovery/matches");
    // Only re-draw when something changed (new message, unread count, new match).
    const sig = JSON.stringify(r.items.map((m) => [m.match_id, m.unread, m.last_message && m.last_message.created_at]));
    if (first || sig !== lastSig) { lastSig = sig; render(r.items); }
  } catch (err) {
    if (!first) return; // background refresh: stay quiet, try again next time
    showError(err);
    root.innerHTML = `<div class="empty"><h3>Couldn't load chats</h3><p class="muted">Please refresh the page.</p></div>`;
  }
}
refresh(true);
// Live list without page reloads: new messages and unread counts appear on their own.
setInterval(() => { if (document.visibilityState === "visible") refresh(); }, 8000);
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") refresh(); });
// A new message arrived (or was read elsewhere): update the list right away instead of waiting for the timer.
document.addEventListener("live:counts", (e) => { if (e.detail.counts.messages !== e.detail.prev.messages) refresh(); });
