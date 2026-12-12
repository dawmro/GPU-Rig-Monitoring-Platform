import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from vast_ai.services.api import (
    VastAIClient,
    VastAIAuthenticationError,
    VastAIRateLimitError,
    VastAIUnavailableError,
    VastAIResponseError,
    validate_vast_ai_token,
    fetch_account_payloads,
)
from vast_ai.services.reporting import (
    to_decimal,
    extract_machine_list,
    build_machine_earnings_index,
    sanitize_machine_payload,
    build_earnings_chart_data,
    build_report_context,
    SENSITIVE_KEY_FRAGMENTS,
)


class SecurityTests(TestCase):
    """Test encryption/decryption and security utilities."""

    def test_to_decimal_valid(self):
        self.assertEqual(to_decimal("123.45"), Decimal("123.45"))
        self.assertEqual(to_decimal(100), Decimal("100"))
        self.assertEqual(to_decimal("0"), Decimal("0"))
        self.assertEqual(to_decimal("-50.5"), Decimal("-50.5"))

    def test_to_decimal_invalid(self):
        self.assertIsNone(to_decimal(None))
        self.assertIsNone(to_decimal(True))
        self.assertIsNone(to_decimal(False))
        self.assertIsNone(to_decimal("invalid"))
        self.assertIsNone(to_decimal(""))

    def test_sensitive_key_fragments(self):
        self.assertIn("ssh_key", SENSITIVE_KEY_FRAGMENTS)
        self.assertIn("sid", SENSITIVE_KEY_FRAGMENTS)
        self.assertIn("token", SENSITIVE_KEY_FRAGMENTS)
        self.assertIn("api_key", SENSITIVE_KEY_FRAGMENTS)

    def test_sanitize_machine_payload(self):
        machine = {
            "id": "123",
            "ssh_key": "secret-ssh",
            "sid": "secret-sid",
            "gpu_name": "RTX 4090",
            "nested": {"api_key": "nested-secret", "normal": "value"},
            "list": [{"token": "list-secret"}, {"normal": "item"}],
        }
        sanitized = sanitize_machine_payload(machine)
        self.assertEqual(sanitized["ssh_key"], "***REDACTED***")
        self.assertEqual(sanitized["sid"], "***REDACTED***")
        self.assertEqual(sanitized["gpu_name"], "RTX 4090")
        self.assertEqual(sanitized["nested"]["api_key"], "***REDACTED***")
        self.assertEqual(sanitized["nested"]["normal"], "value")
        self.assertEqual(sanitized["list"][0]["token"], "***REDACTED***")
        self.assertEqual(sanitized["list"][1]["normal"], "item")


