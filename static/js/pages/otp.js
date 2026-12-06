/* One script for all three OTP screens; data-flow picks the endpoints. */
const FLOW = document.currentScript.dataset.flow;
const email = sessionStorage.getItem("mg_signup_email");
const phone = sessionStorage.getItem("mg_login_phone");
const loginSentTo = sessionStorage.getItem("mg_login_sent_to");

const FLOWS = {
  "signup-email": {
    guard: () => email, back: "/signup", target: email, label: "Verify email",
    verify: (otp) => api("/api/auth/signup/verify-email", { method: "POST", auth: false, body: { email, otp } }),
    resend: () => api("/api/auth/signup/resend-email-otp", { method: "POST", auth: false, body: { email } }),
    done: (r) => {
      if (r.dev_otp) sessionStorage.setItem("mg_dev_otp", r.dev_otp);
      toast.success("Email verified! Now check your phone for a code.");
      setTimeout(() => (location.href = "/signup/verify-phone"), 700);
    },
  },
  "signup-phone": {
    guard: () => email, back: "/signup", target: null, label: "Create my account",
    verify: (otp) => api("/api/auth/signup/verify-phone", { method: "POST", auth: false, body: { email, otp } }),
    resend: () => api("/api/auth/signup/resend-phone-otp", { method: "POST", auth: false, body: { email } }),
    done: (r) => {
      markLoggedIn();
      sessionStorage.removeItem("mg_signup_email");
      toast.success("Account created! Let's build your profile.");
      setTimeout(() => (location.href = "/profile/setup"), 700);
    },
  },
  login: {
    guard: () => phone, back: "/login", target: loginSentTo || phone, label: "Log in",
    verify: (otp) => api("/api/auth/login/otp/verify", { method: "POST", auth: false, body: { phone, otp } }),
    resend: () => api("/api/auth/login/otp/request", { method: "POST", auth: false, body: { phone } }),
    done: (r) => {
      markLoggedIn();
      toast.success("Welcome back!");
      setTimeout(() => (location.href = r.next || (r.profile_complete ? "/home" : "/profile/setup")), 500);
    },
  },
};

const flow = FLOWS[FLOW];
if (!flow.guard()) window.location.replace(flow.back);

const verifyBtn = $("#verify-btn");
const resendBtn = $("#resend-btn");
const alertEl = $("#form-alert");
verifyBtn.textContent = flow.label;
if (flow.target && $("#target")) $("#target").textContent = flow.target;

function showDevOtp() {
  const dev = sessionStorage.getItem("mg_dev_otp");
  if (dev) {
    const el = $("#dev-hint");
    el.className = "alert alert-info";
    const what = FLOW === "signup-phone" ? "Your phone verification code" : "Your verification code";
    el.innerHTML = `${icon("info")}<span>${what}: <strong style="letter-spacing:3px;font-size:16px">${esc(dev)}</strong></span>`;
  }
  sessionStorage.removeItem("mg_dev_otp");
}
showDevOtp();

let submitting = false;
const otp = wireOtpBoxes("otp-inputs", () => submit());

async function submit() {
  if (submitting) return;
  clearInline(alertEl);
  const code = otp.value();
  if (code.length !== 6) { showInline(alertEl, "error", "Please enter all 6 digits."); return; }
  submitting = true;
  setLoading(verifyBtn, true, "Verifying...");
  try {
    flow.done(await flow.verify(code));
  } catch (err) {
    submitting = false;
    setLoading(verifyBtn, false);
    showError(err, alertEl);
    if (err.code === "INVALID_OTP" || err.code === "OTP_ATTEMPTS_EXCEEDED") otp.clear();
  }
}
$("#otp-form").addEventListener("submit", (e) => { e.preventDefault(); submit(); });

resendBtn.onclick = async () => {
  clearInline(alertEl);
  try {
    const r = await flow.resend();
    if (r.dev_otp) { sessionStorage.setItem("mg_dev_otp", r.dev_otp); showDevOtp(); }
    if (r.sent_to && FLOW === "login") {
      sessionStorage.setItem("mg_login_sent_to", r.sent_to);
      if ($("#target")) $("#target").textContent = r.sent_to;
    }
    toast.success("A new code is on its way.");
    startCountdown(resendBtn, r.resend_available_in_seconds || 30, "Resend code");
  } catch (err) { showError(err, alertEl); }
};
startCountdown(resendBtn, 30, "Resend code");
