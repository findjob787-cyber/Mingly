requireAuth();

/*
 * Chat room for one match (exactly two people).
 *  - Messages: encrypted WebSocket frames.
 *  - Photos / files (Plus): uploaded through the encrypted API, stored
 *    encrypted, fetched on demand and shown from in-memory blob URLs.
 *  - Video call (Plus): WebRTC peer-to-peer, end-to-end encrypted by the
 *    browsers (DTLS-SRTP). The socket only relays call set-up.
 */
const MATCH_ID = document.body.dataset.matchId;
const scroller = $("#chat-messages");
const input = $("#chat-input");
const sendBtn = $("#chat-send-btn");
const me = getUserIdFromToken();
let partner = null;
let features = { attachments: false, video_call: false, attachment_max_mb: 10 };
let socket = null;
let reconnectDelay = 1000;
let reconnectTimer = null;
let lastDay = null;
let typingTimer = null;
let lastTypingSent = 0;
let leaving = false;
const blobUrls = new Map(); // attachment id -> object URL (revoked on exit)

/* ---------------- rendering ---------------- */
function dayLabel(d) {
  const today = new Date(); const y = new Date(); y.setDate(today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === y.toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}
function fmtSize(n) {
  if (n >= 1048576) return `${(n / 1048576).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}
function attachmentHtml(m) {
  const a = m.attachment;
  if (m.kind === "IMAGE") {
    return `<button type="button" class="att-img" data-att="${esc(a.id)}" data-mime="${esc(a.mime)}" data-name="${esc(a.name)}" aria-label="Open photo">
      <span class="att-loading">${icon("image")}</span></button>`;
  }
  return `<button type="button" class="att-file" data-att="${esc(a.id)}" data-mime="${esc(a.mime)}" data-name="${esc(a.name)}">
    <span class="af-ico">${icon("file")}</span><span class="af-meta"><b>${esc(a.name)}</b><small>${fmtSize(a.size)}</small></span>${icon("download")}</button>`;
}
const seenIds = new Set();   // every message id already on screen (no duplicates)
let everConnected = false;
let heartbeat = null;
const outbox = [];           // messages typed while the connection was re-opening

/* Your message shows the instant you press send (clock icon), then turns
   into the saved message (ticks) when the server confirms it. */
let cidSeq = 0;
const pendingSends = new Map(); // cid -> body
function clockHtml() {
  return `<span class="ticks pending" title="Sending" aria-label="Sending"><svg viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><circle cx="7" cy="7" r="5.5"/><path d="M7 4v3l2 1.5"/></svg></span>`;
}
function showPending(body, cid) {
  if ($(".chat-intro", scroller)) { scroller.innerHTML = ""; lastDay = null; }
  const d = new Date();
  const label = dayLabel(d);
  if (label !== lastDay) { scroller.insertAdjacentHTML("beforeend", `<div class="chat-day">${label}</div>`); lastDay = label; }
  scroller.insertAdjacentHTML("beforeend",
    `<div class="bubble mine pending" data-cid="${cid}">${esc(body)}</div>
     <div class="bubble-meta mine" data-cid-meta="${cid}">${d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}<span class="seen">${clockHtml()}</span></div>`);
  scroller.scrollTop = scroller.scrollHeight;
}
function settlePending(cid, failed = false) {
  const b = scroller.querySelector(`[data-cid="${cid}"]`), meta = scroller.querySelector(`[data-cid-meta="${cid}"]`);
  if (failed) {
    if (b) b.classList.add("failed");
    if (meta) meta.innerHTML = `<button type="button" class="retry-send" data-retry="${cid}">Not sent &middot; tap to retry</button>`;
    return;
  }
  if (b) b.remove();
  if (meta) meta.remove();
  pendingSends.delete(cid);
}
async function sendText(body) {
  const cid = `c${Date.now().toString(36)}${(cidSeq++).toString(36)}`;
  pendingSends.set(cid, body);
  showPending(body, cid);
  if (socket && socket.readyState === WebSocket.OPEN && (await send({ body, cid }))) return;
  outbox.push({ body, cid });  // sent automatically the moment we're reconnected
  if (!socket || socket.readyState === WebSocket.CLOSED) { clearTimeout(reconnectTimer); reconnectDelay = 1000; connect(); }
}
scroller.addEventListener("click", (e) => {
  const r = e.target.closest("[data-retry]");
  if (!r) return;
  const cid = r.dataset.retry, body = pendingSends.get(cid);
  settlePending(cid);
  if (body) sendText(body);
});

/* "Video call started", "Video call ended · 2:35", "Missed video call"... worded for whoever is reading. */
function callLineHtml(m, d) {
  const c = m.call || {};
  const mineCall = c.caller_id === me;
  const word = c.media === "audio" ? "Voice call" : "Video call";
  const secs = Math.max(0, +c.duration || 0);
  const dur = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`;
  const text = c.event === "started" ? `${word} started`
    : c.event === "ended" ? `${word} ended${secs ? ` &middot; ${dur}` : ""}`
    : c.event === "missed" ? (mineCall ? `${word} &middot; No answer` : `Missed ${word.toLowerCase()}`)
    : c.event === "declined" ? (mineCall ? `${word} &middot; Declined` : `You declined the ${word.toLowerCase()}`)
    : word;
  const bad = c.event === "missed" || c.event === "declined";
  return `<div class="chat-call ${bad ? "bad" : ""}" data-meta="${esc(m.id)}">
    ${icon(c.media === "audio" ? "mic" : "video")}<span>${text}</span>
    <time>${d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</time></div>`;
}
function appendMessage(m, animate = true) {
  if (m.cid && pendingSends.has(m.cid) && m.sender_id === me) settlePending(m.cid);
  if (m.id) { if (seenIds.has(m.id)) return; seenIds.add(m.id); }
  removeTyping();
  const d = new Date(m.created_at);
  const label = dayLabel(d);
  if (label !== lastDay) { scroller.insertAdjacentHTML("beforeend", `<div class="chat-day">${label}</div>`); lastDay = label; }
  if (m.kind === "CALL" && m.call) {            // call lines: centred, like WhatsApp
    scroller.insertAdjacentHTML("beforeend", callLineHtml(m, d));
    scroller.scrollTop = scroller.scrollHeight;
    return;
  }
  const mine = m.sender_id === me;
  const hasAtt = m.attachment && (m.kind === "IMAGE" || m.kind === "FILE");
  // WhatsApp-style: the first message of a run from them shows their initial and name (never a phone number).
  const prev = scroller.lastElementChild;
  const firstOfRun = !mine && !(prev && prev.classList.contains("bubble-meta") && !prev.classList.contains("mine"));
  const who = (partner && partner.display_name) || "Them";
  const head = !mine && firstOfRun
    ? `<span class="b-av" aria-hidden="true">${esc(who.trim().charAt(0).toUpperCase() || "?")}</span><span class="b-name">~ ${esc(who)}</span>` : "";
  const inner = hasAtt
    ? `${attachmentHtml(m)}${m.body ? `<div class="att-caption">${esc(m.body)}</div>` : ""}`
    : esc(m.body);
  scroller.insertAdjacentHTML("beforeend",
    `<div class="bubble ${mine ? "mine" : "theirs"} ${hasAtt ? "has-att" : ""} ${head ? "first" : ""}" ${animate ? "" : 'style="animation:none"'}>${head}${inner}</div>
     <div class="bubble-meta ${mine ? "mine" : ""}" data-meta="${esc(m.id)}">${d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}${mine ? `<span class="seen">${ticksHtml(m.read)}</span>` : ""}</div>`);
  if (hasAtt && m.kind === "IMAGE") loadImage(scroller.lastElementChild.previousElementSibling.querySelector(".att-img"));
  scroller.scrollTop = scroller.scrollHeight;
}
function showIntro() {
  const shared = (partner && partner.interests) || [];
  const prompts = (partner && partner.prompts) || [];
  const ideas = [
    prompts[0] ? `"${prompts[0].answer}" — tell me more about that!` : null,
    shared[0] ? `I see you're into ${shared[0].toLowerCase()} — what got you started?` : null,
    "What does a perfect weekend look like for you?",
    "Two truths and a lie — go!",
  ].filter(Boolean).slice(0, 3);
  scroller.innerHTML = `<div class="chat-intro">
    ${avatar(partner && partner.profile_photo_key, partner && partner.display_name, "avatar-lg")}
    <h3>You matched with ${esc((partner && partner.display_name) || "someone")}</h3>
    <p class="muted">Break the ice &mdash; tap a suggestion or write your own.</p>
    <div class="icebreakers">${ideas.map((t) => `<button class="icebreaker" type="button">${esc(t)}</button>`).join("")}</div>
    <p class="faint" style="margin-top:14px">${icon("lock")} Private room &middot; only you two &middot; end-to-end encrypted</p></div>`;
  wireIcebreakers();
  if (features.wingman) loadAiIcebreakers();
}
function wireIcebreakers() {
  $$(".icebreaker", scroller).forEach((b) => (b.onclick = () => { input.value = b.textContent; autoGrow(); input.focus(); }));
}
async function loadAiIcebreakers() {
  const box = $(".icebreakers", scroller);
  if (!box) return;
  box.insertAdjacentHTML("beforebegin", `<p class="wing-label" id="wing-ice-label">${icon("sparkle")} Wingman is finding ideas from ${esc((partner && partner.display_name) || "their")} profile&hellip;</p>`);
  try {
    const r = await api(`/api/ai/icebreakers/${encodeURIComponent(MATCH_ID)}`, { method: "POST" });
    if (r.icebreakers && r.icebreakers.length && $(".icebreakers", scroller)) {
      $(".icebreakers", scroller).innerHTML = r.icebreakers.map((t) => `<button class="icebreaker" type="button">${esc(t)}</button>`).join("");
      wireIcebreakers();
      $("#wing-ice-label").innerHTML = `${icon("sparkle")} Wingman ideas &mdash; tap one, edit it, send it`;
      return;
    }
  } catch (_) { /* keep the built-in ideas */ }
  const l = $("#wing-ice-label"); if (l) l.remove();
}

/* ---------------- Wingman reply ideas (Plus) ---------------- */
const wingStrip = $("#wing-strip");
function hideWing() { wingStrip.classList.add("hidden"); wingStrip.innerHTML = ""; }
$("#wing-btn").onclick = async () => {
  if (!features.plus) { openPaywall("Wingman suggests friendly, funny and flirty replies that fit your chat. Get it with Mingly Plus.", { title: "Wingman reply ideas" }); return; }
  const btn = $("#wing-btn");
  btn.disabled = true;
  wingStrip.classList.remove("hidden");
  wingStrip.innerHTML = `<span class="wing-thinking">${icon("sparkle")} Thinking of replies&hellip;</span>`;
  try {
    const r = await api(`/api/ai/replies/${encodeURIComponent(MATCH_ID)}`, { method: "POST" });
    if (!r.suggestions.length) { hideWing(); toast.info("No ideas this time, try again."); return; }
    wingStrip.innerHTML = r.suggestions.map((s) => `<button type="button" class="wing-chip" data-text="${esc(s.text)}">
      <small>${esc(s.style)}</small>${esc(s.text)}</button>`).join("") + `<button type="button" class="icon-btn wing-close" aria-label="Close">${icon("x")}</button>`;
    $$(".wing-chip", wingStrip).forEach((c) => (c.onclick = () => { input.value = c.dataset.text; autoGrow(); input.focus(); hideWing(); }));
    $(".wing-close", wingStrip).onclick = hideWing;
  } catch (err) { hideWing(); showError(err); }
  finally { btn.disabled = false; }
};
function showTyping() {
  if ($("#typing", scroller)) return;
  scroller.insertAdjacentHTML("beforeend", `<div class="typing" id="typing"><i></i><i></i><i></i></div>`);
  scroller.scrollTop = scroller.scrollHeight;
  clearTimeout(typingTimer);
  typingTimer = setTimeout(removeTyping, 3500);
}
function removeTyping() { const t = $("#typing"); if (t) t.remove(); }

function renderHeader() {
  const who = $("#chat-who");
  who.href = `/u/${encodeURIComponent(partner.id)}`;
  $("#m-profile").href = who.href;
  who.innerHTML = `${avatar(partner.profile_photo_key, partner.display_name, "avatar-sm")}
    <div><div class="nm">${esc(partner.display_name || "Someone")}</div>
    <div class="st ${partner.activity === "Active now" ? "" : "off"}">${esc(partner.activity || (partner.face_verified ? "Verified profile" : ""))}</div></div>`;
  document.title = `${partner.display_name || "Chat"} — Mingly`;
  $("#call-btn").classList.toggle("locked", !features.video_call);
  const ab = $("#audio-call-btn");
  if (ab) ab.classList.toggle("locked", !features.video_call);
  $("#wing-btn").classList.toggle("hidden", !features.wingman);
  $("#wing-btn").classList.toggle("locked", !features.plus);
  $("#attach-btn").classList.toggle("locked", !features.attachments);
}

/* ---------------- attachments ---------------- */
async function fetchAttachment(id) {
  if (blobUrls.has(id)) return blobUrls.get(id);
  const r = await api(`/api/chat/${encodeURIComponent(MATCH_ID)}/attachments/${encodeURIComponent(id)}`);
  const isImage = /^image\/(jpeg|png|webp|gif)$/.test(r.mime);
  // Non-images are always typed as a download so nothing can run in the page.
  const blob = new Blob([b64.dec(r.data)], { type: isImage ? r.mime : "application/octet-stream" });
  const entry = { url: URL.createObjectURL(blob), name: r.name, isImage };
  blobUrls.set(id, entry);
  return entry;
}
async function loadImage(btn) {
  if (!btn) return;
  try {
    const { url } = await fetchAttachment(btn.dataset.att);
    btn.innerHTML = `<img src="${url}" alt="Shared photo" loading="lazy" />`;
  } catch (_) {
    btn.innerHTML = `<span class="att-loading">${icon("alert")} Photo unavailable</span>`;
  }
}
function downloadEntry(entry) {
  const a = document.createElement("a");
  a.href = entry.url; a.download = entry.name || "file"; a.rel = "noopener";
  document.body.appendChild(a); a.click(); a.remove();
}
scroller.addEventListener("click", async (e) => {
  const img = e.target.closest(".att-img");
  const file = e.target.closest(".att-file");
  try {
    if (img) {
      const entry = await fetchAttachment(img.dataset.att);
      const card = openModal(`<button class="icon-btn modal-close" data-close aria-label="Close">${icon("x")}</button>
        <img class="lightbox-img" src="${entry.url}" alt="Shared photo" />
        <button class="btn btn-secondary" id="lb-dl" style="margin-top:14px">${icon("download")}Download</button>`);
      $("#lb-dl", card).onclick = () => downloadEntry(entry);
    } else if (file) {
      file.classList.add("busy");
      downloadEntry(await fetchAttachment(file.dataset.att));
      file.classList.remove("busy");
    }
  } catch (err) { if (file) file.classList.remove("busy"); showError(err); }
});

$("#attach-btn").onclick = () => {
  if (!features.attachments) {
    openPaywall("Share photos and files (up to 10 MB) with your matches on Mingly Plus.", { title: "Photo & file sharing" });
    return;
  }
  $("#attach-input").click();
};
$("#attach-input").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  const max = (features.attachment_max_mb || 10) * 1024 * 1024;
  if (f.size > max) { toast.error(`Files can be up to ${features.attachment_max_mb || 10} MB.`); return; }
  const pending = document.createElement("div");
  pending.className = "bubble mine pending-upload";
  pending.innerHTML = `${icon("clip")} Sending ${esc(f.name)}&hellip;`;
  scroller.appendChild(pending);
  scroller.scrollTop = scroller.scrollHeight;
  try {
    const data = await new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(String(fr.result).split(",")[1] || "");
      fr.onerror = () => reject(new Error("read"));
      fr.readAsDataURL(f);
    });
    await api(`/api/chat/${encodeURIComponent(MATCH_ID)}/attachments`, {
      method: "POST", body: { name: f.name, mime: f.type || "application/octet-stream", data },
    });
    // The message itself arrives over the socket for both people.
  } catch (err) { showError(err); }
  finally { pending.remove(); }
});

