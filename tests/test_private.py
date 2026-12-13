from datetime import date, timedelta
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from speicherwerk.auth import create_session
from speicherwerk.calendar import market_intervals
from speicherwerk.identity import Identity, verify_claims
from speicherwerk.local import CONFIG, app, engine
from speicherwerk.private_worker import private_work_once


def test_private_access_isolated_by_workspace(monkeypatch):
    suffix = uuid4().hex
    a, b = "test-a-" + suffix, "test-b-" + suffix
    with Session(engine) as db:
        db.execute(
            text("INSERT INTO sw_workspaces(id,name) VALUES (:a,'A'),(:b,'B')"), {"a": a, "b": b}
        )
        db.execute(
            text("""
            INSERT INTO sw_memberships(workspace_id,issuer,subject,role)
            VALUES (:a,'test','alice','owner'),(:b,'test','bob','owner'),
                   (:a,'test','reader','viewer')
        """),
            {"a": a, "b": b},
        )
        db.commit()
    monkeypatch.setattr("speicherwerk.private.verify_token", lambda token: Identity("test", token))
    client = TestClient(app)
    auth = lambda who: {"Authorization": "Bearer " + who}
    prefix_a = "/v1/private/workspaces/" + a
    prefix_b = "/v1/private/workspaces/" + b
    assert client.get(prefix_a + "/assets").status_code == 401
    assert client.get(prefix_b + "/assets", headers=auth("alice")).status_code == 404
    assert (
        client.post(
            prefix_a + "/assets", headers=auth("reader"), json={"name": "blocked", "config": CONFIG}
        ).status_code
        == 404
    )
    created = client.post(
        prefix_a + "/assets", headers=auth("alice"), json={"name": "A private", "config": CONFIG}
    )
    assert created.status_code == 201
    revision_path = prefix_a + "/assets/" + created.json()["id"] + "/revisions"
    revision = client.post(
        revision_path, headers=auth("alice"), json={"name": "A private revision", "config": CONFIG}
    )
    assert revision.status_code == 201
    assert revision.json()["revision"] == 2
    assert (
        client.post(
            revision_path, headers=auth("alice"), json={"name": "stale", "config": CONFIG}
        ).status_code
        == 409
    )
    assert len(client.get(prefix_a + "/assets", headers=auth("reader")).json()) == 2
    assert client.get(prefix_b + "/assets", headers=auth("bob")).json() == []
    day = date(2026, 12, 13)
    rows = ["start_utc,end_utc,price_eur_mwh,market_zone"]
    for stamp in market_intervals(day):
        rows.append(f"{stamp.isoformat()},{(stamp + timedelta(minutes=15)).isoformat()},-10,DE-LU")
    csv = "\n".join(rows)
    headers = {**auth("alice"), "content-type": "text/csv"}
    result = client.post(prefix_a + "/imports?day=2026-12-13", headers=headers, content=csv)
    assert result.status_code == 201
    assert result.json()["intervals"] == 96
    assert client.post(prefix_a + "/imports?day=2026-12-13", headers=headers, content=csv).json()[
        "duplicate_import"
    ]
    assert client.get(prefix_b + "/snapshots", headers=auth("bob")).json() == []
    snapshot_id = result.json()["id"]
    run_body = {
        "asset_id": created.json()["id"],
        "snapshot_id": snapshot_id,
        "reserve_soc": "0.10",
        "strategy": "milp",
    }
    run_headers = {**auth("alice"), "Idempotency-Key": uuid4().hex}
    run = client.post(prefix_a + "/runs", headers=run_headers, json=run_body)
    assert run.status_code == 202
    assert (
        client.post(prefix_a + "/runs", headers=run_headers, json=run_body).json()["id"]
        == run.json()["id"]
    )
    assert (
        client.post(
            prefix_a + "/runs", headers=run_headers, json={**run_body, "reserve_soc": "0.3"}
        ).status_code
        == 409
    )
    assert (
        client.get(prefix_b + "/runs/" + run.json()["id"], headers=auth("bob")).status_code == 404
    )
    assert private_work_once()
    completed = client.get(prefix_a + "/runs/" + run.json()["id"], headers=auth("reader")).json()
    assert completed["status"] == "succeeded"
    assert len(completed["result"]["intervals"]) == 96
    export_path = prefix_a + "/runs/" + run.json()["id"] + "/export/csv"
    assert client.get(export_path, headers=auth("reader")).status_code == 403
    assert client.get(export_path, headers=auth("bob")).status_code == 404
    compare = client.get(
        prefix_a + "/compare",
        params={"a": run.json()["id"], "b": run.json()["id"]},
        headers=auth("reader"),
    )
    assert compare.status_code == 200
    assert float(compare.json()["difference_eur"]) == 0
    day2 = day + timedelta(days=1)
    csv2 = "\n".join(
        ["start_utc,end_utc,price_eur_mwh,market_zone"]
        + [
            f"{t.isoformat()},{(t + timedelta(minutes=15)).isoformat()},20,DE-LU"
            for t in market_intervals(day2)
        ]
    )
    source2 = client.post(
        prefix_a + "/imports?day=2026-12-14&allow_export=true", headers=headers, content=csv2
    ).json()["id"]
    request2 = {**run_body, "snapshot_id": source2}
    run2 = client.post(
        prefix_a + "/runs", headers={**auth("alice"), "Idempotency-Key": uuid4().hex}, json=request2
    ).json()["id"]
    assert private_work_once()
    report2 = client.get(prefix_a + f"/runs/{run2}/export/pdf", headers=auth("reader"))
    assert report2.status_code == 200
    assert report2.content.startswith(b"%PDF")
    assert (
        client.get(
            prefix_a + "/compare", params={"a": run.json()["id"], "b": run2}, headers=auth("reader")
        ).status_code
        == 422
    )
    backtest_body = {
        "asset_id": created.json()["id"],
        "snapshot_ids": [snapshot_id, source2],
        "reserve_soc": "0.1",
        "strategy": "milp",
    }
    bt_headers = {**auth("alice"), "Idempotency-Key": uuid4().hex}
    bt = client.post(prefix_a + "/backtests", headers=bt_headers, json=backtest_body)
    assert bt.status_code == 202
    assert (
        client.post(prefix_a + "/backtests", headers=bt_headers, json=backtest_body).json()["id"]
        == bt.json()["id"]
    )
    path = prefix_a + "/backtests/" + bt.json()["id"]
    assert client.get(path, headers=auth("reader")).json()["total_margin_eur"] is None
    assert private_work_once()
    assert client.get(path, headers=auth("reader")).json()["total_margin_eur"] is None
    assert private_work_once()
    aggregate = client.get(path, headers=auth("reader")).json()
    assert aggregate["complete"]
    assert len(aggregate["days"]) == 2
    assert (
        client.get(prefix_b + "/backtests/" + bt.json()["id"], headers=auth("bob")).status_code
        == 404
    )
    with engine.begin() as db:
        db.execute(text("SET LOCAL ROLE sw_m3_runtime"))
        # No workspace context means default deny.
        assert db.execute(text("SELECT count(*) FROM sw_private_assets")).scalar_one() == 0
        db.execute(text("SELECT set_config('sw.workspace_id', :workspace, true)"), {"workspace": b})
        assert db.execute(text("SELECT count(*) FROM sw_private_assets")).scalar_one() == 0


