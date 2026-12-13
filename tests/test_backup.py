import pytest
from cryptography.fernet import Fernet

from speicherwerk.backup import decrypt_dump, encrypt_dump


def test_backup_encrypts_and_authenticates():
    key = Fernet.generate_key()
    raw = b"PGDMP" + b"synthetic telemetry" * 20
    encrypted = encrypt_dump(raw, key)
    assert raw not in encrypted
    assert decrypt_dump(encrypted, key) == raw
    with pytest.raises(ValueError, match="incorrect key or corrupted"):
        decrypt_dump(encrypted, Fernet.generate_key())
    damaged = encrypted[:-2] + b"xx"
    with pytest.raises(ValueError):
        decrypt_dump(damaged, key)
    with pytest.raises(ValueError, match="PostgreSQL"):
        encrypt_dump(b"not a database backup", key)