/* ---------------- data ---------------- */
async function loadHistory() {
  try {
    const r = await api(`/api/chat/${encodeURIComponent(MATCH_ID)}/history`);
    partner = r.partner;
    features = r.features || features;
    if (partner) renderHeader();
    scroller.innerHTML = "";
    lastDay = null;
    seenIds.clear();
    if (!r.messages.length) showIntro();
    else r.messages.forEach((m) => appendMessage(m, false));
  } catch (err) {
    showError(err);
    scroller.innerHTML = `<div class="empty"><div class="empty-art">${icon("lock")}</div><h3>Conversation unavailable</h3><p class="muted">${esc(err.message)}</p><a class="btn btn-primary btn-auto" href="/matches">Back to chats</a></div>`;
    $("#chat-form").classList.add("hidden");
    $("#call-btn").classList.add("hidden");
    throw err;
  }
}

/* ---------------- encrypted websocket ---------------- */
/* Anything that arrived while the socket was down (phone asleep, network
   switch, proxy timeout) is fetched and added in place - no page reload. */
async function resync() {
  try {
    const r = await api(`/api/chat/${encodeURIComponent(MATCH_ID)}/history`);
    const missing = r.messages.filter((m) => !seenIds.has(m.id));
    if (!missing.length) return;
    if ($(".chat-intro", scroller)) { scroller.innerHTML = ""; lastDay = null; }
    missing.forEach((m) => appendMessage(m, true));
    if (r.messages.some((m) => m.sender_id === me && m.read)) $$(".seen").forEach((x) => (x.innerHTML = ticksHtml(true)));
  } catch (_) { /* next reconnect tries again */ }
}

