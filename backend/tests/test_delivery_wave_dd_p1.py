"""Wave D-D flaw-hunt P1 fixes (P1-6 documented, not changed)."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from tests.test_delivery_wave_dd import TENANT, _Base, _mk_driver, _mk_job


class P1PoolGuestTests(_Base):
    def test_pool_payload_minimized_and_declined_hidden(self):
        from accounts.views import DriverJobListView

        driver = _mk_driver()
        job = _mk_job(is_open_pool=True, dropoff_quarter="Hay",
                      dropoff_floor="3", dropoff_instructions="ring")
        with patch("accounts.views._job_order_summaries",
                   return_value={job.order_number: {
                       "status": "ready", "collect_cash": True,
                       "amount_due": "150.00", "delivery_address": "2 Rue B",
                       "customer_note": "secret"}}):
            resp = DriverJobListView.as_view()(
                self._req("get", "/api/driver/jobs/", driver))
        self.assertEqual(resp.status_code, 200)
        row = [j for j in resp.data["pending"] if j["id"] == job.id][0]
        self.assertTrue(row["pool_minimized"])
        self.assertEqual(row["amount_due_band"], "100-300")
        # Daily-readiness: exact net amount due is shown in the pool
        # (not PII; drivers decide on the real collect figure).
        self.assertEqual(row["amount_due"], "150.00")
        for key in ("delivery_address", "delivery_lat", "dropoff_floor",
                    "dropoff_instructions", "customer_note",
                    "restaurant_phone", "platform_commission"):
            self.assertNotIn(key, row)
        job.declined_by = [driver.id]
        job.save(update_fields=["declined_by"])
        resp = DriverJobListView.as_view()(
            self._req("get", "/api/driver/jobs/", driver))
        self.assertNotIn(job.id, [j["id"] for j in resp.data["pending"]])
        accept = self._accept(driver, job)
        self.assertEqual(accept.status_code, 409)
        self.assertEqual(accept.data["code"], "already_declined")

    def test_guest_payload_minimized_and_expires_after_terminal(self):
        from accounts.models import DeliveryJob
        from accounts.views import OrderTrackingView, make_guest_tracking_token

        driver = _mk_driver(name="Youssef Benali")
        job = _mk_job(driver, status=DeliveryJob.Status.PICKED_UP,
                      picked_up_at=timezone.now())
        token = make_guest_tracking_token(TENANT, job.order_number)
        tenant = type("T", (), {"id": TENANT, "slug": "p1",
                                "schema_name": "public"})()
        req = self.factory.get(
            f"/api/marketplace/track/{job.order_number}/?restaurant=p1&t={token}")
        with patch("tenancy.models.Tenant") as tenant_model:
            tenant_model.objects.get.return_value = tenant
            resp = OrderTrackingView.as_view()(req, order_number=job.order_number)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["driver"]["name"], "Youssef")
        self.assertNotIn("phone", resp.data["driver"])
        self.assertNotIn("delivery_address", resp.data)
        self.assertNotIn("platform_commission", resp.data)
        job.status = DeliveryJob.Status.DELIVERED
        job.delivered_at = timezone.now() - timedelta(hours=3)
        job.save(update_fields=["status", "delivered_at"])
        req = self.factory.get(
            f"/api/marketplace/track/{job.order_number}/?restaurant=p1&t={token}")
        with patch("tenancy.models.Tenant") as tenant_model:
            tenant_model.objects.get.return_value = tenant
            resp = OrderTrackingView.as_view()(req, order_number=job.order_number)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "guest_link_expired")


class P1EvidenceReturnTests(_Base):
    def test_noshow_evidence_only_customer_after_arrival(self):
        from accounts.delivery_service import log_contact_attempt, noshow_state
        from accounts.models import DeliveryJob

        driver = _mk_driver()
        arrived = timezone.now() - timedelta(minutes=11)
        job = _mk_job(driver, status=DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
                      picked_up_at=timezone.now() - timedelta(minutes=20),
                      arrived_at_customer_at=arrived)
        log_contact_attempt(job.id, driver.id, channel="call", target="restaurant")
        log_contact_attempt(job.id, driver.id, channel="call", target="customer")
        job.refresh_from_db()
        self.assertFalse(noshow_state(job)["eligible"])
        log_contact_attempt(job.id, driver.id, channel="whatsapp", target="customer")
        job.refresh_from_db()
        self.assertTrue(noshow_state(job)["eligible"])

    def test_return_pay_waits_for_restaurant_code(self):
        from accounts.models import DeliveryJob, WalletTransaction
        from accounts.views import DriverJobStatusUpdateView

        driver = _mk_driver()
        job = _mk_job(driver, status=DeliveryJob.Status.RETURNING,
                      picked_up_at=timezone.now(),
                      return_reason="refused",
                      pickup_handover_code="1234",
                      driver_payout=Decimal("0.00"))
        view = DriverJobStatusUpdateView.as_view()
        with patch("accounts.views._notify_customer_milestone"), \
                patch("accounts.tasks.enqueue"):
            resp = view(self._req("patch", f"/x/{job.id}/", driver,
                                  {"status": "returned"}), job_id=job.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["return_confirmation_required"])
        self.assertFalse(WalletTransaction.objects.filter(
            idempotency_key=f"return:{job.id}").exists())

        driver2 = _mk_driver()
        job2 = _mk_job(driver2, status=DeliveryJob.Status.RETURNING,
                       picked_up_at=timezone.now(), return_reason="refused",
                       pickup_handover_code="1234",
                       driver_payout=Decimal("0.00"))
        with patch("accounts.views._notify_customer_milestone"), \
                patch("accounts.tasks.enqueue"):
            resp = view(self._req("patch", f"/x/{job2.id}/", driver2,
                                  {"status": "returned", "return_code": "1234"}),
                        job_id=job2.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["return_pay_credited"])
        self.assertTrue(WalletTransaction.objects.filter(
            idempotency_key=f"return:{job2.id}").exists())


class P1CashTests(_Base):
    def test_handin_code_lookup_skips_resolved_row(self):
        from accounts.cash_service import confirm_handin
        from accounts.models import DeliveryJob, DriverCashHandIn

        driver = _mk_driver()
        _mk_job(driver, status=DeliveryJob.Status.DELIVERED,
                cash_collected=Decimal("100.00"))
        DriverCashHandIn.objects.create(
            driver=driver, tenant_id=TENANT, amount=Decimal("100.00"),
            code="123456", status=DriverCashHandIn.Status.CANCELLED)
        pending = DriverCashHandIn.objects.create(
            driver=driver, tenant_id=TENANT, amount=Decimal("100.00"),
            code="123456", status=DriverCashHandIn.Status.PENDING)
        confirmed = confirm_handin(code="123456", tenant_id=TENANT,
                                   actor_role="owner")
        self.assertEqual(confirmed.id, pending.id)
        self.assertEqual(confirmed.status, "confirmed")

    def test_accept_cash_gate_fails_closed(self):
        driver = _mk_driver()
        job = _mk_job(is_open_pool=True)
        with patch("accounts.views._read_admin_order_status",
                   return_value="confirmed"), \
                patch("accounts.views._job_order_summary",
                      side_effect=RuntimeError("boom")), \
                patch("accounts.views._notify_customer_milestone"):
            from accounts.views import DriverJobAcceptView
            resp = DriverJobAcceptView.as_view()(
                self._req("post", f"/api/driver/jobs/{job.id}/accept/", driver),
                job_id=job.id)
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.data["code"], "cash_cap_unavailable")

    def test_owner_complete_and_replay_book_cash(self):
        from accounts.delivery_service import complete_delivery_job_for_order
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobStatusUpdateView

        driver = _mk_driver()
        # next2-C: delivered-replay cash is capped at the collectable
        # amount (expected COD snapshot); the fixture must declare it.
        job = _mk_job(driver, status=DeliveryJob.Status.PICKED_UP,
                      picked_up_at=timezone.now(),
                      expected_cash_due=Decimal("120.00"))
        with patch("accounts.views._credit_driver_earnings"):
            complete_delivery_job_for_order(
                TENANT, job.order_number, cash_collected="80.00")
        job.refresh_from_db()
        self.assertEqual(job.cash_collected, Decimal("80.00"))
        # Replay with more cash reconciles upward, never down.
        resp = DriverJobStatusUpdateView.as_view()(
            self._req("patch", f"/x/{job.id}/", driver, {
                "status": "delivered", "idempotency_key": "k1",
                "cash_collected": "120.00"}), job_id=job.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["cash_reconciled"])
        job.refresh_from_db()
        self.assertEqual(job.cash_collected, Decimal("120.00"))
