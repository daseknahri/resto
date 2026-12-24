"""Kepoli heavy31 Track B: money/checkout fresh gaps.

1. Drawer open/close note was truncated to 300 chars BEFORE the
   idempotency fingerprint, so two notes differing only past the cut
   aliased under one key (changed payload replayed instead of
   idempotency_mismatch). The fingerprint must bind the full note;
   only the stored column stays bounded.
2. Drawer pay-in/out coerced garbage text lanes with str(): a list /
   int kind, reason or idempotency_key was stored as its repr
   (key 123 aliased key "123"), and an overlong reason was truncated
   before the replay comparison, aliasing reasons that differ only
   past 200 chars. Strict text + refuse overlong, like every other
   money lane (heavy30 B).
3. Bool-lane pin: checkout fingerprint guest_cod/promo_opt_out
   semantics already match what checkout honours (direct: boolean
   True only; marketplace: True/"true"/"1"/1 guest spellings,
   promo_opt_out ignored). Pinned so the lanes cannot drift apart.

FE drawer open/close key wiring is proven in
frontend/src/pages/__tests__/Heavy31B.test.js.

Wallet OFF in prod; tests enable it via conftest.
"""
import itertools

from django.db import connection
from django.test import TransactionTestCase
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_suffix_seq = itertools.count(1)
SCHEMA = "heavy31b_tenant"