async function wsEncrypt(obj) {
  return Secure.available ? JSON.stringify(await Secure.encrypt(obj, `WS ${MATCH_ID}`)) : JSON.stringify(obj);
}
async function wsDecrypt(text) {
  const data = JSON.parse(text);
  return Secure.available ? Secure.decrypt(data, `WS ${MATCH_ID}`) : data;
}
async function connect() {
  if (leaving) return;
  if (Secure.available) await Secure.ensure();
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  // Authenticated by the HttpOnly session cookie - nothing secret in the URL.
  const sid = Secure.id ? `?sid=${encodeURIComponent(Secure.id)}` : "";
  socket = new WebSocket(`${proto}//${location.host}/ws/chat/${encodeURIComponent(MATCH_ID)}${sid}`);
  socket.onopen = async () => {
    reconnectDelay = 1000;
    updateSend();
    send({ type: "read" });
    clearInterval(heartbeat);
    heartbeat = setInterval(() => send({ type: "ping" }), 25000);
    if (everConnected) await resync();
    everConnected = true;
    // Opened from a profile's Audio / Video button: start that call once connected.
    const startKind = new URLSearchParams(location.search).get("start");
    if (startKind && !window.__callStarted) {
      window.__callStarted = true;
      history.replaceState(null, "", location.pathname);
      setTimeout(() => Call.start(startKind === "audio" ? "audio" : "video"), 300);
    }
    while (outbox.length && socket.readyState === WebSocket.OPEN) await send(outbox.shift());
  };
  socket.onmessage = async (ev) => {
    let data;
    try { data = await wsDecrypt(ev.data); } catch (_) { return; }
    if (data.type === "error") {
      if (data.cid) settlePending(data.cid, true);
      if (data.error && data.error.code === "SUBSCRIPTION_REQUIRED") { Call.cleanup(); openPaywall(data.error.message); return; }
      showError(new ApiError(data.error.message, 400, data.error.code)); return;
    }
    if (data.type === "pong") return;
    if (data.type === "typing") { showTyping(); return; }
    if (data.type === "read") { if (data.reader_id !== me) $$(".seen").forEach((s) => (s.innerHTML = ticksHtml(true))); return; }
    if (data.type === "call") { Call.onCallFrame(data); return; }
    if (data.type === "rtc") { Call.onSignal(data.signal); return; }
    if (data.type === "message") {
      if ($(".chat-intro", scroller)) { scroller.innerHTML = ""; lastDay = null; }
      appendMessage(data);
      if (data.sender_id !== me && document.visibilityState === "visible") send({ type: "read" });
    }
  };
  socket.onclose = (ev) => {
    clearInterval(heartbeat);
    updateSend();
    if (leaving) return;
    if (ev.code === 4401) { location.replace("/login?expired=1"); return; }
    if (ev.code === 4403) { toast.error("This conversation is no longer available."); return; }
    if (ev.code === 4428) Secure.reset();
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 2, 15000);
  };
}
async function send(obj) {
  if (socket && socket.readyState === WebSocket.OPEN) { socket.send(await wsEncrypt(obj)); return true; }
  return false;
}

