"""Envelope encryption with AES-256-GCM.

Each secret gets a fresh 256-bit data key (DEK). The secret is encrypted with the DEK;
the DEK is encrypted ("wrapped") with the key-encryption key (KEK) identified by
``kek_id``. Both encryptions bind the same associated data (row id, owner, kind), so a
ciphertext or wrapped DEK copied to another row fails authentication.
"""

import base64
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from verity.kernel.errors import ConfigurationError

NONCE_BYTES = 12
KEY_BYTES = 32


class DecryptionError(Exception):
    """Ciphertext, wrapped key or associated data don't match (tampering or wrong key)."""


def generate_key() -> str:
    """A new KEK, base64url-encoded without padding."""
    return base64.urlsafe_b64encode(os.urandom(KEY_BYTES)).rstrip(b"=").decode()


@dataclass(frozen=True)
class Sealed:
    ciphertext: bytes
    nonce: bytes
    wrapped_dek: bytes  # nonce || AES-GCM(KEK, DEK)
    kek_id: str


class Keyring:
    def __init__(self, active_id: str, keys: dict[str, bytes]) -> None:
        if active_id not in keys:
            raise ConfigurationError("active vault key id has no key")
        if any(len(k) != KEY_BYTES for k in keys.values()):
            raise ConfigurationError("vault keys must be 32 bytes")
        self.active_id = active_id
        self._keys = dict(keys)

    def _kek(self, kek_id: str) -> AESGCM:
        try:
            return AESGCM(self._keys[kek_id])
        except KeyError:
            raise DecryptionError(f"unknown key id {kek_id!r}") from None

    def _wrap(self, dek: bytes, aad: bytes) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        return nonce + self._kek(self.active_id).encrypt(nonce, dek, b"dek|" + aad)

    def _unwrap(self, wrapped: bytes, kek_id: str, aad: bytes) -> bytes:
        try:
            return self._kek(kek_id).decrypt(
                wrapped[:NONCE_BYTES], wrapped[NONCE_BYTES:], b"dek|" + aad
            )
        except InvalidTag:
            raise DecryptionError("data key failed authentication") from None

    def seal(self, plaintext: bytes, aad: bytes) -> Sealed:
        dek = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = AESGCM(dek).encrypt(nonce, plaintext, aad)
        return Sealed(ciphertext, nonce, self._wrap(dek, aad), self.active_id)

    def open(self, sealed: Sealed, aad: bytes) -> bytes:
        dek = self._unwrap(sealed.wrapped_dek, sealed.kek_id, aad)
        try:
            return AESGCM(dek).decrypt(sealed.nonce, sealed.ciphertext, aad)
        except InvalidTag:
            raise DecryptionError("ciphertext failed authentication") from None

    def rewrap(self, sealed: Sealed, aad: bytes) -> Sealed:
        """Re-encrypt only the DEK under the active KEK; the payload is untouched."""
        dek = self._unwrap(sealed.wrapped_dek, sealed.kek_id, aad)
        return Sealed(sealed.ciphertext, sealed.nonce, self._wrap(dek, aad), self.active_id)
