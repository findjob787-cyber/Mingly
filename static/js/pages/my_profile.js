requireAuth();
refreshChrome();

const root = $("#profile-root");

function fmtDate(iso) { return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }); }

function planCard(sub, plan) {
  if (sub.status === "ACTIVE") {
    return `<div class="plan-card"><h3>${icon("crown")}Mingly Plus</h3>
      <p class="faint" style="color:#e5d3ea;margin:6px 0 0">Active until <strong>${fmtDate(sub.subscription_ends_at)}</strong></p>
      <ul><li>Unlimited chats, every profile unblurred</li><li>Video calls &amp; screen sharing</li><li>Photo &amp; file sharing in chat</li>
      <li>${plan.super_likes_left} Super Likes left</li></ul>
      <a class="btn btn-secondary btn-sm" style="margin-top:16px" href="/plus">Manage &amp; billing</a></div>`;
  }
  const trial = sub.status === "TRIAL";
  return `<div class="plan-card"><h3>${icon("crown")}${trial ? "Free plan" : "Free trial ended"}</h3>
    <p class="faint" style="color:#e5d3ea;margin:6px 0 12px">${trial ? `Trial ends ${fmtDate(sub.trial_ends_at)}` : "Upgrade to keep chatting and liking."}</p>
    <ul style="margin-top:0"><li>${plan.free_unlocks_per_day} full profiles a day in Discover</li><li>1 new chat a day</li>
      <li>${plan.super_likes_left} free Super Likes left</li></ul>
    <a class="btn btn-light" style="margin-top:12px" href="/plus">${icon("zap")}Upgrade &middot; from &#8377;149</a></div>`;
}

function strengthCard(c) {
  return `<section class="card" id="strength">
    <div class="strength-head">
      <div class="nudge-ring" style="--p:${c.percent}"><span>${c.percent}%</span></div>
      <div><h4 class="card-title" style="margin:0">Profile strength</h4>
        <div class="faint">${c.pending ? `${c.pending} task${c.pending === 1 ? "" : "s"} pending` : "All done &mdash; great profile!"}</div></div>
    </div>
    ${c.tasks.map((t) => `<a class="task-row ${t.done ? "done" : ""}" href="${t.done ? "#strength" : esc(t.href)}" data-task="${esc(t.key)}">
      <span class="tick">${t.done ? icon("check") : ""}</span><span class="t-label">${esc(t.label)}</span>
      ${!t.done && t.required ? `<span class="req-tag">Required</span>` : ""}${t.done ? "" : icon("chev")}</a>`).join("")}
  </section>`;
}

