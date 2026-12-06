"""
Encrypted API transport (browser <-> server), on top of HTTPS.

Why: with plain JSON, anyone opening DevTools -> Network (or a proxy on the
device) reads every profile, phone number and chat message in clear text.
With this layer they only see {"iv": "...", "ct": "..."} blobs.

Handshake (POST /api/secure/handshake, the only unencrypted /api call):
  1. Browser makes an ephemeral ECDH P-256 key pair (WebCrypto, non-extractable
     private key) and sends its public key.
  2. Server makes its own ephemeral key pair, computes the shared secret, and
     derives a 256-bit key: HKDF-SHA256(shared, salt=random16, info=INFO).
  3. Server stores the AES key in the database (kv_store) under a random session id (TTL) and
     returns {session_id, server_public_key, salt}. The browser derives the
     same key. The key itself never travels over the network.

Every later /api request carries header X-Secure-Session: <session_id>.
  request body : {"iv","ct"} = AES-256-GCM(JSON {"ts": ms, "data": body}),
                 AAD = "<METHOD> <path>"  (a captured blob can't be replayed
                 against another endpoint; ts older than 5 min is rejected)
  response body: {"iv","ct"} = AES-256-GCM(original JSON), AAD = "RES <path>"
                 + header X-Secure: 1

Honest limit: the browser has to hold the key to show the data, so this
protects against casual inspection, proxies, extensions reading network
logs, and leaked HAR files — it is not a substitute for HTTPS, which must
still be used in production.
"""
import base64
import json
import os
import secrets
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter
from pydantic import BaseModel

from src.config import get_settings
from src.core.exceptions import AppError
from src.core.responses import error_body
from src.database.kv import kv

settings = get_settings()

INFO = b"mingly-secure-api-v1"
MAX_SKEW_MS = 5 * 60 * 1000
EXEMPT_PATHS = {"/api/secure/handshake", "/api/health", "/api/subscription/webhook"}


def _b64e(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _b64d(s: str) -> bytes:
    return base64.b64decode(s)


def _kv_key(session_id: str) -> str:
    return f"secure:session:{session_id}"


async def get_session_key(session_id: str | None) -> bytes | None:
    if not session_id or len(session_id) > 64:
        return None
    raw = await kv.get(_kv_key(session_id))
    return _b64d(raw) if raw else None


def encrypt_payload(key: bytes, plaintext: bytes, aad: str) -> dict:
    iv = os.urandom(12)
    return {"iv": _b64e(iv), "ct": _b64e(AESGCM(key).encrypt(iv, plaintext, aad.encode()))}


def decrypt_payload(key: bytes, envelope: dict, aad: str) -> bytes:
    return AESGCM(key).decrypt(_b64d(envelope["iv"]), _b64d(envelope["ct"]), aad.encode())


# --------------------------------------------------------------------------
# Handshake endpoint
# --------------------------------------------------------------------------
router = APIRouter(prefix="/api/secure", tags=["secure"])


class HandshakeIn(BaseModel):
    client_public_key: str  # base64 of the raw uncompressed P-256 point (65 bytes)


class HandshakeOut(BaseModel):
    session_id: str
    server_public_key: str
    salt: str
    expires_in: int


@router.post("/handshake", response_model=HandshakeOut)
async def handshake(payload: HandshakeIn):
    try:
        client_pub = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), _b64d(payload.client_public_key)
        )
    except Exception as exc:
        raise AppError(400, "BAD_HANDSHAKE", "Secure connection couldn't be established.") from exc

    server_priv = ec.generate_private_key(ec.SECP256R1())
    shared = server_priv.exchange(ec.ECDH(), client_pub)
    salt = os.urandom(16)
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=INFO).derive(shared)

    session_id = secrets.token_urlsafe(24)
    ttl = settings.secure_session_ttl_seconds
    await kv.set(_kv_key(session_id), _b64e(key), ex=ttl)

    server_pub = server_priv.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return HandshakeOut(session_id=session_id, server_public_key=_b64e(server_pub), salt=_b64e(salt), expires_in=ttl)


# --------------------------------------------------------------------------
# ASGI middleware
# --------------------------------------------------------------------------
async def _send_json(send, status: int, body: dict) -> None:
    data = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": data, "more_body": False})


async def _read_body(receive) -> bytes:
    chunks = []
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body"):
            break
    return b"".join(chunks)


class SecureTransportMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/") or scope["path"] in EXEMPT_PATHS:
            return await self.app(scope, receive, send)

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        session_id = headers.get("x-secure-session")

        if not session_id:
            if settings.api_encryption_required:
                return await _send_json(
                    send, 428, error_body("SECURE_SESSION_REQUIRED", "Secure connection required. Please refresh.")
                )
            return await self.app(scope, receive, send)

        key = await get_session_key(session_id)
        if key is None:
            return await _send_json(
                send, 428, error_body("SECURE_SESSION_EXPIRED", "Secure session expired. Please refresh.")
            )

        method = scope["method"]
        path = scope["path"]
        content_type = headers.get("content-type", "")

        # ---- decrypt request body ------------------------------------------------
        if method in ("POST", "PUT", "PATCH", "DELETE") and content_type.startswith("application/json"):
            raw = await _read_body(receive)
            inner = b""
            if raw:
                try:
                    envelope = json.loads(raw)
                    wrapper = json.loads(decrypt_payload(key, envelope, f"{method} {path}"))
                    if abs(int(time.time() * 1000) - int(wrapper["ts"])) > MAX_SKEW_MS:
                        raise ValueError("stale")
                    inner = json.dumps(wrapper.get("data")).encode() if wrapper.get("data") is not None else b""
                except Exception:
                    return await _send_json(
                        send, 400, error_body("BAD_ENCRYPTED_PAYLOAD", "Request couldn't be verified. Please refresh.")
                    )
            elif settings.api_encryption_required:
                inner = b""

            scope = dict(scope)
            scope["headers"] = [(k, v) for k, v in scope["headers"] if k.lower() != b"content-length"] + [
                (b"content-length", str(len(inner)).encode())
            ]
            delivered = False

            async def receive_decrypted():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": inner, "more_body": False}
                return await receive()

            downstream_receive = receive_decrypted
        else:
            downstream_receive = receive

        # ---- encrypt response body -----------------------------------------------
        start_message: dict | None = None
        chunks: list[bytes] = []

        async def send_encrypted(message):
            nonlocal start_message
            if message["type"] == "http.response.start":
                start_message = message
                return
            if message["type"] != "http.response.body":
                return await send(message)
            chunks.append(message.get("body", b""))
            if message.get("more_body"):
                return
            body = b"".join(chunks)
            resp_headers = list(start_message.get("headers", []))
            ctype = next((v for k, v in resp_headers if k.lower() == b"content-type"), b"")
            if body and ctype.startswith(b"application/json"):
                body = json.dumps(encrypt_payload(key, body, f"RES {path}")).encode()
                resp_headers = [(k, v) for k, v in resp_headers if k.lower() != b"content-length"]
                resp_headers += [(b"content-length", str(len(body)).encode()), (b"x-secure", b"1")]
            await send({**start_message, "headers": resp_headers})
            await send({"type": "http.response.body", "body": body, "more_body": False})

        await self.app(scope, downstream_receive, send_encrypted)
