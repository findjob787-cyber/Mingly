/* Mingly admin panel - standalone (no user-app script, never asks for location). */
const BASE = document.body.dataset.base;
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (v) => String(v ?? "").replace(/[&<>"'`]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "`": "&#96;" })[c]);
const fmtN = (n) => Number(n || 0).toLocaleString();
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" }) : "—");
const safeImg = (u) => (typeof u === "string" && (u.startsWith("/media/") || u.startsWith("/static/")) ? u : null);

async function call(path, { method = "GET", body } = {}) {
  const res = await fetch(`${BASE}/api${path}`, {
    method, credentials: "same-origin",
    headers: { "X-Admin": "1", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) {
    const msg = (data && (data.error?.message || data.detail?.message || data.message)) || `Request failed (${res.status})`;
    const err = new Error(msg); err.status = res.status; throw err;
  }
  return data;
}

function toast(msg, bad = false) {
  const t = $("#adm-toast");
  t.textContent = msg; t.className = `adm-toast ${bad ? "bad" : ""}`;
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), 3500);
}

/* ---------------- auth ---------------- */
async function boot() {
  try { await call("/me"); showApp(); }
  catch (_) { $("#adm-login").classList.remove("hidden"); $("#a-email").focus(); }
}
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const a = $("#a-alert"); a.className = "alert"; a.textContent = "";
  const btn = $("#a-login"); btn.disabled = true; btn.textContent = "Logging in...";
  try {
    await call("/login", { method: "POST", body: { email: $("#a-email").value, password: $("#a-pass").value } });
    $("#a-pass").value = "";
    $("#adm-login").classList.add("hidden");
    showApp();
  } catch (err) {
    a.className = "alert alert-error"; a.textContent = err.message;
  } finally { btn.disabled = false; btn.textContent = "Log in"; }
});
$("#a-logout").onclick = async () => { try { await call("/logout", { method: "POST" }); } catch (_) {} location.reload(); };

function showApp() {
  $("#adm-app").classList.remove("hidden");
  loadStats();
}
$$(".adm-tabs [data-view]").forEach((b) => (b.onclick = () => {
  $$(".adm-tabs [data-view]").forEach((x) => x.classList.toggle("on", x === b));
  $$(".adm-view").forEach((v) => v.classList.toggle("hidden", v.id !== `view-${b.dataset.view}`));
  if (b.dataset.view === "users") loadUsers(); else loadStats();
}));

/* ---------------- charts (inline SVG, one series each) ---------------- */
const tip = $("#adm-tip");
function showTip(html, x, y) {
  tip.innerHTML = html; tip.classList.remove("hidden");
  const r = tip.getBoundingClientRect();
  tip.style.left = `${Math.min(window.innerWidth - r.width - 8, Math.max(8, x - r.width / 2))}px`;
  tip.style.top = `${Math.max(8, y - r.height - 12)}px`;
}
const hideTip = () => tip.classList.add("hidden");

function niceMax(v) {
  if (v <= 4) return 4;
  const p = 10 ** Math.floor(Math.log10(v));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((m) => m >= v);
}
function frame(el, points, fmtLabel, fmtTip, kind) {
  const W = Math.max(280, el.clientWidth), H = 220, L = 40, R = 10, T = 12, B = 26;
  const pw = W - L - R, ph = H - T - B;
  const max = niceMax(Math.max(...points.map((p) => p.v), 0));
  const y = (v) => T + ph - (v / max) * ph;
  const ticks = [0, max / 2, max];
  const n = points.length;
  const step = pw / n;
  let marks = "";
  if (kind === "bar") {
    const bw = Math.max(2, Math.min(28, step - 2)); // 2px gap between bars
    points.forEach((p, i) => {
      const x = L + i * step + (step - bw) / 2, top = y(p.v), h = T + ph - top;
      marks += h > 0 ? `<path class="mark" d="M${x},${T + ph} V${top + Math.min(4, h)} Q${x},${top} ${x + Math.min(4, bw / 2)},${top} H${x + bw - Math.min(4, bw / 2)} Q${x + bw},${top} ${x + bw},${top + Math.min(4, h)} V${T + ph} Z"/>` : "";
      marks += `<rect class="hit" x="${L + i * step}" y="${T}" width="${step}" height="${ph}" data-i="${i}"/>`;
    });
  } else {
    const xs = (i) => L + i * (pw / Math.max(1, n - 1));
    marks += `<path class="area" d="M${xs(0)},${T + ph} ${points.map((p, i) => `L${xs(i)},${y(p.v)}`).join(" ")} L${xs(n - 1)},${T + ph} Z"/>`;
    marks += `<path class="line" d="${points.map((p, i) => `${i ? "L" : "M"}${xs(i)},${y(p.v)}`).join(" ")}"/>`;
    marks += `<line class="cross hidden" y1="${T}" y2="${T + ph}"/><circle class="dot hidden" r="4.5"/>`;
    marks += `<rect class="hit-all" x="${L}" y="${T}" width="${pw}" height="${ph}"/>`;
  }
  const every = Math.ceil(n / 6);
  const xl = points.map((p, i) => (i % every === 0 ? `<text class="xl" x="${kind === "bar" ? L + i * step + step / 2 : L + i * (pw / Math.max(1, n - 1))}" y="${H - 6}">${esc(fmtLabel(p.t))}</text>` : "")).join("");
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img">
    ${ticks.map((t) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/><text class="yl" x="${L - 6}" y="${y(t) + 4}">${fmtN(t)}</text>`).join("")}
    ${marks}${xl}</svg>`;
  const svg = $("svg", el);
  if (kind === "bar") {
    $$(".hit", svg).forEach((r) => {
      r.addEventListener("mousemove", (e) => { const p = points[+r.dataset.i]; showTip(fmtTip(p), e.clientX, e.clientY); });
      r.addEventListener("mouseleave", hideTip);
    });
  } else {
    const hit = $(".hit-all", svg), cross = $(".cross", svg), dot = $(".dot", svg);
    hit.addEventListener("mousemove", (e) => {
      const box = svg.getBoundingClientRect();
      const sx = (e.clientX - box.left) * (W / box.width);
      const i = Math.max(0, Math.min(n - 1, Math.round((sx - L) / (pw / Math.max(1, n - 1)))));
      const px = L + i * (pw / Math.max(1, n - 1)), py = y(points[i].v);
      cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.classList.remove("hidden");
      dot.setAttribute("cx", px); dot.setAttribute("cy", py); dot.classList.remove("hidden");
      showTip(fmtTip(points[i]), box.left + px * (box.width / W), box.top + py * (box.height / H));
    });
    hit.addEventListener("mouseleave", () => { cross.classList.add("hidden"); dot.classList.add("hidden"); hideTip(); });
  }
}

let statsData = null, days = 30;
const dayLabel = (t) => new Date(t + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" });
const hourLabel = (t) => new Date(t).toLocaleTimeString(undefined, { hour: "numeric" });

async function loadStats() {
  try {
    statsData = await call(`/stats?days=${days}`);
  } catch (err) {
    if (err.status === 401) return location.reload();
    toast(err.message, true); return;
  }
  const t = statsData.totals;
  const tiles = [
    ["Users", t.users], ["Complete profiles", t.complete], ["Active (24h)", t.active_24h], ["Active (7 days)", t.active_7d],
    ["Messages", t.messages], ["Matches", t.matches], ["Likes", t.likes], ["Revenue", `₹${fmtN(t.revenue_inr)}`],
  ];
  $("#tiles").innerHTML = tiles.map(([l, v]) => `<div class="adm-tile"><span>${l}</span><b>${typeof v === "number" ? fmtN(v) : v}</b></div>`).join("");
  drawCharts();
}
function drawCharts() {
  if (!statsData) return;
  const hourly = statsData.hourly.map((h) => ({ t: h.t, v: h.page + h.api + h.ws, ...h }));
  frame($("#chart-hourly"), hourly, hourLabel,
    (p) => `<b>${fmtN(p.v)} requests</b><br>${new Date(p.t).toLocaleString(undefined, { weekday: "short", hour: "numeric" })}<br>Pages ${fmtN(p.page)} · API ${fmtN(p.api)} · Chat ${fmtN(p.ws)}${p.error ? `<br>Errors ${fmtN(p.error)}` : ""}`, "line");
  const names = { signups: "sign-ups", messages: "messages", likes: "likes", matches: "matches" };
  Object.keys(names).forEach((k) => frame($(`#chart-${k}`), statsData.daily[k], dayLabel,
    (p) => `<b>${fmtN(p.v)} ${names[k]}</b><br>${new Date(p.t + "T00:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}`, "bar"));
}
$$(".adm-range [data-days]").forEach((b) => (b.onclick = () => {
  days = +b.dataset.days;
  $$(".adm-range [data-days]").forEach((x) => x.classList.toggle("on", x === b));
  loadStats();
}));
let rz = null;
window.addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(drawCharts, 150); });

