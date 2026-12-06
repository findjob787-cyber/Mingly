"""
Centralized app configuration.

Two kinds of settings:

1. SECRETS + per-deployment values  ->  .env file / host environment
   (Render "Environment" tab). Only these belong in .env:
     MONGODB_URL, JWT_SECRET_KEY, DATA_ENCRYPTION_KEY, BLIND_INDEX_KEY,
     TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER,
     SMTP_USERNAME, SMTP_PASSWORD, SMTP_FROM_EMAIL, RESEND_API_KEY,
     RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET,
     GEMINI_API_KEY, GEMINI_MODEL,
     PUBLIC_BASE_URL, APP_ENV

2. Product / policy settings -> the defaults below. Change them here in code.
   (Any of them can still be overridden by an environment variable of the
   same name in an emergency, but you never need to.)
"""
import os
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ======================= SECRETS / per-deployment (.env) =======================
    mongodb_url: str = ""                       # MongoDB Atlas connection string (password URL-encoded)
    mongodb_db: str = "mingly"                  # database name inside the cluster
    # Hidden admin panel. ADMIN_PATH is a long random slug (the panel lives at
    # https://<site>/<ADMIN_PATH>); empty or shorter than 16 chars = no panel.
    admin_path: str = ""
    admin_email: str = ""
    admin_password: str = ""
    redis_url: str = ""  # optional cache (e.g. Upstash / Render Key Value); empty = cache in memory
    jwt_secret_key: str = "insecure-dev-secret-change-me"
    data_encryption_key: str = ""               # AES-256 (32 bytes, base64) - never change once live
    blind_index_key: str = ""                   # HMAC-256 (32 bytes, base64) - never change once live

    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""

    resend_api_key: str = ""
    brevo_api_key: str = ""      # Brevo (HTTPS email API) - use this on hosts that block SMTP
    brevo_from_email: str = ""   # verified sender in Brevo; defaults to SMTP_FROM_EMAIL
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "no-reply@mingly.app"

    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""

    # Gemini (AI Wingman: reply suggestions, icebreakers, bio helper)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash-lite"

    public_base_url: str = "http://localhost:8000"  # links + images in emails/SMS
    app_env: str = "development"                   # development | production

    # ============================ App / policy (code) ============================
    app_name: str = "Mingly"
    # Geoapify (place search + maps for events). Server-side only, never sent to browsers.
    geoapify_api_key: str = ""
    # Messages a member can send in an event chat with the organiser (299+ plans: unlimited)
    event_chat_free_limit: int = 50
    # Social links in the landing-page footer (set your real page URLs in .env)
    social_facebook_url: str = ""
    social_twitter_url: str = ""
    social_instagram_url: str = ""
    app_debug: bool = False

    # Database (MongoDB Atlas)
    db_pool_size: int = 50             # max connections the driver keeps open
    db_connect_timeout_ms: int = 15000  # how long to wait for the cluster before failing

    # Email OTP is always sent to the real inbox. SMS needs a paid Twilio
    # number; until SMS works, the SIGNUP phone code is shown on screen.
    # (Login codes are never shown on screen - they go to the account email.)
    show_phone_otp_on_screen: bool = True

    # Auth tokens (API clients only - browsers use the session cookie)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 30
    session_ttl_days: int = 30  # log in again after 30 days

    # Encrypted browser <-> server transport
    api_encryption_required: bool = True
    secure_session_ttl_seconds: int = 60 * 60 * 2

    # OTP policy
    otp_length: int = 6
    otp_ttl_seconds: int = 300
    otp_max_verify_attempts: int = 5
    otp_resend_cooldown_seconds: int = 30
    otp_max_requests_per_hour: int = 5
    # If SMS/email can't be delivered, print the OTP to the server log.
    # (It is shown on screen ONLY when APP_ENV=development.)
    otp_console_fallback: bool = True

    # Email
    resend_from_email: str = "onboarding@resend.dev"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_use_tls: bool = True

    # "Someone new who matches you joined" notifications
    notify_new_user_matches: bool = True
    notify_min_compatibility: int = 55
    notify_max_recipients: int = 25
    notify_max_per_user_per_day: int = 3

    # Free plan / trial
    trial_days: int = 15
    trial_chat_partner_limit: int = 15
    trial_new_chats_per_day: int = 1
    free_profile_view_limit: int = 50
    free_unlocked_profiles_per_day: int = 5
    free_super_likes: int = 20
    daily_super_likes: int = 3
    subscription_price_inr: int = 149
    subscription_days: int = 30

    # Discover: show people beyond your max distance (after the nearby ones)
    # instead of an empty deck. False = distance is a hard filter again.
    discovery_expand_distance: bool = True
    # Discover normally lists only finished profiles (selfie taken, photo set).
    # True also lists people who haven't finished onboarding yet (they show an
    # initial instead of a photo) - handy for testing with a few accounts.
    discovery_show_incomplete: bool = False

    # Login / signup "community" badge. Real member counts are shown only once
    # there are at least this many; below it an honest line without a number.
    social_proof_min_members: int = 500

    # Chat
    chat_attachment_max_mb: int = 10

    @model_validator(mode="after")
    def _deployment_defaults(self):
        # Render (and similar hosts) expose the public URL automatically.
        if self.public_base_url == "http://localhost:8000":
            external = os.environ.get("RENDER_EXTERNAL_URL")
            if external:
                self.public_base_url = external.rstrip("/")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
