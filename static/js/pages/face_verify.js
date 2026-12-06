requireAuth();

const startBtn = $("#start-camera-btn");
const alertEl = $("#form-alert");
const wrap = $("#camera-wrap");
const video = $("#camera-video");
const countEl = $("#camera-countdown");
const canvas = $("#camera-canvas");
let stream = null;

function stopCamera() {
  if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
}

startBtn.onclick = async () => {
  clearInline(alertEl);
  if (!$("#consent").checked) { showInline(alertEl, "error", "Please tick the consent box to continue."); return; }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    showInline(alertEl, "error", "Your browser doesn't support the camera. Please use the latest Chrome, Safari or Edge.");
    return;
  }
  setLoading(startBtn, true, "Opening camera...");
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user", width: { ideal: 720 } }, audio: false });
  } catch (_) {
    setLoading(startBtn, false);
    showInline(alertEl, "error", "We couldn't access your camera. Please allow camera permission in your browser settings and try again.");
    return;
  }
  video.srcObject = stream;
  $("#intro").classList.add("hidden");
  wrap.classList.remove("hidden");
  startBtn.classList.add("hidden");
  video.onloadedmetadata = () => { video.play(); startChecking(); };
};

/* ---------- Live OpenCV checks: 5 points turn green, then a 5 s hold ---------- */
const HOLD_MS = 5000;        // all green for 5 seconds -> snap
const CHECK_EVERY_MS = 700;  // a small frame to the server this often
const GIVE_UP_MS = 120000;
const CHECK_ORDER = [
  ["one_face", "One clear face"],
  ["human", "Real human face (eyes visible)"],
  ["framed", "Face centred and close"],
  ["light", "Good lighting"],
  ["sharp", "Sharp, not blurry"],
];
let checkTimer = null, tickTimer = null, inFlight = false, greenSince = null, startedAt = 0, capturing = false;

function renderChecks(list) {
  const byKey = Object.fromEntries((list || []).map((c) => [c.key, c]));
  $("#fv-checks").innerHTML = CHECK_ORDER.map(([key, label]) => {
    const ok = byKey[key] && byKey[key].ok;
    return `<li class="${ok ? "ok" : ""}"><span class="dot">${icon(ok ? "check" : "x")}</span>${label}</li>`;
  }).join("");
}

function frameBlob(maxW, quality) {
  const vw = video.videoWidth, vh = video.videoHeight;
  const scale = Math.min(1, maxW / vw);
  const c = document.createElement("canvas");
  c.width = Math.round(vw * scale); c.height = Math.round(vh * scale);
  c.getContext("2d").drawImage(video, 0, 0, c.width, c.height);
  return new Promise((res) => c.toBlob(res, "image/jpeg", quality));
}

async function checkOnce() {
  if (!stream || inFlight || capturing || !video.videoWidth) return;
  inFlight = true;
  try {
    const blob = await frameBlob(420, 0.75);
    if (!blob) return;
    const fd = new FormData();
    fd.append("frame", blob, "frame.jpg");
    const r = await api("/api/face-verification/check", { method: "POST", form: fd });
    renderChecks(r.checks);
    wrap.classList.toggle("all-green", r.passed);
    if (r.passed) { if (!greenSince) greenSince = Date.now(); }
    else { greenSince = null; $("#fv-status").textContent = r.message; }
  } catch (_) {
    $("#fv-status").textContent = "Checking your camera...";
  } finally { inFlight = false; }
}

function startChecking() {
  $("#fv-live").classList.remove("hidden");
  renderChecks([]);
  $("#fv-status").textContent = "Look at the camera, inside the circle.";
  startedAt = Date.now();
  checkTimer = setInterval(checkOnce, CHECK_EVERY_MS);
  checkOnce();
  tickTimer = setInterval(() => {
    if (capturing) return;
    if (Date.now() - startedAt > GIVE_UP_MS && !greenSince) {
      stopChecking();
      stopCamera();
      retry("We couldn't get a clear selfie. Find good light, face the camera and try again.");
      return;
    }
    if (!greenSince) { countEl.textContent = ""; return; }
    const left = HOLD_MS - (Date.now() - greenSince);
    if (left <= 0) { countEl.textContent = ""; capture(); return; }
    countEl.textContent = Math.ceil(left / 1000);
    $("#fv-status").textContent = `All 5 checks passed - hold still for ${Math.ceil(left / 1000)}s`;
  }, 200);
}

function stopChecking() {
  clearInterval(checkTimer); clearInterval(tickTimer);
  checkTimer = tickTimer = null;
  greenSince = null;
  wrap.classList.remove("all-green");
}

function capture() {
  if (capturing) return;
  capturing = true;
  stopChecking();
  $("#fv-status").textContent = "Checking your selfie...";
  const size = Math.min(video.videoWidth, video.videoHeight);
  canvas.width = size; canvas.height = size;
  const ctx = canvas.getContext("2d");
  ctx.translate(size, 0); ctx.scale(-1, 1); // mirror like the preview
  ctx.drawImage(video, (video.videoWidth - size) / 2, (video.videoHeight - size) / 2, size, size, 0, 0, size, size);
  stopCamera();
  canvas.toBlob((blob) => (blob ? submit(blob) : retry("We couldn't capture the photo. Please try again.")), "image/jpeg", 0.9);
}

function retry(msg) {
  capturing = false;
  stopChecking();
  $("#fv-live").classList.add("hidden");
  wrap.classList.add("hidden");
  $("#intro").classList.remove("hidden");
  startBtn.classList.remove("hidden");
  setLoading(startBtn, false);
  showInline(alertEl, "error", msg);
}

async function submit(blob) {
  startBtn.classList.remove("hidden");
  setLoading(startBtn, true, "Verifying...");
  const fd = new FormData();
  fd.append("consent_given", "true");
  fd.append("selfie", blob, "selfie.jpg");
  try {
    const r = await api("/api/face-verification/submit", { method: "POST", form: fd });
    if (r.status === "VERIFIED") toast.success("Your selfie is now your profile photo.", { title: "You're verified" });
    else if (r.status === "MANUAL_REVIEW") toast.success("It's now your profile photo. Your badge appears once it's reviewed.", { title: "Selfie saved" });
    else { retry("We couldn't verify this selfie. Please try again in better light."); return; }
    // Straight to your profile, where the saved photo is shown.
    setTimeout(() => (location.href = "/me"), 700);
  } catch (err) {
    retry(err.message || GENERIC_ERROR);
  }
}

$("#skip-btn").onclick = () => { stopChecking(); stopCamera(); location.href = "/home"; };
window.addEventListener("beforeunload", () => { stopChecking(); stopCamera(); });
