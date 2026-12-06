/* Discover: an Instagram-style feed of profiles. Scroll through everyone,
   swipe/tap through each person's photos, like or super like right on the
   post. Nobody disappears from the feed - liking only changes the badge. */
requireAuth();
captureLocationAndSend();
refreshChrome();

const feed = $("#feed");
const moreEl = $("#feed-more");
let posts = new Map(); // id -> card data
let nextOffset = null;
let loading = false;
let query = "";
let sortMode = "best";
let FREE_UNLOCKS = 5;
let superLeft = null;
try { sortMode = localStorage.getItem("mg_sort") || "best"; } catch (_) {}

/* ---------------- rendering ---------------- */
function statusPill(p) {
  if (p.my_status === "MATCHED") return `<span class="status-pill st-matched">${icon("check-circle")}Matched</span>`;
  if (p.my_status === "SUPER_LIKED") return `<span class="status-pill st-pending">${icon("star", "icon-fill")}Super liked &middot; pending</span>`;
  if (p.my_status === "LIKED") return `<span class="status-pill st-pending">${icon("heart")}Liked &middot; pending</span>`;
  if (p.liked_you) return `<span class="status-pill st-likes">${icon("heart")}Likes you</span>`;
  return "";
}

function hint(p) {
  if (p.near_age) return `<div class="post-hint">${icon("info")}Just outside your age range</div>`;
  if (p.outside_distance) return `<div class="post-hint">${icon("pin")}A bit further than your distance</div>`;
  return "";
}

function lockedPost(p) {
  return `<article class="post post-locked" data-id="${esc(p.id)}">
    <div class="pd-carousel locked-art"><div class="pd-slide"><span class="av-letter">${esc(p.initial || "?")}</span></div>
      <div class="glass-lock">
        <div class="gl-icon">${icon("lock")}</div>
        <h3>Unlock this profile</h3>
        <p>${p.compatibility != null ? `<strong>${p.compatibility}% match</strong> &middot; ` : ""}${p.age ? `${p.age} yrs` : ""}${p.distance_km != null ? ` &middot; ${p.distance_km} km away` : p.city ? ` &middot; ${esc(p.city)}` : ""}</p>
        <p class="faint">Free members see ${FREE_UNLOCKS} full profiles a day. Upgrade to see everyone.</p>
        <button class="btn btn-primary btn-sm btn-auto" data-unlock>${icon("crown")}Unlock with Plus</button>
      </div></div>
  </article>`;
}

function postHtml(p) {
  if (p.locked) return lockedPost(p);
  const liked = p.my_status === "LIKED" || p.my_status === "SUPER_LIKED";
  const place = p.distance_km != null ? `${p.distance_km} km away` : p.city || "";
  const bio = p.bio || "";
  const longBio = bio.length > 140;
  return `<article class="post" data-id="${esc(p.id)}">
    <header class="post-head">
      <button type="button" class="post-who" data-open>
        ${avatar(p.photos && p.photos[0], p.display_name, "avatar-sm")}
        <span class="post-name">
          <strong>${esc(p.display_name || "Someone")}${p.age ? `, ${p.age}` : ""}</strong>
          ${trustBadge(p, true)}
          <span class="faint">${[esc(place), p.activity ? esc(p.activity) : ""].filter(Boolean).join(" &middot; ")}</span>
        </span>
      </button>
      ${p.compatibility != null ? `<span class="compat-pill">${icon("star", "icon-fill")}${p.compatibility}%</span>` : ""}
    </header>
    <div class="post-media" data-dbl>${photoCarousel(p.photos, p.display_name)}<span class="heart-burst">${icon("heart", "icon-fill")}</span></div>
    <div class="post-actions">
      <button type="button" class="pa-btn ${liked ? "on" : ""}" data-like aria-pressed="${liked}" aria-label="${liked ? "Withdraw like" : "Like"}">${icon("heart", liked ? "icon-fill" : "")}</button>
      <button type="button" class="pa-btn pa-super ${p.my_status === "SUPER_LIKED" ? "on" : ""}" data-super aria-label="Super like">${icon("star", p.my_status === "SUPER_LIKED" ? "icon-fill" : "")}</button>
      ${p.my_status === "MATCHED" && p.match_id
        ? `<a class="pa-btn" href="/chat/${esc(p.match_id)}" aria-label="Message">${icon("send")}</a>` : ""}
      <button type="button" class="pa-btn pa-pass" data-pass aria-label="Not interested">${icon("x")}</button>
      <span class="grow"></span>
      ${statusPill(p)}
    </div>
    <div class="post-body">
      ${p.reasons && p.reasons[0] ? `<div class="post-reason">${icon("heart")}${esc(p.reasons[0])}</div>` : ""}
      ${bio ? `<p class="post-bio ${longBio ? "clamped" : ""}"><strong>${esc((p.display_name || "").split(" ")[0])}</strong> ${esc(bio)}</p>
        ${longBio ? `<button type="button" class="post-more" data-more>more</button>` : ""}` : ""}
      ${(p.interests || []).length ? `<div class="post-tags">${p.interests.slice(0, 6).map((i) => `<span class="tag">${esc(i)}</span>`).join("")}</div>` : ""}
      ${hint(p)}
      <button type="button" class="post-view" data-open>View full profile</button>
    </div>
  </article>`;
}

