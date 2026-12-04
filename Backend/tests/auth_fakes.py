"""Test doubles for Google sign-in (auth A1): a fake identity provider with its own RSA key. No network."""
import time
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWK, PyJWKSet
from jwt.exceptions import PyJWKClientError

FAKE_CLIENT_ID = "fake-client.apps.googleusercontent.com"


class FakeJwksClient:
    """The part of PyJWKClient that verify_id_token uses: get_signing_key_from_jwt."""

    def __init__(self, jwks: dict):
        self._set = PyJWKSet.from_dict(jwks)

    def get_signing_key_from_jwt(self, token: str) -> PyJWK:
        kid = jwt.get_unverified_header(token).get("kid")
        for key in self._set.keys:
            if key.key_id == kid:
                return key
        raise PyJWKClientError(f'Unable to find a signing key that matches: "{kid}"')


class FakeIdp:
    """Mints Google-shaped ID tokens. `mint(**claims)` overrides the defaults; a claim set to None is left out."""

    def __init__(self, client_id: str = FAKE_CLIENT_ID, kid: str | None = None):
        self.client_id = client_id
        self.kid = kid or uuid.uuid4().hex
        self._private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def default_claims(self) -> dict:
        now = int(time.time())
        return {
            "iss": "https://accounts.google.com",
            "aud": self.client_id,
            "sub": "1000000000000000001",
            "email": "friend@gmail.com",
            "email_verified": True,
            "name": "Friend Person",
            "iat": now,
            "exp": now + 3600,
        }

    def mint(self, **claims) -> str:
        payload = self.default_claims()
        payload.update(claims)
        payload = {k: v for k, v in payload.items() if v is not None}
        return jwt.encode(payload, self._private, algorithm="RS256", headers={"kid": self.kid})

    def jwks(self) -> dict:
        public = jwt.algorithms.RSAAlgorithm.to_jwk(self._private.public_key(), as_dict=True)
        return {"keys": [{**public, "kid": self.kid, "alg": "RS256", "use": "sig"}]}

    def jwks_client(self) -> FakeJwksClient:
        return FakeJwksClient(self.jwks())
