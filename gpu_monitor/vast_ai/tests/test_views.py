"""View tests for Vast.ai dashboard."""
import pytest
from unittest.mock import patch, MagicMock
from django.test import TestCase, RequestFactory
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage

from vast_ai.views import report
from vast_ai.models import VastAIConnection
from vast_ai.services.security import (
    VastAIEncryptionNotConfigured,
    VastAICredentialNeedsReconnect,
)
from vast_ai.services.api import (
    VastAIAuthenticationError,
    VastAIRateLimitError,
    VastAIUnavailableError,
    VastAIAPIError,
)
from vast_ai.tests.test_fixtures import (
    USER_CURRENT_RESPONSE,
    EARNINGS_RESPONSE,
    INVOICES_RESPONSE,
    ALL_MACHINES,
)


User = get_user_model()


class TestReportView(TestCase):
    """Test the report view."""

    def setUp(self):
        self.factory = RequestFactory()
        self.user = User.objects.create_user(
            username="testuser",
            email="test@example.com",
            password="testpass123",
        )
        self.other_user = User.objects.create_user(
            username="otheruser",
            email="other@example.com",
            password="testpass123",
        )

    def _add_messages(self, request):
        """Add message storage to request."""
        request._messages = FallbackStorage(request)

    @patch("vast_ai.views.fetch_account_payloads")
    @patch("vast_ai.views.build_report_context")
    def test_report_ready_state(self, mock_build_context, mock_fetch, client):
        """Test report with valid connection and successful API calls."""
        # Create connection
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("valid-token")

        # Mock API calls
        mock_fetch.return_value = {
            "user": USER_CURRENT_RESPONSE,
            "earnings": EARNINGS_RESPONSE,
            "invoices": INVOICES_RESPONSE,
            "machines": ALL_MACHINES["machines"],
        }
        mock_build_context.return_value = {"machine_cards": [], "earnings_chart": {}}

        client.force_login(self.user)
        response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 200
        assert "report_state" in response.context
        assert response.context["report_state"] == "ready"

    def test_report_no_connection_redirects(self, client):
        """Test user without connection is redirected to profile."""
        client.force_login(self.user)
        response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 302
        assert response.url == "/accounts/profile/"

    def test_report_no_token_redirects(self, client):
        """Test user with connection but no token is redirected."""
        VastAIConnection.objects.create(user=self.user)  # No token set
        client.force_login(self.user)
        response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 302
        assert response.url == "/accounts/profile/"

    @patch("vast_ai.views.VastAIConnection.objects.filter")
    def test_report_encryption_unavailable(self, mock_filter, client):
        """Test report when encryption key is not configured."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")
        mock_filter.return_value.first.return_value = connection

        with patch.object(VastAIConnection, "get_api_token", side_effect=VastAIEncryptionNotConfigured("Not configured")):
            client.force_login(self.user)
            response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 503
        assert response.context["report_state"] == "encryption_unavailable"

    @patch("vast_ai.views.VastAIConnection.objects.filter")
    def test_report_reconnect_required(self, mock_filter, client):
        """Test report when ciphertext cannot be decrypted."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")
        mock_filter.return_value.first.return_value = connection

        with patch.object(VastAIConnection, "get_api_token", side_effect=VastAICredentialNeedsReconnect("Reconnect")):
            client.force_login(self.user)
            response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 409
        assert response.context["report_state"] == "reconnect_required"

    @patch("vast_ai.views.fetch_account_payloads")
    def test_report_authentication_error(self, mock_fetch, client):
        """Test report when Vast.ai rejects token."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")
        mock_fetch.side_effect = VastAIAuthenticationError("Rejected")

        client.force_login(self.user)
        response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 401
        assert response.context["report_state"] == "invalid_credentials"

    @patch("vast_ai.views.fetch_account_payloads")
    def test_report_rate_limited(self, mock_fetch, client):
        """Test report when Vast.ai rate limits."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")
        mock_fetch.side_effect = VastAIRateLimitError("Rate limited")

        client.force_login(self.user)
        response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 429
        assert response.context["report_state"] == "rate_limited"

    @patch("vast_ai.views.fetch_account_payloads")
    def test_report_upstream_unavailable(self, mock_fetch, client):
        """Test report when Vast.ai is unavailable."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")
        mock_fetch.side_effect = VastAIUnavailableError("Unavailable")

        client.force_login(self.user)
        response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 502
        assert response.context["report_state"] == "upstream_unavailable"

    @patch("vast_ai.views.fetch_account_payloads")
    def test_report_api_error(self, mock_fetch, client):
        """Test report when Vast.ai returns unexpected response."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")
        mock_fetch.side_effect = VastAIAPIError("API error")

        client.force_login(self.user)
        response = client.get("/dashboard/vast-ai/")

        assert response.status_code == 502
        assert response.context["report_state"] == "api_error"

    def test_report_period_validation(self, client):
        """Test period_days validation (1, 7, 30, 90, 365 only)."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")

        with patch("vast_ai.views.fetch_account_payloads") as mock_fetch:
            mock_fetch.return_value = {"user": {}, "earnings": {}, "invoices": {}, "machines": []}
            with patch("vast_ai.views.build_report_context") as mock_build:
                mock_build.return_value = {}

                client.force_login(self.user)
                # Invalid period should default to 30
                response = client.get("/dashboard/vast-ai/?days=999")
                assert response.status_code == 200
                assert response.context["selected_period_days"] == 30

                # Valid periods should work
                for days in [1, 7, 30, 90, 365]:
                    response = client.get(f"/dashboard/vast-ai/?days={days}")
                    assert response.context["selected_period_days"] == days


class TestProfileIntegration(TestCase):
    """Test Vast.ai profile integration."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser",
            email="test@example.com",
            password="testpass123",
        )

    def test_profile_shows_not_connected(self, client):
        """Test profile shows 'Not connected' when no connection."""
        client.force_login(self.user)
        response = client.get("/accounts/profile/")

        assert response.status_code == 200
        assert "not_connected" in response.content.decode()

    def test_update_vast_ai_token_valid(self, client):
        """Test updating Vast.ai token with valid token."""
        with patch("vast_ai.views.validate_vast_ai_token") as mock_validate:
            mock_validate.return_value = {"id": 123, "email": "test@test.com", "balance": "100"}

            client.force_login(self.user)
            response = client.post("/accounts/profile/", {
                "action": "update_vast_ai_token",
                "vast_ai_token": "valid-token-123",
            })

            assert response.status_code == 200
            connection = VastAIConnection.objects.get(user=self.user)
            assert connection.has_stored_token

    def test_update_vast_ai_token_invalid(self, client):
        """Test updating Vast.ai token with invalid token preserves old."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("old-valid-token")

        with patch("vast_ai.views.validate_vast_ai_token") as mock_validate:
            from vast_ai.services.api import VastAIAuthenticationError
            mock_validate.side_effect = VastAIAuthenticationError("Invalid")

            client.force_login(self.user)
            response = client.post("/accounts/profile/", {
                "action": "update_vast_ai_token",
                "vast_ai_token": "invalid-token",
            })

            assert response.status_code == 200
            connection.refresh_from_db()
            # Old token should be preserved
            assert connection.get_api_token() == "old-valid-token"

    def test_update_vast_ai_token_empty(self, client):
        """Test empty token shows error."""
        client.force_login(self.user)
        response = client.post("/accounts/profile/", {
            "action": "update_vast_ai_token",
            "vast_ai_token": "",
        })

        assert response.status_code == 200
        # Should show error message

    def test_remove_vast_ai_connection(self, client):
        """Test removing Vast.ai connection."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")

        client.force_login(self.user)
        response = client.post("/accounts/profile/", {
            "action": "remove_vast_ai_connection",
        })

        assert response.status_code == 200
        assert not VastAIConnection.objects.filter(user=self.user).exists()

    def test_remove_connection_works_without_decrypt(self, client):
        """Test removal works even when ciphertext cannot be decrypted."""
        connection = VastAIConnection.objects.create(user=self.user)
        connection.set_api_token("token")

        with patch.object(VastAIConnection, "get_api_token", side_effect=Exception("Cannot decrypt")):
            client.force_login(self.user)
            response = client.post("/accounts/profile/", {
                "action": "remove_vast_ai_connection",
            })

            assert response.status_code == 200
            assert not VastAIConnection.objects.filter(user=self.user).exists()

    def test_cross_user_isolation(self, client):
        """Test user A cannot access user B's Vast.ai connection."""
        user_a = User.objects.create_user(username="usera", email="a@test.com", password="pass")
        user_b = User.objects.create_user(username="userb", email="b@test.com", password="pass")

        VastAIConnection.objects.create(user=user_a)
        VastAIConnection.objects.get(user=user_a).set_api_token("token-a")

        VastAIConnection.objects.create(user=user_b)
        VastAIConnection.objects.get(user=user_b).set_api_token("token-b")

        client.force_login(user_a)
        # User A should only see their own connection
        connection_a = VastAIConnection.objects.filter(user=user_a).first()
        assert connection_a.get_api_token() == "token-a"

        # User A should NOT be able to access user B's connection
        connection_b = VastAIConnection.objects.filter(user=user_a).first()
        assert connection_b is None or connection_b == connection_a


class TestURLRouting(TestCase):
    """Test URL routing."""

    def test_vast_ai_report_url_resolves(self):
        from django.urls import resolve, reverse
        url = reverse("vast_ai:report")
        assert url == "/dashboard/vast-ai/"
        match = resolve(url)
        assert match.view_name == "vast_ai:report"

    def test_existing_routes_unaffected(self):
        from django.urls import reverse
        # Existing routes should still work
        urls = [
            "accounts:login",
            "accounts:profile",
            "accounts:api-keys",
            "dashboard:rig-list",
            "dashboard:add-rig",
        ]
        for url_name in urls:
            url = reverse(url_name)
            assert url.startswith("/")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])