function emptyHtml() {
  return `<div class="empty">
    <div class="empty-art">${icon("compass")}</div>
    <h3>${query ? "No one matches your search" : "No one here yet"}</h3>
    <p class="muted">${query ? "Try another name, city or interest." : "Widen your age range or distance, or check back soon. New people join every day and we'll notify you when someone who matches you does."}</p>
    <div class="btn-stack"><button class="btn btn-primary" data-filters>Adjust filters</button></div></div>`;
}

/* ---------------- loading (infinite scroll) ---------------- */
async function load(reset = true) {
  if (loading) return;
  loading = true;
  if (reset) {
    posts = new Map(); nextOffset = null;
    feed.innerHTML = '<div class="post skeleton" style="height:560px"></div>';
  }
  try {
    const qs = new URLSearchParams({ sort: sortMode, offset: reset ? 0 : nextOffset });
    if (query) qs.set("q", query);
    const focus = new URLSearchParams(location.search).get("focus");
    if (focus && reset) qs.set("focus", focus);
    const r = await api(`/api/discovery/deck?${qs}`);
    FREE_UNLOCKS = r.free_unlocks_per_day || 5;
    superLeft = r.super_likes_left;
    nextOffset = r.next_offset;
    const fresh = r.cards.filter((c) => !posts.has(c.id));
    fresh.forEach((c) => posts.set(c.id, c));
    const html = fresh.map(postHtml).join("");
    if (reset) feed.innerHTML = html || emptyHtml();
    else feed.insertAdjacentHTML("beforeend", html);
    moreEl.innerHTML = nextOffset != null ? '<div class="post skeleton" style="height:120px"></div>'
      : posts.size ? `<p class="faint text-center">${icon("check-circle")} You're all caught up. New people join every day.</p>` : "";
  } catch (err) {
    showError(err);
    if (reset) feed.innerHTML = `<div class="empty"><h3>Couldn't load profiles</h3><p class="muted">${esc(err.message)}</p><button class="btn btn-primary btn-auto" data-retry>Try again</button></div>`;
  } finally { loading = false; }
}

new IntersectionObserver((entries) => {
  if (entries.some((e) => e.isIntersecting) && nextOffset != null) load(false);
}, { rootMargin: "800px 0px" }).observe(moreEl);

/* ---------------- like / super like ---------------- */
function updatePost(id) {
  const el = feed.querySelector(`.post[data-id="${CSS.escape(id)}"]`);
  if (!el) return;
  const fresh = document.createElement("div");
  fresh.innerHTML = postHtml(posts.get(id));
  const newEl = fresh.firstElementChild;
  // Keep the photo the person was looking at.
  const oldCar = $("[data-carousel]", el), newCar = $("[data-carousel]", newEl);
  el.replaceWith(newEl);
  if (oldCar && newCar && +oldCar.dataset.i) requestAnimationFrame(() => _carouselShow(newCar, +oldCar.dataset.i));
}

