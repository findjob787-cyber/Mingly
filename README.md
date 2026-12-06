# Mingly

Mingly is a dating and social app built for India. It is one FastAPI service that serves both the web pages (Jinja templates + vanilla JS) and the JSON API. Data lives in MongoDB Atlas.

## Features

| Area | What it does |
|---|---|
| **Sign-up & login** | Sign up with email + phone, each verified by OTP. Log in with a password or OTP. Forgot/reset/change password. Signed-in users go straight to `/home`. |
| **Profile** | Guided setup and an "About me" wizard. 5 required pictures (2 selfies + 3 photos). Selfie face check (OpenCV). Prompts, AI bio writer, and a "Verified" badge once phone and email are confirmed. "Complete your profile" tasks link straight to the missing section. |
| **Discover** | Tinder-style swipe deck with **For you / Nearby / People** tabs. Like, pass, super like, rewind. Filters (age, distance and more) use range sliders. |
| **Matches & likes** | See who liked you, view matches, unmatch, block, report. |
| **People** | Browse everyone and send, accept or decline connection requests. |
| **Chat** | WhatsApp-style realtime chat over WebSocket. Built-in emoji keyboard, photo/file attachments, encrypted messages. |
| **AI Wingman** | Gemini suggests replies and icebreakers. It keeps the conversation's language (English / Hindi / Hinglish) based on the last 5 messages. |
| **Events** | Hosts create events: 26 types plus "Other", with the custom type autocorrected by AI. Venue search returns the top 5 places (Geoapify) and saves the lat/long. People request to join and the host accepts or declines. Approved people and requesters see a map and get Google Maps directions. Requesters can chat with the host (limited by plan). |
| **Subscriptions** | Razorpay plans at ₹149 / ₹299 / ₹399 / ₹599. Saved card for repeat purchases. A second plan bought while one is active is queued. After paying, the user returns to the page they started from. |
| **Notifications** | In-app notifications plus SMS (Twilio) and email (Brevo API or SMTP). |
| **Landing page** | Live user stats, a QR code to open the site on a phone, features, pricing, FAQ, social links. |
| **Admin** | Hidden panel at `/<ADMIN_PATH>` with stats and user management. |

Every page is responsive from 320 px phones up to desktop.

