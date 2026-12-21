"""P0-4 private KYC/proof media + P0-5 staff auto-confirm / session
merge-move guards (21 Dec 2026). Local only; wallet OFF untouched.
Phone base 601220010 reserved for this file.
"""
import itertools
import os
import tempfile
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.http import Http404
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from accounts import private_media as pm
from menu import table_session_service as svc

_DB = _dbprobe.db_available()
SCHEMA = "p0_media_table"
_phone = itertools.count(601220010)
_TMP_MEDIA = tempfile.mkdtemp(prefix="p0c-media-")


class PrivateMediaUnitTests(SimpleTestCase):
    def test_storage_path_only_for_private_prefixes(self):
        self.assertEqual(
            pm.storage_path_from_url(
                "https://x/media/uploads/private/driver-docs/2026/12/a.jpg"),
            "uploads/private/driver-docs/2026/12/a.jpg")
        self.assertEqual(
            pm.storage_path_from_url("/media/uploads/driver-docs/2026/12/a.jpg"),
            "uploads/driver-docs/2026/12/a.jpg")
        self.assertIsNone(pm.storage_path_from_url("https://cdn.example/a.jpg"))
        self.assertIsNone(pm.storage_path_from_url(""))
        self.assertIsNone(pm.storage_path_from_url(
            "/media/uploads/private/../secret.jpg"))

    def test_guarded_media_serve_404s_private_path(self):
        req = APIRequestFactory().get("/media/uploads/private/driver-docs/a.jpg")
        with self.assertRaises(Http404):
            pm.guarded_media_serve(req, "uploads/private/driver-docs/a.jpg",
                                   document_root=_TMP_MEDIA)
        with self.assertRaises(Http404):
            pm.guarded_media_serve(req, "uploads/driver-docs/a.jpg",
                                   document_root=_TMP_MEDIA)

    def test_nginx_denies_private_prefixes(self):
        conf = os.path.join(os.path.dirname(__file__), "..", "..",
                            "frontend", "nginx.conf")
        with open(conf, encoding="utf-8") as fh:
            text = fh.read()
        for prefix in ("/media/uploads/private/", "/media/uploads/driver-docs/"):
            block = text.split(f"location ^~ {prefix}")[1].split("}")[0]
            self.assertIn("return 404", block)