async function act(id, decision) {
  const p = posts.get(id);
  if (!p) return;
  try {
    const r = await api("/api/discovery/swipe", { method: "POST", body: { target_user_id: id, decision } });
    if (r.super_likes_left != null) superLeft = r.super_likes_left;
    if (r.matched) {
      p.my_status = "MATCHED"; p.match_id = r.match_id;
      updatePost(id);
      celebrate(p, r.match_id);
      return;
    }
    p.my_status = r.status === "PASSED" ? null : r.status;
    updatePost(id);
    if (decision === "SUPER_LIKE") toast.success(r.message, { title: "Super Like sent" });
    else if (decision === "LIKE") toast.success(r.message, { title: "Liked" });
    else toast.info(r.message, { title: "Like withdrawn" });
  } catch (err) { showError(err); }
}

function burst(postEl) {
  const h = $(".heart-burst", postEl);
  if (!h) return;
  h.classList.remove("go"); void h.offsetWidth; h.classList.add("go");
}

let lastTap = { id: null, t: 0 };
feed.addEventListener("click", (e) => {
  const post = e.target.closest(".post");
  if (e.target.closest("[data-retry]")) { load(); return; }
  if (e.target.closest("[data-filters]")) { openFilters(); return; }
  if (!post) return;
  const id = post.dataset.id;
  const p = posts.get(id);
  if (e.target.closest("[data-unlock]")) {
    openPaywall("Upgrade to Mingly Plus to see every profile clearly, with no daily limit.", { title: "See everyone in Discover" });
    return;
  }
  if (!p || p.locked) return;
  if (e.target.closest("[data-open]")) { openProfile(id); return; }
  if (e.target.closest("[data-more]")) { $(".post-bio", post).classList.remove("clamped"); e.target.remove(); return; }
  if (e.target.closest("[data-pass]")) { passPost(id); return; }
  if (e.target.closest("[data-like]")) {
    if (p.my_status === "MATCHED") { toast.info(`You and ${p.display_name} are already matched.`, { title: "Matched" }); return; }
    const liked = p.my_status === "LIKED" || p.my_status === "SUPER_LIKED";
    if (!liked) burst(post);
    act(id, liked ? "PASS" : "LIKE");
    return;
  }
  if (e.target.closest("[data-super]")) {
    if (p.my_status === "MATCHED" || p.my_status === "SUPER_LIKED") return;
    if (superLeft === 0) { openPaywall("You're out of Super Likes. Get more with Mingly Plus.", { title: "Out of Super Likes" }); return; }
    burst(post);
    act(id, "SUPER_LIKE");
    return;
  }
  // Photo: one tap opens the full profile, a double tap likes (like Instagram).
  if (e.target.closest("[data-dbl]") && !e.target.closest("[data-car]")) {
    if (Date.now() < suppressTapUntil) return; // that "click" was the end of a drag/swipe
    const now = Date.now();
    clearTimeout(tapTimer);
    if (lastTap.id === id && now - lastTap.t < 300) {
      lastTap = { id: null, t: 0 };
      burst(post);
      if (!p.my_status) act(id, "LIKE");
    } else {
      lastTap = { id, t: now };
      tapTimer = setTimeout(() => { if (lastTap.id === id) { lastTap = { id: null, t: 0 }; openProfile(id); } }, 300);
    }
  }
});
let tapTimer = null;
let suppressTapUntil = 0;

/* Pass = hide the card (swipe left / X button). */
async function passPost(id) {
  const el = feed.querySelector(`.post[data-id="${CSS.escape(id)}"]`);
  const p = posts.get(id);
  if (!el || !p) return;
  el.classList.add("leaving", "to-left");
  setTimeout(() => { el.remove(); posts.delete(id); }, 300);
  try { await api("/api/discovery/swipe", { method: "POST", body: { target_user_id: id, decision: "PASS" } }); }
  catch (err) { showError(err); }
}

