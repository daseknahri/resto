"""
Tests for waitlist and push-subscribe views:
  - WaitlistJoinView        POST /api/waitlist/
  - OwnerWaitlistView       GET  /api/owner/waitlist/
  - OwnerPushSubscribeView  POST/DELETE /api/owner/push-subscribe/

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.views import WaitlistJoinView, OwnerWaitlistView, OwnerPushSubscribeView


def _future(days=7):
    # Gap 15 Dec: waitlist now enforces the reservation horizon, so the
    # fixed 2026-06-01 fixture dates aged into the past. Always future.
    from datetime import timedelta as _td
    from django.utils import timezone as _tz
    return (_tz.now() + _td(days=days)).isoformat()
from accounts.models import User


# ── Helpers ───────────────────────────────────────────────────────────────────

def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.id = 7
    u.Roles = User.Roles
    return u


def _outsider(tenant_id=99):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1):
    return SimpleNamespace(id=tenant_id, schema_name="tenant1")


def _anon():
    return MagicMock(is_authenticated=False)


# ── WaitlistJoinView ──────────────────────────────────────────────────────────

class WaitlistJoinViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = WaitlistJoinView.as_view()

    def _post(self, data):
        req = self.factory.post("/api/waitlist/", data, format="json")
        req.user = _anon()
        return self.view(req)

    # ── Validation ────────────────────────────────────────────────────────────

    def test_missing_name_returns_400(self):
        resp = self._post({
            "phone": "0612345678",
            "booked_for": _future(),
        })
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("name", resp.data["detail"].lower())

    def test_short_name_returns_400(self):
        resp = self._post({
            "name": "A",
            "phone": "0612345678",
            "booked_for": _future(),
        })
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_phone_and_email_returns_400(self):
        resp = self._post({
            "name": "Alice",
            "booked_for": _future(),
        })
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_booked_for_returns_400(self):
        resp = self._post({
            "name": "Alice",
            "phone": "0612345678",
        })
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_booked_for_returns_400(self):
        resp = self._post({
            "name": "Alice",
            "phone": "0612345678",
            "booked_for": "not-a-date",
        })
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ── Honeypot ──────────────────────────────────────────────────────────────

    def test_honeypot_filled_returns_200_silently(self):
        """Filled hp field (bot detection) → silent 200 without creating entry."""
        with patch("menu.views.WaitlistEntry") as mock_we:
            resp = self._post({
                "name": "Bot",
                "phone": "0612345678",
                "booked_for": _future(),
                "hp": "I am a bot",
            })
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_we.objects.create.assert_not_called()

    # ── Happy path ────────────────────────────────────────────────────────────

    def test_valid_request_with_phone_returns_201(self):
        entry = MagicMock()
        entry.id = 42
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.create.return_value = entry
            resp = self._post({
                "name": "Alice",
                "phone": "0612345678",
                "booked_for": _future(),
            })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["status"], "waitlisted")
        self.assertEqual(resp.data["id"], 42)

    def test_valid_request_with_email_only_returns_201(self):
        entry = MagicMock()
        entry.id = 43
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.create.return_value = entry
            resp = self._post({
                "name": "Bob",
                "email": "bob@example.com",
                "booked_for": _future(),
                "party_size": 4,
            })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_party_size_invalid_refused(self):
        # Next91 A: hard 400 over silent fallback to 1
        # (reversible default, eye question).
        entry = MagicMock()
        entry.id = 44
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.create.return_value = entry
            resp = self._post({
                "name": "Carol",
                "phone": "0612345678",
                "booked_for": _future(),
                "party_size": "not-a-number",
            })
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        mock_we.objects.create.assert_not_called()


# ── OwnerWaitlistView ─────────────────────────────────────────────────────────

class OwnerWaitlistViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerWaitlistView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        url = "/api/owner/waitlist/"
        if params:
            url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        req = self.factory.get(url)
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_invalid_date_returns_400(self):
        resp = self._get(params={"date": "not-a-date"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_returns_results_and_count(self):
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.all.return_value.order_by.return_value.values.return_value = []
            resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("results", resp.data)
        self.assertIn("count", resp.data)

    def test_returns_entries(self):
        entry = {
            "id": 1,
            "booked_for": None,
            "party_size": 2,
            "name": "Alice",
            "phone": "0612345678",
            "email": "",
            "notes": "",
            "status": "pending",
            "notified_at": None,
            "created_at": None,
        }
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.all.return_value.order_by.return_value.values.return_value = [entry]
            resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["count"], 1)

    def test_date_filter_is_applied(self):
        with patch("menu.views.WaitlistEntry") as mock_we:
            qs_all = MagicMock()
            mock_we.objects.all.return_value = qs_all
            qs_filtered = MagicMock()
            qs_all.filter.return_value = qs_filtered
            qs_filtered.order_by.return_value.values.return_value = []
            with patch("menu.views.datetime") as mock_dt:
                from datetime import datetime as real_dt
                mock_dt.side_effect = real_dt
                resp = self._get(params={"date": "2026-06-01"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        qs_all.filter.assert_called_once()

    def test_date_filter_uses_tenant_timezone(self):
        """R9-21: ?date= filters by the TENANT-local day, not the server day.

        A Paris tenant asking for 2026-11-29 must get the window [Nov 29
        00:00+01:00, Nov 30 00:00+01:00) — entries at 00:30 UTC (= 01:30
        local) belong to it, and the old UTC window would have missed them."""
        from datetime import datetime as _dt
        from zoneinfo import ZoneInfo

        paris = ZoneInfo("Europe/Paris")
        tenant = SimpleNamespace(
            id=1, schema_name="tenant1",
            profile=SimpleNamespace(timezone="Europe/Paris"),
        )
        with patch("menu.views.WaitlistEntry") as mock_we:
            qs_all = MagicMock()
            mock_we.objects.all.return_value = qs_all
            qs_filtered = MagicMock()
            qs_all.filter.return_value = qs_filtered
            qs_filtered.order_by.return_value.values.return_value = []
            resp = self._get(tenant=tenant, params={"date": "2026-11-29"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        qs_all.filter.assert_called_once_with(
            booked_for__gte=_dt(2026, 11, 29, 0, 0, tzinfo=paris),
            booked_for__lt=_dt(2026, 11, 30, 0, 0, tzinfo=paris),
        )

    def test_date_filter_window_is_exactly_the_local_day_across_dst(self):
        """R9-21: the ?date= window is exactly [00:00, 24:00) LOCAL time.

        Spring-forward 2026-03-29 spans 23 h, fall-back 2026-10-25 spans 25 h
        — on CPython, aware datetime ± timedelta is wall-clock arithmetic, so
        the old `+ timedelta(days=1)` form already gave the right bounds; the
        date-component form survives a move past astimezone(UTC), where a 24 h
        absolute step WOULD land an hour late / early on those days. Elapsed
        time is measured in UTC: two
        aware datetimes sharing one ZoneInfo subtract as wall-clock time
        in CPython, so a plain `end - start` would read 24 h on both days."""
        from datetime import timedelta as _td, timezone as _utc
        from zoneinfo import ZoneInfo

        paris = ZoneInfo("Europe/Paris")
        tenant = SimpleNamespace(
            id=1, schema_name="tenant1",
            profile=SimpleNamespace(timezone="Europe/Paris"),
        )

        def _window(date_raw):
            with patch("menu.views.WaitlistEntry") as mock_we:
                qs_all = MagicMock()
                mock_we.objects.all.return_value = qs_all
                qs_filtered = MagicMock()
                qs_all.filter.return_value = qs_filtered
                qs_filtered.order_by.return_value.values.return_value = []
                resp = self._get(tenant=tenant, params={"date": date_raw})
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            kwargs = qs_all.filter.call_args.kwargs
            return kwargs["booked_for__gte"], kwargs["booked_for__lt"]

        start, end = _window("2026-03-29")
        self.assertEqual(
            end.astimezone(_utc.utc) - start.astimezone(_utc.utc),
            _td(hours=23), "spring-forward day is 23 h",
        )
        self.assertEqual(start.utcoffset(), _td(hours=1))
        self.assertEqual(end.utcoffset(), _td(hours=2))
        start, end = _window("2026-10-25")
        self.assertEqual(
            end.astimezone(_utc.utc) - start.astimezone(_utc.utc),
            _td(hours=25), "fall-back day is 25 h",
        )
        self.assertEqual(start.utcoffset(), _td(hours=2))
        self.assertEqual(end.utcoffset(), _td(hours=1))


# ── OwnerPushSubscribeView ────────────────────────────────────────────────────

class OwnerPushSubscribeViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerPushSubscribeView.as_view()

    def _post(self, data, user=None, tenant=None):
        req = self.factory.post("/api/owner/push-subscribe/", data, format="json")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def _delete(self, data=None, user=None, tenant=None):
        req = self.factory.delete("/api/owner/push-subscribe/", data or {}, format="json")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    # ── Auth ──────────────────────────────────────────────────────────────────

    def test_post_outsider_returns_403(self):
        resp = self._post(
            {"endpoint": "https://example.com/push", "p256dh": "key", "auth": "authkey"},
            user=_outsider(),
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_delete_outsider_returns_403(self):
        resp = self._delete(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    # ── POST validation ───────────────────────────────────────────────────────

    def test_post_missing_endpoint_returns_400(self):
        resp = self._post({"p256dh": "key", "auth": "authkey"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_missing_p256dh_returns_400(self):
        resp = self._post({"endpoint": "https://example.com/push", "auth": "authkey"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_missing_auth_returns_400(self):
        resp = self._post({"endpoint": "https://example.com/push", "p256dh": "key"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ── POST happy path ───────────────────────────────────────────────────────

    def test_post_valid_subscription_returns_201(self):
        with patch("menu.models.PushSubscription") as mock_ps:
            mock_ps.objects.filter.return_value.exclude.return_value.count.return_value = 0
            mock_ps.objects.update_or_create.return_value = (MagicMock(), True)
            resp = self._post({
                "endpoint": "https://fcm.googleapis.com/push/abc",
                "p256dh": "BNtest_key_here",
                "auth": "auth_secret",
            })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertTrue(resp.data["subscribed"])

    def test_post_stores_with_correct_fields(self):
        with patch("menu.models.PushSubscription") as mock_ps:
            mock_ps.objects.filter.return_value.exclude.return_value.count.return_value = 0
            mock_ps.objects.update_or_create.return_value = (MagicMock(), True)
            self._post({
                "endpoint": "https://fcm.googleapis.com/push/abc",
                "p256dh": "BNtest_key_here",
                "auth": "auth_secret",
            })
        _, kwargs = mock_ps.objects.update_or_create.call_args
        self.assertEqual(kwargs["endpoint"], "https://fcm.googleapis.com/push/abc")
        self.assertEqual(kwargs["defaults"]["p256dh"], "BNtest_key_here")
        # Heavy29-D: auth secret stored Fernet-encrypted, not raw.
        stored_auth = kwargs["defaults"]["auth_encrypted"]
        self.assertTrue(stored_auth.startswith("enc:v1:"))
        self.assertNotIn("auth_secret", stored_auth)
        from config.secret_crypto import decrypt_push_auth
        self.assertEqual(decrypt_push_auth(stored_auth), "auth_secret")

    # ── DELETE ────────────────────────────────────────────────────────────────

    def test_delete_with_endpoint_returns_204(self):
        with patch("menu.models.PushSubscription") as mock_ps:
            mock_ps.objects.filter.return_value.delete.return_value = (1, {})
            resp = self._delete({"endpoint": "https://fcm.googleapis.com/push/abc"})
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)

    def test_delete_without_endpoint_returns_204(self):
        with patch("menu.models.PushSubscription"):
            resp = self._delete({})
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
