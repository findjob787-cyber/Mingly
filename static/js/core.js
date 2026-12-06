/*
 * Mingly core runtime — loaded on every page before the page's own script.
 *
 *  - Secure: per-session encrypted transport.
 *  - api(): fetch wrapper. Uniform errors: 5xx / network problems always
 *    become "We couldn't complete your request right now. Please try again in a moment." —
 *    internal details are never shown to the user.
 *  - toast.success / toast.error / toast.info (green / red / blue).
 *  - openModal / closeModal / confirmDialog, esc() for XSS-safe HTML.
 */
"use strict";

const GENERIC_ERROR = "We couldn't complete your request right now. Please try again in a moment.";
const NETWORK_ERROR = "You seem to be offline. Check your connection and try again.";
const TOKEN_KEY = "mg_at";
const REFRESH_KEY = "mg_rt";

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(value) {
  return String(value ?? "").replace(/[&<>"'`]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "`": "&#96;" })[c]);
}
function safeUrl(u) {
  // Only same-origin paths are allowed in src / style url(): photos stored in
  // the database (/media/<id>) and bundled static files (/static/...).
  if (typeof u !== "string" || !(u.startsWith("/media/") || u.startsWith("/static/"))) return null;
  return u.replace(/['"()\\\s]/g, "");
}
function icon(name, cls = "") {
  return `<svg class="icon ${cls}"><use href="#i-${name}"/></svg>`;
}
/* Face-aware crop: photos carry their face position (?f=x,y in percent, found
   with OpenCV at upload), so every crop is centred on the face, never cutting it. */
function photoFocus(url) {
  const m = /[?&]f=(\d{1,3}),(\d{1,3})/.exec(url || "");
  return m ? `${Math.min(100, +m[1])}% ${Math.min(100, +m[2])}%` : "50% 33%";
}

/* Photo with the person's initial underneath: if the photo can't load, the
   <img> removes itself (global handler below) and the initial shows. */
function avatar(photo, name, cls = "avatar-md", extra = "") {
  const url = safeUrl(photo);
  const letter = esc((name || "?").trim().charAt(0).toUpperCase());
  return `<div class="avatar ${cls}" ${extra}><span class="av-letter">${letter}</span>${
    url ? `<img class="av-img" src="${url}" alt="" loading="lazy" decoding="async" style="object-position:${photoFocus(url)}" data-fallback-img>` : ""}</div>`;
}
document.addEventListener("error", (e) => {
  const img = e.target;
  if (img && img.tagName === "IMG" && img.hasAttribute("data-fallback-img")) img.remove();
}, true);
/* Broken photos: any element whose background photo fails to load (e.g. a
   file missing on the server) falls back to the gradient + initial instead
   of an empty circle. Works for every page, including HTML added later. */
const _bgState = new Map();
function _checkBgImage(el) {
  const m = /url\(["']?([^"')]+)["']?\)/.exec(el.style.backgroundImage || "");
  if (!m) return;
  const url = m[1];
  const apply = (ok) => {
    if (ok || !el.style.backgroundImage.includes(url)) return;
    el.style.backgroundImage = "";
    el.classList.remove("has-photo");
    el.classList.add("img-missing");
    if (!el.textContent.trim() && el.dataset.fallback) el.textContent = el.dataset.fallback;
  };
  let st = _bgState.get(url);
  if (st === true || st === false) return apply(st);
  if (!st) {
    st = new Promise((res) => { const i = new Image(); i.onload = () => res(true); i.onerror = () => res(false); i.src = url; })
      .then((ok) => { _bgState.set(url, ok); return ok; });
    _bgState.set(url, st);
  }
  st.then(apply);
}
function _scanBgImages(node) {
  if (!(node instanceof Element)) return;
  if (node.style && node.style.backgroundImage) _checkBgImage(node);
  node.querySelectorAll('[style*="background-image"]').forEach(_checkBgImage);
}
new MutationObserver((muts) => {
  for (const m of muts) {
    if (m.type === "attributes") _scanBgImages(m.target);
    else m.addedNodes.forEach(_scanBgImages);
  }
}).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ["style"] });
document.addEventListener("DOMContentLoaded", () => _scanBgImages(document.body));

/* Login / signup community badge - real numbers from the server only. */
function compactNumber(n) {
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace(/\.0$/, "")}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(n >= 1e4 ? 0 : 1).replace(/\.0$/, "")}k`;
  return String(n);
}
async function paintCommunityBadge() {
  const badge = document.getElementById("community-badge");
  if (!badge) return;
  try {
    const s = await api("/api/public/stats", { auth: false });
    const text = s.show_numbers
      ? `${compactNumber(s.active_30d || s.members)}+ active members${s.cities > 1 ? ` across ${compactNumber(s.cities)}+ cities` : ""}`
      : "Join a growing community of verified singles";
    document.getElementById("community-text").textContent = text;
    badge.hidden = false;
  } catch (_) { /* badge is optional */ }
}
document.addEventListener("DOMContentLoaded", paintCommunityBadge);

/* Form drafts: whatever someone typed survives a page reload (kept for this
   browser tab only). Passwords, codes and files are never stored. */
function formDraft(form, key) {
  const storeKey = `mg_draft_${key}`;
  const fields = () => $$("input, textarea, select", form).filter((el) =>
    el.id && !["password", "file", "hidden", "submit", "button"].includes(el.type) && !/otp|password|code/i.test(el.id));
  const save = () => {
    const d = {};
    fields().forEach((el) => { d[el.id] = el.type === "checkbox" ? el.checked : el.value; });
    try { sessionStorage.setItem(storeKey, JSON.stringify(d)); } catch (_) {}
  };
  form.addEventListener("input", save);
  form.addEventListener("change", save);
  return {
    restore() {
      let d = null;
      try { d = JSON.parse(sessionStorage.getItem(storeKey) || "null"); } catch (_) {}
      if (!d) return false;
      fields().forEach((el) => {
        if (!(el.id in d)) return;
        if (el.type === "checkbox") el.checked = !!d[el.id]; else el.value = d[el.id];
        el.dispatchEvent(new Event("input", { bubbles: true }));
      });
      return true;
    },
    clear() { try { sessionStorage.removeItem(storeKey); } catch (_) {} },
  };
}

/* Passwords: show/hide buttons + the same rules as the server (8+ chars,
   at least one letter and one number). */
function wirePasswordToggles(root = document) {
  $$("[data-toggle]", root).forEach((b) => {
    if (b.dataset.wired) return;
    b.dataset.wired = "1";
    b.onclick = () => {
      const input = document.getElementById(b.dataset.toggle);
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      b.textContent = show ? "Hide" : "Show";
      b.setAttribute("aria-label", show ? "Hide password" : "Show password");
    };
  });
}
function passwordProblem(pw) {
  if ((pw || "").length < 8) return "Use at least 8 characters.";
  if (pw.length > 128) return "Use at most 128 characters.";
  if (!/[A-Za-z]/.test(pw) || !/\d/.test(pw)) return "Use at least one letter and one number.";
  return null;
}
function wirePasswordRules(input, listEl) {
  const rules = [
    ["8+ characters", (v) => v.length >= 8],
    ["A letter", (v) => /[A-Za-z]/.test(v)],
    ["A number", (v) => /\d/.test(v)],
  ];
  const paint = () => {
    listEl.innerHTML = rules.map(([label, ok]) => `<span class="pw-rule ${ok(input.value) ? "ok" : ""}">${icon(ok(input.value) ? "check" : "x")}${label}</span>`).join("");
  };
  input.addEventListener("input", paint);
  paint();
}

/* WhatsApp-style ticks: one grey tick = sent, two blue ticks = seen. */
function ticksHtml(read) {
  const path = read ? '<path d="M1 6l3.5 3.5L11 2"/><path d="M7.5 9.5L16.5 1.5"/>' : '<path d="M4 6l3.5 3.5L14 2"/>';
  return `<span class="ticks ${read ? "read" : ""}" title="${read ? "Seen" : "Sent"}" aria-label="${read ? "Seen" : "Sent"}"><svg viewBox="0 0 18 11" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${path}</svg></span>`;
}

function timeAgo(iso) {
  const d = new Date(iso);
  const s = Math.max(1, Math.round((Date.now() - d.getTime()) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  if (s < 604800) return `${Math.floor(s / 86400)}d`;
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
function wordCount(text) { return (String(text || "").trim().match(/\S+/g) || []).length; }
/** Live "12 / 20 words" counter under a textarea. */
function wireWordCounter(textarea, counter, min) {
  const upd = () => {
    const n = wordCount(textarea.value);
    counter.textContent = `${n} / ${min} words${n >= min ? " \u2713" : ""}`;
    counter.classList.toggle("text-ok", n >= min);
    counter.classList.toggle("text-bad", n > 0 && n < min);
  };
  textarea.addEventListener("input", upd);
  upd();
  return upd;
}
const b64 = {
  // Chunked so multi-MB payloads (file sharing) don't overflow the call stack.
  enc: (buf) => {
    const bytes = new Uint8Array(buf);
    let out = "";
    for (let i = 0; i < bytes.length; i += 0x8000) out += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(out);
  },
  dec: (str) => {
    const bin = atob(str);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  },
};

/* ------------------------------------------------------------------ */
/* Top loading bar: shown while the page loads, while API calls are in  */
/* flight and the moment the user navigates to another page.           */
/* ------------------------------------------------------------------ */
const Progress = (() => {
  let el = null, active = 0, timer = null, width = 0, hideT = null;
  function node() {
    if (!el) {
      el = document.getElementById("top-progress");
      if (!el) { el = document.createElement("div"); el.id = "top-progress"; document.documentElement.appendChild(el); }
    }
    return el;
  }
  function trickle() {
    width = Math.min(92, width + (92 - width) * 0.12 + 0.5);
    node().style.transform = `scaleX(${width / 100})`;
  }
  function start() {
    clearTimeout(hideT);
    const n = node();
    if (!timer) {
      width = Math.max(width, 8);
      n.classList.add("on");
      n.style.transform = `scaleX(${width / 100})`;
      timer = setInterval(trickle, 180);
    }
  }
  function done() {
    clearInterval(timer); timer = null;
    const n = node();
    n.style.transform = "scaleX(1)";
    hideT = setTimeout(() => { n.classList.remove("on"); width = 0; n.style.transform = "scaleX(0)"; }, 260);
  }
  return {
    start,
    done,
    push() { active += 1; start(); },
    pop() { active = Math.max(0, active - 1); if (!active) done(); },
    get busy() { return active > 0; },
  };
})();
Progress.start(); // page is loading
window.addEventListener("load", () => setTimeout(() => { if (!Progress.busy) Progress.done(); }, 60));
window.addEventListener("pageshow", (e) => { if (e.persisted) Progress.done(); }); // back/forward cache

/* Instant feedback on navigation + hover prefetch so the next page is warm. */
document.addEventListener("click", (e) => {
  const a = e.target.closest && e.target.closest("a[href]");
  if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || a.target === "_blank") return;
  const href = a.getAttribute("href");
  if (!href || href.startsWith("#") || href.startsWith("javascript:") || a.origin !== location.origin) return;
  if (a.pathname === location.pathname && a.search === location.search) return;
  Progress.start();
});
window.addEventListener("beforeunload", () => Progress.start());
const _prefetched = new Set();
function prefetch(url) {
  if (_prefetched.has(url) || _prefetched.size > 30) return;
  _prefetched.add(url);
  const l = document.createElement("link");
  l.rel = "prefetch"; l.href = url; l.as = "document";
  document.head.appendChild(l);
}
document.addEventListener("pointerover", (e) => {
  const a = e.target.closest && e.target.closest("a[href^='/']");
  if (a && a.origin === location.origin && a.pathname !== location.pathname && !a.pathname.startsWith("/static/")) prefetch(a.pathname + a.search);
}, { passive: true });

/* ------------------------------------------------------------------ */
/* Session: an HttpOnly cookie the page can't read (so it can't be     */
/* stolen by script). mg_in / mg_uid are harmless companion cookies.   */
/* ------------------------------------------------------------------ */
function readCookie(name) {
  const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
  return m ? decodeURIComponent(m[1]) : null;
}
function isLoggedIn() { return readCookie("mg_in") === "1"; }
function getToken() { return isLoggedIn() ? "cookie" : null; } // legacy name
function markLoggedIn() { try { localStorage.removeItem("mg_at"); localStorage.removeItem("mg_rt"); } catch (_) {} }
function clearTokens() {
  try {
    localStorage.removeItem("mg_at"); localStorage.removeItem("mg_rt");
    sessionStorage.removeItem("mg_me"); sessionStorage.removeItem("mg_sec");
  } catch (_) {}
  document.cookie = "mg_in=; Max-Age=0; path=/"; document.cookie = "mg_uid=; Max-Age=0; path=/";
}
function requireAuth() {
  if (!isLoggedIn()) {
    window.location.replace("/login");
    throw new Error("redirect");
  }
}
async function logout() {
  try { await api("/api/auth/logout", { method: "POST", auth: false }); } catch (_) {}
  clearTokens();
  window.location.href = "/";
}
function getUserIdFromToken() { return readCookie("mg_uid"); }

/* ------------------------------------------------------------------ */
/* Secure transport                                                    */
/* ------------------------------------------------------------------ */
const Secure = (() => {
  let session = null; // { id, key: CryptoKey }
  let pending = null;
  const te = new TextEncoder();
  const td = new TextDecoder();
  const available = !!(window.crypto && crypto.subtle);
  const STORE = "mg_sec";

  // Re-use the session across page loads in this tab (no new handshake on
  // every click). It is dropped automatically before the server expires it.
  async function restore() {
    try {
      const raw = sessionStorage.getItem(STORE);
      if (!raw) return null;
      const s = JSON.parse(raw);
      if (!s.exp || s.exp < Date.now()) { sessionStorage.removeItem(STORE); return null; }
      const key = await crypto.subtle.importKey("raw", b64.dec(s.k), { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
      return { id: s.id, key };
    } catch (_) { return null; }
  }

  async function handshake() {
    const restored = await restore();
    if (restored) { session = restored; return session; }
    const pair = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, false, ["deriveBits"]);
    const pub = await crypto.subtle.exportKey("raw", pair.publicKey);
    const res = await fetch("/api/secure/handshake", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_public_key: b64.enc(pub) }),
      signal: AbortSignal.timeout ? AbortSignal.timeout(15000) : undefined,
    });
    if (!res.ok) throw new Error("handshake");
    const data = await res.json();
    const serverPub = await crypto.subtle.importKey("raw", b64.dec(data.server_public_key), { name: "ECDH", namedCurve: "P-256" }, false, []);
    const bits = await crypto.subtle.deriveBits({ name: "ECDH", public: serverPub }, pair.privateKey, 256);
    const hkdf = await crypto.subtle.importKey("raw", bits, "HKDF", false, ["deriveKey"]);
    const key = await crypto.subtle.deriveKey(
      { name: "HKDF", hash: "SHA-256", salt: b64.dec(data.salt), info: te.encode("mingly-secure-api-v1") },
      hkdf, { name: "AES-GCM", length: 256 }, true, ["encrypt", "decrypt"]
    );
    session = { id: data.session_id, key };
    try {
      const raw = await crypto.subtle.exportKey("raw", key);
      const ttl = Math.max(60, (data.expires_in || 7200) - 300) * 1000;
      sessionStorage.setItem(STORE, JSON.stringify({ id: data.session_id, k: b64.enc(raw), exp: Date.now() + ttl }));
    } catch (_) { /* storage unavailable: falls back to one handshake per page */ }
    return session;
  }

  return {
    available,
    async ensure() {
      if (!available) return null;
      if (session) return session;
      if (!pending) pending = handshake().finally(() => { pending = null; });
      return pending;
    },
    reset() { session = null; try { sessionStorage.removeItem(STORE); } catch (_) {} },
    async encrypt(obj, aad) {
      const s = await this.ensure();
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: te.encode(aad) }, s.key, te.encode(JSON.stringify(obj)));
      return { iv: b64.enc(iv), ct: b64.enc(ct) };
    },
    async decrypt(env, aad) {
      const s = await this.ensure();
      const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64.dec(env.iv), additionalData: te.encode(aad) }, s.key, b64.dec(env.ct));
      return JSON.parse(td.decode(pt));
    },
    get id() { return session && session.id; },
  };
})();

