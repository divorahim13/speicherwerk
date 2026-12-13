"""Worker for workspace-isolated optimization runs."""

import json
import logging
import threading
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .domain import Battery
from .strategies import idle, optimize, rule_based

log = logging.getLogger(__name__)


def set_workspace(db: Session, workspace: str) -> None:
    db.execute(text("SET LOCAL ROLE sw_m3_runtime"))
    db.execute(
        text("SELECT set_config('sw.workspace_id', :workspace, true)"), {"workspace": workspace}
    )


def _heartbeat(workspace: str, run_id: str, attempt: int, stop: threading.Event) -> None:
    from .local import engine

    while not stop.wait(15):
        try:
            with Session(engine) as db, db.begin():
                set_workspace(db, workspace)
                changed = db.execute(
                    text("""
                    UPDATE sw_private_runs SET lease_until=now()+interval '60 seconds'
                    WHERE workspace_id=:workspace AND id=:id AND attempt=:attempt
                      AND status='running' AND lease_until>now() RETURNING id
                """),
                    {"workspace": workspace, "id": run_id, "attempt": attempt},
                ).scalar_one_or_none()
                if changed is None:
                    return
        except SQLAlchemyError:
            log.exception("private worker lease renewal failed")
            return


def format_run_payload(values: Sequence[Any], outcome: Any) -> dict[str, Any] | None:
    """Build the canonical JSON result payload for completed optimization runs."""
    if not (outcome.report and outcome.dispatch):
        return None
    return {
        "margin_eur": str(outcome.report.margin_eur),
        "sales_eur": str(outcome.report.sales_eur),
        "purchase_eur": str(outcome.report.purchase_eur),
        "degradation_eur": str(outcome.report.degradation_eur),
        "solver_version": outcome.solver_version,
        "gap": outcome.gap,
        "intervals": [
            {
                "time": value.start_utc.isoformat(),
                **{key: str(value_) for key, value_ in asdict(item).items()},
                "charge_kw": str(action.charge_kw),
                "discharge_kw": str(action.discharge_kw),
            }
            for value, item, action in zip(
                values, outcome.report.intervals, outcome.dispatch, strict=True
            )
        ],
    }


def private_work_once() -> bool:
    from .local import engine

    with Session(engine) as db, db.begin():
        job = (
            db.execute(
                text("""
            SELECT workspace_id,id FROM sw_claim_private_job()
        """)
            )
            .mappings()
            .one_or_none()
        )
        if job is None:
            return False
        workspace, run_id = job["workspace_id"], job["id"]
        set_workspace(db, workspace)
        row = (
            db.execute(
                text("""
            SELECT * FROM sw_private_runs WHERE id=:id FOR UPDATE
        """),
                {"id": run_id},
            )
            .mappings()
            .one()
        )
        if row["status"] == "cancel_requested":
            db.execute(
                text("UPDATE sw_private_runs SET status='cancelled' WHERE id=:id"), {"id": run_id}
            )
            return True
        attempt = row["attempt"] + 1
        db.execute(
            text("""
            UPDATE sw_private_runs SET status='running',attempt=:attempt,
                lease_until=now()+interval '60 seconds' WHERE id=:id
        """),
            {"attempt": attempt, "id": run_id},
        )
        config = db.execute(
            text("SELECT config FROM sw_private_assets WHERE id=:id"), {"id": row["asset_id"]}
        ).scalar_one()
        values = db.execute(
            text("""
            SELECT start_utc,price_eur_mwh FROM sw_private_prices
            WHERE snapshot_id=:id ORDER BY start_utc
        """),
            {"id": row["snapshot_id"]},
        ).all()
        battery_config = {key: Decimal(value) for key, value in config.items()}
        battery_config["reserve_soc"] = row["reserve_soc"]
        battery = Battery(**battery_config)
        strategy = row["strategy"]
    stop = threading.Event()
    heartbeat = threading.Thread(
        target=_heartbeat, args=(workspace, run_id, attempt, stop), daemon=True
    )
    heartbeat.start()
    try:
        prices = tuple(value.price_eur_mwh for value in values)
        outcome = {"milp": optimize, "idle": idle, "rule_based": rule_based}[strategy](
            battery, prices
        )
        payload = format_run_payload(values, outcome)
        status = {"limit_reached": "timed_out"}.get(outcome.status, outcome.status)
        message = outcome.message
    except OSError as exc:
        status, payload, message = "temporary_failure", None, str(exc)[:1000]
    except (ArithmeticError, ValueError, TypeError, RuntimeError) as exc:
        status, payload, message = "failed", None, str(exc)[:1000]
    finally:
        stop.set()
        heartbeat.join()
    with Session(engine) as db, db.begin():
        set_workspace(db, workspace)
        current = db.execute(
            text("""
            SELECT status FROM sw_private_runs WHERE id=:id AND attempt=:attempt
            AND lease_until>now() FOR UPDATE
        """),
            {"id": run_id, "attempt": attempt},
        ).scalar_one_or_none()
        if current == "cancel_requested":
            db.execute(
                text("UPDATE sw_private_runs SET status='cancelled' WHERE id=:id"), {"id": run_id}
            )
        elif current == "running":
            if status == "temporary_failure" and attempt < 3:
                ready = datetime.now(UTC) + timedelta(seconds=5 if attempt == 1 else 30)
                db.execute(
                    text("""
                    UPDATE sw_private_runs SET status='queued',available_at=:ready,message=:message
                    WHERE id=:id
                """),
                    {"id": run_id, "ready": ready, "message": message},
                )
            else:
                status = "failed" if status == "temporary_failure" else status
                db.execute(
                    text("""
                    UPDATE sw_private_runs SET status=:status,result=CAST(:result AS jsonb),
                           message=:message WHERE id=:id
                """),
                    {
                        "id": run_id,
                        "status": status,
                        "result": json.dumps(payload),
                        "message": message,
                    },
                )
    return True
