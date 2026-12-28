"""Kepoli heavy38 Track D: security residuals / fresh lanes.

Base heavy37 integrate 9f8b44c9. Carried: course-fire int() lane,
legacy Arabic-keyed rows (documented, no blind backfill -- unique
GuestCodPhoneFlag collision + unrecoverable NotificationLog hash),
huge-int/unicode lanes not swept, PII/log/analytics redaction,
non-object bodies at direct-call doors. Wallet OFF incl. legacy.
"""
import math
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

AR_2 = "\u0662"       # Arabic-Indic 2
AR_21 = "\u0662\u0661"  # Arabic-Indic 21
SUPER_2 = "\u00b2"    # superscript 2
HUGE = "9" * 5000


def _req(data, user=None, tenant=None):
    return SimpleNamespace(
        data=data,
        user=user or SimpleNamespace(
            is_authenticated=True, id=7, tenant_id=1,
            get_full_name=lambda: "Owner", first_name="",
            email="o@example.com"),
        tenant=tenant or SimpleNamespace(id=1, slug="demo",
                                         schema_name="demo"),
    )


class CourseFireStrictTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        from menu.views import StaffFireCourseView
        self.view = StaffFireCourseView.as_view()
        for target, kw in (
                ("menu.views._can_access_order", {"return_value": True}),
                ("menu.views._can_kitchen", {"return_value": True}),
                ("menu.views._staff_clocked_in", {"return_value": True})):
            p = mock.patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("tenancy.capabilities.tenant_capability_enabled",
                       return_value=True)
        p.start()
        self.addCleanup(p.stop)
        tx = mock.patch("menu.views.transaction")
        m = tx.start()
        self.addCleanup(tx.stop)
        m.atomic.return_value = nullcontext()

    def _order(self):
        from menu.models import Order
        return SimpleNamespace(
            id=10, status="preparing",
            fulfillment_type=Order.FulfillmentType.TABLE,
            fired_course=1, save=mock.Mock())

    def _post(self, body, order):
        from accounts.models import User
        user = mock.MagicMock(spec=User)
        user.is_authenticated = True
        user.is_superuser = False
        user.is_staff = False
        user.is_platform_admin = False
        user.role = User.Roles.TENANT_STAFF
        user.tenant_id = 1
        user.effective_perm_manage_orders = mock.MagicMock(
            return_value=True)
        req = self.factory.post("/api/staff/orders/10/fire-course/",
                                body, format="json")
        force_authenticate(req, user=user)
        req.tenant = SimpleNamespace(id=1)
        with mock.patch("menu.views.Order.objects") as om, \
                mock.patch("menu.views._pending_confirm_response",
                           return_value=None), \
                mock.patch("menu.views._access_denied_response",
                           return_value=None), \
                mock.patch("menu.views._broadcast_order_change"), \
                mock.patch("menu.views._staff_order_payload",
                           return_value={"ok": True}):
            om.filter.return_value.exists.return_value = True
            om.select_for_update.return_value.prefetch_related \
                .return_value.filter.return_value.first \
                .return_value = order
            om.prefetch_related.return_value.get.return_value = order
            return self.view(req, order_id=10)

    def test_garbage_course_never_fires(self):
        for raw in (True, 2.9, AR_2, SUPER_2, "+2", "2_0", HUGE,
                    [2], {"c": 2}, None, 0, 5):
            order = self._order()
            with self.subTest(raw=str(raw)[:20]):
                resp = self._post({"course": raw}, order)
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["code"], "invalid_course")
                self.assertEqual(order.fired_course, 1)
                order.save.assert_not_called()

    def test_clean_course_fires(self):
        for raw in (2, "2"):
            order = self._order()
            with self.subTest(raw=raw):
                resp = self._post({"course": raw}, order)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(order.fired_course, 2)

    def test_non_object_body_direct_call_refuses(self):
        from menu.views import StaffFireCourseView
        order = self._order()
        with mock.patch("menu.views.Order.objects") as om:
            om.filter.return_value.exists.return_value = True
            resp = StaffFireCourseView().post(_req(["course", 2]), 10)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "invalid_body")
        order.save.assert_not_called()


class SmallIntHelperTests(SimpleTestCase):
    def test_strict_small_int(self):
        from menu.views import _strict_small_int

        self.assertEqual(_strict_small_int(2, 0, 4), 2)
        self.assertEqual(_strict_small_int("2", 0, 4), 2)
        self.assertEqual(_strict_small_int(0, 0, 4), 0)
        for raw in (True, 2.9, 2.0, AR_2, SUPER_2, "+2", "2_0",
                    HUGE, 10 ** 30, [2], None, "", " 2 x"):
            with self.subTest(raw=str(raw)[:20]):
                self.assertIsNone(_strict_small_int(raw, 0, 4))
        self.assertIsNone(_strict_small_int(5, 0, 4))
        self.assertIsNone(_strict_small_int(-1, 0, 4))


class PinSwitchStrictTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        from accounts.views import StaffPinSwitchView
        self.view = StaffPinSwitchView.as_view()

    def _caller(self):
        from accounts.models import User
        u = mock.MagicMock(spec=User)
        u.is_authenticated = True
        u.is_active = True
        u.is_superuser = False
        u.is_staff = False
        u.is_platform_admin = False
        u.role = User.Roles.TENANT_STAFF
        u.tenant_id = 1
        u.id = 20
        u.pk = 20
        u.Roles = User.Roles
        return u

    def _post(self, body):
        req = self.factory.post("/api/staff/pin-switch/", body,
                                format="json")
        req.user = self._caller()
        req.tenant = SimpleNamespace(id=1, slug="demo", name="Demo",
                                     schema_name="demo")
        req.session = {}
        with mock.patch("django.db.transaction.atomic",
                        return_value=nullcontext()):
            return self.view(req)

    def test_garbage_staff_id_never_reaches_lookup(self):
        for raw in (True, 21.9, AR_21, "21_0", HUGE, 10 ** 30,
                    [21], None):
            with self.subTest(raw=str(raw)[:20]), \
                    mock.patch("accounts.models.User.objects") as users:
                resp = self._post({"staff_id": raw, "pin": "2580"})
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["code"], "pin_invalid")
                users.select_for_update.assert_not_called()

    def test_numeric_pin_does_not_switch(self):
        target = mock.MagicMock()
        target.id = 21
        target.staff_pin_hash = make_password("2580")
        target.pin_failed_attempts = 0
        target.pin_locked_until = None
        target.must_change_password = False
        with mock.patch("accounts.models.User.objects") as users, \
                mock.patch("accounts.views.log_admin_action"):
            users.select_for_update.return_value.filter \
                .return_value.first.return_value = target
            resp = self._post({"staff_id": 21, "pin": 2580})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "pin_invalid")
        # A garbage-typed PIN is a failed attempt, never a switch.
        self.assertEqual(target.pin_failed_attempts, 1)

    def test_non_object_body_direct_call_refuses(self):
        from accounts.views import StaffPinSwitchView
        req = _req(["staff_id", 21], user=self._caller())
        resp = StaffPinSwitchView().post(req)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "invalid_body")


class SectionPositionStrictTests(SimpleTestCase):
    def test_create_garbage_position_falls_back_not_maps(self):
        from menu import views as menu_views
        view = menu_views.OwnerSectionListCreateView()
        for raw in (True, 1.9, AR_2, SUPER_2, math.inf, math.nan,
                    HUGE, [3]):
            with self.subTest(raw=str(raw)[:20]), \
                    mock.patch.object(menu_views, "TableSection") as ts, \
                    mock.patch.object(menu_views, "_serialize_section",
                                      return_value={"ok": True}):
                ts.objects.count.return_value = 7
                resp = view.post(_req({"name": "Terrace",
                                       "position": raw}))
                # Union 28 Dec: next87 strict position refuses
                # garbage instead of the heavy38 fallback-to-count.
                self.assertEqual(resp.status_code, 400)
                ts.objects.create.assert_not_called()

    def test_create_clean_position_and_non_text_name(self):
        from menu import views as menu_views
        view = menu_views.OwnerSectionListCreateView()
        with mock.patch.object(menu_views, "TableSection") as ts, \
                mock.patch.object(menu_views, "_serialize_section",
                                  return_value={"ok": True}):
            resp = view.post(_req({"name": "Terrace", "position": "3"}))
            self.assertEqual(resp.status_code, 201)
            _, kwargs = ts.objects.create.call_args
            self.assertEqual(kwargs["position"], 3)
            resp = view.post(_req({"name": ["Terrace"]}))
            self.assertEqual(resp.status_code, 400)
            resp = view.post(_req(["name"]))
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.data["code"], "invalid_body")

    def test_patch_inf_position_does_not_crash_or_map(self):
        from menu import views as menu_views
        view = menu_views.OwnerSectionDetailView()
        section = SimpleNamespace(
            id=5, name="Terrace", color="", position=4,
            is_active=True, save=mock.Mock(),
            refresh_from_db=mock.Mock())
        with mock.patch.object(menu_views, "TableSection") as ts, \
                mock.patch.object(menu_views, "_serialize_section",
                                  return_value={"ok": True}), \
                mock.patch.object(menu_views, "_resolve_staff_names",
                                  return_value={}):
            ts.objects.filter.return_value.first.return_value = section
            section.tables = mock.MagicMock()
            section.tables.all.return_value = []
            section.servers = mock.MagicMock()
            section.servers.all.return_value = []
            for raw in (math.inf, True, 1.9, AR_2, HUGE):
                with self.subTest(raw=str(raw)[:20]):
                    resp = view.patch(_req({"position": raw}), 5)
                    # Union 28 Dec: next87 strict position refuse.
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(section.position, 4)
            resp = view.patch(_req(["position"]), 5)
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.data["code"], "invalid_body")


