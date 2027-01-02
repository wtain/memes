"""The Google web sign-in flow (auth A1): authorization code with PKCE, its signed flow cookie, and the code exchange.

`GET /api/auth/login/google` puts state, nonce, PKCE verifier and the `next` path in the `__Host-memes_oauth` cookie
(HMAC-SHA256 with AUTH_STATE_SECRET, 10 minutes) and redirects to Google; the callback checks that cookie against the
`state` parameter, exchanges the code (with the verifier) for an ID token and verifies it with the cookie's nonce.

The redirect URI is the environment's own origin (the first entry of `cors.origins`, the same configured list the CSRF
rule trusts) + CALLBACK_PATH: a configured value, never derived from the request's Host or forwarded headers.

Privacy: state, nonce, verifier, code, ID token and Google's answers are never logged; errors carry fixed reasons.
Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md (6.3).
"""
import asyncio
import base64
import hashlib
import hmac
import http.client
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from Backend.app.auth.google import TokenInvalid
from config.settings import settings

FLOW_COOKIE = "__Host-memes_oauth"
FLOW_MAX_AGE_S = 600
CALLBACK_PATH = "/api/auth/callback/google"
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "openid email profile"
MAX_NEXT_CHARS = 512
MAX_COOKIE_CHARS = 3000          # a packed state is about 1.1 KB at most (next is capped at 512 characters)
EXCHANGE_TIMEOUT_S = 10
MAX_TOKEN_RESPONSE_BYTES = 64 * 1024
FUTURE_SKEW_S = 60               # a state issued slightly "in the future" (clock step) is still accepted
# What `python -m tools.staging init` writes for the two Google values until the owner fills real ones: counts as unset, so
# the login refuses cleanly instead of sending the browser to Google with client_id=not-configured.
GOOGLE_PLACEHOLDER = "not-configured"

# <project number>-<id>.apps.googleusercontent.com, the shape of every Google OAuth client id
_CLIENT_ID_SHAPE = re.compile(r"[0-9]+-[A-Za-z0-9_]+\.apps\.googleusercontent\.com")

_time = time.time                # replaced by tests
logger = logging.getLogger(__name__)


class FlowNotConfigured(TokenInvalid):
    """AUTH_STATE_SECRET, the client id or the own origin is missing: not the user's fault."""
    outcome = "other"


class ExchangeUnavailable(TokenInvalid):
    """Google's token endpoint could not be reached or answered with a server error."""
    outcome = "other"


@dataclass(frozen=True)
class FlowState:
    state: str
    nonce: str
    verifier: str
    next: str
    issued_at: int


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _secret() -> bytes:
    secret = os.environ.get("AUTH_STATE_SECRET") or ""
    if not secret.strip():
        raise FlowNotConfigured("no state secret")
    return secret.encode("utf-8")


def _mac(payload: str) -> str:
    return _b64encode(hmac.new(_secret(), payload.encode("ascii"), hashlib.sha256).digest())


def pack_state(state: str, nonce: str, verifier: str, next: str, *, now: float | None = None) -> str:
    """The flow cookie value: base64url(JSON) + "." + base64url(HMAC-SHA256 of that text)."""
    issued_at = int(_time() if now is None else now)
    payload = _b64encode(json.dumps({"s": state, "n": nonce, "v": verifier, "x": next, "t": issued_at},
                                    separators=(",", ":")).encode("utf-8"))
    return payload + "." + _mac(payload)


def unpack_state(value: str, max_age_s: int = FLOW_MAX_AGE_S, *, now: float | None = None) -> FlowState:
    """The flow state of a cookie value; TokenInvalid on a bad shape, a bad MAC or an age above `max_age_s`."""
    if not isinstance(value, str) or len(value) > MAX_COOKIE_CHARS or value.count(".") != 1:
        raise TokenInvalid("bad flow state")
    payload, mac = value.split(".")
    if not payload or not hmac.compare_digest(mac.encode("ascii", "replace"), _mac(payload).encode("ascii")):
        raise TokenInvalid("bad flow state")
    try:
        data = json.loads(_b64decode(payload))
        flow = FlowState(state=data["s"], nonce=data["n"], verifier=data["v"], next=data["x"], issued_at=data["t"])
    except (ValueError, KeyError, TypeError):
        raise TokenInvalid("bad flow state") from None
    if not all(isinstance(v, str) for v in (flow.state, flow.nonce, flow.verifier, flow.next)) \
            or isinstance(flow.issued_at, bool) or not isinstance(flow.issued_at, int):
        raise TokenInvalid("bad flow state")
    age = (_time() if now is None else now) - flow.issued_at
    if age > max_age_s or age < -FUTURE_SKEW_S:
        raise TokenInvalid("flow state expired")
    return flow


