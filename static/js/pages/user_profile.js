requireAuth();
refreshChrome();

const USER_ID = document.body.dataset.userId;
const root = $("#u-root");
const isMe = USER_ID === getUserIdFromToken();
$("#back-btn").onclick = () => (history.length > 1 ? history.back() : (location.href = "/home"));

async function load() {
  try {
    const p = await api(`/api/discovery/profile/${encodeURIComponent(USER_ID)}`);
    $("#u-title").textContent = isMe ? "How others see you" : p.display_name || "Profile";
    if (isMe) { p.compatibility = null; }
    let actions = "";
    if (isMe) actions = `<a class="btn btn-primary" href="/profile/edit" style="margin-top:22px">${icon("edit")}Edit profile</a>`;
    else if (p.status === "MATCHED") actions = `<div class="status-line"><span class="status-pill st-matched">${icon("check-circle")}Matched</span></div>
      <a class="btn btn-primary" href="/chat/${esc(p.match_id)}" style="margin-top:14px">${icon("send")}Message ${esc(p.display_name)}</a>`;
    else if (p.status === "LIKED_YOU") actions = `<div class="decision-bar">
        <button class="btn btn-ghost" data-d="PASS">${icon("x")}Decline</button>
        <button class="btn btn-primary" data-d="LIKE">${icon("heart")}Accept</button></div>`;
    else if (p.status === "PENDING") actions = `<div class="status-line">
        <span class="status-pill st-pending">${icon("zap")}${p.my_status === "SUPER_LIKED" ? "Super liked" : "Liked"} &middot; Pending</span>
        <button class="btn btn-ghost btn-sm btn-auto" data-d="PASS">Withdraw like</button></div>`;
    else actions = `${p.status === "PASSED" ? `<div class="status-line"><span class="status-pill st-passed">You passed before</span></div>` : ""}
      <div class="pd-actions">
        <button class="act act-lg act-pass" data-d="PASS" aria-label="Pass">${icon("x")}</button>
        <button class="act act-sm act-super" data-d="SUPER_LIKE" aria-label="Super like">${icon("star", "icon-fill")}</button>
        <button class="act act-lg act-like" data-d="LIKE" aria-label="Like">${icon("heart")}</button></div>`;
    root.innerHTML = profileDetailHtml(p, { actions: !isMe }) + actions;

    $$("[data-d]", root).forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      try {
        const r = await api("/api/discovery/swipe", { method: "POST", body: { target_user_id: p.id, decision: b.dataset.d } });
        if (r.matched) { confetti(); toast.success(r.message, { title: "It's a match!" }); load(); }
        else { toast.success(r.message); load(); }
      } catch (err) { b.disabled = false; showError(err); }
    }));
    const back = (ok) => { if (ok) setTimeout(() => (location.href = "/home"), 600); };
    const rep = $('[data-act="report"]', root), blk = $('[data-act="block"]', root);
    if (rep) rep.onclick = async () => back(await reportUser(p.id, p.display_name));
    if (blk) blk.onclick = async () => back(await blockUser(p.id, p.display_name));
  } catch (err) {
    showError(err);
    root.innerHTML = `<div class="empty"><div class="empty-art">${icon("user")}</div><h3>Profile unavailable</h3><p class="muted">${esc(err.message)}</p><a class="btn btn-primary btn-auto" href="/home">Back to Discover</a></div>`;
  }
}
load();
