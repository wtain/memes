"""Google ID token verification (auth A1, Task 4). A fake identity provider signs the tokens; no network.

Design: docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md.
"""
import time

import pytest

from Backend.app.auth import google
from Backend.app.auth.claim import SigninRefused, sign_in
from Backend.app.auth.google import GOOGLE_ISSUERS, GoogleIdentity, TokenInvalid, verify_id_token
from Backend.tests.auth_fakes import FakeIdp


@pytest.fixture(scope="module")
def idp():
    return FakeIdp()


def _verify(idp, token, nonce=None, client_id=None):
    return verify_id_token(token, client_id=client_id or idp.client_id, nonce=nonce, jwks=idp.jwks_client())


def test_google_constants():
    assert google.GOOGLE_JWKS_URL == "https://www.googleapis.com/oauth2/v3/certs"
    assert set(GOOGLE_ISSUERS) == {"https://accounts.google.com", "accounts.google.com"}
    assert google._JWKS_CLIENT.uri == google.GOOGLE_JWKS_URL


def test_valid_token(idp):
    ident = _verify(idp, idp.mint(sub="12345", email="Friend@Gmail.com", name="Friend"))
    assert ident == GoogleIdentity(subject="12345", email="Friend@Gmail.com", email_verified=True, name="Friend")


def test_valid_token_with_short_issuer_and_nonce(idp):
    ident = _verify(idp, idp.mint(iss="accounts.google.com", nonce="n-1"), nonce="n-1")
    assert ident.subject == "1000000000000000001"


def test_name_is_optional(idp):
    assert _verify(idp, idp.mint(name=None)).name is None


def test_wrong_audience(idp):
    with pytest.raises(TokenInvalid):
        _verify(idp, idp.mint(aud="someone-else.apps.googleusercontent.com"))


def test_empty_client_id_refuses_everything(idp):
    with pytest.raises(TokenInvalid):
        verify_id_token(idp.mint(aud=""), client_id="", nonce=None, jwks=idp.jwks_client())


def test_wrong_issuer(idp):
    with pytest.raises(TokenInvalid):
        _verify(idp, idp.mint(iss="https://evil.example"))


def test_expired(idp):
    past = int(time.time()) - 7200
    with pytest.raises(TokenInvalid):
        _verify(idp, idp.mint(iat=past, exp=past + 3600))


def test_missing_exp(idp):
    with pytest.raises(TokenInvalid):
        _verify(idp, idp.mint(exp=None))


def test_bad_signature(idp):
    impostor = FakeIdp(client_id=idp.client_id, kid=idp.kid)   # same kid, different key
    with pytest.raises(TokenInvalid):
        _verify(idp, impostor.mint())


def test_unknown_key(idp):
    with pytest.raises(TokenInvalid):
        _verify(idp, FakeIdp(client_id=idp.client_id).mint())


def test_garbage_token(idp):
    with pytest.raises(TokenInvalid):
        _verify(idp, "not.a.token")


def test_alg_none_is_refused(idp):
    import jwt
    token = jwt.encode(idp.default_claims(), None, algorithm="none", headers={"kid": idp.kid})
    with pytest.raises(TokenInvalid):
        _verify(idp, token)


def test_nonce_mismatch(idp):
    with pytest.raises(TokenInvalid):
        _verify(idp, idp.mint(nonce="other"), nonce="expected")


def test_nonce_missing_when_expected(idp):
    with pytest.raises(TokenInvalid):
        _verify(idp, idp.mint(), nonce="expected")


def test_missing_sub_or_email(idp):
    for claim in ("sub", "email"):
        with pytest.raises(TokenInvalid):
            _verify(idp, idp.mint(**{claim: None}))


def test_email_verified_must_be_true_bool(idp):
    for value in (False, "true", None):
        assert _verify(idp, idp.mint(email_verified=value)).email_verified is False


async def test_unverified_email_is_refused_by_sign_in(idp):
    ident = _verify(idp, idp.mint(email_verified=False))

    class NoRepo:
        def __getattr__(self, name):
            raise AssertionError(f"repository touched: {name}")

    with pytest.raises(SigninRefused) as refused:
        await sign_in(NoRepo(), ident, None)
    assert refused.value.outcome == "unverified_email"


def test_token_invalid_message_carries_no_claims(idp):
    with pytest.raises(TokenInvalid) as raised:
        _verify(idp, idp.mint(aud="x", email="distinctive.person@gmail.com", sub="9988776655"))
    text = str(raised.value) + repr(raised.value)
    assert "distinctive" not in text and "9988776655" not in text


def test_jwks_client_has_a_short_timeout_and_a_long_lifespan(monkeypatch):
    """A slow key endpoint must not stall sign-ins; Google rotates keys rarely, so an hour of key-set cache is safe."""
    seen = {}

    class Recorder:
        def __init__(self, uri, **kwargs):
            seen.update(uri=uri, **kwargs)

    monkeypatch.setattr(google, "PyJWKClient", Recorder)
    google._make_jwks_client()
    assert seen == {"uri": google.GOOGLE_JWKS_URL, "cache_keys": True, "timeout": 5, "lifespan": 3600}
    assert (google.JWKS_TIMEOUT_SECONDS, google.JWKS_LIFESPAN_SECONDS) == (5, 3600)


def test_module_client_uses_those_settings():
    assert google._JWKS_CLIENT.timeout == 5
    assert google._JWKS_CLIENT.jwk_set_cache is not None and google._JWKS_CLIENT.jwk_set_cache.lifespan == 3600


def test_invalid_token_outcome(idp):
    with pytest.raises(TokenInvalid) as raised:
        _verify(idp, idp.mint(aud="x"))
    assert raised.value.outcome == "invalid_token"


def test_keys_unavailable_is_labelled_other(idp):
    import jwt

    class Down:
        def get_signing_key_from_jwt(self, _token):
            raise jwt.PyJWKClientConnectionError("Fail to fetch data from the url, err: timed out")

    with pytest.raises(google.KeysUnavailable) as raised:
        verify_id_token(idp.mint(), client_id=idp.client_id, nonce=None, jwks=Down())
    assert isinstance(raised.value, TokenInvalid) and raised.value.outcome == "other"
