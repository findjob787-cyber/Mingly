/* People directory: everyone on Mingly (no age / gender / distance filters).
   Contact details are only shown after both people accept a connection. */
(function () {

const grid = $("#people");
const moreBtn = $("#more-btn");
let tab = "all";
let query = "";
let nextOffset = null;
let searchTimer = null;

function tile(p) {
  const url = safeUrl(p.photo);
  const meta = [p.age, p.city].filter(Boolean).map(esc).join(" &middot; ");
  return `<div class="person-tile" data-id="${esc(p.id)}" role="button" tabindex="0" aria-label="Open ${esc(p.display_name)}">
    ${avatar(url, p.display_name, "avatar-person")}
    <span class="pt-name">${esc(p.display_name)}${p.verified ? ` ${icon("badge")}` : ""}</span>
    <span class="pt-meta">${meta || "&nbsp;"}</span>
    ${p.connection === "CONNECTED" && p.match_id ? `<a class="pt-chat" href="/chat/${esc(p.match_id)}" aria-label="Chat with ${esc(p.display_name)}" title="Chat">${icon("chat")}</a>` : ""}
    ${p.connection === "CONNECTED" ? `<span class="pt-flag on">Connected</span>`
      : p.connection === "INCOMING" ? `<span class="pt-flag">Wants to connect</span>`
      : p.connection === "REQUESTED" ? `<span class="pt-flag muted">Requested</span>` : ""}
  </div>`;
}

function empty(title, text) {
  return `<div class="empty" style="grid-column:1/-1"><div class="empty-art">${icon("users")}</div><h3>${title}</h3><p class="muted">${text}</p></div>`;
}

async function load(append = false) {
  if (!append) { nextOffset = null; grid.innerHTML = Array(6).fill('<div class="skeleton people-skel"></div>').join(""); }
  try {
    if (tab === "requests") {
      const r = await api("/api/people/requests");
      $("#n-requests").textContent = r.items.length;
      grid.innerHTML = r.items.length ? r.items.map(tile).join("")
        : empty("No pending requests", "When someone asks to connect with you, it will show up here.");
      moreBtn.classList.add("hidden");
    } else {
      const qs = new URLSearchParams({ offset: append ? nextOffset : 0 });
      if (query) qs.set("q", query);
      const r = await api(`/api/people?${qs}`);
      $("#n-all").textContent = r.total;
      $("#n-requests").textContent = r.incoming_requests;
      const html = r.people.map(tile).join("");
      if (append) grid.insertAdjacentHTML("beforeend", html);
      else grid.innerHTML = html || empty(query ? "No one found" : "No members yet", query ? "Try a different name or city." : "New members will appear here as they join.");
      nextOffset = r.next_offset;
      moreBtn.classList.toggle("hidden", nextOffset == null);
    }
  } catch (err) {
    showError(err);
    grid.innerHTML = empty("Couldn't load people", esc(err.message));
  }
}

function openPerson(id) { openProfilePopup(id, { onChange: () => load() }); }

grid.addEventListener("click", (e) => {
  if (e.target.closest(".pt-chat")) return; // the chat link navigates on its own
  const t = e.target.closest(".person-tile");
  if (t) openPerson(t.dataset.id);
});
grid.addEventListener("keydown", (e) => {
  const t = e.target.closest(".person-tile");
  if (t && e.target === t && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openPerson(t.dataset.id); }
});
$$("#people-tabs button").forEach((b) => (b.onclick = () => {
  $$("#people-tabs button").forEach((x) => x.classList.toggle("on", x === b));
  tab = b.dataset.tab;
  $(".people-search").classList.toggle("hidden", tab !== "all");
  load();
}));
$("#people-q").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { query = e.target.value.trim(); load(); }, 300);
});
moreBtn.onclick = () => load(true);

window.PeopleTab = { show(openId) { if (!grid.dataset.ready) { grid.dataset.ready = "1"; load(); } if (openId) openPerson(openId); }, reload: () => load() };
})();
