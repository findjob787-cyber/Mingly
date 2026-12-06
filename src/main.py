"""
Mingly — app entrypoint.

Run with:  uvicorn src.main:app --reload --port 8000
(from the project root — the folder containing "src/", "static/", "templates/")

Frontend is server-rendered: each screen is its own template under
templates/, served by its own route below, and loads its own JS from
static/js/pages/. All /api traffic is AES-256-GCM encrypted end to end
(core/secure_transport.py); errors use one uniform shape (core/responses.py).
"""
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from src.config import get_settings
from src.core.responses import install_error_handlers
from src.core.secure_transport import SecureTransportMiddleware
from src.core.secure_transport import router as secure_router
from src.database.session import get_db, init_db
from src.modules.ai.router import router as ai_router
from src.modules.authentication.router import router as auth_router
from src.modules.chat.router import router as chat_router
from src.modules.discovery.router import router as discovery_router
from src.modules.events.router import maps_router as event_maps_router, router as events_router
from src.modules.face_verification.router import router as face_verification_router
from src.modules.matching.router import router as matching_router
from src.modules.notifications.router import router as notifications_router
from src.modules.people.router import router as people_router
from src.modules.live.router import router as live_router
from src.modules.media.router import router as media_router
from src.modules.admin import router as admin_module
from src.modules.profiles.router import router as profiles_router
from src.modules.subscriptions.router import router as subscriptions_router
from src.modules.travel.router import router as travel_router
from src.modules.vehicles.router import router as vehicles_router

settings = get_settings()
logger = logging.getLogger("mingly")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["app_name"] = settings.app_name
# Changes on every server start so browsers always pick up fresh JS/CSS,
# while unchanged assets are cached for a year between deploys.
templates.env.globals["asset_v"] = str(int(__import__("time").time()))


@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio

    from src.core import cache

    from src.modules.notifications.channels import log_email_setup

    from src.database.kv import kv

    await init_db()  # CREATE TABLE IF NOT EXISTS + add missing columns
    await kv.startup()  # optional Redis cache (REDIS_URL); memory otherwise
    log_email_setup()
    stop = asyncio.Event()
    flusher = asyncio.create_task(cache.activity_flusher(stop))
    from src.modules.admin import traffic

    traffic_task = asyncio.create_task(traffic.flusher(stop))

    async def _focus_old_photos():
        from src.modules.media.service import backfill_focus

        try:
            n = await backfill_focus()
            if n:
                logger.info("Face-aware crop added to %d existing photos", n)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Photo focus backfill skipped: %s", type(exc).__name__)

    from src.modules.notifications.service import fire_and_forget

    fire_and_forget(_focus_old_photos())
    yield
    stop.set()
    await flusher
    await traffic_task
    await traffic.flush()
    await cache.flush_active()  # write any buffered activity before exit
    await kv.close()


_is_dev = settings.app_env == "development"
app = FastAPI(
    title=f"{settings.app_name} API",
    version="1.0.0",
    lifespan=lifespan,
    # API docs only in development — no public map of the API in production.
    docs_url="/docs" if _is_dev else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _is_dev else None,
)

install_error_handlers(app)

# --- API routers ---
for r in (
    secure_router, auth_router, profiles_router, matching_router, face_verification_router,
    vehicles_router, travel_router, discovery_router, subscriptions_router, chat_router,
    events_router, event_maps_router, notifications_router, ai_router, people_router, media_router, live_router,
):
    app.include_router(r)

# Hidden admin panel at /<ADMIN_PATH> (only when ADMIN_PATH/EMAIL/PASSWORD are set).
if admin_module.ENABLED:
    app.include_router(admin_module.router)

# --- Middleware (last added = outermost) ---
app.add_middleware(SecureTransportMiddleware)
# 40 API requests per user per minute; extra requests wait (never an error).
from src.core.ratelimit import ApiPacingMiddleware  # noqa: E402