def test_private_signed_token_and_revoked_membership(monkeypatch):
    from datetime import UTC, datetime

    workspace = "signed-" + uuid4().hex
    with Session(engine) as db:
        db.execute(
            text("INSERT INTO sw_workspaces(id,name) VALUES (:id,'Signed')"), {"id": workspace}
        )
        db.execute(
            text("""
            INSERT INTO sw_memberships(workspace_id,issuer,subject,role)
            VALUES (:id,'https://issuer.test','alice','analyst')
        """),
            {"id": workspace},
        )
        db.commit()
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    monkeypatch.setattr(
        "speicherwerk.private.verify_token",
        lambda token: verify_claims(
            token, public_key, issuer="https://issuer.test", audience="api"
        ),
    )
    now = datetime.now(UTC)
    claims = {
        "iss": "https://issuer.test",
        "sub": "alice",
        "aud": "api",
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    valid = jwt.encode(claims, private_key, algorithm="RS256")
    invalid = jwt.encode({**claims, "aud": "other"}, private_key, algorithm="RS256")
    client = TestClient(app)
    path = f"/v1/private/workspaces/{workspace}/assets"
    assert client.get(path, headers={"Authorization": "Bearer " + invalid}).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer " + valid}).status_code == 200
    with Session(engine) as db:
        db.execute(
            text("UPDATE sw_memberships SET revoked_at=now() WHERE workspace_id=:id"),
            {"id": workspace},
        )
        db.commit()
    assert client.get(path, headers={"Authorization": "Bearer " + valid}).status_code == 404


def test_opaque_session_csrf_and_logout():
    workspace = "session-" + uuid4().hex
    with Session(engine) as db, db.begin():
        db.execute(
            text("INSERT INTO sw_workspaces(id,name) VALUES (:id,'Session')"), {"id": workspace}
        )
        db.execute(
            text("""
            INSERT INTO sw_memberships(workspace_id,issuer,subject,role)
            VALUES (:id,'https://issuer.test','session-user','owner')
        """),
            {"id": workspace},
        )
        token, csrf = create_session(db, Identity("https://issuer.test", "session-user"))
    client = TestClient(app)
    client.cookies.set("sw_session", token)
    assert workspace in {w["id"] for w in client.get("/auth/session").json()["workspaces"]}
    assert client.post("/auth/workspaces", json={"name": "second"}).status_code == 403
    made = client.post("/auth/workspaces", headers={"x-csrf-token": csrf}, json={"name": "second"})
    assert made.status_code == 201
    assert client.get("/v1/private/workspaces/" + made.json()["id"] + "/assets").status_code == 200
    path = f"/v1/private/workspaces/{workspace}/assets"
    assert client.get(path).status_code == 200
    assert client.post(path, json={"name": "test", "config": CONFIG}).status_code == 403
    assert (
        client.post(
            path, headers={"x-csrf-token": csrf}, json={"name": "test", "config": CONFIG}
        ).status_code
        == 201
    )
    assert client.post("/auth/logout").status_code == 403
    assert client.post("/auth/logout", headers={"x-csrf-token": csrf}).status_code == 204
    client.cookies.set("sw_session", token)
    assert client.get(path).status_code == 401


def test_invitation_recipient_roles_and_last_owner():
    workspace = "invite-" + uuid4().hex
    issuer = "https://issuer.test"
    with Session(engine) as db, db.begin():
        db.execute(
            text("INSERT INTO sw_workspaces(id,name) VALUES (:id,'Invite')"), {"id": workspace}
        )
        db.execute(
            text("""
            INSERT INTO sw_memberships(workspace_id,issuer,subject,role)
            VALUES (:id,:issuer,'owner-user','owner')
        """),
            {"id": workspace, "issuer": issuer},
        )
        owner_token, owner_csrf = create_session(
            db, Identity(issuer, "owner-user"), "owner@example.org"
        )
        recipient_token, recipient_csrf = create_session(
            db, Identity(issuer, "recipient"), "reader@example.org"
        )
        attacker_token, attacker_csrf = create_session(
            db, Identity(issuer, "attacker"), "wrong@example.org"
        )
    owner, recipient, attacker = TestClient(app), TestClient(app), TestClient(app)
    owner.cookies.set("sw_session", owner_token)
    recipient.cookies.set("sw_session", recipient_token)
    attacker.cookies.set("sw_session", attacker_token)
    prefix = f"/v1/private/workspaces/{workspace}"
    headers = {"x-csrf-token": owner_csrf}
    invitation = owner.post(
        prefix + "/invitations",
        headers=headers,
        json={"email": "reader@example.org", "role": "viewer"},
    )
    assert invitation.status_code == 201
    value = {"invitation_token": invitation.json()["invitation_token"]}
    assert (
        attacker.post(
            "/auth/invitations/accept", headers={"x-csrf-token": attacker_csrf}, json=value
        ).status_code
        == 404
    )
    assert (
        recipient.post(
            "/auth/invitations/accept", headers={"x-csrf-token": recipient_csrf}, json=value
        ).status_code
        == 200
    )
    assert recipient.get(prefix + "/assets").status_code == 200
    assert (
        recipient.post(
            "/auth/invitations/accept", headers={"x-csrf-token": recipient_csrf}, json=value
        ).status_code
        == 404
    )
    assert recipient.get(prefix + "/members").status_code == 403
    assert recipient.get(prefix + "/audit").status_code == 403
    assert (
        owner.post(
            prefix + "/members/revoke",
            headers=headers,
            json={"issuer": issuer, "subject": "owner-user"},
        ).status_code
        == 409
    )
    assert (
        owner.post(
            prefix + "/members/revoke",
            headers=headers,
            json={"issuer": issuer, "subject": "recipient"},
        ).status_code
        == 200
    )
    assert recipient.get(prefix + "/assets").status_code == 404
    audit = owner.get(prefix + "/audit")
    assert audit.status_code == 200
    assert any(event["action"] == "POST" for event in audit.json())
    assert "reader@example.org" not in audit.text
