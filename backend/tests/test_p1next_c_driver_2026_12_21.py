"""Kepoli P1-next Track C (21 Dec 2026): driver fixes.

1. Open-pool broadcast audience/PII + exclusive payload minimization
2. Accept atomic claim / expiry re-check / eligibility fail-closed
3. Cash hand-in enforcement tail (cod_blocked)
4. Ratings dead leg / race / window / blind retaliation guard
5. Customer notified with proof photo (signed URL)
6. Decline deprioritisation (light, reversible, no pay penalty)

Unit-level (SimpleTestCase + mocks, no DB) unless noted.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate


def _noop_ctx():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _noop_atomic(*args, **kwargs):
    return _noop_ctx()


# ── 1. Pre-accept payload minimization ───────────────────────────────────

class MinimizePoolPayloadTests(SimpleTestCase):
    def test_exclusive_and_pool_payloads_strip_pii(self):
        from accounts.views import _minimize_pool_payload

        data = {
            "id": 9, "order_number": "ORD-9", "restaurant_name": "R",
            "dropoff_quarter": "Medina", "distance_km": 2.5,
            "distance_to_pickup_km": 1.0, "driver_payout": "20.00",
            "amount_due": "120.00", "offered_to_me": True,
            "delivery_address": "12 Secret St", "delivery_lat": 35.7,
            "delivery_lng": -5.8, "dropoff_instructions": "code 1234",
            "customer_name": "Amina", "customer_phone": "0600000000",
            "pickup_address": "1 Rue X", "pickup_lat": 35.7,
            "restaurant_phone": "0611111111", "items": [{"name": "x"}],
            "ratings": {"customer_driver_rating": 1},
            "fee_breakdown": {"delivery_fee": "15", "platform_cut": "5"},
        }
        out = _minimize_pool_payload(data)
        for key in ("delivery_address", "delivery_lat", "delivery_lng",
                    "dropoff_instructions", "customer_name",
                    "customer_phone", "pickup_address", "pickup_lat",
                    "restaurant_phone", "items"):
            self.assertNotIn(key, out)
        self.assertEqual(out["ratings"], {})
        self.assertNotIn("platform_cut", out["fee_breakdown"])
        # Decision fields survive.
        self.assertEqual(out["dropoff_quarter"], "Medina")
        self.assertEqual(out["amount_due"], "120.00")
        self.assertTrue(out["collect_cash"])
        self.assertTrue(out["pool_minimized"])


class PoolBroadcastAudienceTests(SimpleTestCase):
    def _run(self, *, drivers, offer, declined=(), cod_blocked=None,
             busy=(), cache_add=None):
        from accounts.push import notify_online_drivers_new_job_sync

        captured = {}
        cand_qs = MagicMock()
        cand_qs.filter.return_value = cand_qs
        cand_qs.exclude.return_value = cand_qs
        cand_qs.only.return_value = drivers
        job = SimpleNamespace(
            id=9, status="searching", driver_id=None,
            declined_by=list(declined), released_by_driver_id=None,
            release_exclusion_until=None, pickup_lat=None, pickup_lng=None)

        def sub_filter(**kw):
            captured["ids"] = list(kw.get("customer_id__in", []))
            return []

        with patch("django_tenants.utils.schema_context",
                   return_value=_noop_ctx()), \
                patch("accounts.models.Customer") as cust_m, \
                patch("accounts.models.DeliveryJob") as job_m, \
                patch("accounts.models.CustomerPushSubscription") as sub_m, \
                patch("accounts.cash_service.cod_blocked_map",
                      return_value=cod_blocked or {}), \
                patch("django.core.cache.cache") as cache_m:
            cust_m.objects.all.return_value = cand_qs
            job_m.Status.SEARCHING = "searching"
            job_m.ACTIVE_STATUSES = ("assigned", "picked_up")
            job_m.objects.filter.return_value.first.return_value = job
            job_m.objects.filter.return_value.values_list.return_value = list(busy)
            sub_m.objects.filter.side_effect = sub_filter
            cache_m.add.side_effect = cache_add or (lambda *a, **k: True)
            sent = notify_online_drivers_new_job_sync("Resto", offer=offer)
        return sent, captured.get("ids", [])

    def _drivers(self, n):
        return [SimpleNamespace(
            id=i, locale="fr", driver_locale="", driver_lat=None,
            driver_lng=None, driver_position_updated_at=None)
            for i in range(1, n + 1)]

    def test_broadcast_capped_at_10(self):
        _sent, ids = self._run(
            drivers=self._drivers(25),
            offer={"job_id": 9, "collect_cash": False})
        self.assertEqual(len(ids), 10)

    def test_declined_busy_and_cod_blocked_excluded(self):
        _sent, ids = self._run(
            drivers=self._drivers(6),
            offer={"job_id": 9, "collect_cash": True, "cod_amount": "100"},
            declined=(2,), busy=(3,),
            cod_blocked={4: "cash_handin_overdue"})
        self.assertEqual(ids, [1, 5, 6])

    def test_prepaid_skips_cash_gate(self):
        _sent, ids = self._run(
            drivers=self._drivers(3),
            offer={"job_id": 9, "collect_cash": False},
            cod_blocked={2: "cash_cap"})
        # cod_blocked_map is not consulted for prepaid; even though the
        # mock would block driver 2, the audience keeps them. (The mock
        # returns the map only if called — assert via ids including 2
        # only when gate skipped; our code skips the call entirely.)
        self.assertIn(2, ids)

    def test_dedupe_claim_filters_repeat_broadcast(self):
        seen = set()

        def claim(key, _v, _ttl):
            if key in seen:
                return False
            seen.add(key)
            return True

        # Pre-claim driver 1 (already broadcast this job).
        seen.add("pool-broadcast:9:1")
        _sent, ids = self._run(
            drivers=self._drivers(3),
            offer={"job_id": 9, "collect_cash": False},
            cache_add=claim)
        self.assertEqual(ids, [2, 3])


# ── 3. Cash cod_blocked ──────────────────────────────────────────────────

class CodBlockedSummaryTests(SimpleTestCase):
    def _summary(self, *, held, oldest_age_hours, cap="1000"):
        from decimal import Decimal

        from accounts import cash_service as cs

        now = timezone.now()
        oldest = (now - timedelta(hours=oldest_age_hours)
                  if oldest_age_hours is not None else None)
        with patch.object(cs, "_collected_by_tenant",
                          return_value={1: Decimal(held)}), \
                patch.object(cs, "_handed_in_by_tenant", return_value={}), \
                patch.object(cs, "_oldest_outstanding", return_value=oldest), \
                patch.object(cs, "driver_cash_cap",
                             return_value=Decimal(cap)):
            return cs.driver_cash_summary(7, now=now)

    def test_overdue_over_24h_blocks_cod_under_cap(self):
        s = self._summary(held="100", oldest_age_hours=30)
        self.assertTrue(s["cod_blocked"])
        self.assertEqual(s["cod_block_reason"], "cash_handin_overdue")
        self.assertFalse(s["at_cap"])

    def test_fresh_cash_under_cap_not_blocked(self):
        s = self._summary(held="100", oldest_age_hours=2)
        self.assertFalse(s["cod_blocked"])

    def test_at_cap_blocks_with_cap_reason(self):
        s = self._summary(held="1000", oldest_age_hours=2)
        self.assertTrue(s["cod_blocked"])
        self.assertEqual(s["cod_block_reason"], "cash_cap")

    @override_settings(DRIVER_CASH_OVERDUE_COD_BLOCK_HOURS=0)
    def test_overdue_block_configurable_off(self):
        s = self._summary(held="100", oldest_age_hours=72)
        self.assertFalse(s["cod_blocked"])


# ── 6. Decline deprioritisation ──────────────────────────────────────────

class DeclinePenaltyTests(SimpleTestCase):
    def test_below_threshold_no_penalty(self):
        from accounts.delivery_scale import decline_penalty_km_for
        self.assertEqual(decline_penalty_km_for(0), 0.0)
        self.assertEqual(decline_penalty_km_for(2), 0.0)

    def test_at_and_after_threshold_bounded(self):
        from accounts.delivery_scale import decline_penalty_km_for
        self.assertEqual(decline_penalty_km_for(3), 1.5)
        self.assertEqual(decline_penalty_km_for(4), 3.0)
        self.assertEqual(decline_penalty_km_for(50), 4.5)  # cap

    def test_dispatch_score_adds_penalty_only(self):
        from accounts.delivery_scale import dispatch_score
        driver = SimpleNamespace(
            driver_destination_lat=None, driver_destination_lng=None,
            driver_destination_filter_enabled=False)
        job = SimpleNamespace(delivery_lat=None, delivery_lng=None)
        base = dispatch_score(driver, job, 2.0)
        penalised = dispatch_score(driver, job, 2.0, decline_count=4)
        self.assertEqual(penalised - base, 3.0)


# ── 4. Ratings ───────────────────────────────────────────────────────────

class BlindRatingsTests(SimpleTestCase):
    def _job(self, **over):
        base = dict(
            customer_driver_rating=1, customer_driver_note="slow",
            driver_customer_rating=None, driver_customer_note="",
            restaurant_driver_rating=2, restaurant_driver_note="late",
            delivered_at=timezone.now())
        base.update(over)
        return SimpleNamespace(**base)

    def test_driver_cannot_see_customer_score_before_rating(self):
        from accounts.views import _blind_ratings
        out = _blind_ratings(self._job(), "driver")
        self.assertIsNone(out["customer_driver_rating"])
        self.assertIsNone(out["restaurant_driver_rating"])
        self.assertEqual(out["customer_driver_note"], "")

    def test_driver_sees_after_rating_and_own_leg(self):
        from accounts.views import _blind_ratings
        out = _blind_ratings(
            self._job(driver_customer_rating=5), "driver")
        self.assertEqual(out["customer_driver_rating"], 1)
        self.assertEqual(out["driver_customer_rating"], 5)
        self.assertEqual(out["restaurant_driver_note"], "")

    def test_customer_sees_own_not_counterpart(self):
        from accounts.views import _blind_ratings
        out = _blind_ratings(self._job(customer_driver_rating=None),
                             "customer")
        self.assertIsNone(out["driver_customer_rating"])
        out2 = _blind_ratings(self._job(), "customer")
        self.assertEqual(out2["customer_driver_rating"], 1)

    def test_reveal_after_seven_days_and_admin_full(self):
        from accounts.views import _blind_ratings
        old = self._job(
            delivered_at=timezone.now() - timedelta(days=8))
        self.assertEqual(
            _blind_ratings(old, "driver")["customer_driver_rating"], 1)
        self.assertEqual(
            _blind_ratings(self._job(), "admin")["customer_driver_note"],
            "slow")
        self.assertEqual(
            _blind_ratings(self._job(), "restaurant")
            ["restaurant_driver_note"], "late")


class RatingViewTrackCTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        from accounts.views import DeliveryRatingView
        self.view = DeliveryRatingView.as_view()

    def _job(self, **over):
        base = dict(
            pk=1, id=1, tenant_id=1, order_number="ORD-1", driver=None,
            delivered_at=timezone.now(),
            customer_driver_rating=None, driver_customer_rating=None,
            restaurant_driver_rating=None)
        base.update(over)
        return SimpleNamespace(**base)

    def _post(self, data, *, user=None, tenant=None, slug=True,
              update_rows=1, job=None):
        url = "/api/marketplace/track/ORD-1/rate/"
        if slug:
            url += "?restaurant=myrestaurant"
        req = self.factory.post(url, data, format="json")
        if user is not None:
            force_authenticate(req, user=user)
        req.session = {}
        if tenant is not None:
            req.tenant = tenant
        tenant_obj = SimpleNamespace(id=1, slug="myrestaurant",
                                     schema_name="resto")
        with patch("tenancy.models.Tenant") as tenant_m, \
                patch("accounts.models.DeliveryJob") as dj_m:
            tenant_m.objects.get.return_value = tenant_obj
            dj_m.objects.get.return_value = job or self._job()
            dj_m.objects.filter.return_value.update.return_value = update_rows
            return self.view(req, order_number="ORD-1")

    def test_restaurant_leg_without_slug_uses_tenant_context(self):
        owner = SimpleNamespace(
            is_authenticated=True, is_superuser=False,
            is_platform_admin=False, tenant_id=1, role="tenant_owner",
            effective_perm_manage_orders=lambda: True)
        resp = self._post(
            {"role": "restaurant", "score": 5}, user=owner,
            tenant=SimpleNamespace(id=1, slug="myrestaurant",
                                   schema_name="resto"),
            slug=False)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_restaurant_leg_other_tenant_forbidden(self):
        owner = SimpleNamespace(
            is_authenticated=True, is_superuser=False,
            is_platform_admin=False, tenant_id=999, role="tenant_owner",
            effective_perm_manage_orders=lambda: True)
        resp = self._post({"role": "restaurant", "score": 5}, user=owner)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_float_and_bool_scores_rejected(self):
        for bad in (4.5, True, "4.5"):
            resp = self._post({"role": "driver", "score": bad})
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rating_window_closed(self):
        resp = self._post(
            {"role": "driver", "score": 4},
            job=self._job(
                delivered_at=timezone.now() - timedelta(days=15)))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "rating_window_closed")

    def test_concurrent_duplicate_loses_conditional_update(self):
        from accounts.models import Customer
        driver = SimpleNamespace(id=7)
        resp = self._post(
            {"role": "driver", "score": 4}, user=Customer(id=7),
            job=self._job(driver=driver), update_rows=0)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "already_rated")


# ── 5. Proof-photo milestone ─────────────────────────────────────────────

class ProofMilestoneTests(SimpleTestCase):
    def _run(self, *, proof_url):
        from accounts.push import notify_customer_order_milestone_sync

        order = SimpleNamespace(
            id=55, customer_id=42, delivery_proof_photo_url=proof_url)
        tenant = SimpleNamespace(id=1, name="Resto", schema_name="resto")
        cust = SimpleNamespace(locale="fr", notify_order_updates=True)
        sub = SimpleNamespace(
            id=1, customer_id=42, endpoint="https://push.example/1",
            p256dh="k", auth="a")
        sent = {}

        def fake_send(endpoint, p256dh, auth, title, body, url,
                      extra=None, ttl=120):
            sent.update(title=title, body=body, url=url, extra=extra)
            return "ok"

        order_qs = MagicMock()
        order_qs.only.return_value.first.return_value = order
        with patch("django_tenants.utils.schema_context",
                   return_value=_noop_ctx()), \
                patch("tenancy.models.Tenant") as tenant_m, \
                patch("menu.models.Order") as order_m, \
                patch("accounts.models.Customer") as cust_m, \
                patch("accounts.models.CustomerPushSubscription") as sub_m, \
                patch("menu.push._send_one", side_effect=fake_send), \
                patch("accounts.private_media.mint_proof_url",
                      return_value="/api/private-media/SIGNED/") as mint_m, \
                patch("accounts.notifications.create_customer_notification") as inbox_m, \
                patch("accounts.notifications.record_notification"):
            tenant_m.objects.filter.return_value.first.return_value = tenant
            order_m.objects.filter.return_value = order_qs
            cust_m.objects.filter.return_value.first.return_value = cust
            sub_m.objects.filter.return_value = [sub]
            n = notify_customer_order_milestone_sync("ORD-1", 1, "delivered")
        return n, sent, mint_m, inbox_m

    def test_photo_delivery_notifies_with_signed_url(self):
        n, sent, mint_m, inbox_m = self._run(
            proof_url="/media/uploads/private/proof-uuid.jpg")
        self.assertEqual(n, 1)
        self.assertIn("photo", sent["body"])
        self.assertEqual(
            sent["extra"]["proof_photo_url"], "/api/private-media/SIGNED/")
        self.assertNotIn("uploads/private", str(sent))
        mint_m.assert_called_once()
        # Durable inbox deep-links to the order page (re-mints on view),
        # never carries the expiring signed URL.
        self.assertEqual(inbox_m.call_args.kwargs["url"], "/orders/ORD-1")
        self.assertNotIn("SIGNED", str(inbox_m.call_args))

    def test_code_delivery_unchanged_no_proof(self):
        n, sent, mint_m, _inbox = self._run(proof_url="")
        self.assertEqual(n, 1)
        self.assertIsNone(sent["extra"])
        mint_m.assert_not_called()


# ── 2+3. Accept race / fail-closed / overdue COD ─────────────────────────

class AcceptTrackCTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        from accounts.views import DriverJobAcceptView
        self.view = DriverJobAcceptView.as_view()
        rr = patch("accounts.models.RideRequest")
        self.mock_rr = rr.start()
        self.addCleanup(rr.stop)
        self.mock_rr.objects.filter.return_value.exclude.return_value \
            .exists.return_value = False
        cap = patch("accounts.cash_service.driver_at_cash_cap",
                    return_value=False)
        cap.start()
        self.addCleanup(cap.stop)

    def _customer(self):
        from accounts.models import Customer
        c = Customer(
            id=1, name="Rider", phone="+212600000009", is_driver=True,
            driver_approved=True, is_driver_online=True,
            driver_verification_status="approved",
            driver_id_doc_url="https://x/id.jpg",
            driver_licence_url="https://x/lic.jpg",
            driver_insurance_url="https://x/ins.jpg",
            driver_registration_url="https://x/reg.jpg")
        c.driver_position_updated_at = timezone.now()
        c.driver_lat = 33.57
        c.driver_lng = -7.59
        c.save = MagicMock()
        return c

    def _job(self, **over):
        job = MagicMock()
        job.pk = 9
        job.id = 9
        job.tenant_id = 1
        job.order_number = "ORD-9"
        job.is_open_pool = True
        job.offered_to_id = None
        job.offer_expires_at = None
        job.business_type = "restaurant"
        job.declined_by = []
        job.released_by_driver_id = None
        job.release_exclusion_until = None
        job.batch_id = ""
        for k, v in over.items():
            setattr(job, k, v)
        return job

    def _post(self, job, *, claim_rows=1, cod_blocked=(False, "", {}),
              eligibility=None):
        customer = self._customer()
        req = self.factory.post("/api/driver/jobs/9/accept/")
        req.session = {}
        force_authenticate(req, user=customer)
        patches = [
            patch("accounts.views._serialize_driver_active_job",
                  return_value={"id": 9}),
            patch("accounts.views._notify_customer_milestone"),
            patch("accounts.models.DeliveryJob"),
            patch("accounts.views.Customer"),
            patch("accounts.cash_service.driver_cod_blocked",
                  return_value=cod_blocked),
            patch("django.db.transaction.atomic",
                  return_value=_noop_atomic()),
        ]
        if eligibility is not None:
            patches.append(patch(
                "accounts.delivery_scale.dispatch_eligibility",
                side_effect=eligibility))
        else:
            patches.append(patch(
                "accounts.delivery_scale.dispatch_eligibility",
                return_value=(True, "", {})))
        ctxs = [p.__enter__() for p in patches]
        try:
            mock_dj, mock_cust = ctxs[2], ctxs[3]
            mock_dj.Status.SEARCHING = "searching"
            mock_dj.Status.ASSIGNED = "assigned"
            mock_dj.Status.AT_RESTAURANT = "at_restaurant"
            mock_dj.Status.PICKED_UP = "picked_up"
            mock_dj.objects.filter.return_value.first.return_value = None
            mock_dj.objects.select_for_update.return_value.get \
                .return_value = job
            mock_dj.objects.filter.return_value.update \
                .return_value = claim_rows
            mock_cust.objects.select_for_update.return_value.filter \
                .return_value.first.return_value = customer
            return self.view(req, job_id=9)
        finally:
            for p in reversed(patches):
                p.__exit__(None, None, None)

    def test_conditional_claim_loser_gets_409(self):
        resp = self._post(self._job(), claim_rows=0)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "job_not_available")

    def test_eligibility_exception_fails_closed_503(self):
        resp = self._post(
            self._job(), eligibility=RuntimeError("boom"))
        self.assertEqual(
            resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "eligibility_unavailable")

    def test_overdue_handin_blocks_cod_accept(self):
        with patch("accounts.views._driver_cash_payload",
                   return_value={"cash_cod_blocked": True}):
            resp = self._post(
                self._job(),
                cod_blocked=(True, "cash_handin_overdue", {}))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "cash_handin_overdue")

    def test_live_offer_moved_to_other_driver_at_claim(self):
        # Offer was live to another driver (cascade moved it during
        # checks): expiry re-check under lock refuses.
        job = self._job(
            is_open_pool=False, offered_to_id=999,
            offer_expires_at=timezone.now() + timedelta(seconds=30))
        resp = self._post(job)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "offered_elsewhere")
