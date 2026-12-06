if (getToken()) window.location.replace("/home");

/* Two ways in: email + password, or a one-time code. */
let mode = "password";
try { mode = localStorage.getItem("mg_login_mode") || "password"; } catch (_) {}
function setMode(m) {
  mode = m;
  try { localStorage.setItem("mg_login_mode", m); } catch (_) {}
  $$("#login-tabs [data-mode]").forEach((b) => b.classList.toggle("on", b.dataset.mode === m));
  $("#pw-form").classList.toggle("hidden", m !== "password");
  $("#login-form").classList.toggle("hidden", m !== "otp");
  $("#login-sub").textContent = m === "password"
    ? "Log in with your email and password."
    : "Enter your mobile number and we'll email you a one-time login code.";
}
$$("#login-tabs [data-mode]").forEach((b) => (b.onclick = () => setMode(b.dataset.mode)));
setMode(mode);
wirePasswordToggles();

$("#login-email").value = localStorage.getItem("mg_login_email") || "";
$("#pw-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const alert = $("#pw-alert"), submit = $("#pw-submit");
  clearInline(alert);
  const email = $("#login-email").value.trim().toLowerCase();
  const password = $("#login-password").value;
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { showInline(alert, "error", "Please enter a valid email address."); return; }
  if (!password) { showInline(alert, "error", "Please enter your password."); return; }
  setLoading(submit, true, "Logging in...");
  try {
    const r = await api("/api/auth/login/password", { method: "POST", auth: false, body: { email, password } });
    try { localStorage.setItem("mg_login_email", email); } catch (_) {}
    markLoggedIn();
    toast.success("Good to see you again.", { title: "Welcome back" });
    location.href = r.next || (r.profile_complete ? "/home" : "/profile/setup");
  } catch (err) {
    setLoading(submit, false);
    showError(err, alert);
    $("#login-password").select();
  }
});

const btn = $("#submit-btn");
const alertEl = $("#form-alert");
const phoneInput = $("#phone");
phoneInput.value = sessionStorage.getItem("mg_login_phone") || "";

$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearInline(alertEl);
  const phone = phoneInput.value.trim();
  if (phone.replace(/\D/g, "").length < 10) {
    showInline(alertEl, "error", "Please enter a valid mobile number.");
    return;
  }
  setLoading(btn, true, "Sending code...");
  try {
    const r = await api("/api/auth/login/otp/request", { method: "POST", auth: false, body: { phone } });
    sessionStorage.setItem("mg_login_phone", phone);
    if (r.dev_otp) sessionStorage.setItem("mg_dev_otp", r.dev_otp);
    if (r.sent_to) sessionStorage.setItem("mg_login_sent_to", r.sent_to);
    else sessionStorage.removeItem("mg_login_sent_to");
    toast.success(r.sent_to ? `Login code sent to ${r.sent_to}` : "Login code sent.");
    setTimeout(() => (window.location.href = "/login/verify"), 500);
  } catch (err) {
    setLoading(btn, false);
    if (err.status === 404) {
      showInline(alertEl, "error", err.message);
      alertEl.insertAdjacentHTML("beforeend", ' <a href="/signup" style="color:#fff;font-weight:700;margin-left:auto">Sign up</a>');
    } else showError(err, alertEl);
  }
});
