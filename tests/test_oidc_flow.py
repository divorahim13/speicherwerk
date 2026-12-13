"""Exercise the real OIDC code and PKCE flow against an isolated local issuer."""

import base64
import hashlib
import ipaddress
import json
import secrets
import socket
import ssl
import threading
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import uvicorn
from authlib.integrations.starlette_client import OAuth
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.responses import RedirectResponse

from speicherwerk import auth


def test_oidc_login_pkce_session_and_logout(monkeypatch, tmp_path):
    tls_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(tls_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(tls_key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        tls_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    jwt_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(jwt_key.public_key()))
    jwk.update({"kid": "test-key", "use": "sig", "alg": "RS256"})
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    issuer = f"https://127.0.0.1:{port}"
    provider = FastAPI()
    codes = {}

    @provider.get("/.well-known/openid-configuration")
    def discovery():
        return {
            "issuer": issuer,
            "authorization_endpoint": issuer + "/authorize",
            "token_endpoint": issuer + "/token",
            "jwks_uri": issuer + "/jwks",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
            "code_challenge_methods_supported": ["S256"],
        }

    @provider.get("/jwks")
    def keys():
        return {"keys": [jwk]}

    @provider.get("/authorize")
    def authorize(request: Request):
        query = request.query_params
        code = secrets.token_urlsafe(24)
        codes[code] = {"nonce": query["nonce"], "challenge": query["code_challenge"]}
        return RedirectResponse(
            query["redirect_uri"] + "?code=" + code + "&state=" + query["state"], status_code=302
        )

    @provider.post("/token")
    async def token(request: Request):
        fields = parse_qs((await request.body()).decode())
        code = codes.pop(fields["code"][0])
        verifier = fields["code_verifier"][0]
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        assert challenge == code["challenge"]
        current = datetime.now(UTC)
        id_token = jwt.encode(
            {
                "iss": issuer,
                "aud": "client",
                "sub": "oidc-test-user",
                "iat": current,
                "exp": current + timedelta(minutes=5),
                "nonce": code["nonce"],
                "email": "oidc@example.test",
                "email_verified": True,
            },
            jwt_key,
            algorithm="RS256",
            headers={"kid": "test-key"},
        )
        return {
            "access_token": "test-access",
            "token_type": "Bearer",
            "expires_in": 300,
            "id_token": id_token,
        }

    server = uvicorn.Server(
        uvicorn.Config(
            provider,
            host="127.0.0.1",
            port=port,
            ssl_certfile=str(cert_file),
            ssl_keyfile=str(key_file),
            log_level="error",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    try:
        for key, value in {
            "SSL_CERT_FILE": str(cert_file),
            "SW_OIDC_ISSUER": issuer,
            "SW_OIDC_CLIENT_ID": "client",
            "SW_OIDC_CLIENT_SECRET": "local-test-secret",
            "SW_SESSION_SECRET": "local-test-secret-that-is-longer-than-32-characters",
            "SW_APP_ORIGIN": "http://127.0.0.1:3000",
            "SW_OIDC_REDIRECT_URI": "http://127.0.0.1:3000/auth/callback",
        }.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr(auth, "oauth", OAuth())
        monkeypatch.setattr(auth, "ready", False)
        client_app = FastAPI()
        auth.setup(client_app)
        with TestClient(client_app, base_url="http://127.0.0.1:3000") as client:
            start = client.get("/auth/login", follow_redirects=False)
            assert start.status_code == 302
            authorization_url = start.headers["location"]
            assert "code_challenge_method=S256" in authorization_url
            response = httpx.get(
                authorization_url,
                verify=ssl.create_default_context(cafile=str(cert_file)),
                follow_redirects=False,
            )
            assert response.status_code == 302
            callback = urlsplit(response.headers["location"])
            completed = client.get(callback.path + "?" + callback.query, follow_redirects=False)
            assert completed.status_code in (302, 307)
            assert completed.headers["location"].endswith("/workspace")
            assert "HttpOnly" in completed.headers.get_list("set-cookie")[0]
            user = client.get("/auth/session").json()
            assert user["authenticated"] and user["subject"] == "oidc-test-user"
            assert len(user["workspaces"]) == 1
            assert user["workspaces"][0]["name"] == "Demo Workspace (Pre-filled)"
            assert user["workspaces"][0]["role"] == "owner"
            csrf = client.cookies.get("sw_csrf")
            logout_res = client.post("/auth/logout", headers={"x-csrf-token": csrf})
            assert logout_res.status_code == 204
            assert "x-oidc-logout-url" not in logout_res.headers
            assert not client.get("/auth/session").json()["authenticated"]
    finally:
        server.should_exit = True
        thread.join(timeout=10)
