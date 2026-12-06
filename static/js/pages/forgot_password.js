/* Forgot password: email -> 6-digit code by email -> new password -> logged in. */
let email = "";
let phone = "";
let via = "email";
$$("#fp-via [data-via]").forEach((b) => (b.onclick = () => {
  via = b.dataset.via;
  $$("#fp-via [data-via]").forEach((x) => x.classList.toggle("on", x === b));
  $("#fp-email-field").classList.toggle("hidden", via !== "email");
  $("#fp-phone-field").classList.toggle("hidden", via !== "phone");
  clearInline($("#email-alert"));
}));
const target = () => (via === "email" ? { email } : { phone });

function showDev(code) {
  const el = $("#dev-hint");
  if (!code) { el.className = "dev-hint"; el.innerHTML = ""; return; }
  el.className = "alert alert-info";
  el.innerHTML = `${icon("info")}<span>Test mode: your code is <strong style="letter-spacing:3px">${esc(code)}</strong></span>`;
}

async function sendCode(btn, alertEl) {
  setLoading(btn, true, "Sending...");
  try {
    const r = await api("/api/auth/password/forgot", { method: "POST", auth: false, body: target() });
    showDev(r.dev_otp);
    toast.success(r.message, { title: "Check your inbox" });
    startCountdown($("#resend-btn"), r.resend_available_in_seconds || 30, "Resend code");
    return true;
  } catch (err) {
    showError(err, alertEl);
    if (err.status === 404) {  // no account with that email / number
      alertEl.insertAdjacentHTML("beforeend", ' <a href="/signup" style="color:#fff;font-weight:700;margin-left:auto">Create account</a>');
    }
    return false;
  } finally { setLoading(btn, false); }
}

$("#email-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const alertEl = $("#email-alert");
  clearInline(alertEl);
  if (via === "email") {
    email = $("#fp-email").value.trim().toLowerCase();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { showInline(alertEl, "error", "Please enter a valid email address."); return; }
  } else {
    phone = $("#fp-phone").value.trim();
    if (phone.replace(/\D/g, "").length < 10) { showInline(alertEl, "error", "Please enter a valid mobile number."); return; }
  }
  if (!(await sendCode($("#email-btn"), alertEl))) return;
  $("#fp-target").textContent = via === "email" ? email : phone;
  $("#step-email").classList.add("hidden");
  $("#step-reset").classList.remove("hidden");
  $("#st2").classList.add("active"); $("#st1").classList.replace("active", "done");
  $("#fp-otp").focus();
});

$("#resend-btn").onclick = () => sendCode($("#resend-btn"), $("#reset-alert"));

$("#reset-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const alertEl = $("#reset-alert");
  clearInline(alertEl);
  const otp = $("#fp-otp").value.replace(/\D/g, "");
  const pw = $("#fp-new").value;
  if (otp.length !== 6) { showInline(alertEl, "error", "Enter the 6-digit code from the email."); return; }
  const problem = passwordProblem(pw);
  if (problem) { showInline(alertEl, "error", problem); return; }
  if (pw !== $("#fp-confirm").value) { showInline(alertEl, "error", "The two passwords don't match."); return; }
  const btn = $("#reset-btn");
  setLoading(btn, true, "Updating...");
  try {
    const r = await api("/api/auth/password/reset", { method: "POST", auth: false, body: { ...target(), otp, new_password: pw } });
    markLoggedIn();
    try { if (email) localStorage.setItem("mg_login_email", email); localStorage.setItem("mg_login_mode", "password"); } catch (_) {}
    toast.success(r.message, { title: "Password updated" });
    location.href = r.next || (r.profile_complete ? "/home" : "/profile/setup");
  } catch (err) { setLoading(btn, false); showError(err, alertEl); }
});

wirePasswordToggles();
wirePasswordRules($("#fp-new"), $("#fp-rules"));
const pre = new URLSearchParams(location.search).get("email") || localStorage.getItem("mg_login_email");
if (pre) $("#fp-email").value = pre;
