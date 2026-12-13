from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class VastAIEncryptionError(Exception):
    """Base exception for Vast.ai credential-encryption failures."""


class VastAIEncryptionNotConfigured(VastAIEncryptionError):
    """The required dedicated encryption key is missing or malformed."""


class VastAICredentialNeedsReconnect(VastAIEncryptionError):
    """Stored ciphertext cannot be decrypted with the configured key."""


def _get_fernet():
    key = getattr(settings, "VAST_AI_ENCRYPTION_KEY", "")
    if not key:
        raise VastAIEncryptionNotConfigured(
            "Vast.ai token encryption is not configured on this server."
        )

    try:
        return Fernet(key.encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise VastAIEncryptionNotConfigured(
            "The configured Vast.ai encryption key is invalid."
        ) from exc


def encrypt_api_token(plaintext: str) -> str:
    if not isinstance(plaintext, str) or not plaintext.strip():
        raise ValueError("A non-empty Vast.ai API token is required.")

    cipher = _get_fernet()
    return cipher.encrypt(plaintext.strip().encode("utf-8")).decode("ascii")


def decrypt_api_token(ciphertext: str) -> str:
    if not isinstance(ciphertext, str) or not ciphertext:
        raise ValueError("No valid Vast.ai API token is stored.")

    cipher = _get_fernet()

    try:
        encrypted = ciphertext.encode("ascii")
        return cipher.decrypt(encrypted).decode("utf-8")

    except (InvalidToken, UnicodeError, ValueError) as exc:
        raise VastAICredentialNeedsReconnect(
            "The stored Vast.ai token cannot be decrypted. Reconnect your account."
        ) from exc
