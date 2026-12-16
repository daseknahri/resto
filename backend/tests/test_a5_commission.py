"""
A5 — Marketplace commission correctness.

Covers the per-tenant commission RATE, the rate SNAPSHOT onto each order, the
tenant-local-month bucketing of the commission statement, and the
admin-only / NOT-owner-editable nature of the platform take-rate knob.

  * commission uses the tenant's Profile.marketplace_commission_pct (a fraction —
    0.15 → 15% of the PRE-discount food_subtotal);
  * commission falls back to 0.10 when the field is null/missing
    (default behaviour MUST be unchanged);
  * the rate used is snapshotted onto the order (Order.commission_rate_applied);
  * the commission statement buckets by the TENANT-LOCAL month — a late-night
    month-boundary order for a non-UTC tenant lands in the right month (the
    queryset is filtered on an aware [month_start, next_month_start) range in the
    tenant's tz, NOT created_at__year/__month in UTC) — and surfaces the rate;
  * marketplace_commission_pct is a PLATFORM revenue knob: it is absent from the
    owner ProfileSerializer write path (an owner cannot set its own commission)
    and is set only via the platform-admin AdminTenantDeliveryView endpoint.

All tests are unit-level (SimpleTestCase + mocks — no real DB or schema switch).
The order view imports its models at function scope INSIDE schema_context, so we
inject fakes through sys.modules (same technique as test_a4_marketplace_cod.py).
"""
import sys
from contextlib import contextmanager
from io import BytesIO
from datetime import datetime, timezone as _tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.views import MarketplacePlaceOrderView
from menu.views import OwnerCommissionStatementView
from sales.views import AdminTenantDeliveryView
from tenancy.serializers import ProfileSerializer


# ── Helpers (mirror test_a4_marketplace_cod.py) ───────────────────────────────

class _FakeDNE(Exception):
    """Stand-in for Model.DoesNotExist so the view's except clause works."""


def _anon():
    u = MagicMock()
    u.is_authenticated = False
    return u


def _sc_mock():
    @contextmanager
    def _inner(*args, **kwargs):
        yield
    return _inner


def _profile(marketplace_commission_pct="0.10"):
    p = MagicMock()
    p.is_menu_published = True
    p.menu_only_mode = False  # menu-only gate (14 Dec): MagicMock attr is truthy
    p.cod_enabled = False
    p.cod_min_paid_orders = 3
    p.lat = None
    p.lng = None
    p.delivery_minimum_order = None  # delivery path reads this; None → no minimum gate
    # Configured delivery pricing (16 Dec guard: unconfigured pricing
    # refuses direct-checkout delivery; this fixture is a priced tenant).
    p.delivery_fee = Decimal("15.00")
    p.delivery_base_fee = Decimal("0")
    p.delivery_per_km = Decimal("0")
    p.delivery_free_over = Decimal("0")
    p.marketplace_commission_pct = (
        Decimal(marketplace_commission_pct) if marketplace_commission_pct is not None else None
    )
    return p


def _dish(slug="burger", price="10.00", currency="MAD", stock_qty=None):
    d = MagicMock()
    d.slug = slug
    d.name = "Burger"
    d.price = Decimal(price)
    d.currency = currency
    d.stock_qty = stock_qty
    d.category = MagicMock()
    d.category.course = 0
    d.combo_components.all.return_value = []
    return d


def _free_delivery_promo():
    """A live free_delivery promo. In checkout its discount is modeled as
    _promo_discount = delivery_fee (a fee waiver) — it must NOT shrink the
    commission food base, since the restaurant keeps the full food revenue."""
    p = MagicMock()
    p.pk = 9
    p.promo_type = "free_delivery"
    p.discount_value = 0
    p.max_uses = None
    p.use_count = 0
    p.min_order_amount = "0"
    p.name = "Free Delivery"
    return p


def _customer(cid=7, wallet="1000"):
    """A real (unsaved) Customer principal (RISK IDENTITY-1: MarketplacePlaceOrderView
    reads the linked customer via customer_or_none(request.user), duck-typed on class name)."""
    from accounts.models import Customer
    c = Customer(id=cid, wallet_balance=Decimal(wallet), name="Repeat Diner",
                 phone="+212600000000", loyalty_points=0)
    c.save = MagicMock()
    return c


