requireAuth();
refreshChrome();

const params = new URLSearchParams(location.search);
const orderId = params.get("order");
const gatewayReason = params.get("reason");
const nextRaw = params.get("next");
const NEXT = nextRaw && /^\/[A-Za-z0-9_\-\/?=&%.]*$/.test(nextRaw) && !nextRaw.startsWith("//") ? nextRaw : "";
const root = $("#status-root");
const inr = (n) => `₹${Number(n).toLocaleString("en-IN")}`;
const fmt = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—");
let attempts = 0;

function receipt(s) {
  return `<section class="card receipt">
    <div><span>Plan</span><span>${esc(s.plan)}</span></div>
    <div><span>Amount</span><span>${inr(s.amount)}</span></div>
    ${s.method ? `<div><span>Paid via</span><span>${esc(s.method.toUpperCase())}</span></div>` : ""}
    <div><span>Order ID</span><span>${esc(s.order_id)}</span></div>
    ${s.payment_id ? `<div><span>Payment ID</span><span>${esc(s.payment_id)}</span></div>` : ""}
    <div><span>Date</span><span>${fmt(s.paid_at || s.created_at)}</span></div>
    ${s.subscription_ends_at ? `<div><span>Plus active until</span><span>${fmt(s.subscription_ends_at)}</span></div>` : ""}
  </section>`;
}

function render(s) {
  if (s.status === "PAID") {
    confetti();
    toast.success(s.message, { title: "Payment successful" });
    root.innerHTML = `
      <div class="status-hero">
        <div class="status-icon ok">${icon("check")}</div>
        <h2>Payment successful</h2>
        <p class="subtitle">${esc(s.message)}</p>
      </div>
      ${receipt(s)}
      <div class="btn-stack">
        ${NEXT ? `<a class="btn btn-primary" href="${esc(NEXT)}">${icon("check")}Continue where you left off</a>` : `<a class="btn btn-primary" href="/home">${icon("compass")}Start discovering</a>`}
        <a class="btn btn-ghost" href="/me">Go to my profile</a>
      </div>`;
    if (NEXT) setTimeout(() => { location.href = NEXT; }, 3500);
  } else if (s.status === "FAILED") {
    const reason = gatewayReason || s.failure_reason;
    toast.error("Your payment didn't go through.", { title: "Payment failed" });
    root.innerHTML = `
      <div class="status-hero">
        <div class="status-icon fail">${icon("x")}</div>
        <h2>Payment failed</h2>
        <p class="subtitle">${esc(s.message)}${reason ? `<br/><span class="faint">Reason: ${esc(reason)}</span>` : ""}</p>
      </div>
      <div class="alert alert-info">${icon("info")}<span>If any amount was debited from your account, it will be refunded automatically to the original payment method within 5–7 working days.</span></div>
      ${receipt(s)}
      <div class="btn-stack">
        <a class="btn btn-primary" href="/plus${NEXT ? `?next=${encodeURIComponent(NEXT)}` : ""}">${icon("refresh")}Try again</a>
        <a class="btn btn-ghost" href="${NEXT ? esc(NEXT) : "/home"}">${NEXT ? "Go back" : "Back to Discover"}</a>
      </div>`;
  } else {
    // Still CREATED — the webhook may confirm it shortly. Poll a few times.
    if (attempts++ < 8) { setTimeout(check, 2500); return; }
    root.innerHTML = `
      <div class="status-hero">
        <div class="status-icon wait">${icon("refresh")}</div>
        <h2>Payment pending</h2>
        <p class="subtitle">We're still waiting for confirmation from your bank. You'll get Plus automatically as soon as it's confirmed &mdash; no need to pay again.</p>
      </div>
      ${receipt(s)}
      <div class="btn-stack"><button class="btn btn-primary" id="recheck">Check again</button><a class="btn btn-ghost" href="/home">Back to Discover</a></div>`;
    $("#recheck").onclick = () => { attempts = 0; check(); };
  }
}

async function check() {
  if (!orderId) { location.replace("/plus"); return; }
  try { render(await api(`/api/subscription/order/${encodeURIComponent(orderId)}`)); }
  catch (err) {
    showError(err);
    root.innerHTML = `<div class="empty"><div class="empty-art">${icon("alert")}</div><h3>We couldn't load this payment</h3>
      <p class="muted">${esc(err.message)}</p><a class="btn btn-primary btn-auto" href="/plus">Back to plans</a></div>`;
  }
}
check();
