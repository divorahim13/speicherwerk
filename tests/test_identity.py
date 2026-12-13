from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from speicherwerk.identity import OIDCVerifier, authorize, verify_claims


@pytest.fixture(scope="module")
def keypair():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, private.public_key()


def test_oidc_signature_issuer_audience_and_expiry(keypair):
    private, public = keypair
    now = datetime.now(UTC)
    claims = {
        "sub": "analyst-1",
        "iss": "https://id.example",
        "aud": "app",
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    token = jwt.encode(claims, private, algorithm="RS256")
    assert (
        verify_claims(token, public, issuer="https://id.example", audience="app").subject
        == "analyst-1"
    )
    with pytest.raises(jwt.InvalidAudienceError):
        verify_claims(token, public, issuer="https://id.example", audience="other")
    with pytest.raises(jwt.InvalidIssuerError):
        verify_claims(token, public, issuer="https://other", audience="app")
    expired = jwt.encode({**claims, "exp": now - timedelta(seconds=1)}, private, algorithm="RS256")
    with pytest.raises(jwt.ExpiredSignatureError):
        verify_claims(expired, public, issuer="https://id.example", audience="app")
    wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    with pytest.raises(jwt.InvalidSignatureError):
        verify_claims(token, wrong_key, issuer="https://id.example", audience="app")
    no_sub = jwt.encode({k: v for k, v in claims.items() if k != "sub"}, private, algorithm="RS256")
    with pytest.raises(jwt.MissingRequiredClaimError):
        verify_claims(no_sub, public, issuer="https://id.example", audience="app")


def test_role_matrix_and_configuration():
    assert authorize("viewer", "read")
    assert not authorize("viewer", "edit")
    assert authorize("analyst", "edit")
    assert not authorize("analyst", "manage")
    assert authorize("owner", "manage")
    assert not authorize("unknown", "read")
    with pytest.raises(ValueError):
        OIDCVerifier(issuer="issuer", audience="audience", jwks_url="http://example.test/jwks")
