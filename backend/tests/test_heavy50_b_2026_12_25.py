"""Heavy50 B money/idempotency: shorthand + driver queue-key residuals.

Fresh vs heavy49 integrate 41268ec1 (next71 stored-billing /
idem-money / delivery_scale lanes NOT duplicated -- not in base):

1. The last two count-dot guards -- next69-A admin delivery
   decimal (``_strict_admin_delivery_decimal``) and next69-B
   wallet-service ``_money`` -- refuse exponent/respelled text
   but still accept ".5" / "10." shorthand, setting an admin
   delivery fee/commission and moving wallet money at an amount
   never typed in plain form. House regex
   ``[+-]?[0-9]+(\\.[0-9]+)?`` (after strip) now applies, like
   every heavy48/49-B lane; JSON numbers/Decimal/None and
   trailing-zero "10.500" unchanged. Wallet OFF incl. legacy.
2. Driver offline-queue idempotency key str()-coerce (heavy49-B
   residual): accept/release/status replay lanes read
   ``str(key or "").strip()`` truthiness, so a JSON number/list/
   bool key (123, ["x"], true) answered already_applied success
   -- status replay can even book reconciled COD cash -- and a
   numeric-key release actually released the job, while every
   checkout/money door refuses non-text keys with
   ``bad_idempotency_key`` (heavy49-B). Decline accepted and
   ignored the same garbage. Non-text key now 400
   ``bad_idempotency_key`` at all four queue doors, after the
   driver/work gates; plain text key, absent key and multipart
   text key unchanged.
"""
from decimal import Decimal

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state

SHORTHAND = (".5", "10.", " .5 ", "+.5", "0.", "-.5")


class AdminDeliveryShorthandTests(SimpleTestCase):
    def test_shorthand_admin_delivery_decimal_refused(self):
        from sales.views import _strict_admin_delivery_decimal

        for bad in SHORTHAND:
            with self.subTest(value=bad):
                self.assertIsNone(_strict_admin_delivery_decimal(
                    bad, Decimal("999999.99")))
        # Marketplace fraction bound is 1: ".5" must not land
        # inside the allowed range via shorthand respelling.
        self.assertIsNone(_strict_admin_delivery_decimal(
            ".5", Decimal("1")))

    def test_plain_admin_delivery_decimal_still_passes(self):
        from sales.views import _strict_admin_delivery_decimal

        self.assertEqual(
            _strict_admin_delivery_decimal("0.50", Decimal("1")),
            Decimal("0.50"))
        self.assertEqual(
            _strict_admin_delivery_decimal("10", Decimal("100")),
            Decimal("10.00"))
        self.assertEqual(
            _strict_admin_delivery_decimal("10.500", Decimal("100")),
            Decimal("10.50"))
        self.assertEqual(
            _strict_admin_delivery_decimal(10.5, Decimal("100")),
            Decimal("10.50"))


class WalletMoneyShorthandTests(SimpleTestCase):
    def test_shorthand_wallet_money_refused(self):
        from accounts.wallet_service import WalletError, _money

        for bad in SHORTHAND + ("10. ", "+10."):
            with self.subTest(value=bad):
                with self.assertRaises(WalletError):
                    _money(bad)

    def test_plain_wallet_money_still_passes(self):
        from accounts.wallet_service import _money

        self.assertEqual(_money("0.50"), Decimal("0.50"))
        self.assertEqual(_money("10"), Decimal("10.00"))
        self.assertEqual(_money("10.500"), Decimal("10.50"))
        self.assertEqual(_money("-10.00"), Decimal("-10.00"))
        self.assertEqual(_money(10.5), Decimal("10.50"))
        self.assertEqual(_money(Decimal("10.00")), Decimal("10.00"))
        self.assertEqual(_money(None), Decimal("0.00"))


def _mk_driver(phone):
    from accounts.models import Customer

    return Customer.objects.create(
        phone=phone, name=f"D {phone}", phone_verified=True,
        wallet_balance=Decimal("0.00"), is_driver=True,
        driver_approved=True, is_driver_online=True,
        driver_lat=33.57, driver_lng=-7.59,
        driver_position_updated_at=timezone.now())


