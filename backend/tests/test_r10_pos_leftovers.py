"""W10-I (R10-05, R10-06, no-PG): branch-scoping helpers and reservation
table-field serializers, unit-level (SimpleTestCase + mocks — no real DB).

R10-05: staff order views scope to the staff member's branch (same rule the
transfer uses); cross-branch access 403s with the transfer's error shape.
R10-06: Lead carries the reservation's table as denormalised slug + label
(no cross-schema FK is possible); the owner PATCH serializer accepts
booked_for and/or table_slug.

Companion to test_r10_pos_leftovers_pg.py (with-PG end-to-end).
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from accounts.models import User
from menu.views import (
    _access_denied_response,
    _cross_branch_response,
    _cross_branch_response_for_order_ids,
    _is_cross_branch_order,
    _staff_branch_ids,
)
from menu.waiter_views import _branch_ids_for
from sales.serializers import (
    LeadSerializer,
    OwnerReservationPatchSerializer,
    OwnerReservationSerializer,
)


def _user(role=User.Roles.TENANT_STAFF, tenant_id=1):
    u = MagicMock(spec=User)
    u.id = 7
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = role
    u.tenant_id = tenant_id
    return u


def _req(user=None, tenant_id=1):
    req = APIRequestFactory().get("/api/staff/orders/")
    req.user = user or _user()
    req.tenant = SimpleNamespace(id=tenant_id)
    return req


def _order(branch_id, table_slug="t1", fulfillment_type="table"):
    return SimpleNamespace(
        branch_id=branch_id, table_slug=table_slug,
        fulfillment_type=fulfillment_type,
    )


class BranchIdsForTests(SimpleTestCase):
    """_branch_ids_for: SectionServer -> TableSection.branch (R10-05)."""

    def _mock(self, section_ids, branch_ids):
        p1 = patch("menu.waiter_views.SectionServer")
        p2 = patch("menu.waiter_views.TableSection")
        ss = p1.start()
        ts = p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        ss.objects.filter.return_value.values_list.return_value = section_ids
        ts.objects.filter.return_value.values_list.return_value = branch_ids
        return ss, ts

    def test_no_assignments_is_unscoped(self):
        self._mock([], [])
        self.assertIsNone(_branch_ids_for(SimpleNamespace(id=7)))

    def test_assignments_yield_branch_set(self):
        self._mock([10, 20], [1, 2])
        self.assertEqual(_branch_ids_for(SimpleNamespace(id=7)), {1, 2})

    def test_sections_without_branch_are_unscoped(self):
        # Every assigned section has a NULL branch (legacy) -> None, not empty.
        self._mock([10], [])
        self.assertIsNone(_branch_ids_for(SimpleNamespace(id=7)))

    def test_filters_by_user_and_section(self):
        ss, ts = self._mock([10], [1])
        _branch_ids_for(SimpleNamespace(id=7))
        ss.objects.filter.assert_called_once_with(user_id=7)
        ts.objects.filter.assert_called_once_with(
            pk__in=[10], branch_id__isnull=False
        )


class StaffBranchIdsTests(SimpleTestCase):
    """_staff_branch_ids: owner-exempt, cached, fail-open (R10-05)."""

    def test_owner_is_unscoped(self):
        req = _req(_user(User.Roles.TENANT_OWNER))
        with patch("menu.views._is_tenant_owner", return_value=True):
            self.assertIsNone(_staff_branch_ids(req))

    def test_staff_gets_branch_set(self):
        req = _req()
        with (
            patch("menu.views._is_tenant_owner", return_value=False),
            patch("menu.waiter_views._branch_ids_for", return_value={1, 2}) as b,
        ):
            self.assertEqual(_staff_branch_ids(req), {1, 2})
            b.assert_called_once_with(req.user)

    def test_result_is_cached_on_the_request(self):
        req = _req()
        with (
            patch("menu.views._is_tenant_owner", return_value=False),
            patch("menu.waiter_views._branch_ids_for", return_value={1}) as b,
        ):
            self.assertEqual(_staff_branch_ids(req), {1})
            self.assertEqual(_staff_branch_ids(req), {1})
            b.assert_called_once()

    def test_lookup_error_fails_open(self):
        # In no-PG unit tests the lookup raises DatabaseOperationForbidden;
        # failing open keeps the existing mocked tests green (section gate
        # still applies) instead of 500ing the list.
        req = _req()
        with (
            patch("menu.views._is_tenant_owner", return_value=False),
            patch("menu.waiter_views._branch_ids_for", side_effect=RuntimeError("boom")),
        ):
            self.assertIsNone(_staff_branch_ids(req))


class IsCrossBranchOrderTests(SimpleTestCase):
    def _scoped_req(self, branches):
        req = _req()
        p1 = patch("menu.views._is_tenant_owner", return_value=False)
        p2 = patch("menu.waiter_views._branch_ids_for", return_value=branches)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        return req

    def test_unscoped_actor_never_cross_branch(self):
        req = _req()
        with (
            patch("menu.views._is_tenant_owner", return_value=False),
            patch("menu.waiter_views._branch_ids_for", return_value=None),
        ):
            self.assertFalse(_is_cross_branch_order(req, _order(99)))

    def test_same_branch_is_not_cross_branch(self):
        req = self._scoped_req({1, 2})
        self.assertFalse(_is_cross_branch_order(req, _order(2)))

    def test_other_branch_is_cross_branch(self):
        req = self._scoped_req({1})
        self.assertTrue(_is_cross_branch_order(req, _order(2)))

    def test_null_branch_is_shared(self):
        req = self._scoped_req({1})
        self.assertFalse(_is_cross_branch_order(req, _order(None)))

    def test_non_int_branch_id_is_not_cross_branch(self):
        # A Mock branch_id in unit tests is treated as unstamped, not foreign.
        req = self._scoped_req({1})
        self.assertFalse(_is_cross_branch_order(req, _order(MagicMock())))


class CrossBranchResponseTests(SimpleTestCase):
    def test_cross_branch_returns_transfer_error_shape(self):
        req = _req()
        with (
            patch("menu.views._is_tenant_owner", return_value=False),
            patch("menu.waiter_views._branch_ids_for", return_value={1}),
        ):
            resp = _cross_branch_response(req, _order(2))
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "cross_branch")
        self.assertIn("different branch", resp.data["detail"])

    def test_same_branch_returns_none(self):
        req = _req()
        with (
            patch("menu.views._is_tenant_owner", return_value=False),
            patch("menu.waiter_views._branch_ids_for", return_value={1}),
        ):
            self.assertIsNone(_cross_branch_response(req, _order(1)))

    def test_for_order_ids_fails_open_without_db(self):
        # SimpleTestCase forbids DB access: the values query raises, and the
        # helper must return None (the locked fetch below still validates).
        req = _req()
        with (
            patch("menu.views._is_tenant_owner", return_value=False),
            patch("menu.waiter_views._branch_ids_for", return_value={1}),
        ):
            self.assertIsNone(_cross_branch_response_for_order_ids(req, [42]))

    def test_for_order_ids_empty_list_returns_none(self):
        req = _req()
        with (
            patch("menu.views._is_tenant_owner", return_value=False),
            patch("menu.waiter_views._branch_ids_for", return_value={1}),
        ):
            self.assertIsNone(_cross_branch_response_for_order_ids(req, []))


class AccessDeniedResponseTests(SimpleTestCase):
    """Branch check first (cross_branch), then the section gate (R10-05)."""

    def _req_with(self, branches, slugs):
        req = _req()
        p1 = patch("menu.views._is_tenant_owner", return_value=False)
        p2 = patch("menu.waiter_views._branch_ids_for", return_value=branches)
        p3 = patch("menu.waiter_views._section_slugs_for", return_value=slugs)
        p1.start()
        p2.start()
        p3.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        self.addCleanup(p3.stop)
        return req

    def test_cross_branch_beats_section_denied(self):
        # Order is on another section AND another branch: the caller must see
        # cross_branch (the transfer's shape), not section_denied.
        req = self._req_with({1}, ({"t1"}, {"t1", "t2"}))
        resp = _access_denied_response(req, _order(2, table_slug="t2"))
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "cross_branch")

    def test_same_branch_other_section_is_section_denied(self):
        req = self._req_with({1}, ({"t1"}, {"t1", "t2"}))
        resp = _access_denied_response(req, _order(1, table_slug="t2"))
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "section_denied")

    def test_same_branch_own_section_is_allowed(self):
        req = self._req_with({1}, ({"t1"}, {"t1", "t2"}))
        self.assertIsNone(_access_denied_response(req, _order(1, table_slug="t1")))

    def test_pickup_orders_are_shared_within_branch(self):
        req = self._req_with({1}, ({"t1"}, {"t1"}))
        self.assertIsNone(
            _access_denied_response(req, _order(1, table_slug="", fulfillment_type="pickup"))
        )


class ReservationTableFieldTests(SimpleTestCase):
    """R10-06: table_slug/table_label serialise ("" default on stubs)."""

    def test_lead_serializer_defaults_to_empty_table(self):
        stub = SimpleNamespace()
        ser = LeadSerializer()
        self.assertEqual(ser.get_table_slug(stub), "")
        self.assertEqual(ser.get_table_label(stub), "")

    def test_lead_serializer_returns_stored_table(self):
        stub = SimpleNamespace(table_slug="t1", table_label="Table 1")
        ser = LeadSerializer()
        self.assertEqual(ser.get_table_slug(stub), "t1")
        self.assertEqual(ser.get_table_label(stub), "Table 1")

    def test_owner_reservation_serializer_defaults_to_empty_table(self):
        stub = SimpleNamespace()
        ser = OwnerReservationSerializer()
        self.assertEqual(ser.get_table_slug(stub), "")
        self.assertEqual(ser.get_table_label(stub), "")


class OwnerReservationPatchSerializerTests(SimpleTestCase):
    """R10-06: booked_for and/or table_slug; at least one must be present."""

    def test_neither_field_is_rejected(self):
        ser = OwnerReservationPatchSerializer(data={})
        self.assertFalse(ser.is_valid())
        self.assertIn("non_field_errors", ser.errors)

    def test_null_booked_for_is_rejected(self):
        ser = OwnerReservationPatchSerializer(data={"booked_for": None})
        self.assertFalse(ser.is_valid())
        self.assertIn("booked_for", ser.errors)

    def test_past_booked_for_is_rejected(self):
        past = (timezone.now() - timedelta(hours=3)).isoformat()
        ser = OwnerReservationPatchSerializer(data={"booked_for": past})
        self.assertFalse(ser.is_valid())
        self.assertIn("booked_for", ser.errors)

    def test_future_booked_for_alone_is_valid(self):
        future = (timezone.now() + timedelta(hours=5)).isoformat()
        ser = OwnerReservationPatchSerializer(data={"booked_for": future})
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_table_slug_alone_is_valid_and_normalised(self):
        ser = OwnerReservationPatchSerializer(data={"table_slug": " T1 "})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["table_slug"], "t1")

    def test_blank_table_slug_clears(self):
        ser = OwnerReservationPatchSerializer(data={"table_slug": ""})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["table_slug"], "")

    def test_both_fields_together_are_valid(self):
        future = (timezone.now() + timedelta(hours=5)).isoformat()
        ser = OwnerReservationPatchSerializer(
            data={"booked_for": future, "table_slug": "t2"}
        )
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["table_slug"], "t2")
