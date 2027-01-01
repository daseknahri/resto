"""Kepoli next146 Track A: billing/signup/settings-import.

Residual lead verified on base (next145 A): serialize_invoice
stored text cleans on read, but the billing_state envelope
around it still served stored text verbatim -- a respelled
top-level/arrears currency (arrears currencies upper-coerced,
a non-text currency crashed .upper()), a garbage
subscription_status, a control/bidi/overlong tenant slug in
the cash/bank payment reference, and a garbage tenant
name/slug/currency inside the WhatsApp reminder message.
Plain write shape only now; garbage reads unconfigured
(currency MAD, status None, blank reference/message lanes),
sound shapes and the trailing-slug pin kept. Wallet OFF.
"""
from datetime import date
from types import SimpleNamespace

from django.test import SimpleTestCase


def _invoice(**over):
    invoice = SimpleNamespace(
        id=7, tenant_id=3,
        tenant=SimpleNamespace(slug="cafe-atlas",
                               name="Cafe Atlas"),
        plan=SimpleNamespace(code="starter"),
        amount="99.00", currency="MAD",
        period_start=date(2026, 12, 1),
        period_end=date(2027, 1, 1),
        due_date=date(2026, 12, 1),
        status="due", payment_method="cash",
        paid_at=None, recorded_by=None,
        recorded_by_id=None, payment_note="",
        created_at=None)
    for key, value in over.items():
        setattr(invoice, key, value)
    return invoice


def _state(tenant=None, sub=None, invoice=None):
    from sales.billing import billing_state

    tenant = tenant or SimpleNamespace(
        id=3, slug="cafe-atlas", name="Cafe Atlas")
    sub = sub or SimpleNamespace(
        status="active", trial_ends_at=None,
        end_date=None, pending_plan_id=None,
        pending_plan_effective_date=None)
    invoice = invoice or _invoice(tenant=tenant)
    return billing_state(
        tenant, sub=sub, invoices=[invoice],
        current=invoice, today=date(2026, 12, 1))


class Next146ABillingEnvelopeTextTests(SimpleTestCase):
    def test_garbage_currency_reads_mad(self):
        for currency in ("mad!", "eur", "EURO", 123, None,
                         "MAD\u202e"):
            with self.subTest(currency=repr(currency)):
                state = _state(
                    invoice=_invoice(currency=currency))
                self.assertEqual(state["currency"], "MAD")
                self.assertEqual(
                    state["arrears"]["currency"], "MAD")
                self.assertEqual(
                    state["arrears"]["currencies"], ["MAD"])
                self.assertFalse(
                    state["arrears"]["mixed_currency"])
                self.assertIn(
                    "99.00 MAD",
                    state["whatsapp_reminder"]["message"])

    def test_garbage_subscription_status_reads_none(self):
        for status in ("ACTIVE", "active\u202e", "x" * 21,
                       123, "", " active"):
            with self.subTest(status=repr(status)):
                sub = SimpleNamespace(
                    status=status, trial_ends_at=None,
                    end_date=None, pending_plan_id=None,
                    pending_plan_effective_date=None)
                self.assertIsNone(
                    _state(sub=sub)["subscription_status"])

    def test_garbage_slug_reference_blank(self):
        for slug in ("evil\u202eslug", "x" * 51,
                     " padded slug ", 123):
            with self.subTest(slug=repr(slug)[:32]):
                tenant = SimpleNamespace(
                    id=3, slug=slug, name="Cafe Atlas")
                state = _state(tenant=tenant)
                self.assertEqual(
                    state["cash_instructions"]["reference"],
                    "-2026-12-01")
                self.assertEqual(
                    state["bank_instructions"]["reference"],
                    "-2026-12-01")
                self.assertNotIn(
                    str(slug),
                    state["whatsapp_reminder"]["message"])

    def test_garbage_tenant_name_message_blank(self):
        tenant = SimpleNamespace(
            id=3, slug="cafe-atlas", name="Cafe\x07" + "x" * 300)
        message = _state(tenant=tenant)[
            "whatsapp_reminder"]["message"]
        self.assertNotIn("\x07", message)
        self.assertNotIn("x" * 300, message)

    def test_sound_envelope_kept(self):
        state = _state(invoice=_invoice(currency="EUR"))
        self.assertEqual(state["currency"], "EUR")
        self.assertEqual(state["arrears"]["currency"], "EUR")
        self.assertEqual(
            state["arrears"]["currencies"], ["EUR"])
        self.assertEqual(state["subscription_status"],
                         "active")
        self.assertEqual(
            state["cash_instructions"]["reference"],
            "cafe-atlas-2026-12-01")
        self.assertIn(
            "Cafe Atlas (cafe-atlas)",
            state["whatsapp_reminder"]["message"])
        self.assertIn(
            "99.00 EUR",
            state["whatsapp_reminder"]["message"])
        # Unknown plain status word + trailing-slug pin kept.
        sub = SimpleNamespace(
            status="legacy", trial_ends_at=None,
            end_date=None, pending_plan_id=None,
            pending_plan_effective_date=None)
        tenant = SimpleNamespace(
            id=3, slug="cafe-", name="Cafe")
        state = _state(tenant=tenant, sub=sub)
        self.assertEqual(state["subscription_status"],
                         "legacy")
        self.assertEqual(
            state["cash_instructions"]["reference"],
            "cafe--2026-12-01")
