"""Restore a synthetic local database and compare all public-table contents.

Run only while writers are stopped. The random drill key is deliberately ephemeral.
"""

import argparse
import re
import uuid
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text

from speicherwerk.backup import backup_local, restore_local


def fingerprint(database: str) -> dict[str, tuple[int, str]]:
    engine = create_engine(f"postgresql+psycopg://swlocal@127.0.0.1:55432/{database}")
    with engine.connect() as connection:
        tables = connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
        ).scalars()
        result = {}
        for name in tables:
            if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
                raise ValueError("unexpected table name")
            row = connection.execute(
                text(
                    f'''SELECT count(*), md5(coalesce(string_agg(row_to_json(t)::text, E'\\n'
                    ORDER BY row_to_json(t)::text), '')) FROM "{name}" AS t'''
                )
            ).one()
            result[name] = (row[0], row[1])
    engine.dispose()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"sw_[a-z0-9_]+", args.source):
        parser.error("source must be a dedicated sw_ local synthetic database")
    destination = "sw_drill_" + uuid.uuid4().hex[:12]
    key = Fernet.generate_key()
    before = fingerprint(args.source)
    backup_local(args.pg_bin, args.output, key, args.source)
    restore_local(args.pg_bin, args.output, key, destination)
    after = fingerprint(destination)
    if before != after:
        raise SystemExit("FAIL: table fingerprints differ")
    print(f"PASS: {len(before)} tables match in fresh database {destination}")
    for table, (count, _) in before.items():
        print(f"{table}: {count} rows")
    print(f"Encrypted file: {args.output.stat().st_size} bytes; drill key discarded on exit")