class Heavy31BBase(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        connection.set_schema_to_public()
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        Plan.objects.filter(code="heavy31b-plan").delete()
        plan = Plan.objects.create(name="Heavy31B plan", code="heavy31b-plan")
        tenant = Tenant(
            schema_name=SCHEMA, name="Heavy31B Resto",
            slug="heavy31b", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant = tenant
        cls.factory = APIRequestFactory()

    @classmethod
    def tearDownClass(cls):
        connection.set_schema_to_public()
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        connection.set_schema_to_public()
        super().tearDownClass()

    def _owner(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy31b-owner-{suffix}",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant)

    def _post(self, user, path, payload, view, **kw):
        req = self.factory.post(path, payload, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant
        with schema_context(SCHEMA):
            return view.as_view()(req, **kw)

    def _reset_drawer(self):
        from menu.models import DrawerSession, DrawerTransaction

        with schema_context(SCHEMA):
            DrawerTransaction.objects.all().delete()
            DrawerSession.objects.all().delete()


class DrawerNoteFingerprintTests(Heavy31BBase):
    def test_open_close_note_tail_bound_in_fingerprint(self):
        from menu.views import DrawerCloseView, DrawerOpenView

        owner = self._owner()
        self._reset_drawer()
        note_a = "a" * 300 + "X"
        note_b = "a" * 300 + "Y"
        open_payload = {"opening_float": "100.00", "note": note_a,
                        "idempotency_key": "h31b-open-note"}
        resp = self._post(owner, "/api/owner/drawer/open/",
                          open_payload, DrawerOpenView)
        self.assertEqual(resp.status_code, 201, resp.data)
        # Exact retry replays.
        resp2 = self._post(owner, "/api/owner/drawer/open/",
                           open_payload, DrawerOpenView)
        self.assertEqual(resp2.status_code, 201, resp2.data)
        self.assertEqual(resp2.data["id"], resp.data["id"])
        # Note differing only past the 300-char storage cut is a
        # changed payload under the same key: mismatch, not replay.
        resp3 = self._post(owner, "/api/owner/drawer/open/", {
            **open_payload, "note": note_b}, DrawerOpenView)
        self.assertEqual(resp3.status_code, 409, resp3.data)
        self.assertEqual(resp3.data.get("code"), "idempotency_mismatch")

        close_payload = {"counted_total": "100.00", "note": note_a,
                         "idempotency_key": "h31b-close-note"}
        resp4 = self._post(owner, "/api/owner/drawer/close/",
                           close_payload, DrawerCloseView)
        self.assertEqual(resp4.status_code, 200, resp4.data)
        resp5 = self._post(owner, "/api/owner/drawer/close/",
                           close_payload, DrawerCloseView)
        self.assertEqual(resp5.status_code, 200, resp5.data)
        self.assertEqual(resp5.data["id"], resp4.data["id"])
        resp6 = self._post(owner, "/api/owner/drawer/close/", {
            **close_payload, "note": note_b}, DrawerCloseView)
        self.assertEqual(resp6.status_code, 409, resp6.data)
        self.assertEqual(resp6.data.get("code"), "idempotency_mismatch")


class DrawerTransactionGarbageTextTests(Heavy31BBase):
    def test_garbage_text_lanes_refused_not_coerced(self):
        from menu.models import DrawerTransaction
        from menu.views import DrawerOpenView, DrawerTransactionView

        owner = self._owner()
        self._reset_drawer()
        resp = self._post(owner, "/api/owner/drawer/open/", {
            "opening_float": "50.00", "idempotency_key": "h31b-open-tx",
        }, DrawerOpenView)
        self.assertEqual(resp.status_code, 201, resp.data)

        base = {"kind": "pay_in", "amount": "10.00", "reason": "float",
                "idempotency_key": "h31b-tx-1"}
        ok = self._post(owner, "/api/owner/drawer/transaction/",
                        base, DrawerTransactionView)
        self.assertEqual(ok.status_code, 201, ok.data)
        # Exact retry replays the same movement.
        retry = self._post(owner, "/api/owner/drawer/transaction/",
                           base, DrawerTransactionView)
        self.assertEqual(retry.status_code, 201, retry.data)
        self.assertEqual(retry.data["id"], ok.data["id"])

        garbage = [
            {**base, "kind": ["pay_in"], "idempotency_key": "h31b-g1"},
            {**base, "kind": 1, "idempotency_key": "h31b-g2"},
            {**base, "reason": ["float"], "idempotency_key": "h31b-g3"},
            {**base, "reason": 123, "idempotency_key": "h31b-g4"},
            {**base, "reason": True, "idempotency_key": "h31b-g5"},
            {**base, "idempotency_key": 12345},
            {**base, "idempotency_key": ["h31b-g6"]},
            # Overlong reason: refused, never truncated into an alias.
            {**base, "reason": "r" * 201, "idempotency_key": "h31b-g7"},
        ]
        for payload in garbage:
            resp = self._post(owner, "/api/owner/drawer/transaction/",
                              payload, DrawerTransactionView)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
        with schema_context(SCHEMA):
            self.assertEqual(DrawerTransaction.objects.count(), 1)


class BoolLaneFingerprintPinTests(Heavy31BBase):
    def test_bool_lanes_match_checkout_semantics(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "x", "qty": 1}]}
        # Union heavy31+next40: direct honours True only; garbage
        # spellings fingerprint distinct from on AND off (next40
        # stronger lane), None reads as off.
        for lane in ("guest_cod", "promo_opt_out"):
            on = fp({**base, lane: True})
            off = fp({**base, lane: False})
            self.assertNotEqual(on, off)
            self.assertEqual(fp({**base, lane: None}), off, lane)
            for spelling in ("true", "True", "1", 1, 1.0, ["true"]):
                changed = fp({**base, lane: spelling})
                self.assertNotEqual(changed, off, (lane, spelling))
                self.assertNotEqual(changed, on, (lane, spelling))
        # Marketplace honours True/"true"/"1"/1 for guest_cod
        # (accounts/views.py) and ignores promo_opt_out entirely.
        mkt_on = fp({**base, "guest_cod": True}, source="marketplace")
        mkt_off = fp({**base, "guest_cod": False}, source="marketplace")
        self.assertNotEqual(mkt_on, mkt_off)
        for spelling in ("true", "1", 1):
            self.assertEqual(
                fp({**base, "guest_cod": spelling}, source="marketplace"),
                mkt_on, spelling)
        self.assertEqual(
            fp({**base, "guest_cod": None}, source="marketplace"),
            mkt_off)
        # Heavy34 union (next49 B): the marketplace lane reads
        # every non-accepted spelling as no COD intent, so garbage
        # canonicalises to off there (direct stays distinct above).
        for spelling in ("True", "yes", 2, ["true"]):
            changed = fp({**base, "guest_cod": spelling},
                         source="marketplace")
            self.assertEqual(changed, mkt_off, spelling)
            self.assertNotEqual(changed, mkt_on, spelling)
        self.assertEqual(
            fp({**base, "promo_opt_out": True}, source="marketplace"),
            fp({**base, "promo_opt_out": False}, source="marketplace"))
