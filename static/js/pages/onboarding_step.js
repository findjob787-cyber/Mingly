requireAuth();

const screenEl = document.getElementById("onboarding-step-screen");
const STEP = Number(screenEl.dataset.step);
const MAX_CUSTOM = 5;

// Short questions are grouped so onboarding is 6 quick screens, not 12.
// Each page = several sections; keys match STEP_FIELDS in matching/schemas.py.
const PAGES = [
  { key: "match_basics", title: "Let's find your people", sections: [
    { key: "interested_in", title: "Who are you interested in?", type: "single", optionsKey: "interested_in" },
    { key: "relationship_intention", title: "What are you looking for?", type: "single", optionsKey: "relationship_intentions", other: "Tell us in your own words" },
  ] },
  { key: "lifestyle", title: "Your lifestyle", sections: [
    { key: "lifestyle_routine", title: "How often do you exercise?", type: "single", optionsKey: "exercise_frequencies" },
    { key: "drinking", title: "Drinking", type: "single", optionsKey: "drinking_habits", group: "lifestyle_substance" },
    { key: "smoking", title: "Smoking", type: "single", optionsKey: "smoking_habits", group: "lifestyle_substance" },
  ] },
  { key: "communication", title: "How you connect", sections: [
    { key: "communication_style", title: "How do you prefer to communicate?", type: "multi", optionsKey: "communication_styles" },
    { key: "conflict_style", title: "When there's a disagreement, what helps you?", type: "single", optionsKey: "conflict_styles" },
  ] },
  { key: "values_interests", title: "What makes you, you", sections: [
    { key: "values_qualities", title: "What do you value in a partner?", type: "multi", optionsKey: "value_qualities", cap: 5 },
    { key: "interests", title: "Your interests", type: "multi", optionsKey: "interests", cap: 5, customOther: true },
  ] },
  { key: "background", title: "A bit about your life", sections: [
    { key: "education", title: "Education", type: "single", optionsKey: "education_levels", other: "e.g. CA Inter, B.Pharm, Hotel management" },
    { key: "work", title: "Work", type: "work" },
    { key: "long_term_goal", title: "Your long-term goals", type: "text", optional: true },
  ] },
  { key: "preview", title: "Review your answers", sections: [] },
];
const TOTAL = PAGES.length;

if (!Number.isInteger(STEP) || STEP < 0 || STEP >= TOTAL) {
  window.location.href = "/profile/onboarding/0";
  throw new Error("invalid onboarding step — redirecting");
}

let options = null;
let wizardState = null;
const answers = {}; // section key -> in-progress value
const notes = {};   // section key -> "Other" free text
let customInterests = [];

function setProgress() {
  document.getElementById("step-progress-label").textContent = `Step ${STEP + 1} of ${TOTAL}`;
  document.getElementById("onboarding-progress-fill").style.width = `${Math.round(((STEP + 1) / TOTAL) * 100)}%`;
}

function goToStep(index) {
  window.location.href = index < 0 ? "/profile/setup" : `/profile/onboarding/${index}`;
}

function initialValue(key) {
  const p = wizardState.profile;
  return {
    interested_in: wizardState.interested_in,
    relationship_intention: p.relationship_intention,
    lifestyle_routine: p.exercise_frequency,
    drinking: p.drinking,
    smoking: p.smoking,
    communication_style: [...p.communication_styles],
    conflict_style: p.conflict_style,
    values_qualities: [...p.value_qualities],
    interests: [...p.interests],
    education: wizardState.education_level,
    work: { work_title: wizardState.work_title || "", work_company: wizardState.work_company || "" },
    long_term_goal: p.long_term_goal_note || "",
  }[key];
}

const chip = (code, label, selected) =>
  `<button type="button" class="chip${selected ? " chip-selected" : ""}" data-code="${esc(code)}">${esc(label)}</button>`;

function otherBox(sec) {
  const show = answers[sec.key] === "OTHER";
  return `<div class="other-box ${show ? "" : "hidden"}" id="other-${sec.key}">
    <input type="text" maxlength="100" data-note="${sec.key}" placeholder="${esc(sec.other)}" value="${esc(notes[sec.key] || "")}" />
  </div>`;
}

function customInterestRows() {
  const rows = customInterests.map((v, i) => `<div class="other-row">
      <input type="text" maxlength="40" data-custom="${i}" value="${esc(v)}" placeholder="Your interest ${i + 1}, e.g. Salsa" />
      <button type="button" class="icon-btn" data-remove="${i}" aria-label="Remove">${icon("x")}</button></div>`).join("");
  const addBtn = customInterests.length < MAX_CUSTOM
    ? `<button type="button" class="btn btn-ghost btn-sm btn-auto" id="add-custom">${icon("plus")}Add another (${customInterests.length}/${MAX_CUSTOM})</button>` : `<span class="faint">That's the max of ${MAX_CUSTOM}.</span>`;
  return rows + addBtn;
}

