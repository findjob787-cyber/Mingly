// Logged-in visitors go straight into the app.
if (getToken()) location.replace("/home");
if (getToken()) {
  document.getElementById("nav-login").textContent = "Open app";
  document.getElementById("nav-login").href = "/home";
  document.getElementById("cta-signup").textContent = "Continue to Discover";
  document.getElementById("cta-signup").href = "/home";
}

// Real community numbers (hidden until the app has enough members to be meaningful).
api("/api/public/stats", { auth: false }).then((s) => {
  if (!s.show_numbers) return;
  const set = (id, n) => { const el = document.getElementById(id); if (el && n != null) el.textContent = `${compactNumber(n)}+`; };
  set("st-members", s.members); set("st-active", s.active_30d); set("st-cities", s.cities);
  document.getElementById("lp-stats").hidden = false;
}).catch(() => {});

// Sections slide in as you scroll.
const io = new IntersectionObserver((entries) => {
  entries.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
}, { threshold: 0.15 });
document.querySelectorAll(".reveal").forEach((el) => io.observe(el));

// The hero card stack "swipes" on a loop: top card flies right, goes to the back.
const stack = document.querySelector(".lp-stack");
if (stack && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
  setInterval(() => {
    const cards = stack.querySelectorAll(".lp-card");
    const top = cards[cards.length - 1];
    stack.classList.add("liking");
    top.classList.add("fly");
    setTimeout(() => {
      top.classList.remove("fly");
      stack.classList.remove("liking");
      stack.insertBefore(top, cards[0]);
      stack.querySelectorAll(".lp-card").forEach((c, i, all) => {
        c.classList.remove("s1", "s2", "s3");
        c.classList.add(["s3", "s2", "s1"][i] || "s3");
      });
    }, 700);
  }, 3200);
}
