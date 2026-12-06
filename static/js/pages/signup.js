if (getToken()) location.replace("/home");
const form = $("#signup-form");
const draft = formDraft(form, "signup");
draft.restore();
wirePasswordToggles();
wirePasswordRules($("#password"), $("#pw-rules"));
const btn = $("#submit-btn");
const alertEl = $("#form-alert");

function fieldError(id, msg) {
  const input = $(`#${id}`);
  const field = input.closest(".field");
  field.classList.toggle("has-error", !!msg);
  let el = field.querySelector(".field-error");
  if (!el && msg) { el = document.createElement("div"); el.className = "field-error"; field.appendChild(el); }
  if (el) el.textContent = msg || "";
  return !msg;
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  clearInline(alertEl);
  const name = $("#name").value.trim();
  const email = $("#email").value.trim();
  const phone = $("#phone").value.trim();
  const password = $("#password").value;
  const valid = [
    fieldError("name", name.length < 2 ? "Please enter your name." : ""),
    fieldError("email", /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email) ? "" : "Please enter a valid email address."),
    fieldError("phone", phone.replace(/\D/g, "").length >= 10 ? "" : "Please enter a valid mobile number."),
    fieldError("password", passwordProblem(password) || ""),
  ].every(Boolean);
  if (!valid) return;

  setLoading(btn, true, "Sending code...");
  try {
    const r = await api("/api/auth/signup/start", { method: "POST", auth: false, body: { name, email, phone, password } });
    sessionStorage.setItem("mg_signup_email", email);
    if (r.dev_otp) sessionStorage.setItem("mg_dev_otp", r.dev_otp);
    toast.success(`We sent a 6-digit code to ${email}`);
    draft.clear();
    setTimeout(() => (window.location.href = "/signup/verify-email"), 600);
  } catch (err) {
    setLoading(btn, false);
    showError(err, alertEl);
  }
});
