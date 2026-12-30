"""Tests for the per-machine earnings breakdown on the Vast.ai dashboard."""
import os
from decimal import Decimal

import pytest

from vast_ai.services.reporting import (
    EARNINGS_BREAKDOWN_SPEC,
    build_earnings_breakdown,
    build_machine_earnings_index,
    build_report_context,
)


PERIOD_DAYS = 30


def _earnings(*per_machine):
    return {"per_machine": list(per_machine), "per_day": [], "summary": {}}


class TestMachineEarningsIndexBreakdown:
    def test_component_totals_and_daily_averages(self):
        payload = _earnings({
            "machine_id": 161351,
            "gpu_earn": 14.39,
            "sto_earn": 1.8,
            "bwu_earn": 0.13,
            "bwd_earn": 0.2,
            "sla_earn": 0.3,
            "reliability": 1,
        })

        entry = build_machine_earnings_index(payload, PERIOD_DAYS)["161351"]

        assert entry["components"]["gpu_earn"] == Decimal("14.39")
        assert entry["components"]["sto_earn"] == Decimal("1.8")
        assert entry["components"]["bwu_earn"] == Decimal("0.13")
        assert entry["components"]["bwd_earn"] == Decimal("0.2")
        assert entry["components"]["sla_earn"] == Decimal("0.3")
        assert entry["component_daily_average"]["gpu_earn"] == (
            Decimal("14.39") / PERIOD_DAYS
        )
        assert entry["component_daily_average"]["sla_earn"] == (
            Decimal("0.3") / PERIOD_DAYS
        )

    def test_sla_is_displayed_but_excluded_from_historical_total(self):
        payload = _earnings({
            "machine_id": 1,
            "gpu_earn": 10,
            "sto_earn": 2,
            "bwu_earn": 1,
            "bwd_earn": 0.5,
            "sla_earn": 4,
        })

        entry = build_machine_earnings_index(payload, PERIOD_DAYS)["1"]

        assert entry["total"] == Decimal("13.5")
        assert entry["daily_average"] == Decimal("13.5") / PERIOD_DAYS
        assert entry["components"]["sla_earn"] == Decimal("4")
        assert entry["partial_components"] is False

    def test_missing_component_is_absent_not_zero(self):
        payload = _earnings({
            "machine_id": 2,
            "gpu_earn": "10.0",
            # sto_earn, bwu_earn, bwd_earn and sla_earn absent
        })

        entry = build_machine_earnings_index(payload, PERIOD_DAYS)["2"]

        assert entry["components"] == {"gpu_earn": Decimal("10.0")}
        assert "sto_earn" not in entry["components"]
        assert "sla_earn" not in entry["components"]
        assert entry["partial_components"] is True

    def test_sla_absence_does_not_mark_partial(self):
        payload = _earnings({
            "machine_id": 3,
            "gpu_earn": 1,
            "sto_earn": 1,
            "bwu_earn": 1,
            "bwd_earn": 1,
        })

        assert (
            build_machine_earnings_index(payload, PERIOD_DAYS)["3"][
                "partial_components"
            ]
            is False
        )

    def test_duplicate_machine_rows_sum_components(self):
        payload = _earnings(
            {"machine_id": 100, "gpu_earn": 10, "sto_earn": 2},
            {"machine_id": 100, "gpu_earn": 5, "bwu_earn": 1, "sla_earn": 2},
        )

        entry = build_machine_earnings_index(payload, PERIOD_DAYS)["100"]

        assert entry["components"]["gpu_earn"] == Decimal("15")
        assert entry["components"]["sto_earn"] == Decimal("2")
        assert entry["components"]["bwu_earn"] == Decimal("1")
        assert entry["components"]["sla_earn"] == Decimal("2")
        assert entry["total"] == Decimal("18")
        assert entry["partial_components"] is True

    def test_negative_and_zero_values_preserved(self):
        payload = _earnings({
            "machine_id": 4,
            "gpu_earn": -50,
            "sto_earn": 0,
            "bwu_earn": 0,
            "bwd_earn": 0,
        })

        entry = build_machine_earnings_index(payload, PERIOD_DAYS)["4"]

        assert entry["components"]["gpu_earn"] == Decimal("-50")
        assert entry["components"]["sto_earn"] == Decimal("0")
        assert entry["total"] == Decimal("-50")

    def test_one_day_period_daily_average_equals_total(self):
        payload = _earnings({
            "machine_id": 7,
            "gpu_earn": 10,
            "sto_earn": 2,
            "bwu_earn": 1,
            "bwd_earn": 0.5,
        })

        entry = build_machine_earnings_index(payload, 1)["7"]

        assert entry["total"] == Decimal("13.5")
        assert entry["daily_average"] == Decimal("13.5")
        assert entry["component_daily_average"]["gpu_earn"] == Decimal("10")
        rows = build_earnings_breakdown(entry)
        assert rows[0]["value"] == Decimal("10")
        assert rows[0]["total"] == Decimal("10")

    def test_all_components_missing_is_skipped(self):
        payload = _earnings({"machine_id": 5, "reliability": 1})

        assert build_machine_earnings_index(payload, PERIOD_DAYS) == {}


class TestEarningsBreakdownRows:
    def test_breakdown_fixed_order_colours_and_missing_values(self):
        index = build_machine_earnings_index(
            _earnings({
                "machine_id": 6,
                "gpu_earn": 30,
                "sto_earn": 3,
                # bw up/down and sla absent
            }),
            PERIOD_DAYS,
        )
        rows = build_earnings_breakdown(index["6"])

        assert [row["key"] for row in rows] == [
            "gpu", "storage", "bw_up", "bw_down", "sla",
        ]
        assert [row["color"] for row in rows] == [
            "text-blue-400",
            "text-green-400",
            "text-yellow-400",
            "text-red-400",
            "text-purple-400",
        ]
        assert rows[0]["value"] == Decimal("1")
        assert rows[0]["total"] == Decimal("30")
        assert rows[1]["value"] == Decimal("0.1")
        assert rows[2]["value"] is None
        assert rows[4]["value"] is None

    def test_spec_covers_all_components(self):
        assert len(EARNINGS_BREAKDOWN_SPEC) == 5