def _fake_menu_models(dish):
    order_cls = MagicMock()
    order_cls.objects.filter.return_value.first.return_value = None
    order_cls.objects.filter.return_value.exists.return_value = False

    dish_cls = MagicMock()
    dish_qs = MagicMock()
    dish_qs.select_related.return_value = dish_qs
    dish_qs.prefetch_related.return_value = [dish]
    dish_cls.objects.filter.return_value = dish_qs
    dish_cls.objects.select_for_update.return_value.filter.return_value = []

    promo_cls = MagicMock()
    promo_cls.objects.filter.return_value.order_by.return_value = []

    do_cls = MagicMock()
    do_cls.objects.filter.return_value.select_related.return_value = []

    m = MagicMock()
    m.Dish = dish_cls
    m.DishOption = do_cls
    m.Order = order_cls
    m.OrderItem = MagicMock()
    m.Promotion = promo_cls
    return m, order_cls


@contextmanager
def _inject_module(name, module):
    original = sys.modules.get(name)
    sys.modules[name] = module
    try:
        yield
    finally:
        if original is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original


# ── Commission RATE + SNAPSHOT at marketplace checkout ────────────────────────

class MarketplaceCommissionRateTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = MarketplacePlaceOrderView.as_view()

    def _post(self, data, customer=None):
        req = self.factory.post("/api/marketplace/order/", data, format="json")
        # RISK IDENTITY-1: force_authenticate the Customer principal (read via
        # customer_or_none) instead of hand-setting request.session.
        req.session = {}
        if customer is not None:
            force_authenticate(req, user=customer)
        return self.view(req)

    def _run_order(self, *, profile, customer, promo=None, fulfillment="pickup", delivery_fee="15.00"):
        """Drive a marketplace order to creation; return (response, order_cls).
        Defaults to pickup/no-promo (the existing tests); pass promo= and
        fulfillment="delivery" to exercise the free_delivery commission path."""
        dish = _dish()  # 10.00 each
        fake_menu, order_cls = _fake_menu_models(dish)
        if promo is not None:
            fake_menu.Promotion.objects.filter.return_value.order_by.return_value = [promo]

        created_order = MagicMock()
        created_order.order_number = "ORD-A5"
        created_order.status = "pending"
        created_order.total = Decimal("20.00")
        created_order.delivery_fee = Decimal("0")
        created_order.currency = "MAD"
        created_order.wallet_amount_paid = Decimal("20.00")
        created_order.scheduled_for = None
        order_cls.objects.create.return_value = created_order

        tenant = MagicMock()
        tenant.id = 1
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.schema_name = "bistro"

        cm = MagicMock()
        cm.__enter__ = MagicMock(return_value=None)
        cm.__exit__ = MagicMock(return_value=False)

        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 2}],  # food_subtotal = 20.00
            "fulfillment_type": fulfillment,
        }
        if fulfillment == "delivery":
            payload["delivery_address"] = "12 Rue Test, Casablanca"
            payload["delivery_lat"] = 33.58
            payload["delivery_lng"] = -7.62

        # Fake wallet_tx returned by debit_wallet — amount matches the order total.
        fake_wallet_tx = MagicMock()
        fake_wallet_tx.amount = Decimal("20.00")

        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            with patch("django_tenants.utils.schema_context", _sc_mock()), \
                    patch("tenancy.models.Profile") as mock_profile_cls, \
                    patch("accounts.views.Customer") as mock_cust_cls, \
                    patch("accounts.wallet_service.debit_wallet", return_value=fake_wallet_tx), \
                    patch("django.db.transaction.atomic", return_value=cm), \
                    patch("accounts.views._compute_is_open_now", return_value=True), \
                    patch("accounts.views._is_promo_active_now", return_value=True), \
                    patch("tenancy.delivery_pricing.compute_delivery_fee",
                          return_value={"fee": Decimal(delivery_fee), "out_of_range": False}), \
                    patch("menu.views._cod_eligible", return_value=False), \
                    patch("menu.views._profile_now", return_value=None), \
                    patch("menu.pricing.get_active_happy_hours", return_value=[]), \
                    patch("menu.pricing.effective_unit_price",
                          side_effect=lambda d, hh: (d.price, None)):
                mock_profile_cls.objects.filter.return_value.first.return_value = profile
                mock_cust_cls.DoesNotExist = _FakeDNE
                mock_cust_cls.objects.get.return_value = customer
                with _inject_module("menu.models", fake_menu):
                    resp = self._post(payload, customer=customer)
        return resp, order_cls

    def test_commission_uses_tenant_rate(self):
        """0.15 rate → commission = 15% of the 20.00 food_subtotal = 3.00, and the
        rate is snapshotted onto the order."""
        resp, order_cls = self._run_order(
            profile=_profile(marketplace_commission_pct="0.15"),
            customer=_customer(wallet="1000"),
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        kwargs = order_cls.objects.create.call_args.kwargs
        self.assertEqual(kwargs["commission_amount"], Decimal("3.00"))
        self.assertEqual(kwargs["commission_rate_applied"], Decimal("0.15"))

    def test_commission_defaults_to_10pct_when_null(self):
        """Null rate → falls back to the historical 0.10 (default behaviour unchanged):
        commission = 10% of 20.00 = 2.00; the 0.10 fallback is snapshotted."""
        resp, order_cls = self._run_order(
            profile=_profile(marketplace_commission_pct=None),
            customer=_customer(wallet="1000"),
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        kwargs = order_cls.objects.create.call_args.kwargs
        self.assertEqual(kwargs["commission_amount"], Decimal("2.00"))
        self.assertEqual(kwargs["commission_rate_applied"], Decimal("0.10"))

    def test_commission_charged_on_post_discount_base(self):
        """Checkout basis is POST-discount: the commission is rate × the shared
        commissionable_food_base(food_subtotal, promo, loyalty), NOT rate ×
        food_subtotal. We patch the shared base helper to return a base (15.00)
        distinct from the 20.00 food_subtotal and prove BOTH that the checkout
        delegates the base to it — passing food_subtotal AND both discounts so a
        promo/loyalty redemption shrinks it — and that commission is charged on the
        returned base (10% × 15.00 = 1.50), while the rate snapshot is unchanged."""
        with patch("menu.commission.commissionable_food_base",
                   return_value=Decimal("15.00")) as base_spy:
            resp, order_cls = self._run_order(
                profile=_profile(marketplace_commission_pct="0.10"),
                customer=_customer(wallet="1000"),
            )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

        # Delegates the base to the shared post-discount helper, threading the
        # pre-discount food subtotal + both discounts (0 here — no promo/loyalty).
        base_spy.assert_called_once()
        args = base_spy.call_args.args
        self.assertEqual(args[0], Decimal("20.00"))  # food_subtotal (pre-discount)
        self.assertEqual(args[1], Decimal("0"))      # promo_discount
        self.assertEqual(args[2], Decimal("0"))      # loyalty_discount

        # Commission is rate × the RETURNED base (15.00), not × food_subtotal (20.00).
        kwargs = order_cls.objects.create.call_args.kwargs
        self.assertEqual(kwargs["commission_amount"], Decimal("1.50"))
        self.assertEqual(kwargs["commission_rate_applied"], Decimal("0.10"))

    def test_free_delivery_promo_does_not_reduce_commission_food_base(self):
        """A winning free_delivery promo waives the 15.00 delivery fee (modeled as
        _promo_discount = delivery_fee), but commission must still bill the FULL food
        revenue — the waiver doesn't reduce what the restaurant keeps on food. So the
        food-promo discount threaded into commissionable_food_base is 0, and commission
        = 10% × 20.00 food = 2.00, NOT 10% × (20 − 15) = 0.50 (the bug). Uses the real
        commissionable_food_base."""
        resp, order_cls = self._run_order(
            profile=_profile(marketplace_commission_pct="0.10"),
            customer=_customer(wallet="1000"),
            promo=_free_delivery_promo(),
            fulfillment="delivery",
            delivery_fee="15.00",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        kwargs = order_cls.objects.create.call_args.kwargs
        self.assertEqual(kwargs["commission_amount"], Decimal("2.00"))
        # The order still records the free-delivery waiver as its promotion discount.
        self.assertEqual(kwargs["promotion_discount"], Decimal("15.00"))


# ── Commission STATEMENT — tenant-local month bucketing ───────────────────────

class CommissionStatementBucketTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerCommissionStatementView.as_view()

    def _run(self, *, year, month, tz_name, capture):
        """Drive the statement GET; `capture` collects Order.objects.filter kwargs."""
        tenant = MagicMock()
        tenant.id = 1
        tenant.slug = "bistro"
        profile = MagicMock()
        profile.timezone = tz_name
        profile.service_day_cutover_hour = 0
        tenant.profile = profile

        qs = MagicMock()
        # The statement query is now filter(source, created_at range)
        # .filter(status__in=COMMISSIONABLE_STATUSES).order_by(...) — the second
        # .filter() keeps only commissionable statuses. Chain every step back to qs.
        qs.filter.return_value = qs
        qs.order_by.return_value = qs
        # Perf fix: the view now appends .only(...) after .order_by(...) — keep the
        # chain self-referential through it too, or the mocked qs stops being what
        # gets iterated.
        qs.only.return_value = qs
        qs.aggregate.return_value = {"order_count": 0, "total_revenue": None, "total_commission": None}
        qs.__iter__ = lambda s: iter([])

        def _filter(**kwargs):
            # Captures the FIRST .filter() (source + created_at range); the chained
            # status filter runs on qs and is not re-captured.
            capture.update(kwargs)
            return qs

        with patch("menu.views._is_tenant_owner", return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.Source.MARKETPLACE = "marketplace"
            mock_order.Status.CANCELLED = "cancelled"
            mock_order.objects.filter.side_effect = _filter
            req = self.factory.get(f"/api/owner/commission-statement/?year={year}&month={month}")
            req.user = MagicMock(is_authenticated=True)
            req.tenant = tenant
            resp = self.view(req)
        return resp

    def test_buckets_by_tenant_local_month_not_utc(self):
        """A non-UTC tenant's statement filters on an aware [month_start, next) range
        in the tenant tz — NOT created_at__year/__month (UTC). The June window for an
        Asia/Dubai (UTC+4) tenant therefore starts at 2026-06-01 00:00 +04:00, which
        is 2026-05-31 20:00 UTC — so a 23:30-on-May-31 *Dubai-local* order (already
        June 1 in UTC) is correctly EXCLUDED from June and a 23:30-on-June-30 Dubai
        order (July in UTC) is correctly INCLUDED."""
        capture = {}
        resp = self._run(year=2026, month=6, tz_name="Asia/Dubai", capture=capture)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

        # Must NOT use the buggy UTC calendar-field filter.
        self.assertNotIn("created_at__year", capture)
        self.assertNotIn("created_at__month", capture)

        # Must use an aware tenant-local half-open range.
        self.assertIn("created_at__gte", capture)
        self.assertIn("created_at__lt", capture)
        start = capture["created_at__gte"]
        end = capture["created_at__lt"]
        self.assertIsNotNone(start.tzinfo)
        # Start is June 1 00:00 in the tenant's local wall clock…
        self.assertEqual((start.year, start.month, start.day, start.hour), (2026, 6, 1, 0))
        self.assertEqual((end.year, end.month, end.day, end.hour), (2026, 7, 1, 0))
        # …which is offset from UTC (UTC+4 → 4h ahead).
        self.assertEqual(start.utcoffset().total_seconds(), 4 * 3600)
        # The half-open UTC instant for June-start is 2026-05-31 20:00Z.
        self.assertEqual(start.astimezone(_tz.utc), datetime(2026, 5, 31, 20, 0, tzinfo=_tz.utc))

    def test_out_of_range_year_is_400_not_500(self):
        """Live-hardening: an unbounded large year (99999) passes int() but would overflow
        _dt(year, ...) below → ValueError → 500. It must be a clean 400."""
        resp = self._run(year=99999, month=6, tz_name="UTC", capture={})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_december_rolls_to_next_year(self):
        """December's upper bound is Jan 1 of the next year (no month-13)."""
        capture = {}
        resp = self._run(year=2026, month=12, tz_name="UTC", capture=capture)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        start = capture["created_at__gte"]
        end = capture["created_at__lt"]
        self.assertEqual((start.year, start.month), (2026, 12))
        self.assertEqual((end.year, end.month), (2027, 1))

    def test_statement_rows_surface_commission_rate_applied(self):
        """Per-order rows expose the snapshotted commission_rate_applied for audit."""
        tenant = MagicMock()
        tenant.id = 1
        profile = MagicMock()
        profile.timezone = "UTC"
        profile.service_day_cutover_hour = 0
        tenant.profile = profile

        order = SimpleNamespace(
            order_number="ORD-1",
            created_at=datetime(2026, 6, 15, 12, 0, tzinfo=_tz.utc),
            customer_name="Diner",
            total=Decimal("20.00"),
            delivery_fee=Decimal("0"),
            commission_amount=Decimal("3.00"),
            commission_rate_applied=Decimal("0.15"),
            currency="MAD",
            status="completed",
        )
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.order_by.return_value = qs
        # Perf fix: the view now appends .only(...) after .order_by(...) — keep the
        # chain self-referential through it too, or the mocked qs stops being what
        # gets iterated.
        qs.only.return_value = qs
        qs.aggregate.return_value = {
            "order_count": 1,
            "total_revenue": Decimal("20.00"),
            "total_commission": Decimal("3.00"),
        }
        qs.__iter__ = lambda s: iter([order])

        with patch("menu.views._is_tenant_owner", return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.Source.MARKETPLACE = "marketplace"
            mock_order.Status.CANCELLED = "cancelled"
            mock_order.objects.filter.return_value = qs
            req = self.factory.get("/api/owner/commission-statement/?year=2026&month=6")
            req.user = MagicMock(is_authenticated=True)
            req.tenant = tenant
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"][0]["commission_rate_applied"], 0.15)

    def test_tip_excluded_from_net_payout(self):
        """R7-25: marketplace order total 120 (food 100 + tip 20), fee 10,
        commission 10 → net_payout 80 (120 - 10 - 10 - 20); tips shown as their
        own line. (The pack sketch said 90 / not-110 — off by 10 both ways:
        the old formula gives 100, not 110.)"""
        tenant = MagicMock()
        tenant.id = 1
        profile = MagicMock()
        profile.timezone = "UTC"
        profile.service_day_cutover_hour = 0
        tenant.profile = profile

        order = SimpleNamespace(
            order_number="ORD-1",
            created_at=datetime(2026, 6, 15, 12, 0, tzinfo=_tz.utc),
            customer_name="Diner",
            total=Decimal("120.00"),
            delivery_fee=Decimal("10.00"),
            commission_amount=Decimal("10.00"),
            commission_rate_applied=Decimal("0.10"),
            tip_amount=Decimal("20.00"),
            currency="MAD",
            status="completed",
        )
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.order_by.return_value = qs
        qs.only.return_value = qs
        qs.aggregate.return_value = {
            "order_count": 1,
            "total_revenue": Decimal("120.00"),
            "total_commission": Decimal("10.00"),
        }
        qs.__iter__ = lambda s: iter([order])

        with patch("menu.views._is_tenant_owner", return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.Source.MARKETPLACE = "marketplace"
            mock_order.Status.CANCELLED = "cancelled"
            mock_order.objects.filter.return_value = qs
            req = self.factory.get("/api/owner/commission-statement/?year=2026&month=6")
            req.user = MagicMock(is_authenticated=True)
            req.tenant = tenant
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"][0]["tip_amount"], 20.0)
        self.assertEqual(resp.data["orders"][0]["net_payout"], 80.0)
        self.assertEqual(resp.data["summary"]["net_payout"], 80.0)
        self.assertEqual(resp.data["summary"]["total_tips"], 20.0)
        self.assertEqual(resp.data["per_currency"][0]["net_payout"], 80.0)
        self.assertEqual(resp.data["per_currency"][0]["total_tips"], 20.0)


# ── PDF statement commission LABEL reflects the actual rate (not a literal 10%) ─

class CommissionStatementPdfLabelTests(SimpleTestCase):
    """The PDF summary's commission line must state the ACTUAL rate, derived from
    the per-order commission_rate_applied snapshots — never a hardcoded 10%. For a
    non-default-rate tenant a literal "10%" next to a 15%-derived total would
    misstate an official money document the owner uses for payout reconciliation."""

    def setUp(self):
        self.factory = APIRequestFactory()

    def _order(self, *, number, total, commission, rate):
        return SimpleNamespace(
            order_number=number,
            created_at=datetime(2026, 6, 15, 12, 0, tzinfo=_tz.utc),
            customer_name="Diner",
            total=Decimal(total),
            delivery_fee=Decimal("0"),
            commission_amount=Decimal(commission),
            commission_rate_applied=Decimal(rate),
            currency="MAD",
            status="completed",
        )

    def _pdf_text(self, orders):
        """Drive the PDF branch and return the extracted text of the rendered PDF."""
        tenant = MagicMock()
        tenant.id = 1
        profile = MagicMock()
        profile.timezone = "UTC"
        profile.service_day_cutover_hour = 0
        tenant.profile = profile

        total_rev = sum((o.total for o in orders), Decimal("0"))
        total_com = sum((o.commission_amount for o in orders), Decimal("0"))
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.order_by.return_value = qs
        # Perf fix: the view now appends .only(...) after .order_by(...) — keep the
        # chain self-referential through it too, or the mocked qs stops being what
        # gets iterated.
        qs.only.return_value = qs
        qs.aggregate.return_value = {
            "order_count": len(orders),
            "total_revenue": total_rev,
            "total_commission": total_com,
        }
        qs.__iter__ = lambda s: iter(orders)

        with patch("menu.views._is_tenant_owner", return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.Source.MARKETPLACE = "marketplace"
            mock_order.Status.CANCELLED = "cancelled"
            mock_order.objects.filter.return_value = qs
            req = self.factory.get(
                "/api/owner/commission-statement/?year=2026&month=6&format=pdf"
            )
            req.user = MagicMock(is_authenticated=True)
            req.tenant = tenant
            # Drive .get() directly (not via as_view dispatch): DRF's ?format=
            # URL_FORMAT_OVERRIDE negotiation would reject the unknown "pdf" format
            # before the view body runs. The view reads request.query_params["format"]
            # itself, so disable DRF's format_kwarg and invoke the handler.
            view = OwnerCommissionStatementView()
            view.format_kwarg = None
            drf_req = view.initialize_request(req)
            resp = view.get(drf_req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        from pypdf import PdfReader
        reader = PdfReader(BytesIO(b"".join(resp.streaming_content)
                                   if hasattr(resp, "streaming_content")
                                   else resp.content))
        return "".join(page.extract_text() for page in reader.pages)

    def test_non_default_rate_label_shows_actual_rate(self):
        """A 15%-rate tenant's PDF says 'Platform commission (15%)', not '(10%)'."""
        text = self._pdf_text([self._order(number="ORD-1", total="20.00",
                                           commission="3.00", rate="0.15")])
        self.assertIn("Platform commission (15%)", text)
        self.assertNotIn("(10%)", text)

    def test_default_rate_label_still_shows_10pct(self):
        """The default 10%-rate tenant keeps the familiar 'Platform commission (10%)'."""
        text = self._pdf_text([self._order(number="ORD-1", total="20.00",
                                           commission="2.00", rate="0.10")])
        self.assertIn("Platform commission (10%)", text)

    def test_mixed_rates_drop_the_percentage_literal(self):
        """When the month mixes rates (e.g. a mid-month rate change), no single
        percentage is shown — just 'Platform commission:' — since one number can't
        summarise multiple rates. The total stays correct (sum of actuals)."""
        text = self._pdf_text([
            self._order(number="ORD-1", total="20.00", commission="2.00", rate="0.10"),
            self._order(number="ORD-2", total="20.00", commission="3.00", rate="0.15"),
        ])
        self.assertIn("Platform commission:", text)
        self.assertNotIn("(10%)", text)
        self.assertNotIn("(15%)", text)


# ── NOT owner-editable + admin-editable ───────────────────────────────────────

class MarketplaceCommissionNotOwnerEditableTests(SimpleTestCase):
    def test_field_absent_from_owner_serializer(self):
        """The platform take-rate must NOT be on the owner ProfileSerializer at all —
        an owner cannot read or write its own commission."""
        self.assertNotIn("marketplace_commission_pct", ProfileSerializer.Meta.fields)

    def test_owner_cannot_write_marketplace_commission(self):
        """Even if an owner posts the field, it never lands in validated_data."""
        s = ProfileSerializer(data={"marketplace_commission_pct": "0.01"}, partial=True)
        s.is_valid()
        self.assertNotIn("marketplace_commission_pct", s.validated_data)


def _passthrough_cm():
    cm = Mock()
    cm.__enter__ = Mock(return_value=None)
    cm.__exit__ = Mock(return_value=False)
    return cm


def _admin():
    return Mock(is_authenticated=True, is_superuser=False, is_staff=False, is_platform_admin=True, pk=1, id=1)


def _admin_tenant():
    return SimpleNamespace(id=1, pk=1, slug="demo", name="Demo", schema_name="demo")


def _admin_profile(**kw):
    p = SimpleNamespace(
        delivery_enabled=True,
        platform_delivery_enabled=False,
        delivery_fee=Decimal("0.00"),
        delivery_base_fee=Decimal("0.00"),
        delivery_per_km=Decimal("0.00"),
        delivery_free_over=Decimal("0.00"),
        delivery_minimum_order=Decimal("0.00"),
        delivery_radius_km=None,
        delivery_zone_description="",
        delivery_commission_pct=Decimal("0.00"),
        marketplace_commission_pct=Decimal("0.10"),
        save=Mock(),
    )
    for k, v in kw.items():
        setattr(p, k, v)
    return p


class AdminCanSetMarketplaceCommissionTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminTenantDeliveryView.as_view()
        # A successful PATCH writes an AdminAuditLog row — keep it off the DB.
        log_patcher = patch("sales.views.log_admin_action")
        log_patcher.start()
        self.addCleanup(log_patcher.stop)

    @patch("tenancy.models.Profile")
    @patch("sales.views.schema_context", lambda *a, **k: _passthrough_cm())
    @patch("sales.views.get_object_or_404")
    def test_admin_patch_sets_marketplace_commission(self, mock_g404, mock_profile):
        mock_g404.return_value = _admin_tenant()
        prof = _admin_profile()
        mock_profile.objects.filter.return_value.first.return_value = prof
        req = self.factory.patch(
            "/api/admin-tenants/1/delivery/", {"marketplace_commission_pct": "0.15"}, format="json"
        )
        force_authenticate(req, user=_admin())
        resp = self.view(req, tenant_id=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(prof.marketplace_commission_pct, Decimal("0.15"))
        self.assertEqual(resp.data["delivery"]["marketplace_commission_pct"], "0.15")

    @patch("tenancy.models.Profile")
    @patch("sales.views.schema_context", lambda *a, **k: _passthrough_cm())
    @patch("sales.views.get_object_or_404")
    def test_admin_patch_rejects_rate_over_one(self, mock_g404, mock_profile):
        mock_g404.return_value = _admin_tenant()
        mock_profile.objects.filter.return_value.first.return_value = _admin_profile()
        req = self.factory.patch(
            "/api/admin-tenants/1/delivery/", {"marketplace_commission_pct": "1.5"}, format="json"
        )
        force_authenticate(req, user=_admin())
        resp = self.view(req, tenant_id=1)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


# ── R7-25: statement drift check ─────────────────────────────────────────────

class CommissionStatementDriftTests(SimpleTestCase):
    def _lines(self):
        stmt = SimpleNamespace(id=1, year=2026, month=6, revision=1)
        line1 = SimpleNamespace(statement=stmt, statement_id=1, order_id=1,
                            order_number="ORD-1", status="completed",
                            total=Decimal("100.00"),
                            commission_amount=Decimal("10.00"))
        line2 = SimpleNamespace(statement=stmt, statement_id=1, order_id=2,
                            order_number="ORD-2", status="completed",
                            total=Decimal("100.00"),
                            commission_amount=Decimal("10.00"))
        return [line1, line2]

    def _run(self, cancelled_ids, live_rows=None, lines=None):
        from menu.commission_statement import find_statement_drift
        from menu.models import Order
        lines = self._lines() if lines is None else lines
        with patch("menu.commission_statement.CommissionStatementLine") as MockLine, \
                patch("menu.views.Order") as MockOrder:
            MockLine.objects.filter.return_value.select_related.return_value.order_by.return_value.__iter__.return_value = iter(lines)
            MockOrder.objects.filter.return_value.values_list.return_value = cancelled_ids
            # R9-06: the amount comparison reads live rows via .values(); the
            # live-status comparison reads the real enum values (a bare
            # MagicMock's str() would never equal a real status string).
            MockOrder.objects.filter.return_value.values.return_value = live_rows or []
            MockOrder.Status.CANCELLED = Order.Status.CANCELLED
            MockOrder.Status.COMPLETED = Order.Status.COMPLETED
            return find_statement_drift()

    def test_cancelled_billed_order_is_listed(self):
        """Issue a statement, cancel one billed order → the drift check lists it."""
        drifted = self._run([1])
        self.assertEqual(len(drifted), 1)
        self.assertEqual(drifted[0]["order_number"], "ORD-1")
        self.assertEqual(drifted[0]["statement_id"], 1)
        self.assertEqual(drifted[0]["year"], 2026)
        self.assertEqual(drifted[0]["month"], 6)
        self.assertEqual(drifted[0]["revision"], 1)
        self.assertEqual(drifted[0]["frozen_status"], "completed")
        self.assertEqual(drifted[0]["current_status"], "cancelled")

    def test_no_drift_when_nothing_cancelled(self):
        self.assertEqual(self._run([]), [])

    def test_void_reducing_live_commission_is_listed(self):
        """R9-06: post-issue void drops the live commission 10 -> 5 — the
        frozen line is flagged with frozen vs live figures."""
        live = [
            {"id": 1, "status": "completed", "total": Decimal("50.00"),
             "commission_amount": Decimal("5.00")},
            {"id": 2, "status": "completed", "total": Decimal("100.00"),
             "commission_amount": Decimal("10.00")},
        ]
        drifted = self._run([], live_rows=live)
        self.assertEqual(len(drifted), 1)
        row = drifted[0]
        self.assertEqual(row["order_number"], "ORD-1")
        self.assertEqual(row["reason"], "commission_changed")
        self.assertEqual(row["frozen_commission_amount"], "10.00")
        self.assertEqual(row["current_commission_amount"], "5.00")
        self.assertEqual(row["frozen_total"], "100.00")
        self.assertEqual(row["current_total"], "50.00")

    def test_append_raising_live_commission_is_listed(self):
        """R9-06: post-issue append raises the live commission 10 -> 15 —
        the statement under-bills, and the drift run flags it."""
        live = [
            {"id": 1, "status": "completed", "total": Decimal("150.00"),
             "commission_amount": Decimal("15.00")},
            {"id": 2, "status": "completed", "total": Decimal("100.00"),
             "commission_amount": Decimal("10.00")},
        ]
        drifted = self._run([], live_rows=live)
        self.assertEqual(len(drifted), 1)
        row = drifted[0]
        self.assertEqual(row["order_number"], "ORD-1")
        self.assertEqual(row["reason"], "commission_changed")
        self.assertEqual(row["frozen_commission_amount"], "10.00")
        self.assertEqual(row["current_commission_amount"], "15.00")
        self.assertEqual(row["frozen_total"], "100.00")
        self.assertEqual(row["current_total"], "150.00")

    def test_total_only_change_on_completed_order_is_listed(self):
        """R9-06: with a zero commission rate the commission cannot move, but
        a post-issue append still moves the total — the total comparison
        flags it (reason total_changed)."""
        stmt = SimpleNamespace(id=1, year=2026, month=6, revision=1)
        lines = [SimpleNamespace(statement=stmt, statement_id=1, order_id=1,
                                 order_number="ORD-1", status="completed",
                                 total=Decimal("100.00"),
                                 commission_amount=Decimal("0.00"))]
        live = [{"id": 1, "status": "completed", "total": Decimal("150.00"),
                 "commission_amount": Decimal("0.00")}]
        drifted = self._run([], live_rows=live, lines=lines)
        self.assertEqual(len(drifted), 1)
        row = drifted[0]
        self.assertEqual(row["reason"], "total_changed")
        self.assertEqual(row["frozen_total"], "100.00")
        self.assertEqual(row["current_total"], "150.00")
        self.assertEqual(row["frozen_commission_amount"], "0.00")
        self.assertEqual(row["current_commission_amount"], "0.00")

    def test_no_drift_when_amounts_unchanged(self):
        """R9-06: live figures equal to the frozen line -> no drift."""
        live = [
            {"id": 1, "status": "completed", "total": Decimal("100.00"),
             "commission_amount": Decimal("10.00")},
            {"id": 2, "status": "completed", "total": Decimal("100.00"),
             "commission_amount": Decimal("10.00")},
        ]
        self.assertEqual(self._run([], live_rows=live), [])


class CheckCommissionStatementDriftCommandTests(SimpleTestCase):
    def _run_command(self, drifted):
        from io import StringIO
        from django.core.management import call_command
        stdout = StringIO()
        tenant = SimpleNamespace(schema_name="acme", slug="bistro")
        with patch("menu.management.commands.check_commission_statement_drift.Tenant") as MockTenant, \
                patch("menu.management.commands.check_commission_statement_drift.schema_context") as mock_schema, \
                patch("menu.management.commands.check_commission_statement_drift.find_statement_drift") as mock_drift:
            MockTenant.objects.filter.return_value.exclude.return_value.select_related.return_value = [tenant]
            mock_schema.return_value.__enter__ = MagicMock(return_value=None)
            mock_schema.return_value.__exit__ = MagicMock(return_value=False)
            mock_drift.return_value = drifted
            call_command("check_commission_statement_drift", stdout=stdout)
        return stdout.getvalue()

    def test_drift_listed(self):
        out = self._run_command([{
            "year": 2026, "month": 6, "revision": 1, "order_number": "ORD-9",
            "frozen_status": "completed",
        }])
        self.assertIn("ORD-9", out)
        self.assertIn("DRIFT", out)

    def test_no_drift_is_clean(self):
        out = self._run_command([])
        self.assertIn("No commission-statement drift found.", out)

    def test_amount_drift_lists_frozen_vs_live_figures(self):
        """R9-06: an amount-drift row renders frozen -> live figures and is
        never described as cancelled."""
        out = self._run_command([{
            "year": 2026, "month": 6, "revision": 1, "order_number": "ORD-9",
            "frozen_status": "completed", "reason": "commission_changed",
            "frozen_commission_amount": "10.00",
            "current_commission_amount": "5.00",
            "frozen_total": "100.00", "current_total": "50.00",
        }])
        self.assertIn("ORD-9", out)
        self.assertIn("10.00", out)
        self.assertIn("5.00", out)
        self.assertIn("DRIFT", out)
        self.assertNotIn("now cancelled", out)
