requireAuth();

const dob = $("#dob");
const ageMin = $("#age-min");
const ageMax = $("#age-max");
const btn = $("#submit-btn");
const alertEl = $("#form-alert");
const files = {};

// 18+ only: the calendar can't go past 18 years ago (the API enforces it too).
const t = new Date();
dob.max = new Date(t.getFullYear() - 18, t.getMonth(), t.getDate()).toISOString().slice(0, 10);
dob.min = new Date(t.getFullYear() - 100, 0, 1).toISOString().slice(0, 10);

function updateAges(e) {
  if (+ageMin.value > +ageMax.value) {
    if (e && e.target === ageMin) ageMax.value = ageMin.value; else ageMin.value = ageMax.value;
  }
  $("#age-label").textContent = `${ageMin.value} – ${ageMax.value}${+ageMax.value >= 80 ? "+" : ""}`; paintRanges();
}
ageMin.addEventListener("input", updateAges);
ageMax.addEventListener("input", updateAges);


const saved = {};  // slots already uploaded earlier (coming back to this screen)
[2, 3, 4, 5].forEach((slot) => {
  $(`#photo-${slot}`).addEventListener("change", (e) => {
    const f = e.target.files[0];
    if (!f) return;
    if (f.size > 8 * 1024 * 1024) { toast.error("That photo is larger than 8 MB. Please pick a smaller one."); return; }
    files[slot] = f;
    const el = $(`#slot-${slot}`);
    el.style.backgroundImage = `url('${URL.createObjectURL(f)}')`;
    el.classList.add("filled");
  });
});

// Prefill when coming back to this screen.
const draft = formDraft($("#setup-form"), "profile-setup");
api("/api/profile/me").then((p) => {
  [2, 3, 4, 5].forEach((slot) => {
    const u = p[`photo_key_${slot}`] && safeUrl(p[`photo_key_${slot}`]);
    if (u) { saved[slot] = true; const el = $(`#slot-${slot}`); el.style.backgroundImage = `url('${u}')`; el.classList.add("filled"); }
  });
  if (p.date_of_birth) dob.value = p.date_of_birth;
  if (p.gender) $("#gender").value = p.gender;
  if (p.language) $("#language").value = p.language;
  if (p.height_cm) $("#height").value = p.height_cm;
  ageMin.value = p.preferred_min_age; ageMax.value = Math.min(80, p.preferred_max_age); updateAges();
}).catch(() => {}).finally(() => draft.restore());

$("#setup-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearInline(alertEl);
  if (!dob.value) { showInline(alertEl, "error", "Please add your birthday."); return; }
  if (!$("#gender").value) { showInline(alertEl, "error", "Please tell us your gender."); return; }
  const missingPhotos = [2, 3, 4].filter((n) => !files[n] && !saved[n]).length;
  if (missingPhotos) { showInline(alertEl, "error", `Please add all 3 photos (${3 - missingPhotos}/3 added).`); return; }
  if (!files[5] && !saved[5]) { showInline(alertEl, "error", "Please take your second selfie (tap \"Selfie 2\")."); return; }

  setLoading(btn, true, "Saving...");
  try {
    await api("/api/profile/me", {
      method: "PUT",
      body: {
        date_of_birth: dob.value,
        gender: $("#gender").value,
        language: $("#language").value || null,
        height_cm: $("#height").value ? Number($("#height").value) : null,
        preferred_min_age: Number(ageMin.value),
        preferred_max_age: +ageMax.value >= 80 ? 100 : Number(ageMax.value),
      },
    });
    if (files[2] || files[3] || files[4] || files[5]) {
      const fd = new FormData();
      [2, 3, 4, 5].forEach((n) => { if (files[n]) fd.append(`photo_${n}`, files[n]); });
      try { await apiUpload("/api/profile/photos", fd); }
      catch (err) { setLoading(btn, false); showError(err, alertEl); return; }  // photos are required: stay here
    }
    toast.success("Next: a few quick questions so we can find better matches for you.", { title: "Details saved" });
    draft.clear();
    location.href = "/profile/onboarding/0";
  } catch (err) {
    setLoading(btn, false);
    showError(err, alertEl);
  }
});
