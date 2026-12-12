from django.conf import settings
from django.db import models

from .services.security import encrypt_api_token, decrypt_api_token


class VastAIConnection(models.Model):
    """Encrypted Vast.ai API credential for one platform user.

    No Vast.ai machine, earnings, invoice, or account response data is
    persisted by this model.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="vast_ai_connection",
    )
    api_token_ciphertext = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_validated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Vast.ai connection"
        verbose_name_plural = "Vast.ai connections"

    def __str__(self):
        return f"Vast.ai connection for user {self.user_id}"

    @property
    def has_stored_token(self):
        return bool(self.api_token_ciphertext)

    def set_api_token(self, plaintext: str) -> None:
        # Deliberately does not decrypt the previous ciphertext. This permits
        # replacing a credential after VAST_AI_ENCRYPTION_KEY was regenerated.
        self.api_token_ciphertext = encrypt_api_token(plaintext)

    def get_api_token(self) -> str:
        return decrypt_api_token(self.api_token_ciphertext)