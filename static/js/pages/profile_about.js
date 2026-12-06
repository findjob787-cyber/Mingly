/* Last onboarding step before the selfie: the bio. Written by the user, or
   by AI from the profile they've just filled in (only when they ask). */
requireAuth();

const bio = $("#bio");
const alertEl = $("#form-alert");
const saveBtn = $("#save-btn");
const NEXT = "/profile/face";
wireWordCounter(bio, $("#bio-count"), 20);

const draft = formDraft(document.querySelector(".page"), "profile-about");
api("/api/profile/me").then((p) => {
  if (p.bio) { bio.value = p.bio; bio.dispatchEvent(new Event("input", { bubbles: true })); }
}).catch(() => {}).finally(() => draft.restore());

$("#ai-write").onclick = () => openBioWriter({
  onSaved: () => setTimeout(() => (location.href = NEXT), 700),
});

saveBtn.onclick = async () => {
  clearInline(alertEl);
  const text = bio.value.trim();
  const words = wordCount(text);
  if (words < 20) {
    showInline(alertEl, "error", `Your bio needs at least 20 words (you have ${words}). Or tap "Write it for me with AI".`);
    bio.focus();
    return;
  }
  setLoading(saveBtn, true, "Saving...");
  try {
    await api("/api/profile/me", { method: "PATCH", body: { bio: text } });
    draft.clear();
    toast.success("Last step: a quick selfie to get verified.", { title: "Bio saved" });
    location.href = NEXT;
  } catch (err) { setLoading(saveBtn, false); showError(err, alertEl); }
};

$("#skip-btn").onclick = () => {
  toast.info("You can add a bio anytime from your profile.", { title: "Skipped for now" });
  location.href = NEXT;
};
