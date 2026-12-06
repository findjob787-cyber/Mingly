requireAuth();
refreshChrome();

$("#back-btn").onclick = () => (history.length > 1 ? history.back() : (location.href = "/me"));

const payBtn = $("#pay-btn");
const alertEl = $("#pay-alert");
let config = null;
let selected = "chat_299";
const inr = (n) => `₹${Number(n).toLocaleString("en-IN")}`;
const fmtDate = (iso) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

function renderPlans() {
  $("#plans").innerHTML = config.plans.map((p) => `
    <button type="button" class="plan ${p.code === selected ? "selected" : ""}" data-code="${esc(p.code)}" aria-pressed="${p.code === selected}">
      ${p.badge ? `<span class="badge ${p.calls ? "badge-super" : "badge-match"} p-badge">${esc(p.badge)}</span>` : ""}
      <span class="p-radio"></span>
      <div class="p-name">${esc(p.name)}</div>
      <div class="p-price">${inr(p.price)} <small>/ ${p.days} days</small></div>
      <div class="p-per">Chat with up to <strong>${p.chat_limit}</strong> people</div>
      <div class="p-per">${p.calls ? `${icon("video")} Video calls included` : "No video calls"}</div>
      ${p.super_likes ? `<div class="p-super">${icon("star", "icon-fill")}${p.super_likes} Super Likes included</div>` : ""}
    </button>`).join("");
  $$(".plan").forEach((b) => (b.onclick = () => { selected = b.dataset.code; renderPlans(); renderSummary(); }));
}

function renderSummary() {
  const p = config.plans.find((x) => x.code === selected);
  const sub = config.subscription;
  const active = sub.status === "ACTIVE";
  $("#summary").innerHTML = `
    <div><span>${esc(p.name)}</span><span>${inr(p.price)}</span></div>
    <div><span class="muted">Validity</span><span>${p.days} days${active ? `, starts ${fmtDate(sub.subscription_ends_at)}` : ""}</span></div>
    <div><span class="muted">People you can chat with</span><span>${p.chat_limit}</span></div>
    <div><span class="muted">Video calls</span><span>${p.calls ? "Included" : "Not included"}</span></div>
    <div><span class="muted">Super Likes</span><span>+${p.super_likes}</span></div>
    <div><span class="muted">Taxes</span><span>Included</span></div>
    <div class="total"><span>Total payable</span><span>${inr(p.price)}</span></div>`;
  payBtn.disabled = false;
  payBtn.innerHTML = `${icon("lock")}Pay ${inr(p.price)} securely`;
}

function renderCurrent() {
  const sub = config.subscription;
  const el = $("#current-plan");
  if (sub.status === "ACTIVE") {
    const up = sub.upcoming || [];
    el.innerHTML = `<div class="alert alert-success" style="margin:0 0 6px">${icon("check-circle")}<span>You're on <strong>${esc(sub.plan_name)}</strong> until <strong>${fmtDate(sub.plan_ends_at || sub.subscription_ends_at)}</strong> &middot; chatted with ${sub.chat_partners_used} of ${sub.chat_partner_limit} people${sub.calls ? " &middot; calls on" : ""}.</span></div>
      ${up.length ? `<div class="alert alert-info" style="margin:0 0 6px">${icon("calendar")}<span><strong>Up next:</strong> ${up.map((u) => `${esc(u.name)} (${fmtDate(u.starts_at)} &ndash; ${fmtDate(u.ends_at)})`).join(", ")}</span></div>` : ""}
      <p class="faint" style="margin:0 0 10px;font-size:13px">A plan you buy now starts automatically on <strong>${fmtDate(sub.subscription_ends_at)}</strong>, when your current plan${up.length ? "s end" : " ends"}.</p>`;
    $("#plus-sub").textContent = "Thanks for being a Plus member. Extend anytime below.";
  } else {
    el.innerHTML = `<div class="alert alert-info" style="margin:0 0 6px">${icon("info")}<span>You're on the <strong>Free</strong> plan: chat with ${sub.chat_partner_limit} person (${sub.chat_partners_used} used). Pick a plan to chat with more people.</span></div>`;
  }
}

function renderTestBox() {
  if (config.simulation) {
    $("#test-box").innerHTML = `<div class="test-box"><strong>Test mode:</strong> payment gateway keys aren't configured, so checkout is simulated. No real money is charged.</div>`;
  } else if (config.test_mode) {
    $("#test-box").innerHTML = `<div class="test-box"><strong>Test mode</strong> &mdash; no real money is charged.<br/>
      Indian test cards: <code>4718 6091 0820 4366</code> (Visa) or <code>5267 3181 8797 5449</code> (Mastercard), any future expiry, any CVV<br/>
      UPI success: <code>success@razorpay</code> &middot; failure: <code>failure@razorpay</code><br/>
      <strong>Asked for an OTP to save your card?</strong> Test mode doesn't send real SMS &mdash; tap <em>Skip OTP</em>
      (or enter any 6 digits) to continue with the payment.</div>`;
  }
}

/* Where the user started from (e.g. /notifications): paying brings them back there. */
const NEXT = (() => { const n = new URLSearchParams(location.search).get("next"); return n && /^\/[A-Za-z0-9_\-\/?=&%.]*$/.test(n) && !n.startsWith("//") ? n : ""; })();
const NEXT_Q = NEXT ? `&next=${encodeURIComponent(NEXT)}` : "";
const backBtn = document.getElementById("back-btn");
if (backBtn && NEXT) backBtn.onclick = () => { location.href = NEXT; };