function renderSection(sec) {
  let body = "";
  if (sec.type === "single" || sec.type === "multi") {
    const v = answers[sec.key];
    const sel = (code) => (sec.type === "multi" ? v.includes(code) : v === code);
    body = `<div class="chip-group" data-group="${sec.key}">${options[sec.optionsKey].map((o) => chip(o.code, o.label, sel(o.code))).join("")}
      ${sec.customOther ? chip("__OTHER__", "+ Other", customInterests.length > 0) : ""}</div>`;
    if (sec.other) body += otherBox(sec);
    if (sec.customOther) body += `<div class="other-box ${customInterests.length ? "" : "hidden"}" id="custom-box">${customInterestRows()}</div>`;
  } else if (sec.type === "work") {
    const v = answers.work;
    body = `<div class="grid-2">
      <input type="text" id="work-title" maxlength="100" value="${esc(v.work_title)}" placeholder="Job title, e.g. Software Engineer" />
      <input type="text" id="work-company" maxlength="100" value="${esc(v.work_company)}" placeholder="Company, e.g. Acme Inc." /></div>`;
  } else if (sec.type === "text") {
    body = `<textarea id="text-${sec.key}" rows="3" maxlength="300" placeholder="e.g. settle down in the next couple of years...">${esc(answers[sec.key])}</textarea>`;
  }
  const hint = sec.cap ? `<p class="faint hint">Pick up to ${sec.cap}${sec.customOther ? `, plus up to ${MAX_CUSTOM} of your own` : ""}.</p>` : sec.optional ? `<p class="faint hint">Optional</p>` : "";
  return `<section class="ob-section"><h3>${esc(sec.title)}</h3>${hint}${body}</section>`;
}

function wireCustomBox() {
  const box = $("#custom-box");
  if (!box) return;
  box.innerHTML = customInterestRows();
  $$("[data-custom]", box).forEach((inp) => inp.addEventListener("input", () => { customInterests[+inp.dataset.custom] = inp.value; }));
  $$("[data-remove]", box).forEach((b) => b.onclick = () => {
    customInterests.splice(+b.dataset.remove, 1);
    if (!customInterests.length) {
      box.classList.add("hidden");
      $('[data-group="interests"] [data-code="__OTHER__"]').classList.remove("chip-selected");
    }
    wireCustomBox();
  });
  const add = $("#add-custom", box);
  if (add) add.onclick = () => { customInterests.push(""); wireCustomBox(); $(`[data-custom="${customInterests.length - 1}"]`, box).focus(); };
}

function wireSection(sec) {
  const group = $(`[data-group="${sec.key}"]`);
  if (!group) return;
  group.querySelectorAll(".chip").forEach((el) => {
    el.onclick = () => {
      const code = el.dataset.code;
      if (code === "__OTHER__") {
        const box = $("#custom-box");
        if (box.classList.contains("hidden")) {
          box.classList.remove("hidden");
          el.classList.add("chip-selected");
          if (!customInterests.length) customInterests.push("");
          wireCustomBox();
          $('[data-custom="0"]', box).focus();
        } else {
          box.classList.add("hidden");
          el.classList.remove("chip-selected");
          customInterests = [];
        }
        return;
      }
      if (sec.type === "single") {
        answers[sec.key] = answers[sec.key] === code ? null : code;
        group.querySelectorAll(".chip").forEach((c) => c.classList.toggle("chip-selected", c.dataset.code === answers[sec.key]));
        const ob = $(`#other-${sec.key}`);
        if (ob) {
          ob.classList.toggle("hidden", answers[sec.key] !== "OTHER");
          if (answers[sec.key] === "OTHER") $("input", ob).focus();
        }
      } else {
        const list = answers[sec.key];
        const i = list.indexOf(code);
        if (i >= 0) { list.splice(i, 1); el.classList.remove("chip-selected"); return; }
        if (sec.cap && list.length >= sec.cap) { toast.info(`You can pick up to ${sec.cap}.`); return; }
        list.push(code);
        el.classList.add("chip-selected");
      }
    };
  });
  $$(`[data-note="${sec.key}"]`).forEach((inp) => inp.addEventListener("input", () => { notes[sec.key] = inp.value; }));
}