// Table view of any chart (accessible alternative to the picture).
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-table]");
  if (!b || !statsData) return;
  const key = b.dataset.table;
  const rows = key === "hourly"
    ? statsData.hourly.map((h) => [new Date(h.t).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric" }), fmtN(h.page + h.api + h.ws)])
    : statsData.daily[key].map((p) => [dayLabel(p.t), fmtN(p.v)]);
  openModal(`<h2>${esc(b.closest(".adm-chart-card").querySelector("h3").textContent)}</h2>
    <div class="adm-table-wrap" style="max-height:60vh"><table class="adm-table"><thead><tr><th>${key === "hourly" ? "Hour" : "Day"}</th><th>Count</th></tr></thead>
    <tbody>${rows.reverse().map(([a, c]) => `<tr><td>${a}</td><td>${c}</td></tr>`).join("")}</tbody></table></div>
    <div class="adm-actions"><button class="btn btn-ghost btn-auto" data-close>Close</button></div>`);
});

/* ---------------- users ---------------- */
let page = 1, total = 0, size = 50, items = [];
const selected = new Set();
let qTimer = null;

async function loadUsers() {
  const qs = new URLSearchParams({ page, size, filter: $("#u-filter").value });
  const q = $("#u-q").value.trim();
  if (q) qs.set("q", q);
  try {
    const r = await call(`/users?${qs}`);
    items = r.items; total = r.total;
  } catch (err) {
    if (err.status === 401) return location.reload();
    toast(err.message, true); return;
  }
  $("#u-total").textContent = `(${fmtN(total)})`;
  $("#u-rows").innerHTML = items.map((u) => {
    const img = safeImg(u.photo);
    const status = [u.profile_complete ? `<span class="pill ok">Complete</span>` : `<span class="pill">Incomplete</span>`,
      u.is_paused ? `<span class="pill warn">Paused</span>` : "",
      u.selfie ? `<span class="pill">${u.selfie === "VERIFIED" ? "Verified" : "Selfie"}</span>` : "",
      u.plan ? `<span class="pill ok">${esc(u.plan)}</span>` : ""].join(" ");
    return `<tr data-id="${esc(u.id)}">
      <td><input type="checkbox" class="sel" ${selected.has(u.id) ? "checked" : ""} aria-label="Select ${esc(u.display_name)}" /></td>
      <td><div class="u-cell"><span class="u-av">${img ? `<img src="${img}" alt="" loading="lazy" />` : esc((u.display_name || "?")[0])}</span>
        <span><b>${esc(u.display_name || "—")}</b><small>${esc(u.id.slice(0, 8))}</small></span></div></td>
      <td><div>${esc(u.email)}</div><small>${esc(u.phone)}</small></td>
      <td>${esc(u.gender || "—")} &rarr; ${esc(u.interested_in || "—")}</td>
      <td>${u.age ?? "—"} &middot; ${esc(u.city || "—")}</td>
      <td>${status}</td>
      <td><small>${fmtDate(u.created_at)}</small></td>
      <td><small>${fmtDate(u.last_active_at)}</small></td>
      <td class="row-actions"><button class="btn-link" data-edit>Edit</button><button class="btn-link danger" data-del>Delete</button></td>
    </tr>`;
  }).join("") || `<tr><td colspan="9" class="faint" style="text-align:center;padding:30px">No users match.</td></tr>`;
  const pages = Math.max(1, Math.ceil(total / size));
  $("#pageinfo").textContent = `Page ${page} of ${pages}`;
  $("#prev").disabled = page <= 1; $("#next").disabled = page >= pages;
  $("#sel-all").checked = items.length > 0 && items.every((u) => selected.has(u.id));
  paintBulk();
}
/* Deleted rows disappear at once; the list and totals then refresh by themselves. */
function removeRows(ids) {
  ids.forEach((id) => {
    selected.delete(id);
    const tr = document.querySelector(`#u-rows tr[data-id="${CSS.escape(id)}"]`);
    if (tr) { tr.classList.add("gone"); setTimeout(() => tr.remove(), 250); }
  });
  total = Math.max(0, total - ids.length);
  $("#u-total").textContent = `(${fmtN(total)})`;
  paintBulk();
  setTimeout(() => { loadUsers(); statsData = null; }, 1200);
}

