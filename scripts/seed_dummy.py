"""Create 10 dummy profiles for testing (idempotent).  Run:  python -m scripts.seed_dummy

Every account logs in with  <email> / Mingly@123  (email + password).
Photos are generated placeholder portraits (no external images needed).
"""
import asyncio, os, random, struct, sys, zlib
from datetime import datetime, timedelta, timezone

sys.path.insert(0, ".")
for k in ("SMTP_USERNAME", "SMTP_PASSWORD", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN"):
    os.environ.setdefault(k, "")

from src.core.encryption import blind_index
from src.core.security import hash_password
from src.database import models as m
from src.database.mongo import close_client
from src.database.orm import select
from src.database.session import AsyncSessionLocal, init_db

PASSWORD = "Mingly@123"
PEOPLE = [  # name, gender, age, city, state, lat, lng, bio, interests
    ("Aanya Sharma", "FEMALE", 25, "New Delhi", "Delhi", 28.6139, 77.2090, "Coffee, books and long evening walks.", ["BOOKS", "FOOD", "TRAVEL"]),
    ("Riya Verma", "FEMALE", 27, "Gurugram", "Haryana", 28.4595, 77.0266, "Weekend trekker, weekday designer.", ["NATURE", "ART", "FITNESS"]),
    ("Kabir Singh", "MALE", 29, "Noida", "Uttar Pradesh", 28.5355, 77.3910, "Software engineer who plays guitar badly.", ["MUSIC", "TECHNOLOGY", "GAMING"]),
    ("Meera Iyer", "FEMALE", 26, "Mumbai", "Maharashtra", 19.0760, 72.8777, "Foodie. Will rate your chai honestly.", ["FOOD", "MOVIES", "TRAVEL"]),
    ("Arjun Mehta", "MALE", 31, "Mumbai", "Maharashtra", 19.1136, 72.8697, "Marathon runner and amateur chef.", ["FITNESS", "FOOD", "SPORTS"]),
    ("Sana Khan", "FEMALE", 24, "Bengaluru", "Karnataka", 12.9716, 77.5946, "Startup life, filter coffee, indie music.", ["MUSIC", "TECHNOLOGY", "BOOKS"]),
    ("Rohan Gupta", "MALE", 28, "Bengaluru", "Karnataka", 12.9352, 77.6245, "Photographer chasing golden hour.", ["ART", "TRAVEL", "NATURE"]),
    ("Isha Patel", "FEMALE", 30, "Ahmedabad", "Gujarat", 23.0225, 72.5714, "Yoga teacher. Dog person.", ["FITNESS", "NATURE", "VOLUNTEERING"]),
    ("Vikram Rao", "MALE", 33, "Hyderabad", "Telangana", 17.3850, 78.4867, "Biryani loyalist, cricket tragic.", ["SPORTS", "FOOD", "MOVIES"]),
    ("Neha Joshi", "FEMALE", 23, "Pune", "Maharashtra", 18.5204, 73.8567, "Student, dancer, overthinker of playlists.", ["MUSIC", "ART", "MOVIES"]),
]


def png(w, h, c1, c2, seed):
    """Plain gradient PNG with a soft head-and-shoulders silhouette."""
    rnd = random.Random(seed)
    cx, hy = w // 2 + rnd.randint(-20, 20), int(h * .38)
    rows = []
    for y in range(h):
        t = y / (h - 1)
        base = [int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)]
        row = bytearray([0])
        for x in range(w):
            px = base
            dh = ((x - cx) ** 2 + (y - hy) ** 2) ** .5
            body = y > h * .62 and ((x - cx) / (w * .42)) ** 2 + ((y - h * .95) / (h * .36)) ** 2 < 1
            if dh < w * .17 or body:
                px = [int(v * .35 + 255 * .65) for v in base]
            row += bytes(px)
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 6)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


PALETTES = [((255, 61, 127), (255, 138, 76)), ((120, 90, 255), (255, 61, 127)), ((30, 170, 200), (120, 90, 255)),
            ((255, 138, 76), (255, 205, 90)), ((40, 190, 140), (30, 130, 200))]


async def main():
    await init_db()
    now = datetime.now(timezone.utc)
    made = []
    async with AsyncSessionLocal() as db:
        for i, (name, gender, age, city, state, lat, lng, bio, ints) in enumerate(PEOPLE, 1):
            email = f"dummy{i}@mingly.test"
            phone = f"+9190000000{i:02d}"
            if (await db.execute(select(m.User).where(m.User.email_hash == blind_index(email)))).scalar_one_or_none():
                made.append((name, email, "exists")); continue
            u = m.User(
                phone=phone, phone_hash=blind_index(phone), email=email, email_hash=blind_index(email),
                phone_verified=True, email_verified=True, display_name=name, password_hash=hash_password(PASSWORD),
                date_of_birth=(now - timedelta(days=365 * age + 40)).date().isoformat(), gender=gender,
                interested_in="EVERYONE", bio=bio, profile_complete=True, latitude=lat, longitude=lng,
                city=city, state=state, notify_email=False, notify_sms=False, last_active_at=now,
                preferred_min_age=18, preferred_max_age=60, max_distance_km=10000)
            db.add(u); await db.flush()
            keys = []
            for j in range(3):
                c1, c2 = PALETTES[(i + j) % len(PALETTES)]
                data = png(400, 500, c1, c2, i * 10 + j)
                row = m.Media(owner_id=u.id, mime="image/png", data=data, size=len(data))
                db.add(row); await db.flush(); keys.append(f"/media/{row.id}")
            u.profile_photo_key, u.photo_key_2, u.photo_key_3 = keys
            u.subscription = m.Subscription(status=m.SubscriptionStatus.TRIAL, trial_started_at=now, trial_ends_at=now + timedelta(days=15))
            u.face_verification = m.FaceVerification(verification_status=m.VerificationStatus.VERIFIED)
            u.matching_profile = m.MatchingProfile(relationship_intention=list(m.RelationshipIntention)[0])
            u.interests = [m.UserInterest(interest=m.InterestTopic[k]) for k in ints]
            made.append((name, email, "created"))
        await db.commit()
    await close_client()
    print(f"\n{'Name':<14} {'Email':<26} Password   Status")
    for n, e, s in made:
        print(f"{n:<14} {e:<26} {PASSWORD}  {s}")


asyncio.run(main())