/* ---------------- video call (WebRTC) ---------------- */
const Call = (() => {
  const stage = $("#call-stage");
  const page = $("#chat-page");
  const remoteV = $("#remote-video");
  const localV = $("#local-video");
  const statusEl = $("#call-status");
  const ICE = [{ urls: ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"] }];
  let pc = null, local = null, screenTrack = null, state = "idle"; // idle | ringing-out | ringing-in | connecting | live
  let ringTimer = null, ringTimeout = null, clock = null, startedAt = 0, pendingIce = [];
  let incomingModal = false;
  let mode = "video"; // "video" | "audio"
  let lastRingAt = 0;

  function setStatus(t) { statusEl.textContent = t || ""; statusEl.classList.toggle("hidden", !t); }
  function showStage(on) {
    stage.classList.toggle("hidden", !on);
    page.classList.toggle("in-call", on);
    stage.classList.toggle("audio-call", on && mode === "audio");
    let face = $(".audio-face", stage);
    if (on && mode === "audio") {
      if (!face) { face = document.createElement("div"); face.className = "audio-face"; stage.prepend(face); }
      face.innerHTML = `${avatar(partner && partner.profile_photo_key, partner && partner.display_name, "avatar-lg")}
        <strong>${esc(partner ? partner.display_name : "")}</strong><span class="faint">Audio call</span>`;
    } else if (face) face.remove();
  }

  async function getMedia() {
    // Clear voice: echo cancellation, noise suppression, auto gain, mono 48 kHz.
    const audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1, sampleRate: 48000 };
    try {
      return await navigator.mediaDevices.getUserMedia(
        mode === "audio" ? { audio, video: false } : { video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio });
    } catch (_) {
      toast.error(mode === "audio" ? "Please allow microphone access to call." : "Please allow camera and microphone access to video call.");
      return null;
    }
  }

  function createPC() {
    pc = new RTCPeerConnection({ iceServers: ICE });
    local.getTracks().forEach((t) => pc.addTrack(t, local));
    pc.onicecandidate = (e) => { if (e.candidate) send({ type: "rtc", signal: { candidate: e.candidate.toJSON() } }); };
    pc.ontrack = (e) => {
      remoteV.srcObject = e.streams[0];
      state = "live";
      startedAt = Date.now();
      clearInterval(clock);
      clock = setInterval(() => {
        const s = Math.floor((Date.now() - startedAt) / 1000);
        setStatus(`${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`);
      }, 1000);
    };
    pc.onconnectionstatechange = () => {
      if (!pc) return;
      if (pc.connectionState === "failed") { toast.error("The call connection was lost."); end(); }
      if (pc.connectionState === "disconnected") setStatus("Reconnecting...");
    };
  }

  async function start(kind = "video") {
    // A call is ringing for me: the call button ANSWERS it - free for the
    // person receiving; only the person starting a call needs a plan.
    if (state === "ringing-in" || (state === "idle" && Date.now() - lastRingAt < 7000)) { accept(); return; }
    if (!features.video_call) {
      openPaywall("Audio and video calls come with the ₹399 and ₹599 plans. Chat stays free.", { title: kind === "audio" ? "Audio calls" : "Video calls" });
      return;
    }
    if (state !== "idle") return;
    mode = kind === "audio" ? "audio" : "video";
    if (!socket || socket.readyState !== WebSocket.OPEN) { toast.error("Reconnecting... please try again in a moment."); return; }
    local = await getMedia();
    if (!local) return;
    localV.srcObject = local;
    showStage(true);
    state = "ringing-out";
    setStatus(`Calling ${partner ? partner.display_name : ""}...`);
    const ring = () => send({ type: "call", action: "ring", media: mode });
    ring();
    ringTimer = setInterval(ring, 5000); // reaches them even if they open the chat late
    ringTimeout = setTimeout(() => { if (state === "ringing-out") { toast.info("No answer. Try again later."); end(); } }, 45000);
  }

  async function accept() {
    incomingModal = false;
    closeModal();
    local = await getMedia();
    if (!local) { send({ type: "call", action: "decline" }); state = "idle"; return; }
    localV.srcObject = local;
    showStage(true);
    state = "connecting";
    setStatus("Connecting...");
    createPC();
    send({ type: "call", action: "accept" });
  }

  function incoming(name, media) {
    // A room has exactly two people: a repeated ring during our own call (it
    // crosses the "accept" on the network) must never end the call.
    lastRingAt = Date.now();
    if (state !== "idle") return;
    if (incomingModal) return;
    mode = media === "audio" ? "audio" : "video";
    state = "ringing-in";
    incomingModal = true;
    const card = openModal(`
      <div class="text-center incoming-call">
        ${avatar(partner && partner.profile_photo_key, name, "avatar-lg")}
        <h2>${esc(name || "Your match")}</h2>
        <p class="subtitle">is ${mode === "audio" ? "audio" : "video"} calling you&hellip;</p>
        <div class="call-answer">
          <button class="cc-btn cc-end" data-decline aria-label="Decline">${icon("phone-off")}</button>
          <button class="cc-btn cc-accept" data-accept aria-label="Accept">${icon(mode === "audio" ? "phone" : "video")}</button>
        </div>
      </div>`, { onClose: () => { if (incomingModal) { incomingModal = false; send({ type: "call", action: "decline" }); state = "idle"; } } });
    $("[data-accept]", card).onclick = accept;
    $("[data-decline]", card).onclick = () => closeModal();
  }

  async function onCallFrame(f) {
    if (f.action === "ring") { if (state === "idle" || state === "ringing-in") incoming(f.name, f.media); return; }
    if (f.action === "accept" && state === "ringing-out") {
      clearInterval(ringTimer); clearTimeout(ringTimeout);
      state = "connecting";
      setStatus("Connecting...");
      createPC();
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      send({ type: "rtc", signal: { sdp: pc.localDescription.toJSON() } });
      return;
    }
    if (f.action === "decline") { if (state === "ringing-out") { toast.info(`${f.name || "They"} can't take the call right now.`); cleanup(); } return; }
    if (f.action === "busy") { if (state === "ringing-out") { toast.info("They're on another call."); cleanup(); } return; }
    if (f.action === "end") {
      if (incomingModal) { incomingModal = false; closeModal(); }
      if (state !== "idle") toast.info("Call ended.");
      cleanup();
    }
  }

  async function onSignal(sig) {
    if (!pc || !sig) return;
    try {
      if (sig.sdp) {
        await pc.setRemoteDescription(sig.sdp);
        if (sig.sdp.type === "offer") {
          const answer = await pc.createAnswer();
          await pc.setLocalDescription(answer);
          send({ type: "rtc", signal: { sdp: pc.localDescription.toJSON() } });
        }
        for (const c of pendingIce.splice(0)) await pc.addIceCandidate(c);
      } else if (sig.candidate) {
        if (pc.remoteDescription) await pc.addIceCandidate(sig.candidate);
        else pendingIce.push(sig.candidate);
      }
    } catch (_) { /* a bad/stale candidate is harmless */ }
  }

  function cleanup() {
    clearInterval(ringTimer); clearTimeout(ringTimeout); clearInterval(clock);
    ringTimer = ringTimeout = clock = null;
    if (pc) { pc.ontrack = pc.onicecandidate = pc.onconnectionstatechange = null; pc.close(); pc = null; }
    [local, remoteV.srcObject].forEach((s) => s && s.getTracks && s.getTracks().forEach((t) => t.stop()));
    if (screenTrack) { screenTrack.stop(); screenTrack = null; }
    local = null; remoteV.srcObject = null; localV.srcObject = null;
    pendingIce = [];
    state = "idle";
    showStage(false);
    mode = "video";
    page.classList.remove("chat-open");
    $("#cc-mic").classList.remove("off"); $("#cc-cam").classList.remove("off"); $("#cc-screen").classList.remove("on");
  }

  function end() {
    if (state !== "idle") send({ type: "call", action: "end" });
    cleanup();
  }

  function toggleTrack(kind, btn) {
    if (!local) return;
    const tracks = kind === "audio" ? local.getAudioTracks() : local.getVideoTracks();
    tracks.forEach((t) => (t.enabled = !t.enabled));
    const off = tracks.length && !tracks[0].enabled;
    btn.classList.toggle("off", off);
    btn.innerHTML = icon(kind === "audio" ? (off ? "mic-off" : "mic") : (off ? "video-off" : "video"));
  }

  async function toggleScreen() {
    if (mode === "audio") { toast.info("Screen sharing is available in video calls."); return; }
    if (!pc) { toast.info("Screen sharing starts once the call connects."); return; }
    const sender = pc.getSenders().find((s) => s.track && s.track.kind === "video");
    if (!sender) return;
    if (screenTrack) { // stop sharing -> back to camera
      const cam = local.getVideoTracks()[0];
      await sender.replaceTrack(cam);
      screenTrack.stop(); screenTrack = null;
      localV.srcObject = local;
      $("#cc-screen").classList.remove("on");
      return;
    }
    if (!navigator.mediaDevices.getDisplayMedia) { toast.error("Screen sharing isn't supported on this device."); return; }
    try {
      const display = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
      screenTrack = display.getVideoTracks()[0];
      await sender.replaceTrack(screenTrack);
      localV.srcObject = display;
      $("#cc-screen").classList.add("on");
      screenTrack.onended = () => { if (screenTrack) toggleScreen(); };
    } catch (_) { /* user cancelled the picker */ }
  }

  $("#call-btn").onclick = () => start("video");
  const audioBtn = $("#audio-call-btn");
  if (audioBtn) audioBtn.onclick = () => start("audio");
  $("#cc-end").onclick = end;
  $("#cc-mic").onclick = (e) => toggleTrack("audio", e.currentTarget);
  $("#cc-cam").onclick = (e) => toggleTrack("video", e.currentTarget);
  $("#cc-screen").onclick = toggleScreen;
  $("#cc-chat").onclick = () => page.classList.toggle("chat-open");

  return { start, onCallFrame, onSignal, cleanup, end, get active() { return state !== "idle"; } };
})();

/* ---------------- compose ---------------- */
function autoGrow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 140) + "px"; updateSend(); }
function updateSend() {
  sendBtn.disabled = !input.value.trim();
  const online = socket && socket.readyState === WebSocket.OPEN;
  document.body.classList.toggle("chat-offline", !online && everConnected);
}
input.addEventListener("input", () => {
  autoGrow();
  if (Date.now() - lastTypingSent > 2500) { lastTypingSent = Date.now(); send({ type: "typing" }); }
});
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && window.matchMedia("(min-width: 700px)").matches) { e.preventDefault(); $("#chat-form").requestSubmit(); }
});
$("#chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = input.value.trim();
  if (!body) return;
  input.value = ""; autoGrow(); input.focus();
  sendText(body);
});

