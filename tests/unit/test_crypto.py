import base64

import pytest

from verity.credentials import Keyring, generate_key
from verity.credentials.crypto import DecryptionError, Sealed
from verity.kernel import ConfigurationError


def _key(encoded: str) -> bytes:
    return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))


@pytest.fixture
def keyring() -> Keyring:
    return Keyring("k1", {"k1": _key(generate_key())})


def test_round_trip_and_ciphertext_hides_plaintext(keyring: Keyring) -> None:
    secret = b"refresh-token-value-123"
    sealed = keyring.seal(secret, b"row-1|connection:a|oauth")
    assert secret not in sealed.ciphertext
    assert keyring.open(sealed, b"row-1|connection:a|oauth") == secret


def test_each_seal_uses_a_new_data_key(keyring: Keyring) -> None:
    a = keyring.seal(b"same", b"aad")
    b = keyring.seal(b"same", b"aad")
    assert a.ciphertext != b.ciphertext
    assert a.wrapped_dek != b.wrapped_dek


def test_moving_ciphertext_to_another_row_fails(keyring: Keyring) -> None:
    sealed = keyring.seal(b"secret", b"row-1|owner|kind")
    with pytest.raises(DecryptionError):
        keyring.open(sealed, b"row-2|owner|kind")


def test_tampered_ciphertext_fails(keyring: Keyring) -> None:
    sealed = keyring.seal(b"secret", b"aad")
    flipped = bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:]
    with pytest.raises(DecryptionError):
        keyring.open(Sealed(flipped, sealed.nonce, sealed.wrapped_dek, sealed.kek_id), b"aad")


def test_rotation_rewraps_without_touching_payload() -> None:
    k1, k2 = _key(generate_key()), _key(generate_key())
    old = Keyring("k1", {"k1": k1})
    sealed = old.seal(b"secret", b"aad")
    new = Keyring("k2", {"k1": k1, "k2": k2})
    rewrapped = new.rewrap(sealed, b"aad")
    assert rewrapped.kek_id == "k2"
    assert rewrapped.ciphertext == sealed.ciphertext
    assert Keyring("k2", {"k2": k2}).open(rewrapped, b"aad") == b"secret"
    with pytest.raises(DecryptionError, match="unknown key id"):
        Keyring("k2", {"k2": k2}).open(sealed, b"aad")


def test_keyring_validates_keys() -> None:
    with pytest.raises(ConfigurationError):
        Keyring("missing", {"k1": bytes(32)})
    with pytest.raises(ConfigurationError):
        Keyring("k1", {"k1": b"short"})