@override_settings(STORAGES={"default": {
    "BACKEND": "django.core.files.storage.FileSystemStorage",
    "OPTIONS": {"location": _TMP_MEDIA, "base_url": "/media/"},
}})
@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class PrivateMediaPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from accounts.models import Customer, User
        suffix = uuid.uuid4().hex[:8]
        cls.admin = User.objects.create_user(
            username=f"p0c-admin-{suffix}", password="x" * 12,
            role=User.Roles.PLATFORM_SUPERADMIN)
        cls.driver = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Driver", is_driver=True, driver_approved=True)
        cls.other_driver = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Other", is_driver=True)

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            connection.set_schema_to_public()
            pass  # rows left: cascade delete reaches tenant tables
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        from django.db import connection
        connection.set_schema_to_public()
        cache.clear()
        self.factory = APIRequestFactory()
        self.rel = f"uploads/private/driver-docs/2026/12/{uuid.uuid4().hex}.jpg"
        default_storage.save(self.rel, ContentFile(b"\xff\xd8fake-jpeg"))
        self.stored_url = f"https://app/media/{self.rel}"
        type(self.driver).objects.filter(pk=self.driver.pk).update(
            driver_licence_url=self.stored_url,
            driver_insurance_url=self.stored_url,
            driver_id_doc_url=self.stored_url,
            driver_registration_url=self.stored_url)
        self.driver.refresh_from_db()

    def _admin_req(self, url):
        req = self.factory.get(url)
        force_authenticate(req, user=self.admin)
        return req

    def test_admin_list_has_no_doc_urls(self):
        from accounts.views import AdminDriverListView
        resp = AdminDriverListView.as_view()(
            self._admin_req("/api/admin/drivers/"))
        self.assertEqual(resp.status_code, 200)
        row = next(r for r in resp.data["results"] if r["id"] == self.driver.id)
        for key in ("driver_licence_url", "driver_insurance_url",
                    "driver_id_doc_url", "driver_registration_url"):
            self.assertEqual(row[key], "")
        self.assertTrue(all(row["papers"].values()))
        self.assertNotIn(self.rel, str(resp.data))

    def test_admin_mint_audits_and_signed_url_serves_then_revokes(self):
        from sales.models import AdminAuditLog
        before = AdminAuditLog.objects.filter(
            action=AdminAuditLog.Actions.CAR_DOCS_VIEWED,
            target_repr=f"driver:{self.driver.id}:doc:licence").count()
        resp = pm.AdminDriverDocViewUrlView.as_view()(
            self._admin_req("/x/"), driver_id=self.driver.id, kind="licence")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["expires_in"], pm.SIGNED_URL_TTL_SECONDS)
        self.assertNotIn(self.rel, resp.data["url"])
        after = AdminAuditLog.objects.filter(
            action=AdminAuditLog.Actions.CAR_DOCS_VIEWED,
            target_repr=f"driver:{self.driver.id}:doc:licence").count()
        self.assertEqual(after, before + 1)  # audit row per mint

        token = resp.data["url"].rstrip("/").split("/")[-1]
        serve = pm.PrivateMediaServeView.as_view()
        ok = serve(self.factory.get("/api/private-media/x/"), token=token)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(b"".join(ok.streaming_content), b"\xff\xd8fake-jpeg")
        self.assertIn("no-store", ok["Cache-Control"])

        # Tampered token 404s; replacing the doc revokes the old token.
        tampered = token[:10] + ("A" if token[10] != "A" else "B") + token[11:]
        self.assertEqual(
            serve(self.factory.get("/x/"), token=tampered).status_code, 404)
        type(self.driver).objects.filter(pk=self.driver.pk).update(
            driver_licence_url="https://app/media/uploads/private/"
                               "driver-docs/2026/12/replaced.jpg")
        self.assertEqual(
            serve(self.factory.get("/x/"), token=token).status_code, 404)

    def test_non_admin_cannot_mint_and_driver_own_only(self):
        from accounts.models import User
        staff = User.objects.create_user(
            username=f"p0c-staff-{uuid.uuid4().hex[:8]}", password="x" * 12,
            role=User.Roles.TENANT_STAFF)
        req = self.factory.get("/x/")
        force_authenticate(req, user=staff)
        resp = pm.AdminDriverDocViewUrlView.as_view()(
            req, driver_id=self.driver.id, kind="licence")
        self.assertIn(resp.status_code, (401, 403))
        # no delete: User cascade reaches tenant-schema tables from public

        # Driver mints own doc; a session for the other driver gets 404
        # for a kind they never uploaded (no cross-driver read).
        req = self.factory.get("/x/")
        req.session = {"customer_id": self.driver.id}
        resp = pm.DriverOwnDocViewUrlView.as_view()(req, kind="licence")
        self.assertEqual(resp.status_code, 200)
        req = self.factory.get("/x/")
        req.session = {"customer_id": self.other_driver.id}
        resp = pm.DriverOwnDocViewUrlView.as_view()(req, kind="licence")
        self.assertEqual(resp.status_code, 404)
        req = self.factory.get("/x/")
        req.session = {}
        resp = pm.DriverOwnDocViewUrlView.as_view()(req, kind="licence")
        self.assertEqual(resp.status_code, 401)

    def test_upload_replace_deletes_old_file_and_blanks_urls(self):
        from accounts.ride_views import DriverDocUploadView
        new_rel = f"uploads/private/driver-docs/2026/12/{uuid.uuid4().hex}.jpg"
        default_storage.save(new_rel, ContentFile(b"new"))
        new_url = f"https://app/media/{new_rel}"
        req = self.factory.post("/api/driver/docs/",
                                {"kind": "licence"}, format="multipart")
        req.session = {"customer_id": self.driver.id}
        with patch("accounts.ride_views._save_driver_doc_image",
                   return_value=new_url):
            resp = DriverDocUploadView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["url"], "")
        self.assertEqual(resp.data["driver_licence_url"], "")
        self.assertTrue(resp.data["papers"]["licence"])
        self.assertFalse(default_storage.exists(self.rel))  # old file gone
        self.assertTrue(default_storage.exists(new_rel))


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class StaffTableAuthzPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(
            name="P0C plan", code="p0-media-table", can_checkout=True)
        tenant = Tenant(schema_name=SCHEMA, name="P0C",
                        slug="p0-media-table", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import Customer, User
        suffix = uuid.uuid4().hex[:8]

        def mkuser(tag, **kw):
            return User.objects.create_user(
                username=f"p0c-{tag}-{suffix}", password="x" * 12,
                tenant=tenant, **kw)
        cls.owner = mkuser("owner", role=User.Roles.TENANT_OWNER)
        cls.waiter = mkuser("waiter", role=User.Roles.TENANT_STAFF,
                            perm_manage_orders=True)
        cls.waiter2 = mkuser("waiter2", role=User.Roles.TENANT_STAFF,
                             perm_manage_orders=True)
        cls.kitchen = mkuser("kitchen", role=User.Roles.TENANT_STAFF,
                             perm_manage_orders=False)
        cls.offshift = mkuser("offshift", role=User.Roles.TENANT_STAFF,
                              perm_manage_orders=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Guest", wallet_balance=Decimal("500.00"))

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan
            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="p0-media-table").delete()
            connection.set_schema_to_public()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Order, OrderItem, OrderPayment, SectionServer,
                SessionParticipant, SessionPayment, Shift, TableLink,
                TableSection, TableSession)
            for m in (SessionPayment, SessionParticipant, OrderPayment,
                      OrderItem, Order, TableSession, SectionServer,
                      TableLink, TableSection, Shift, Branch):
                m.objects.all().delete()
            self.branch_a = Branch.objects.create(
                name="A", slug="a", is_default=True, is_active=True)
            self.branch_b = Branch.objects.create(
                name="B", slug="b", is_active=True)
            self.sec_a = TableSection.objects.create(
                name="Terrace", branch=self.branch_a)
            self.sec_a2 = TableSection.objects.create(
                name="Hall", branch=self.branch_a)
            self.sec_b = TableSection.objects.create(
                name="Other branch", branch=self.branch_b)
            self.t_a = TableLink.objects.create(
                label="A1", slug="a1", section=self.sec_a)
            self.t_a2 = TableLink.objects.create(
                label="A2", slug="a2", section=self.sec_a2)
            self.t_b = TableLink.objects.create(
                label="B1", slug="b1", section=self.sec_b)
            SectionServer.objects.create(section=self.sec_a,
                                         user_id=self.waiter.id)
            SectionServer.objects.create(section=self.sec_a2,
                                         user_id=self.waiter2.id)
            for u in (self.waiter, self.waiter2, self.kitchen):
                Shift.objects.create(user_id=u.id, user_name="S",
                                     clock_in=timezone.now())
            # offshift: deliberately no Shift row.

    def _req(self, user):
        return SimpleNamespace(user=user, tenant=self.tenant_row)

    def _session_on(self, table):
        with schema_context(SCHEMA):
            from menu.models import Order
            order = Order.objects.create(
                order_number=f"P0C-{uuid.uuid4().hex[:8]}",
                status=Order.Status.PENDING,
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                total=Decimal("50.00"), currency="MAD",
                branch=self.branch_a)
            return svc.attach_round(order, staff_created=True)

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def test_staff_created_only_perm_clocked_section_branch(self):
        from menu.views import _staff_order_actor_authorized as authz
        with schema_context(SCHEMA):
            self.assertTrue(authz(self._req(self.waiter), "a1"))
            self.assertTrue(authz(self._req(self.owner), "b1"))
            self.assertFalse(authz(self._req(self.kitchen), "a1"))   # no perm
            self.assertFalse(authz(self._req(self.offshift), "a1"))  # off-shift
            self.assertFalse(authz(self._req(self.waiter), "a2"))    # other section
            self.assertFalse(authz(self._req(self.waiter), "b1"))    # other branch

    def test_merge_move_target_checked_cross_section_404(self):
        from menu.table_session_views import StaffTableSessionActionView
        src = self._session_on(self.t_a)
        dst_other_section = self._session_on(self.t_a2)
        resp = self._call(
            StaffTableSessionActionView, "post", "/x/",
            {"target_session_id": dst_other_section.pk}, self.waiter,
            session_id=src.pk, action="merge")
        self.assertEqual(resp.status_code, 404)
        with schema_context(SCHEMA):
            src.refresh_from_db()
            self.assertNotEqual(src.status, "merged")  # no state change

        resp = self._call(
            StaffTableSessionActionView, "post", "/x/",
            {"table_id": self.t_b.pk}, self.waiter,
            session_id=src.pk, action="move")
        self.assertEqual(resp.status_code, 404)  # cross-branch destination
        with schema_context(SCHEMA):
            src.refresh_from_db()
            self.assertEqual(src.table_id, self.t_a.pk)

        # Own-section move still works (free table in waiter's section).
        with schema_context(SCHEMA):
            from menu.models import TableLink
            t_free = TableLink.objects.create(
                label="A9", slug="a9", section=self.sec_a)
        resp = self._call(
            StaffTableSessionActionView, "post", "/x/",
            {"table_id": t_free.pk}, self.waiter,
            session_id=src.pk, action="move")
        self.assertEqual(resp.status_code, 200)

    def test_service_rejects_cross_branch_merge_move_even_owner(self):
        src = self._session_on(self.t_a)
        dst_b = self._session_on(self.t_b)
        with schema_context(SCHEMA):
            with self.assertRaises(svc.SessionError) as ctx:
                svc.merge_sessions(src, dst_b)
            self.assertEqual(ctx.exception.code, "cross_branch")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.move_session(src, self.t_b)
            self.assertEqual(ctx.exception.code, "cross_branch")

    def test_session_views_branch_guard_404(self):
        from menu.table_session_views import (
            StaffTableSessionDetailView, StaffTableSessionFloorView,
            StaffTableSessionPayView)
        sess_b = self._session_on(self.t_b)
        resp = self._call(StaffTableSessionDetailView, "get", "/x/", None,
                          self.waiter, session_id=sess_b.pk)
        self.assertEqual(resp.status_code, 404)
        resp = self._call(StaffTableSessionPayView, "post", "/x/",
                          {"method": "cash"}, self.waiter,
                          session_id=sess_b.pk)
        self.assertEqual(resp.status_code, 404)
        resp = self._call(StaffTableSessionFloorView, "get", "/x/", None,
                          self.waiter)
        self.assertEqual(resp.status_code, 200)
        slugs = [r["slug"] for r in resp.data]
        self.assertIn("a1", slugs)
        self.assertNotIn("b1", slugs)  # other branch floor hidden

    @override_settings(STORAGES={"default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": _TMP_MEDIA, "base_url": "/media/"},
    }})
    def test_proof_only_owner_or_tracking_in_order_status(self):
        from menu.models import Order
        from menu.views import CustomerOrderStatusView
        rel = f"uploads/private/driver-docs/2026/12/{uuid.uuid4().hex}.jpg"
        default_storage.save(rel, ContentFile(b"proof"))
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"P0C-{uuid.uuid4().hex[:8]}".upper(),
                status=Order.Status.COMPLETED,
                fulfillment_type=Order.FulfillmentType.DELIVERY,
                customer=self.customer, total=Decimal("80.00"),
                currency="MAD", branch=self.branch_a,
                delivery_proof_photo_url=f"https://app/media/{rel}")
        # Anonymous order-number holder: no proof URL at all.
        req = self.factory.get("/x/")
        req.tenant = self.tenant_row
        req.session = {}
        with schema_context(SCHEMA):
            resp = CustomerOrderStatusView.as_view()(
                req, order_number=order.order_number)
        self.assertNotIn(rel, str(resp.data))
        self.assertFalse(resp.data.get("delivery_proof_photo_url"))
        # Authenticated owner: signed URL, stored path not exposed.
        req = self.factory.get("/x/")
        force_authenticate(req, user=self.customer)
        req.tenant = self.tenant_row
        req.session = {"customer_id": self.customer.id}
        with schema_context(SCHEMA):
            resp = CustomerOrderStatusView.as_view()(
                req, order_number=order.order_number)
        proof_url = resp.data.get("delivery_proof_photo_url") or ""
        self.assertIn("/api/private-media/", proof_url)
        self.assertNotIn(rel, proof_url)
        token = proof_url.rstrip("/").split("/")[-1]
        with schema_context(SCHEMA):
            ok = pm.PrivateMediaServeView.as_view()(
                self.factory.get("/x/"), token=token)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(b"".join(ok.streaming_content), b"proof")
