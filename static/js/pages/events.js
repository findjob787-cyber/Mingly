requireAuth();
refreshChrome();

const list = $("#events-list");
let tab = "all";
let TYPES = [];                       // [{value, label, emoji}] from the server
let PLACES_ON = false;
const typeInfo = (v) => TYPES.find((t) => t.value === v) || { label: v, emoji: "✨" };
const fmtWhen = (d) => d.toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const me = () => getUserIdFromToken();

/* ---------------- buttons for the join flow ---------------- */
function joinBtn(e, cls = "btn-sm") {
  if (e.my_status === "HOST") {
    return `<span class="status-pill st-matched">${icon("crown")}You're hosting${e.pending_count ? ` &middot; <b>${e.pending_count} request${e.pending_count === 1 ? "" : "s"}</b>` : ""}</span>`;
  }
  if (e.my_status === "APPROVED") return `<button class="btn ${cls} btn-ghost" data-rsvp="leave" data-id="${esc(e.id)}">${icon("check")}Going</button>`;
  if (e.my_status === "PENDING") return `<button class="btn ${cls} btn-ghost" data-rsvp="leave" data-id="${esc(e.id)}" title="Tap to cancel your request">${icon("refresh")}Requested</button>`;
  if (e.my_status === "DECLINED") return `<span class="status-pill st-passed">Not accepted</span>`;
  return `<button class="btn ${cls} btn-primary" data-rsvp="join" data-id="${esc(e.id)}">${icon("plus")}Request to join</button>`;
}

function eventHtml(e) {
  const d = new Date(e.event_at);
  const t = typeInfo(e.event_type);
  return `<article class="event-card" data-open-event="${esc(e.id)}" tabindex="0" role="button" aria-label="Open ${esc(e.title)}">
    <div class="event-head">
      <div class="event-date"><b>${d.getDate()}</b><span>${d.toLocaleString(undefined, { month: "short" })}</span></div>
      <div style="flex:1;min-width:0">
        <span class="badge badge-match">${t.emoji} ${esc(e.type_label || t.label)}</span>
        <div class="event-title" style="margin-top:6px">${esc(e.title)}</div>
        <div class="event-meta" style="margin-top:4px">
          <span>${icon("calendar")}${fmtWhen(d)}</span>
          ${e.location ? `<span>${icon("pin")}${esc(e.location)}</span>` : ""}
        </div>
      </div>
    </div>
    ${e.description ? `<p class="muted event-desc-clamp">${esc(e.description)}</p><span class="event-more">Read more</span>` : ""}
    <div class="event-foot">
      <span class="faint event-host" data-profile="${esc(e.creator_id)}">${avatar(e.creator_photo, e.creator_name, "avatar-xs")}
        <span class="eh-text">${e.participant_count} going &middot; hosted by <strong>${esc(e.creator_name || "a member")}</strong></span></span>
      ${joinBtn(e)}
    </div>
  </article>`;
}

async function load() {
  try {
    const events = await api(tab === "mine" ? "/api/events/mine" : "/api/events");
    if (!events.length) {
      list.innerHTML = `<div class="empty"><div class="empty-art">${icon("calendar")}</div><h3>${tab === "mine" ? "You're not going to anything yet" : "No upcoming events"}</h3>
        <p class="muted">Host a party, kitty party, trek or club night and meet people in real life.</p>
        <div class="btn-stack"><button class="btn btn-primary" data-create>Host an event</button></div></div>`;
      $("[data-create]", list).onclick = openCreate;
      return;
    }
    list.innerHTML = events.map(eventHtml).join("");
  } catch (err) {
    showError(err);
    list.innerHTML = `<div class="empty"><h3>Couldn't load events</h3><p class="muted">Please refresh the page.</p></div>`;
  }
}

async function rsvp(btn, eventId, action, after) {
  setLoading(btn, true, action === "join" ? "Sending..." : "Updating...");
  try {
    const e = await api(`/api/events/${encodeURIComponent(eventId)}/${action}`, { method: "POST" });
    if (action === "join") toast.success(`The host of ${e.title} will accept your request. You can see the exact location and message the host now.`, { title: "Request sent" });
    else toast.info(`You're no longer going to ${e.title}.`, { title: "Removed" });
    load();
    if (after) after();
  } catch (err) { setLoading(btn, false); showError(err); }
}