class AnalyticsRedactionTests(SimpleTestCase):
    def _clean(self, **kw):
        from menu.views import AnalyticsEventInputSerializer
        data = {"event_type": "menu_view"}
        data.update(kw)
        s = AnalyticsEventInputSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        return s.validated_data

    def test_separator_phone_and_token_metadata_dropped(self):
        out = self._clean(metadata={
            "a_ref": "06_12_34_56_78",
            "b_ref": "06-12-34-56-78",
            "c_ref": 612345678.0,
            "d_ref": "aB3dEf6hIjKlMnOpQrStUvWx",
            "e_ref": ["06_12_34_56_78", "hero"],
            "f_ref": {"inner": "06-12-34-56-78"},
            "items_count": 3,
            "total": 12.5,
            "currency": "MAD",
            "section": "menu-hero",
        })
        meta = out["metadata"]
        for key in ("a_ref", "b_ref", "c_ref", "d_ref"):
            self.assertNotIn(key, meta)
        self.assertEqual(meta["e_ref"], ["hero"])
        self.assertEqual(meta["f_ref"], {})
        self.assertEqual(meta["items_count"], 3)
        self.assertEqual(meta["total"], 12.5)
        self.assertEqual(meta["currency"], "MAD")
        self.assertEqual(meta["section"], "menu-hero")

    def test_path_separator_double_encoded_and_tilde_token(self):
        out = self._clean(
            path="/x/06_12_34_56_78/owner%2540example.com/"
                 "aB3dEf6h~IjKlMnOpQrStUvWx/menu-hero")
        self.assertNotIn("06_12", out["path"])
        self.assertNotIn("owner", out["path"])
        self.assertNotIn("aB3dEf6h", out["path"])
        self.assertIn("menu-hero", out["path"])

    def test_unicode_source_dropped_ascii_kept(self):
        out = self._clean(source="\u0627\u062d\u0645\u062f")
        self.assertEqual(out["source"], "")
        out = self._clean(source="cart_checkout")
        self.assertEqual(out["source"], "cart_checkout")


class LoggingRedactionTests(SimpleTestCase):
    def test_order_and_referral_paths_redacted(self):
        from config.logging_utils import redact_path
        for path, keep in (
                ("/api/order-status/ORD-123/", "/api/order-status/"),
                ("/api/orders/ORD-123/rate/", "/api/orders/"),
                ("/api/marketplace/order/ORD-123/",
                 "/api/marketplace/order/"),
                ("/api/marketplace/track/ORD-123/rate/",
                 "/api/marketplace/track/"),
                ("/api/referral/ABCD1234/", "/api/referral/")):
            with self.subTest(path=path):
                out = redact_path(path)
                self.assertNotIn("ORD-123", out)
                self.assertNotIn("ABCD1234", out)
                self.assertTrue(out.startswith(keep + "***"), out)
        self.assertEqual(redact_path("/api/menu/burger/"),
                         "/api/menu/burger/")

    def test_search_and_order_query_params_redacted(self):
        from config.logging_utils import redact_query_string
        out = redact_query_string(
            "q=0612345678&search=owner%40example.com"
            "&order_number=ORD-123&cursor=abc123&page=2")
        for leaked in ("0612345678", "owner", "ORD-123", "abc123"):
            self.assertNotIn(leaked, out)
        self.assertIn("page=2", out)

    def test_url_userinfo_and_mask_email_controls(self):
        from config.logging_utils import mask_email, redact_url
        out = redact_url("https://user:s3cretpass@example.com/x?page=2")
        self.assertNotIn("s3cretpass", out)
        self.assertNotIn("user:", out)
        self.assertEqual(mask_email("a@example.com"), "***@example.com")
        self.assertEqual(mask_email("a@exa mple.com"), "***")
        self.assertEqual(mask_email("a@example.com\ninjected"), "***")

    def test_middleware_sensitive_set_in_sync(self):
        from config.logging_utils import SENSITIVE_QUERY_PARAMS
        from config.middleware import RequestLoggingMiddleware
        self.assertTrue(
            SENSITIVE_QUERY_PARAMS
            <= RequestLoggingMiddleware.SENSITIVE_QUERY_PARAMS)


class PaginationClampTests(SimpleTestCase):
    def test_public_list_page_clamped(self):
        from accounts.views import _parse_public_list_pagination
        req = SimpleNamespace(query_params={"page": "9" * 100,
                                            "page_size": "10"})
        page, page_size = _parse_public_list_pagination(req)
        self.assertEqual(page, 1000)
        self.assertEqual(page_size, 10)