def _mk_job(driver, order_number, **kw):
    from accounts.models import DeliveryJob

    defaults = dict(
        tenant_id=5050, order_number=order_number, driver=driver,
        status=DeliveryJob.Status.ASSIGNED,
        delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
        platform_commission=Decimal("6.00"),
        cash_collected=Decimal("0.00"))
    defaults.update(kw)
    return DeliveryJob.objects.create(**defaults)


class _Base(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        reset_public_schema_state()
        self.factory = APIRequestFactory()

    def _call(self, view_cls, method, driver, job, data):
        req = getattr(self.factory, method)(
            f"/api/driver/jobs/{job.id}/x/", data, format="json")
        force_authenticate(req, user=driver)
        return view_cls.as_view()(req, job_id=job.id)


class DriverQueueKeyTests(_Base):
    def test_accept_non_text_key_refused_text_replays(self):
        from accounts.views import DriverJobAcceptView

        driver = _mk_driver("+212600005001")
        job = _mk_job(driver, "ORD-H50B-ACC")
        for bad in (123, ["q"], True, {"k": 1}):
            with self.subTest(key=bad):
                resp = self._call(DriverJobAcceptView, "post", driver,
                                  job, {"idempotency_key": bad})
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["code"],
                                 "bad_idempotency_key")
        resp = self._call(DriverJobAcceptView, "post", driver, job,
                          {"idempotency_key": "q-accept-h50b"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["already_applied"])
        resp = self._call(DriverJobAcceptView, "post", driver, job, {})
        self.assertEqual(resp.status_code, 409)

    def test_status_non_text_key_refused_text_replays(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobStatusUpdateView

        driver = _mk_driver("+212600005002")
        job = _mk_job(driver, "ORD-H50B-ST",
                      status=DeliveryJob.Status.PICKED_UP,
                      picked_up_at=timezone.now())
        for bad in (123, ["q"], True):
            with self.subTest(key=bad):
                resp = self._call(
                    DriverJobStatusUpdateView, "patch", driver, job,
                    {"status": "picked_up", "idempotency_key": bad})
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["code"],
                                 "bad_idempotency_key")
        resp = self._call(
            DriverJobStatusUpdateView, "patch", driver, job,
            {"status": "picked_up",
             "idempotency_key": "q-status-h50b"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["already_applied"])

    def test_release_non_text_key_refused_job_kept(self):
        from unittest.mock import patch

        from accounts.models import DeliveryJob
        from accounts.views import DriverJobReleaseView

        driver = _mk_driver("+212600005003")
        job = _mk_job(driver, "ORD-H50B-REL")
        with patch("accounts.views._offer_next_best_effort"):
            for bad in (123, ["q"], True):
                with self.subTest(key=bad):
                    resp = self._call(
                        DriverJobReleaseView, "post", driver, job,
                        {"reason": "too far",
                         "idempotency_key": bad})
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(resp.data["code"],
                                     "bad_idempotency_key")
                    job.refresh_from_db()
                    self.assertEqual(job.status,
                                     DeliveryJob.Status.ASSIGNED)
            resp = self._call(
                DriverJobReleaseView, "post", driver, job,
                {"reason": "too far",
                 "idempotency_key": "q-release-h50b"})
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.data["released"])
            # Replay with a numeric key is not already_applied.
            resp = self._call(
                DriverJobReleaseView, "post", driver, job,
                {"reason": "too far", "idempotency_key": 123})
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.data["code"],
                             "bad_idempotency_key")

    def test_decline_non_text_key_refused_text_noop(self):
        from accounts.views import DriverJobDeclineView

        driver = _mk_driver("+212600005004")
        job = _mk_job(driver, "ORD-H50B-DEC")
        for bad in (123, ["q"], True):
            with self.subTest(key=bad):
                resp = self._call(DriverJobDeclineView, "post", driver,
                                  job, {"idempotency_key": bad})
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["code"],
                                 "bad_idempotency_key")
        resp = self._call(DriverJobDeclineView, "post", driver, job,
                          {"idempotency_key": "q-decline-h50b"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["ok"])
