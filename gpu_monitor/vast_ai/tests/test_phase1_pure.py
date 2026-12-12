#!/usr/bin/env python
"""Run Phase 1 tests - pure Python functions without Django database."""
import sys
import os

# Add the project root to path
sys.path.insert(0, '/home/qrv/workspace/GPU-Rig-Monitoring-Platform/gpu_monitor')

# Import and test the pure Python functions
from vast_ai.services.reporting import (
    to_decimal,
    extract_machine_list,
    build_machine_earnings_index,
    sanitize_machine_payload,
    build_earnings_chart_data,
    build_report_context,
    SENSITIVE_KEY_FRAGMENTS,
)
from decimal import Decimal


def test_to_decimal():
    """Test to_decimal function."""
    assert to_decimal("123.45") == Decimal("123.45"), "String decimal"
    assert to_decimal(100) == Decimal("100"), "Integer"
    assert to_decimal("0") == Decimal("0"), "Zero"
    assert to_decimal("-50.5") == Decimal("-50.5"), "Negative"
    assert to_decimal(None) is None, "None returns None"
    assert to_decimal(True) is None, "Bool returns None"
    assert to_decimal(False) is None, "Bool returns None"
    assert to_decimal("invalid") is None, "Invalid string returns None"
    assert to_decimal("") is None, "Empty string returns None"
    print("✅ test_to_decimal passed")


def test_sensitive_key_fragments():
    """Test SENSITIVE_KEY_FRAGMENTS contains required keys."""
    assert "ssh_key" in SENSITIVE_KEY_FRAGMENTS
    assert "sid" in SENSITIVE_KEY_FRAGMENTS
    assert "token" in SENSITIVE_KEY_FRAGMENTS
    assert "api_key" in SENSITIVE_KEY_FRAGMENTS
    assert "secret" in SENSITIVE_KEY_FRAGMENTS
    print("✅ test_sensitive_key_fragments passed")


def test_sanitize_machine_payload():
    """Test sanitize_machine_payload function."""
    machine = {
        "id": "123",
        "ssh_key": "secret-ssh",
        "sid": "secret-sid",
        "gpu_name": "RTX 4090",
        "nested": {"api_key": "nested-secret", "normal": "value"},
        "list": [{"token": "list-secret"}, {"normal": "item"}],
    }
    sanitized = sanitize_machine_payload(machine)
    assert sanitized["ssh_key"] == "***REDACTED***"
    assert sanitized["sid"] == "***REDACTED***"
    assert sanitized["gpu_name"] == "RTX 4090"
    assert sanitized["nested"]["api_key"] == "***REDACTED***"
    assert sanitized["nested"]["normal"] == "value"
    assert sanitized["list"][0]["token"] == "***REDACTED***"
    assert sanitized["list"][1]["normal"] == "item"
    print("✅ test_sanitize_machine_payload passed")


def test_extract_machine_list():
    """Test extract_machine_list function."""
    # From machines key
    payload = {"machines": [{"id": "1"}, {"id": "2"}]}
    result = extract_machine_list(payload)
    assert len(result) == 2
    assert result[0]["id"] == "1"

    # From results key (fallback)
    payload = {"results": [{"id": "1"}, {"id": "2"}]}
    result = extract_machine_list(payload)
    assert len(result) == 2

    # Invalid payload
    try:
        extract_machine_list("not a dict")
        assert False, "Should have raised ValueError"
    except ValueError:
        pass

    try:
        extract_machine_list({"machines": "not a list"})
        assert False, "Should have raised ValueError"
    except ValueError:
        pass
    print("✅ test_extract_machine_list passed")


def test_build_machine_earnings_index():
    """Test build_machine_earnings_index function."""
    earnings_payload = {
        "per_machine": [
            {"machine_id": "1", "gpu_earn": "10.5", "sto_earn": "2.0"},
            {"machine_id": "2", "gpu_earn": "5.0", "sto_earn": "1.0", "bwu_earn": "0.5"},
            {"machine_id": "1", "gpu_earn": "3.0"},  # duplicate machine_id
        ]
    }
    index = build_machine_earnings_index(earnings_payload, period_days=7)
    assert len(index) == 2
    # Machine 1: 10.5 + 2.0 + 3.0 = 15.5 total
    assert index["1"]["total"] == Decimal("15.5")
    assert index["1"]["daily_average"] == Decimal("15.5") / Decimal("7")
    assert index["1"]["partial_components"] is True
    # Machine 2: 5.0 + 1.0 + 0.5 = 6.5 total
    assert index["2"]["total"] == Decimal("6.5")

    # Missing components
    earnings_payload = {
        "per_machine": [
            {"machine_id": "1", "gpu_earn": "10.0"},  # only one component
        ]
    }
    index = build_machine_earnings_index(earnings_payload, period_days=7)
    assert index["1"]["total"] == Decimal("10.0")
    assert index["1"]["partial_components"] is True

    # All missing - should be skipped
    earnings_payload = {
        "per_machine": [
            {"machine_id": "1", "unknown_field": "value"},
        ]
    }
    index = build_machine_earnings_index(earnings_payload, period_days=7)
    assert len(index) == 0
    print("✅ test_build_machine_earnings_index passed")


def test_build_earnings_chart_data():
    """Test build_earnings_chart_data function."""
    earnings_payload = {
        "per_day": [
            {"day": 20240101, "gpu_earn": "10", "sto_earn": "2", "bwu_earn": "1", "bwd_earn": "0.5"},
            {"day": 20240102, "gpu_earn": "12", "sto_earn": "3", "bwu_earn": "1", "bwd_earn": "0.5"},
        ]
    }
    chart_data = build_earnings_chart_data(earnings_payload)
    assert len(chart_data["labels"]) == 2
    assert len(chart_data["datasets"]) == 4
    # Now sorted descending (newest first)
    assert chart_data["labels"][0] == "20240102"
    assert chart_data["labels"][1] == "20240101"

    # Empty
    earnings_payload = {"per_day": []}
    chart_data = build_earnings_chart_data(earnings_payload)
    assert chart_data["labels"] == []
    assert chart_data["datasets"] == []
    print("✅ test_build_earnings_chart_data passed")


def test_build_report_context():
    """Test build_report_context function."""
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
    assert "safe_user" in context
    assert "ssh_key" not in context["safe_user"]
    assert "sid" not in context["safe_user"]
    assert "machine_cards" in context
    assert len(context["machine_cards"]) == 1
    assert "earnings_chart" in context
    assert "invoice_results" in context
    assert context["period_days"] == 7
    print("✅ test_build_report_context passed")


if __name__ == "__main__":
    print("Running Phase 1 pure Python tests...\n")
    test_to_decimal()
    test_sensitive_key_fragments()
    test_sanitize_machine_payload()
    test_extract_machine_list()
    test_build_machine_earnings_index()
    test_build_earnings_chart_data()
    test_build_report_context()
    print("\n✅ All Phase 1 tests passed!")