class TestReportContextBreakdown:
    def _payloads(self):
        return {
            "user": {"id": 1, "email": "owner@example.com", "balance": "0"},
            "earnings": {
                "summary": {},
                "per_day": [],
                "per_machine": [
                    {
                        "machine_id": 161351,
                        "gpu_earn": 14.39,
                        "sto_earn": 1.8,
                        "bwu_earn": 0.13,
                        "bwd_earn": 0.2,
                        "sla_earn": 0,
                        "reliability": 1,
                    },
                    {
                        "machine_id": 161352,
                        "gpu_earn": 30,
                    },
                ],
            },
            "invoices": {"results": []},
            "machines": [
                {
                    "id": 161351,
                    "machine_id": 161351,
                    "gpu_name": "RTX 4090",
                    "num_gpus": 1,
                    "earn_hour": 0.6799,
                    "earn_day": 12.79,
                },
                {
                    "id": 161352,
                    "machine_id": 161352,
                    "gpu_name": "RTX 4080",
                    "num_gpus": 1,
                    "earn_hour": 0.5,
                    "earn_day": 12.0,
                },
                {
                    "id": 999999,
                    "machine_id": 999999,
                    "gpu_name": "RTX 3090",
                    "num_gpus": 1,
                    "earn_hour": 0.1,
                    "earn_day": 2.0,
                },
            ],
        }

    def test_card_gets_breakdown_prices(self):
        context = build_report_context(self._payloads(), period_days=PERIOD_DAYS)
        cards = {card["machine_id"]: card for card in context["machine_cards"]}

        rows = cards["161351"]["earnings_breakdown"]
        assert len(rows) == 5
        assert rows[0]["value"] == Decimal("14.39") / PERIOD_DAYS
        assert rows[2]["value"] == Decimal("0.13") / PERIOD_DAYS
        assert rows[4]["value"] == Decimal("0")

    def test_card_without_earnings_record_has_no_breakdown(self):
        context = build_report_context(self._payloads(), period_days=PERIOD_DAYS)
        cards = {card["machine_id"]: card for card in context["machine_cards"]}

        assert cards["999999"]["earnings_breakdown"] == []


class TestBreakdownTemplate:
    def _render(self, period_days=PERIOD_DAYS):
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "gpu_monitor.settings")
        import django

        django.setup()

        from django.contrib.auth.models import AnonymousUser
        from django.template.loader import render_to_string
        from django.test import RequestFactory

        payloads = TestReportContextBreakdown()._payloads()
        context = build_report_context(payloads, period_days=period_days)
        request = RequestFactory().get("/vast-ai/")
        request.resolver_match = None
        context.update({
            "report_state": "ready",
            "selected_period_days": period_days,
            "last_validated_at": None,
            "period_options": [1, 7, 30, 90, 365],
            "user": AnonymousUser(),
            "request": request,
        })
        return render_to_string("vast_ai/report.html", context, request=request)

    def test_machine_card_rate_labels_are_localized(self):
        from django.utils import translation

        for lang, api_label, day_suffix in (
            ("pl", "API maszyny:", "/dzień"),
            ("de", "Maschinen-API:", "/Tag"),
            ("ru", "API машины:", "/день"),
        ):
            with translation.override(lang):
                html = self._render()

            card_start = html.index('data-machine-id="161351"')
            card_end = html.index('data-machine-id="161352"', card_start)
            card = html[card_start:card_end]

            assert api_label in card
            assert day_suffix in card
            assert "/hr" not in card
            assert "/day" not in card

    def test_one_day_period_renders_singular_labels(self):
        html = self._render(period_days=1)

        assert 'value="1"' in html
        assert "Last 1 day" in html
        assert "Last 1 days" not in html
        assert "Daily Earnings (1 day)" in html
        assert "Daily Earnings (1 days)" not in html
        assert "Average daily earnings over the last 1 day" in html
        assert "Historical Avg (1d):" in html

    def test_breakdown_row_rendered_with_pipes_and_day_suffix(self):
        html = self._render()

        assert "text-blue-400" in html
        assert "text-purple-400" in html
        assert "Average daily earnings over the last 30 days" in html
        assert "/day" in html

    def test_breakdown_row_follows_historical_avg_not_machine_api(self):
        html = self._render()
        card_start = html.index('data-machine-id="161351"')
        card_end = html.index('data-machine-id="161352"', card_start)
        card = html[card_start:card_end]

        machine_api = card.index("Machine API:")
        historical = card.index("Historical Avg (30d):")
        breakdown = card.index("Average daily earnings")
        assert machine_api < historical < breakdown

    def test_partial_record_uses_placeholder_not_zero(self):
        html = self._render()
        card_start = html.index('data-machine-id="161352"')
        card_end = html.index('data-machine-id="999999"', card_start)
        card = html[card_start:card_end]

        breakdown_start = card.index('<div class="flex flex-wrap justify-end')
        breakdown_end = card.index("</div>", breakdown_start)
        breakdown = card[breakdown_start:breakdown_end]

        assert "—" in breakdown
        assert "0.00" not in breakdown

    def test_machine_without_earnings_record_hides_breakdown_row(self):
        html = self._render()
        card_start = html.index('data-machine-id="999999"')
        card = html[card_start:]

        assert "Average daily earnings" not in card