/* ---------------- emoji picker (no external library) ---------------- */
const EMOJI = {
  "Smileys": "😀 😃 😄 😁 😆 😅 😂 🤣 😊 😇 🙂 😉 😌 😍 🥰 😘 😗 😙 😚 😋 😛 😜 🤪 😝 🤗 🤭 🤫 🤔 😐 😏 😒 🙄 😬 😴 😪 😷 🥳 😎 🤓 🥺 😢 😭 😤 😠 😡 🤯 😳 🥵 🥶 😱 😨 😰 😓 🤝 🙏",
  "Love": "❤️ 🧡 💛 💚 💙 💜 🖤 🤍 🤎 💖 💗 💓 💞 💕 💘 💝 💟 ❣️ 💔 😻 💋 🌹 💐 🥂 🍾 💍",
  "Gestures": "👍 👎 👌 ✌️ 🤞 🤟 🤘 🤙 👋 👏 🙌 👐 🤲 💪 👀 🙈 🙉 🙊 💯 🔥 ✨ ⭐ 🌟 🎉 🎊 🎈 🎁",
  "Food & fun": "☕ 🍵 🍕 🍔 🍟 🌮 🍣 🍜 🍩 🍰 🎂 🍫 🍿 🍦 🍺 🍷 🍹 🎵 🎶 🎬 🎮 📸 ✈️ 🏖️ 🏔️ 🚗 🏍️ ⚽ 🏏",
};
const emojiBtn = $("#emoji-btn"), emojiPanel = $("#emoji-panel");
if (emojiBtn && emojiPanel) {
  const groups = Object.entries(EMOJI);
  const TAB_ICON = { "Smileys": "😀", "Love": "❤️", "Gestures": "👍", "Food & fun": "🍕" };
  emojiPanel.innerHTML = `<div class="eg-tabs">${groups.map(([g], i) => `<button type="button" class="eg-tab ${i ? "" : "on"}" data-jump="${i}" aria-label="${g}">${TAB_ICON[g] || "🙂"}</button>`).join("")}
      <button type="button" class="eg-tab eg-del" data-del aria-label="Delete">⌫</button></div>
    <div class="eg-scroll">${groups.map(([group, list], i) => `<div class="emoji-group" id="eg-${i}"><div class="eg-title">${group}</div>
    <div class="eg-grid">${list.split(" ").map((e) => `<button type="button" class="eg-item" data-emoji="${e}">${e}</button>`).join("")}</div></div>`).join("")}</div>`;
  const touch = window.matchMedia("(pointer: coarse)").matches;
  const setEmojiOpen = (open) => {
    emojiPanel.classList.toggle("hidden", !open);
    document.getElementById("chat-page").classList.toggle("emoji-open", open);
    emojiBtn.innerHTML = open ? `<span aria-hidden="true">⌨️</span>` : `<span aria-hidden="true">&#128578;</span>`;
    emojiBtn.setAttribute("aria-label", open ? "Show keyboard" : "Emoji");
    scroller.scrollTop = scroller.scrollHeight;
  };
  emojiBtn.onclick = (e) => {
    e.stopPropagation();
    const open = emojiPanel.classList.contains("hidden");
    if (open && touch) input.blur();           // swap the phone keyboard for the emoji keyboard
    setEmojiOpen(open);
    if (!open) input.focus();                   // keyboard icon -> back to typing
  };
  input.addEventListener("focus", () => { if (touch) setEmojiOpen(false); });
  emojiPanel.addEventListener("click", (e) => {
    e.stopPropagation();
    const jump = e.target.closest("[data-jump]");
    if (jump) {
      $$(".eg-tab", emojiPanel).forEach((t) => t.classList.toggle("on", t === jump));
      const g = $(`#eg-${jump.dataset.jump}`, emojiPanel);
      $(".eg-scroll", emojiPanel).scrollTo({ top: g.offsetTop - $(".eg-scroll", emojiPanel).offsetTop, behavior: "smooth" });
      return;
    }
    if (e.target.closest("[data-del]")) {
      input.value = Array.from(input.value).slice(0, -1).join(""); // removes a whole emoji, not half of one
      autoGrow();
      return;
    }
    const b = e.target.closest("[data-emoji]");
    if (!b) return;
    // Insert at the cursor, keep the panel open for more.
    const start = input.selectionStart ?? input.value.length, end = input.selectionEnd ?? input.value.length;
    input.value = input.value.slice(0, start) + b.dataset.emoji + input.value.slice(end);
    const pos = start + b.dataset.emoji.length;
    input.setSelectionRange(pos, pos);
    autoGrow();
  });
  scroller.addEventListener("click", () => { if (!emojiPanel.classList.contains("hidden")) setEmojiOpen(false); });
}