/* ------------------------------------------------------------------ */
/* API client                                                          */
/* ------------------------------------------------------------------ */
class ApiError extends Error {
  constructor(message, status, code, data) {
    super(message);
    this.status = status;
    this.code = code;
    this.data = data;
  }
}

const _inflight = new Map();
async function api(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  // Identical GETs fired at the same time (e.g. chrome + page both asking
  // for /api/profile/me) share one network request.
  if (method === "GET" && !opts._retried) {
    if (_inflight.has(path)) return _inflight.get(path);
    const pr = _api(path, opts).finally(() => _inflight.delete(path));
    _inflight.set(path, pr);
    return pr;
  }
  if (method !== "GET" && path.startsWith("/api/profile")) { try { sessionStorage.removeItem("mg_me"); } catch (_) {} }
  return _api(path, opts);
}

/* When the server is pacing requests (40 per minute per user), a request can
   be held for a while instead of failing - show a calm notice meanwhile. */
let _slowCount = 0;
function _slowNotice(on) {
  _slowCount = Math.max(0, _slowCount + (on ? 1 : -1));
  let el = document.getElementById("slow-notice");
  if (!el) {
    el = document.createElement("div");
    el.id = "slow-notice"; el.className = "slow-notice"; el.setAttribute("role", "status");
    el.innerHTML = '<span class="spin"></span>Just a moment&hellip;';
    document.body.appendChild(el);
  }
  el.classList.toggle("on", _slowCount > 0);
}