/* ---------------- directions (Google Maps) ---------------- */
function openMaps(lat, lon, origin) {
  const q = new URLSearchParams({ api: "1", destination: `${lat},${lon}`, travelmode: "driving" });
  if (origin) q.set("origin", `${origin.latitude},${origin.longitude}`);
  window.open(`https://www.google.com/maps/dir/?${q}`, "_blank", "noopener");
}
function directions(lat, lon) {
  if (!navigator.geolocation) { openMaps(lat, lon); return; }
  const ask = () => navigator.geolocation.getCurrentPosition(
    (pos) => openMaps(lat, lon, pos.coords),
    () => {
      const card = openModal(`<div class="text-center">
        <div class="dialog-icon" style="background:var(--gradient);color:#fff">${icon("pin")}</div>
        <h2>Allow your location</h2>
        <p class="subtitle">We use it once to show the route from where you are to the event. Allow location for this site (the lock icon next to the address), then tap Try again.</p>
        <div class="btn-stack"><button class="btn btn-primary" data-retry>${icon("refresh")}Try again</button>
          <button class="btn btn-ghost" data-anyway>Open the map without my location</button></div></div>`);
      $("[data-retry]", card).onclick = () => { closeModal(); ask(); };
      $("[data-anyway]", card).onclick = () => { closeModal(); openMaps(lat, lon); };
    },
    { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
  );
  ask();
}

/* ---------------- event popup ---------------- */
function personHtml(a, e) {
  const canChat = e.my_status === "HOST" && !a.is_host;
  return `<div class="ev-person-wrap">
    <button type="button" class="ev-person" data-profile="${esc(a.id)}">
      ${avatar(a.photo, a.display_name, "avatar-md")}
      <span class="nm">${esc(a.is_me ? "You" : a.display_name || "Member")}</span>
      <span class="faint">${a.is_host ? "Host" : [a.age, a.city].filter(Boolean).map(esc).join(" &middot; ")}</span>
    </button>
    ${canChat ? `<button class="ev-chat-btn" data-chat="${esc(a.id)}" aria-label="Message ${esc(a.display_name || "member")}">${icon("chat")}</button>` : ""}
  </div>`;
}

function requestRowHtml(a) {
  return `<div class="ev-req-row">
    <button type="button" class="ev-req-who" data-profile="${esc(a.id)}">${avatar(a.photo, a.display_name, "avatar-sm")}
      <span><b>${esc(a.display_name || "Member")}</b><small class="faint">${[a.age, a.city].filter(Boolean).map(esc).join(" &middot; ")}</small></span></button>
    <div class="ev-req-btns">
      <button class="icon-btn" data-chat="${esc(a.id)}" aria-label="Message ${esc(a.display_name || "member")}" title="Message">${icon("chat")}</button>
      <button class="icon-btn" data-decide="decline" data-member="${esc(a.id)}" aria-label="Decline" title="Decline">${icon("x")}</button>
      <button class="btn btn-primary btn-sm btn-auto" data-decide="accept" data-member="${esc(a.id)}">${icon("check")}Accept</button>
    </div></div>`;
}

async function openEvent(eventId, chatWith) {
  openModal(`<div class="skeleton" style="height:360px;border-radius:22px"></div>`);
  let e;
  try { e = await api(`/api/events/${encodeURIComponent(eventId)}`); }
  catch (err) { closeModal(); showError(err); return; }
  const d = new Date(e.event_at);
  const past = d < new Date();
  const t = typeInfo(e.event_type);
  const host = e.my_status === "HOST";
  const member = e.my_status === "PENDING" || e.my_status === "APPROVED";
  const place = e.has_map ? `<div class="pd-section"><h4>Location</h4>
      <button type="button" class="ev-map" data-dir aria-label="Open directions in Google Maps">
        <img src="/event-map/${encodeURIComponent(e.id)}.png" alt="Map of ${esc(e.location || "the event location")}" loading="lazy" />
        <span class="ev-map-cta">${icon("pin")}Get directions</span></button>
      ${e.place_address ? `<p class="faint" style="margin:8px 2px 0">${esc(e.place_address)}</p>` : ""}</div>`
    : e.location && !host && !member ? `<p class="faint ev-lock">${icon("lock")}Request to join to see the exact location and directions.</p>` : "";
  const card = openModal(`<button class="icon-btn modal-close" aria-label="Close" data-close>${icon("x")}</button>
    <div class="ev-hero">
      <div class="event-date ev-date-lg"><b>${d.getDate()}</b><span>${d.toLocaleString(undefined, { month: "short" })}</span></div>
      <div><span class="badge badge-match">${t.emoji} ${esc(e.type_label || t.label)}</span>
        <h2 style="margin:8px 0 4px">${esc(e.title)}</h2>
        <div class="event-meta"><span>${icon("calendar")}${fmtWhen(d)}</span>${e.location ? `<span>${icon("pin")}${esc(e.location)}</span>` : ""}</div></div>
    </div>
    <button type="button" class="ev-host" data-profile="${esc(e.creator_id)}">
      ${avatar(e.creator_photo, e.creator_name, "avatar-sm")}
      <span><span class="faint">Hosted by</span><br><strong>${esc(host ? "You" : e.creator_name || "a member")}</strong></span>
      ${host ? "" : `<span class="ev-host-cta">View profile ${icon("chev")}</span>`}
    </button>
    ${member && !past ? `<button class="btn btn-secondary" data-chat-host style="margin-top:10px">${icon("chat")}Message the host</button>` : ""}
    ${place}
    ${e.description ? `<div class="pd-section"><h4>About this event</h4><p class="ev-desc">${esc(e.description)}</p></div>` : ""}
    ${host && e.requests.length ? `<div class="pd-section"><h4>Requests to join (${e.requests.length})</h4>
      <div class="ev-req-list">${e.requests.map(requestRowHtml).join("")}</div></div>` : ""}
    <div class="pd-section"><h4>${e.participant_count} going</h4>
      ${e.attendees.length ? `<div class="ev-people">${e.attendees.map((a) => personHtml(a, e)).join("")}</div>` : `<p class="muted" style="margin:0">No one yet. Be the first!</p>`}</div>
    <div class="ev-cta">${past ? `<span class="status-pill st-passed">This event has ended</span>` : joinBtn(e, "")}</div>`);
  $$("[data-profile]", card).forEach((b) => (b.onclick = () => { if (b.dataset.profile !== me()) openProfilePopup(b.dataset.profile); }));
  const btn = $("[data-rsvp]", card);
  if (btn) btn.onclick = () => rsvp(btn, e.id, btn.dataset.rsvp, () => openEvent(e.id));
  const dir = $("[data-dir]", card);
  if (dir) dir.onclick = () => directions(e.latitude, e.longitude);
  const ch = $("[data-chat-host]", card);
  if (ch) ch.onclick = () => openChat(e, null);
  $$("[data-chat]", card).forEach((b) => (b.onclick = () => openChat(e, b.dataset.chat)));
  $$("[data-decide]", card).forEach((b) => (b.onclick = async () => {
    setLoading(b, true, "");
    try {
      await api(`/api/events/${encodeURIComponent(e.id)}/requests/${encodeURIComponent(b.dataset.member)}/${b.dataset.decide}`, { method: "POST" });
      toast.success(b.dataset.decide === "accept" ? "They're going now and got a notification." : "Request declined.", { title: b.dataset.decide === "accept" ? "Accepted" : "Declined" });
      load(); openEvent(e.id);
    } catch (err) { setLoading(b, false); showError(err); }
  }));
  if (chatWith !== undefined) openChat(e, chatWith === me() ? null : chatWith);
}

/* ---------------- chat with the host (limited on Free / 149) ---------------- */
let chatPoll = null;
async function openChat(e, memberId) {
  clearInterval(chatPoll);
  const qs = memberId ? `?member=${encodeURIComponent(memberId)}` : "";
  const url = `/api/events/${encodeURIComponent(e.id)}/chat${qs}`;
  let th;
  try { th = await api(url); } catch (err) { showError(err); return; }
  const card = openModal(`<button class="icon-btn modal-close" aria-label="Close" data-close>${icon("x")}</button>
    <div class="evc-head">${avatar(th.other_photo, th.other_name, "avatar-sm")}<div><b>${esc(th.other_name || "Member")}</b><div class="faint">${esc(e.title)}</div></div></div>
    <div class="evc-body" id="evc-body"></div>
    <div class="evc-limit" id="evc-limit"></div>
    <form class="evc-form" id="evc-form"><input type="text" id="evc-input" maxlength="1000" placeholder="Ask about the event..." autocomplete="off" />
      <button class="send-btn" type="submit" aria-label="Send">${icon("send")}</button></form>`, { onClose: () => clearInterval(chatPoll) });
  const body = $("#evc-body", card), input = $("#evc-input", card), limitEl = $("#evc-limit", card);
  const paint = (t) => {
    th = t;
    body.innerHTML = t.messages.length ? t.messages.map((m) => `<div class="bubble ${m.mine ? "mine" : "theirs"}">${esc(m.body)}</div>
      <div class="bubble-meta ${m.mine ? "mine" : ""}">${new Date(m.created_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</div>`).join("")
      : `<p class="faint text-center" style="margin:auto">Say hi and ask anything about the event.</p>`;
    body.scrollTop = body.scrollHeight;
    if (t.limit == null) limitEl.innerHTML = `<span class="faint">${icon("check-circle")} Unlimited messages on your plan</span>`;
    else if (t.locked) limitEl.innerHTML = `<div class="alert alert-info" style="margin:0">${icon("lock")}<span>You've used all ${t.limit} messages in this chat. <a href="/plus?next=${encodeURIComponent(`/events?open=${e.id}`)}" style="font-weight:700;color:var(--coral)">Get ₹299 or above</a> for unlimited event chats.</span></div>`;
    else limitEl.innerHTML = `<span class="faint">${t.used}/${t.limit} messages used &middot; unlimited on ₹299 plan and above</span>`;
    input.disabled = !!t.locked;
    $("button[type=submit]", card).disabled = !!t.locked;
  };
  paint(th);
  $("#evc-form", card).addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    try { paint(await api(url, { method: "POST", body: { body: text } })); }
    catch (err) { input.value = text; showError(err); }
  });
  chatPoll = setInterval(async () => {
    if (!document.body.contains(body)) { clearInterval(chatPoll); return; }
    try { const t = await api(url); if (t.messages.length !== th.messages.length) paint(t); } catch (_) {}
  }, 5000);
  if (!th.locked) input.focus();
}

