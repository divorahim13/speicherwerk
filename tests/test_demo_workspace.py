"""Verify optional pre-filled demo workspace provisioning vs empty custom workspace creation."""

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from speicherwerk.auth import create_session
from speicherwerk.identity import Identity
from speicherwerk.local import app, engine


def test_create_prefilled_demo_and_custom_empty_workspaces():
    subject = "demo-opt-" + uuid4().hex[:8]
    with Session(engine) as db, db.begin():
        token, csrf = create_session(db, Identity("https://issuer.test", subject))

    client = TestClient(app)
    client.cookies.set("sw_session", token)
    headers = {"x-csrf-token": csrf}

    # Option 1: Pre-filled demo workspace
    demo_res = client.post(
        "/auth/workspaces",
        headers=headers,
        json={"name": "Demo Workspace (Pre-filled)", "seed_demo": True},
    )
    assert demo_res.status_code == 201
    demo_id = demo_res.json()["id"]

    assets = client.get(f"/v1/private/workspaces/{demo_id}/assets").json()
    snapshots = client.get(f"/v1/private/workspaces/{demo_id}/snapshots").json()
    runs = client.get(f"/v1/private/workspaces/{demo_id}/runs").json()
    assert len(assets) == 1
    assert assets[0]["name"] == "Standard-Speicher 100 kWh"
    assert len(snapshots) == 2
    assert all(s["allow_export"] is True for s in snapshots)
    assert len(runs) == 3
    assert all(r["status"] == "succeeded" for r in runs)
    backtests = client.get(f"/v1/private/workspaces/{demo_id}/backtests").json()
    assert len(backtests) == 1
    bt_detail = client.get(
        f"/v1/private/workspaces/{demo_id}/backtests/{backtests[0]['id']}"
    ).json()
    assert bt_detail["complete"] is True
    assert len(bt_detail["days"]) == 2

    cmp_res = client.get(
        f"/v1/private/workspaces/{demo_id}/compare?a={runs[0]['id']}&b={runs[1]['id']}"
    )
    assert cmp_res.status_code == 200
    pdf_res = client.get(f"/v1/private/workspaces/{demo_id}/runs/{runs[0]['id']}/export/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.content.startswith(b"%PDF-")

    # Option 2: User-created empty custom workspace
    custom_res = client.post(
        "/auth/workspaces",
        headers=headers,
        json={"name": "Custom Empty Workspace", "seed_demo": False},
    )
    assert custom_res.status_code == 201
    custom_id = custom_res.json()["id"]
    assert client.get(f"/v1/private/workspaces/{custom_id}/assets").json() == []
    assert client.get(f"/v1/private/workspaces/{custom_id}/snapshots").json() == []
    assert client.get(f"/v1/private/workspaces/{custom_id}/runs").json() == []

    # Clean up test workspaces
    with Session(engine) as db, db.begin():
        for ws_id in (demo_id, custom_id):
            db.execute(text("SELECT set_config('sw.workspace_id', :w, true)"), {"w": ws_id})
            for tbl in (
                "sw_backtest_days",
                "sw_backtests",
                "sw_private_runs",
                "sw_private_prices",
                "sw_private_snapshots",
                "sw_private_assets",
                "sw_invitations",
                "sw_audit_events",
                "sw_memberships",
            ):
                db.execute(text(f"DELETE FROM {tbl} WHERE workspace_id=:w"), {"w": ws_id})
            db.execute(text("DELETE FROM sw_workspaces WHERE id=:w"), {"w": ws_id})
        db.execute(text("DELETE FROM sw_web_sessions WHERE subject=:s"), {"s": subject})
