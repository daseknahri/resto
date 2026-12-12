"""Wave D-C backend tests: landmark detail, offer payload, guest tracking.

- DeliveryJob dropoff_quarter/landmark/floor/instructions ride the job
  payload untruncated; fee_breakdown + estimated_duration_minutes present.
- Order summary carries tip_amount + payment_type + landmark fields.
- SavedAddress CRUD round-trips quarter/landmark/floor/instructions.
- Guest tracking: signed token reads tracking without an account;
  wrong/expired/garbage tokens 403; only the owner response mints a token.
"""
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tests._dbprobe import db_available

TENANT = 4646
_seq = [0]


def _phone():
    _seq[0] += 1
    return f"+21263{_seq[0]:07d}"


def _mk_customer(**kw):
    from accounts.models import Customer

    defaults = dict(
        phone=_phone(), name="C", phone_verified=True,
        wallet_balance=Decimal("0.00"),
    )
    defaults.update(kw)
    return Customer.objects.create(**defaults)


def _mk_job(**kw):
    from accounts.models import DeliveryJob

    _seq[0] += 1
    defaults = dict(
        tenant_id=TENANT, order_number=f"ORD-DC-{_seq[0]}",
        status=DeliveryJob.Status.ASSIGNED,
        delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
        platform_commission=Decimal("6.00"),
        pickup_address="1 Rue A, Maarif", delivery_address="2 Rue B",
        pickup_lat=33.59, pickup_lng=-7.61,
        delivery_lat=33.60, delivery_lng=-7.60,
        dropoff_quarter="Hay Mohammadi",
        dropoff_landmark="Pres de la pharmacie Al Amal",
        dropoff_floor="3e etage, porte 12",
        dropoff_instructions="Sonner deux fois",
    )
    defaults.update(kw)
    return DeliveryJob.objects.create(**defaults)


class _Base(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        from accounts.models import Customer, DeliveryJob, SavedAddress
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SET search_path TO public")
        for model in (SavedAddress, DeliveryJob, Customer):
            model.objects.all()._raw_delete(using="default")
        self.factory = APIRequestFactory()


class JobPayloadDcTests(_Base):
    def test_serializer_landmark_fee_breakdown_duration(self):
        from accounts.views import _serialize_delivery_job

        job = _mk_job()
        data = _serialize_delivery_job(job, driver_lat=33.58, driver_lng=-7.62)
        self.assertEqual(data["dropoff_quarter"], "Hay Mohammadi")
        self.assertEqual(data["dropoff_landmark"], "Pres de la pharmacie Al Amal")
        self.assertEqual(data["dropoff_floor"], "3e etage, porte 12")
        self.assertEqual(data["dropoff_instructions"], "Sonner deux fois")
        self.assertEqual(data["pickup_address"], "1 Rue A, Maarif")
        self.assertIsNotNone(data["distance_to_pickup_km"])
        self.assertIsNotNone(data["distance_km"])
        self.assertIsInstance(data["estimated_duration_minutes"], int)
        self.assertGreaterEqual(data["estimated_duration_minutes"], 5)
        self.assertEqual(data["fee_breakdown"], {
            "delivery_fee": "20.00",
            "driver_payout": "14.00",
            "platform_cut": "6.00",
        })

    def test_duration_none_without_coords(self):
        from accounts.views import _serialize_delivery_job

        job = _mk_job(delivery_lat=None, delivery_lng=None)
        data = _serialize_delivery_job(job)
        self.assertIsNone(data["estimated_duration_minutes"])

    def test_order_summary_tip_payment_landmark(self):
        from types import SimpleNamespace

        from accounts.views import _order_summary_dict

        order = SimpleNamespace(
            items=SimpleNamespace(all=lambda: []),
            total=Decimal("100.00"), currency="MAD",
            payment_status="unpaid", fulfillment_type="delivery",
            status="confirmed", delivery_address="2 Rue B",
            customer_note="Appeler en arrivant",
            tip_amount=Decimal("10.00"),
            delivery_quarter="Hay Mohammadi",
            delivery_landmark="Pharmacie Al Amal",
            delivery_floor="3", delivery_instructions="Sonner",
            wallet_amount_paid=Decimal("0.00"),
            customer_name="Sara", customer_phone="+212612345678",
        )
        with patch("menu.views._order_collected_net", return_value=Decimal("0")):
            out = _order_summary_dict(order, include_contact=True, tenant_id=TENANT)
        self.assertEqual(out["tip_amount"], "10.00")
        self.assertEqual(out["payment_type"], "cash")
        self.assertEqual(out["delivery_landmark"], "Pharmacie Al Amal")
        self.assertEqual(out["customer_note"], "Appeler en arrivant")
        self.assertIn("wa.me/212612345678", out["customer_whatsapp_url"])


class SavedAddressDcTests(_Base):
    def test_create_patch_round_trip(self):
        from accounts.views import (
            CustomerSavedAddressDeleteView,
            CustomerSavedAddressListCreateView,
        )

        customer = _mk_customer()
        req = self.factory.post("/api/customer/addresses/", {
            "address": "2 Rue B", "lat": 33.6, "lng": -7.6,
            "quarter": "Hay Mohammadi", "landmark": "Pharmacie Al Amal",
            "floor": "3e", "instructions": "Sonner deux fois",
        }, format="json")
        force_authenticate(req, user=customer)
        res = CustomerSavedAddressListCreateView.as_view()(req)
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data["quarter"], "Hay Mohammadi")
        self.assertEqual(res.data["landmark"], "Pharmacie Al Amal")
        self.assertEqual(res.data["floor"], "3e")
        self.assertEqual(res.data["instructions"], "Sonner deux fois")

        req = self.factory.patch(
            f"/api/customer/addresses/{res.data['id']}/",
            {"landmark": "Mosquee du quartier"}, format="json")
        force_authenticate(req, user=customer)
        res2 = CustomerSavedAddressDeleteView.as_view()(
            req, address_id=res.data["id"])
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.data["landmark"], "Mosquee du quartier")
        self.assertEqual(res2.data["quarter"], "Hay Mohammadi")