async function _api(path, opts) {
  let slow = false;
  const t = setTimeout(() => { slow = true; _slowNotice(true); }, 2500);
  try { return await _apiTimed(path, opts); }
  finally { clearTimeout(t); if (slow) _slowNotice(false); }
}

async function _apiTimed(path, opts) {
  Progress.push();
  try { return await _apiInner(path, opts); } finally { Progress.pop(); }
}

async function _apiInner(path, { method = "GET", body, auth = true, form, _retried = false } = {}) {
  const headers = {};
  if (auth && !isLoggedIn()) requireAuth();
  const pathname = path.split("?")[0];
  let payload;

  try {
    if (Secure.available) {
      await Secure.ensure();
      headers["X-Secure-Session"] = Secure.id;
    }
    if (form) {
      payload = form; // multipart (photos) — browser sets the boundary
    } else if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = Secure.available
        ? JSON.stringify(await Secure.encrypt({ ts: Date.now(), data: body }, `${method} ${pathname}`))
        : JSON.stringify(body);
    }
  } catch (_) {
    throw new ApiError(GENERIC_ERROR, 0, "SECURE_SETUP_FAILED");
  }

  let res;
  try {
    res = await fetch(path, { method, headers, body: payload, credentials: "same-origin", cache: "no-store" });
  } catch (_) {
    throw new ApiError(navigator.onLine === false ? NETWORK_ERROR : GENERIC_ERROR, 0, "NETWORK");
  }

  // Secure session expired (server restart / TTL) — re-handshake once.
  if (res.status === 428 && !_retried) {
    Secure.reset();
    return _apiInner(path, { method, body, auth, form, _retried: true });
  }
  if (res.status === 401 && auth) {
    clearTokens();
    window.location.replace("/login?expired=1");
    return new Promise(() => {});
  }

  let data = null;
  try {
    const raw = await res.json();
    data = res.headers.get("X-Secure") === "1" ? await Secure.decrypt(raw, `RES ${pathname}`) : raw;
  } catch (_) {
    data = null;
  }

  if (!res.ok) {
    // Never show internal errors: anything 5xx (or unreadable) is generic.
    const message = res.status >= 500 || !data || !data.message ? GENERIC_ERROR : data.message;
    throw new ApiError(message, res.status, (data && data.code) || "ERROR", data);
  }
  if (method === "GET" && pathname === "/api/profile/me" && data) {
    try { sessionStorage.setItem("mg_me", JSON.stringify(data)); } catch (_) {}
  }
  return data;
}
const apiUpload = (path, formData) => api(path, { method: "POST", form: formData });

/* ------------------------------------------------------------------ */
/* Toasts                                                              */
/* ------------------------------------------------------------------ */
const toast = (() => {
  // Every message stays on screen for 3.5 s - even across a redirect: live
  // toasts are kept in sessionStorage and re-shown with their remaining time
  // on the next page, so "Saved!" followed by navigation is still readable.
  const DURATION = 3500;
  const KEY = "mg_toasts";
  const ICON = { success: "check-circle", error: "alert", info: "info" };
  const TITLE = { success: "Done", error: "Something went wrong", info: "Heads up" };
  const read = () => { try { return JSON.parse(sessionStorage.getItem(KEY) || "[]"); } catch (_) { return []; } };
  const write = (list) => { try { sessionStorage.setItem(KEY, JSON.stringify(list.filter((t) => t.until > Date.now()))); } catch (_) {} };

  function render(t) {
    const stack = document.getElementById("toast-stack");
    if (!stack) return;
    const el = document.createElement("div");
    el.className = `toast toast-${t.type}`;
    el.setAttribute("role", t.type === "error" ? "alert" : "status");
    el.innerHTML = `${icon(ICON[t.type])}<div class="t-body"><span class="t-title">${esc(t.title || TITLE[t.type])}</span>${esc(t.message)}</div>`;
    stack.appendChild(el);
    while (stack.children.length > 3) stack.firstChild.remove();
    const remove = () => {
      write(read().filter((x) => x.id !== t.id));
      el.classList.add("leaving");
      setTimeout(() => el.remove(), 220);
    };
    el.addEventListener("click", remove);
    setTimeout(remove, Math.max(400, t.until - Date.now()));
  }

  function show(type, message, { title } = {}) {
    if (!message) return;
    if (read().some((x) => x.type === type && x.message === message && x.until > Date.now())) return; // already on screen
    const t = { id: `${Date.now()}${Math.random()}`, type, message, title, until: Date.now() + DURATION };
    write([...read(), t].slice(-3));
    render(t);
  }

  // Re-show toasts carried over from the previous page.
  const resume = () => read().forEach(render);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", resume);
  else resume();

  return {
    success: (m, o) => show("success", m, o),
    error: (m, o) => show("error", m, o),
    info: (m, o) => show("info", m, o),
  };
})();

