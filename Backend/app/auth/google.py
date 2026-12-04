"""Google ID token verification (auth A1).

Checks the signature against Google's published keys, `iss`, `aud` (our OAuth client id), `exp`, and the `nonce` when
the web flow set one. `email_verified` is reported, not enforced here: the claim step refuses an unverified email
(outcome `unverified_email`). Synchronous (the key fetch is blocking network I/O): call it through `asyncio.to_thread`.

Privacy: a TokenInvalid carries only the PyJWT exception type, never a claim.
"""
import hmac
from dataclasses import dataclass

import jwt
from jwt import PyJWKClient

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
ALGORITHMS = ["RS256"]
LEEWAY_SECONDS = 30   # clock skew between Google and this host

# One per process; keys are cached after the first fetch (constructing it fetches nothing).
_JWKS_CLIENT = PyJWKClient(GOOGLE_JWKS_URL, cache_keys=True)


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    email_verified: bool
    name: str | None


class TokenInvalid(Exception):
    """The ID token failed verification. The message is a fixed reason, never token content."""


def verify_id_token(id_token: str, *, client_id: str, nonce: str | None,
                    jwks: PyJWKClient | None = None) -> GoogleIdentity:
    if not client_id:
        raise TokenInvalid("no client id configured")
    client = jwks if jwks is not None else _JWKS_CLIENT
    try:
        signing_key = client.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            signing_key,
            algorithms=ALGORITHMS,
            audience=client_id,
            issuer=GOOGLE_ISSUERS,
            leeway=LEEWAY_SECONDS,
            options={"require": ["iss", "aud", "exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as error:
        raise TokenInvalid(type(error).__name__) from None
    except (ValueError, TypeError) as error:          # malformed input that slips past PyJWT's own checks
        raise TokenInvalid(type(error).__name__) from None

    if nonce is not None:
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce.encode(), nonce.encode()):
            raise TokenInvalid("nonce mismatch")
    subject, email, name = claims.get("sub"), claims.get("email"), claims.get("name")
    if not isinstance(subject, str) or not subject:
        raise TokenInvalid("no subject")
    if not isinstance(email, str) or not email.strip():
        raise TokenInvalid("no email")
    return GoogleIdentity(
        subject=subject,
        email=email,
        email_verified=claims.get("email_verified") is True,
        name=name if isinstance(name, str) else None,
    )
