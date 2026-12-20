"""Key derivation and at-rest encryption for secrets (broker tokens, API keys).

All keys are derived from FIREPLAN_SECRET_KEY with HKDF, one per purpose, so the same
master secret never directly keys two different mechanisms.
"""

from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def derive_key(master_secret: str, purpose: str, length: int = 32) -> bytes:
    hkdf = HKDF(algorithm=SHA256(), length=length, salt=None, info=f"fireplan/{purpose}".encode())
    return hkdf.derive(master_secret.encode())


class DecryptionError(Exception):
    pass


class SecretBox:
    """Encrypts short secrets for storage. Ciphertexts are url-safe strings."""

    PURPOSE = "secrets/v1"

    def __init__(self, master_secret: str) -> None:
        key = base64.urlsafe_b64encode(derive_key(master_secret, self.PURPOSE))
        self._fernet = Fernet(key)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode()).decode()
        except InvalidToken as exc:
            raise DecryptionError("secret could not be decrypted (wrong key?)") from exc
