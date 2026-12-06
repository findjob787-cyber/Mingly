"""
Razorpay payments for Mingly Plus.

Flow (standard Razorpay Checkout):
  1. POST /api/subscription/order {plan}      -> server creates a Razorpay Order
     (amount is decided SERVER-side from the plan, never trusted from the
     browser) and stores a Payment row (CREATED).
  2. Browser opens Razorpay Checkout (checkout.js) with that order_id.
  3. On success Razorpay returns {order_id, payment_id, signature}.
     POST /api/subscription/verify:
       - signature = HMAC_SHA256(order_id + "|" + payment_id, KEY_SECRET),
         compared in constant time
       - payment fetched from Razorpay API: must belong to this order, be
         captured/authorized, and match the amount
       - only then: Payment -> PAID, subscription extended (stacked on top
         of any remaining time). Idempotent: verifying twice is harmless.
  4. POST /api/subscription/webhook (payment.captured) does the same
     server-to-server, so a closed tab never loses a paid subscription.

TEST MODE: use rzp_test_ keys + Razorpay test cards (4111 1111 1111 1111,
any future expiry, any CVV) or UPI id success@razorpay. Without keys, in
development only, /simulate lets you exercise the whole UI flow.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import secrets
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from src.database.orm import select
from src.database.orm import AsyncSession

from src.config import get_settings
from src.core.exceptions import AppError, NotFoundError, ValidationFailedError
from src.database.models import Payment, PaymentStatus, SubscriptionStatus, User
from src.modules.subscriptions.service import (
    PLANS, ensure_subscription, plan_by_code, promote_queue, read_queue, write_queue,
)

settings = get_settings()
log = logging.getLogger("mingly.payments")
API = "https://api.razorpay.com/v1"

FEATURES = [
    "Free plan: chat with 1 person",
    "₹149: chat with up to 39 people",
    "₹299: chat with up to 91 people",
    "₹399: chat with up to 129 people + video calls",
    "₹599: chat with up to 169 people + video calls",
    "Every paid plan: photos & files in chat, nothing blurred, see who likes you, Super Likes",
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def configured() -> bool:
    return bool(settings.razorpay_key_id and settings.razorpay_key_secret)


def simulation_allowed() -> bool:
    return not configured() and settings.app_env == "development"


def _rzp_request(method: str, path: str, body: dict | None = None) -> dict:
    auth = base64.b64encode(f"{settings.razorpay_key_id}:{settings.razorpay_key_secret}".encode()).decode()
    req = urllib.request.Request(
        f"{API}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


async def _rzp(method: str, path: str, body: dict | None = None) -> dict:
    try:
        return await asyncio.to_thread(_rzp_request, method, path, body)
    except urllib.error.HTTPError as e:
        log.error("Razorpay %s %s failed: HTTP %s", method, path, e.code)
        raise AppError(502, "PAYMENT_GATEWAY_ERROR", "Payment service is not responding. Please try again after some time.") from e
    except (urllib.error.URLError, TimeoutError) as e:
        log.error("Razorpay unreachable: %s", type(e).__name__)
        raise AppError(503, "PAYMENT_GATEWAY_UNAVAILABLE", "Payment service is not reachable. Please try again after some time.") from e


# --------------------------------------------------------------------------
# Plans + status
# --------------------------------------------------------------------------
def plans_payload() -> dict:
    return {
        "plans": list(PLANS.values()),
        "features": FEATURES,
        "currency": "INR",
        "gateway": "razorpay",
        "key_id": settings.razorpay_key_id or None,
        "test_mode": settings.razorpay_key_id.startswith("rzp_test_") if configured() else True,
        "configured": configured(),
        "simulation": simulation_allowed(),
    }


async def _activate(db: AsyncSession, user_id: str, days: int, plan_code: str | None = None) -> datetime:
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
    sub = await ensure_subscription(db, user)
    now = _now()
    current_end = sub.subscription_ends_at
    if current_end is not None and current_end.tzinfo is None:
        current_end = current_end.replace(tzinfo=timezone.utc)
    live = bool(current_end and current_end > now)
    new_plan = plan_by_code(plan_code)
    code = (new_plan or {}).get("code") or plan_code or sub.plan_code
    if live:
        # A plan is already running: the new one waits and starts the moment
        # the current one (or the last one already queued) ends.
        promote_queue(sub, now)
        queue = read_queue(sub)
        queue.append({"code": code, "starts_at": current_end, "ends_at": current_end + timedelta(days=days)})
        write_queue(sub, queue)
        sub.subscription_ends_at = current_end + timedelta(days=days)
    else:
        sub.plan_code = code
        sub.plan_started_at = now
        sub.subscription_ends_at = now + timedelta(days=days)
        write_queue(sub, [])
    sub.status = SubscriptionStatus.ACTIVE
    bundle = (new_plan or {}).get("super_likes", 0)
    if bundle:
        base = sub.super_like_credits if sub.super_like_credits is not None else settings.free_super_likes
        sub.super_like_credits = base + bundle
    return sub.subscription_ends_at


# --------------------------------------------------------------------------
# Receipt email (sent once, when a payment becomes PAID)
# --------------------------------------------------------------------------
_IST = timezone(timedelta(hours=5, minutes=30))
_METHODS = {"upi": "UPI", "card": "Card", "netbanking": "Net banking", "wallet": "Wallet", "emi": "EMI",
            "test": "Test payment"}


def _fmt(dt: datetime | None) -> str:
    if dt is None:
        return "-"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_IST).strftime("%d %b %Y, %I:%M %p IST")


async def send_payment_receipt(payment_db_id: str) -> None:
    """Background: branded receipt to the account email. Transactional, so
    it is sent even if marketing emails are switched off in Settings."""
    from src.database.session import AsyncSessionLocal
    from src.modules.notifications.channels import render_email, send_email

    async with AsyncSessionLocal() as db:
        payment = (await db.execute(select(Payment).where(Payment.id == payment_db_id))).scalar_one_or_none()
        if payment is None or payment.status != PaymentStatus.PAID:
            return
        user = (await db.execute(select(User).where(User.id == payment.user_id))).scalar_one_or_none()
        if user is None or not user.email:
            return
        sub = user.subscription
        plan = plan_by_code(payment.plan_code) or {}
        plan_name = plan.get("name", payment.plan_code)
        amount = f"{payment.amount_paise / 100:,.2f}".removesuffix(".00")
        valid_until = _fmt(sub.subscription_ends_at if sub else None)
        rows = [
            ("Plan", plan_name),
            ("Amount paid", f"₹{amount} {payment.currency or 'INR'}"),
            ("Paid on", _fmt(payment.paid_at)),
            ("Payment method", _METHODS.get((payment.method or "").lower(), (payment.method or "-").title())),
            ("Payment ID", payment.payment_id or "-"),
            ("Order ID", payment.order_id),
            ("Valid until", valid_until),
        ]
        to, name = user.email, user.display_name or "there"
        perks = plan.get("features") or []
        plan_code = payment.plan_code

    theme = PLAN_THEMES.get(plan_code, PLAN_THEMES["default"])
    html = render_email("payment_success.html", recipient_name=name, amount=amount, plan_name=plan_name,
                        valid_until=valid_until, rows=rows, perks=perks, theme=theme)
    lines = [f"Hi {name}, your payment of Rs {amount} for {plan_name} was successful.", ""]
    lines += [f"{k}: {v}" for k, v in rows]
    lines += ["", f"Open {settings.app_name}: {settings.public_base_url}/home"]
    text = "\n".join(lines)
    sent = await send_email(to, f"Payment received - {plan_name} is active", text, html)
    log.info("Payment receipt email %s for order %s", "sent" if sent else "NOT sent", payment_db_id[:8])


# Each plan's receipt has its own look (colours + badge "thumbnail"), so
# people recognise their tier at a glance in the inbox.
PLAN_THEMES = {
    "chat_149": {"from": "#ff3d7f", "to": "#ff8a4c", "tint": "#fff4f8", "accent": "#e8336f", "emoji": "&#128172;", "tier": "Chat"},
    "chat_299": {"from": "#8a3dff", "to": "#ff3d7f", "tint": "#f6f0ff", "accent": "#7b2ff0", "emoji": "&#128140;", "tier": "Chat Plus"},
    "call_399": {"from": "#1f8bff", "to": "#7b5cff", "tint": "#eef5ff", "accent": "#1f6fe0", "emoji": "&#128249;", "tier": "Chat + Calls"},
    "call_599": {"from": "#f5a623", "to": "#ff5e3a", "tint": "#fff8ec", "accent": "#d9820b", "emoji": "&#128081;", "tier": "Best value"},
    "default": {"from": "#ff3d7f", "to": "#ff8a4c", "tint": "#fff4f8", "accent": "#e8336f", "emoji": "&#10084;&#65039;", "tier": "Mingly Plus"},
}


def _queue_receipt(payment: Payment) -> None:
    from src.modules.notifications.service import fire_and_forget

    fire_and_forget(send_payment_receipt(payment.id))


# --------------------------------------------------------------------------
# 1. Create order
# --------------------------------------------------------------------------
async def _ensure_customer(db: AsyncSession, user: User) -> str | None:
    """One Razorpay customer per user so a card saved at checkout is offered next time."""
    sub = await ensure_subscription(db, user)
    if sub.razorpay_customer_id:
        return sub.razorpay_customer_id
    try:
        c = await _rzp("POST", "/customers", {
            "name": (user.display_name or "Mingly user")[:50], "email": user.email,
            "contact": user.phone or None, "fail_existing": "0",
            "notes": {"user_id": user.id},
        })
    except AppError:
        return None  # checkout still works, just without saved cards
    sub.razorpay_customer_id = c.get("id")
    await db.commit()
    return sub.razorpay_customer_id


async def saved_card(db: AsyncSession, user: User) -> dict | None:
    p = (await db.execute(
        select(Payment).where(Payment.user_id == user.id, Payment.status == PaymentStatus.PAID, Payment.card_last4.is_not(None))
        .order_by(Payment.paid_at.desc()).limit(1)
    )).scalar_one_or_none()
    return {"last4": p.card_last4, "network": p.card_network} if p else None


async def create_order(db: AsyncSession, user: User, plan_code: str) -> dict:
    plan = PLANS.get(plan_code)
    if plan is None:
        raise ValidationFailedError("Please choose a valid plan.")
    amount = plan["price"] * 100  # paise
    receipt = f"mg_{secrets.token_hex(8)}"

    customer_id = None
    if configured():
        customer_id = await _ensure_customer(db, user)
        order = await _rzp("POST", "/orders", {
            "amount": amount, "currency": "INR", "receipt": receipt,
            "notes": {"user_id": user.id, "plan": plan_code},
        })
        order_id = order["id"]
    elif simulation_allowed():
        order_id = f"sim_order_{secrets.token_hex(10)}"
    else:
        raise AppError(503, "PAYMENTS_UNAVAILABLE", "Payments are temporarily unavailable. Please try again after some time.")

    db.add(Payment(user_id=user.id, plan_code=plan_code, amount_paise=amount, days=plan["days"], order_id=order_id))
    await db.commit()
    return {
        "order_id": order_id,
        "amount": amount,
        "currency": "INR",
        "key_id": settings.razorpay_key_id or None,
        "simulation": not configured(),
        "name": settings.app_name,
        "description": plan["name"],
        "prefill": {"name": user.display_name or "", "email": user.email, "contact": user.phone},
        "customer_id": customer_id,  # lets Razorpay offer the card the user saved last time
        "plan": plan,
    }


async def _get_own_payment(db: AsyncSession, user: User, order_id: str) -> Payment:
    payment = (
        await db.execute(select(Payment).where(Payment.order_id == order_id, Payment.user_id == user.id))
    ).scalar_one_or_none()
    if payment is None:
        raise NotFoundError("We couldn't find this payment. Please start again.")
    return payment


def _result(payment: Payment, ends_at: datetime | None, message: str) -> dict:
    return {
        "status": payment.status.value,
        "order_id": payment.order_id,
        "payment_id": payment.payment_id,
        "amount": payment.amount_paise // 100,
        "plan": (plan_by_code(payment.plan_code) or {}).get("name", payment.plan_code),
        "subscription_ends_at": ends_at,
        "message": message,
    }


# --------------------------------------------------------------------------
# 2. Verify (browser callback)
# --------------------------------------------------------------------------
async def verify(db: AsyncSession, user: User, order_id: str, payment_id: str, signature: str) -> dict:
    if not configured():
        raise ValidationFailedError("Payment verification is not available.")
    payment = await _get_own_payment(db, user, order_id)
    if payment.status == PaymentStatus.PAID:
        sub = await ensure_subscription(db, user)
        return _result(payment, sub.subscription_ends_at, "Payment already confirmed. Mingly Plus is active.")

    expected = hmac.new(settings.razorpay_key_secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature or ""):
        payment.status = PaymentStatus.FAILED
        payment.failure_reason = "Signature verification failed"
        await db.commit()
        raise AppError(400, "PAYMENT_VERIFICATION_FAILED", "We couldn't verify this payment. If money was deducted, it will be refunded automatically within 5-7 days.")

    info = await _rzp("GET", f"/payments/{payment_id}")
    if info.get("order_id") != order_id or int(info.get("amount", 0)) != payment.amount_paise or info.get("status") not in ("captured", "authorized"):
        payment.status = PaymentStatus.FAILED
        payment.failure_reason = f"Gateway status {info.get('status')}"
        await db.commit()
        raise AppError(400, "PAYMENT_NOT_CAPTURED", "Your payment wasn't completed. If money was deducted, it will be refunded automatically within 5-7 days.")

    payment.payment_id = payment_id
    payment.method = str(info.get("method") or "")[:30] or None
    card = info.get("card") or {}
    if payment.method == "card" and card.get("last4"):
        payment.card_last4 = str(card["last4"])[-4:]
        payment.card_network = str(card.get("network") or "")[:20] or None
    payment.status = PaymentStatus.PAID
    payment.paid_at = _now()
    ends_at = await _activate(db, user.id, payment.days, payment.plan_code)
    await db.commit()
    _queue_receipt(payment)
    return _result(payment, ends_at, "Payment successful! Welcome to Mingly Plus.")


# --------------------------------------------------------------------------
# Failure report from checkout (user cancelled / bank declined)
# --------------------------------------------------------------------------
async def mark_failed(db: AsyncSession, user: User, order_id: str, reason: str | None) -> dict:
    payment = await _get_own_payment(db, user, order_id)
    if payment.status == PaymentStatus.CREATED:
        payment.status = PaymentStatus.FAILED
        payment.failure_reason = (reason or "Payment cancelled")[:255]
        await db.commit()
    return _result(payment, None, "Payment was not completed. No money has been charged.")


# --------------------------------------------------------------------------
# Development simulation (no keys configured)
# --------------------------------------------------------------------------
async def simulate(db: AsyncSession, user: User, order_id: str, outcome: str) -> dict:
    if not simulation_allowed():
        raise AppError(403, "FORBIDDEN", "This action isn't allowed.")
    payment = await _get_own_payment(db, user, order_id)
    if outcome != "success":
        return await mark_failed(db, user, order_id, "Simulated failure")
    if payment.status != PaymentStatus.PAID:
        payment.status = PaymentStatus.PAID
        payment.payment_id = f"sim_pay_{secrets.token_hex(8)}"
        payment.method = "test"
        payment.paid_at = _now()
        await _activate(db, user.id, payment.days, payment.plan_code)
        await db.commit()
        _queue_receipt(payment)
    sub = await ensure_subscription(db, user)
    return _result(payment, sub.subscription_ends_at, "Test payment successful! Mingly Plus is active.")


# --------------------------------------------------------------------------
# Order status + history
# --------------------------------------------------------------------------
async def order_status(db: AsyncSession, user: User, order_id: str) -> dict:
    payment = await _get_own_payment(db, user, order_id)
    sub = await ensure_subscription(db, user)
    msg = {
        PaymentStatus.PAID: "Payment successful! Mingly Plus is active.",
        PaymentStatus.FAILED: "Payment was not completed. No money has been charged.",
        PaymentStatus.CREATED: "We're confirming your payment with the bank...",
    }[payment.status]
    out = _result(payment, sub.subscription_ends_at if payment.status == PaymentStatus.PAID else None, msg)
    out["failure_reason"] = payment.failure_reason
    out["method"] = payment.method
    out["paid_at"] = payment.paid_at
    out["created_at"] = payment.created_at
    return out


async def history(db: AsyncSession, user: User) -> list[dict]:
    rows = (
        await db.execute(
            select(Payment).where(Payment.user_id == user.id, Payment.status != PaymentStatus.CREATED)
            .order_by(Payment.created_at.desc()).limit(50)
        )
    ).scalars()
    return [
        {
            "order_id": p.order_id, "payment_id": p.payment_id, "status": p.status.value,
            "plan": (plan_by_code(p.plan_code) or {}).get("name", p.plan_code), "amount": p.amount_paise // 100,
            "method": p.method, "card_last4": p.card_last4, "card_network": p.card_network, "created_at": p.created_at, "paid_at": p.paid_at,
        }
        for p in rows
    ]


# --------------------------------------------------------------------------
# 4. Webhook (server to server)
# --------------------------------------------------------------------------
async def handle_webhook(db: AsyncSession, body: bytes, signature: str | None) -> None:
    if not settings.razorpay_webhook_secret:
        raise AppError(404, "NOT_FOUND", "We couldn't find what you were looking for.")
    expected = hmac.new(settings.razorpay_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature or ""):
        raise AppError(400, "BAD_SIGNATURE", "Invalid signature.")
    event = json.loads(body)
    if event.get("event") not in ("payment.captured", "order.paid"):
        return
    entity = event["payload"]["payment"]["entity"]
    payment = (await db.execute(select(Payment).where(Payment.order_id == entity.get("order_id")))).scalar_one_or_none()
    if payment is None or payment.status == PaymentStatus.PAID or int(entity.get("amount", 0)) != payment.amount_paise:
        return
    payment.status = PaymentStatus.PAID
    payment.payment_id = entity.get("id")
    payment.method = str(entity.get("method") or "")[:30] or None
    payment.paid_at = _now()
    await _activate(db, payment.user_id, payment.days, payment.plan_code)
    await db.commit()
    _queue_receipt(payment)
