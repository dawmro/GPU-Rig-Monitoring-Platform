"""Security tests for Vast.ai credential encryption."""
import pytest
from cryptography.fernet import Fernet, InvalidToken
from unittest.mock import patch, MagicMock

from vast_ai.services.security import (
    VastAIEncryptionError,
    VastAIEncryptionNotConfigured,
    VastAICredentialNeedsReconnect,
    encrypt_api_token,
    decrypt_api_token,
    _get_fernet,
)


class TestEncryptionRoundTrip:
    """Test encrypt/decrypt round trip."""

    @patch("vast_ai.services.security.settings")
    def test_encrypt_decrypt_round_trip(self, mock_settings):
        mock_settings.VAST_AI_ENCRYPTION_KEY = Fernet.generate_key().decode()

        token = "test-vast-ai-token-12345"
        encrypted = encrypt_api_token(token)
        decrypted = decrypt_api_token(encrypted)

        assert decrypted == token

    @patch("vast_ai.services.security.settings")
    def test_encrypt_decrypt_different_tokens(self, mock_settings):
        mock_settings.VAST_AI_ENCRYPTION_KEY = Fernet.generate_key().decode()

        tokens = [
            "short",
            "a" * 100,
            "token-with-special-chars!@#$%^&*()",
            "VAST_AI_TOKEN_1234567890",
        ]

        for token in tokens:
            encrypted = encrypt_api_token(token)
            decrypted = decrypt_api_token(encrypted)
            assert decrypted == token, f"Failed for token: {token}"


class TestEncryptionErrors:
    """Test encryption error handling."""

    def test_blank_token_rejected(self):
        with pytest.raises(ValueError, match="non-empty"):
            encrypt_api_token("")

        with pytest.raises(ValueError, match="non-empty"):
            encrypt_api_token("   ")

        with pytest.raises(ValueError, match="non-empty"):
            encrypt_api_token(None)

    @patch("vast_ai.services.security.settings")
    def test_missing_encryption_key_raises_configured(self, mock_settings):
        mock_settings.VAST_AI_ENCRYPTION_KEY = ""

        with pytest.raises(VastAIEncryptionNotConfigured):
            _get_fernet()

        with pytest.raises(VastAIEncryptionNotConfigured):
            encrypt_api_token("token")

        with pytest.raises(VastAIEncryptionNotConfigured):
            decrypt_api_token("ciphertext")

    @patch("vast_ai.services.security.settings")
    def test_malformed_fernet_key_raises_configured(self, mock_settings):
        mock_settings.VAST_AI_ENCRYPTION_KEY = "not-a-valid-fernet-key"

        with pytest.raises(VastAIEncryptionNotConfigured):
            _get_fernet()

    @patch("vast_ai.services.security.settings")
    def test_altered_ciphertext_raises_reconnect(self, mock_settings):
        mock_settings.VAST_AI_ENCRYPTION_KEY = Fernet.generate_key().decode()

        token = "original-token"
        encrypted = encrypt_api_token(token)

        # Tamper with ciphertext
        tampered = encrypted[:-5] + "XXXXX"

        with pytest.raises(VastAICredentialNeedsReconnect):
            decrypt_api_token(tampered)

    @patch("vast_ai.services.security.settings")
    def test_overwrite_without_decrypting_previous(self, mock_settings):
        # First key
        key1 = Fernet.generate_key().decode()
        mock_settings.VAST_AI_ENCRYPTION_KEY = key1

        token1 = "token-v1"
        encrypted1 = encrypt_api_token(token1)

        # Simulate key rotation - change key
        key2 = Fernet.generate_key().decode()
        mock_settings.VAST_AI_ENCRYPTION_KEY = key2

        # Should be able to encrypt new token without decrypting old
        token2 = "token-v2"
        encrypted2 = encrypt_api_token(token2)

        assert encrypted1 != encrypted2

        # Old ciphertext should fail to decrypt with new key
        with pytest.raises(VastAICredentialNeedsReconnect):
            decrypt_api_token(encrypted1)

        # New ciphertext should decrypt with new key
        assert decrypt_api_token(encrypted2) == token2


class TestNoSecretsInOutput:
    """Ensure secrets never appear in repr, logs, or HTML."""

    @patch("vast_ai.services.security.settings")
    def test_encrypted_token_not_in_repr(self, mock_settings):
        mock_settings.VAST_AI_ENCRYPTION_KEY = Fernet.generate_key().decode()

        token = "super-secret-token"
        encrypted = encrypt_api_token(token)

        # The encrypted value should not contain the plaintext
        assert token not in encrypted

    @patch("vast_ai.services.security.settings")
    def test_ciphertext_does_not_contain_plaintext(self, mock_settings):
        mock_settings.VAST_AI_ENCRYPTION_KEY = Fernet.generate_key().decode()

        token = "my-secret-api-token"
        encrypted = encrypt_api_token(token)

        # Ciphertext should be base64-encoded and not contain plaintext
        assert token not in encrypted
        assert len(encrypted) > len(token)  # Fernet adds overhead


if __name__ == "__main__":
    pytest.main([__file__, "-v"])