app.add_middleware(ApiPacingMiddleware)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    from src.modules.admin import traffic

    traffic.record(request.url.path, response.status_code)  # for the admin charts
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Permissions-Policy", "camera=(self), microphone=(self), geolocation=(self), display-capture=(self)")
    h.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' https://checkout.razorpay.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob: https:; "
        "media-src 'self' blob:; connect-src 'self' ws: wss: https://*.razorpay.com; "
        "frame-src https://api.razorpay.com https://checkout.razorpay.com; frame-ancestors 'none'; base-uri 'self'",
    )
    path = request.url.path
    if path.startswith("/api/"):
        h.setdefault("Cache-Control", "no-store")
    elif path.startswith("/static/") and response.status_code in (200, 304):
        # Versioned assets (?v=...) never change -> cache for a year; others 1h.
        if request.url.query.startswith("v=") or "&v=" in request.url.query:
            h["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            h["Cache-Control"] = "public, max-age=3600"

    if request.url.scheme == "https":
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


# Compress HTML / CSS / JS / JSON responses.
app.add_middleware(GZipMiddleware, minimum_size=800, compresslevel=6)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# --------------------------------------------------------------------------
# Page routes — one per screen. Auth is checked client-side (token lives in
# localStorage), each page's JS redirects to /login when it's missing.
# --------------------------------------------------------------------------
def _page(template: str, **ctx):
    async def handler(request: Request):
        return templates.TemplateResponse(request, template, {**ctx, **request.path_params})

    return handler


PAGES = {
    "/signup": "signup.html",
    "/signup/verify-email": "signup_email_otp.html",
    "/signup/verify-phone": "signup_phone_otp.html",
    "/login": "login.html",
    "/login/verify": "login_otp.html",
    "/forgot-password": "forgot_password.html",
    "/profile/setup": "profile_setup.html",
    "/profile/about": "profile_about.html",
    "/profile/face": "face_verify.html",
    "/profile/edit": "edit_profile.html",
    "/home": "home.html",
    "/likes": "likes.html",
    "/matches": "matches.html",
    "/notifications": "notifications.html",
    "/settings": "settings.html",
    "/events": "events.html",
    "/me": "my_profile.html",
    "/safety": "safety.html",
    "/plus": "plus.html",
    "/payment/status": "payment_status.html",
}
for _path, _tpl in PAGES.items():
    app.add_api_route(_path, _page(_tpl), methods=["GET"], include_in_schema=False)

LANDING_IMG_DIR = STATIC_DIR / "img" / "landing"


async def landing(request: Request):
    """Landing page. Images dropped into static/img/landing/ (e.g. exported
    from Canva) replace the built-in card artwork automatically."""
    imgs = []
    if LANDING_IMG_DIR.is_dir():
        imgs = sorted(f"/static/img/landing/{p.name}" for p in LANDING_IMG_DIR.iterdir()
                      if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    from src.modules.subscriptions.service import PLANS

    return templates.TemplateResponse(request, "landing.html", {
        "landing_images": imgs,
        "plans": list(PLANS.values()),
        "trial_days": settings.trial_days,
        "social": [
            ("Facebook", settings.social_facebook_url, "fb"),
            ("X (Twitter)", settings.social_twitter_url, "x"),
            ("Instagram", settings.social_instagram_url, "ig"),
        ],
    })


async def _people_redirect(request: Request):
    from fastapi.responses import RedirectResponse
    qs = request.url.query
    return RedirectResponse("/home?tab=people" + (f"&{qs}" if qs else ""), status_code=302)


app.add_api_route("/people", _people_redirect, methods=["GET"], include_in_schema=False)
async def qr_svg(request: Request):
    """QR code for the site, so someone on a laptop can open it on their phone."""
    import io

    import segno

    buf = io.BytesIO()
    segno.make(str(request.base_url).rstrip("/") + "/", error="m").save(buf, kind="svg", scale=6, border=2, dark="#1a0b24", light="#ffffff", xmldecl=False, svgns=True)
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})


app.add_api_route("/qr.svg", qr_svg, methods=["GET"], include_in_schema=False)
app.add_api_route("/", landing, methods=["GET"], include_in_schema=False)
app.add_api_route("/profile/onboarding/{step}", _page("onboarding_step.html"), methods=["GET"], include_in_schema=False)
app.add_api_route("/chat/{match_id}", _page("chat.html"), methods=["GET"], include_in_schema=False)
app.add_api_route("/u/{user_id}", _page("user_profile.html"), methods=["GET"], include_in_schema=False)


@app.post("/", include_in_schema=False)
async def root_webhook(
    request: Request,
    x_razorpay_signature: str | None = Header(default=None),
    db=Depends(get_db),
):
    """Payment-gateway webhooks pointed at the bare domain land here and are
    handled exactly like /api/subscription/webhook (signature verified)."""
    from src.modules.subscriptions import payments

    await payments.handle_webhook(db, await request.body(), x_razorpay_signature)
    return {"received": True}


_stats_cache: dict = {"at": 0.0, "data": None}


@app.get("/api/public/stats", include_in_schema=False)
async def public_stats(db=Depends(get_db)):
    """Real community numbers for the login/signup badge (cached 10 min,
    one query). Exact counts are never shown below social_proof_min_members."""
    import time
    from datetime import datetime, timedelta, timezone

    from src.database.mongo import collection

    if _stats_cache["data"] and time.monotonic() - _stats_cache["at"] < 600:
        return _stats_cache["data"]
    users = collection("users")
    since = datetime.now(timezone.utc) - timedelta(days=30)
    members = await users.count_documents({})
    active = await users.count_documents({"last_active_at": {"$gt": since}})
    cities = len({c.strip().lower() for c in await users.distinct("city") if isinstance(c, str) and c.strip()})
    show = members >= settings.social_proof_min_members
    data = {"show_numbers": show, "members": members if show else None,
            "active_30d": active if show else None, "cities": cities if show else None}
    _stats_cache.update(at=time.monotonic(), data=data)
    return data


@app.get("/api/health", include_in_schema=False)
async def health():
    # Sessions / OTPs / caches live in MongoDB (kv_store).
    from src.database.kv import kv
    try:
        await kv.ping()
    except Exception as exc:
        logger.error("health: key-value store unreachable: %s", exc)
        return JSONResponse({"status": "error"}, status_code=503)
    return {"status": "ok", "kv": kv.backend, "cache": kv.cache_backend}
