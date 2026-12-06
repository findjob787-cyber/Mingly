requireAuth();
refreshChrome();

const FIELDS = ["display_name", "bio", "work_title", "work_company", "language", "height_cm"];
const saveBtn = $("#save-btn");
const alertEl = $("#form-alert");
let dirty = false;

function setSlot(slot, url) {
  const el = $(`#slot-${slot}`);
  const u = url && (url.startsWith("blob:") ? url : safeUrl(url));
  if (u) { el.style.backgroundImage = `url('${u}')`; el.style.backgroundPosition = photoFocus(u); el.classList.add("filled"); }
}

async function load() {
  try {
    const me = await api("/api/profile/me");
    FIELDS.forEach((f) => { if (me[f] != null) $(`#${f}`).value = me[f]; });
    updBio();
    $("#preview-link").href = `/u/${me.id}`;
    setSlot(1, me.profile_photo_key); setSlot(2, me.photo_key_2); setSlot(3, me.photo_key_3); setSlot(4, me.photo_key_4); setSlot(5, me.photo_key_5);
    have = { 1: !!me.profile_photo_key, 2: !!me.photo_key_2, 3: !!me.photo_key_3, 4: !!me.photo_key_4, 5: !!me.photo_key_5 };
    paintCount();
  } catch (err) { showError(err); }
}

let have = {};
function paintCount() {
  const n = Object.values(have).filter(Boolean).length;
  const el = $("#photo-count");
  if (el) el.innerHTML = n >= 5 ? `<span style="color:var(--success)">All 5 added &#10003;</span>` : `<strong style="color:var(--coral)">${n}/5 added</strong>`;
}

const updBio = wireWordCounter($("#bio"), $("#bio-count"), 20);
wireBioHelper($("#bio"), () => (dirty = true));
$("#edit-form").addEventListener("input", () => (dirty = true));
const draft = formDraft($("#edit-form"), "edit-profile");

[2, 3, 4, 5].forEach((slot) => {
  $(`#photo-${slot}`).addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    if (f.size > 8 * 1024 * 1024) { toast.error("That photo is larger than 8 MB. Please choose a smaller one."); return; }
    setSlot(slot, URL.createObjectURL(f));
    const fd = new FormData();
    fd.append(`photo_${slot}`, f);
    try {
      const me = await apiUpload("/api/profile/photos", fd);
      // Show the copy saved in the database (not just the local preview).
      setSlot(slot, me[`photo_key_${slot}`] || null);
      have[slot] = !!me[`photo_key_${slot}`]; paintCount();
      toast.success(slot === 5 ? "Your second selfie is on your profile." : "Your new photo is now visible on your profile.", { title: "Photo uploaded" });
    }
    catch (err) { showError(err); }
  });
});

$("#edit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearInline(alertEl);
  const name = $("#display_name").value.trim();
  if (name.length < 2) { showInline(alertEl, "error", "Your name should be at least 2 characters."); return; }
  const bioWords = wordCount($("#bio").value);
  if (bioWords < 20) { showInline(alertEl, "error", `Your bio must be at least 20 words (you have ${bioWords}).`); $("#bio").focus(); return; }

  setLoading(saveBtn, true, "Saving...");
  try {
    const h = $("#height_cm").value;
    await api("/api/profile/me", { method: "PATCH", body: {
      display_name: name, bio: $("#bio").value, work_title: $("#work_title").value, work_company: $("#work_company").value,
      language: $("#language").value || null, height_cm: h ? Number(h) : null,
    } });
    dirty = false;
    toast.success("Your changes are live. People see the updated profile right away.", { title: "Profile updated" });
    draft.clear();
    location.href = "/me";
  } catch (err) { setLoading(saveBtn, false); showError(err, alertEl); }
});

window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
load().then(() => {
  if (draft.restore()) dirty = true;
  // Opened from "complete your profile": jump to that section and highlight it.
  const id = decodeURIComponent(location.hash.slice(1));
  const target = id && document.getElementById(id);
  if (!target) return;
  const box = target.closest(".field") || target;
  setTimeout(() => {
    box.scrollIntoView({ behavior: "smooth", block: "center" });
    box.classList.add("flash-focus");
    if (target.matches("input, textarea, select")) target.focus({ preventScroll: true });
    setTimeout(() => box.classList.remove("flash-focus"), 2200);
  }, 150);
});
