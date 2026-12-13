"""Validate complete 15-minute market days before accepting a CSV snapshot."""

import csv
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from .calendar import market_intervals

FIELDS = ("start_utc", "end_utc", "price_eur_mwh", "market_zone")
MAX_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class ImportedDay:
    day: date
    rows: tuple[tuple[datetime, Decimal], ...]
    duplicates: int
    checksum: str


def parse_market_csv(content: bytes, day: date) -> ImportedDay:
    if len(content) > MAX_BYTES:
        raise ValueError("CSV exceeds 5 MiB")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV must be UTF-8") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError("invalid CSV columns")
    rows: dict[datetime, Decimal] = {}
    duplicates = 0
    try:
        for line, row in enumerate(reader, start=2):
            if line > 100001:
                raise ValueError("CSV exceeds 100000 rows")
            try:
                start = datetime.fromisoformat(row["start_utc"])
                end = datetime.fromisoformat(row["end_utc"])
                value = Decimal(row["price_eur_mwh"])
                if start.utcoffset() != timedelta(0) or end.utcoffset() != timedelta(0):
                    raise ValueError("timestamps must be UTC")
                if end - start != timedelta(minutes=15) or row["market_zone"] != "DE-LU":
                    raise ValueError("invalid duration or market zone")
                exponent = value.as_tuple().exponent
                if (
                    not value.is_finite()
                    or not isinstance(exponent, int)
                    or exponent < -6
                    or abs(value) >= Decimal(100000000000000)
                ):
                    raise ValueError("invalid price precision or magnitude")
                start = start.astimezone(UTC)
            except (ValueError, TypeError, KeyError, InvalidOperation) as exc:
                raise ValueError(f"row {line}: invalid interval: {exc}") from exc
            if start in rows:
                if rows[start] != value:
                    raise ValueError(f"row {line}: conflicting duplicate")
                duplicates += 1
            else:
                rows[start] = value
    except csv.Error as exc:
        raise ValueError(f"invalid CSV: {exc}") from exc
    expected = market_intervals(day)
    if tuple(sorted(rows)) != expected:
        raise ValueError("market day has missing or extra intervals")
    ordered = tuple((stamp, rows[stamp]) for stamp in expected)
    canonical = "\n".join(f"{stamp.isoformat()},{value.normalize()}" for stamp, value in ordered)
    return ImportedDay(day, ordered, duplicates, sha256(canonical.encode()).hexdigest())