## Tech stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic v2
- **Database:** MongoDB (via `pymongo`'s async API, with a small ORM-style layer in `src/database/orm.py`)
- **Cache (optional):** Redis. With no `REDIS_URL`, an in-memory cache is used.
- **Frontend:** Jinja2 templates, vanilla JS, plain CSS (no build step)
- **Integrations:** Razorpay, Twilio, Brevo/SMTP, Google Gemini, Geoapify, OpenCV, segno (QR)

## Project layout

```
src/
  main.py               App factory, page routes, middleware, landing page
  config.py             All settings (overridable through env vars)
  core/                 Sessions, encryption (AES-GCM), secure transport,
                        rate limiting, cache, errors
  database/             Mongo client, models, ORM layer, key-value store
  modules/
    authentication/     Sign-up, login, OTP, passwords
    profiles/           Profile, photos, settings, completeness tasks
    matching/           Preferences / onboarding wizard
    face_verification/  Selfie checks
    discovery/          Deck, swipes, likes, matches, block/report
    people/             Browse people, connection requests
    chat/               Chat history, attachments, WebSocket /ws/chat/{match_id}
    ai/                 Wingman replies, icebreakers, bio, language detection
    events/             Events, join requests, organiser chat, places, maps
    subscriptions/      Plans, Razorpay orders, webhooks, plan queue
    notifications/      In-app + SMS + email channels
    live/               Live counters
    media/              Serving uploaded media
    travel/, vehicles/  Travel plans and vehicle scan (early stage)
    admin/              Hidden admin panel
templates/              Jinja pages, layouts, partials, emails
static/                 css/, js/core.js, js/pages/*.js, uploads/
scripts/seed_dummy.py   Creates 10 test accounts
```

## Running locally

**Requirements:** Python 3.12 and a MongoDB database (Atlas free tier works).

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env      # then fill in the values (see below)
uvicorn src.main:app --reload --port 8000
```

Open http://localhost:8000.

With `APP_ENV=development`:
- OTPs are shown on screen, so you don't need Twilio or email.
- API docs are served at `/docs`.

### Test accounts

```bash
python -m scripts.seed_dummy
```

This creates 10 profiles, `dummy1@mingly.test` … `dummy10@mingly.test`, all with the password `Mingly@123`. Running it again is safe. Use these only in development.

## Configuration

Put secrets and per-deployment values in `.env`. `.env.example` lists them all with comments. Everything else has defaults in `src/config.py`.

| Variable | Needed for |
|---|---|
| `MONGODB_URL`, `MONGODB_DB` | Database (**required**) |
| `JWT_SECRET_KEY`, `DATA_ENCRYPTION_KEY`, `BLIND_INDEX_KEY` | Sessions and field encryption (**required**). Each is 32 random bytes, base64. **Never change the encryption keys once real users exist.** |
| `REDIS_URL` | Optional shared cache |
| `TWILIO_*` | SMS OTPs |
| `BREVO_API_KEY`, `BREVO_FROM_EMAIL` or `SMTP_*` | Email OTPs |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | Payments |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | AI Wingman, bio writer, event-type autocorrect |
| `GEOAPIFY_API_KEY` | Event venue search and maps |
| `EVENT_CHAT_FREE_LIMIT` | Messages per organiser chat on Free / ₹149 (default 50) |
| `PUBLIC_BASE_URL` | Links in emails/SMS (detected automatically on Render) |
| `APP_ENV` | `development` or `production` |
| `ADMIN_PATH`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` | Admin panel (disabled if any are empty) |
| `DISCOVERY_SHOW_INCOMPLETE` | Show profiles without photos (testing only, keep `false` in production) |
| `SOCIAL_FACEBOOK_URL`, `SOCIAL_TWITTER_URL`, `SOCIAL_INSTAGRAM_URL` | Landing-page footer links |

Generate a key:

```bash
python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
```

## Plans

| Plan | Price / 30 days | Chats | Calls | Super Likes | Event chats |
|---|---|---|---|---|---|
| Free | ₹0 | 1 person | no | 20 | 50 messages each |
| Chat · 39 | ₹149 | 39 people | no | 50 | 50 messages each |
| Chat · 91 | ₹299 | 91 people | no | 100 | Unlimited |
| Chat + Calls · 129 | ₹399 | 129 people | yes | 200 | Unlimited |
| Chat + Calls · 169 | ₹599 | 169 people | yes | 300 | Unlimited |

The plans are defined in `PLANS` in `src/modules/subscriptions/service.py`.

## API overview

Every route under `/api` goes through the secure-transport middleware: request and response bodies are encrypted per session, so call the API from the web client (`static/js/core.js`), not with plain `curl`. Auth is a session cookie.

| Prefix | Purpose |
|---|---|
| `/api/auth` | Sign-up, OTP, login, logout, password flows |
| `/api/profile` | Profile, photos, location, settings, prompts, delete account |
| `/api/matching` | Preference options and the onboarding wizard |
| `/api/face-verification` | Selfie check and submission |
| `/api/discovery` | Deck, swipe, rewind, likes, matches, block, report |
| `/api/people` | Browse people and connections |
| `/api/chat/{match_id}` | History and attachments. Live chat is on `/ws/chat/{match_id}`. |
| `/api/ai` | Reply suggestions, icebreakers, bio |
| `/api/events` | Events, types, place search, join/leave, accept/decline, organiser chat |
| `/api/subscription` | Plans, orders, verify, payment history, Razorpay webhook |
| `/api/notifications` | List, unread count, mark all read |
| `/api/live` | Live counts |
| `/api/health` | Health check |

These routes are outside `/api`:
- `/event-map/{id}.png` (event map image)
- `/qr.svg` (landing QR code)
- `/media/{id}`

## Deployment

The repo includes a `Dockerfile` and a Render Blueprint (`render.yaml`):

1. In Render, choose **New + → Blueprint** and pick this repo.
2. Fill in the secret env vars when asked.
3. In MongoDB Atlas → Network Access, allow Render's outbound IPs.

The container runs Uvicorn behind `tini` as a non-root user, with a health check on `/api/health`. Uploaded files are stored under `DATA_DIR`, so mount a persistent disk there.

## Security notes

- Never commit `.env`. It is gitignored.
- Phone numbers, emails, and chat messages are encrypted at rest (AES-GCM). Lookups use a keyed blind index.
- Third-party keys (Geoapify, Gemini, Razorpay) are only used server-side. The browser never sees them.
- If a key or password has been shared anywhere public (chat, screenshots, issues), rotate it.
