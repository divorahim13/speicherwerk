"""Local synthetic-only persistence. Authentication is planned for M3."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def normalize_db_url(raw: str) -> str:
    """Ensure SQLAlchemy uses the psycopg3 driver for standard postgresql:// URIs."""
    if raw.startswith("postgresql://"):
        return "postgresql+psycopg://" + raw[len("postgresql://") :]
    if raw.startswith("postgres://"):
        return "postgresql+psycopg://" + raw[len("postgres://") :]
    return raw


def new_id() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class AssetRevision(Base):
    __tablename__ = "asset_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    asset_id: Mapped[str] = mapped_column(String(36), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    config: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (UniqueConstraint("asset_id", "revision"),)


class Snapshot(Base):
    __tablename__ = "snapshots"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)


class Price(Base):
    __tablename__ = "prices"
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("snapshots.id"), primary_key=True)
    start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    eur_mwh: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)


class Telemetry(Base):
    __tablename__ = "telemetry"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    soc_percent: Mapped[Decimal] = mapped_column(Numeric(15, 6), nullable=False)
    power_kw: Mapped[Decimal] = mapped_column(Numeric(15, 6), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="simulated")
    asset_id: Mapped[str] = mapped_column(String(64), nullable=False, default="virtual-battery-01")
    voltage_v: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    current_a: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    asset_revision_id: Mapped[str] = mapped_column(ForeignKey("asset_revisions.id"), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("snapshots.id"), nullable=False)
    reserve_soc: Mapped[Decimal] = mapped_column(Numeric(12, 8), nullable=False)
    strategy: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="queued")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    message: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
