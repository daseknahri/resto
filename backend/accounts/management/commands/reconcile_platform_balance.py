"""Assert the platform-balance money invariant and alert on drift.

Money rail (7 Dec 2026). The platform balance is a RECEIVABLE / settlement
record: commission captures add to it, reversals subtract, payouts (settlement
out) subtract. It keeps a denormalized ``PlatformBalance.balance`` alongside
the append-only ``PlatformBalanceTransaction`` journal, whose every row
snapshots the resulting balance in ``balance_after`` — the same invariant
``reconcile_wallet_balances`` asserts for customer wallets and tenant floats.

Checks (each prints one line per problem, counts in the summary; ``payments``
logger on any problem):
  1. BALANCE — ``PlatformBalance.balance`` == latest journal row's
     ``balance_after``. OK / DRIFT (fixable: balance := head) / ORPHAN
     (non-zero balance, no journal rows — never auto-fix) / CHAIN
     (``--deep`` only: a row whose signed ``balance_after`` step != its
     amount — never auto-fix).
  2. PER-ORDER — for every marketplace order with ``commission_captured != 0``
     or a capture journal row: ``Order.commission_captured`` == (CAPTURE −
     REVERSAL journal sum for the order, MAD rows only). Mismatch → DRIFT
     (fixable only by setting the counter to the journal sum — the journal
     is truth).
  3. MISSING-CAPTURE — marketplace orders in a commissionable status
     (``COMMISSIONABLE_STATUSES``) older than 1 hour with
     ``commission_amount > 0`` and ``commission_captured == 0`` and no
     capture journal row. The command does NOT capture — it reports; the
     fix is ``--capture-missing`` (explicit opt-in). The 1-hour grace
     covers the best-effort lag between confirm and capture.
  4. NON-MAD — journal rows whose currency != MAD, listed separately (never
     mixed into the MAD balance by construction).
  5. MISSING-REVERSAL (extension beyond the spec — a best-effort reversal
     miss is otherwise invisible: PER-ORDER still agrees because both the
     counter and the journal still carry the capture): CANCELLED marketplace
     orders with ``commission_captured != 0``. Report-only by default; the
     fix is ``--fix-missing-reversal`` (explicit opt-in).
  6. OVER-CAPTURED (security H-3 — the fail-the-void detector): for every
     marketplace order, journal sum (CAPTURE − REVERSAL, MAD rows) vs
     recorded ``commission_amount``. A failed void/comp adjustment leaves
     captured > recorded with counter == journal sum, so checks 1–5 all
     pass; this check catches it. Report-only — no auto-fix flag: an
     over-capture means the adjust path misbehaved, and a blind
     auto-reversal would mask the bug. Human triage via ``--order``.
  7. ``--order <order_number>`` inspect mode — prints the order (status,
     recorded, captured), every journal row for it, and the verdict. The
     human audit path for a single disputed order.
  8. SETTLED (settlement spec §6.1): per tenant, journal SETTLEMENT net
     (SETTLEMENT − settlement-REVERSAL) vs wallet COMMISSION_DEBIT net
     (COMMISSION_DEBIT − COMMISSION_REVERSAL). The settle/reverse services
     write both legs in one atomic unit, so a mismatch means one leg landed
     without the other. Report-only — only the settle/reverse services may
     move these legs, never ``--fix``.
  9. CASH-BACKED (settlement spec §6.1; audit M-4): every cash-backed TOPUP
     (``reference LIKE 'cash:%'``) must have exactly one PartnerCashReceipt
     pointing at it (via ``receipt.wallet_transaction_id``), and every
     receipt exactly one wallet transaction (same amount, same idempotency
     key). Orphans in either direction are listed, never auto-fixed.
  10. UNSETTLED-AGED (settlement spec §6.1): tenants whose unsettled
     accrued commission includes amounts older than 7 days — the "who owes
     us" list. Visibility only, no auto-action. The aged figure is a FIFO
     approximation (unsettled minus the net commission accrued in the last
     7 days), because settlements are tenant-level, not per-order.
  12. DELIVERY-COMMISSION (daily-readiness): per DeliveryJob, counter vs
     delivery-commission journal net (DRIFT, --fix sets counter := journal),
     MISSING-DELIVERY-CAPTURE (commissionable order older than grace,
     journal net < snapshot; --capture-missing repairs), MISSING-DELIVERY-
     REVERSAL (cancelled/returned-refunded job or cancelled order with
     journal net > 0; --fix-missing-reversal repairs), OVER-CAPTURED
     delivery (journal net > snapshot, report-only).
  11. NEGATIVE-BALANCE (cancel-after-settle detector, settlement record
     §3): a platform balance below zero. A cancel that reverses commission
     already collected by a settlement drives the balance negative — the
     journal then says the platform owes the tenant. Report-only, never
     auto-fixed; the service-level fix (reverse the settlement leg first)
     is a follow-up — see the R13-G3 record.

   Tenant rows without a Postgres schema (failed onboarding, deprovisioned
   tenant) are SKIPPED by the order checks (2, 3, 4, 6) and ``--order`` —
   entering such a schema would crash the run on the first ``menu_order``
   query (``menu`` is a tenant app, so there is no public fallback table)
   — and the skip is printed once per run as SKIPPED-TENANT-NO-SCHEMA.
   The public-table checks (8, 9, 10) still see every tenant: a schemaless
   tenant can still hold public journal rows and must still be reported.

    python manage.py reconcile_platform_balance [--limit 0] [--fix] [--deep] [--order <order_number>] [--dry-run] [--capture-missing] [--fix-missing-reversal]

Default mode is **read-only detect + alert** (safe on Beat); ``--fix`` repairs
only the unambiguous DRIFT case under a row lock; never auto-fixes ORPHAN or
CHAIN. ``--capture-missing`` is explicit opt-in, NOT default: it calls the
idempotent capture per missing order (safe to re-run) and logs each capture
to ``payments``. It never runs on Beat by default.
"""
import logging
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django_tenants.utils import schema_context

from menu.commission import COMMISSIONABLE_STATUSES

payments_logger = logging.getLogger("payments")

