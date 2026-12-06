requireAuth();
refreshChrome();

const ageMin = $("#age-min"), ageMax = $("#age-max"), dist = $("#distance");
let saveTimer = null;

function labels() {
  $("#age-label").textContent = `${ageMin.value} – ${ageMax.value}${+ageMax.value >= 80 ? "+" : ""}`;
  $("#dist-label").textContent = +dist.value >= 500 ? "Anywhere" : `${dist.value} km`;
}

async function save(patch, message, title = "Preferences updated") {
  try {
    await api("/api/profile/settings", { method: "PUT", body: patch });
    toast.success(message || "Your preferences are saved and apply right away.", { title });
  } catch (err) { showError(err); }
}
function debouncedSave(patchFn, messageFn, title) {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => save(patchFn(), messageFn && messageFn(), title), 700);
}

api("/api/profile/me").then((me) => {
  ageMin.value = me.preferred_min_age; ageMax.value = Math.min(80, me.preferred_max_age);
  dist.value = Math.min(500, me.max_distance_km);
  ["is_paused", "show_distance", "share_contact", "notify_email", "notify_sms"].forEach((k) => ($(`#${k}`).checked = !!me[k]));
  $$("#interested-in .chip").forEach((c) => c.classList.toggle("chip-selected", c.dataset.v === me.interested_in));
  labels();
  paintRanges();
}).catch(showError);

[ageMin, ageMax].forEach((el) => el.addEventListener("input", (e) => {
  if (+ageMin.value > +ageMax.value) { if (e.target === ageMin) ageMax.value = ageMin.value; else ageMin.value = ageMax.value; }
  labels();
  debouncedSave(() => ({ preferred_min_age: +ageMin.value, preferred_max_age: +ageMax.value >= 80 ? 100 : +ageMax.value }),
    () => `Discover now shows people aged ${ageMin.value} to ${+ageMax.value >= 80 ? "80+" : ageMax.value}.`, "Age range updated");
}));
dist.addEventListener("input", () => { labels(); debouncedSave(() => ({ max_distance_km: +dist.value >= 500 ? 10000 : +dist.value }),
  () => (+dist.value >= 500 ? "Discover now shows people from anywhere." : `Discover now shows people within ${dist.value} km first.`), "Distance updated"); });

$$("#interested-in .chip").forEach((c) => (c.onclick = () => {
  $$("#interested-in .chip").forEach((x) => x.classList.remove("chip-selected"));
  c.classList.add("chip-selected");
  save({ interested_in: c.dataset.v }, `Discover now shows ${c.textContent.trim().toLowerCase()}.`, "Preference updated");
}));

const TOGGLE_MSG = {
  is_paused: [ "Profile paused. You're hidden from Discover.", "Welcome back! Your profile is visible again." ],
  show_distance: ["Distance is now visible.", "Distance is now hidden."],
  share_contact: ["Your phone and email are now visible to your connections only.", "Your phone and email are private again."],
  notify_email: ["Email alerts turned on.", "Email alerts turned off."],
  notify_sms: ["SMS alerts turned on.", "SMS alerts turned off."],
};
Object.keys(TOGGLE_MSG).forEach((k) => $(`#${k}`).addEventListener("change", (e) => {
  const on = e.target.checked;
  const [onMsg, offMsg] = TOGGLE_MSG[k];
  save({ [k]: on }, k === "is_paused" ? (on ? onMsg : offMsg) : on ? onMsg : offMsg);
}));

$("#logout-btn").onclick = async () => {
  if (await confirmDialog({ title: "Log out?", message: "You can log back in anytime with your phone number.", confirmText: "Log out", iconName: "logout" })) {
    toast.success("You've been logged out."); setTimeout(logout, 400);
  }
};
$("#delete-btn").onclick = async () => {
  const ok = await confirmDialog({
    title: "Delete your account?",
    message: "This permanently deletes your profile, photos, matches and messages. This cannot be undone.",
    confirmText: "Delete permanently", danger: true, iconName: "trash",
  });
  if (!ok) return;
  try {
    const r = await api("/api/profile/me", { method: "DELETE" });
    clearTokens();
    toast.success(r.message);
    setTimeout(() => (location.href = "/"), 1200);
  } catch (err) { showError(err); }
};