function renderSavedCard(c) {
  const box = $("#saved-card");
  if (!box) return;
  if (!c || !c.last4) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  $("#saved-card-body").innerHTML = `<div class="history-row">${icon("lock")}
    <div class="grow"><div style="font-weight:600">${esc((c.network || "Card").toUpperCase())} &bull;&bull;&bull;&bull; ${esc(c.last4)}</div>
    <div class="faint">Used for your last payment. Choose it again at checkout &mdash; no need to re-enter details.</div></div></div>`;
}

async function loadHistory() {
  try {
    const r = await api("/api/subscription/payments");
    if (!r.items.length) return;
    $("#history-card").classList.remove("hidden");
    $("#history").innerHTML = r.items.map((p) => `
      <div class="history-row">
        <span class="badge ${p.status === "PAID" ? "badge-success" : "badge-error"}">${p.status === "PAID" ? "Paid" : "Failed"}</span>
        <div class="grow"><div style="font-weight:600">${esc(p.plan)}</div><div class="faint">${fmtDate(p.created_at)}${p.card_last4 ? ` &middot; ${esc((p.card_network || "CARD").toUpperCase())} ${esc(p.card_last4)}` : p.method ? ` &middot; ${esc(p.method.toUpperCase())}` : ""}</div></div>
        <strong>${inr(p.amount)}</strong>
      </div>`).join("");
  } catch (_) { /* optional section */ }
}

/* ---------------- checkout ---------------- */
async function reportFailure(orderId, reason) {
  try { await api("/api/subscription/failed", { method: "POST", body: { order_id: orderId, reason } }); } catch (_) {}
}

function simulatedCheckout(order) {
  return new Promise((resolve) => {
    let done = false;
    const card = openModal(`
      <div class="text-center">
        <div class="dialog-icon" style="background:var(--gradient);color:#fff">${icon("lock")}</div>
        <h2>Test checkout</h2>
        <p class="subtitle">${esc(order.description)} &middot; <strong>${inr(order.amount / 100)}</strong><br/>Choose how this test payment should end.</p>
        <div class="btn-stack">
          <button class="btn btn-primary" data-o="success">${icon("check")}Simulate successful payment</button>
          <button class="btn btn-danger" data-o="failure">${icon("x")}Simulate failed payment</button>
          <button class="btn btn-ghost" data-close>Cancel</button>
        </div>
      </div>`, { onClose: () => { if (!done) resolve("cancel"); } });
    $$("[data-o]", card).forEach((b) => (b.onclick = () => { done = true; closeModal(); resolve(b.dataset.o); }));
  });
}

payBtn.onclick = async () => {
  clearInline(alertEl);
  setLoading(payBtn, true, "Preparing secure checkout...");
  let order;
  try {
    order = await api("/api/subscription/order", { method: "POST", body: { plan: selected } });
  } catch (err) { setLoading(payBtn, false); showError(err, alertEl); return; }

  if (order.simulation) {
    const outcome = await simulatedCheckout(order);
    if (outcome === "cancel") { setLoading(payBtn, false); await reportFailure(order.order_id, "Cancelled by user"); toast.info("Payment cancelled. No money was charged."); return; }
    try { await api("/api/subscription/simulate", { method: "POST", body: { order_id: order.order_id, outcome } }); } catch (_) {}
    location.href = `/payment/status?order=${encodeURIComponent(order.order_id)}${NEXT_Q}`;
    return;
  }

  if (typeof Razorpay === "undefined") {
    setLoading(payBtn, false);
    showInline(alertEl, "error", "The payment window couldn't load. Please check your connection or disable ad-blockers and try again.");
    return;
  }

  const me = window.ME || {};
  const rzp = new Razorpay({
    key: order.key_id,
    order_id: order.order_id,
    amount: order.amount,
    currency: order.currency,
    name: order.name,
    description: order.description,
    image: `${location.origin}/static/img/logo.svg`,
    prefill: order.prefill,
    ...(order.customer_id ? { customer_id: order.customer_id, remember_customer: true } : {}), // offer / save the card
    notes: { plan: selected },
    theme: { color: "#ff3d7f", backdrop_color: "#120a1a" },
    modal: {
      confirm_close: true,
      ondismiss: async () => {
        setLoading(payBtn, false);
        await reportFailure(order.order_id, "Checkout closed by user");
        toast.info("Payment cancelled. No money was charged.");
      },
    },
    handler: async (resp) => {
      setLoading(payBtn, true, "Confirming payment...");
      try {
        await api("/api/subscription/verify", { method: "POST", body: resp });
      } catch (_) { /* status page shows the definitive result */ }
      location.href = `/payment/status?order=${encodeURIComponent(order.order_id)}${NEXT_Q}`;
    },
  });
  rzp.on("payment.failed", async (resp) => {
    const reason = (resp.error && resp.error.description) || "Payment failed";
    await reportFailure(order.order_id, reason);
    rzp.close && rzp.close();
    location.href = `/payment/status?order=${encodeURIComponent(order.order_id)}&reason=${encodeURIComponent(reason)}${NEXT_Q}`;
  });
  rzp.open();
  setLoading(payBtn, false);
};

api("/api/subscription/plans").then((c) => {
  config = c;
  renderSavedCard(c.saved_card);
  $("#features").innerHTML = c.features.map((f) => `<li>${icon("check")}${esc(f)}</li>`).join("");
  renderCurrent(); renderPlans(); renderSummary(); renderTestBox(); loadHistory();
}).catch((err) => {
  showError(err);
  $("#plans").innerHTML = `<div class="empty"><h3>Plans couldn't load</h3><p class="muted">Please refresh the page.</p></div>`;
});