function renderPreview() {
  const p = wizardState.profile;
  const label = (list, code) => ((list || []).find((o) => o.code === code) || {}).label || code || "—";
  const labels = (optList, codes) => (codes.length ? codes.map((c) => label(options[optList], c)).join(", ") : "");
  const intention = p.relationship_intention === "OTHER" && p.relationship_note ? p.relationship_note : label(options.relationship_intentions, p.relationship_intention);
  const education = wizardState.education_level === "OTHER" && wizardState.education_note ? wizardState.education_note : label(options.education_levels, wizardState.education_level);
  const interests = [labels("interests", p.interests), (p.custom_interests || []).join(", ")].filter(Boolean).join(", ") || "—";
  const rows = [
    ["Interested in", label(options.interested_in, wizardState.interested_in)],
    ["Looking for", intention],
    ["Exercise", label(options.exercise_frequencies, p.exercise_frequency)],
    ["Drinking", label(options.drinking_habits, p.drinking)],
    ["Smoking", label(options.smoking_habits, p.smoking)],
    ["Communication", labels("communication_styles", p.communication_styles) || "—"],
    ["Conflict style", label(options.conflict_styles, p.conflict_style)],
    ["Values", labels("value_qualities", p.value_qualities) || "—"],
    ["Interests", interests],
    ["Education", education],
    ["Work", [wizardState.work_title, wizardState.work_company].filter(Boolean).join(" at ") || "—"],
    ["Long-term goals", p.long_term_goal_note || "—"],
  ];
  return `<div class="onboarding-preview">
      ${rows.map(([k, v], i) => `<div class="preview-row"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join("")}
    </div>
    <p class="subtitle" style="margin-top:14px;">You can change any of this later from your profile.</p>`;
}

function render() {
  const page = PAGES[STEP];
  setProgress();
  document.getElementById("step-back-btn").onclick = () => goToStep(STEP - 1);

  page.sections.forEach((s) => { answers[s.key] = initialValue(s.key); });
  notes.relationship_intention = wizardState.profile.relationship_note || "";
  notes.education = wizardState.education_note || "";
  customInterests = [...(wizardState.profile.custom_interests || [])];

  let html = `<h2 style="margin-bottom:22px">${esc(page.title)}</h2>`;
  html += page.key === "preview" ? renderPreview() : page.sections.map(renderSection).join("");
  document.getElementById("step-content").innerHTML = html;
  page.sections.forEach(wireSection);
  wireCustomBox();

  const nav = document.getElementById("onboarding-nav");
  if (page.key === "preview") {
    nav.innerHTML = `<button class="btn btn-primary" id="step-finish-btn" style="width:100%">Looks good &mdash; verify my face</button>`;
    document.getElementById("step-finish-btn").onclick = () => {
      toast.success("Answers saved. One last step: a quick selfie.");
      window.location.href = "/profile/about";
    };
    return;
  }
  document.getElementById("step-skip-btn").onclick = () => saveAndAdvance(page, true);
  document.getElementById("step-continue-btn").onclick = () => saveAndAdvance(page, false);
}

function collect(page) {
  const out = {};
  for (const sec of page.sections) {
    if (sec.group === "lifestyle_substance") {
      out.lifestyle_substance = out.lifestyle_substance || {};
      out.lifestyle_substance[sec.key] = answers[sec.key];
    } else if (sec.type === "work") {
      out.work = { work_title: $("#work-title").value.trim(), work_company: $("#work-company").value.trim() };
    } else if (sec.type === "text") {
      out[sec.key] = $(`#text-${sec.key}`).value.trim();
    } else if (sec.customOther) {
      out[sec.key] = { codes: answers[sec.key], custom: customInterests.map((s) => s.trim()).filter(Boolean).slice(0, MAX_CUSTOM) };
    } else if (sec.other) {
      out[sec.key] = { code: answers[sec.key], note: answers[sec.key] === "OTHER" ? (notes[sec.key] || "").trim() : null };
    } else {
      out[sec.key] = answers[sec.key];
    }
  }
  return out;
}

async function saveAndAdvance(page, skipped) {
  const value = skipped ? null : collect(page);
  if (!skipped) {
    for (const sec of page.sections) {
      if (sec.other && answers[sec.key] === "OTHER" && !(notes[sec.key] || "").trim()) {
        toast.info("Please type your answer for \"Other\", or pick another option.");
        $(`[data-note="${sec.key}"]`).focus();
        return;
      }
    }
  }
  const btn = document.getElementById("step-continue-btn");
  setLoading(btn, true, "Saving...");
  try {
    const result = await api("/api/matching/step", { method: "PUT", body: { step_key: page.key, value, skipped } });
    if (!skipped) toast.success("We'll use this to find better matches. You can change it anytime from Edit profile.", { title: "Answer saved" });
    if (result.next_step_index === null) window.location.href = "/profile/about";
    else goToStep(result.next_step_index);
  } catch (err) {
    showError(err);
    setLoading(btn, false);
  }
}

async function load() {
  try {
    const [opts, state] = await Promise.all([api("/api/matching/options"), api("/api/matching/wizard-state")]);
    options = opts;
    wizardState = state;
    render();
  } catch (err) {
    showError(err);
    document.getElementById("step-content").innerHTML = `<div class="empty"><h3>Couldn't load this step</h3><p class="muted">Please refresh the page.</p></div>`;
  }
}

load();