/* ---------------- Password: set or change, confirmed with an email code ---------------- */
let hasPassword = false;
api("/api/profile/me").then((me) => {
  hasPassword = !!me.has_password;
  $("#pw-change-label").textContent = hasPassword ? "Change password" : "Set a password";
  $("#pw-state").textContent = hasPassword
    ? "Changing it signs you out on your other devices."
    : "You don't have a password yet. Set one to log in with your email and password.";
}).catch(() => {});

$("#pw-change-btn").onclick = () => {
  // Pick where the confirmation code goes: email or phone (SMS).
  const pick = openModal(`
    <button class="icon-btn modal-close" aria-label="Close" data-close>${icon("x")}</button>
    <div class="dialog-icon">${icon("lock")}</div>
    <h2 class="text-center" style="margin:4px 0">${hasPassword ? "Change password" : "Set a password"}</h2>
    <p class="subtitle text-center">Where should we send your 6-digit code?</p>
    <div class="btn-stack">
      <button class="btn btn-primary" data-via="email">${icon("mail")}Send to my email</button>
      <button class="btn btn-ghost" data-via="phone">${icon("phone")}Send to my phone (SMS)</button>
    </div>`);
  $$("[data-via]", pick).forEach((b) => (b.onclick = () => sendChangeCode(b.dataset.via, b)));
};

async function sendChangeCode(via, btn) {
  setLoading(btn, true, "Sending code...");
  let sent;
  try { sent = await api("/api/auth/password/change/request", { method: "POST", body: { via } }); }
  catch (err) { setLoading(btn, false); showError(err); return; }
  setLoading(btn, false);
  const card = openModal(`
    <button class="icon-btn modal-close" aria-label="Close" data-close>${icon("x")}</button>
    <div class="dialog-icon">${icon("lock")}</div>
    <h2 class="text-center" style="margin:4px 0">${hasPassword ? "Change password" : "Set a password"}</h2>
    <p class="subtitle text-center">${esc(sent.message)}</p>
    ${sent.dev_otp ? `<div class="alert alert-info">${icon("info")}<span>Test mode: your code is <strong>${esc(sent.dev_otp)}</strong></span></div>` : ""}
    <form id="pwc-form" novalidate>
      <div class="field"><label for="pwc-otp">6-digit code</label>
        <input type="text" id="pwc-otp" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="123456" /></div>
      <div class="field"><label for="pwc-new">New password</label>
        <div class="pw-wrap"><input type="password" id="pwc-new" autocomplete="new-password" placeholder="At least 8 characters" />
        <button type="button" class="pw-toggle" data-toggle="pwc-new" aria-label="Show password">Show</button></div>
        <div class="pw-rules" id="pwc-rules"></div></div>
      <div class="field"><label for="pwc-confirm">Confirm new password</label>
        <input type="password" id="pwc-confirm" autocomplete="new-password" placeholder="Type it again" /></div>
      <div class="alert" id="pwc-alert"></div>
      <button class="btn btn-primary" id="pwc-save" type="submit">${hasPassword ? "Update password" : "Save password"}</button>
    </form>`);
  wirePasswordToggles(card);
  wirePasswordRules($("#pwc-new", card), $("#pwc-rules", card));
  $("#pwc-otp", card).focus();
  $("#pwc-form", card).addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = $("#pwc-alert", card);
    clearInline(alertEl);
    const otp = $("#pwc-otp", card).value.replace(/\D/g, "");
    const pw = $("#pwc-new", card).value;
    if (otp.length !== 6) { showInline(alertEl, "error", "Enter the 6-digit code from the email."); return; }
    const problem = passwordProblem(pw);
    if (problem) { showInline(alertEl, "error", problem); return; }
    if (pw !== $("#pwc-confirm", card).value) { showInline(alertEl, "error", "The two passwords don't match."); return; }
    const save = $("#pwc-save", card);
    setLoading(save, true, "Saving...");
    try {
      const r = await api("/api/auth/password/change", { method: "POST", body: { otp, new_password: pw } });
      closeModal();
      toast.success(r.message, { title: hasPassword ? "Password changed" : "Password set" });
      hasPassword = true;
      $("#pw-change-label").textContent = "Change password";
      $("#pw-state").textContent = "Changing it signs you out on your other devices.";
    } catch (err) { setLoading(save, false); showError(err, alertEl); }
  });
}