/* Swipe the card (outside the photo, which slides through pictures):
   right = like, left = pass. */
let swipe = null;
feed.addEventListener("pointerdown", (e) => {
  const post = e.target.closest(".post");
  if (!post || post.classList.contains("skeleton") || e.target.closest(".post-media, button, a")) return;
  if (e.pointerType === "mouse" && e.button !== 0) return;
  swipe = { post, x: e.clientX, y: e.clientY, dx: 0, on: false };
});
feed.addEventListener("pointermove", (e) => {
  if (!swipe) return;
  const dx = e.clientX - swipe.x, dy = e.clientY - swipe.y;
  if (!swipe.on) {
    if (Math.abs(dy) > 12 && Math.abs(dy) > Math.abs(dx)) { swipe = null; return; } // vertical scroll
    if (Math.abs(dx) < 12) return;
    swipe.on = true; swipe.post.style.transition = "none";
    try { swipe.post.setPointerCapture(e.pointerId); } catch (_) {}
  }
  swipe.dx = dx;
  swipe.post.style.transform = `translateX(${dx}px) rotate(${dx / 40}deg)`;
  swipe.post.classList.toggle("sw-like", dx > 40);
  swipe.post.classList.toggle("sw-pass", dx < -40);
});
function endSwipe() {
  if (!swipe) return;
  const { post, dx, on } = swipe; swipe = null;
  if (!on) return;
  post.style.transition = ""; post.style.transform = "";
  post.classList.remove("sw-like", "sw-pass");
  suppressTapUntil = Date.now() + 350;
  const id = post.dataset.id, p = posts.get(id);
  if (dx > 110 && p && !p.locked) {
    if (!p.my_status) { burst(post); act(id, "LIKE"); }
  } else if (dx < -110 && p && !p.locked && p.my_status !== "MATCHED") passPost(id);
}
feed.addEventListener("pointerup", endSwipe);
feed.addEventListener("pointercancel", endSwipe);
document.addEventListener("carousel:dragged", () => { suppressTapUntil = Date.now() + 350; });

/* ---------------- full profile + match ---------------- */
function celebrate(person, matchId) {
  confetti();
  const me = window.ME || {};
  openModal(`
    <div class="match-modal">
      <div class="match-avatars">${avatar(me.profile_photo_key, me.display_name, "")}${avatar(person.photos && person.photos[0], person.display_name, "")}</div>
      <h1 class="display-italic">It's a match!</h1>
      <p class="subtitle">You and ${esc(person.display_name)} like each other. Don't keep them waiting.</p>
      <div class="btn-stack">
        <a class="btn btn-primary" href="/chat/${esc(matchId)}">${icon("send")}Send a message</a>
        <button class="btn btn-ghost" data-close>Keep browsing</button>
      </div>
    </div>`);
}

async function openProfile(userId) {
  try {
    const p = await api(`/api/discovery/profile/${encodeURIComponent(userId)}`);
    const liked = p.my_status === "LIKED" || p.my_status === "SUPER_LIKED";
    const card = openModal(`
      <button class="icon-btn modal-close" data-close aria-label="Close">${icon("x")}</button>
      ${profileDetailHtml(p)}
      <div class="pd-actions">
        ${p.matched ? `<a class="btn btn-primary" href="/chat/${esc(p.match_id)}">${icon("send")}Message ${esc(p.display_name)}</a>` : `
        <button class="act act-sm act-super" data-d="SUPER_LIKE" aria-label="Super like">${icon("star", "icon-fill")}</button>
        <button class="act act-lg act-like ${liked ? "on" : ""}" data-d="${liked ? "PASS" : "LIKE"}" aria-label="${liked ? "Withdraw like" : "Like"}">${icon("heart", liked ? "icon-fill" : "")}</button>`}
      </div>`);
    $$("[data-d]", card).forEach((b) => (b.onclick = () => { closeModal(); act(p.id, b.dataset.d); }));
    const after = (ok) => { if (ok) { closeModal(); posts.delete(p.id); const el = feed.querySelector(`.post[data-id="${CSS.escape(p.id)}"]`); if (el) el.remove(); } };
    const rep = $('[data-act="report"]', card), blk = $('[data-act="block"]', card);
    if (rep) rep.onclick = async () => after(await reportUser(p.id, p.display_name));
    if (blk) blk.onclick = async () => after(await blockUser(p.id, p.display_name));
  } catch (err) { showError(err); }
}

