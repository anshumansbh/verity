"""Encrypted credential storage (ADR-0009). Only integrations and the model gateway may
request plaintext (enforced by import contracts as those modules arrive)."""

from verity.credentials.crypto import Keyring, generate_key
from verity.credentials.service import CredentialInfo, CredentialVault

__all__ = ["CredentialInfo", "CredentialVault", "Keyring", "generate_key"]
