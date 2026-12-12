"""Reporting tests for Vast.ai data normalization."""
import pytest
from decimal import Decimal
from vast_ai.services.reporting import (
    to_decimal,
    extract_machine_list,
    build_machine_earnings_index,
    sanitize_machine_payload,
    build_earnings_chart_data,
    build_report_context,
    SENSITIVE_KEY_FRAGMENTS,
)
from vast_ai.tests.test_fixtures import (
    SPARSE_MACHINE,
    RTX_4090_MACHINE,
    RTX_5090_MACHINE,
    ALL_MACHINES,
    EARNINGS_RESPONSE,
    INVOICES_RESPONSE,
    USER_CURRENT_RESPONSE,
    MACHINES_RESPONSE_INT_IDS,
    MACHINES_RESPONSE_STRING_IDS,
    EARNINGS_WITH_DUPLICATES,
    EMPTY_EARNINGS,
    EARNINGS_MISSING_COMPONENTS,
    EARNINGS_NEGATIVE,
    INVOICES_SUCCESS_FALSE,
)


class TestToDecimal:
    """Test to_decimal utility."""

    def test_valid_decimals(self):
        assert to_decimal("123.45") == Decimal("123.45")
        assert to_decimal(100) == Decimal("100")
        assert to_decimal("0") == Decimal("0")
        assert to_decimal("-50.5") == Decimal("-50.5")
        assert to_decimal("0.0001") == Decimal("0.0001")

    def test_invalid_inputs(self):
        assert to_decimal(None) is None
        assert to_decimal(True) is None
        assert to_decimal(False) is None
        assert to_decimal("invalid") is None
        assert to_decimal("") is None
        assert to_decimal(float("inf")) is None
        assert to_decimal(float("nan")) is None


class TestExtractMachineList:
    """Test machine list extraction."""

    def test_from_machines_key(self):
        result = extract_machine_list(ALL_MACHINES)
        assert len(result) == 3
        assert result[0]["id"] == 158488

    def test_from_results_key_fallback(self):
        payload = {"results": [{"id": 1}, {"id": 2}]}
        result = extract_machine_list(payload)
        assert len(result) == 2

    def test_invalid_payload(self):
        with pytest.raises(ValueError, match="object"):
            extract_machine_list("not a dict")
        with pytest.raises(ValueError, match="list"):
            extract_machine_list({"machines": "not a list"})


class TestBuildMachineEarningsIndex:
    """Test earnings index building."""

    def test_basic_index(self):
        index = build_machine_earnings_index(EARNINGS_RESPONSE, period_days=30)
        assert len(index) == 3
        # Sparse machine (158488) has all zeros - should be skipped because no known values
        assert "158488" not in index
        # RTX 4090: 1000 + 50 + 10 + 5 = 1065
        assert index["123456"]["total"] == Decimal("1065")
        assert index["123456"]["daily_average"] == Decimal("1065") / Decimal("30")
        # RTX 5090: 2000 + 100 + 20 + 10 = 2130
        assert index["789012"]["total"] == Decimal("2130")

    def test_duplicate_machine_ids_aggregated(self):
        index = build_machine_earnings_index(EARNINGS_WITH_DUPLICATES, period_days=30)
        assert len(index) == 1
        # 10 + 2 + 5 = 17 (second record only has gpu_earn and bwu_earn)
        assert index["100"]["total"] == Decimal("17")

    def test_missing_components(self):
        index = build_machine_earnings_index(EARNINGS_MISSING_COMPONENTS, period_days=30)
        assert len(index) == 2
        assert index["200"]["total"] == Decimal("100")
        assert index["200"]["partial_components"] is True
        assert index["201"]["total"] == Decimal("50")
        assert index["201"]["partial_components"] is True

    def test_all_components_missing_skipped(self):
        index = build_machine_earnings_index(EMPTY_EARNINGS, period_days=30)
        assert len(index) == 0

    def test_negative_earnings(self):
        index = build_machine_earnings_index(EARNINGS_NEGATIVE, period_days=30)
        assert index["300"]["total"] == Decimal("-50")
        assert index["300"]["daily_average"] == Decimal("-50") / Decimal("30")

    def test_string_and_int_machine_ids(self):
        # Test with int IDs
        index = build_machine_earnings_index(EARNINGS_RESPONSE, period_days=30)
        assert "123456" in index  # string key
        # The function normalizes to string keys
        assert all(isinstance(k, str) for k in index.keys())


