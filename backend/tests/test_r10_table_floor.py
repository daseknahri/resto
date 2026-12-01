"""W10-G (R10-04 + U6, no-PG): table occupy/release helpers and the
TableLinkSerializer status field.

R10-04: TableLink.Status.OCCUPIED is the stored source of truth for the
floor — set at Confirm (see _mark_table_occupied's docstring for the
transition evidence), released back to OPEN on cancel when no live order
remains. These are unit tests over the helpers with mocked managers (no
real DB); the end-to-end state machine (PATCH confirm -> OCCUPIED ->
complete -> DIRTY, bulk confirm, cancel release) is proven in
test_r10_table_floor_pg.py against real Postgres.

U6: the owner Tables page renders table.status — the serializer must expose
it, and it must be read-only (the sanctioned mutation path is
StaffTableStatusView, whose live-order guard the generic tables endpoint
must not bypass).

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from menu.models import Order, TableLink
from menu.serializers import TableLinkSerializer
from menu.views import _mark_table_occupied, _release_table_for_cancelled_order


def _table_order(table_slug="t1"):
    return SimpleNamespace(
        fulfillment_type=Order.FulfillmentType.TABLE,
        table_slug=table_slug,
        pk=42,
    )


class MarkTableOccupiedTests(SimpleTestCase):
    def test_table_order_sets_occupied(self):
        order = _table_order()
        with patch("menu.views.TableLink") as mock_tl:
            mock_tl.Status = TableLink.Status
            mock_tl.objects.filter.return_value.exclude.return_value.update.return_value = 1
            self.assertTrue(_mark_table_occupied(order))
            mock_tl.objects.filter.assert_called_once_with(slug="t1")
            mock_tl.objects.filter.return_value.exclude.assert_called_once_with(
                status=TableLink.Status.OCCUPIED
            )
            mock_tl.objects.filter.return_value.exclude.return_value.update.assert_called_once_with(
                status=TableLink.Status.OCCUPIED
            )

    def test_already_occupied_is_a_noop(self):
        """update() touching 0 rows (already OCCUPIED) reports False."""
        order = _table_order()
        with patch("menu.views.TableLink") as mock_tl:
            mock_tl.Status = TableLink.Status
            mock_tl.objects.filter.return_value.exclude.return_value.update.return_value = 0
            self.assertFalse(_mark_table_occupied(order))

    def test_non_table_order_is_a_noop(self):
        order = SimpleNamespace(
            fulfillment_type=Order.FulfillmentType.PICKUP, table_slug="t1", pk=42
        )
        with patch("menu.views.TableLink") as mock_tl:
            self.assertFalse(_mark_table_occupied(order))
            mock_tl.objects.filter.assert_not_called()

    def test_order_without_a_table_slug_is_a_noop(self):
        order = _table_order(table_slug="")
        with patch("menu.views.TableLink") as mock_tl:
            self.assertFalse(_mark_table_occupied(order))
            mock_tl.objects.filter.assert_not_called()

    def test_db_error_is_swallowed_not_raised(self):
        """Best-effort: a failed occupy must never break the status change."""
        order = _table_order()
        with patch("menu.views.TableLink") as mock_tl:
            mock_tl.Status = TableLink.Status
            mock_tl.objects.filter.side_effect = RuntimeError("db down")
            self.assertFalse(_mark_table_occupied(order))


class ReleaseTableForCancelledOrderTests(SimpleTestCase):
    def test_cancelled_last_live_order_releases_to_open(self):
        order = _table_order()
        with patch("menu.views.TableLink") as mock_tl, patch("menu.views.Order") as mock_order:
            mock_tl.Status = TableLink.Status
            # Patching menu.views.Order replaces the real FulfillmentType enum
            # with a MagicMock — restore it, or the helper's TABLE check
            # early-returns and the test passes for the wrong reason.
            mock_order.FulfillmentType = Order.FulfillmentType
            mock_order.objects.filter.return_value.exclude.return_value.exists.return_value = False
            mock_tl.objects.filter.return_value.update.return_value = 1
            self.assertTrue(_release_table_for_cancelled_order(order))
            mock_tl.objects.filter.assert_called_once_with(
                slug="t1", status=TableLink.Status.OCCUPIED
            )
            mock_tl.objects.filter.return_value.update.assert_called_once_with(
                status=TableLink.Status.OPEN
            )

    def test_other_live_order_keeps_the_table_occupied(self):
        order = _table_order()
        with patch("menu.views.TableLink") as mock_tl, patch("menu.views.Order") as mock_order:
            mock_tl.Status = TableLink.Status
            mock_order.FulfillmentType = Order.FulfillmentType
            mock_order.objects.filter.return_value.exclude.return_value.exists.return_value = True
            self.assertFalse(_release_table_for_cancelled_order(order))
            mock_tl.objects.filter.assert_not_called()

    def test_non_table_order_is_a_noop(self):
        order = SimpleNamespace(
            fulfillment_type=Order.FulfillmentType.DELIVERY, table_slug="t1", pk=42
        )
        with patch("menu.views.TableLink") as mock_tl, patch("menu.views.Order") as mock_order:
            mock_order.FulfillmentType = Order.FulfillmentType
            self.assertFalse(_release_table_for_cancelled_order(order))
            mock_tl.objects.filter.assert_not_called()
            mock_order.objects.filter.assert_not_called()

    def test_db_error_is_swallowed_not_raised(self):
        order = _table_order()
        with patch("menu.views.TableLink") as mock_tl, patch("menu.views.Order") as mock_order:
            mock_tl.Status = TableLink.Status
            mock_order.FulfillmentType = Order.FulfillmentType
            mock_order.objects.filter.side_effect = RuntimeError("db down")
            self.assertFalse(_release_table_for_cancelled_order(order))


class TableLinkSerializerStatusTests(SimpleTestCase):
    def test_status_is_exposed_for_every_value(self):
        for value in ("open", "occupied", "dirty", "reserved"):
            table = TableLink(label="T1", slug="t1", status=value)
            self.assertEqual(TableLinkSerializer(table).data["status"], value)

    def test_status_defaults_to_open(self):
        table = TableLink(label="T1", slug="t1")
        self.assertEqual(TableLinkSerializer(table).data["status"], "open")

    def test_status_is_read_only(self):
        """The generic tables endpoint must not write status — the guarded
        StaffTableStatusView owns that mutation (R9-10 live-order guard)."""
        self.assertIn("status", TableLinkSerializer.Meta.fields)
        self.assertTrue(TableLinkSerializer().fields["status"].read_only)

    # NOTE: the "client-supplied status is ignored on input" case lives in
    # test_r10_table_floor_pg.py — the slug UniqueValidator needs a real DB
    # (forbidden in SimpleTestCase), so it cannot run here.