def safe_next(value: str | None) -> str:
    """`value` when it is a same-origin path (one leading "/", no "//", no backslash, no control character, at most
    MAX_NEXT_CHARS); otherwise "/". Browsers drop tabs and newlines in a URL, so "/\\t/evil" would become "//evil"."""
    if not isinstance(value, str) or not value or len(value) > MAX_NEXT_CHARS:
        return "/"
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return "/"
    return value


def new_flow(next_path: str) -> FlowState:
    return FlowState(state=secrets.token_urlsafe(32), nonce=secrets.token_urlsafe(32),
                     verifier=secrets.token_urlsafe(64), next=safe_next(next_path), issued_at=int(_time()))


def code_challenge(verifier: str) -> str:
    return _b64encode(hashlib.sha256(verifier.encode("ascii")).digest())


def own_origin() -> str | None:
    """The environment's own browser origin: the first `cors.origins` entry (prod: its one hostname), without a
    trailing slash; None when none is configured."""
    origins = [o for o in (settings.get("cors.origins") or []) if isinstance(o, str) and o.strip()]
    return origins[0].strip().rstrip("/") if origins else None


def callback_uri(origin: str) -> str:
    return origin + CALLBACK_PATH


def _google_value(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    return "" if value == GOOGLE_PLACEHOLDER else value


def client_id() -> str:
    """The Google web client id; "" when unset or the staging placeholder."""
    return _google_value("GOOGLE_OAUTH_CLIENT_ID")


def android_client_ids() -> frozenset[str]:
    """GOOGLE_OAUTH_ANDROID_CLIENT_IDS (comma-separated): the Android OAuth clients whose ID tokens the token route accepts
    (their `azp`). Empty when unset: `azp` is then not checked (the audience check still is)."""
    raw = os.environ.get("GOOGLE_OAUTH_ANDROID_CLIENT_IDS") or ""
    return frozenset(part.strip() for part in raw.split(",") if part.strip() and part.strip() != GOOGLE_PLACEHOLDER)


def malformed_android_client_ids() -> list[int]:
    """The 1-based positions of the GOOGLE_OAUTH_ANDROID_CLIENT_IDS entries that do not look like a Google client id."""
    raw = os.environ.get("GOOGLE_OAUTH_ANDROID_CLIENT_IDS") or ""
    return [position for position, part in enumerate((p.strip() for p in raw.split(",")), start=1)
            if part and part != GOOGLE_PLACEHOLDER and not _CLIENT_ID_SHAPE.fullmatch(part)]


def warn_malformed_android_client_ids() -> None:
    """Warn at startup about a mistyped entry: every Android sign-in with that client is refused (`unknown azp`). The entry
    stays in the list (dropping it could empty the list, which skips the check) and its value is not logged."""
    positions = malformed_android_client_ids()
    if positions:
        logger.warning("GOOGLE_OAUTH_ANDROID_CLIENT_IDS: entry %s does not look like "
                       "<number>-<id>.apps.googleusercontent.com; Android sign-in with that client will be refused",
                       ", ".join(map(str, positions)))


def client_secret() -> str:
    """The Google web client secret; "" when unset or the staging placeholder."""
    return _google_value("GOOGLE_OAUTH_CLIENT_SECRET")


def authorize_url(flow: FlowState, client: str, redirect: str) -> str:
    query = {
        "client_id": client,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPE,
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": code_challenge(flow.verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return GOOGLE_AUTHORIZE_URL + "?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote)


def _exchange_sync(code: str, verifier: str, redirect_uri: str) -> str:
    secret = client_secret()
    client = client_id()
    if not secret or not client:
        raise FlowNotConfigured("no client configured")
    form = urllib.parse.urlencode({
        "code": code, "code_verifier": verifier, "client_id": client, "client_secret": secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    }).encode("ascii")
    request = urllib.request.Request(GOOGLE_TOKEN_URL, data=form, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded",
                                              "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=EXCHANGE_TIMEOUT_S) as response:
            body = response.read(MAX_TOKEN_RESPONSE_BYTES)
    except urllib.error.HTTPError as error:
        # 4xx: the code is unknown, used or expired (invalid_grant); 5xx: Google's side. The body is never read.
        if error.code >= 500:
            raise ExchangeUnavailable(f"HTTP {error.code}") from None
        raise TokenInvalid(f"HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        # http.client.HTTPException: a truncated body (IncompleteRead), a bad status line, a dropped connection
        raise ExchangeUnavailable(type(error).__name__) from None
    try:
        id_token = json.loads(body).get("id_token")
    except (ValueError, AttributeError):
        raise TokenInvalid("bad token response") from None
    if not isinstance(id_token, str) or not id_token:
        raise TokenInvalid("no id token")
    return id_token


async def exchange_code(code: str, verifier: str, redirect_uri: str) -> str:
    """Exchange an authorization code (with its PKCE verifier) for the ID token; blocking I/O in a worker thread."""
    return await asyncio.to_thread(_exchange_sync, code, verifier, redirect_uri)
