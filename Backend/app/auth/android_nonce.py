"""The server nonce of the Android sign-in (auth A7a).

`GET /api/auth/nonce` issues one; the app passes it to Google's Credential Manager, which puts it in the ID token's `nonce`
claim, and `POST /api/auth/token/google` refuses a token whose nonce this backend did not issue within the last 10 minutes.

Stateless (no table): `<unix seconds>.<16 random bytes, base64url>.<HMAC-SHA256, base64url>` (no padding), the MAC keyed with
AUTH_STATE_SECRET over b"memes-android-nonce|" + seconds + b"|" + random part (their ASCII text). A nonce can be replayed
inside its 10 minutes, but only inside an ID token Google signed for our audience, whose own lifetime bounds it anyway.

Privacy: a nonce is never logged.
"""
import base64
import hashlib
import hmac
import re
import secrets

NONCE_MAX_AGE_S = 600
FUTURE_SKEW_S = 60               # a nonce issued slightly "in the future" (clock step) is still accepted
RANDOM_BYTES = 16
MAX_NONCE_CHARS = 128            # 10 + 1 + 22 + 1 + 43 today
_DOMAIN = b"memes-android-nonce|"
_SHAPE = re.compile(r"([0-9]{1,12})\.([A-Za-z0-9_-]{22})\.([A-Za-z0-9_-]{43})")   # ASCII digits only (\d is Unicode)


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _mac(secret: str, ts: str, rand: str) -> str:
    message = _DOMAIN + ts.encode("ascii") + b"|" + rand.encode("ascii")
    return _b64encode(hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest())


def issue_nonce(secret: str, now: float) -> str:
    ts = str(int(now))
    rand = _b64encode(secrets.token_bytes(RANDOM_BYTES))
    return f"{ts}.{rand}.{_mac(secret, ts, rand)}"


def nonce_valid(value: str | None, secret: str, now: float) -> bool:
    """True when `value` is a nonce issued with `secret` at most NONCE_MAX_AGE_S ago (and at most FUTURE_SKEW_S ahead)."""
    if not isinstance(value, str) or not secret or len(value) > MAX_NONCE_CHARS:
        return False
    match = _SHAPE.fullmatch(value)
    if match is None:
        return False
    ts, rand, mac = match.groups()
    if not hmac.compare_digest(mac.encode("ascii"), _mac(secret, ts, rand).encode("ascii")):
        return False
    age = now - int(ts)
    return -FUTURE_SKEW_S <= age <= NONCE_MAX_AGE_S
