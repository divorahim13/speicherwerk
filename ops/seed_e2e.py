"""Create short-lived synthetic credentials in an explicitly designated test database."""

import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from urllib.parse import urlsplit

from sqlalchemy import create_engine, text

url = os.environ.get("SW_DATABASE_URL", "")
parsed = urlsplit(url.replace("postgresql+psycopg://", "postgresql://"))
if parsed.hostname not in {"127.0.0.1", "localhost"} or not parsed.path.lstrip("/").startswith(
    "sw_"
):
    raise SystemExit("SW_DATABASE_URL must designate a local sw_ test database")
engine = create_engine(url)
with engine.begin() as db:
    db.execute(
        text(
            "INSERT INTO sw_workspaces(id,name) VALUES ('e2e-test','E2E Test') ON CONFLICT DO NOTHING"
        )
    )
    db.execute(
        text("""
        INSERT INTO sw_memberships(workspace_id,issuer,subject,role)
        VALUES ('e2e-test','https://example.invalid','e2e-user','owner') ON CONFLICT DO NOTHING
    """)
    )
    db.execute(
        text("""
        INSERT INTO sw_web_sessions(token_hash,csrf_hash,issuer,subject,expires_at)
        VALUES (:token,:csrf,'https://example.invalid','e2e-user',:expiry)
        ON CONFLICT (token_hash) DO UPDATE SET expires_at=EXCLUDED.expires_at,revoked_at=NULL
    """),
        {
            "token": sha256(b"synthetic-e2e-session").hexdigest(),
            "csrf": sha256(b"synthetic-e2e-csrf").hexdigest(),
            "expiry": datetime.now(UTC) + timedelta(hours=1),
        },
    )
print("Synthetic E2E session created in local test database.")
