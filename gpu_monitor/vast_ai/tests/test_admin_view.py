"""Tests for staff access to other users' Vast.ai dashboards (decision D1)."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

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
            username="staff", email="staff@example.com", password="pw", is_staff=True
        )
        self.owner = User.objects.create_user(
            username="owner", email="owner@example.com", password="pw"
        )
        self.other = User.objects.create_user(
            username="other", email="other@example.com", password="pw"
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

    def test_unknown_user_id_is_ignored_for_staff(self):
        response, fetch = self._get(self.staff, "?user_id=987654")
        assert response.status_code == 200
        assert self._token(fetch) == "token-staff"
        assert response.context["is_admin_view"] is False