/* ---------------- search, sort, filters ---------------- */
let searchTimer = null;
$("#feed-q").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { query = e.target.value.trim(); load(); }, 350);
});

function setSort(mode, reload = true) {
  const isPeople = mode === "people";
  $("#people-panel").classList.toggle("hidden", !isPeople);
  ["feed", "feed-more", "feed-q", "deck-filter", "profile-nudge"].forEach((id) => {
    const el = document.getElementById(id);
    const box = id === "feed-q" ? el.closest(".people-search") : el;
    if (box) box.classList.toggle("hidden", isPeople);
  });
  $$("#deck-sort [data-sort]").forEach((b) => b.classList.toggle("on", b.dataset.sort === mode));
  if (isPeople) { window.PeopleTab && window.PeopleTab.show(new URLSearchParams(location.search).get("open")); return; }
  sortMode = mode;
  try { localStorage.setItem("mg_sort", mode); } catch (_) {}
  if (reload) load();
}
$$("#deck-sort [data-sort]").forEach((b) => (b.onclick = async () => {
  if (b.dataset.sort === "nearby" && !(window.ME && window.ME.latitude != null)) {
    toast.info("Allow location to see people nearest to you first.");
    const ok = await captureLocationAndSend({ force: true });
    if (!ok) { toast.error("Location is off. Turn it on in your browser settings to sort by distance."); return; }
  }
  setSort(b.dataset.sort);
}));
if (sortMode !== "best" && sortMode !== "nearby") sortMode = "best";
setSort(sortMode, false);
{ const q = new URLSearchParams(location.search); if (q.get("tab") === "people" || q.get("open")) setSort("people", false); }

const GENDER_LABEL = { WOMEN: "Women", MEN: "Men", EVERYONE: "Everyone" };
const DIST_OPTIONS = [[10, "10 km"], [25, "25 km"], [50, "50 km"], [100, "100 km"], [250, "250 km"], [10000, "Anywhere"]];
let prefs = null;

function paintFilterLabel() {
  if (!prefs) return;
  const max = prefs.preferred_max_age >= 80 ? "80+" : prefs.preferred_max_age;
  const where = !prefs.has_location || prefs.max_distance_km >= 10000 ? "anywhere" : `within ${prefs.max_distance_km} km`;
  const lbl = $("#deck-filter-label");
  if (!lbl) return;
  lbl.innerHTML = `Showing <strong>${esc(GENDER_LABEL[prefs.interested_in] || "Everyone")}</strong>, age <strong>${prefs.preferred_min_age}&ndash;${max}</strong>, <strong>${where}</strong> &middot; Edit`;
}

async function loadPrefs() {
  try {
    const me = await api("/api/profile/me");
    prefs = { preferred_min_age: me.preferred_min_age, preferred_max_age: me.preferred_max_age,
      interested_in: me.interested_in || "EVERYONE", max_distance_km: me.max_distance_km || 100, has_location: me.latitude != null };
    paintFilterLabel();
    // No location yet: ask every visit (people from everywhere are shown meanwhile).
    showLocationBanner($("#location-banner"), me, { onEnabled: () => { prefs.has_location = true; paintFilterLabel(); load(); } });
  } catch (_) { /* label stays "Filters" */ }
}

