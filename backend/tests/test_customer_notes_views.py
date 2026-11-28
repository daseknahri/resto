"""
Tests for OwnerCustomerNotesView and OwnerCustomerLoyaltyGrantView.

  PATCH /api/owner/customers/<id>/notes/
  POST  /api/owner/customers/<id>/loyalty-grant/

All tests are SimpleTestCase (no database). ORM calls are fully mocked.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from accounts.models import User
from menu.views import OwnerCustomerLoyaltyGrantView, OwnerCustomerNotesView


# ── Helpers ────────────────────────────────────────────────────────────────────

def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.pk = 10
    u.id = 10
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _staff(tenant_id=1):
    """An authenticated NON-owner (tenant staff). RISK AUTHZ-1: pin is_superuser /
    is_platform_admin False — user_owns_tenant_id short-circuits True on a truthy value,
    and a spec=User mock returns a truthy Mock for any unset attribute, so a "staff"
    fixture that skipped these would read as a SUPERUSER and be wrongly allowed."""
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.pk = 20
    u.id = 20
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _anon():
    u = MagicMock(spec=User)
    u.is_authenticated = False
    u.is_active = False  # prevent SessionAuthentication from "succeeding" on the mock
    return u


def _tenant(tid=1):
    return SimpleNamespace(id=tid, slug="demo", name="Demo Restaurant")


def _factory():
    return APIRequestFactory()


# ── OwnerCustomerNotesView ──────────────────────────────────────────────────────

class OwnerCustomerNotesViewTests(SimpleTestCase):

    def setUp(self):
        # The view now gates on an "ordered here" check (Order.objects.filter(...).exists())
        # before the upsert. Default it True so the existing mutation-path tests still
        # exercise update_or_create; individual tests flip it False for the no_orders 404.
        _order_patcher = patch("menu.views.Order")
        self.MockOrder = _order_patcher.start()
        self.addCleanup(_order_patcher.stop)
        self.MockOrder.objects.filter.return_value.exists.return_value = True

    def _patch_req(self, data, user=None):
        req = _factory().patch(
            "/api/owner/customers/42/notes/", data, format="json"
        )
        req.user = user or _owner()
        req.tenant = _tenant()
        return req

    @patch("menu.views._is_tenant_owner", return_value=True)
    @patch("menu.views.CustomerNote")
    def test_no_orders_here_is_404(self, MockNote, _mock_owner):
        """Customer never ordered at this restaurant → 404 no_orders, no upsert."""
        self.MockOrder.objects.filter.return_value.exists.return_value = False
        resp = OwnerCustomerNotesView.as_view()(self._patch_req({"notes": "x"}), customer_id=42)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["code"], "no_orders")
        MockNote.objects.update_or_create.assert_not_called()

    @patch("menu.views._is_tenant_owner", return_value=True)
    @patch("menu.views.CustomerNote")
    def test_patch_saves_notes(self, MockNote, _mock_owner):
        note_obj = MagicMock()
        note_obj.notes = "VIP customer"
        MockNote.objects.update_or_create.return_value = (note_obj, True)
        resp = OwnerCustomerNotesView.as_view()(self._patch_req({"notes": "VIP customer"}), customer_id=42)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["notes"], "VIP customer")
        MockNote.objects.update_or_create.assert_called_once_with(
            customer_id=42, defaults={"notes": "VIP customer"}
        )

    @patch("menu.views._is_tenant_owner", return_value=True)
    @patch("menu.views.CustomerNote")
    def test_patch_strips_whitespace(self, MockNote, _mock_owner):
        note_obj = MagicMock()
        note_obj.notes = "trimmed"
        MockNote.objects.update_or_create.return_value = (note_obj, True)
        OwnerCustomerNotesView.as_view()(self._patch_req({"notes": "  trimmed  "}), customer_id=42)
        MockNote.objects.update_or_create.assert_called_once_with(
            customer_id=42, defaults={"notes": "trimmed"}
        )

    @patch("menu.views._is_tenant_owner", return_value=True)
    @patch("menu.views.CustomerNote")
    def test_patch_empty_string_clears_notes(self, MockNote, _mock_owner):
        note_obj = MagicMock()
        note_obj.notes = ""
        MockNote.objects.update_or_create.return_value = (note_obj, False)
        resp = OwnerCustomerNotesView.as_view()(self._patch_req({"notes": ""}), customer_id=99)
        self.assertEqual(resp.status_code, 200)
        MockNote.objects.update_or_create.assert_called_once_with(
            customer_id=99, defaults={"notes": ""}
        )

    @patch("menu.views._is_tenant_owner", return_value=True)
    @patch("menu.views.CustomerNote")
    def test_missing_notes_key_treated_as_empty(self, MockNote, _mock_owner):
        """Request without a 'notes' key treats it as empty string."""
        note_obj = MagicMock()
        note_obj.notes = ""
        MockNote.objects.update_or_create.return_value = (note_obj, True)
        resp = OwnerCustomerNotesView.as_view()(self._patch_req({}), customer_id=42)
        self.assertEqual(resp.status_code, 200)
        MockNote.objects.update_or_create.assert_called_once_with(
            customer_id=42, defaults={"notes": ""}
        )

    @patch("menu.views._is_tenant_owner", return_value=True)
    @patch("menu.views.CustomerNote")
    def test_response_includes_customer_id(self, MockNote, _mock_owner):
        note_obj = MagicMock()
        note_obj.notes = "note"
        MockNote.objects.update_or_create.return_value = (note_obj, True)
        resp = OwnerCustomerNotesView.as_view()(self._patch_req({"notes": "note"}), customer_id=77)
        self.assertEqual(resp.data["customer_id"], 77)

    def test_non_owner_gets_403(self):
        # RISK AUTHZ-1: owner check is now permission_classes=[IsTenantOwnerAccessDenied]
        # (DRF dispatch) — drive a REAL non-owner (staff) principal; the old
        # _is_tenant_owner=False patch is now a no-op (the view doesn't call it).
        resp = OwnerCustomerNotesView.as_view()(
            self._patch_req({"notes": "x"}, user=_staff()), customer_id=42
        )
        self.assertEqual(resp.status_code, 403)

    def test_unauthenticated_gets_403(self):
        req = _factory().patch(
            "/api/owner/customers/42/notes/", {"notes": "x"}, format="json"
        )
        req.user = _anon()
        req.tenant = _tenant()
        resp = OwnerCustomerNotesView.as_view()(req, customer_id=42)
        self.assertIn(resp.status_code, (401, 403))

    @patch("menu.views._is_tenant_owner", return_value=True)
    @patch("menu.views.CustomerNote")
    def test_upserts_existing_record(self, MockNote, _mock_owner):
        """update_or_create handles both create and update transparently."""
        note_obj = MagicMock()
        note_obj.notes = "updated"
        # Second call: created=False (upsert of existing)
        MockNote.objects.update_or_create.return_value = (note_obj, False)
        resp = OwnerCustomerNotesView.as_view()(self._patch_req({"notes": "updated"}), customer_id=42)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["notes"], "updated")


# ── OwnerCustomerLoyaltyGrantView ───────────────────────────────────────────────

class _FakeDoesNotExist(Exception):
    """Substitute for Customer.DoesNotExist in mock tests."""


class OwnerCustomerLoyaltyGrantViewTests(SimpleTestCase):

    def setUp(self):
        # The view now gates on an "ordered here" check (Order.objects.filter(...).exists())
        # after delta validation and before touching the global Customer.loyalty_points.
        # Default it True so the existing mutation-path tests still run; flip False for 404.
        _order_patcher = patch("menu.views.Order")
        self.MockOrder = _order_patcher.start()
        self.addCleanup(_order_patcher.stop)
        self.MockOrder.objects.filter.return_value.exists.return_value = True

    def _post_req(self, data, user=None):
        req = _factory().post(
            "/api/owner/customers/42/loyalty-grant/", data, format="json"
        )
        req.user = user or _owner()
        req.tenant = _tenant()
        return req

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_no_orders_here_is_404(self, _):
        """Customer with no orders at THIS tenant → 404 no_orders; the global
        loyalty balance is never touched (cross-tenant IDOR guard)."""
        self.MockOrder.objects.filter.return_value.exists.return_value = False
        with patch("accounts.models.Customer") as MockCust:
            MockCust.DoesNotExist = _FakeDoesNotExist
            resp = OwnerCustomerLoyaltyGrantView.as_view()(
                self._post_req({"delta": 5000}), customer_id=9999
            )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["code"], "no_orders")
        MockCust.objects.select_for_update.assert_not_called()

    def test_non_owner_gets_403(self):
        # RISK AUTHZ-1: drive a REAL non-owner (staff); the _is_tenant_owner patch is dead.
        resp = OwnerCustomerLoyaltyGrantView.as_view()(
            self._post_req({"delta": 50}, user=_staff()), customer_id=42
        )
        self.assertEqual(resp.status_code, 403)

    def test_unauthenticated_gets_403(self):
        req = _factory().post(
            "/api/owner/customers/42/loyalty-grant/", {"delta": 50}, format="json"
        )
        req.user = _anon()
        req.tenant = _tenant()
        resp = OwnerCustomerLoyaltyGrantView.as_view()(req, customer_id=42)
        self.assertIn(resp.status_code, (401, 403))

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_non_integer_delta_is_400(self, _):
        resp = OwnerCustomerLoyaltyGrantView.as_view()(
            self._post_req({"delta": "not-a-number"}), customer_id=42
        )
        self.assertEqual(resp.status_code, 400)

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_missing_delta_is_400(self, _):
        resp = OwnerCustomerLoyaltyGrantView.as_view()(self._post_req({}), customer_id=42)
        self.assertEqual(resp.status_code, 400)

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_delta_over_max_positive_is_400(self, _):
        resp = OwnerCustomerLoyaltyGrantView.as_view()(
            self._post_req({"delta": 200_000}), customer_id=42
        )
        self.assertEqual(resp.status_code, 400)

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_delta_over_max_negative_is_400(self, _):
        resp = OwnerCustomerLoyaltyGrantView.as_view()(
            self._post_req({"delta": -200_000}), customer_id=42
        )
        self.assertEqual(resp.status_code, 400)

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_customer_not_found_is_404(self, _):
        with patch("accounts.models.Customer") as MockCust:
            MockCust.DoesNotExist = _FakeDoesNotExist
            MockCust.objects.select_for_update.return_value.get.side_effect = _FakeDoesNotExist()
            with patch("django.db.transaction.atomic") as mock_tx:
                mock_tx.return_value.__enter__ = MagicMock(return_value=None)
                mock_tx.return_value.__exit__ = MagicMock(return_value=False)
                resp = OwnerCustomerLoyaltyGrantView.as_view()(
                    self._post_req({"delta": 50}), customer_id=9999
                )
        self.assertEqual(resp.status_code, 404)

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_grant_adds_points(self, _):
        mock_cust = MagicMock()
        mock_cust.loyalty_points = 100
        mock_cust.save = MagicMock()
        with patch("accounts.models.Customer") as MockCust:
            MockCust.DoesNotExist = _FakeDoesNotExist
            MockCust.objects.select_for_update.return_value.get.return_value = mock_cust
            with patch("django.db.transaction.atomic") as mock_tx:
                mock_tx.return_value.__enter__ = MagicMock(return_value=None)
                mock_tx.return_value.__exit__ = MagicMock(return_value=False)
                with patch("menu.models.LoyaltyTransaction") as MockLT:
                    resp = OwnerCustomerLoyaltyGrantView.as_view()(
                        self._post_req({"delta": 50}), customer_id=42
                    )
                    MockLT.objects.create.assert_called_once()
                    _, _lt_kwargs = MockLT.objects.create.call_args
                    self.assertEqual(_lt_kwargs["customer_id"], 42)
                    self.assertEqual(_lt_kwargs["delta"], 50)
                    self.assertEqual(_lt_kwargs["balance_after"], 150)
                    self.assertEqual(_lt_kwargs["reason"], "")
                    self.assertEqual(_lt_kwargs["actor_user_id"], 10)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["loyalty_points"], 150)
        self.assertEqual(mock_cust.loyalty_points, 150)

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_deduct_removes_points(self, _):
        mock_cust = MagicMock()
        mock_cust.loyalty_points = 80
        mock_cust.save = MagicMock()
        with patch("accounts.models.Customer") as MockCust:
            MockCust.DoesNotExist = _FakeDoesNotExist
            MockCust.objects.select_for_update.return_value.get.return_value = mock_cust
            with patch("django.db.transaction.atomic") as mock_tx:
                mock_tx.return_value.__enter__ = MagicMock(return_value=None)
                mock_tx.return_value.__exit__ = MagicMock(return_value=False)
                with patch("menu.models.LoyaltyTransaction") as MockLT:
                    resp = OwnerCustomerLoyaltyGrantView.as_view()(
                        self._post_req({"delta": -30}), customer_id=42
                    )
                    MockLT.objects.create.assert_called_once()
                    _, _lt_kwargs = MockLT.objects.create.call_args
                    self.assertEqual(_lt_kwargs["delta"], -30)
                    self.assertEqual(_lt_kwargs["balance_after"], 50)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["loyalty_points"], 50)

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_balance_floored_at_zero(self, _):
        """Deducting more than the current balance floors at 0, not negative."""
        mock_cust = MagicMock()
        mock_cust.loyalty_points = 30
        mock_cust.save = MagicMock()
        with patch("accounts.models.Customer") as MockCust:
            MockCust.DoesNotExist = _FakeDoesNotExist
            MockCust.objects.select_for_update.return_value.get.return_value = mock_cust
            with patch("django.db.transaction.atomic") as mock_tx:
                mock_tx.return_value.__enter__ = MagicMock(return_value=None)
                mock_tx.return_value.__exit__ = MagicMock(return_value=False)
                with patch("menu.models.LoyaltyTransaction") as MockLT:
                    resp = OwnerCustomerLoyaltyGrantView.as_view()(
                        self._post_req({"delta": -9999}), customer_id=42
                    )
                    MockLT.objects.create.assert_called_once()
                    _, _lt_kwargs = MockLT.objects.create.call_args
                    self.assertEqual(_lt_kwargs["delta"], -9999)
                    self.assertEqual(_lt_kwargs["balance_after"], 0)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["loyalty_points"], 0)
        self.assertEqual(mock_cust.loyalty_points, 0)

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_grant_writes_audit_row_with_reason(self, _):
        """R7-26: POST delta -500 reason 'fraud' → balance moves by -500 AND an
        audit row exists carrying delta -500, the actor, and reason 'fraud'."""
        mock_cust = MagicMock()
        mock_cust.loyalty_points = 1000
        mock_cust.save = MagicMock()
        with patch("accounts.models.Customer") as MockCust:
            MockCust.DoesNotExist = _FakeDoesNotExist
            MockCust.objects.select_for_update.return_value.get.return_value = mock_cust
            with patch("django.db.transaction.atomic") as mock_tx:
                mock_tx.return_value.__enter__ = MagicMock(return_value=None)
                mock_tx.return_value.__exit__ = MagicMock(return_value=False)
                with patch("menu.models.LoyaltyTransaction") as MockLT:
                    resp = OwnerCustomerLoyaltyGrantView.as_view()(
                        self._post_req({"delta": -500, "reason": "fraud"}), customer_id=42
                    )
                    MockLT.objects.create.assert_called_once()
                    _, _lt_kwargs = MockLT.objects.create.call_args
                    self.assertEqual(_lt_kwargs["delta"], -500)
                    self.assertEqual(_lt_kwargs["balance_after"], 500)
                    self.assertEqual(_lt_kwargs["reason"], "fraud")
                    self.assertEqual(_lt_kwargs["actor_user_id"], 10)
                    self.assertEqual(_lt_kwargs["customer_id"], 42)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["loyalty_points"], 500)
        self.assertIsNotNone(resp.data["transaction_id"])

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_zero_delta_writes_no_audit_row(self, _):
        """R7-26: a delta of 0 is a no-op — no audit row, transaction_id null."""
        mock_cust = MagicMock()
        mock_cust.loyalty_points = 100
        mock_cust.save = MagicMock()
        with patch("accounts.models.Customer") as MockCust:
            MockCust.DoesNotExist = _FakeDoesNotExist
            MockCust.objects.select_for_update.return_value.get.return_value = mock_cust
            with patch("django.db.transaction.atomic") as mock_tx:
                mock_tx.return_value.__enter__ = MagicMock(return_value=None)
                mock_tx.return_value.__exit__ = MagicMock(return_value=False)
                with patch("menu.models.LoyaltyTransaction") as MockLT:
                    resp = OwnerCustomerLoyaltyGrantView.as_view()(
                        self._post_req({"delta": 0}), customer_id=42
                    )
                    MockLT.objects.create.assert_not_called()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["loyalty_points"], 100)
        self.assertIsNone(resp.data["transaction_id"])

    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_get_history_lists_audit_rows(self, _):
        """R7-26: GET history shows the audit rows (newest first)."""
        from datetime import datetime, timezone as _dt_tz
        from types import SimpleNamespace as _NS
        row = _NS(id=7, delta=-500, balance_after=500, reason="fraud",
                  actor_user_id=10, actor_name="Owner",
                  created_at=datetime(2026, 11, 28, 12, 0, tzinfo=_dt_tz.utc))
        req = _factory().get("/api/owner/customers/42/loyalty-grant/")
        req.user = _owner()
        req.tenant = _tenant()
        with patch("menu.models.LoyaltyTransaction") as MockLT:
            MockLT.objects.filter.return_value.order_by.return_value.__getitem__.return_value = [row]
            resp = OwnerCustomerLoyaltyGrantView.as_view()(req, customer_id=42)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["customer_id"], 42)
        self.assertEqual(len(resp.data["transactions"]), 1)
        self.assertEqual(resp.data["transactions"][0]["reason"], "fraud")
        self.assertEqual(resp.data["transactions"][0]["delta"], -500)
        self.assertEqual(resp.data["transactions"][0]["balance_after"], 500)
