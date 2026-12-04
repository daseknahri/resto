"""TEST seed (seed_test_data.py): idempotency, matrix, wallets, jobs.

Two layers in one file:
- Pure-logic SimpleTestCase tests — run in BOTH modes (no-PG and
  with-PG): the order matrix covers all 8 statuses x 3 fulfillment
  types, every seeded row is TEST-marked, and the planned wallet ledger
  sums to the expected balances.
- Real-DB TransactionTestCase tests — skip without Postgres (same
  _dbprobe pattern as test_r10_money_reads.py): a real `test` tenant
  schema is created by the seeder itself (call_command), run twice to
  prove idempotency, --reset to prove a clean rebuild, and every
  coverage cell is asserted against real rows.

Phone base 600970010: reserved for this file (600910010 ... 600960010
are taken by earlier PG suites). The seeder's own test customers live
in +212 600 971 xxx, so the two can never collide.

Public-schema rows (Customer, DeliveryJob, User) are NEVER deleted by
the stock TransactionTestCase teardown (see _fixture_teardown): the
suite purges the TEST tenant deterministically in tearDownClass via
the purge_test_data command.
"""
import itertools
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase
from django_tenants.utils import schema_context

import _dbprobe
from accounts.views import MarketplaceMenuView
from django.contrib.auth import authenticate
from django.core.cache import cache
from menu.management.commands.seed_test_data import (
    CLIENT_MOVEMENTS,
    EXPECTED_CLIENT_BALANCE,
    EXPECTED_DRIVER_BALANCE,
    EXPECTED_FLOAT_BALANCE,
    ORDER_MATRIX,
    RESERVATION_SOURCE,
    TEST_SCHEMA,
    TEST_STAFF_PASSWORD,
    TEST_TZ,
)
from rest_framework.test import APIRequestFactory, force_authenticate
from sales.sla import RESERVATION_SOURCES

_DB_AVAILABLE = _dbprobe.db_available()

_phone_seq = itertools.count(600970010)


def _uphone():
    return "+212" + str(next(_phone_seq))


# ── pure logic (runs in both modes) ──────────────────────────────────────