/** One place to turn any thrown error into the right user-facing feedback. */
function showError(err, inlineEl) {
  if (err && err.code === "SUBSCRIPTION_REQUIRED") { openPaywall(err.message); return; }
  const msg = (err && err.message && err instanceof ApiError) ? err.message : GENERIC_ERROR;
  if (inlineEl) { inlineEl.className = "alert alert-error"; inlineEl.innerHTML = `${icon("alert")}<span>${esc(msg)}</span>`; }
  else toast.error(msg);
}
function showInline(el, type, msg) {
  if (!el) return;
  el.className = `alert alert-${type}`;
  el.innerHTML = `${icon(type === "success" ? "check-circle" : type === "error" ? "alert" : "info")}<span>${esc(msg)}</span>`;
}
function clearInline(el) { if (el) { el.className = "alert"; el.innerHTML = ""; } }

function setLoading(btn, loading, label) {
  if (!btn) return;
  if (loading) {
    btn.dataset.label = btn.dataset.label || btn.innerHTML;
    btn.classList.add("is-loading");
    btn.disabled = true;
    if (label) btn.textContent = label;
  } else {
    btn.classList.remove("is-loading");
    btn.disabled = false;
    if (btn.dataset.label) btn.innerHTML = btn.dataset.label;
  }
}