function paintBulk() {
  $("#bulk-count").textContent = `${selected.size} selected`;
  $("#bulk-delete").disabled = selected.size === 0;
}
$("#u-q").addEventListener("input", () => { clearTimeout(qTimer); qTimer = setTimeout(() => { page = 1; loadUsers(); }, 300); });
$("#u-filter").onchange = () => { page = 1; loadUsers(); };
$("#prev").onclick = () => { page = Math.max(1, page - 1); loadUsers(); };
$("#next").onclick = () => { page += 1; loadUsers(); };
$("#sel-all").onchange = (e) => {
  items.forEach((u) => (e.target.checked ? selected.add(u.id) : selected.delete(u.id)));
  $$("#u-rows .sel").forEach((c) => (c.checked = e.target.checked));
  paintBulk();
};
$("#u-rows").addEventListener("change", (e) => {
  if (!e.target.classList.contains("sel")) return;
  const id = e.target.closest("tr").dataset.id;
  e.target.checked ? selected.add(id) : selected.delete(id);
  paintBulk();
});
$("#u-rows").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-id]");
  if (!tr) return;
  if (e.target.closest("[data-del]")) return deleteOne(tr.dataset.id);
  if (e.target.closest("[data-edit]") || (!e.target.closest("input,button,a") && e.target.closest("td"))) openUser(tr.dataset.id);
});