class SeedMatrixShapeTests(SimpleTestCase):
    def test_matrix_covers_all_eight_statuses(self):
        statuses = {row[1] for row in ORDER_MATRIX}
        self.assertEqual(
            statuses,
            {"scheduled", "pending", "confirmed", "preparing", "ready",
             "out_for_delivery", "completed", "cancelled"},
        )

    def test_matrix_covers_all_three_fulfillment_types(self):
        self.assertEqual(
            {row[2] for row in ORDER_MATRIX}, {"table", "pickup", "delivery"}
        )

    def test_matrix_has_twenty_plan_rows_plus_extras(self):
        self.assertEqual(len(ORDER_MATRIX), 26)
        numbers = [row[0] for row in ORDER_MATRIX]
        self.assertEqual(len(set(numbers)), 26)
        self.assertTrue(all(n.startswith("TEST-") for n in numbers))

    def test_every_matrix_total_ties_to_items_plus_fee(self):
        # Total = sum(item price x qty, voided/comped excluded) + fee
        # - promotion discount (TEST-022 only). Prices live in the seeder's
        # DISHES table; re-declare the ones the matrix uses here so the
        # test pins the money independently of the seeder code.
        prices = {
            "test-tagine-poulet": Decimal("65.00"),
            "test-tagine-agneau": Decimal("85.00"),
            "test-couscous-legumes": Decimal("55.00"),
            "test-couscous-poulet": Decimal("60.00"),
            "test-pastilla-poulet": Decimal("45.00"),
            "test-pastilla-mer": Decimal("70.00"),
            "test-harira": Decimal("18.00"),
            "test-the-menthe": Decimal("12.00"),
            "test-jus-avocat": Decimal("20.00"),
            "test-msemen": Decimal("10.00"),
            "test-tagine-pause": Decimal("75.00"),
        }
        for num, _s, _f, _p, total, _w, fee, items, _pay in ORDER_MATRIX:
            items_sum = sum(
                prices[dish] * qty
                for dish, qty, _seat, comped, voided in items
                if not comped and not voided
            )
            discount = Decimal("10.00") if num == "TEST-022" else Decimal("0.00")
            self.assertEqual(
                Decimal(total), items_sum + Decimal(fee) - discount, num
            )

    def test_every_payment_row_sums_to_its_order_total(self):
        for num, _s, _f, pay_status, total, _w, _fee, _items, payments in ORDER_MATRIX:
            paid = sum(Decimal(a) for _m, a in payments)
            if pay_status == "paid":
                self.assertEqual(paid, Decimal(total), num)
            else:
                self.assertEqual(paid, Decimal("0.00"), num)

    def test_test_staff_password_is_documented_test_only(self):
        # GAP-2: the seeder must carry one documented TEST-only password
        # for the three seeded staff users — a throwaway credential for the
        # TEST tenant, never a real one. The PG tests below prove it logs in.
        self.assertTrue(TEST_STAFF_PASSWORD)
        self.assertIsInstance(TEST_STAFF_PASSWORD, str)
        self.assertNotEqual(TEST_STAFF_PASSWORD, "password")

    def test_reservation_source_is_a_recognised_reservation_source(self):
        # GAP-6: the owner reservations list only shows Leads whose source
        # is in sales/sla.py's RESERVATION_SOURCES; the seeder's constant
        # must be one of them (the PG tests below prove the rows carry it).
        self.assertIn(RESERVATION_SOURCE, RESERVATION_SOURCES)

    def test_planned_client_ledger_sums_to_expected_balance(self):
        wallet_in = {"topup", "refund", "bonus", "loyalty", "transfer_in", "earning"}
        balance = Decimal("0.00")
        for tx_type, amount, _ref, _key in CLIENT_MOVEMENTS:
            amount = Decimal(amount)
            balance += amount if tx_type in wallet_in else -amount
        self.assertEqual(balance, EXPECTED_CLIENT_BALANCE)
        self.assertEqual(EXPECTED_DRIVER_BALANCE, Decimal("308.00"))
        self.assertEqual(EXPECTED_FLOAT_BALANCE, Decimal("1500.00"))


# ── real DB (skips without Postgres) ─────────────────────────────────────