async function load() {
  try {
    const me = await api("/api/profile/me");
    const [card, sub, stats, face] = await Promise.all([
      api(`/api/discovery/profile/${encodeURIComponent(me.id)}`),
      api("/api/subscription/me"),
      api("/api/discovery/stats"),
      api("/api/face-verification/status"),
    ]);
    const c = me.completeness || { percent: 0, pending: 0, tasks: [] };
    const plan = me.plan || {};
    const verified = face.status === "VERIFIED";
    const facts = [
      ["target", "Looking for", card.intention],
      ["briefcase", "Work", card.work],
      ["cap", "Education", card.education],
      ["ruler", "Height", me.height_cm ? `${me.height_cm} cm` : null],
      ["globe", "Language", me.language],
      ["pin", "Location", [me.city, me.state].filter(Boolean).join(", ") || null],
    ].filter((f) => f[2]);
    const photos = [me.profile_photo_key, me.photo_key_2, me.photo_key_3, me.photo_key_4, me.photo_key_5];



    root.innerHTML = `
    <div class="profile-layout">
      <div>
        <section class="profile-header">
          <div class="profile-cover"></div>
          <div class="profile-head-body">
            ${avatar(me.profile_photo_key, me.display_name, "")}
            <div class="profile-head-info">
              <h2><span>${esc(me.display_name || "You")}${card.age ? `<span style="font-weight:400">, ${card.age}</span>` : ""}</span>
                ${verified ? `<span class="badge badge-verified">${icon("badge")}Verified</span>`
                  : me.phone_verified && me.email_verified ? `<span class="badge badge-success" title="Phone and email confirmed with a one-time code">${icon("check-circle")}Verified</span>`
                  : face.status === "MANUAL_REVIEW" ? `<span class="badge badge-warn">${icon("info")}In review</span>`
                  : `<a class="badge badge-error" href="/profile/face">${icon("alert")}Not verified</a>`}
                ${sub.status === "ACTIVE" ? `<span class="badge badge-match">${icon("crown")}Plus</span>` : ""}
              </h2>
              <div class="sub">
                ${me.city ? `<span>${icon("pin")}${esc(me.city)}</span>` : ""}
                <span>${icon("mail")}${esc(me.email)}</span>
                ${me.is_paused ? `<span style="color:var(--gold)">${icon("pause")}Profile paused</span>` : ""}
              </div>
            </div>
            <div class="profile-head-actions">
              <a class="btn btn-primary btn-sm" href="/profile/edit">${icon("edit")}Edit profile</a>
              <a class="btn btn-secondary btn-sm" href="/u/${esc(me.id)}">Preview</a>
            </div>
          </div>
        </section>

        <div class="stats">
          <div class="stat"><b>${stats.likes_received}</b><span>Likes received</span></div>
          <div class="stat"><b>${stats.matches}</b><span>Matches</span></div>
          <div class="stat"><b>${stats.super_likes_left}</b><span>Super Likes left</span></div>
        </div>

        <section class="card">
          <h4 class="card-title">Photos</h4>
          <div class="gallery-row">${photos.map((p, i) => {
            const u = safeUrl(p);
            return u ? `<div class="ph" style="background-image:url('${u}');background-position:${photoFocus(u)}"></div>` : `<a class="ph" href="${i === 0 ? "/profile/face" : "/profile/edit"}">${icon(i === 0 ? "camera" : "plus")}</a>`;
          }).join("")}</div>
        </section>

        <section class="card">
          <h4 class="card-title">About me</h4>
          ${me.bio ? `<p style="margin:0;white-space:pre-wrap">${esc(me.bio)}</p>` : `<p class="muted" style="margin:0">You haven't written a bio yet. <a href="/profile/edit" style="color:var(--coral)">Add one</a> &mdash; profiles with a bio get far more likes.</p>`}
        </section>

        ${facts.length ? `<section class="card"><h4 class="card-title">Basics</h4>
          <div class="facts-grid">${facts.map(([ic, k, v]) => `<div class="fact">${icon(ic)}<div><small>${k}</small><b>${esc(v)}</b></div></div>`).join("")}</div></section>` : ""}


        ${(card.interests || []).length ? `<section class="card"><h4 class="card-title">Interests</h4>
          <div class="pd-tags">${card.interests.map((i) => `<span class="tag">${esc(i)}</span>`).join("")}</div></section>` : ""}
      </div>

      <aside class="profile-aside">
        ${strengthCard(c)}
        <div style="margin-top:14px">${planCard(sub, plan)}</div>
        <section class="card hidden" id="saved-card-profile" style="margin-top:14px"><h4 class="card-title">Saved card</h4><div id="saved-card-line"></div></section>
        <section class="card" style="margin-top:14px">
          <nav class="menu-list">
            <a href="/settings">${icon("sliders")}Discovery &amp; notifications<span class="chev">${icon("chev")}</span></a>
            <a href="/plus">${icon("crown")}Subscription &amp; payments<span class="chev">${icon("chev")}</span></a>
            <a href="/safety">${icon("shield")}Safety centre<span class="chev">${icon("chev")}</span></a>
            <button id="logout-btn">${icon("logout")}Log out</button>
          </nav>
        </section>
      </aside>
    </div>`;

    api("/api/subscription/plans").then((pl) => {
      const sc = pl.saved_card;
      if (!sc) return;
      $("#saved-card-line").innerHTML = `<div class="history-row">${icon("lock")}<div class="grow"><b>${esc((sc.network || "Card").toUpperCase())} &bull;&bull;&bull;&bull; ${esc(sc.last4)}</b>
        <div class="faint">Saved for faster checkout</div></div><a class="btn btn-secondary btn-sm btn-auto" href="/plus">Pay</a></div>`;
      $("#saved-card-profile").classList.remove("hidden");
    }).catch(() => {});

    const bioTask = $('[data-task="bio"]', root);
    if (bioTask && !bioTask.classList.contains("done")) bioTask.onclick = (e) => {
      e.preventDefault();
      openBioWriter({ onSaved: load });
    };
    const loc = $('[data-task="location"]', root);
    if (loc && !loc.classList.contains("done")) loc.onclick = async (e) => {
      e.preventDefault();
      const ok = await captureLocationAndSend({ force: true });
      if (ok) { toast.success("Location saved. You'll now see people nearest to you."); setTimeout(load, 600); }
      else toast.error("Location is blocked. Allow it in your browser's site settings and try again.");
    };
    if (location.hash === "#strength") setTimeout(() => { const el = $("#strength"); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }, 50);

    $("#logout-btn").onclick = async () => {
      if (await confirmDialog({ title: "Log out?", message: "You can log back in anytime with your phone number.", confirmText: "Log out", iconName: "logout" })) {
        toast.success("You've been logged out.");
        setTimeout(logout, 400);
      }
    };
  } catch (err) {
    showError(err);
    root.innerHTML = `<div class="empty"><h3>Couldn't load your profile</h3><p class="muted">Please refresh the page.</p></div>`;
  }
}
load();