class TestSanitizeMachinePayload:
    """Test sensitive field redaction."""

    def test_redacts_sensitive_keys(self):
        machine = {
            "id": 123,
            "ssh_key": "secret-ssh",
            "sid": "secret-sid",
            "api_key": "secret-api",
            "password": "secret-pwd",
            "token": "secret-token",
            "authorization": "secret-auth",
            "gpu_name": "RTX 4090",
        }
        sanitized = sanitize_machine_payload(machine)
        assert sanitized["ssh_key"] == "***REDACTED***"
        assert sanitized["sid"] == "***REDACTED***"
        assert sanitized["api_key"] == "***REDACTED***"
        assert sanitized["password"] == "***REDACTED***"
        assert sanitized["token"] == "***REDACTED***"
        assert sanitized["authorization"] == "***REDACTED***"
        assert sanitized["gpu_name"] == "RTX 4090"

    def test_redacts_nested(self):
        machine = {
            "nested": {"secret": "value", "normal": "ok"},
            "list": [{"token": "secret"}, {"normal": "item"}],
        }
        sanitized = sanitize_machine_payload(machine)
        assert sanitized["nested"]["secret"] == "***REDACTED***"
        assert sanitized["nested"]["normal"] == "ok"
        assert sanitized["list"][0]["token"] == "***REDACTED***"
        assert sanitized["list"][1]["normal"] == "item"

    def test_all_sensitive_fragments_covered(self):
        assert "ssh_key" in SENSITIVE_KEY_FRAGMENTS
        assert "sid" in SENSITIVE_KEY_FRAGMENTS
        assert "token" in SENSITIVE_KEY_FRAGMENTS
        assert "api_key" in SENSITIVE_KEY_FRAGMENTS
        assert "secret" in SENSITIVE_KEY_FRAGMENTS
        assert "password" in SENSITIVE_KEY_FRAGMENTS
        assert "authorization" in SENSITIVE_KEY_FRAGMENTS
        assert "credential" in SENSITIVE_KEY_FRAGMENTS
        assert "private_key" in SENSITIVE_KEY_FRAGMENTS


class TestBuildEarningsChartData:
    """Test Chart.js data building."""

    def test_chart_data_structure(self):
        chart = build_earnings_chart_data(EARNINGS_RESPONSE)
        assert "labels" in chart
        assert "datasets" in chart
        assert len(chart["labels"]) == 3
        assert len(chart["datasets"]) == 5  # GPU, Storage, BW Up, BW Down, Total

    def test_chart_sorted_chronologically(self):
        chart = build_earnings_chart_data(EARNINGS_RESPONSE)
        assert chart["labels"] == ["20240101", "20240102", "20240103"]

    def test_empty_earnings(self):
        chart = build_earnings_chart_data(EMPTY_EARNINGS)
        assert chart["labels"] == []
        assert chart["datasets"] == []