@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class SeedTestDataPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # Stock TRUNCATE cannot run while the test tenant schema exists;
        # the suite purges deterministically in tearDownClass instead.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Defensive: a previous crashed run may have left the schema/row.
        call_command("purge_test_data", stdout=StringIO())

    @classmethod
    def tearDownClass(cls):
        try:
            call_command("purge_test_data", stdout=StringIO())
        finally:
            super().tearDownClass()

    # ── helpers ──────────────────────────────────────────────────────────
    def _seed(self):
        call_command("seed_test_data", stdout=StringIO())

    def _counts(self):
        from accounts.models import Customer, DeliveryJob, WalletTransaction
        from menu.models import Order
        from sales.models import Lead
        from tenancy.models import Tenant

        tenant = Tenant.objects.get(slug="test")
        with schema_context(TEST_SCHEMA):
            orders = Order.objects.count()
        return {
            "orders": orders,
            "customers": Customer.objects.filter(
                phone__startswith="+212600971"
            ).count(),
            "wallet_txns": WalletTransaction.objects.filter(
                note__startswith="TEST SEED"
            ).count(),
            "jobs": DeliveryJob.objects.filter(tenant_id=tenant.id).count(),
            "leads": Lead.objects.filter(tenant_id=tenant.id).count(),
        }

    def _order(self, number):
        from menu.models import Order

        with schema_context(TEST_SCHEMA):
            return Order.objects.get(order_number=number)

    # ── tests ────────────────────────────────────────────────────────────
    def test_seeded_staff_users_authenticate_with_test_password(self):
        # GAP-2: after seeding, all three staff users authenticate with the
        # documented TEST-only password (authenticate() AND the test-client
        # session login, which is what the /api/login/ endpoint drives).
        from accounts.models import User

        self._seed()
        for username in (
            "test-owner@rostoy.test",
            "test-waiter@rostoy.test",
            "test-staff-out@rostoy.test",
        ):
            with self.subTest(user=username):
                user = authenticate(username=username, password=TEST_STAFF_PASSWORD)
                self.assertIsNotNone(user, username)
                self.assertEqual(user.username, username)
                self.assertFalse(user.must_change_password)
                self.assertTrue(
                    self.client.login(username=username, password=TEST_STAFF_PASSWORD)
                )
                self.client.logout()
        # A create-only re-run restores login: corrupt the password, re-seed,
        # and the documented password works again (the fix is unconditional,
        # not create-only).
        owner = User.objects.get(username="test-owner@rostoy.test")
        owner.set_password("something-else-entirely")
        owner.save()
        self.assertIsNone(
            authenticate(
                username="test-owner@rostoy.test", password=TEST_STAFF_PASSWORD
            )
        )
        self._seed()
        self.assertIsNotNone(
            authenticate(
                username="test-owner@rostoy.test", password=TEST_STAFF_PASSWORD
            )
        )

    def test_seed_publishes_test_menu(self):
        # GAP-3: after seeding, Profile.is_menu_published is True with
        # published_at set, the fresh-publish gate counts >= 1 visible
        # category AND >= 1 visible dish, and the real public marketplace
        # menu endpoint serves the menu (no menu_unpublished / unavailable).
        from menu.models import Category, Dish
        from menu.visibility import (
            CUSTOMER_VISIBLE_CATEGORY_FILTER,
            CUSTOMER_VISIBLE_DISH_FILTER,
        )
        from tenancy.models import Profile, Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        profile = Profile.objects.get(tenant=tenant)
        self.assertTrue(profile.is_menu_published)
        self.assertIsNotNone(profile.published_at)
        with schema_context(TEST_SCHEMA):
            self.assertGreaterEqual(
                Category.objects.filter(**CUSTOMER_VISIBLE_CATEGORY_FILTER).count(), 1
            )
            self.assertGreaterEqual(
                Dish.objects.filter(**CUSTOMER_VISIBLE_DISH_FILTER).count(), 1
            )
        # The public gate itself: anonymous marketplace menu serves 200
        # with real dishes (the live GAP-3 symptom was 404 unavailable).
        cache.clear()
        factory = APIRequestFactory()
        req = factory.get("/api/marketplace/menu/test/")
        from django.contrib.auth.models import AnonymousUser

        req.user = AnonymousUser()
        resp = MarketplaceMenuView.as_view()(req, slug="test")
        self.assertEqual(resp.status_code, 200)
        self.assertNotEqual(resp.data.get("code"), "unavailable")
        dishes = [
            d
            for sc in resp.data.get("super_categories", [])
            for cat in sc.get("categories", [])
            for d in cat.get("dishes", [])
        ]
        self.assertGreaterEqual(len(dishes), 1)
        # A plain re-run re-publishes after an operator unpublishes.
        profile.is_menu_published = False
        profile.published_at = None
        profile.save(update_fields=["is_menu_published", "published_at"])
        self._seed()
        profile.refresh_from_db()
        self.assertTrue(profile.is_menu_published)
        self.assertIsNotNone(profile.published_at)

    def test_seeded_reservations_carry_reservation_source(self):
        # GAP-6 (a): after seeding, all 3 reservation Leads carry
        # source="reservation" — the value the owner reservations
        # queryset filters on (sales/sla.py RESERVATION_SOURCES).
        from sales.models import Lead
        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        leads = {lead.name: lead for lead in Lead.objects.filter(tenant_id=tenant.id)}
        self.assertEqual(
            set(leads),
            {
                "Test Reservation Soir",
                "Test Reservation Confirmée",
                "Test Reservation Absente",
            },
        )
        for name, lead in leads.items():
            with self.subTest(reservation=name):
                self.assertEqual(lead.source, RESERVATION_SOURCE)
        # The 20:00 one: booked for 20:00 tenant-local time tonight.
        confirmed = leads["Test Reservation Confirmée"]
        self.assertEqual(confirmed.booked_for.astimezone(TEST_TZ).hour, 20)

    def test_owner_reservations_endpoint_lists_seeded_reservations(self):
        # GAP-6 (b): with-PG, an owner client calling
        # GET /api/owner/reservations/ sees the 3 seeded reservations
        # (the live symptom was 200 with 0 rows while the data existed —
        # table-1 detail surfaced reservation id 19, 20:00, "Test
        # Reservation Confirmée").
        from datetime import datetime

        from accounts.models import User
        from sales.views import OwnerReservationListView
        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        owner = User.objects.get(username="test-owner@rostoy.test")
        factory = APIRequestFactory()
        req = factory.get("/api/owner/reservations/")
        force_authenticate(req, user=owner)
        req.tenant = tenant
        resp = OwnerReservationListView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["pagination"]["total"], 3)
        rows = resp.data["results"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            {row["name"] for row in rows},
            {
                "Test Reservation Soir",
                "Test Reservation Confirmée",
                "Test Reservation Absente",
            },
        )
        for row in rows:
            with self.subTest(reservation=row["name"]):
                self.assertEqual(row["source"], RESERVATION_SOURCE)
        # The identifiable 20:00 row is visible with its 20:00 slot.
        confirmed = next(
            row for row in rows if row["name"] == "Test Reservation Confirmée"
        )
        booked_for = datetime.fromisoformat(
            confirmed["booked_for"].replace("Z", "+00:00")
        )
        self.assertEqual(booked_for.astimezone(TEST_TZ).hour, 20)

    def test_reseed_restores_reservation_source(self):
        # GAP-6 (c): a plain re-run restores the source after deliberate
        # corruption — same unconditional pattern as the GAP-2 password
        # and GAP-3 publish fixes.
        from sales.models import Lead
        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        Lead.objects.filter(tenant_id=tenant.id).update(source="")
        self.assertFalse(
            Lead.objects.filter(tenant_id=tenant.id, source=RESERVATION_SOURCE).exists()
        )
        self._seed()
        self.assertEqual(Lead.objects.filter(tenant_id=tenant.id).count(), 3)
        self.assertFalse(
            Lead.objects.filter(tenant_id=tenant.id)
            .exclude(source=RESERVATION_SOURCE)
            .exists()
        )

    def test_driver_earning_uses_reconciler_key_and_is_credited_once(self):
        # GAP-8: the seeded TEST-014 earning must carry the reconciler's
        # key `earning:{job.id}` so reconcile_driver_earnings sees it and
        # does NOT credit the 8.00 a second time (live: a second 8.00 tx,
        # tx 70, 2026-12-02 01:14:25Z, driver balance 316.00 instead of
        # 308.00). Seed, plain re-seed, reconcile: exactly one earning tx
        # for TEST-014 and a 308.00 driver balance throughout.
        from accounts.models import Customer, DeliveryJob, WalletTransaction

        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        driver = Customer.objects.get(phone="+212600971002")
        job_014 = DeliveryJob.objects.get(
            tenant_id=tenant.id, order_number="TEST-014"
        )
        earning_key = f"earning:{job_014.id}"

        def _earning_state():
            txs = list(
                WalletTransaction.objects.filter(customer=driver, type="earning")
            )
            driver.refresh_from_db()
            return txs, driver.wallet_balance

        txs, balance = _earning_state()
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0].idempotency_key, earning_key)
        self.assertEqual(txs[0].reference, "TEST-014")
        self.assertEqual(txs[0].amount, Decimal("8.00"))
        self.assertEqual(balance, EXPECTED_DRIVER_BALANCE)
        # A plain re-seed duplicates nothing...
        self._seed()
        txs, balance = _earning_state()
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0].idempotency_key, earning_key)
        self.assertEqual(balance, EXPECTED_DRIVER_BALANCE)
        # ...and neither does a reconcile run afterwards (the live GAP-8
        # symptom was a second 8.00 credit here).
        call_command("reconcile_driver_earnings", stdout=StringIO())
        txs, balance = _earning_state()
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0].idempotency_key, earning_key)
        self.assertEqual(balance, EXPECTED_DRIVER_BALANCE)
        # The reconciler itself agrees: a second run finds all credited.
        out = StringIO()
        call_command("reconcile_driver_earnings", stdout=out)
        self.assertIn("all credited", out.getvalue())

    def test_reseed_migrates_legacy_earning_key_without_double_credit(self):
        # GAP-8 (migration path): a DB seeded by the pre-fix seeder holds
        # the earning under `test-seed-earning-014`. A re-seed with the
        # fixed seeder must rename it onto `earning:{job.id}` - not mint
        # a second 8.00 row. Simulate the old state by renaming the key
        # back, then re-seed (and reconcile: still exactly one earning).
        from accounts.models import Customer, DeliveryJob, WalletTransaction

        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        driver = Customer.objects.get(phone="+212600971002")
        job_014 = DeliveryJob.objects.get(
            tenant_id=tenant.id, order_number="TEST-014"
        )
        earning_key = f"earning:{job_014.id}"
        WalletTransaction.objects.filter(idempotency_key=earning_key).update(
            idempotency_key="test-seed-earning-014"
        )
        self.assertFalse(
            WalletTransaction.objects.filter(idempotency_key=earning_key).exists()
        )
        self._seed()
        txs = list(
            WalletTransaction.objects.filter(customer=driver, type="earning")
        )
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0].idempotency_key, earning_key)
        self.assertEqual(txs[0].amount, Decimal("8.00"))
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, EXPECTED_DRIVER_BALANCE)
        call_command("reconcile_driver_earnings", stdout=StringIO())
        txs = list(
            WalletTransaction.objects.filter(customer=driver, type="earning")
        )
        self.assertEqual(len(txs), 1)
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, EXPECTED_DRIVER_BALANCE)

    def test_tenant_is_pro_with_checkout(self):
        from tenancy.models import Domain, Profile, Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        self.assertEqual(tenant.plan.code, "pro")
        self.assertTrue(tenant.plan.can_checkout)
        self.assertTrue(
            Domain.objects.filter(
                domain="test.menu.ibnbatoutaweb.com", tenant=tenant
            ).exists()
        )
        profile = Profile.objects.get(tenant=tenant)
        self.assertFalse(profile.sms_notifications_enabled)
        self.assertFalse(profile.reservation_reminders_enabled)
        self.assertEqual(profile.timezone, "Africa/Casablanca")

    def test_idempotent_second_run_creates_no_duplicates(self):
        self._seed()
        first = self._counts()
        self.assertEqual(first["orders"], 26)
        self.assertEqual(first["customers"], 3)
        self.assertEqual(first["jobs"], 8)
        self.assertEqual(first["leads"], 3)
        self._seed()
        second = self._counts()
        self.assertEqual(first, second)

    def test_reset_rebuilds_clean(self):
        self._seed()
        self._seed()
        before = self._counts()
        call_command("seed_test_data", "--reset", stdout=StringIO())
        after = self._counts()
        self.assertEqual(before, after)
        self.assertEqual(after["orders"], 26)

    def test_order_matrix_status_payment_and_totals(self):
        self._seed()
        expected = {
            row[0]: (row[1], row[2], row[3], Decimal(row[4]), Decimal(row[5]))
            for row in ORDER_MATRIX
        }
        for number, (status, fulfill, pay_status, total, wallet_paid) in expected.items():
            with self.subTest(order=number):
                order = self._order(number)
                self.assertEqual(order.status, status)
                self.assertEqual(order.fulfillment_type, fulfill)
                self.assertEqual(order.payment_status, pay_status)
                self.assertEqual(order.total, total)
                self.assertEqual(order.wallet_amount_paid, wallet_paid)
                self.assertEqual(order.currency, "MAD")
                self.assertTrue(order.customer_name.startswith("test-"))

    def test_wallet_balances_tie_to_ledgers(self):
        from accounts.models import Customer, WalletTransaction
        from tenancy.models import Tenant

        self._seed()
        client = Customer.objects.get(phone="+212600971001")
        driver = Customer.objects.get(phone="+212600971002")
        driver_zero = Customer.objects.get(phone="+212600971003")
        self.assertEqual(client.wallet_balance, EXPECTED_CLIENT_BALANCE)
        self.assertEqual(driver.wallet_balance, EXPECTED_DRIVER_BALANCE)
        self.assertEqual(driver_zero.wallet_balance, Decimal("0.00"))
        # Recompute the client balance from the ledger rows (in = +).
        wallet_in = {"topup", "refund", "bonus", "loyalty", "transfer_in", "earning"}
        recomputed = Decimal("0.00")
        for txn in WalletTransaction.objects.filter(customer=client):
            recomputed += txn.amount if txn.type in wallet_in else -txn.amount
        self.assertEqual(recomputed, EXPECTED_CLIENT_BALANCE)
        # R11-D6: the driver ledger ties too (top-up 300 + earning 8).
        driver_recomputed = Decimal("0.00")
        for txn in WalletTransaction.objects.filter(customer=driver):
            driver_recomputed += txn.amount if txn.type in wallet_in else -txn.amount
        self.assertEqual(driver_recomputed, EXPECTED_DRIVER_BALANCE)
        # Every seeded wallet row is TEST-marked.
        self.assertFalse(
            WalletTransaction.objects.filter(customer=client)
            .exclude(note__startswith="TEST SEED")
            .exists()
        )
        # Owner float: FUND 2000 − DISTRIBUTION 500 = 1500.
        tenant = Tenant.objects.get(slug="test")
        self.assertEqual(tenant.float_balance, EXPECTED_FLOAT_BALANCE)

    def test_reseed_keeps_hand_added_client_refund_in_stored_balance(self):
        # R11-M6 / R11-D6: the stored balance is recomputed from the DB
        # ledger, not from the seeder's own movement list. Seed, add one
        # extra ledger row by hand (a +20.00 refund with a non-seed key,
        # mimicking a D4 cancel refund minted outside the seed), plain
        # re-seed: the stored balance must equal the ledger sum (255.00),
        # no seed row duplicated, no seed row dropped. Cleanup restores
        # the plain-seed state so the suite stays order-safe.
        from accounts.models import Customer, WalletTransaction
        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        client = Customer.objects.get(phone="+212600971001")
        seed_keys = {row[3] for row in CLIENT_MOVEMENTS}
        hand_key = "hand-added-d4-refund-r11d"
        try:
            WalletTransaction.objects.create(
                customer=client, type="refund", amount=Decimal("20.00"),
                reference="TEST-018", tenant_id=tenant.id,
                note="HAND-ADDED test refund (not seed)",
                idempotency_key=hand_key, balance_after=Decimal("255.00"),
                currency="MAD",
            )
            self._seed()
            client.refresh_from_db()
            self.assertEqual(client.wallet_balance, Decimal("255.00"))
            # Ledger sum agrees with the stored balance.
            wallet_in = {"topup", "refund", "bonus", "loyalty", "transfer_in", "earning"}
            recomputed = Decimal("0.00")
            for txn in WalletTransaction.objects.filter(customer=client):
                recomputed += txn.amount if txn.type in wallet_in else -txn.amount
            self.assertEqual(recomputed, Decimal("255.00"))
            # No seed row duplicated, no seed row dropped, hand row kept once.
            kept_keys = set(
                WalletTransaction.objects.filter(customer=client).values_list(
                    "idempotency_key", flat=True
                )
            )
            self.assertEqual(kept_keys, seed_keys | {hand_key})
        finally:
            WalletTransaction.objects.filter(idempotency_key=hand_key).delete()
            self._seed()

    def test_reseed_keeps_hand_added_driver_earning_in_stored_balance(self):
        # R11-M6 / R11-D6 (driver): same ledger-derived rule — an extra
        # +5.00 earning minted outside the seed survives a plain re-seed
        # in the stored driver balance (313.00), with the seed earning
        # still exactly one row under its reconciler key.
        from accounts.models import Customer, DeliveryJob, WalletTransaction
        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        driver = Customer.objects.get(phone="+212600971002")
        job_014 = DeliveryJob.objects.get(
            tenant_id=tenant.id, order_number="TEST-014"
        )
        earning_key = f"earning:{job_014.id}"
        hand_key = "hand-added-driver-earning-r11d"
        try:
            WalletTransaction.objects.create(
                customer=driver, type="earning", amount=Decimal("5.00"),
                reference="TEST-014", tenant_id=tenant.id,
                note="HAND-ADDED test earning (not seed)",
                idempotency_key=hand_key, balance_after=Decimal("313.00"),
                currency="MAD",
            )
            self._seed()
            driver.refresh_from_db()
            self.assertEqual(driver.wallet_balance, Decimal("313.00"))
            seed_earnings = WalletTransaction.objects.filter(
                customer=driver, type="earning", idempotency_key=earning_key
            )
            self.assertEqual(seed_earnings.count(), 1)
            hand = WalletTransaction.objects.filter(
                customer=driver, idempotency_key=hand_key
            )
            self.assertEqual(hand.count(), 1)
        finally:
            WalletTransaction.objects.filter(idempotency_key=hand_key).delete()
            self._seed()

    def test_delivery_jobs_cover_every_state(self):
        from accounts.models import DeliveryJob
        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        jobs = {
            j.order_number: j
            for j in DeliveryJob.objects.filter(tenant_id=tenant.id)
        }
        self.assertEqual(
            {j.status for j in jobs.values()},
            {"searching", "assigned", "picked_up", "delivered", "failed", "cancelled"},
        )
        # FAILED job carries its refund resolution + failure stamp.
        failed = jobs["TEST-023"]
        self.assertEqual(failed.resolution, "refunded_cancelled")
        self.assertIsNotNone(failed.failed_at)
        # Admin-cancelled job must NOT resurrect: terminal + admin resolution.
        cancelled = jobs["TEST-026"]
        self.assertEqual(cancelled.resolution, "admin_cancelled")
        self.assertTrue(cancelled.is_terminal)
        self.assertIsNotNone(cancelled.cancelled_at)
        # Stuck PICKED_UP with a COMPLETED order (rule (h) case).
        self.assertEqual(jobs["TEST-025"].status, "picked_up")
        self.assertEqual(self._order("TEST-025").status, "completed")
        # DELIVERED job whose order is still out_for_delivery (D3 case).
        self.assertEqual(jobs["TEST-024"].status, "delivered")
        self.assertEqual(self._order("TEST-024").status, "out_for_delivery")
        # Zero-balance driver holds no job.
        from accounts.models import Customer

        driver_zero = Customer.objects.get(phone="+212600971003")
        self.assertFalse(
            DeliveryJob.objects.filter(driver=driver_zero).exists()
        )

    def test_staff_shifts_calls_ratings_drawer_tables(self):
        from menu.models import (
            DrawerSession,
            Rating,
            Shift,
            TableLink,
            WaiterCall,
        )
        from accounts.models import User

        self._seed()
        waiter = User.objects.get(username="test-waiter@rostoy.test")
        owner = User.objects.get(username="test-owner@rostoy.test")
        staff_out = User.objects.get(username="test-staff-out@rostoy.test")
        with schema_context(TEST_SCHEMA):
            # Clocked-in waiter + owner (open shifts), one clocked-out staff.
            self.assertTrue(
                Shift.objects.filter(user_id=waiter.id, clock_out__isnull=True).exists()
            )
            self.assertTrue(
                Shift.objects.filter(user_id=owner.id, clock_out__isnull=True).exists()
            )
            self.assertTrue(
                Shift.objects.filter(
                    user_id=staff_out.id, clock_out__isnull=False
                ).exists()
            )
            # Waiter calls: pending + acknowledged (= served; no SERVED state).
            self.assertEqual(
                WaiterCall.objects.filter(status="pending").count(), 1
            )
            self.assertEqual(
                WaiterCall.objects.filter(status="acknowledged").count(), 1
            )
            # Ratings: 5-star + reply, 1-star + reply, unreplied.
            five = Rating.objects.get(order__order_number="TEST-012")
            self.assertEqual(five.score, 5)
            self.assertTrue(five.owner_reply)
            one = Rating.objects.get(order__order_number="TEST-013")
            self.assertEqual(one.score, 1)
            self.assertTrue(one.owner_reply)
            bare = Rating.objects.get(order__order_number="TEST-014")
            self.assertEqual(bare.owner_reply, "")
            # Cash drawer: one open, one closed with a 12.50 short.
            self.assertEqual(
                DrawerSession.objects.filter(status="open").count(), 1
            )
            closed = DrawerSession.objects.get(status="closed")
            self.assertEqual(closed.over_short, Decimal("-12.50"))
            self.assertEqual(closed.counted_total, Decimal("487.50"))
            self.assertEqual(closed.expected_total, Decimal("500.00"))
            # Tables: free / occupied / reserved.
            self.assertEqual(
                {t.slug: t.status for t in TableLink.objects.all()},
                {
                    "test-table-1": "open",
                    "test-table-2": "occupied",
                    "test-table-3": "reserved",
                },
            )

    def test_menu_states(self):
        from menu.models import Category, Dish, SuperCategory

        self._seed()
        with schema_context(TEST_SCHEMA):
            paused = SuperCategory.objects.get(slug="test-pause")
            self.assertTrue(paused.is_temporarily_disabled)
            self.assertFalse(
                Dish.objects.get(slug="test-tagine-pause").is_published
            )
            self.assertFalse(Dish.objects.get(slug="test-chebakia").is_published)
            out = Dish.objects.get(slug="test-tagine-kefta")
            self.assertFalse(out.is_available)
            self.assertEqual(out.stock_qty, 0)
            self.assertEqual(
                Dish.objects.get(slug="test-tagine-sans-image").image_url, ""
            )
            self.assertTrue(
                Dish.objects.get(slug="test-tagine-poulet").is_published
            )
            self.assertTrue(
                Dish.objects.filter(options__isnull=False)
                .distinct()
                .count()
                >= 2
            )
            self.assertTrue(
                Category.objects.filter(is_published=True).count() >= 4
            )

    def test_zreport_netting_ties(self):
        from django.db.models import Sum
        from menu.models import Order, OrderPayment
        from menu.revenue import split_revenue_for_orders
        from tenancy.models import Tenant

        self._seed()
        tenant = Tenant.objects.get(slug="test")
        with schema_context(TEST_SCHEMA):
            paid_completed = Order.objects.filter(
                status="completed", payment_status="paid"
            )
            # Raw rows: cash 467 (012 97 + 014 90 + 015 80 + 016 85 + 022 50
            # + 025 65), wallet 245 (013 85 + 015 40 + 020 120), partial
            # refund on TEST-020 30.
            cash = OrderPayment.objects.filter(
                order__in=paid_completed, method="cash"
            ).aggregate(s=Sum("amount"))["s"]
            wallet = OrderPayment.objects.filter(
                order__in=paid_completed, method="wallet"
            ).aggregate(s=Sum("amount"))["s"]
            self.assertEqual(cash, Decimal("467.00"))
            self.assertEqual(wallet, Decimal("245.00"))
            split = split_revenue_for_orders(
                paid_completed, tenant_id=tenant.id
            )
            # Split nets the 30.00 partial refund off the wallet leg (M2).
            self.assertEqual(Decimal(str(split["cash"])), Decimal("467.00"))
            self.assertEqual(Decimal(str(split["wallet"])), Decimal("215.00"))
            self.assertEqual(
                Decimal(str(split["cash"])) + Decimal(str(split["wallet"])),
                Decimal("682.00"),
            )

    def test_no_notifications_sent_by_seed(self):
        from accounts.models import NotificationLog, OutboxMessage

        before_logs = NotificationLog.objects.count()
        before_outbox = OutboxMessage.objects.count()
        call_command("purge_test_data", stdout=StringIO())
        self._seed()
        self.assertEqual(NotificationLog.objects.count(), before_logs)
        self.assertEqual(OutboxMessage.objects.count(), before_outbox)

    def test_purge_deletes_test_tenant(self):
        from tenancy.models import Tenant

        self._seed()
        self.assertTrue(Tenant.objects.filter(slug="test").exists())
        call_command("purge_test_data", stdout=StringIO())
        self.assertFalse(Tenant.objects.filter(slug="test").exists())
        with connection.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
                [TEST_SCHEMA],
            )
            self.assertIsNone(cur.fetchone())
        # And the seed rebuilds it afterwards (suite stays order-safe).
        self._seed()
        self.assertTrue(Tenant.objects.filter(slug="test").exists())
