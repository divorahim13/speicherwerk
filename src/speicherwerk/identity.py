"""OIDC JWT verification building blocks, not yet attached to the local demo."""

from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

import jwt
from jwt import PyJWKClient

Role = Literal["owner", "analyst", "viewer"]
Action = Literal["read", "export", "edit", "manage"]
PERMISSIONS: dict[str, frozenset[Action]] = {
    "owner": frozenset({"read", "export", "edit", "manage"}),
    "analyst": frozenset({"read", "export", "edit"}),
    "viewer": frozenset({"read", "export"}),
}


@dataclass(frozen=True)
class Identity:
    issuer: str
    subject: str


def authorize(role: str, action: Action) -> bool:
    return action in PERMISSIONS.get(role, frozenset())


def verify_claims(token: str, key: Any, *, issuer: str, audience: str) -> Identity:
    claims = jwt.decode(
        token,
        key,
        algorithms=["RS256"],
        issuer=issuer,
        audience=audience,
        options={"require": ["exp", "iat", "iss", "sub", "aud"]},
    )
    if not isinstance(claims["sub"], str) or not claims["sub"].strip():
        raise jwt.InvalidTokenError("subject is missing")
    return Identity(issuer, claims["sub"])


class OIDCVerifier:
    def __init__(self, *, issuer: str, audience: str, jwks_url: str) -> None:
        if not issuer or not audience or urlparse(jwks_url).scheme != "https":
            raise ValueError("issuer, audience and HTTPS JWKS URL are required")
        self.issuer, self.audience = issuer, audience
        self.keys = PyJWKClient(jwks_url, timeout=3)

    def verify(self, access_token: str) -> Identity:
        key = self.keys.get_signing_key_from_jwt(access_token).key
        return verify_claims(access_token, key, issuer=self.issuer, audience=self.audience)
