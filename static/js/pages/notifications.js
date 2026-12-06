requireAuth();
refreshChrome();

const root = $("#notif-root");
const KIND = {
  NEW_PERSON: { icon: "sparkle", color: "var(--gold)" },
  LIKE: { icon: "heart", color: "var(--rose)" },
  SUPER_LIKE: { icon: "star", color: "var(--violet)" },
  MATCH: { icon: "heart", color: "var(--rose)" },
  MESSAGE: { icon: "chat", color: "var(--info)" },
  SYSTEM: { icon: "info", color: "var(--muted)" },
};

function safeLink(link) { return typeof link === "string" && link.startsWith("/") && !link.startsWith("//") ? link : "#"; }

function render(items) {
  if (!items.length) {
    root.innerHTML = `<div class="empty"><div class="empty-art">${icon("bell")}</div><h3>You're all caught up</h3>
      <p class="muted">We'll let you know when someone likes you, when you match, and when someone new who fits you joins.</p></div>`;
    return;
  }
  root.innerHTML = items.map((n) => {
    const k = KIND[n.kind] || KIND.SYSTEM;
    const photo = n.actor ? safeUrl(n.actor.profile_photo_key) : null;
    const ico = n.actor
      ? `<div class="n-ico n-ico-photo">${avatar(photo, n.actor.display_name, "avatar-sm")}<span class="n-kind" style="background:${k.color}">${icon(k.icon)}</span></div>`
      : `<div class="n-ico" style="color:${k.color}">${icon(k.icon)}</div>`;
    const conn = n.ref && n.ref.startsWith("conn-");
    const pendingIn = conn && n.ref.startsWith("conn-in:") && n.live && n.live.status === "PENDING";
    return `<div class="notif ${n.read ? "" : "unread"}" data-link="${esc(safeLink(n.link))}" data-ref="${esc(n.ref || "")}"
        data-actor="${esc(n.actor ? n.actor.id : "")}" tabindex="0" role="link">
      ${ico}
      <div class="grow"><div class="t">${esc(n.title)}</div>${n.body ? `<div class="b">${esc(n.body)}</div>` : ""}
        ${statusLine(n)}
        <time title="${esc(fullDate(n.created_at))}">${fullDate(n.created_at)} &middot; ${timeAgo(n.created_at)}</time>
        ${pendingIn ? `<div class="n-actions">
          <button class="btn btn-primary btn-sm btn-auto" data-respond="accept">${icon("check")}Accept</button>
          <button class="btn btn-ghost btn-sm btn-auto" data-respond="decline">Decline</button></div>` : ""}
      </div>
      ${n.read ? "" : '<span class="unread-dot"></span>'}
    </div>`;
  }).join("");
}

const fullDate = (iso) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });

const CONN_STATUS = {
  PENDING: ["st-pending", "zap", "Pending"],
  ACCEPTED: ["st-matched", "check-circle", "Accepted"],
  DECLINED: ["st-passed", "x", "Declined"],
  BLOCKED: ["st-blocked", "ban", "Blocked"],
  CANCELLED: ["st-passed", "x", "Cancelled"],
};
const EVENT_STATUS = {
  GOING: ["st-matched", "check-circle", "Going"],
  NOT_GOING: ["st-passed", "x", "Not going"],
  ENDED: ["st-passed", "calendar", "Ended"],
  CANCELLED: ["st-passed", "x", "Event removed"],
};
function statusLine(n) {
  if (!n.live || !n.ref) return "";
  const isEvent = n.ref.startsWith("event:");
  const [cls, ic, label] = (isEvent ? EVENT_STATUS : CONN_STATUS)[n.live.status] || [];
  if (!label) return "";
  const when = n.live.at ? (isEvent ? ` &middot; ${icon("calendar")}${fullDate(n.live.at)}` : ` &middot; ${fullDate(n.live.at)}`) : "";
  return `<div class="n-status"><span class="status-pill ${cls}">${icon(ic)}${label}</span><span class="faint">${when}</span></div>`;
}

root.addEventListener("click", async (e) => {
  const item = e.target.closest(".notif");
  if (!item) return;
  const respond = e.target.closest("[data-respond]");
  if (respond) {
    e.stopPropagation();
    setLoading(respond, true, "...");
    try {
      const r = await api(`/api/people/${encodeURIComponent(item.dataset.actor)}/${respond.dataset.respond}`, { method: "POST" });
      toast.success(r.message, { title: respond.dataset.respond === "accept" ? "You're connected" : "Request declined" });
      if (r.connection === "CONNECTED") confetti();
      load();
    } catch (err) { setLoading(respond, false); showError(err); }
    return;
  }
  // Connection notices open the person's profile right here; others follow their link.
  if (item.dataset.ref.startsWith("conn-") && item.dataset.actor) { openProfilePopup(item.dataset.actor, { onChange: load }); return; }
  const link = item.dataset.link;
  if (link && link !== "#") location.href = link;
});
root.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && e.target.classList.contains("notif")) { e.preventDefault(); e.target.click(); }
});

const readAll = $("#read-all");
async function load() {
  try {
    const r = await api("/api/notifications");
    render(r.items);
    readAll.disabled = r.unread === 0;
  } catch (err) {
    showError(err);
    root.innerHTML = `<div class="empty"><h3>Couldn't load notifications</h3><p class="muted">Please refresh the page.</p></div>`;
  }
}
readAll.onclick = async () => {
  setLoading(readAll, true);
  try {
    const r = await api("/api/notifications/read-all", { method: "POST" });
    toast.success(r.message);
    setBadge("notifications", 0);
    $$(".notif.unread").forEach((n) => { n.classList.remove("unread"); const d = $(".unread-dot", n); if (d) d.remove(); });
    setLoading(readAll, false); readAll.disabled = true;
  } catch (err) { setLoading(readAll, false); showError(err); }
};
load();
// New request / like / match arrived while this page is open: show it right away.
document.addEventListener("live:counts", (e) => {
  const { counts, prev } = e.detail;
  if (counts.notifications > prev.notifications || counts.requests !== prev.requests) load();
});