class GuestTrackingDcTests(_Base):
    def _tracking(self, job, params, user=None):
        from accounts.views import OrderTrackingView

        qs = "&".join(f"{k}={v}" for k, v in params.items())
        req = self.factory.get(
            f"/api/marketplace/track/{job.order_number}/?{qs}")
        if user is not None:
            force_authenticate(req, user=user)
        tenant = type("T", (), {"id": TENANT, "slug": "dc-test",
                                "schema_name": "public"})()
        with patch("tenancy.models.Tenant") as tenant_model:
            tenant_model.objects.get.return_value = tenant
            return OrderTrackingView.as_view()(
                req, order_number=job.order_number)

    def test_guest_token_reads_without_account(self):
        from accounts.views import make_guest_tracking_token

        driver = _mk_customer(
            is_driver=True, driver_approved=True, name="Youssef",
            driver_lat=33.595, driver_lng=-7.605,
            driver_position_updated_at=timezone.now())
        job = _mk_job(driver=driver)
        token = make_guest_tracking_token(TENANT, job.order_number)
        res = self._tracking(job, {"restaurant": "dc-test", "t": token})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["driver"]["name"], "Youssef")
        # P1-2: guest payload minimized — no phone/WhatsApp/address.
        self.assertNotIn("whatsapp_url", res.data["driver"])
        self.assertNotIn("phone", res.data["driver"])
        self.assertNotIn("delivery_address", res.data)
        # Guest response must not mint a fresh token.
        self.assertNotIn("guest_tracking_token", res.data)

    def test_bad_and_foreign_tokens_forbidden(self):
        from accounts.views import make_guest_tracking_token

        job = _mk_job()
        res = self._tracking(job, {"restaurant": "dc-test", "t": "garbage"})
        self.assertEqual(res.status_code, 403)
        foreign = make_guest_tracking_token(TENANT, "ORD-OTHER-1")
        res = self._tracking(job, {"restaurant": "dc-test", "t": foreign})
        self.assertEqual(res.status_code, 403)
        res = self._tracking(job, {"restaurant": "dc-test"})
        self.assertEqual(res.status_code, 403)

    def test_owner_response_mints_token(self):
        job = _mk_job()
        owner = _mk_customer()
        with patch(
                "accounts.views._tracking_request_owns_order",
                return_value=True):
            res = self._tracking(
                job, {"restaurant": "dc-test"}, user=owner)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data["guest_tracking_token"])