// One delegated handler: buttons act, the host opens a profile, the rest opens the event.
list.addEventListener("click", (ev) => {
  const btn = ev.target.closest("[data-rsvp]");
  if (btn) { ev.stopPropagation(); rsvp(btn, btn.dataset.id, btn.dataset.rsvp); return; }
  const host = ev.target.closest("[data-profile]");
  if (host) {
    ev.stopPropagation();
    if (host.dataset.profile !== me()) openProfilePopup(host.dataset.profile);
    return;
  }
  const card = ev.target.closest("[data-open-event]");
  if (card) openEvent(card.dataset.openEvent);
});
list.addEventListener("keydown", (ev) => {
  const card = ev.target.closest("[data-open-event]");
  if (card && ev.target === card && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); openEvent(card.dataset.openEvent); }
});

/* ---------------- host an event ---------------- */
function openCreate() {
  const minDate = new Date(Date.now() + 60 * 60 * 1000);
  minDate.setMinutes(minDate.getMinutes() - minDate.getTimezoneOffset());
  const card = openModal(`
    <h2>Host an event</h2>
    <p class="subtitle">Bring people together. Members near you will see it and ask to join.</p>
    <form id="new-event" novalidate>
      <div class="field"><label for="ev-type">Type of event</label>
        <select id="ev-type">${TYPES.map((t) => `<option value="${esc(t.value)}">${t.emoji} ${esc(t.label)}</option>`).join("")}</select></div>
      <div class="field hidden" id="ev-custom-wrap"><label for="ev-custom">What kind of event?</label>
        <input type="text" id="ev-custom" maxlength="60" placeholder="e.g. Bollywood dance night, Chai pe charcha" />
        <div class="input-hint"><span>We'll fix spelling automatically.</span></div></div>
      <div class="field"><label for="ev-title">Title</label><input type="text" id="ev-title" maxlength="150" placeholder="Rooftop sundowner" /></div>
      <div class="field ev-place"><label for="ev-loc">Location</label>
        <input type="text" id="ev-loc" maxlength="255" placeholder="${PLACES_ON ? "Search a venue, cafe or area" : "Venue or area"}" autocomplete="off" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="ev-sugg" />
        <div class="ev-sugg hidden" id="ev-sugg" role="listbox"></div>
        <div class="input-hint" id="ev-place-hint"><span>${PLACES_ON ? "Pick a suggestion so guests get the exact spot on the map." : ""}</span></div></div>
      <div class="field"><label for="ev-at">Date &amp; time</label><input type="datetime-local" id="ev-at" min="${minDate.toISOString().slice(0, 16)}" /></div>
      <div class="field"><label for="ev-desc">Description <span class="req">*</span></label><textarea id="ev-desc" maxlength="3000" rows="5" placeholder="What's the plan? Who is it for? Dress code, cover charge, how to find you... (minimum 50 words)"></textarea>
        <div class="input-hint"><span>Minimum 50 words</span><span id="ev-desc-count">0 / 50 words</span></div></div>
      <div class="alert" id="ev-alert"></div>
      <div class="btn-stack"><button class="btn btn-primary" id="ev-submit" type="submit">Publish event</button><button type="button" class="btn btn-ghost" data-close>Cancel</button></div>
    </form>`);
  wireWordCounter($("#ev-desc", card), $("#ev-desc-count", card), 50);
  const typeSel = $("#ev-type", card), customWrap = $("#ev-custom-wrap", card);
  typeSel.onchange = () => { customWrap.classList.toggle("hidden", typeSel.value !== "OTHER"); if (typeSel.value === "OTHER") $("#ev-custom", card).focus(); };

  // live place search: top 5 suggestions while typing
  let picked = null, timer = null, seq = 0;
  const loc = $("#ev-loc", card), sugg = $("#ev-sugg", card), hint = $("#ev-place-hint", card);
  const closeSugg = () => { sugg.classList.add("hidden"); loc.setAttribute("aria-expanded", "false"); };
  loc.addEventListener("input", () => {
    picked = null;
    hint.innerHTML = PLACES_ON ? "<span>Pick a suggestion so guests get the exact spot on the map.</span>" : "";
    clearTimeout(timer);
    const q = loc.value.trim();
    if (!PLACES_ON || q.length < 3) { closeSugg(); return; }
    timer = setTimeout(async () => {
      const my = ++seq;
      sugg.innerHTML = `<div class="ev-sugg-item faint">Searching&hellip;</div>`; sugg.classList.remove("hidden");
      try {
        const r = await api(`/api/events/places?q=${encodeURIComponent(q)}`);
        if (my !== seq) return;
        if (!r.results.length) { sugg.innerHTML = `<div class="ev-sugg-item faint">No places found. Try a nearby landmark.</div>`; return; }
        sugg.innerHTML = r.results.map((p, i) => `<button type="button" class="ev-sugg-item" role="option" data-i="${i}">
          ${icon("pin")}<span><b>${esc(p.name)}</b><small>${esc(p.address)}</small></span></button>`).join("");
        loc.setAttribute("aria-expanded", "true");
        $$(".ev-sugg-item[data-i]", sugg).forEach((b) => (b.onclick = () => {
          picked = r.results[+b.dataset.i];
          loc.value = picked.name;
          hint.innerHTML = `<span style="color:var(--success)">${icon("check-circle")} Exact spot saved: ${esc(picked.address)}</span>`;
          closeSugg();
        }));
      } catch (err) { if (my === seq) sugg.innerHTML = `<div class="ev-sugg-item faint">${esc(err.message)}</div>`; }
    }, 300);
  });
  card.addEventListener("click", (ev) => { if (!ev.target.closest(".ev-place")) closeSugg(); });

  $("#new-event", card).addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = $("#ev-alert", card);
    const title = $("#ev-title", card).value.trim();
    const at = $("#ev-at", card).value;
    const custom = $("#ev-custom", card).value.trim();
    if (typeSel.value === "OTHER" && custom.length < 2) { showInline(alertEl, "error", "Please write what kind of event it is."); return; }
    if (title.length < 3) { showInline(alertEl, "error", "Please give your event a title (3+ characters)."); return; }
    if (!at) { showInline(alertEl, "error", "Please pick a date and time."); return; }
    if (new Date(at) <= new Date()) { showInline(alertEl, "error", "The event time must be in the future."); return; }
    const descWords = wordCount($("#ev-desc", card).value);
    if (descWords < 50) { showInline(alertEl, "error", `Event description must be at least 50 words (you have ${descWords}).`); $("#ev-desc", card).focus(); return; }
    const btn = $("#ev-submit", card);
    setLoading(btn, true, "Publishing...");
    try {
      const ev = await api("/api/events", { method: "POST", body: {
        event_type: typeSel.value, custom_type: typeSel.value === "OTHER" ? custom : null, title,
        location: loc.value.trim() || null,
        place_address: picked ? picked.address : null, latitude: picked ? picked.lat : null, longitude: picked ? picked.lon : null,
        description: $("#ev-desc", card).value.trim(), event_at: new Date(at).toISOString(),
      } });
      closeModal();
      toast.success(`${ev.type_label} is live. You'll get a notification when someone asks to join.`, { title: "Your event is live" });
      load();
    } catch (err) { setLoading(btn, false); showError(err, alertEl); }
  });
}

$("#create-event-fab").onclick = openCreate;
$("#create-btn-desktop").onclick = openCreate;
$$("#tabs .chip").forEach((c) => (c.onclick = () => {
  $$("#tabs .chip").forEach((x) => x.classList.remove("chip-selected"));
  c.classList.add("chip-selected"); tab = c.dataset.tab; load();
}));

api("/api/events/types").then((r) => { TYPES = r.types; PLACES_ON = r.places; }).catch(() => {}).finally(() => {
  load();
  const qp = new URLSearchParams(location.search);
  if (qp.get("open")) openEvent(qp.get("open"), qp.get("chat") || undefined);
});
