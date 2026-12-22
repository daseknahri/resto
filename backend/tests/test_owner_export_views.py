"""
Tests for owner export/report views:
  - OwnerOrderExportView         GET /api/owner/orders/export/
  - OwnerCommissionStatementView GET /api/owner/commission-statement/
  - OwnerDataExportView          GET /api/owner/data-export/

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.views import OwnerOrderExportView, OwnerDeliveryTrackView, OwnerCommissionStatementView, OwnerDataExportView
from accounts.models import User


# ── Helpers ───────────────────────────────────────────────────────────────────

def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _outsider(tenant_id=99):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1, slug="myrestaurant"):
    return SimpleNamespace(id=tenant_id, slug=slug, schema_name="tenant1")


def _staff(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    return u


def _export_row(order_number, **over):
    """One CSV row the export writer can render (mirrors the R9-20 row)."""
    from datetime import datetime as _dt, timezone as _utc
    from decimal import Decimal as _D
    row = SimpleNamespace(
        order_number=order_number,
        created_at=_dt(2026, 11, 29, 0, 30, tzinfo=_utc.utc),
        status="completed",
        payment_status="paid",
        fulfillment_type="pickup",
        table_label="",
        customer_name="Alice",
        customer_phone="",
        customer_note="",
        owner_note="",
        delivery_address="",
        total=_D("10.00"),
        delivery_fee=_D("0"),
        tip_amount=_D("0"),
        loyalty_discount=_D("0"),
        promotion_discount=_D("0"),
        wallet_amount_paid=_D("10.00"),
        paid_at=_dt(2026, 11, 29, 1, 0, tzinfo=_utc.utc),
        commission_amount=_D("0"),
        currency="MAD",
    )
    row.items = MagicMock()
    row.items.all.return_value = [
        SimpleNamespace(qty=1, dish_name="Burger", options=[], is_voided=False)
    ]
    row.payments = MagicMock()
    row.payments.all.return_value = []
    for _k, _v in over.items():
        setattr(row, _k, _v)
    return row


# ── OwnerOrderExportView ──────────────────────────────────────────────────────

class OwnerOrderExportViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderExportView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        req = self.factory.get("/api/owner/orders/export/", params or {})
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_invalid_status_filter_returns_400(self):
        resp = self._get(params={"status": "invalid_status_xyz"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_from_date_returns_400(self):
        resp = self._get(params={"from": "not-a-date"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_to_date_returns_400(self):
        resp = self._get(params={"to": "13/99/2026"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_from_after_to_returns_400(self):
        resp = self._get(params={"from": "2026-12-01", "to": "2026-01-01"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_returns_csv_response(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.prefetch_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.count.return_value = 0
            qs.__getitem__ = lambda s, k: []
            mock_order.Status = MagicMock()
            mock_order.Status.__iter__ = lambda s: iter([])  # empty status set
            resp = self._get()

        # CSV response returns HttpResponse (not DRF Response), won't have .data
        # Check content type
        self.assertIn("csv", resp.get("Content-Type", "").lower())

    def test_returns_csv_with_header_row(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.prefetch_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.count.return_value = 0
            qs.__getitem__ = lambda s, k: []
            mock_order.Status = MagicMock()
            mock_order.Status.__iter__ = lambda s: iter([])
            resp = self._get()

        content = b"".join(resp.streaming_content) if hasattr(resp, "streaming_content") else resp.content
        self.assertIn(b"order_number", content)

    def test_content_disposition_set(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.prefetch_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.count.return_value = 0
            qs.__getitem__ = lambda s, k: []
            mock_order.Status = MagicMock()
            mock_order.Status.__iter__ = lambda s: iter([])
            resp = self._get()

        self.assertIn("attachment", resp.get("Content-Disposition", ""))

    def test_export_headers_not_truncated(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.prefetch_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.count.return_value = 42
            qs.__getitem__ = lambda s, k: []
            mock_order.Status = MagicMock()
            mock_order.Status.__iter__ = lambda s: iter([])
            resp = self._get()

        self.assertEqual(resp.get("X-Kepoli-Export-Total"), "42")
        self.assertEqual(resp.get("X-Kepoli-Export-Truncated"), "false")

    def test_export_headers_truncated(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.prefetch_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.count.return_value = 6000
            qs.__getitem__ = lambda s, k: []
            mock_order.Status = MagicMock()
            mock_order.Status.__iter__ = lambda s: iter([])
            resp = self._get()

        self.assertEqual(resp.get("X-Kepoli-Export-Total"), "6000")
        self.assertEqual(resp.get("X-Kepoli-Export-Truncated"), "true")

    def test_timestamps_render_in_tenant_local_time(self):
        """R9-20: the orders CSV renders created_at / paid_at in the TENANT tz.

        Order created 2026-11-29 00:30 UTC (= 01:30 Europe/Paris) and paid
        01:00 UTC (= 02:00 local) must show 01:30+01:00 / 02:00+01:00 — the
        on-screen report it exports is bucketed on the local day, so the CSV
        timestamps must agree with it."""
        from datetime import datetime as _dt, timezone as _utc
        from decimal import Decimal as _D

        item = SimpleNamespace(qty=1, dish_name="Burger", options=[], is_voided=False)
        row = SimpleNamespace(
            order_number="ORD-1",
            created_at=_dt(2026, 11, 29, 0, 30, tzinfo=_utc.utc),
            status="completed",
            payment_status="paid",
            fulfillment_type="pickup",
            table_label="",
            customer_name="Alice",
            customer_phone="",
            customer_note="",
            owner_note="",
            delivery_address="",
            total=_D("10.00"),
            delivery_fee=_D("0"),
            tip_amount=_D("0"),
            loyalty_discount=_D("0"),
            promotion_discount=_D("0"),
            wallet_amount_paid=_D("10.00"),
            paid_at=_dt(2026, 11, 29, 1, 0, tzinfo=_utc.utc),
            commission_amount=_D("0"),
            currency="MAD",
        )
        row.items = MagicMock()
        row.items.all.return_value = [item]
        row.payments = MagicMock()
        row.payments.all.return_value = []
        tenant = SimpleNamespace(
            id=1, slug="myrestaurant", schema_name="tenant1",
            profile=SimpleNamespace(timezone="Europe/Paris"),
        )
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.prefetch_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.count.return_value = 1
            qs.__getitem__ = lambda s, k: [row]
            mock_order.Status = MagicMock()
            mock_order.Status.__iter__ = lambda s: iter([])
            resp = self._get(tenant=tenant)

        content = b"".join(resp.streaming_content) if hasattr(resp, "streaming_content") else resp.content
        self.assertIn(b"2026-11-29T01:30:00+01:00", content, "created_at must be tenant-local")
        self.assertIn(b"2026-11-29T02:00:00+01:00", content, "paid_at must be tenant-local")
        self.assertNotIn(b"00:30:00+00:00", content)
        self.assertNotIn(b"01:00:00+00:00", content)

    # ── R12-P01: export is scoped like the order list ─────────────────────
    # Mock-level proof: the branch Q and the section Q are applied to the
    # queryset (asserted on the filter call args), the total/count and the
    # iterated rows come from the SCOPED queryset, and the base queryset's
    # count is never consulted.

    def _scoped_run(self, user, *, base_rows, scoped_rows, scoped_total,
                    staff_branches={2}, is_owner=False):
        """Run the export with a chained mock queryset.

        base_qs.filter(branch Q) -> scoped_qs; scoped_qs.filter(section Q)
        -> scoped_qs. Returns (resp, content, base_qs, scoped_qs, mock_order).
        """
        with patch("menu.views.Order") as mock_order, \
                patch("menu.views._is_tenant_owner", return_value=is_owner), \
                patch("menu.views._staff_branch_ids", return_value=staff_branches), \
                patch("menu.waiter_views._section_slugs_for",
                      return_value=(["sec-a"], ["sec-a", "sec-b"])):
            base_qs = MagicMock()
            scoped_qs = MagicMock()
            mock_order.objects.prefetch_related.return_value.order_by.return_value = base_qs
            base_qs.filter.return_value = scoped_qs
            scoped_qs.filter.return_value = scoped_qs
            base_qs.count.return_value = len(base_rows)
            base_qs.__getitem__ = lambda s, k: base_rows
            scoped_qs.count.return_value = scoped_total
            scoped_qs.__getitem__ = lambda s, k: scoped_rows
            mock_order.Status = MagicMock()
            mock_order.Status.__iter__ = lambda s: iter([])
            resp = self._get(user=user)
            content = b"".join(resp.streaming_content) if hasattr(resp, "streaming_content") else resp.content
            return resp, content, base_qs, scoped_qs, mock_order

    def test_export_sectioned_staff_excludes_cross_section_rows(self):
        """R12-P01: sectioned staff (section A, branch 2) — the export applies
        the list view's branch predicate AND the section Q, the total comes
        from the scoped set, and the CSV holds only scoped rows."""
        from django.db.models import Q as _Q
        scoped_rows = [
            _export_row("ORD-A", fulfillment_type="table", table_label="A1"),
            _export_row("ORD-P", fulfillment_type="pickup"),
        ]
        resp, content, base_qs, scoped_qs, mock_order = self._scoped_run(
            _staff(), base_rows=scoped_rows + [
                _export_row("ORD-B", fulfillment_type="table", table_label="B1"),
                _export_row("ORD-X", fulfillment_type="delivery"),
            ],
            scoped_rows=scoped_rows, scoped_total=2,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Branch predicate applied to the base queryset (staff branch 2 only).
        base_qs.filter.assert_called_once()
        _branch_q = base_qs.filter.call_args[0][0]
        self.assertEqual(_branch_q, _Q(branch_id__in={2}) | _Q(branch_id__isnull=True))
        # Section predicate applied to the scoped queryset.
        scoped_qs.filter.assert_called_once()
        _section_q = scoped_qs.filter.call_args[0][0]
        self.assertEqual(_section_q,
                         ~_Q(fulfillment_type=mock_order.FulfillmentType.TABLE)
                         | _Q(table_slug__in=["sec-a"])
                         | ~_Q(table_slug__in=["sec-a", "sec-b"]))
        # Total + rows come from the scoped set, never the base set.
        self.assertEqual(resp.get("X-Kepoli-Export-Total"), "2")
        base_qs.count.assert_not_called()
        self.assertIn(b"ORD-A", content)
        self.assertIn(b"ORD-P", content)
        self.assertNotIn(b"ORD-B", content)
        self.assertNotIn(b"ORD-X", content)

    def test_export_owner_full_export_unchanged(self):
        """R12-P01 regression: the owner export is unscoped — no branch/section
        filter, same rows, same columns, same total."""
        rows = [
            _export_row("ORD-A", fulfillment_type="table", table_label="A1"),
            _export_row("ORD-B", fulfillment_type="table", table_label="B1"),
            _export_row("ORD-P", fulfillment_type="pickup"),
            _export_row("ORD-X", fulfillment_type="delivery"),
        ]
        resp, content, base_qs, scoped_qs, mock_order = self._scoped_run(
            _owner(), base_rows=rows, scoped_rows=rows, scoped_total=4,
            staff_branches=None, is_owner=True,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        base_qs.filter.assert_not_called()
        self.assertEqual(resp.get("X-Kepoli-Export-Total"), "4")
        for _n in (b"ORD-A", b"ORD-B", b"ORD-P", b"ORD-X"):
            self.assertIn(_n, content)

    def test_export_same_section_rows_present_for_staff(self):
        """R12-P01 regression: same-section rows still reach the sectioned
        staff caller (the scoping is a filter, not a block)."""
        scoped_rows = [_export_row("ORD-A", fulfillment_type="table", table_label="A1")]
        resp, content, base_qs, scoped_qs, mock_order = self._scoped_run(
            _staff(), base_rows=scoped_rows, scoped_rows=scoped_rows, scoped_total=1,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn(b"ORD-A", content)
        self.assertEqual(resp.get("X-Kepoli-Export-Total"), "1")

    def test_export_cap_still_5000(self):
        """R12-P01 regression: with >5,000 SCOPED rows the response still
        truncates at 5,000 with X-Kepoli-Export-Truncated: true — the cap is
        applied to the scoped set, not weakened."""
        seen = {}
        with patch("menu.views.Order") as mock_order, \
                patch("menu.views._is_tenant_owner", return_value=False), \
                patch("menu.views._staff_branch_ids", return_value={2}), \
                patch("menu.waiter_views._section_slugs_for",
                      return_value=(["sec-a"], ["sec-a", "sec-b"])):
            base_qs = MagicMock()
            scoped_qs = MagicMock()
            mock_order.objects.prefetch_related.return_value.order_by.return_value = base_qs
            base_qs.filter.return_value = scoped_qs
            scoped_qs.filter.return_value = scoped_qs
            scoped_qs.count.return_value = 6000

            def _get_slice(s, k):
                seen["slice"] = k
                return []
            scoped_qs.__getitem__ = _get_slice
            mock_order.Status = MagicMock()
            mock_order.Status.__iter__ = lambda s: iter([])
            resp = self._get(user=_staff())
        self.assertEqual(resp.get("X-Kepoli-Export-Total"), "6000")
        self.assertEqual(resp.get("X-Kepoli-Export-Truncated"), "true")
        self.assertEqual(seen["slice"], slice(None, 5000, None))


# ── OwnerCommissionStatementView ──────────────────────────────────────────────

class OwnerCommissionStatementViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerCommissionStatementView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        req = self.factory.get("/api/owner/commission-statement/", params or {})
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_invalid_year_returns_400(self):
        resp = self._get(params={"year": "not-a-year", "month": "1"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_month_returns_400(self):
        resp = self._get(params={"year": "2026", "month": "13"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_month_zero_returns_400(self):
        resp = self._get(params={"year": "2026", "month": "0"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_returns_json_structure(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.filter.return_value.order_by.return_value = qs
            qs.aggregate.return_value = {
                "order_count": 5,
                "total_revenue": "500.00",
                "total_commission": "50.00",
            }
            qs.__iter__ = lambda s: iter([])
            mock_order.Source = MagicMock()
            mock_order.Source.MARKETPLACE = "marketplace"
            resp = self._get(params={"year": "2026", "month": "5"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for field in ("year", "month", "month_name", "summary", "orders"):
            self.assertIn(field, resp.data, f"Missing field: {field}")
        for field in ("order_count", "total_revenue", "total_commission", "net_payout",
                    "total_commission_captured"):
            self.assertIn(field, resp.data["summary"], f"Missing summary field: {field}")

    def test_defaults_to_current_month(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.filter.return_value.order_by.return_value = qs
            qs.aggregate.return_value = {
                "order_count": 0,
                "total_revenue": None,
                "total_commission": None,
            }
            qs.__iter__ = lambda s: iter([])
            mock_order.Source = MagicMock()
            mock_order.Source.MARKETPLACE = "marketplace"
            resp = self._get()  # no year/month params

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("year", resp.data)
        self.assertIn("month", resp.data)

    def test_net_payout_is_revenue_minus_commission(self):
        """net_payout = total_revenue - total_commission. A5-followup: totals are now
        derived from the actual (commissionable-status) order rows, not a DB aggregate,
        so we feed real rows whose revenue/commission sum to 1000/100 → net_payout 900."""
        from datetime import datetime, timezone as _utc
        from decimal import Decimal as _D
        from types import SimpleNamespace

        rows = [
            SimpleNamespace(
                order_number=f"ORD-{i}",
                created_at=datetime(2026, 6, 10, 12, 0, tzinfo=_utc.utc),
                customer_name="Diner",
                total=_D("100.00"),
                delivery_fee=_D("0.00"),
                commission_amount=_D("10.00"),
                commission_rate_applied=_D("0.10"),
                commission_captured=_D("10.00"),
                currency="MAD",
                status="completed",
            )
            for i in range(10)
        ]
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            # Query is now filter(...).filter(status__in=...).order_by(...).only(...);
            # chain filters + order_by + only back to the same qs that iterates the fed rows.
            qs.filter.return_value = qs
            qs.order_by.return_value = qs
            qs.only.return_value = qs
            mock_order.objects.filter.return_value = qs
            qs.__iter__ = lambda s: iter(rows)
            mock_order.Source = MagicMock()
            mock_order.Source.MARKETPLACE = "marketplace"
            resp = self._get(params={"year": "2026", "month": "6"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertAlmostEqual(resp.data["summary"]["total_revenue"], 1000.0)
        self.assertAlmostEqual(resp.data["summary"]["total_commission"], 100.0)
        self.assertAlmostEqual(resp.data["summary"]["net_payout"], 900.0)
        # Money rail: every row fully captured, so the captured total equals
        # the recorded total and each row reads "captured".
        self.assertAlmostEqual(resp.data["summary"]["total_commission_captured"], 100.0)
        self.assertEqual(resp.data["orders"][0]["commission_captured"], 10.0)
        self.assertEqual(resp.data["orders"][0]["capture_status"], "captured")


# ── OwnerDataExportView ───────────────────────────────────────────────────────

class OwnerDataExportViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDataExportView.as_view()

    def _get(self, user=None, tenant=None):
        req = self.factory.get("/api/owner/data-export/")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_returns_json_download(self):
        """Returns a JSON file attachment response."""
        with patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.get.side_effect = Exception("no profile")
            with patch("menu.views.SuperCategory") as mock_sc:
                mock_sc.objects.values.return_value = []
                with patch("menu.views.Category") as mock_cat:
                    mock_cat.objects.select_related.return_value.values.return_value = []
                    with patch("menu.views.Dish") as mock_dish:
                        mock_dish.objects.select_related.return_value.values.return_value = []
                        with patch("menu.views.OptionGroup") as mock_og:
                            mock_og.objects.prefetch_related.return_value.values.return_value = []
                            with patch("menu.views.Order") as mock_order:
                                mock_order.objects.prefetch_related.return_value.order_by.return_value = []
                                with patch("menu.views.Rating") as mock_rating:
                                    mock_rating.objects.values.return_value = []
                                    with patch("menu.views.TableLink") as mock_tl:
                                        mock_tl.objects.values.return_value = []
                                        with patch("menu.models.ClosureDate") as mock_cd:
                                            mock_cd.objects.order_by.return_value = []
                                            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        content_type = resp.get("Content-Type", "")
        self.assertIn("json", content_type)
        self.assertIn("attachment", resp.get("Content-Disposition", ""))
# ── OwnerDeliveryTrackView ──────────────────────────────────────────────────

class OwnerDeliveryTrackViewTests(SimpleTestCase):
    """R12-P05a: delivery-track carries the branch-first + section gate of the
    single-order detail (R11-14) — staff see only their own branch/section."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDeliveryTrackView.as_view()

    def _get_track(self, *, order, user, is_owner=False, staff_branches={1}):
        """Run the track view with the gate helpers patched.

        Returns (resp, job_mock, serializer_mock). The DeliveryJob lookup and
        the serializer only run when the gate passes (200 cases).
        """
        from contextlib import ExitStack
        with ExitStack() as stack:
            mock_order = stack.enter_context(patch("menu.views.Order"))
            mock_order.FulfillmentType.TABLE = "table"
            mock_order.objects.filter.return_value.first.return_value = order
            stack.enter_context(patch("menu.views._is_tenant_owner", return_value=is_owner))
            stack.enter_context(patch("menu.views._staff_branch_ids", return_value=staff_branches))
            stack.enter_context(patch("menu.waiter_views._section_slugs_for",
                                      return_value=(["sec-a"], ["sec-a", "sec-b"])))
            job = MagicMock()
            mock_dj = stack.enter_context(patch("accounts.models.DeliveryJob"))
            mock_dj.objects.select_related.return_value.filter.return_value.first.return_value = job
            ser = stack.enter_context(patch("accounts.views._serialize_delivery_job",
                                            return_value={"order_number": "ORD-1", "driver": "D"}))
            req = self.factory.get("/api/owner/orders/10/delivery-track/")
            req.user = user
            req.tenant = _tenant()
            resp = self.view(req, order_id=10)
            return resp, job, ser

    def _track_order(self, *, branch_id=1, fulfillment_type="table", table_slug="sec-b"):
        order = MagicMock()
        order.order_number = "ORD-1"
        order.branch_id = branch_id
        order.fulfillment_type = fulfillment_type
        order.table_slug = table_slug
        return order

    def test_delivery_track_other_section_403(self):
        """Sectioned staff (section A) tracking another section's table order
        → 403 section_denied."""
        order = self._track_order(branch_id=1, table_slug="sec-b")
        resp, _, _ = self._get_track(order=order, user=_staff())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "section_denied")

    def test_delivery_track_cross_branch_403(self):
        """Staff at branch 1 tracking an order at branch 2 → 403 cross_branch
        (branch check fires first, even for the staff member's own section)."""
        order = self._track_order(branch_id=2, table_slug="sec-a")
        resp, _, _ = self._get_track(order=order, user=_staff())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "cross_branch")

    def test_delivery_track_owner_unchanged(self):
        """Regression: the owner sees the same payload as before (same keys,
        include_driver_position=True)."""
        order = self._track_order(branch_id=2, table_slug="sec-b")
        resp, job, ser = self._get_track(order=order, user=_owner(),
                                         is_owner=True, staff_branches=None)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data, {"order_number": "ORD-1", "driver": "D"})
        ser.assert_called_once_with(
            job, include_driver_position=True, ratings_viewer="restaurant")

    def test_delivery_track_own_section_200(self):
        """Regression: same-section staff still get 200."""
        order = self._track_order(branch_id=1, table_slug="sec-a")
        resp, job, ser = self._get_track(order=order, user=_staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data, {"order_number": "ORD-1", "driver": "D"})
        ser.assert_called_once_with(
            job, include_driver_position=True, ratings_viewer="restaurant")
