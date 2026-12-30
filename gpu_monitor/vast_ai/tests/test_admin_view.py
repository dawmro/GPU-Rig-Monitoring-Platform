"""Tests for staff access to other users' Vast.ai dashboards (decision D1)."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from audit.models import AuditLog
from vast_ai.models import VastAIConnection
from vast_ai.tests.test_fixtures import (
    ALL_MACHINES,
    EARNINGS_RESPONSE,
    INVOICES_RESPONSE,
    USER_CURRENT_RESPONSE,
)

User = get_user_model()
URL = "/dashboard/vast-ai/"


def _payloads():
    return {
        "user": USER_CURRENT_RESPONSE,
        "earnings": EARNINGS_RESPONSE,
        "invoices": INVOICES_RESPONSE,
        "machines": ALL_MACHINES["machines"],
    }


class AdminViewBase(TestCase):
    """Fixture users: staff, an owner with a key, a second user with a key."""

    def setUp(self):
        self.staff = User.objects.create_user(
            username="staff_user", email="staff@example.com", password="pw", is_staff=True
        )
        self.owner = User.objects.create_user(
            username="owner_user", email="owner@example.com", password="pw"
        )
        self.other = User.objects.create_user(
            username="other_user", email="other@example.com", password="pw"
        )
        self._connect(self.staff, "token-staff")
        self._connect(self.owner, "token-owner")
        self._connect(self.other, "token-other")

    def _connect(self, user, token):
        connection, _ = VastAIConnection.objects.get_or_create(user=user)
        connection.set_api_token(token)
        connection.save()

    def _get(self, user, query=""):
        client = self.client
        client.force_login(user)
        with patch("vast_ai.views.fetch_account_payloads", return_value=_payloads()) as fetch:
            response = client.get(URL + query)
        return response, fetch

    @staticmethod
    def _token(fetch):
        return fetch.call_args.args[0]


class TestStaffGate(AdminViewBase):
    def test_staff_without_user_id_uses_own_account(self):
        response, fetch = self._get(self.staff)
        assert response.status_code == 200
        assert self._token(fetch) == "token-staff"
        assert response.context["is_admin_view"] is False

    def test_staff_can_view_another_users_account(self):
        response, fetch = self._get(self.staff, f"?user_id={self.other.pk}")
        assert response.status_code == 200
        assert self._token(fetch) == "token-other"
        assert response.context["is_admin_view"] is True

    def test_staff_selecting_own_id_is_own_view(self):
        response, fetch = self._get(self.staff, f"?user_id={self.staff.pk}")
        assert response.status_code == 200
        assert self._token(fetch) == "token-staff"
        assert response.context["is_admin_view"] is False

    def test_non_staff_user_id_is_ignored(self):
        response, fetch = self._get(self.owner, f"?user_id={self.other.pk}")
        assert response.status_code == 200
        assert self._token(fetch) == "token-owner"
        assert response.context["is_admin_view"] is False

    def test_non_numeric_user_id_is_ignored(self):
        response, fetch = self._get(self.staff, "?user_id=abc")
        assert response.status_code == 200
        assert self._token(fetch) == "token-staff"
        assert response.context["is_admin_view"] is False

    def test_unknown_user_id_returns_404(self):
        self.client.force_login(self.staff)
        response = self.client.get(f"{URL}?user_id=987654")
        assert response.status_code == 404

    def test_target_without_stored_token_returns_404(self):
        nokey = User.objects.create_user(
            username="nokey", email="nokey@example.com", password="pw"
        )
        VastAIConnection.objects.create(user=nokey)
        self.client.force_login(self.staff)
        response = self.client.get(f"{URL}?user_id={nokey.pk}")
        assert response.status_code == 404

    def test_inactive_target_returns_404(self):
        self.other.is_active = False
        self.other.save(update_fields=["is_active"])
        self.client.force_login(self.staff)
        response = self.client.get(f"{URL}?user_id={self.other.pk}")
        assert response.status_code == 404

    def test_non_staff_unknown_user_id_is_still_ignored(self):
        response, fetch = self._get(self.owner, "?user_id=987654")
        assert response.status_code == 200
        assert self._token(fetch) == "token-owner"


class TestSelectorForm(AdminViewBase):
    """D2: plain GET selector at the top of the page."""

    def test_staff_sees_selector_with_connected_users(self):
        response, _ = self._get(self.staff)
        html = response.content.decode()
        assert 'id="vast-ai-user"' in html
        assert 'name="user_id"' in html
        assert "My account" in html
        for user in (self.owner, self.other):
            assert f'value="{user.pk}"' in html

    def test_own_account_option_is_first_and_selected_by_default(self):
        response, _ = self._get(self.staff)
        html = response.content.decode()
        selector = html.split('id="vast-ai-user"', 1)[1].split("</select>", 1)[0]
        assert '<option value="" selected>' in selector
        assert "My account" in selector
        assert f'value="{self.staff.pk}"' not in selector

    def test_own_account_option_unselected_when_viewing_another_user(self):
        response, _ = self._get(self.staff, f"?user_id={self.other.pk}")
        html = response.content.decode()
        assert "My account" in html
        assert '<option value="" selected>' not in html

    def test_staff_without_own_key_gets_placeholder_instead(self):
        staff_no_key = User.objects.create_user(
            username="staff2", email="staff2@example.com", password="pw", is_staff=True
        )
        self.client.force_login(staff_no_key)
        with patch("vast_ai.views.fetch_account_payloads", return_value=_payloads()):
            response = self.client.get(f"{URL}?user_id={self.other.pk}")
        html = response.content.decode()
        assert response.status_code == 200
        assert "Select user..." in html
        assert "My account" not in html

    def test_options_are_labelled_with_platform_email(self):
        response, _ = self._get(self.staff)
        html = response.content.decode()
        selector = html.split('id="vast-ai-user"', 1)[1].split("</select>", 1)[0]
        assert "owner@example.com" in selector
        assert "other@example.com" in selector
        assert "owner_user" not in selector
        assert "other_user" not in selector

    def test_own_label_includes_platform_email(self):
        response, _ = self._get(self.staff)
        html = response.content.decode()
        selector = html.split('id="vast-ai-user"', 1)[1].split("</select>", 1)[0]
        assert "My account (staff@example.com)" in selector

    def test_non_staff_has_no_selector(self):
        response, _ = self._get(self.owner)
        html = response.content.decode()
        assert 'id="vast-ai-user"' not in html
        assert 'name="user_id"' not in html

    def test_selected_user_is_marked_and_banner_shown(self):
        response, _ = self._get(self.staff, f"?user_id={self.other.pk}")
        html = response.content.decode()
        assert f'<option value="{self.other.pk}"' in html
        assert (
            f"Admin view — you are looking at {self.other.email}'s Vast.ai account."
            in html
        )
        assert "Back to my account" in html

    def test_own_view_has_no_banner(self):
        response, _ = self._get(self.staff)
        html = response.content.decode()
        assert "Admin view — you are looking at" not in html
        assert "Back to my account" not in html

    def test_period_form_preserves_selected_user(self):
        response, _ = self._get(self.staff, f"?user_id={self.other.pk}&days=7")
        html = response.content.decode()
        assert f'<input type="hidden" name="user_id" value="{self.other.pk}">' in html

    def test_selector_form_preserves_period(self):
        response, _ = self._get(self.staff, "?days=7")
        html = response.content.decode()
        assert '<input type="hidden" name="days" value="7">' in html


class TestStaffWithoutOwnKey(TestCase):
    """D3: staff without a personal key get the selector shell, not a redirect."""

    def setUp(self):
        self.staff = User.objects.create_user(
            username="staff", email="staff@example.com", password="pw", is_staff=True
        )
        self.owner = User.objects.create_user(
            username="owner", email="owner@example.com", password="pw"
        )
        self.plain = User.objects.create_user(
            username="plain", email="plain@example.com", password="pw"
        )
        connection = VastAIConnection.objects.create(user=self.owner)
        connection.set_api_token("token-owner")
        connection.save()

    def test_staff_without_connection_sees_shell(self):
        self.client.force_login(self.staff)
        with patch("vast_ai.views.fetch_account_payloads") as fetch:
            response = self.client.get(URL)
        assert response.status_code == 200
        assert response.context["report_state"] == "no_connection"
        html = response.content.decode()
        assert 'id="vast-ai-user"' in html
        assert "Select a user with a connected Vast.ai API key" in html
        assert fetch.call_count == 0

    def test_staff_connection_without_token_sees_shell(self):
        VastAIConnection.objects.create(user=self.staff)
        self.client.force_login(self.staff)
        with patch("vast_ai.views.fetch_account_payloads") as fetch:
            response = self.client.get(URL)
        assert response.status_code == 200
        assert response.context["report_state"] == "no_connection"
        assert fetch.call_count == 0

    def test_staff_without_key_can_view_selected_user(self):
        self.client.force_login(self.staff)
        with patch(
            "vast_ai.views.fetch_account_payloads", return_value=_payloads()
        ) as fetch:
            response = self.client.get(f"{URL}?user_id={self.owner.pk}")
        assert response.status_code == 200
        assert response.context["report_state"] == "ready"
        assert fetch.call_args.args[0] == "token-owner"

    def test_non_staff_without_connection_still_redirects(self):
        self.client.force_login(self.plain)
        response = self.client.get(URL)
        assert response.status_code == 302
        assert response.url == "/accounts/profile/"


class TestAdminViewAudit(AdminViewBase):
    """D5: admin views are recorded in the audit log, throttled per target."""

    def setUp(self):
        super().setUp()
        cache.clear()

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_first_admin_view_creates_event(self):
        self._get(self.staff, f"?user_id={self.other.pk}")
        events = AuditLog.objects.filter(action="vastai.admin_view")
        assert events.count() == 1
        event = events.first()
        assert event.user == self.staff
        assert event.target_type == "VastAIConnection"
        assert event.target_id == str(self.other.vast_ai_connection.pk)
        assert event.metadata_json["viewed_user_id"] == self.other.pk
        assert event.metadata_json["viewed_user_email"] == self.other.email

    def test_repeated_view_inside_window_is_throttled(self):
        self._get(self.staff, f"?user_id={self.other.pk}")
        self._get(self.staff, f"?user_id={self.other.pk}&days=7")
        assert AuditLog.objects.filter(action="vastai.admin_view").count() == 1

    def test_own_view_is_not_audited(self):
        self._get(self.staff, f"?user_id={self.staff.pk}")
        self._get(self.staff)
        assert AuditLog.objects.filter(action="vastai.admin_view").count() == 0

    def test_non_staff_request_is_not_audited(self):
        self._get(self.owner, f"?user_id={self.other.pk}")
        assert AuditLog.objects.filter(action="vastai.admin_view").count() == 0

    def test_each_target_is_logged_separately(self):
        self._get(self.staff, f"?user_id={self.other.pk}")
        self._get(self.staff, f"?user_id={self.owner.pk}")
        assert AuditLog.objects.filter(action="vastai.admin_view").count() == 2

    def test_cache_failure_still_logs_and_renders(self):
        with patch("vast_ai.views.cache.add", side_effect=RuntimeError("cache down")):
            client = self.client
            client.force_login(self.staff)
            with patch(
                "vast_ai.views.fetch_account_payloads", return_value=_payloads()
            ):
                response = client.get(f"{URL}?user_id={self.other.pk}")
        assert response.status_code == 200
        assert AuditLog.objects.filter(action="vastai.admin_view").count() == 1