/* ---------------- menu ---------------- */
const menu = $("#chat-menu");
$("#chat-menu-btn").onclick = (e) => { e.stopPropagation(); menu.classList.toggle("hidden"); };
document.addEventListener("click", () => menu.classList.add("hidden"));
$("#m-unmatch").onclick = async () => {
  const ok = await confirmDialog({ title: `Unmatch ${partner ? partner.display_name : ""}?`, message: "This removes the match and the whole conversation for both of you. This can't be undone.", confirmText: "Unmatch", danger: true, iconName: "x" });
  if (!ok) return;
  try { const r = await api(`/api/discovery/unmatch/${encodeURIComponent(MATCH_ID)}`, { method: "POST" }); toast.success(r.message); setTimeout(() => (location.href = "/matches"), 600); }
  catch (err) { showError(err); }
};
$("#m-block").onclick = async () => { if (partner && (await blockUser(partner.id, partner.display_name))) setTimeout(() => (location.href = "/matches"), 600); };
$("#m-report").onclick = async () => { if (partner && (await reportUser(partner.id, partner.display_name))) setTimeout(() => (location.href = "/matches"), 600); };

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  send({ type: "read" });
  resync();
  if (!socket || socket.readyState === WebSocket.CLOSED) { clearTimeout(reconnectTimer); reconnectDelay = 1000; connect(); }
});
window.addEventListener("online", () => { if (!socket || socket.readyState === WebSocket.CLOSED) { clearTimeout(reconnectTimer); connect(); } });

/* ---------------- cleanup: no leaked sockets, media or memory ---------------- */
window.addEventListener("pagehide", () => {
  leaving = true;
  clearTimeout(reconnectTimer);
  clearInterval(heartbeat);
  Call.cleanup();
  blobUrls.forEach((e) => URL.revokeObjectURL(e.url));
  blobUrls.clear();
  if (socket) { socket.onclose = null; socket.close(); }
});

loadHistory().then(connect).catch(() => {});