/* ------------------------------------------------------------------ */
/* Modal / dialogs                                                     */
/* ------------------------------------------------------------------ */
let modalOnClose = null;
function openModal(html, { flush = false, onClose } = {}) {
  const root = document.getElementById("modal-root");
  root.innerHTML = `<div class="modal-overlay" data-overlay><div class="modal-card ${flush ? "flush" : ""}" role="dialog" aria-modal="true">${html}</div></div>`;
  document.body.style.overflow = "hidden";
  modalOnClose = onClose || null;
  return root.querySelector(".modal-card");
}
function closeModal() {
  const root = document.getElementById("modal-root");
  if (!root || !root.innerHTML) return;
  root.innerHTML = "";
  document.body.style.overflow = "";
  const cb = modalOnClose; modalOnClose = null;
  if (cb) cb();
}
document.addEventListener("click", (e) => {
  if (e.target.matches("[data-overlay]") || e.target.closest("[data-close]")) closeModal();
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

function confirmDialog({ title, message, confirmText = "Confirm", cancelText = "Cancel", danger = false, iconName = "alert" }) {
  return new Promise((resolve) => {
    let answered = false;
    const card = openModal(`
      <div class="text-center">
        <div class="dialog-icon ${danger ? "danger" : ""}">${icon(iconName)}</div>
        <h2>${esc(title)}</h2>
        <p class="subtitle">${esc(message)}</p>
        <div class="btn-stack">
          <button class="btn ${danger ? "btn-danger" : "btn-primary"}" data-yes>${esc(confirmText)}</button>
          <button class="btn btn-ghost" data-close>${esc(cancelText)}</button>
        </div>
      </div>`, { onClose: () => { if (!answered) resolve(false); } });
    card.querySelector("[data-yes]").onclick = () => { answered = true; closeModal(); resolve(true); };
  });
}

function openPaywall(message, { title = "Unlock Mingly Plus" } = {}) {
  const card = openModal(`
    <div class="text-center paywall">
      <div class="dialog-icon" style="background:var(--gradient);color:#fff">${icon("crown")}</div>
      <h2>${esc(title)}</h2>
      <p class="subtitle">${esc(message || "You've reached your free limit. Upgrade to keep connecting.")}</p>
      <div class="pw-list">
        <div class="list-row">${icon("check")}<span>Unlimited chats &amp; every profile unblurred</span></div>
        <div class="list-row">${icon("check")}<span>HD video calls with screen sharing</span></div>
        <div class="list-row">${icon("check")}<span>Share photos &amp; files up to 10 MB</span></div>
        <div class="list-row">${icon("check")}<span>100 &ndash; 500 Super Likes included</span></div>
      </div>
      <div class="pw-price">Plans from <strong>&#8377;149</strong> &middot; cancel anytime</div>
      <div class="btn-stack">
        <button class="btn btn-primary" data-subscribe>${icon("crown")}See plans</button>
        <button class="btn btn-ghost" data-close>Maybe later</button>
      </div>
    </div>`);
  card.querySelector("[data-subscribe]").onclick = () => { window.location.href = "/plus?next=" + encodeURIComponent(location.pathname + location.search); };
}

/* Free trial over -> show the upgrade popup once per visit. */
function maybeShowPlanPopup(me) {
  if (!me || !me.plan || me.plan.status !== "EXPIRED") return;
  if (location.pathname.startsWith("/plus") || location.pathname.startsWith("/payment")) return;
  try { if (sessionStorage.getItem("mg_pw_shown")) return; sessionStorage.setItem("mg_pw_shown", "1"); } catch (_) {}
  setTimeout(() => {
    if (!document.getElementById("modal-root").innerHTML) {
      openPaywall("Your 15-day free trial has ended. Upgrade to keep chatting, liking and seeing everyone.", { title: "Your free trial has ended" });
    }
  }, 900);
}

/* Where a pending profile task is fixed (straight to that section). */
function nudgeHref(task) {
  if (!task || !task.href) return "/me#strength";
  return task.href.startsWith("#") ? `/me${task.href === "#location" ? "#strength" : task.href}` : task.href;
}

/* Profile strength banner (Discover / Likes / Chats pages). */
function maybeShowProfileNudge(me) {
  const slot = document.getElementById("profile-nudge");
  if (!slot || !me || !me.completeness || me.completeness.percent >= 100) return;
  try { if (localStorage.getItem("mg_nudge_closed")) return; } catch (_) {}
  const c = me.completeness;
  const next = c.tasks.find((t) => !t.done);
  slot.innerHTML = `<div class="nudge">
    <div class="nudge-ring" style="--p:${c.percent}"><span>${c.percent}%</span></div>
    <div class="grow"><strong>Complete your profile for better matches</strong>
      <div class="faint">${c.pending} task${c.pending === 1 ? "" : "s"} pending${next ? ` &middot; next: ${esc(next.label)}` : ""}</div></div>
    ${next && next.key === "bio"
      ? `<button class="btn btn-primary btn-sm btn-auto" id="nudge-bio">${icon("sparkle")}Write with AI</button>`
      : `<a class="btn btn-primary btn-sm btn-auto" href="${esc(nudgeHref(next))}">Finish</a>`}
    <button class="icon-btn nudge-x" aria-label="Dismiss">${icon("x")}</button></div>`;
  const text = $(".nudge .grow", slot);
  if (text && next) { text.style.cursor = "pointer"; text.onclick = () => {
    if (next.key === "bio") openBioWriter({ onSaved: () => { slot.innerHTML = ""; refreshChrome(); } });
    else location.href = nudgeHref(next);
  }; }
  const bioBtn = $("#nudge-bio", slot);
  if (bioBtn) bioBtn.onclick = () => openBioWriter({ onSaved: () => { slot.innerHTML = ""; refreshChrome(); } });
  $(".nudge-x", slot).onclick = () => { slot.innerHTML = ""; try { localStorage.setItem("mg_nudge_closed", "1"); } catch (_) {} };
}
document.addEventListener("me:loaded", (e) => { maybeShowPlanPopup(e.detail); maybeShowProfileNudge(e.detail); });

/* ------------------------------------------------------------------ */
/* OTP boxes + countdown                                               */
/* ------------------------------------------------------------------ */
function wireOtpBoxes(containerId, onComplete) {
  const boxes = $$(`#${containerId} .otp-digit`);
  boxes.forEach((box, i) => {
    box.setAttribute("placeholder", " ");
    box.setAttribute("autocomplete", i === 0 ? "one-time-code" : "off");
    box.addEventListener("input", () => {
      const digits = box.value.replace(/\D/g, "");
      if (digits.length > 1) { // autofill / paste into one box
        digits.slice(0, boxes.length).split("").forEach((d, idx) => { boxes[idx].value = d; });
        boxes[Math.min(digits.length, boxes.length) - 1].focus();
      } else {
        box.value = digits;
        if (digits && i < boxes.length - 1) boxes[i + 1].focus();
      }
      if (onComplete && boxes.every((b) => b.value)) onComplete();
    });
    box.addEventListener("keydown", (e) => { if (e.key === "Backspace" && !box.value && i > 0) boxes[i - 1].focus(); });
  });
  if (boxes[0]) boxes[0].focus();
  return {
    value: () => boxes.map((b) => b.value).join(""),
    clear: () => { boxes.forEach((b) => (b.value = "")); boxes[0].focus(); },
  };
}
function startCountdown(btn, seconds, label) {
  let left = seconds;
  btn.disabled = true;
  const tick = () => {
    if (left <= 0) { btn.disabled = false; btn.textContent = label; return; }
    btn.textContent = `${label} in ${left}s`;
    left -= 1;
    setTimeout(tick, 1000);
  };
  tick();
}

/* ------------------------------------------------------------------ */
/* Location (best effort, once per session)                            */
/* ------------------------------------------------------------------ */
function captureLocationAndSend({ force = false } = {}) {
  // Ask at most once per day; the answer (allowed or not) is remembered and
  // the position is saved on the server, so nearby sorting keeps working.
  if (!navigator.geolocation) return Promise.resolve(false);
  const today = new Date().toISOString().slice(0, 10);
  try { if (!force && localStorage.getItem("mg_loc_day") === today) return Promise.resolve(false); } catch (_) {}
  return new Promise((resolve) => {
    navigator.geolocation.getCurrentPosition(
      (p) => {
        try { localStorage.setItem("mg_loc_day", today); } catch (_) {}
        api("/api/profile/location", { method: "POST", body: { latitude: p.coords.latitude, longitude: p.coords.longitude } })
          .then(() => resolve(true)).catch(() => resolve(false));
      },
      () => { try { localStorage.setItem("mg_loc_day", today); } catch (_) {} resolve(false); },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 3600000 }
    );
  });
}

/* Location banner: shown every visit while location is off. Without location
   the app shows people from everywhere; with it, "within N km" works. */
async function showLocationBanner(slot, me, { onEnabled } = {}) {
  if (!slot) return;
  if (!me || me.latitude != null) { slot.innerHTML = ""; return; }
  let state = "prompt";
  try { if (navigator.permissions) state = (await navigator.permissions.query({ name: "geolocation" })).state; } catch (_) {}
  const denied = state === "denied" || !navigator.geolocation;
  slot.innerHTML = `<div class="loc-banner">
    <span class="loc-ico">${icon("pin")}</span>
    <div class="grow"><strong>${denied ? "Location is blocked" : "Turn on location"}</strong>
      <div class="faint">${denied
        ? "You're seeing people from everywhere. To see who's near you, allow location for this site in your browser settings (the lock icon next to the address), then reload."
        : "You're seeing people from everywhere. Allow location to see people near you and choose how many km away."}</div></div>
    ${denied ? "" : `<button class="btn btn-primary btn-sm btn-auto" id="loc-allow">Allow location</button>`}
  </div>`;
  const btn = $("#loc-allow", slot);
  if (btn) btn.onclick = async () => {
    setLoading(btn, true, "Allowing...");
    const ok = await captureLocationAndSend({ force: true });
    if (ok) {
      slot.innerHTML = "";
      toast.success("We'll now show people near you first.", { title: "Location on" });
      if (onEnabled) onEnabled();
    } else {
      setLoading(btn, false);
      showLocationBanner(slot, me, { onEnabled });
    }
  };
}

/* ------------------------------------------------------------------ */
/* Shared profile detail renderer (deck sheet, likes, /u/<id>)          */
/* ------------------------------------------------------------------ */
/* Tinder-style photo carousel: swipe on touch, tap left/right half (or the
   arrows) to step, progress bars on top. Works for any profile popup. */
function photoCarousel(list, name) {
  const urls = (list || []).map(safeUrl).filter(Boolean);
  const letter = esc((name || "?").trim().charAt(0).toUpperCase());
  if (!urls.length) {
    return `<div class="pd-carousel empty-photos"><div class="pd-slide"><span class="av-letter">${letter}</span></div>
      <div class="pd-nophoto">${icon("camera")}No photos yet</div></div>`;
  }
  const many = urls.length > 1;
  return `<div class="pd-carousel" data-carousel data-i="0" ${many ? 'tabindex="0" aria-label="Photos - use arrow keys or swipe"' : ""}>
    <div class="pd-track">${urls.map((u, i) => `<div class="pd-slide"><span class="av-letter">${letter}</span>
      <img src="${u}" alt="Photo ${i + 1} of ${esc(name || "")}" ${i ? 'loading="lazy"' : ""} decoding="async" style="object-position:${photoFocus(u)}" data-fallback-img></div>`).join("")}</div>
    ${many ? `<div class="pd-bars">${urls.map((_, i) => `<i class="${i ? "" : "on"}"></i>`).join("")}</div>
      <button type="button" class="pd-nav prev" data-car="-1" aria-label="Previous photo">${icon("back")}</button>
      <button type="button" class="pd-nav next" data-car="1" aria-label="Next photo">${icon("chev")}</button>
      <span class="pd-count">1 / ${urls.length}</span>` : ""}
  </div>`;
}
function _carouselShow(car, i) {
  const slides = $$(".pd-slide", car);
  const n = slides.length;
  const idx = ((i % n) + n) % n;
  car.dataset.i = idx;
  const track = $(".pd-track", car);
  track.scrollTo({ left: idx * track.clientWidth, behavior: "smooth" });
  $$(".pd-bars i", car).forEach((b, j) => b.classList.toggle("on", j === idx));
  const c = $(".pd-count", car);
  if (c) c.textContent = `${idx + 1} / ${n}`;
}
document.addEventListener("click", (e) => {
  const nav = e.target.closest("[data-car]");
  if (nav) { const car = nav.closest("[data-carousel]"); _carouselShow(car, +car.dataset.i + +nav.dataset.car); return; }
  const slide = e.target.closest("[data-carousel] .pd-slide");
  if (slide && !slide.closest(".post-media")) { // in the feed a tap is reserved for double-tap-to-like
    const car = slide.closest("[data-carousel]");
    const r = car.getBoundingClientRect();
    _carouselShow(car, +car.dataset.i + (e.clientX - r.left < r.width / 3 ? -1 : 1));
  }
});
/* Mouse drag to slide photos on laptops (fingers already swipe natively). */
let _drag = null;
document.addEventListener("pointerdown", (e) => {
  if (e.pointerType !== "mouse" || e.button !== 0) return;
  const track = e.target.closest("[data-carousel] .pd-track");
  if (!track || e.target.closest("[data-car]")) return;
  _drag = { track, x: e.clientX, left: track.scrollLeft, moved: false };
});
document.addEventListener("pointermove", (e) => {
  if (!_drag) return;
  const dx = e.clientX - _drag.x;
  if (!_drag.moved && Math.abs(dx) < 6) return;
  if (!_drag.moved) { _drag.moved = true; _drag.track.classList.add("dragging"); }
  _drag.track.scrollLeft = _drag.left - dx;
});
document.addEventListener("pointerup", (e) => {
  if (!_drag) return;
  const d = _drag; _drag = null;
  if (!d.moved) return;
  d.track.classList.remove("dragging");
  const car = d.track.closest("[data-carousel]");
  const w = Math.max(1, d.track.clientWidth);
  const dx = e.clientX - d.x;
  const start = Math.round(d.left / w);
  // a short flick is enough to change photo
  _carouselShow(car, Math.abs(dx) > w * 0.15 ? start + (dx < 0 ? 1 : -1) : start);
  document.dispatchEvent(new CustomEvent("carousel:dragged"));
  const swallow = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
  window.addEventListener("click", swallow, { capture: true, once: true });
  setTimeout(() => window.removeEventListener("click", swallow, { capture: true }), 50);
});
document.addEventListener("keydown", (e) => {
  const car = e.target.closest && e.target.closest("[data-carousel]");
  if (!car || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
  e.preventDefault();
  _carouselShow(car, +car.dataset.i + (e.key === "ArrowRight" ? 1 : -1));
});

document.addEventListener("scroll", (e) => { // keep bars in sync with finger swipes
  const track = e.target;
  if (!(track instanceof Element) || !track.classList.contains("pd-track")) return;
  const car = track.closest("[data-carousel]");
  const idx = Math.round(track.scrollLeft / Math.max(1, track.clientWidth));
  if (String(idx) === car.dataset.i) return;
  car.dataset.i = idx;
  $$(".pd-bars i", car).forEach((b, j) => b.classList.toggle("on", j === idx));
  const c = $(".pd-count", car);
  if (c) c.textContent = `${idx + 1} / ${$$(".pd-slide", car).length}`;
}, true);

/* Profile popup (People, Events, Notifications): photos, details, and the
   connection request flow. Phone/email only after both accept. */
async function openProfilePopup(userId, { onChange } = {}) {
  if (userId === getUserIdFromToken()) { location.href = "/me"; return; }
  openModal(`<div class="skeleton" style="height:420px;border-radius:22px"></div>`);
  let p;
  try { p = await api(`/api/people/${encodeURIComponent(userId)}`); }
  catch (err) { closeModal(); showError(err); return; }

  const contact = (p.phone || p.email)
    ? `<div class="pd-section"><h4>Contact</h4><div class="pd-tags">
        ${p.phone ? `<a class="tag" href="tel:${esc(p.phone)}">${icon("phone")}${esc(p.phone)}</a>` : ""}
        ${p.email ? `<a class="tag" href="mailto:${esc(p.email)}">${icon("mail")}${esc(p.email)}</a>` : ""}</div></div>`
    : `<div class="pd-section"><h4>Contact</h4><span class="tag">${icon("lock")}Private &middot; ${
        p.connection === "CONNECTED" ? "they haven't chosen to share their phone and email."
        : p.connection === "REQUESTED" ? "visible only if they accept your request and allow sharing."
        : p.connection === "INCOMING" ? "accept their request; contact is shared only if they allow it."
        : "visible only to connections they allow."}</span></div>`;
  const actions = p.connection === "INCOMING"
    ? `<div class="decision-bar"><button class="btn btn-ghost" data-pa="decline">${icon("x")}Decline</button>
        <button class="btn btn-primary" data-pa="accept">${icon("check")}Accept request</button></div>`
    : p.connection === "CONNECTED"
      ? `<div class="pp-status ok">${icon("check-circle")}You're connected</div>
         ${p.match_id ? `<div class="pp-comm">
           <a class="btn btn-primary" href="/chat/${esc(p.match_id)}">${icon("chat")}Chat</a>
           <button type="button" class="btn btn-ghost ${p.can_call ? "" : "locked"}" data-call="audio">${icon(p.can_call ? "phone" : "lock")}Audio</button>
           <button type="button" class="btn btn-ghost ${p.can_call ? "" : "locked"}" data-call="video">${icon(p.can_call ? "video" : "lock")}Video</button>
         </div>${p.can_call ? "" : `<p class="faint" style="font-size:12px;margin:6px 0 0">Chat is free. Audio and video calls come with the ₹399 and ₹599 plans.</p>`}` : ""}
         <button class="btn btn-ghost btn-sm" data-pa="remove" style="margin-top:8px">Remove connection</button>`
      : p.connection === "REQUESTED"
        ? `<div class="pp-status">${icon("zap")}Request sent &middot; waiting for ${esc(p.display_name)}</div>
           <button class="btn btn-ghost btn-sm" data-pa="remove" style="margin-top:8px">Cancel request</button>`
        : `<button class="btn btn-primary" data-pa="connect">${icon("plus")}Send connection request</button>`;
  const view = { ...p, compatibility: null, matched: false, phone: null, email: null };
  const card = openModal(`<button class="icon-btn modal-close" aria-label="Close" data-close>${icon("x")}</button>
    ${profileDetailHtml(view, { actions: false })}${contact}
    <div class="pp-actions">${actions}</div>
    <div class="safety-row">
      <button class="btn btn-ghost btn-sm" data-act="report">${icon("flag")}Report</button>
      <button class="btn btn-ghost btn-sm" data-act="block">${icon("ban")}Block</button></div>`, { flush: false });

  $$("[data-pa]", card).forEach((b) => (b.onclick = async () => {
    const action = b.dataset.pa;
    if (action === "remove") {
      const ok = await confirmDialog({
        title: p.connection === "CONNECTED" ? `Remove ${p.display_name}?` : "Cancel this request?",
        message: p.connection === "CONNECTED" ? "You'll stop seeing each other's phone number and email." : "They won't be notified.",
        confirmText: p.connection === "CONNECTED" ? "Remove" : "Cancel request", cancelText: "Keep", danger: true,
      });
      if (!ok) { openProfilePopup(userId, { onChange }); return; }
    }
    setLoading(b, true, "Please wait...");
    try {
      const base = `/api/people/${encodeURIComponent(p.id)}`;
      const r = action === "remove" ? await api(`${base}/connection`, { method: "DELETE" }) : await api(`${base}/${action}`, { method: "POST" });
      const titles = { connect: "Request sent", accept: "You're connected", decline: "Request declined", remove: "Updated" };
      toast.success(r.message, { title: titles[action] });
      if (r.connection === "CONNECTED") confetti();
      if (onChange) onChange();
      openProfilePopup(userId, { onChange });
    } catch (err) { setLoading(b, false); showError(err); }
  }));
  $$("[data-call]", card).forEach((b) => (b.onclick = () => {
    if (!p.can_call) {
      openPaywall("Audio and video calls come with the ₹399 and ₹599 plans. Chat stays free.", { title: `Call ${p.display_name}` });
      return;
    }
    location.href = `/chat/${encodeURIComponent(p.match_id)}?start=${b.dataset.call}`;
  }));
  $('[data-act="report"]', card).onclick = async () => { if (await reportUser(p.id, p.display_name)) { closeModal(); if (onChange) onChange(); } };
  $('[data-act="block"]', card).onclick = async () => { if (await blockUser(p.id, p.display_name)) { closeModal(); if (onChange) onChange(); } };
}

/* Trust badge: blue "Verified" when verification passed, green "Live selfie"
   when they took a real camera selfie that's waiting for review. */
function trustBadge(p, small = false) {
  if (p.face_verified) return `<span class="badge badge-verified ${small ? "badge-sm" : ""}">${icon("badge")}Verified</span>`;
  if (p.live_selfie) return `<span class="badge badge-selfie ${small ? "badge-sm" : ""}" title="Took a live camera selfie">${icon("camera")}Live selfie</span>`;
  return "";
}

function profileDetailHtml(p, { actions = true } = {}) {
  const photos = photoCarousel(p.photos, p.display_name);
  const facts = [
    p.distance_km != null ? [icon("pin"), `${p.distance_km} km away`] : p.city ? [icon("pin"), esc(p.city)] : null,
    p.work ? [icon("briefcase"), esc(p.work)] : null,
    p.education ? [icon("cap"), esc(p.education)] : null,
    p.height_cm ? [icon("ruler"), `${p.height_cm} cm`] : null,
    p.language ? [icon("globe"), esc(p.language)] : null,
    p.intention ? [icon("target"), esc(p.intention)] : null,
  ].filter(Boolean);
  const compat = p.compatibility != null ? `
    <div class="pd-section compat-box">
      <div class="compat-ring" style="--p:${Number(p.compatibility) || 0}"><span>${Number(p.compatibility) || 0}%</span></div>
      <div><strong>Why you'd click</strong>
        <ul>${(p.reasons && p.reasons.length ? p.reasons : ["You fit each other's preferences"]).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      </div>
    </div>` : "";
  return `
    ${photos}
    ${p.super_liked_you ? `<div class="hero-banner" style="margin:14px 0 0">${icon("star")}<div><strong>${esc(p.display_name)} super liked you!</strong><div class="faint">Like back to match instantly.</div></div></div>`
      : p.liked_you ? `<div class="hero-banner" style="margin:14px 0 0">${icon("heart")}<div><strong>${esc(p.display_name)} already likes you</strong><div class="faint">Like back to match instantly.</div></div></div>` : ""}
    <div class="pd-head">
      <h2>${esc(p.display_name || "Someone")}${p.age ? `<span style="font-weight:400">, ${p.age}</span>` : ""}</h2>
      ${trustBadge(p)}
      ${p.activity ? `<span class="active-dot">${esc(p.activity)}</span>` : ""}
    </div>
    ${facts.length ? `<div class="pd-tags">${facts.map(([i, t]) => `<span class="tag">${i}${t}</span>`).join("")}</div>` : ""}
    ${compat}
    ${p.bio ? `<div class="pd-section"><h4>About</h4><p style="margin:0;white-space:pre-wrap">${esc(p.bio)}</p></div>` : ""}
    ${(p.interests || []).length ? `<div class="pd-section"><h4>Interests</h4><div class="pd-tags">${p.interests.map((i) => `<span class="tag">${esc(i)}</span>`).join("")}</div></div>` : ""}
    ${(p.values || []).length ? `<div class="pd-section"><h4>Values</h4><div class="pd-tags">${p.values.map((i) => `<span class="tag">${esc(i)}</span>`).join("")}</div></div>` : ""}
    ${p.phone || p.email ? `<div class="pd-section"><h4>Contact</h4><div class="pd-tags">${p.phone ? `<span class="tag">${icon("phone")}${esc(p.phone)}</span>` : ""}${p.email ? `<span class="tag">${icon("mail")}${esc(p.email)}</span>` : ""}</div></div>`
      : actions && p.id ? `<div class="pd-section"><h4>Contact</h4><span class="tag">${icon("lock")}Phone and email are private</span></div>` : ""}
    ${actions ? `<div class="safety-row">
      <button class="btn btn-ghost btn-sm" data-act="report" data-id="${esc(p.id)}">${icon("flag")}Report</button>
      <button class="btn btn-ghost btn-sm" data-act="block" data-id="${esc(p.id)}">${icon("ban")}Block</button>
    </div>` : ""}`;
}

/* Block / report flows (used from deck, profile page and chat) */
async function blockUser(userId, name) {
  const ok = await confirmDialog({
    title: `Block ${name || "this person"}?`,
    message: "They won't be able to see your profile or message you, and any match will be removed.",
    confirmText: "Block", danger: true, iconName: "ban",
  });
  if (!ok) return false;
  try {
    const r = await api("/api/discovery/block", { method: "POST", body: { user_id: userId } });
    toast.success(r.message);
    return true;
  } catch (err) { showError(err); return false; }
}
function reportUser(userId, name) {
  return new Promise((resolve) => {
    const reasons = [["FAKE_PROFILE", "Fake profile / catfish"], ["INAPPROPRIATE", "Inappropriate photos or messages"], ["HARASSMENT", "Harassment or threats"], ["SCAM", "Scam or asking for money"], ["UNDERAGE", "Looks under 18"], ["OTHER", "Something else"]];
    let done = false;
    const card = openModal(`
      <h2>Report ${esc(name || "profile")}</h2>
      <p class="subtitle">Your report is confidential. We'll also block them for you.</p>
      <div class="chip-group" id="rep-reasons">${reasons.map(([c, l]) => `<button type="button" class="chip" data-code="${c}">${l}</button>`).join("")}</div>
      <div class="field" style="margin-top:16px"><label for="rep-details">Details (optional)</label><textarea id="rep-details" maxlength="1000" placeholder="Tell us what happened"></textarea></div>
      <div class="alert" id="rep-alert"></div>
      <div class="btn-stack"><button class="btn btn-danger" id="rep-send">Submit report</button><button class="btn btn-ghost" data-close>Cancel</button></div>
    `, { onClose: () => { if (!done) resolve(false); } });
    let reason = null;
    $$("#rep-reasons .chip", card).forEach((c) => c.onclick = () => {
      $$("#rep-reasons .chip", card).forEach((x) => x.classList.remove("chip-selected"));
      c.classList.add("chip-selected"); reason = c.dataset.code;
    });
    $("#rep-send", card).onclick = async (e) => {
      if (!reason) { showInline($("#rep-alert", card), "error", "Please choose a reason."); return; }
      setLoading(e.currentTarget, true, "Submitting...");
      try {
        const r = await api("/api/discovery/report", { method: "POST", body: { user_id: userId, reason, details: $("#rep-details", card).value.trim() || null } });
        done = true; closeModal(); toast.success(r.message); resolve(true);
      } catch (err) { setLoading(e.currentTarget, false); showError(err, $("#rep-alert", card)); }
    };
  });
}

/* ------------------------------------------------------------------ */
/* App chrome: badges, sidebar profile, scrolled topbar                */
/* ------------------------------------------------------------------ */
function setBadge(name, n) {
  $$(`[data-badge="${name}"]`).forEach((el) => { el.textContent = n > 0 ? (n > 99 ? "99+" : String(n)) : ""; });
}
function cachedMe() {
  try { const raw = sessionStorage.getItem("mg_me"); return raw ? JSON.parse(raw) : null; } catch (_) { return null; }
}
function paintChrome(me) {
  if (!me) return;
  const sideAvatar = $("#side-avatar");
  if (sideAvatar) sideAvatar.outerHTML = avatar(me.profile_photo_key, me.display_name, "", 'id="side-avatar"');
  const sideName = $("#side-name");
  if (sideName) sideName.textContent = me.display_name || "My profile";
  window.ME = me;
}
async function refreshChrome() {
  if (!getToken()) return;
  const cached = cachedMe();
  if (cached) { paintChrome(cached); document.dispatchEvent(new CustomEvent("me:loaded", { detail: cached })); }
  if (!document.querySelector(".app-shell")) return;
  try {
    const me = await api("/api/profile/me");
    paintChrome(me);
    if (!cached) document.dispatchEvent(new CustomEvent("me:loaded", { detail: me }));
  } catch (_) { /* chrome is best-effort */ }
  startLiveCounts();
}

/* Live badges: every 2 s ask the server how many notifications, connection
   requests and unread chat messages are waiting. Only while the tab is visible.
   Pages react to changes through the "live:counts" event (detail: {counts, prev}). */
const LIVE_EVERY_MS = 2000;
let _liveTimer = null, _liveBusy = false, _liveLast = null;
async function pollLive() {
  if (_liveBusy || document.visibilityState !== "visible" || !getToken()) return;
  _liveBusy = true;
  try {
    const c = await api("/api/live/counts");
    setBadge("notifications", c.notifications);
    setBadge("people", c.requests);
    setBadge("chats", c.messages);
    const prev = _liveLast;
    _liveLast = c;
    if (prev) {
      if (c.requests > prev.requests) toast.info(c.requests === 1 ? "New connection request" : `${c.requests} connection requests waiting`);
      document.dispatchEvent(new CustomEvent("live:counts", { detail: { counts: c, prev } }));
    }
  } catch (_) { /* a missed poll is fine; the next one retries */ }
  finally { _liveBusy = false; }
}
function startLiveCounts() {
  if (_liveTimer || !document.querySelector(".app-shell")) return;
  pollLive();
  _liveTimer = setInterval(pollLive, LIVE_EVERY_MS);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") pollLive(); });
}
document.addEventListener("DOMContentLoaded", () => {
  const bar = $(".topbar");
  if (bar) window.addEventListener("scroll", () => bar.classList.toggle("scrolled", window.scrollY > 4), { passive: true });
  if (new URLSearchParams(location.search).get("expired")) toast.info("Your session expired. Please log in again.");
});

function confetti() {
  const wrap = document.createElement("div");
  wrap.className = "confetti";
  const colors = ["#ff3d7f", "#ff8a4c", "#ffc53d", "#9b6bff", "#ffffff"];
  for (let i = 0; i < 70; i++) {
    const p = document.createElement("i");
    p.style.left = Math.random() * 100 + "vw";
    p.style.background = colors[i % colors.length];
    p.style.animationDuration = 1.6 + Math.random() * 1.6 + "s";
    p.style.animationDelay = Math.random() * 0.4 + "s";
    wrap.appendChild(p);
  }
  document.body.appendChild(wrap);
  setTimeout(() => wrap.remove(), 3600);
}

/* Wingman bio helper (profile setup / edit): drafts a bio from your own profile. */
/* "Write a bio" task: AI reads the profile and offers 3 different bios. */
async function openBioWriter({ onSaved } = {}) {
  const card = openModal(`
    <button class="icon-btn modal-close" aria-label="Close" data-close>${icon("x")}</button>
    <div class="dialog-icon">${icon("sparkle")}</div>
    <h2 style="margin:6px 0 4px">Let AI write your bio</h2>
    <p class="subtitle" style="margin:0 0 6px">Three drafts based on your profile: interests, work and what you're looking for. Pick one and make it yours.</p>
    <div id="bio-opts">${'<div class="skeleton" style="height:92px;border-radius:16px;margin:10px 0"></div>'.repeat(3)}</div>
    <textarea id="bio-final" rows="5" class="input hidden" style="width:100%;margin-top:8px" maxlength="900" aria-label="Your bio"></textarea>
    <div class="faint" id="bio-wc" style="font-size:12px;margin:4px 2px 0"></div>
    <div class="btn-stack" style="margin-top:14px">
      <button class="btn btn-primary" id="bio-save" disabled>Use this bio</button>
      <button class="btn btn-ghost" id="bio-again">${icon("refresh")}Write new options</button>
    </div>`);
  const opts = $("#bio-opts", card), final = $("#bio-final", card), save = $("#bio-save", card), wc = $("#bio-wc", card);
  const count = () => {
    const n = wordCount(final.value);
    wc.textContent = final.classList.contains("hidden") ? "" : `${n} words${n < 20 ? " · at least 20 needed" : ""}`;
    save.disabled = n < 20;
  };
  final.addEventListener("input", count);

  async function fetchOptions() {
    opts.innerHTML = '<div class="skeleton" style="height:92px;border-radius:16px;margin:10px 0"></div>'.repeat(3);
    try {
      const r = await api("/api/ai/bio-options", { method: "POST" });
      opts.innerHTML = r.options.map((o, i) => `<button type="button" class="bio-option" data-i="${i}">
        <span class="bo-style">${esc(o.style)}</span>${esc(o.text)}</button>`).join("");
      $$(".bio-option", opts).forEach((b) => (b.onclick = () => {
        $$(".bio-option", opts).forEach((x) => x.classList.toggle("on", x === b));
        final.value = r.options[+b.dataset.i].text;
        final.classList.remove("hidden");
        count();
        final.focus();
      }));
    } catch (err) {
      opts.innerHTML = `<div class="alert alert-error show">${icon("alert")}<span>${esc(err.message)}</span></div>`;
    }
  }
  $("#bio-again", card).onclick = fetchOptions;
  save.onclick = async () => {
    setLoading(save, true, "Saving...");
    try {
      await api("/api/profile/me", { method: "PATCH", body: { bio: final.value.trim() } });
      closeModal();
      toast.success("Your new bio is live. Profiles with a bio get noticeably more likes.", { title: "Bio added" });
      if (onSaved) onSaved();
    } catch (err) { setLoading(save, false); showError(err); }
  };
  fetchOptions();
}

function wireBioHelper(textarea, onChange) {
  const btn = document.getElementById("bio-ai");
  if (!btn || !textarea) return;
  api("/api/ai/status").then((r) => { if (r.available) btn.classList.remove("hidden"); }).catch(() => {});
  btn.onclick = async () => {
    if (textarea.value.trim() && !(await confirmDialog({ title: "Replace your bio?", message: "Wingman will write a new draft from your profile. You can edit it before saving.", confirmText: "Write a draft", iconName: "sparkle" }))) return;
    setLoading(btn, true, "Writing...");
    try {
      const r = await api("/api/ai/bio", { method: "POST" });
      textarea.value = r.bio;
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      if (onChange) onChange();
      toast.success("Draft ready. Make it yours, then save.");
      textarea.focus();
    } catch (err) { showError(err); }
    finally { setLoading(btn, false); }
  };
}

/* Sliders: colour the chosen part of the track (between the two handles of an
   age range, or up to the handle of a single slider). */
function paintRanges(root = document) {
  root.querySelectorAll(".dual-range").forEach((box) => {
    const [a, b] = box.querySelectorAll('input[type="range"]');
    if (!a || !b) return;
    const min = +a.min || 0, max = +a.max || 100, span = Math.max(1, max - min);
    const lo = ((Math.min(+a.value, +b.value) - min) / span) * 100, hi = ((Math.max(+a.value, +b.value) - min) / span) * 100;
    box.style.setProperty("--lo", `${lo}%`); box.style.setProperty("--hi", `${hi}%`);
  });
  root.querySelectorAll('input[type="range"]').forEach((r) => {
    if (r.closest(".dual-range")) return;
    const min = +r.min || 0, max = +r.max || 100;
    r.style.setProperty("--p", `${((+r.value - min) / Math.max(1, max - min)) * 100}%`);
  });
}
document.addEventListener("input", (e) => {
  if (e.target.matches && e.target.matches('input[type="range"]')) paintRanges(e.target.closest(".dual-range") ? e.target.closest(".dual-range").parentElement : document);
});
document.addEventListener("DOMContentLoaded", () => paintRanges());