function openFilters() {
  const p = prefs || { preferred_min_age: 18, preferred_max_age: 60, interested_in: "EVERYONE" };
  const card = openModal(`
    <button class="icon-btn modal-close" aria-label="Close" data-close>${icon("x")}</button>
    <h2 style="margin:4px 0 2px">Discover filters</h2>
    <p class="subtitle" style="margin:0">Choose who appears in your feed.</p>
    <div class="filter-row"><h4>Show me</h4>
      <div class="chip-group" id="f-gender">${Object.entries(GENDER_LABEL).map(([v, l]) =>
        `<button type="button" class="chip ${p.interested_in === v ? "chip-selected" : ""}" data-v="${v}">${l}</button>`).join("")}</div></div>
    <div class="filter-row"><div class="range-head"><h4 style="margin:0">Maximum distance</h4><strong id="f-dist-label"></strong></div>
      <input type="range" id="f-dist" min="2" max="500" step="1" value="${Math.min(500, p.max_distance_km || 100)}" aria-label="Maximum distance" />
      <p class="faint" style="font-size:13px;margin:8px 2px 0">${p.has_location
        ? "People closest to you are shown first; others follow after them."
        : "Location is off, so you'll see people from everywhere until you allow it."}</p></div>
    <div class="filter-row"><div class="range-head"><h4 style="margin:0">Age range</h4><strong id="f-age-label"></strong></div>
      <div class="dual-range">
        <input type="range" id="f-min" min="18" max="80" value="${Math.min(80, p.preferred_min_age)}" aria-label="Minimum age" />
        <input type="range" id="f-max" min="18" max="80" value="${Math.min(80, p.preferred_max_age)}" aria-label="Maximum age" />
      </div>
      <p class="faint" style="font-size:13px;margin:8px 2px 0">Everyone in this range is shown first. People within 20% of it follow, marked "Just outside your age range".</p></div>
    <div class="alert" id="f-alert"></div>
    <button class="btn btn-primary" id="f-apply" style="margin-top:8px">Apply filters</button>`);
  let gender = p.interested_in;
  const fMin = $("#f-min", card), fMax = $("#f-max", card), fDist = $("#f-dist", card);
  const paintLabels = () => {
    $("#f-age-label", card).textContent = `${fMin.value} – ${fMax.value}${+fMax.value >= 80 ? "+" : ""}`;
    $("#f-dist-label", card).textContent = +fDist.value >= 500 ? "Anywhere" : `${fDist.value} km`;
    paintRanges(card);
  };
  [fMin, fMax].forEach((el) => el.addEventListener("input", (e) => {
    if (+fMin.value > +fMax.value) { if (e.target === fMin) fMax.value = fMin.value; else fMin.value = fMax.value; }
    paintLabels();
  }));
  fDist.addEventListener("input", paintLabels);
  paintLabels();
  $$("#f-gender .chip", card).forEach((c) => (c.onclick = () => {
    gender = c.dataset.v;
    $$("#f-gender .chip", card).forEach((x) => x.classList.toggle("chip-selected", x === c));
  }));
  $("#f-apply", card).onclick = async (e) => {
    let min = Math.round(+fMin.value), max = Math.round(+fMax.value);
    if (min > max) [min, max] = [max, min];
    if (max >= 80) max = 100;  // "80+"
    const dist = +fDist.value >= 500 ? 10000 : +fDist.value;
    setLoading(e.target, true, "Applying...");
    try {
      await api("/api/profile/settings", { method: "PUT", body: { preferred_min_age: min, preferred_max_age: max, interested_in: gender, max_distance_km: dist } });
      prefs = { ...prefs, preferred_min_age: min, preferred_max_age: max, interested_in: gender, max_distance_km: dist };
      paintFilterLabel();
      closeModal();
      toast.success(`Showing ${GENDER_LABEL[gender].toLowerCase()} aged ${min} to ${max >= 80 ? "80+" : max}.`, { title: "Filters applied" });
      load();
    } catch (err) { setLoading(e.target, false); showError(err, $("#f-alert", card)); }
  };
}
$("#filter-icon").onclick = openFilters;
loadPrefs();
load();
