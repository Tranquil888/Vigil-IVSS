"""Optional encryption-at-rest wrapper for embedding blobs."""

from __future__ import annotations

from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

_MAGIC = b"VGENC1:"


class EmbeddingCipherError(RuntimeError):
    pass


class EmbeddingCipher:
    """Fernet encryption with the key stored in the platform secret vault."""

    KEY_NAME = "embeddings.key"

    def __init__(self, secret_store) -> None:
        self._store = secret_store
        value = secret_store.get(self.KEY_NAME)
        if not value:
            value = Fernet.generate_key().decode("ascii")
            secret_store.set(self.KEY_NAME, value)
        try:
            self._fernet = Fernet(value.encode("ascii"))
        except Exception as err:
            raise EmbeddingCipherError(
                "embedding encryption key is invalid: %s" % err
            ) from err

    def encrypt(self, blob: bytes) -> bytes:
        return _MAGIC + self._fernet.encrypt(bytes(blob))

    def decrypt(self, blob: bytes) -> bytes:
        data = bytes(blob)
        if not data.startswith(_MAGIC):
            # Plaintext rows written before encryption was enabled stay
            # readable; new rows use the encrypted envelope.
            return data
        try:
            return self._fernet.decrypt(data[len(_MAGIC) :])
        except InvalidToken as err:
            raise EmbeddingCipherError(
                "could not decrypt stored embedding (wrong key?)"
            ) from err

    @staticmethod
    def is_encrypted(blob: bytes) -> bool:
        return bytes(blob).startswith(_MAGIC)
