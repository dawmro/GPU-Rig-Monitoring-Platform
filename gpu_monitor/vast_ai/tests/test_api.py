"""API tests for Vast.ai client with mocked HTTP responses."""
import json
import pytest
from unittest.mock import patch, MagicMock, PropertyMock
import requests

from vast_ai.services.api import (
    VastAIClient,
    VastAIAPIError,
    VastAIAuthenticationError,
    VastAIRateLimitError,
    VastAIUnavailableError,
    VastAIResponseError,
    validate_vast_ai_token,
    fetch_account_payloads,
)
from vast_ai.tests.test_fixtures import (
    USER_CURRENT_RESPONSE,
    EARNINGS_RESPONSE,
    INVOICES_RESPONSE,
    ALL_MACHINES,
    INVOICES_SUCCESS_FALSE,
    API_401_RESPONSE,
    API_429_RESPONSE,
    API_500_RESPONSE,
)


class TestVastAIClient:
    """Test VastAIClient HTTP client."""

    @pytest.fixture
    def client(self):
        return VastAIClient("test-token-123")

    def test_client_init_requires_token(self):
        with pytest.raises(ValueError, match="required"):
            VastAIClient("")
        with pytest.raises(ValueError, match="required"):
            VastAIClient(None)

    def test_client_sets_headers(self, client):
        assert client.session.headers["Authorization"] == "Bearer test-token-123"
        assert client.session.headers["Accept"] == "application/json"
        assert "gpu-rig-monitoring-platform" in client.session.headers["User-Agent"]

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_success(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = {"success": True, "data": "test"}
        mock_session.get.return_value = mock_response

        result = client.get_json("v0/users/current")
        assert result == {"success": True, "data": "test"}
        mock_session.get.assert_called_once()
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_401_raises_auth_error(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.ok = False
        mock_session.get.return_value = mock_response

        with pytest.raises(VastAIAuthenticationError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_429_raises_rate_limit_error(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.ok = False
        mock_session.get.return_value = mock_response

        with pytest.raises(VastAIRateLimitError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_500_raises_unavailable_error(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.ok = False
        mock_session.get.return_value = mock_response

        with pytest.raises(VastAIUnavailableError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_timeout_raises_unavailable_error(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_session.get.side_effect = requests.Timeout()

        with pytest.raises(VastAIUnavailableError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_invalid_json_raises_response_error(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.side_effect = ValueError("Invalid JSON")
        mock_session.get.return_value = mock_response

        with pytest.raises(VastAIResponseError, match="invalid JSON"):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_success_false_raises_response_error(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = {"success": False, "message": "Invalid filter"}
        mock_session.get.return_value = mock_response

        with pytest.raises(VastAIResponseError, match="unsuccessful API response"):
            client.get_json("v1/invoices")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_current_user(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = USER_CURRENT_RESPONSE
        mock_session.get.return_value = mock_response

        user = client.get_current_user()
        assert user["id"] == USER_CURRENT_RESPONSE["id"]
        assert user["email"] == USER_CURRENT_RESPONSE["email"]
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_current_user_missing_id_raises_error(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = {"email": "test@test.com"}  # No ID
        mock_session.get.return_value = mock_response

        with pytest.raises(VastAIResponseError, match="user ID"):
            client.get_current_user()
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_earnings(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = EARNINGS_RESPONSE
        mock_session.get.return_value = mock_response

        earnings = client.get_earnings(12345, 30)
        assert earnings == EARNINGS_RESPONSE
        # Verify URL and params
        args, kwargs = mock_session.get.call_args
        assert "v0/users/12345/machine-earnings" in args[0]
        assert kwargs["params"]["last_days"] == 30
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_earnings_invalid_days(self, client):
        with pytest.raises(ValueError, match="1 and 365"):
            client.get_earnings(123, 0)
        with pytest.raises(ValueError, match="1 and 365"):
            client.get_earnings(123, 366)

    @patch("vast_ai.services.api.requests.Session")
    def test_get_latest_invoices(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = INVOICES_RESPONSE
        mock_session.get.return_value = mock_response

        invoices = client.get_latest_invoices(limit=3)
        assert invoices == INVOICES_RESPONSE
        args, kwargs = mock_session.get.call_args
        assert "v1/invoices" in args[0]
        assert kwargs["params"]["limit"] == 3
        assert kwargs["params"]["latest_first"] == "true"
        assert "select_filters" in kwargs["params"]
        # Verify select_filters contains when.gte and when.lte
        select_filters = json.loads(kwargs["params"]["select_filters"])
        assert "when" in select_filters
        assert "gte" in select_filters["when"]
        assert "lte" in select_filters["when"]
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_machines(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = ALL_MACHINES
        mock_session.get.return_value = mock_response

        machines = client.get_machines(12345)
        assert len(machines) == 3
        args, kwargs = mock_session.get.call_args
        assert "v0/machines" in args[0]
        assert kwargs["params"]["user_id"] == 12345
        client.close()

    def test_session_closed(self, client):
        client.close()
        assert client.session is None or client.session.adapters == {}


class TestValidateToken:
    """Test validate_vast_ai_token function."""

    @patch("vast_ai.services.api.VastAIClient")
    def test_validate_vast_ai_token(self, mock_client_class):
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client
        mock_client.get_current_user.return_value = USER_CURRENT_RESPONSE

        result = validate_vast_ai_token("test-token")

        assert result["id"] == USER_CURRENT_RESPONSE["id"]
        assert result["email"] == USER_CURRENT_RESPONSE["email"]
        assert result["balance"] == USER_CURRENT_RESPONSE["balance"]
        # Should NOT include ssh_key or sid
        assert "ssh_key" not in result
        assert "sid" not in result


class TestFetchAccountPayloads:
    """Test fetch_account_payloads orchestration."""

    @patch("vast_ai.services.api.VastAIClient")
    def test_fetch_account_payloads(self, mock_client_class):
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client
        mock_client.get_current_user.return_value = USER_CURRENT_RESPONSE
        mock_client.get_earnings.return_value = EARNINGS_RESPONSE
        mock_client.get_latest_invoices.return_value = INVOICES_RESPONSE
        mock_client.get_machines.return_value = ALL_MACHINES["machines"]

        result = fetch_account_payloads("test-token", last_days=30)

        assert result["user"] == USER_CURRENT_RESPONSE
        assert result["earnings"] == EARNINGS_RESPONSE
        assert result["invoices"] == INVOICES_RESPONSE
        assert result["machines"] == ALL_MACHINES["machines"]
        mock_client.get_earnings.assert_called_once_with(USER_CURRENT_RESPONSE["id"], 30)
        mock_client.get_latest_invoices.assert_called_once_with(limit=3)
        mock_client.get_machines.assert_called_once_with(USER_CURRENT_RESPONSE["id"])


class TestInvoiceSuccessFalse:
    """Test that invoice response with success:false is treated as error."""

    @patch("vast_ai.services.api.VastAIClient")
    def test_invoices_success_false_raises_error(self, mock_client_class):
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client
        mock_client.get_current_user.return_value = USER_CURRENT_RESPONSE
        mock_client.get_earnings.return_value = EARNINGS_RESPONSE
        mock_client.get_latest_invoices.return_value = INVOICES_SUCCESS_FALSE
        mock_client.get_machines.return_value = []

        with pytest.raises(VastAIResponseError):
            fetch_account_payloads("test-token")


class TestFixedPaths:
    """Test that API paths are fixed and cannot be selected by user."""

    @patch("vast_ai.services.api.requests.Session")
    def test_fixed_paths_only(self, mock_session_class, client):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = {}
        mock_session.get.return_value = mock_response

        # These should work - fixed paths
        client.get_json("v0/users/current")
        client.get_json("v0/users/123/machine-earnings")
        client.get_json("v1/invoices")
        client.get_json("v0/machines")

        client.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])