class TestBuildReportContext:
    """Test complete report context building."""

    def test_context_structure(self):
        payloads = {
            "user": USER_CURRENT_RESPONSE,
            "earnings": EARNINGS_RESPONSE,
            "invoices": INVOICES_RESPONSE,
            "machines": ALL_MACHINES["machines"],
        }
        context = build_report_context(payloads, period_days=30)

        # Check all required keys
        assert "safe_user" in context
        assert "machine_cards" in context
        assert "earnings_summary" in context
        assert "earnings_current" in context
        assert "earnings_chart" in context
        assert "invoice_results" in context
        assert "machine_count" in context
        assert "period_days" in context

    def test_safe_user_no_secrets(self):
        payloads = {
            "user": USER_CURRENT_RESPONSE,
            "earnings": EARNINGS_RESPONSE,
            "invoices": INVOICES_RESPONSE,
            "machines": ALL_MACHINES["machines"],
        }
        context = build_report_context(payloads, period_days=30)
        safe_user = context["safe_user"]
        assert "ssh_key" not in safe_user
        assert "sid" not in safe_user
        assert safe_user["id"] == USER_CURRENT_RESPONSE["id"]
        assert safe_user["email"] == USER_CURRENT_RESPONSE["email"]

    def test_machine_cards_structure(self):
        payloads = {
            "user": USER_CURRENT_RESPONSE,
            "earnings": EARNINGS_RESPONSE,
            "invoices": INVOICES_RESPONSE,
            "machines": ALL_MACHINES["machines"],
        }
        context = build_report_context(payloads, period_days=30)
        cards = context["machine_cards"]
        assert len(cards) == 3  # Sparse machine skipped (no earnings)

        # Check card structure
        for card in cards:
            assert "raw" in card
            assert "machine_id" in card
            assert "earn_hour" in card
            assert "earn_day" in card
            assert "historical_daily_average" in card
            assert "historical_total" in card
            assert "partial_components" in card

    def test_sparse_machine_no_earnings_skipped(self):
        payloads = {
            "user": USER_CURRENT_RESPONSE,
            "earnings": EARNINGS_RESPONSE,
            "invoices": INVOICES_RESPONSE,
            "machines": ALL_MACHINES["machines"],
        }
        context = build_report_context(payloads, period_days=30)
        # Sparse machine 158488 has no earnings components, should be skipped
        machine_ids = [c["machine_id"] for c in context["machine_cards"]]
        assert "158488" not in machine_ids
        assert "123456" in machine_ids
        assert "789012" in machine_ids

    def test_earnings_chart_included(self):
        payloads = {
            "user": USER_CURRENT_RESPONSE,
            "earnings": EARNINGS_RESPONSE,
            "invoices": INVOICES_RESPONSE,
            "machines": ALL_MACHINES["machines"],
        }
        context = build_report_context(payloads, period_days=30)
        assert "earnings_chart" in context
        assert "labels" in context["earnings_chart"]
        assert "datasets" in context["earnings_chart"]

    def test_invoice_results_passed_through(self):
        payloads = {
            "user": USER_CURRENT_RESPONSE,
            "earnings": EARNINGS_RESPONSE,
            "invoices": INVOICES_RESPONSE,
            "machines": ALL_MACHINES["machines"],
        }
        context = build_report_context(payloads, period_days=30)
        invoices = context["invoice_results"]
        assert len(invoices) == 3
        # Check negative amount preserved
        assert any(inv["amount"] < 0 for inv in invoices)

    def test_period_days_passed(self):
        payloads = {
            "user": USER_CURRENT_RESPONSE,
            "earnings": EARNINGS_RESPONSE,
            "invoices": INVOICES_RESPONSE,
            "machines": ALL_MACHINES["machines"],
        }
        context = build_report_context(payloads, period_days=7)
        assert context["period_days"] == 7


class TestMachineFixtures:
    """Test that fixtures have expected structure for edge case testing."""

    def test_sparse_machine_structure(self):
        assert SPARSE_MACHINE["num_gpus"] == 0
        assert SPARSE_MACHINE["listed"] is False
        assert SPARSE_MACHINE["verification"] == "unverified"
        assert SPARSE_MACHINE["gpu_name"] is None
        assert SPARSE_MACHINE["earn_hour"] == 0.0

    def test_rtx_4090_has_expected_values(self):
        assert RTX_4090_MACHINE["num_gpus"] == 4
        assert RTX_4090_MACHINE["gpu_name"] == "RTX 4090"
        assert RTX_4090_MACHINE["earn_hour"] == 2.50
        assert RTX_4090_MACHINE["earn_day"] == 60.00
        assert RTX_4090_MACHINE["listed"] is True

    def test_rtx_5090_has_expected_values(self):
        assert RTX_5090_MACHINE["num_gpus"] == 8
        assert RTX_5090_MACHINE["gpu_name"] == "RTX 5090"
        assert RTX_5090_MACHINE["earn_hour"] == 5.75
        assert RTX_5090_MACHINE["earn_day"] == 138.00


if __name__ == "__main__":
    pytest.main([__file__, "-v"])