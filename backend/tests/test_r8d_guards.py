"""R8-07: unit tests for accounts.delivery_service.is_job_picked_up_locked.

The locked re-check is the cancel paths' fix for the unlocked, fail-open
guard read: it takes select_for_update() on the DeliveryJob row (caller must
hold transaction.atomic()) and fails CLOSED (True) on any read error, so a
lookup hiccup never silently authorises a refund.

Mock-based (SimpleTestCase — no DB). The mocked enum values are pinned to
the real strings, never left as MagicMocks.
"""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.delivery_service import is_job_picked_up_locked


def _mock_job_model(status="assigned", picked_up_at=None, exc=None):
    """Patch accounts.models.DeliveryJob so the locked query returns `job`.

    Returns (mock_dj, job). `exc` raises from select_for_update() instead.
    """
    p = patch("accounts.models.DeliveryJob")
    mock_dj = p.start()
    mock_dj.Status.PICKED_UP = "picked_up"
    if exc is not None:
        mock_dj.objects.select_for_update.side_effect = exc
    else:
        job = MagicMock()
        job.status = status
        job.picked_up_at = picked_up_at
        (mock_dj.objects.select_for_update.return_value
            .filter.return_value.first.return_value) = job
        mock_dj._job = job
    return p, mock_dj


class IsJobPickedUpLockedTests(SimpleTestCase):
    def test_picked_up_row_returns_true(self):
        """A locked row in PICKED_UP refuses the cancel."""
        p, _mock_dj = _mock_job_model(status="picked_up", picked_up_at=None)
        try:
            self.assertTrue(is_job_picked_up_locked(1, "ORD-1"))
        finally:
            p.stop()

    def test_stamp_only_row_returns_true(self):
        """A locked row with a real picked_up_at stamp (legacy status) also
        refuses — the stamp is the authority for rows whose status predates
        it (R7-32)."""
        _now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        p, _mock_dj = _mock_job_model(status="assigned", picked_up_at=_now)
        try:
            self.assertTrue(is_job_picked_up_locked(1, "ORD-1"))
        finally:
            p.stop()

    def test_pre_pickup_row_returns_false(self):
        """A locked row still pre-pickup (ASSIGNED, no stamp) allows the
        cancel to proceed."""
        p, _mock_dj = _mock_job_model(status="assigned", picked_up_at=None)
        try:
            self.assertFalse(is_job_picked_up_locked(1, "ORD-1"))
        finally:
            p.stop()

    def test_no_job_returns_false(self):
        """No job row at all: nothing to protect, the cancel may proceed."""
        p = patch("accounts.models.DeliveryJob")
        mock_dj = p.start()
        mock_dj.Status.PICKED_UP = "picked_up"
        (mock_dj.objects.select_for_update.return_value
            .filter.return_value.first.return_value) = None
        try:
            self.assertFalse(is_job_picked_up_locked(1, "ORD-1"))
        finally:
            p.stop()

    def test_read_error_fails_closed(self):
        """R8-07: a read error returns True (refuse the cancel) instead of
        False — a lookup hiccup must never silently authorise a refund."""
        p, _mock_dj = _mock_job_model(exc=Exception("db down"))
        try:
            with patch("accounts.delivery_service.logger") as mock_log:
                self.assertTrue(is_job_picked_up_locked(1, "ORD-1"))
            mock_log.exception.assert_called_once()
        finally:
            p.stop()
