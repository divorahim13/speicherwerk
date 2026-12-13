"""Authenticated encryption for local PostgreSQL backup drills."""

import os
import re
import subprocess
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


def encrypt_dump(dump: bytes, key: bytes) -> bytes:
    if not dump.startswith(b"PGDMP"):
        raise ValueError("expected a PostgreSQL custom dump")
    return Fernet(key).encrypt(dump)


def decrypt_dump(ciphertext: bytes, key: bytes) -> bytes:
    try:
        plain = Fernet(key).decrypt(ciphertext)
    except InvalidToken as exc:
        raise ValueError("incorrect key or corrupted backup") from exc
    if not plain.startswith(b"PGDMP"):
        raise ValueError("decrypted data is not a PostgreSQL dump")
    return plain


def backup_local(pg_bin: Path, target: Path, key: bytes, database: str = "postgres") -> None:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", database):
        raise ValueError("invalid local database name")
    command = [
        str(pg_bin / "pg_dump.exe"),
        "-h",
        "127.0.0.1",
        "-p",
        "55432",
        "-U",
        "swlocal",
        "-d",
        database,
        "-Fc",
    ]
    data = subprocess.run(command, check=True, capture_output=True, timeout=120).stdout
    encrypted = encrypt_dump(data, key)
    # Exclusive creation protects existing files from accidental replacement.
    with target.open("xb") as output:
        output.write(encrypted)


def restore_local(pg_bin: Path, encrypted_file: Path, key: bytes, database: str) -> None:
    if not re.fullmatch(r"sw_drill_[a-z0-9_]+", database):
        raise ValueError("restore target must be a dedicated sw_drill_ database")
    plain = decrypt_dump(encrypted_file.read_bytes(), key)
    base = ["-h", "127.0.0.1", "-p", "55432", "-U", "swlocal"]
    # Creating a fresh database fails if a target exists, preventing overwrite.
    subprocess.run(
        [str(pg_bin / "createdb.exe"), *base, database], check=True, capture_output=True, timeout=30
    )
    subprocess.run(
        [str(pg_bin / "pg_restore.exe"), *base, "-d", database, "--no-owner", "--exit-on-error"],
        input=plain,
        check=True,
        capture_output=True,
        timeout=120,
    )


def backup_key_from_environment() -> bytes:
    key = os.environ.get("SPEICHERWERK_BACKUP_KEY")
    if not key:
        raise ValueError("SPEICHERWERK_BACKUP_KEY is required")
    return key.encode("ascii")