class APIClientTests(TestCase):
    """Test Vast.ai API client with mocked responses."""

    def setUp(self):
        self.token = "test-token-123"
        self.client = VastAIClient(self.token)

    def tearDown(self):
        self.client.close()

    def test_client_init_requires_token(self):
        with self.assertRaises(ValueError):
            VastAIClient("")
        with self.assertRaises(ValueError):
            VastAIClient(None)

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_success(self, mock_session_class):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = {"success": True, "data": "test"}
        mock_session.get.return_value = mock_response

        client = VastAIClient("token")
        result = client.get_json("v0/users/current")
        self.assertEqual(result, {"success": True, "data": "test"})
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_401_raises_auth_error(self, mock_session_class):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.ok = False
        mock_session.get.return_value = mock_response

        client = VastAIClient("token")
        with self.assertRaises(VastAIAuthenticationError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_429_raises_rate_limit_error(self, mock_session_class):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.ok = False
        mock_session.get.return_value = mock_response

        client = VastAIClient("token")
        with self.assertRaises(VastAIRateLimitError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_500_raises_unavailable_error(self, mock_session_class):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.ok = False
        mock_session.get.return_value = mock_response

        client = VastAIClient("token")
        with self.assertRaises(VastAIUnavailableError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_timeout_raises_unavailable_error(self, mock_session_class):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_session.get.side_effect = requests.Timeout()

        client = VastAIClient("token")
        with self.assertRaises(VastAIUnavailableError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_invalid_json_raises_response_error(self, mock_session_class):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.side_effect = ValueError("Invalid JSON")
        mock_session.get.return_value = mock_response

        client = VastAIClient("token")
        with self.assertRaises(VastAIResponseError):
            client.get_json("v0/users/current")
        client.close()

    @patch("vast_ai.services.api.requests.Session")
    def test_get_json_success_false_raises_response_error(self, mock_session_class):
        mock_session = MagicMock()
        mock_session_class.return_value = mock_session
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.ok = True
        mock_response.json.return_value = {"success": False, "message": "Invalid filter"}
        mock_session.get.return_value = mock_response

        client = VastAIClient("token")
        with self.assertRaises(VastAIResponseError):
            client.get_json("v1/invoices")
        client.close()

    @patch("vast_ai.services.api.VastAIClient.get_current_user")
    def test_validate_vast_ai_token(self, mock_get_current_user):
        mock_get_current_user.return_value = {
            "id": 12345,
            "email": "user@example.com",
            "balance": "100.50",
            "ssh_key": "should-not-appear",
            "sid": "should-not-appear",
        }
        result = validate_vast_ai_token("token")
        self.assertEqual(result["id"], 12345)
        self.assertEqual(result["email"], "user@example.com")
        self.assertEqual(result["balance"], "100.50")
        self.assertNotIn("ssh_key", result)
        self.assertNotIn("sid", result)

    @patch("vast_ai.services.api.VastAIClient")
    def test_fetch_account_payloads(self, mock_client_class):
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client
        mock_client.get_current_user.return_value = {"id": 123, "email": "test@test.com"}
        mock_client.get_earnings.return_value = {"summary": {}, "per_machine": [], "per_day": []}
        mock_client.get_latest_invoices.return_value = {"results": []}
        mock_client.get_machines.return_value = [{"id": "1", "gpu_name": "RTX 4090"}]

        result = fetch_account_payloads("token", last_days=7)
        self.assertIn("user", result)
        self.assertIn("earnings", result)
        self.assertIn("invoices", result)
        self.assertIn("machines", result)
        mock_client.get_earnings.assert_called_once_with(123, 7)
        mock_client.get_latest_invoices.assert_called_once_with(limit=3)
        mock_client.get_machines.assert_called_once_with(123)


class ReportingTests(TestCase):
    """Test reporting utilities with fixture data."""

    def test_extract_machine_list_from_machines_key(self):
        payload = {"machines": [{"id": "1"}, {"id": "2"}]}
        result = extract_machine_list(payload)
        self.assertEqual(len(result), 2)

    def test_extract_machine_list_from_results_key(self):
        payload = {"results": [{"id": "1"}, {"id": "2"}]}
        result = extract_machine_list(payload)
        self.assertEqual(len(result), 2)

    def test_extract_machine_list_invalid_payload(self):
        with self.assertRaises(ValueError):
            extract_machine_list("not a dict")
        with self.assertRaises(ValueError):
            extract_machine_list({"machines": "not a list"})

    def test_build_machine_earnings_index(self):
        earnings_payload = {
            "per_machine": [
                {"machine_id": "1", "gpu_earn": "10.5", "sto_earn": "2.0"},
                {"machine_id": "2", "gpu_earn": "5.0", "sto_earn": "1.0", "bwu_earn": "0.5"},
                {"machine_id": "1", "gpu_earn": "3.0"},  # duplicate machine_id
            ]
        }
        index = build_machine_earnings_index(earnings_payload, period_days=7)
        self.assertEqual(len(index), 2)
        # Machine 1: 10.5 + 2.0 + 3.0 = 15.5 total
        self.assertEqual(index["1"]["total"], Decimal("15.5"))
        self.assertEqual(index["1"]["daily_average"], Decimal("15.5") / Decimal("7"))
        self.assertTrue(index["1"]["partial_components"])
        # Machine 2: 5.0 + 1.0 + 0.5 = 6.5 total
        self.assertEqual(index["2"]["total"], Decimal("6.5"))

    def test_build_machine_earnings_index_missing_components(self):
        earnings_payload = {
            "per_machine": [
                {"machine_id": "1", "gpu_earn": "10.0"},  # only one component
            ]
        }
        index = build_machine_earnings_index(earnings_payload, period_days=7)
        self.assertEqual(index["1"]["total"], Decimal("10.0"))
        self.assertTrue(index["1"]["partial_components"])

    def test_build_machine_earnings_index_all_missing(self):
        earnings_payload = {
            "per_machine": [
                {"machine_id": "1", "unknown_field": "value"},
            ]
        }
        index = build_machine_earnings_index(earnings_payload, period_days=7)
        self.assertEqual(len(index), 0)  # No known components -> skipped

    def test_build_earnings_chart_data(self):
        earnings_payload = {
            "per_day": [
                {"day": 20240101, "gpu_earn": "10", "sto_earn": "2", "bwu_earn": "1", "bwd_earn": "0.5"},
                {"day": 20240102, "gpu_earn": "12", "sto_earn": "3", "bwu_earn": "1", "bwd_earn": "0.5"},
            ]
        }
        chart_data = build_earnings_chart_data(earnings_payload)
        self.assertEqual(len(chart_data["labels"]), 2)
        self.assertEqual(len(chart_data["datasets"]), 5)
        self.assertEqual(chart_data["labels"][0], "20240101")
        self.assertEqual(chart_data["labels"][1], "20240102")

    def test_build_earnings_chart_data_empty(self):
        earnings_payload = {"per_day": []}
        chart_data = build_earnings_chart_data(earnings_payload)
        self.assertEqual(chart_data["labels"], [])
        self.assertEqual(chart_data["datasets"], [])

    def test_build_report_context(self):
        payloads = {
            "user": {
                "id": 123,
                "email": "test@test.com",
                "balance": "100.00",
                "ssh_key": "secret",
                "sid": "secret",
            },
            "earnings": {
                "summary": {"total_gpu": "100", "total_stor": "20", "total_bwu": "5", "total_bwd": "3"},
                "current": {"balance": "100", "service_fee": "10", "total": "90", "credit": "0"},
                "per_machine": [{"machine_id": "1", "gpu_earn": "10", "sto_earn": "2"}],
                "per_day": [{"day": 20240101, "gpu_earn": "10", "sto_earn": "2", "bwu_earn": "1", "bwd_earn": "0.5"}],
            },
            "invoices": {"results": [{"type": "earnings", "amount": "50", "start": 1704067200}]},
            "machines": [{"id": "1", "gpu_name": "RTX 4090", "earn_hour": "0.5", "earn_day": "12.0"}],
        }
        context = build_report_context(payloads, period_days=7)
        self.assertIn("safe_user", context)
        self.assertNotIn("ssh_key", context["safe_user"])
        self.assertNotIn("sid", context["safe_user"])
        self.assertIn("machine_cards", context)
        self.assertEqual(len(context["machine_cards"]), 1)
        self.assertIn("earnings_chart", context)
        self.assertIn("invoice_results", context)
        self.assertEqual(context["period_days"], 7)


# Import requests for the timeout test
import requests