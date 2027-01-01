"""Kepoli next147 Track A: billing/signup/settings-import.

Residual lead verified on base (next146 A): the billing
envelope stored text cleans on read, but the stored plan
code still served through external_plan_code, which
strip/lower-coerces it -- a respelled (" Starter ",
"STARTER"), control/bidi, inner-space or overlong plan
code served as a sound plan identity in serialize_invoice
plan_code and billing_state pending_plan_code, and a
non-text code crashed .strip(). Plain slug write shape
only now (Plan.code SlugField, <=50); garbage reads
unconfigured ("" / None), the canonical/external mapping,
alias codes and the unknown plain plan_code pin kept.
Wallet OFF.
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


def _state(sub=None, invoice=None):
    from sales.billing import billing_state

    tenant = SimpleNamespace(
        id=3, slug="cafe-atlas", name="Cafe Atlas")
    sub = sub or SimpleNamespace(
        status="active", trial_ends_at=None,
        end_date=None, pending_plan_id=None,
        pending_plan_effective_date=None)
    invoice = invoice or _invoice(tenant=tenant)
    return billing_state(
        tenant, sub=sub, invoices=[invoice],
        current=invoice, today=date(2026, 12, 1))


def _sub_pending(code):
    return SimpleNamespace(
        status="active", trial_ends_at=None,
        end_date=None, pending_plan_id=9,
        pending_plan=SimpleNamespace(code=code),
        pending_plan_effective_date=date(2027, 1, 1))


class Next147AStoredPlanCodeTests(SimpleTestCase):
    def test_garbage_invoice_plan_code_reads_blank(self):
        from sales.billing import serialize_invoice

        for code in (" Starter ", "STARTER", "star ter",
                     "starter\u202e", "x" * 51, 123,
                     "starter!", "-starter"):
            with self.subTest(code=repr(code)[:32]):
                invoice = _invoice(
                    plan=SimpleNamespace(code=code))
                self.assertEqual(
                    serialize_invoice(invoice)["plan_code"],
                    "")

    def test_garbage_pending_plan_code_reads_none(self):
        for code in (" Growth ", "GROWTH", "gro wth",
                     "growth\x07", "x" * 51, 123):
            with self.subTest(code=repr(code)[:32]):
                state = _state(sub=_sub_pending(code))
                self.assertIsNone(
                    state["pending_plan_code"])

    def test_sound_plan_codes_and_pins_kept(self):
        from sales.billing import serialize_invoice

        # Canonical/external mapping + alias codes kept.
        for code, served in (("starter", "basic"),
                             ("menu_whatsapp", "basic"),
                             ("basic", "basic"),
                             ("growth", "growth"),
                             ("online_ordering", "growth"),
                             ("pro", "pro"),
                             ("full_pos", "pro"),
                             # Unknown plain plan_code pin.
                             ("gold_2", "gold_2"),
                             ("gold-2", "gold-2"),
                             # Empty plan_code pin.
                             ("", "")):
            with self.subTest(code=code):
                invoice = _invoice(
                    plan=SimpleNamespace(code=code))
                self.assertEqual(
                    serialize_invoice(invoice)["plan_code"],
                    served)
        state = _state(sub=_sub_pending("starter"))
        self.assertEqual(state["pending_plan_code"],
                         "basic")
        state = _state(sub=_sub_pending("gold_2"))
        self.assertEqual(state["pending_plan_code"],
                         "gold_2")
        # No pending plan still reads None.
        self.assertIsNone(_state()["pending_plan_code"])
