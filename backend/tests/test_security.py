from __future__ import annotations

import json

import pytest
from fireplan.cli import main
from fireplan.security.crypto import DecryptionError, SecretBox, derive_key
from fireplan.security.passwords import hash_password, verify_password

SECRET = "s" * 40


def test_secret_box_round_trip() -> None:
    box = SecretBox(SECRET)
    ciphertext = box.encrypt("ibkr-flex-token")
    assert "ibkr-flex-token" not in ciphertext
    assert box.decrypt(ciphertext) == "ibkr-flex-token"


def test_secret_box_rejects_wrong_key() -> None:
    ciphertext = SecretBox(SECRET).encrypt("x")
    with pytest.raises(DecryptionError):
        SecretBox("t" * 40).decrypt(ciphertext)


def test_derived_keys_differ_per_purpose() -> None:
    assert derive_key(SECRET, "a") != derive_key(SECRET, "b")


def test_password_hashing() -> None:
    hashed = hash_password("hunter2hunter2")
    assert verify_password(hashed, "hunter2hunter2")
    assert not verify_password(hashed, "nope")
    assert not verify_password(None, "anything")


def test_export_openapi(capsys: pytest.CaptureFixture[str]) -> None:
    main(["export-openapi"])
    schema = json.loads(capsys.readouterr().out)
    assert "/api/people" in schema["paths"]
    assert "/api/auth/callback/{provider}" in schema["paths"]