_CENT = Decimal("0.01")
_MISSING_GRACE = timedelta(hours=1)
_UNSETTLED_AGED_DAYS = 7


def _money(value) -> Decimal:
    """Coerce to a 2dp Decimal; treat anything unparseable/None as 0 (never raises).

    Heavy54 B fresh: bare Decimal(str(...)).quantize coerced
    respelled stored text (Arabic-Indic/fullwidth, underscore,
    exponent, ".5"/"10." shorthand) and rounded sub-cent text,
    masking the drift this command exists to detect; True read
    as 1.00. Plain cent-exact decimal text only for strings --
    respelled/sub-cent/non-finite/bool reads 0.00 (drift flags);
    stored Decimal/int/float/None unchanged.
    """
    if isinstance(value, bool) or (value is not None and not isinstance(
            value, (int, float, str, Decimal))):
        return Decimal("0.00")
    if isinstance(value, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
            return Decimal("0.00")
        try:
            amount = Decimal(value.strip())
            if amount != amount.quantize(_CENT):
                return Decimal("0.00")
        except Exception:
            return Decimal("0.00")
        return amount.quantize(_CENT)
    try:
        amount = Decimal(str(value if value is not None else 0))
        return amount.quantize(_CENT) if amount.is_finite() else Decimal("0.00")
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0.00")


class Command(BaseCommand):
    help = "Assert the platform balance matches its journal; alert on drift (money rail)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit", type=int, default=0,
            help="Max orders to scan per per-order check (0 = all). "
                 "If >0 and there are more orders, the run warns rather than silently truncating.",
        )
        parser.add_argument(
            "--fix", action="store_true",
            help="Repair the unambiguous DRIFT case (balance := ledger head; "
                 "per-order counter := journal sum) under a row lock. "
                 "Never touches ORPHAN or CHAIN. Off by default.",
        )
        parser.add_argument(
            "--deep", action="store_true",
            help="Also run the ledger chain-consistency check (signed balance_after "
                 "step == amount). More expensive; catches an internally inconsistent ledger.",
        )
        parser.add_argument(
            "--order", type=str, default="",
            help="Inspect mode: print one order (status, recorded, captured), every "
                 "journal row for it, and the verdict. Skips the other checks.",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="With --fix, report what would be repaired without writing.",
        )
        parser.add_argument(
            "--capture-missing", action="store_true",
            help="Repair MISSING-CAPTURE orders by calling the idempotent capture per "
                 "order. Explicit opt-in; never runs by default.",
        )
        parser.add_argument(
            "--fix-missing-reversal", action="store_true",
            help="Repair MISSING-REVERSAL orders by calling the idempotent reversal "
                 "per order (same 'cancel' key the cancel-time reversal uses, so a "
                 "retry is safe). Explicit opt-in; never runs by default.",
        )

    # ── entry point ─────────────────────────────────────────────────────────────
    def handle(self, *args, **options):
        self.limit = options["limit"]
        self.do_fix = options["fix"]
        self.deep = options["deep"]
        self.dry_run = options["dry_run"]
        self.capture_missing = options["capture_missing"]
        self.fix_missing_reversal = options["fix_missing_reversal"]

        order_number = (options["order"] or "").strip()
        if order_number:
            self._inspect_order(order_number)
            return

        balance = self._check_balance()
        per_order = self._check_per_order()
        missing = self._check_missing_capture()
        missing_reversal = self._check_missing_reversal()
        over_captured = self._check_over_captured()
        non_mad = self._check_non_mad()
        settled = self._check_settled()
        cash_backed = self._check_cash_backed()
        unsettled_aged = self._check_unsettled_aged()
        delivery = self._check_delivery_commission()

        summary = (
            f"reconcile_platform_balance: "
            f"balance[ok={balance['ok']} drift={balance['drift']} orphan={balance['orphan']} "
            f"chain={balance['chain']} fixed={balance['fixed']} negative={balance['negative']}] "
            f"per_order[scanned={per_order['scanned']} ok={per_order['ok']} drift={per_order['drift']} "
            f"fixed={per_order['fixed']}] "
            f"missing_capture={missing['count']} captured_missing={missing['captured']} "
            f"missing_reversal={missing_reversal['count']} fixed_missing_reversal={missing_reversal['fixed']} "
            f"over_captured={over_captured['count']} non_mad={non_mad['count']} "
            f"settled_drift={settled['count']} "
            f"cash_backed[receipt_orphans={cash_backed['receipt_orphans']} "
            f"wallet_orphans={cash_backed['wallet_orphans']} mismatch={cash_backed['mismatch']}] "
            f"unsettled_aged={unsettled_aged['count']} "
            f"delivery[scanned={delivery['scanned']} ok={delivery['ok']} "
            f"drift={delivery['drift']} fixed={delivery['fixed']} "
            f"missing_capture={delivery['missing_capture']} "
            f"captured_missing={delivery['captured_missing']} "
            f"missing_reversal={delivery['missing_reversal']} "
            f"fixed_missing_reversal={delivery['fixed_missing_reversal']} "
            f"over_captured={delivery['over_captured']}]"
        )
        total_bad = (
            balance["drift"] + balance["orphan"] + balance["chain"] + balance["negative"]
            + per_order["drift"] + missing["count"] + missing_reversal["count"]
            + over_captured["count"] + non_mad["count"]
            + settled["count"]
            + cash_backed["receipt_orphans"] + cash_backed["wallet_orphans"] + cash_backed["mismatch"]
            + unsettled_aged["count"]
            + delivery["drift"] + delivery["missing_capture"]
            + delivery["missing_reversal"] + delivery["over_captured"]
        )
        if total_bad:
            payments_logger.warning(
                "platform balance reconciliation found problems "
                "(balance: drift=%s orphan=%s chain=%s negative=%s; per_order drift=%s; "
                "missing_capture=%s missing_reversal=%s over_captured=%s non_mad=%s; "
                "settled_drift=%s cash_backed receipt_orphans=%s wallet_orphans=%s mismatch=%s; "
                "unsettled_aged=%s; delivery drift=%s missing_capture=%s "
                "missing_reversal=%s over_captured=%s)",
                balance["drift"], balance["orphan"], balance["chain"], balance["negative"],
                per_order["drift"], missing["count"], missing_reversal["count"],
                over_captured["count"], non_mad["count"],
                settled["count"],
                cash_backed["receipt_orphans"], cash_backed["wallet_orphans"], cash_backed["mismatch"],
                unsettled_aged["count"],
                delivery["drift"], delivery["missing_capture"],
                delivery["missing_reversal"], delivery["over_captured"],
            )
        self.stdout.write(self.style.SUCCESS(summary) if total_bad == 0 else summary)

    # ── helpers ─────────────────────────────────────────────────────────────────
    def _journal_sums_by_order(self):
        """{(tenant_id, order_number): (captured, reversed)} over MAD rows only."""
        from accounts.models import PlatformBalanceTransaction as _PBT

        rows = (
            _PBT.objects.filter(currency="MAD")
            # Wave D-A: delivery-fee commission rows are a separate
            # receivable (job counter, not Order.commission_captured).
            .exclude(reference__startswith="delivery-commission:")
            .values("tenant_id", "order_number")
            .annotate(
                captured=Sum("amount", filter=Q(type=_PBT.Type.CAPTURE)),
                reversed_=Sum("amount", filter=Q(type=_PBT.Type.REVERSAL)),
            )
        )
        return {
            (r["tenant_id"], r["order_number"] or ""): (
                _money(r["captured"]), _money(r["reversed_"]),
            )
            for r in rows
        }

    def _capture_keys(self):
        """{(tenant_id, order_number)} with any CAPTURE journal row (any currency)."""
        from accounts.models import PlatformBalanceTransaction as _PBT

        return {
            (r["tenant_id"], r["order_number"] or "")
            for r in _PBT.objects.filter(type=_PBT.Type.CAPTURE).exclude(
                reference__startswith="delivery-commission:"
            ).values("tenant_id", "order_number")
        }

    def _tenants(self):
        from tenancy.models import Tenant

        return list(Tenant.objects.all().values("id", "schema_name"))

    def _tenants_with_schema(self):
        """Tenants whose Postgres schema exists — the ones the order checks
        (2, 3, 4, 6) and ``--order`` may enter. A tenant row without a schema
        (failed onboarding, deprovisioned tenant) has no tenant-app rows to
        check, and entering its schema would crash the whole run on the first
        ``menu_order`` query (``menu`` is a tenant app, so there is no public
        fallback table). The skip is printed once per run so it stays visible,
        never silent. Checks that read only public tables (8 SETTLED, 9
        CASH-BACKED, 10 UNSETTLED-AGED) keep iterating all tenants via
        ``_tenants()`` — a schemaless tenant can still hold public journal
        rows and must still be reported there."""
        if getattr(self, "_schema_tenants", None) is None:
            from django.db import connection

            with connection.cursor() as cur:
                cur.execute("SELECT schema_name FROM information_schema.schemata")
                existing = {r[0] for r in cur.fetchall()}
            tenants = self._tenants()
            for t in tenants:
                if t["schema_name"] not in existing:
                    self.stdout.write(
                        f"SKIPPED-TENANT-NO-SCHEMA tenant_id={t['id']} "
                        f"schema={t['schema_name']} (tenant row has no Postgres "
                        "schema — order checks skipped for this tenant)"
                    )
            self._schema_tenants = [
                t for t in tenants if t["schema_name"] in existing
            ]
        return self._schema_tenants

    # ── check 1: BALANCE ────────────────────────────────────────────────────────
    def _check_balance(self):
        from accounts.models import PlatformBalance, PlatformBalanceTransaction as _PBT

        counts = {"ok": 0, "drift": 0, "orphan": 0, "chain": 0, "fixed": 0, "negative": 0}
        head_row = (
            _PBT.objects.filter(balance_after__isnull=False)
            .order_by("-created_at", "-id")
            .values("balance_after")
            .first()
        )
        bal_row = PlatformBalance.objects.filter(pk=1).first()
        balance = _money(bal_row.balance) if bal_row is not None else Decimal("0.00")

        # R13-G3 check 11 (cancel-after-settle detector): a receivable below
        # zero is nonsense books — a cancel that reverses commission already
        # collected by a settlement drives the balance negative. Report-only;
        # never auto-fixed (the service-level fix is a follow-up).
        if balance < 0:
            counts["negative"] += 1
            self.stdout.write(
                f"NEGATIVE-BALANCE platform balance={balance} "
                "(receivable below zero — a cancel-after-settle over-reversal "
                "can do this; never auto-fixed)"
            )
            payments_logger.error(
                "platform balance is negative balance=%s", balance
            )

        if head_row is None:
            if balance == 0:
                counts["ok"] += 1
            else:
                counts["orphan"] += 1
                self.stdout.write(f"ORPHAN platform balance={balance} (no journal rows — never auto-fixed)")
            return counts

        head = _money(head_row["balance_after"])
        if balance == head:
            counts["ok"] += 1
        else:
            counts["drift"] += 1
            self.stdout.write(f"DRIFT platform balance={balance} head={head}")
            if self.do_fix:
                if self.dry_run:
                    self.stdout.write(f"DRY-RUN would fix platform balance {balance} -> {head}")
                else:
                    fixed = self._fix_balance(head)
                    if fixed is not None:
                        counts["fixed"] += 1
                        self.stdout.write(f"FIXED platform balance {fixed[0]} -> {fixed[1]}")
        if self.deep:
            breaks = self._chain_breaks()
            if breaks:
                counts["chain"] += len(breaks)
                for tx_id in breaks:
                    self.stdout.write(f"CHAIN platform journal tx id={tx_id} (balance_after step != amount — never auto-fixed)")

        return counts

    def _fix_balance(self, head):
        """Repair a drifted platform balance to the ledger head, under a row lock."""
        from accounts.models import PlatformBalanceTransaction as _PBT
        from accounts.wallet_service import _platform_balance_locked

        with transaction.atomic():
            bal = _platform_balance_locked()
            head_now = (
                _PBT.objects.filter(balance_after__isnull=False)
                .order_by("-created_at", "-id")
                .values_list("balance_after", flat=True)
                .first()
            )
            if head_now is None:
                return None  # became an orphan under the lock — do not touch
            if _money(bal.balance) == _money(head_now):
                return None  # a concurrent legit mutation already reconciled it
            old = _money(bal.balance)
            bal.balance = _money(head_now)
            bal.save(update_fields=["balance", "updated_at"])
            return old, _money(head_now)

    def _chain_breaks(self):
        """Tx ids where the signed balance_after step != the row's amount (MAD rows only).

        CAPTURE steps +amount; REVERSAL/PAYOUT step −amount; ADJUSTMENT can go
        either way, so only its magnitude is asserted. A null balance_after
        (legacy gap) resets the anchor, mirroring reconcile_wallet_balances.
        """
        from accounts.models import PlatformBalanceTransaction as _PBT

        rows = list(
            _PBT.objects.filter(currency="MAD")
            .order_by("created_at", "id")
            .values_list("id", "type", "amount", "balance_after")
        )
        breaks = []
        prev = Decimal("0.00")
        prev_known = True
        for tx_id, tx_type, amount, ba in rows:
            if ba is None:
                prev_known = False
                continue
            ba = _money(ba)
            amount = _money(amount)
            if tx_type == _PBT.Type.ADJUSTMENT:
                step_ok = abs(ba - prev) == amount
            elif tx_type == _PBT.Type.CAPTURE:
                step_ok = (ba - prev) == amount
            else:  # REVERSAL / PAYOUT step down
                step_ok = (prev - ba) == amount
            if prev_known and not step_ok:
                breaks.append(tx_id)
            prev = ba
            prev_known = True
        return breaks

    # ── check 2: PER-ORDER ──────────────────────────────────────────────────────
    def _check_per_order(self):
        from menu.models import Order

        counts = {"scanned": 0, "ok": 0, "drift": 0, "fixed": 0}
        sums = self._journal_sums_by_order()
        scanned_total = 0
        for tenant in self._tenants_with_schema():
            with schema_context(tenant["schema_name"]):
                qs = Order.objects.filter(
                    source=Order.Source.MARKETPLACE,
                ).exclude(commission_captured=0).values(
                    "id", "order_number", "status", "commission_amount", "commission_captured",
                )
                counter_orders = list(qs)
                scanned_total += len(counter_orders)
                for row in counter_orders:
                    counts["scanned"] += 1
                    self._check_one_order_counter(tenant, row, sums, counts)
                # Journal rows whose order carries a zero counter (or is gone):
                # the journal sum must still be 0, else the counter is wrong.
                # A journal sum for a deleted order is an orphan, not a drift.
                for (tid, num), (captured, reversed_) in sums.items():
                    if tid != tenant["id"]:
                        continue
                    if any(r["order_number"] == num for r in counter_orders):
                        continue
                    journal_sum = (captured - reversed_).quantize(_CENT)
                    if journal_sum == 0:
                        continue
                    counts["scanned"] += 1
                    if not Order.objects.filter(order_number=num).exists():
                        self.stdout.write(
                            f"ORPHAN-JOURNAL order={num} tenant_id={tid} journal_sum={journal_sum} (order row gone — report-only)"
                        )
                        continue
                    counts["drift"] += 1
                    self.stdout.write(
                        f"DRIFT order={num} tenant_id={tid} counter=0 journal_sum={journal_sum}"
                    )
                    if self.do_fix:
                        self._fix_order_counter(tenant, num, journal_sum, counts)
        if self.limit and scanned_total > self.limit:
            self.stdout.write(self.style.WARNING(
                f"[per_order] scanned {scanned_total} counter orders; --limit {self.limit} is a "
                f"soft cap for this run — raise it for a full assertion."
            ))
        return counts

    def _check_one_order_counter(self, tenant, row, sums, counts):
        key = (tenant["id"], row["order_number"] or "")
        captured, reversed_ = sums.get(key, (Decimal("0"), Decimal("0")))
        journal_sum = (captured - reversed_).quantize(_CENT)
        counter = _money(row["commission_captured"])
        if counter == journal_sum:
            counts["ok"] += 1
            return
        counts["drift"] += 1
        self.stdout.write(
            f"DRIFT order={row['order_number']} tenant_id={tenant['id']} "
            f"status={row['status']} counter={counter} journal_sum={journal_sum}"
        )
        if self.do_fix:
            self._fix_order_counter(tenant, row["order_number"], journal_sum, counts)

    def _fix_order_counter(self, tenant, order_number, journal_sum, counts):
        from menu.models import Order

        if self.dry_run:
            self.stdout.write(
                f"DRY-RUN would fix order={order_number} tenant_id={tenant['id']} counter -> {journal_sum}"
            )
            return
        with schema_context(tenant["schema_name"]):
            with transaction.atomic():
                locked = Order.objects.select_for_update().filter(order_number=order_number).first()
                if locked is None:
                    return
                sums = self._journal_sums_by_order()
                captured, reversed_ = sums.get(
                    (tenant["id"], order_number or ""), (Decimal("0"), Decimal("0"))
                )
                fresh_sum = (captured - reversed_).quantize(_CENT)
                if _money(locked.commission_captured) == fresh_sum:
                    return  # already reconciled under the lock
                old = _money(locked.commission_captured)
                Order.objects.filter(pk=locked.pk).update(commission_captured=fresh_sum)
                counts["fixed"] += 1
                self.stdout.write(
                    f"FIXED order={order_number} tenant_id={tenant['id']} counter {old} -> {fresh_sum}"
                )

    # ── check 3: MISSING-CAPTURE ────────────────────────────────────────────────
    def _check_missing_capture(self):
        from menu.models import Order

        counts = {"count": 0, "captured": 0}
        capture_keys = self._capture_keys()
        cutoff = timezone.now() - _MISSING_GRACE
        for tenant in self._tenants_with_schema():
            with schema_context(tenant["schema_name"]):
                qs = Order.objects.filter(
                    source=Order.Source.MARKETPLACE,
                    status__in=COMMISSIONABLE_STATUSES,
                    created_at__lt=cutoff,
                    commission_amount__gt=0,
                    commission_captured=0,
                ).order_by("created_at")
                if self.limit:
                    qs = qs[: self.limit]
                for order in qs:
                    if (tenant["id"], order.order_number or "") in capture_keys:
                        continue  # captured journal-only (e.g. non-MAD) — not missing
                    counts["count"] += 1
                    self.stdout.write(
                        f"MISSING-CAPTURE order={order.order_number} tenant_id={tenant['id']} "
                        f"status={order.status} commission_amount={order.commission_amount}"
                    )
                    if self.capture_missing:
                        self._capture_one(tenant, order, counts)
        return counts

    def _capture_one(self, tenant, order, counts):
        from accounts.wallet_service import capture_marketplace_commission

        with schema_context(tenant["schema_name"]):
            try:
                tx = capture_marketplace_commission(order, tenant_id=tenant["id"])
            except Exception as exc:
                payments_logger.warning(
                    "reconcile capture-missing failed order=%s tenant_id=%s: %s",
                    order.order_number, tenant["id"], exc.__class__.__name__,
                )
                return
            if tx is not None:
                counts["captured"] += 1
                payments_logger.warning(
                    "reconcile capture-missing captured order=%s tenant_id=%s",
                    order.order_number, tenant["id"],
                )
                self.stdout.write(
                    f"CAPTURED-MISSING order={order.order_number} tenant_id={tenant['id']} amount={tx.amount}"
                )

    # ── check 12: DELIVERY-COMMISSION ───────────────────────────────────────
    def _check_delivery_commission(self):
        from accounts.models import DeliveryJob as _DJob
        from accounts.models import PlatformBalanceTransaction as _PBT
        from menu.models import Order

        counts = {"scanned": 0, "ok": 0, "drift": 0, "fixed": 0,
                  "missing_capture": 0, "captured_missing": 0,
                  "missing_reversal": 0, "fixed_missing_reversal": 0,
                  "over_captured": 0}
        journal = {}
        for r in _PBT.objects.filter(
            currency="MAD",
            reference__startswith="delivery-commission:",
        ).values("reference").annotate(
            captured=Sum("amount", filter=Q(type=_PBT.Type.CAPTURE)),
            reversed_=Sum("amount", filter=Q(type=_PBT.Type.REVERSAL)),
        ):
            try:
                _jid = int(str(r["reference"]).split(":", 1)[1])
            except (ValueError, IndexError):
                continue
            journal[_jid] = (_money(r["captured"]) - _money(r["reversed_"])
                             ).quantize(_CENT)
        jobs = list(_DJob.objects.filter(
            Q(platform_commission__gt=0)
            | ~Q(delivery_commission_captured=0)
            | Q(pk__in=list(journal)),
        ).order_by("created_at"))
        if self.limit:
            jobs = jobs[: self.limit]
        # Order status per (tenant, number) for commissionable/cancelled.
        order_status = {}
        by_tenant = {}
        for job in jobs:
            by_tenant.setdefault(job.tenant_id, []).append(job.order_number)
        schema_by_id = {t["id"]: t["schema_name"]
                        for t in self._tenants_with_schema()}
        for tid, numbers in by_tenant.items():
            schema = schema_by_id.get(tid)
            if not schema:
                continue
            try:
                with schema_context(schema):
                    for num, st in Order.objects.filter(
                        order_number__in=numbers,
                    ).values_list("order_number", "status"):
                        order_status[(tid, num)] = st
            except Exception:
                payments_logger.warning(
                    "reconcile delivery order-status read failed tenant_id=%s",
                    tid)
        cutoff = timezone.now() - _MISSING_GRACE
        _terminal_resolutions = {
            _DJob.Resolution.RETURNED_REFUNDED,
            _DJob.Resolution.REFUNDED_CANCELLED,
            _DJob.Resolution.ADMIN_CANCELLED,
        }
        for job in jobs:
            counts["scanned"] += 1
            net = journal.get(job.id, Decimal("0.00"))
            counter = _money(job.delivery_commission_captured)
            snapshot = _money(job.platform_commission)
            ostatus = order_status.get((job.tenant_id, job.order_number))
            bad = False
            if counter != net:
                bad = True
                counts["drift"] += 1
                self.stdout.write(
                    f"DELIVERY-DRIFT job={job.id} order={job.order_number} "
                    f"tenant_id={job.tenant_id} counter={counter} "
                    f"journal_net={net}")
                if self.do_fix:
                    if self.dry_run:
                        self.stdout.write(
                            f"DRY-RUN would fix delivery counter job={job.id} "
                            f"{counter} -> {net}")
                    else:
                        _DJob.objects.filter(pk=job.pk).update(
                            delivery_commission_captured=net)
                        counts["fixed"] += 1
                        self.stdout.write(
                            f"FIXED delivery counter job={job.id} "
                            f"{counter} -> {net}")
            _should_reverse = (
                job.status == _DJob.Status.CANCELLED
                or job.resolution in _terminal_resolutions
                or ostatus == Order.Status.CANCELLED
            )
            if _should_reverse and net > 0:
                bad = True
                counts["missing_reversal"] += 1
                self.stdout.write(
                    f"MISSING-DELIVERY-REVERSAL job={job.id} "
                    f"order={job.order_number} tenant_id={job.tenant_id} "
                    f"status={job.status} resolution={job.resolution} "
                    f"journal_net={net}")
                if self.fix_missing_reversal and not self.dry_run:
                    try:
                        from accounts.wallet_service import (
                            reverse_delivery_commission)
                        reverse_delivery_commission(job, reason="reconcile")
                        counts["fixed_missing_reversal"] += 1
                        self.stdout.write(
                            f"FIXED-MISSING-DELIVERY-REVERSAL job={job.id} "
                            f"order={job.order_number}")
                    except Exception:
                        payments_logger.exception(
                            "reconcile delivery reversal failed job=%s", job.id)
            elif net > snapshot and snapshot >= 0 and net > 0:
                bad = True
                counts["over_captured"] += 1
                self.stdout.write(
                    f"DELIVERY-OVER-CAPTURED job={job.id} "
                    f"order={job.order_number} tenant_id={job.tenant_id} "
                    f"snapshot={snapshot} journal_net={net}")
            if (
                not _should_reverse
                and snapshot > 0 and net < snapshot
                and job.created_at is not None and job.created_at < cutoff
                and ostatus in COMMISSIONABLE_STATUSES
            ):
                bad = True
                counts["missing_capture"] += 1
                self.stdout.write(
                    f"MISSING-DELIVERY-CAPTURE job={job.id} "
                    f"order={job.order_number} tenant_id={job.tenant_id} "
                    f"snapshot={snapshot} journal_net={net}")
                if self.capture_missing and not self.dry_run:
                    try:
                        from accounts.wallet_service import (
                            capture_delivery_commission)
                        tx = capture_delivery_commission(job)
                        if tx is not None:
                            counts["captured_missing"] += 1
                            self.stdout.write(
                                f"CAPTURED-MISSING-DELIVERY job={job.id} "
                                f"order={job.order_number}")
                    except Exception:
                        payments_logger.exception(
                            "reconcile delivery capture failed job=%s", job.id)
            if not bad:
                counts["ok"] += 1
        return counts

    # ── check 4 (extension): MISSING-REVERSAL ───────────────────────────────────
    def _check_missing_reversal(self):
        from menu.models import Order

        counts = {"count": 0, "fixed": 0}
        for tenant in self._tenants_with_schema():
            with schema_context(tenant["schema_name"]):
                qs = Order.objects.filter(
                    source=Order.Source.MARKETPLACE,
                    status=Order.Status.CANCELLED,
                ).exclude(commission_captured=0).values("order_number", "commission_captured")
                if self.limit:
                    qs = qs[: self.limit]
                for row in qs:
                    counts["count"] += 1
                    self.stdout.write(
                        f"MISSING-REVERSAL order={row['order_number']} tenant_id={tenant['id']} "
                        f"commission_captured={row['commission_captured']} (cancelled but capture never reversed — report-only)"
                    )
                    if self.fix_missing_reversal:
                        if self.dry_run:
                            self.stdout.write(
                                f"DRY-RUN would reverse order={row['order_number']} tenant_id={tenant['id']} "
                                f"amount={row['commission_captured']}"
                            )
                        else:
                            self._fix_one_reversal(tenant, row, counts)
        return counts

    def _fix_one_reversal(self, tenant, row, counts):
        # H-4: retry the exact reversal the cancel-time path failed to make —
        # same 'cancel' idempotency key, so a retry is safe and a second run
        # finds nothing to fix. The amount is the recorded counter (clamped
        # by the service to captured − already_reversed).
        from accounts.wallet_service import reverse_marketplace_commission
        from menu.models import Order

        with schema_context(tenant["schema_name"]):
            order = Order.objects.filter(order_number=row["order_number"]).first()
            if order is None:
                return
            try:
                tx = reverse_marketplace_commission(
                    order, tenant_id=tenant["id"], amount=row["commission_captured"],
                    reason="reconcile missing-reversal", reference_suffix="cancel",
                )
            except Exception as exc:
                payments_logger.warning(
                    "reconcile fix-missing-reversal failed order=%s tenant_id=%s: %s",
                    row["order_number"], tenant["id"], exc.__class__.__name__,
                )
                return
            if tx is not None:
                counts["fixed"] += 1
                payments_logger.warning(
                    "reconcile fix-missing-reversal reversed order=%s tenant_id=%s amount=%s",
                    row["order_number"], tenant["id"], tx.amount,
                )
                self.stdout.write(
                    f"FIXED-MISSING-REVERSAL order={row['order_number']} tenant_id={tenant['id']} amount={tx.amount}"
                )

    # ── check 6 (security H-3): OVER-CAPTURED ────────────────────────────────────
    def _check_over_captured(self):
        """Journal sum (CAPTURE − REVERSAL, MAD) must never exceed the recorded
        commission_amount. A failed void/comp adjustment leaves captured >
        recorded with counter == journal sum, so checks 1–5 all pass — this
        is the detector. Report-only: no auto-fix flag (a blind auto-reversal
        would mask the adjust bug)."""
        from menu.models import Order

        counts = {"count": 0}
        sums = self._journal_sums_by_order()
        for tenant in self._tenants_with_schema():
            with schema_context(tenant["schema_name"]):
                qs = Order.objects.filter(
                    source=Order.Source.MARKETPLACE,
                ).exclude(commission_captured=0).values(
                    "id", "order_number", "status", "commission_amount", "commission_captured",
                )
                counter_orders = list(qs)
                for row in counter_orders:
                    self._check_one_order_over_captured(tenant, row, sums, counts)
                # Journal rows whose order carries a zero counter (or is gone):
                # the journal sum must still not exceed the recorded amount.
                for (tid, num), (captured, reversed_) in sums.items():
                    if tid != tenant["id"]:
                        continue
                    if any(r["order_number"] == num for r in counter_orders):
                        continue
                    journal_sum = (captured - reversed_).quantize(_CENT)
                    if journal_sum <= 0:
                        continue
                    found = Order.objects.filter(order_number=num).values(
                        "status", "commission_amount"
                    ).first()
                    if found is None:
                        continue  # orphan journal — check 2's ORPHAN-JOURNAL owns it
                    self._check_one_order_over_captured(
                        tenant,
                        {"order_number": num, "status": found["status"],
                         "commission_amount": found["commission_amount"]},
                        sums, counts,
                    )
        return counts

    def _check_one_order_over_captured(self, tenant, row, sums, counts):
        key = (tenant["id"], row["order_number"] or "")
        captured, reversed_ = sums.get(key, (Decimal("0"), Decimal("0")))
        journal_sum = (captured - reversed_).quantize(_CENT)
        recorded = _money(row["commission_amount"])
        if journal_sum <= recorded:
            return
        counts["count"] += 1
        self.stdout.write(
            f"OVER-CAPTURED order={row['order_number']} tenant_id={tenant['id']} "
            f"status={row['status']} journal_sum={journal_sum} recorded={recorded}"
        )
        payments_logger.warning(
            "platform balance over-captured order=%s tenant_id=%s journal_sum=%s recorded=%s",
            row["order_number"], tenant["id"], journal_sum, recorded,
        )

    # ── check 8 (settlement §6.1): SETTLED ────────────────────────────────────
    def _check_settled(self):
        """Per tenant, journal SETTLEMENT net vs wallet COMMISSION_DEBIT net.

        settle_partner_commission writes both legs in one atomic unit (wallet
        COMMISSION_DEBIT + platform SETTLEMENT row); reverse_partner_settlement
        writes the COMMISSION_REVERSAL + settlement-REVERSAL pair. A mismatch
        means one leg landed without the other — report-only, never auto-fixed
        (only the settle/reverse services may move these legs).
        """
        from accounts.models import PlatformBalanceTransaction as _PBT
        from accounts.models import WalletTransaction as _WT

        counts = {"count": 0}
        journal = {
            r["tenant_id"]: (_money(r["settled"]), _money(r["settled_rev"]))
            for r in (
                _PBT.objects.filter(currency="MAD")
                .values("tenant_id")
                .annotate(
                    settled=Sum("amount", filter=Q(type=_PBT.Type.SETTLEMENT)),
                    settled_rev=Sum(
                        "amount",
                        filter=Q(type=_PBT.Type.REVERSAL)
                        & Q(reference__startswith="settlement-rev:"),
                    ),
                )
            )
        }
        wallet = {
            r["tenant_id"]: (_money(r["debit"]), _money(r["reversal"]))
            for r in (
                _WT.objects.filter(currency="MAD")
                .values("tenant_id")
                .annotate(
                    debit=Sum("amount", filter=Q(type=_WT.Type.COMMISSION_DEBIT)),
                    reversal=Sum("amount", filter=Q(type=_WT.Type.COMMISSION_REVERSAL)),
                )
            )
        }
        for tid in sorted(
            set(journal) | set(wallet),
            key=lambda v: (v is None, v if isinstance(v, int) else 0),
        ):
            settled, settled_rev = journal.get(tid, (Decimal("0"), Decimal("0")))
            debit, reversal = wallet.get(tid, (Decimal("0"), Decimal("0")))
            journal_net = (settled - settled_rev).quantize(_CENT)
            wallet_net = (debit - reversal).quantize(_CENT)
            if journal_net == wallet_net:
                continue
            counts["count"] += 1
            self.stdout.write(
                f"SETTLED-DRIFT tenant_id={tid} journal_settled_net={journal_net} "
                f"wallet_debit_net={wallet_net} (one settlement leg landed without "
                "the other — report-only)"
            )
            payments_logger.warning(
                "platform balance settled drift tenant_id=%s journal_net=%s wallet_net=%s",
                tid, journal_net, wallet_net,
            )
        return counts

    # ── check 9 (settlement §6.1; audit M-4): CASH-BACKED ─────────────────────
    def _check_cash_backed(self):
        """Every cash-backed TOPUP must have exactly one PartnerCashReceipt
        pointing at it, and every receipt exactly one wallet transaction.

        The durable link is ``receipt.wallet_transaction_id`` — the receipt
        row keeps the full 120-char reference while the wallet row's reference
        is the same string truncated to 100 chars, so the reference alone
        cannot join them. The idempotency key is the second link:
        record_cash_topup passes the receipt's key straight through to
        credit_wallet. Orphans in either direction are listed, never
        auto-fixed. No --limit here: receipts + cash TOPUPs are low-volume
        admin data, and a truncated scan could not prove an orphan.
        """
        from accounts.models import PartnerCashReceipt as _Receipt
        from accounts.models import WalletTransaction as _WT

        counts = {"receipt_orphans": 0, "wallet_orphans": 0, "mismatch": 0}
        receipts = list(_Receipt.objects.all().order_by("id"))
        cash_txs = list(
            _WT.objects.filter(type=_WT.Type.TOPUP, reference__startswith="cash:")
            .order_by("id")
        )
        tx_by_id = {tx.id: tx for tx in cash_txs}
        referenced_tx_ids = set()
        for receipt in receipts:
            tx_id = receipt.wallet_transaction_id
            if tx_id is None:
                counts["receipt_orphans"] += 1
                self.stdout.write(
                    f"CASH-ORPHAN-RECEIPT receipt_id={receipt.id} tenant_id={receipt.tenant_id} "
                    f"reference={receipt.receipt_reference} amount={receipt.amount} "
                    "(receipt has no wallet transaction)"
                )
                payments_logger.warning(
                    "cash-backed receipt without wallet transaction receipt_id=%s tenant_id=%s",
                    receipt.id, receipt.tenant_id,
                )
                continue
            referenced_tx_ids.add(tx_id)
            tx = tx_by_id.get(tx_id)
            if tx is None:
                # The wallet row may exist outside this scan's window only
                # when --limit truncated it — this check does not limit, so
                # a miss here is real; re-read by id to be certain.
                tx = _WT.objects.filter(pk=tx_id).first()
            if tx is None:
                counts["receipt_orphans"] += 1
                self.stdout.write(
                    f"CASH-ORPHAN-RECEIPT receipt_id={receipt.id} tenant_id={receipt.tenant_id} "
                    f"reference={receipt.receipt_reference} amount={receipt.amount} "
                    f"(wallet_transaction_id={tx_id} does not exist)"
                )
                payments_logger.warning(
                    "cash-backed receipt points at missing wallet transaction receipt_id=%s tenant_id=%s",
                    receipt.id, receipt.tenant_id,
                )
                continue
            if tx.type != _WT.Type.TOPUP or not (tx.reference or "").startswith("cash:"):
                counts["mismatch"] += 1
                self.stdout.write(
                    f"CASH-MISMATCH receipt_id={receipt.id} tenant_id={receipt.tenant_id} "
                    f"wallet_transaction_id={tx_id} type={tx.type} "
                    "(receipt points at a non-cash wallet row)"
                )
                payments_logger.warning(
                    "cash-backed receipt points at non-cash wallet row receipt_id=%s tenant_id=%s",
                    receipt.id, receipt.tenant_id,
                )
                continue
            if _money(tx.amount) != _money(receipt.amount):
                counts["mismatch"] += 1
                self.stdout.write(
                    f"CASH-AMOUNT-MISMATCH receipt_id={receipt.id} tenant_id={receipt.tenant_id} "
                    f"receipt_amount={receipt.amount} wallet_amount={tx.amount}"
                )
                payments_logger.warning(
                    "cash-backed receipt/wallet amount mismatch receipt_id=%s tenant_id=%s",
                    receipt.id, receipt.tenant_id,
                )
                continue
            if (tx.idempotency_key or "") != (receipt.idempotency_key or ""):
                counts["mismatch"] += 1
                self.stdout.write(
                    f"CASH-KEY-MISMATCH receipt_id={receipt.id} tenant_id={receipt.tenant_id} "
                    "(receipt and wallet transaction idempotency keys differ)"
                )
                payments_logger.warning(
                    "cash-backed receipt/wallet key mismatch receipt_id=%s tenant_id=%s",
                    receipt.id, receipt.tenant_id,
                )
        for tx in cash_txs:
            if tx.id not in referenced_tx_ids:
                counts["wallet_orphans"] += 1
                self.stdout.write(
                    f"CASH-ORPHAN-WALLET wallet_transaction_id={tx.id} tenant_id={tx.tenant_id} "
                    f"reference={tx.reference} amount={tx.amount} "
                    "(cash-backed top-up has no receipt)"
                )
                payments_logger.warning(
                    "cash-backed wallet top-up without receipt wallet_transaction_id=%s tenant_id=%s",
                    tx.id, tx.tenant_id,
                )
        return counts

    # ── check 10 (settlement §6.1): UNSETTLED-AGED ────────────────────────────
    def _check_unsettled_aged(self):
        """Tenants whose unsettled accrued commission includes amounts older
        than 7 days — the "who owes us" list. Visibility only, no auto-action.

        Settlements are tenant-level, not per-order, so the aged figure is a
        FIFO approximation: unsettled (journal-derived, via
        unsettled_commission) minus the net commission accrued in the last 7
        days, floored at 0. A tenant whose whole receivable accrued recently
        reports aged 0.
        """
        from accounts.models import PlatformBalanceTransaction as _PBT
        from accounts.wallet_service import unsettled_commission

        counts = {"count": 0}
        cutoff = timezone.now() - timedelta(days=_UNSETTLED_AGED_DAYS)
        for tenant in self._tenants():
            tid = tenant["id"]
            unsettled = unsettled_commission(tid)
            if unsettled <= 0:
                continue
            recent = (
                _PBT.objects.filter(
                    tenant_id=tid, currency="MAD", created_at__gte=cutoff
                ).aggregate(
                    captured=Sum("amount", filter=Q(type=_PBT.Type.CAPTURE)),
                    reversed_=Sum(
                        "amount",
                        filter=Q(type=_PBT.Type.REVERSAL)
                        & ~Q(reference__startswith="settlement-rev:"),
                    ),
                )
            )
            recent_net = (_money(recent["captured"]) - _money(recent["reversed_"])).quantize(_CENT)
            aged = max(unsettled - recent_net, Decimal("0"))
            if aged <= 0:
                continue
            oldest = (
                _PBT.objects.filter(tenant_id=tid, type=_PBT.Type.CAPTURE)
                .order_by("created_at", "id")
                .values_list("created_at", flat=True)
                .first()
            )
            counts["count"] += 1
            self.stdout.write(
                f"UNSETTLED-AGED tenant_id={tid} unsettled={unsettled} aged={aged} "
                f"oldest_capture={oldest}"
            )
            payments_logger.warning(
                "tenant has aged unsettled commission tenant_id=%s unsettled=%s aged=%s",
                tid, unsettled, aged,
            )
        return counts

    # ── check 5: NON-MAD ──────────────────────────────────────────────────────────
    def _check_non_mad(self):
        from accounts.models import PlatformBalanceTransaction as _PBT

        counts = {"count": 0}
        rows = (
            _PBT.objects.exclude(currency="MAD")
            .order_by("-created_at", "-id")
            .values("id", "type", "amount", "currency", "tenant_id", "order_number", "created_at")
        )
        if self.limit:
            rows = rows[: self.limit]
        for row in rows:
            counts["count"] += 1
            self.stdout.write(
                f"NON-MAD journal id={row['id']} type={row['type']} amount={row['amount']} "
                f"currency={row['currency']} tenant_id={row['tenant_id']} order={row['order_number']}"
            )
        return counts

    # ── --order inspect mode ──────────────────────────────────────────────────────
    def _inspect_order(self, order_number):
        from accounts.models import PlatformBalanceTransaction as _PBT
        from menu.models import Order

        found = False
        for tenant in self._tenants_with_schema():
            with schema_context(tenant["schema_name"]):
                order = Order.objects.filter(order_number=order_number).first()
                if order is None:
                    continue
                found = True
                self.stdout.write(
                    f"order={order.order_number} tenant_id={tenant['id']} status={order.status} "
                    f"source={order.source} recorded={order.commission_amount} "
                    f"captured={order.commission_captured} currency={order.currency}"
                )
                rows = list(
                    _PBT.objects.filter(tenant_id=tenant["id"], order_number=order_number)
                    .order_by("created_at", "id")
                    .values("id", "type", "amount", "balance_after", "currency", "idempotency_key", "created_at")
                )
                if not rows:
                    self.stdout.write("journal: (no rows)")
                for row in rows:
                    self.stdout.write(
                        f"journal id={row['id']} type={row['type']} amount={row['amount']} "
                        f"balance_after={row['balance_after']} currency={row['currency']} "
                        f"key={row['idempotency_key']} created_at={row['created_at']}"
                    )
                sums = self._journal_sums_by_order()
                captured, reversed_ = sums.get(
                    (tenant["id"], order_number), (Decimal("0"), Decimal("0"))
                )
                journal_sum = (captured - reversed_).quantize(_CENT)
                counter = _money(order.commission_captured)
                if counter == journal_sum:
                    self.stdout.write(f"verdict: OK counter={counter} journal_sum={journal_sum}")
                else:
                    self.stdout.write(
                        f"verdict: DRIFT counter={counter} journal_sum={journal_sum}"
                    )
        if not found:
            self.stdout.write(f"order={order_number} not found in any tenant")