/* ---------------- modal ---------------- */
function openModal(html) {
  $("#adm-modal-card").innerHTML = html;
  $("#adm-modal").classList.remove("hidden");
}
const closeModal = () => $("#adm-modal").classList.add("hidden");
$("#adm-modal").addEventListener("click", (e) => { if (e.target.id === "adm-modal" || e.target.closest("[data-close]")) closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

function confirmBox(title, text, { typed } = {}) {
  return new Promise((resolve) => {
    openModal(`<h2>${esc(title)}</h2><p class="muted">${text}</p>
      ${typed ? `<div class="field"><label for="cf-typed">Type <b>${esc(typed)}</b> to confirm</label><input type="text" id="cf-typed" autocomplete="off" /></div>` : ""}
      <div class="adm-actions"><button class="btn btn-ghost btn-auto" data-close>Cancel</button><button class="btn btn-auto adm-danger" id="cf-yes">Delete</button></div>`);
    const yes = $("#cf-yes");
    if (typed) { yes.disabled = true; $("#cf-typed").oninput = (e) => (yes.disabled = e.target.value !== typed); $("#cf-typed").focus(); }
    yes.onclick = () => { closeModal(); resolve(typed ? $("#cf-typed")?.value || typed : true); };
    $("[data-close]", $("#adm-modal")).addEventListener("click", () => resolve(false), { once: true });
  });
}

async function deleteOne(id) {
  const u = items.find((x) => x.id === id);
  if (!(await confirmBox(`Delete ${u ? u.display_name || "this user" : "this user"}?`, "Their profile, photos, matches, messages and payments history are permanently deleted. This can't be undone."))) return;
  try { const r = await call(`/users/${encodeURIComponent(id)}`, { method: "DELETE" }); toast(r.message); removeRows([id]); }
  catch (err) { toast(err.message, true); }
}
$("#bulk-delete").onclick = async () => {
  const n = selected.size;
  if (!(await confirmBox(`Delete ${n} user${n === 1 ? "" : "s"}?`, "All their data is permanently deleted. This can't be undone."))) return;
  const ids = [...selected];
  try { const r = await call("/users/batch-delete", { method: "POST", body: { ids } }); toast(r.message); removeRows(ids); }
  catch (err) { toast(err.message, true); }
};
$("#delete-all").onclick = async () => {
  const label = $("#u-filter").selectedOptions[0].textContent;
  const q = $("#u-q").value.trim();
  const ok = await confirmBox(`Delete ALL ${fmtN(total)} matching users?`,
    `Every user in <b>${esc(label)}</b>${q ? ` matching <b>"${esc(q)}"</b>` : ""} is permanently deleted with all their data.`, { typed: "DELETE ALL" });
  if (!ok) return;
  try {
    const r = await call("/users/batch-delete", { method: "POST", body: { filter: $("#u-filter").value, q: q || null, confirm: "DELETE ALL" } });
    toast(r.message); page = 1; removeRows(items.map((u) => u.id));
  } catch (err) { toast(err.message, true); }
};

async function openUser(id) {
  let u;
  try { u = await call(`/users/${encodeURIComponent(id)}`); } catch (err) { toast(err.message, true); return; }
  const f = (key, label, type = "text", extra = "") => `<div class="field"><label for="e-${key}">${label}</label>
    <input type="${type}" id="e-${key}" value="${esc(u[key] ?? "")}" ${extra} /></div>`;
  const sel = (key, label, opts) => `<div class="field"><label for="e-${key}">${label}</label><select id="e-${key}">
    ${opts.map(([v, l]) => `<option value="${v}" ${String(u[key] ?? "") === v ? "selected" : ""}>${l}</option>`).join("")}</select></div>`;
  openModal(`<div class="u-head">${u.photos.length ? `<div class="u-photos">${u.photos.map((p) => `<img src="${esc(safeImg(p) || "")}" alt="" />`).join("")}</div>` : ""}
      <div><h2 style="margin:0">${esc(u.display_name || "—")}</h2><p class="faint" style="margin:4px 0 0">${esc(u.id)}</p>
      <p class="faint" style="margin:4px 0 0">Joined ${fmtDate(u.created_at)} · last active ${fmtDate(u.last_active_at)}</p>
      <p class="faint" style="margin:4px 0 0">${fmtN(u.counts.messages_sent)} messages sent · ${fmtN(u.counts.matches)} matches · ${fmtN(u.counts.likes_received)} likes received · location ${u.has_location ? "on" : "off"}</p></div></div>
    <form id="edit-form" class="adm-form">
      ${f("display_name", "Name")}${f("email", "Email", "email")}${f("phone", "Phone")}
      ${f("date_of_birth", "Date of birth (YYYY-MM-DD)")}
      ${sel("gender", "Gender", [["", "—"], ["male", "Male"], ["female", "Female"], ["other", "Other"]])}
      ${sel("interested_in", "Interested in", [["", "—"], ["MEN", "Men"], ["WOMEN", "Women"], ["EVERYONE", "Everyone"]])}
      ${f("city", "City")}
      ${f("preferred_min_age", "Min age", "number", 'min="18" max="100"')}${f("preferred_max_age", "Max age", "number", 'min="18" max="100"')}
      ${f("max_distance_km", "Max distance (km)", "number", 'min="1" max="20000"')}
      <div class="field adm-wide"><label for="e-bio">Bio</label><textarea id="e-bio" rows="3" maxlength="1000">${esc(u.bio || "")}</textarea></div>
      <label class="adm-check"><input type="checkbox" id="e-is_paused" ${u.is_paused ? "checked" : ""} /> Paused (hidden from everyone)</label>
      <label class="adm-check"><input type="checkbox" id="e-profile_complete" ${u.profile_complete ? "checked" : ""} /> Profile complete (shown in Discover)</label>
      <div class="alert adm-wide" id="e-alert"></div>
      <div class="adm-actions adm-wide"><button type="button" class="btn btn-auto adm-danger-ghost" id="e-del">Delete user</button>
        <span style="flex:1"></span><button type="button" class="btn btn-ghost btn-auto" data-close>Cancel</button>
        <button class="btn btn-primary btn-auto" type="submit" id="e-save">Save changes</button></div>
    </form>`);
  $("#e-del").onclick = () => { closeModal(); deleteOne(u.id); };
  $("#edit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {};
    ["display_name", "email", "phone", "date_of_birth", "gender", "interested_in", "city", "bio"].forEach((k) => {
      const v = $(`#e-${k}`).value.trim();
      if (v !== String(u[k] ?? "")) body[k] = v || null;
    });
    ["preferred_min_age", "preferred_max_age", "max_distance_km"].forEach((k) => {
      const v = $(`#e-${k}`).value;
      if (v !== "" && +v !== u[k]) body[k] = +v;
    });
    ["is_paused", "profile_complete"].forEach((k) => { const v = $(`#e-${k}`).checked; if (v !== !!u[k]) body[k] = v; });
    if (!Object.keys(body).length) { closeModal(); return; }
    const a = $("#e-alert");
    $("#e-save").disabled = true;
    try { await call(`/users/${encodeURIComponent(u.id)}`, { method: "PATCH", body }); closeModal(); toast("Saved."); loadUsers(); }
    catch (err) { a.className = "alert alert-error adm-wide"; a.textContent = err.message; $("#e-save").disabled = false; }
  });
}

boot();
