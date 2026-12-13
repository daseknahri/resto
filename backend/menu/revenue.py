"""
Shared revenue helpers used by both the daily-summary digest and the
sales-dashboard period analytics endpoint.

These helpers avoid importing Django ORM at module level so the file can be
imported early without a full database connection.
"""
from __future__ import annotations

from decimal import Decimal


def split_revenue_for_orders(order_qs, tenant_id=None) -> dict:
    """Return {wallet, cash, card: Decimal} for a given paid-order queryset.
    Card (TPE) is ledger-only recording — never drawer cash.

    Uses the two-path ledger-vs-legacy strategy:
      - Orders that have OrderPayment ledger rows → exact per-method SUM.
      - Orders without ledger rows (legacy one-shot settles) → wallet_amount_paid
        field with total-derived cash math.
    Both paths are clamped >= 0.

    R10 M2: the wallet leg is NET of void/comp wallet refunds. The
    OrderPayment ledger rows are never reversed by a void/comp refund — the
    refund is a separate WalletTransaction — so the gross ledger wallet sum
    double-counts refunded money on the Z-report / digest / dashboard
    (R9-04 fixed only the headline `net`; the split columns stayed gross).
    Per order, only the refund NOT already reflected in the (decremented)
    wallet_amount_paid counter is netted off the ledger leg:
    U = max(0, min(refunds, ledger_wallet - wallet_amount_paid)). The
    non-ledger / legacy legs already read the post-refund counter, so they
    are net as-is (netting them again would double-count the refund). A
    global subtraction would let one order's refund eat another order's
    wallet money — hence per order, clamped at zero, mirroring the M-02
    per-order Greatest() pattern. Cash is untouched: cash rows are counted
    exactly, and wallet refunds never touch cash.

    Args:
        order_qs: A Django queryset of Order instances (already filtered to the
                  desired date range and statuses by the caller).
        tenant_id: integer PK of the owning tenant. Scopes the refund lookup
                  to this tenant (WalletTransaction lives in the shared public
                  schema). None falls back to reference-only (order_numbers
                  are 48-bit random, as in _prior_wallet_refunds).

    Returns:
        {"wallet": Decimal, "cash": Decimal, "card": Decimal}
    """
    from django.db.models import Q, Sum

    from menu.models import OrderPayment

    # Use a subquery instead of materialising all order PKs into Python.
    # order_qs.values("id") produces a queryset that the ORM translates to a
    # sub-SELECT, keeping the full list server-side for 90-day windows on busy
    # tenants.  We still need to know WHICH orders have ledger rows (to separate
    # ledger from legacy paths) — we get that from a distinct values_list that
    # the ORM can execute as a single DB round-trip.
    orders_values_qs = order_qs.values("id")

    # Short-circuit: if the source queryset is empty avoid any further DB work.
    # We detect this by checking for an empty result on a cheap EXISTS-equivalent
    # without materialising PKs.  A COUNT(*) would also work but .exists() is
    # cheaper and sufficient here.
    if not order_qs.exists():
        return {"wallet": Decimal("0.00"), "cash": Decimal("0.00"),
                "card": Decimal("0.00")}

    # OPS-4 D: keep order PKs server-side — use a subquery for all filter/exclude
    # calls instead of materialising a Python set.  The subquery is constructed
    # from a .values('order_id') queryset which the ORM translates to a sub-SELECT.
    ledger_qs = OrderPayment.objects.filter(order_id__in=orders_values_qs)

    # Subquery of order_ids that have at least one ledger row.  Used for:
    #   • aggregating ledger payments (filter)
    #   • excluding ledger orders from the legacy path (exclude)
    # Both .filter() and .exclude() accept a queryset; no Python materialisation.
    ledger_order_ids_sq = ledger_qs.values("order_id")

    # Determine whether ANY ledger rows exist for this order set — a cheap EXISTS
    # check that avoids materialising the full id list.
    has_ledger = ledger_qs.exists()

    if has_ledger:
        ledger_agg = ledger_qs.aggregate(
            ledger_wallet=Sum("amount", filter=Q(method=OrderPayment.Method.WALLET)),
            ledger_cash=Sum("amount", filter=Q(method=OrderPayment.Method.CASH)),
            ledger_card=Sum("amount", filter=Q(method=OrderPayment.Method.CARD)),
        )
        ledger_wallet = Decimal(str(ledger_agg["ledger_wallet"] or 0))
        ledger_cash = Decimal(str(ledger_agg["ledger_cash"] or 0))
        ledger_card = Decimal(str(ledger_agg["ledger_card"] or 0))
    else:
        ledger_wallet = Decimal("0")
        ledger_cash = Decimal("0")
        ledger_card = Decimal("0")

    if has_ledger:
        legacy_agg = order_qs.exclude(id__in=ledger_order_ids_sq).aggregate(
            legacy_wallet=Sum("wallet_amount_paid"),
            legacy_total=Sum("total"),
        )
    else:
        legacy_agg = order_qs.aggregate(
            legacy_wallet=Sum("wallet_amount_paid"),
            legacy_total=Sum("total"),
        )
    legacy_wallet = Decimal(str(legacy_agg["legacy_wallet"] or 0))
    legacy_total = Decimal(str(legacy_agg["legacy_total"] or 0))
    legacy_cash = legacy_total - legacy_wallet

    # Wave M M-02: a MIXED order — wallet_amount_paid from a place-order /
    # pay-wallet debit (no ledger row) PLUS ledger rows (e.g. a cash split-bill
    # payment) — was counted on the ledger path only, so the non-ledger wallet
    # money vanished from the wallet column. Add it back PER ORDER, clamped at
    # zero per order (a per-order Greatest() expression, not a global difference
    # of aggregates — one over-counted order must not eat another order's
    # wallet money). Cash is untouched: cash rows are counted exactly.
    extra_wallet = Decimal("0")
    _unreflected_refunds = Decimal("0")
    if has_ledger:
        from django.db.models import DecimalField, ExpressionWrapper, F, OuterRef, Subquery
        from django.db.models.functions import Coalesce, Greatest, Least

        from accounts.models import WalletTransaction as _WTx

        _ledger_wallet_sq = (
            OrderPayment.objects.filter(
                order_id=OuterRef("pk"), method=OrderPayment.Method.WALLET
            )
            .values("order_id")
            .annotate(_s=Sum("amount"))
            .values("_s")
        )
        # R10 M2: per-order void/comp wallet refunds (the same prefix-scoped
        # predicate R9-04 applies to the headline `net` — voiditem:/compitem:
        # REFUND rows keyed by reference=order_number, tenant-scoped). Only
        # the part NOT already reflected in the decremented
        # wallet_amount_paid counter is netted (see the docstring): when the
        # counter still dominates the ledger leg the refund is already fully
        # reflected and U is 0; when the ledger leg dominates, the excess is
        # the phantom wallet money the columns overstated.
        _refund_sq = (
            _WTx.objects.filter(
                Q(idempotency_key__startswith="voiditem:")
                | Q(idempotency_key__startswith="compitem:"),
                type=_WTx.Type.REFUND,
                reference=OuterRef("order_number"),
                **({"tenant_id": tenant_id} if tenant_id is not None else {}),
            )
            .values("reference")
            .annotate(_s=Sum("amount"))
            .values("_s")
        )
        _extra = (
            order_qs.filter(id__in=ledger_order_ids_sq)
            .annotate(
                _lw=Coalesce(
                    Subquery(_ledger_wallet_sq, output_field=DecimalField(max_digits=12, decimal_places=2)),
                    Decimal("0"),
                ),
                _rf=Coalesce(
                    Subquery(_refund_sq, output_field=DecimalField(max_digits=12, decimal_places=2)),
                    Decimal("0"),
                ),
            )
            .annotate(
                _nlw=Greatest(
                    ExpressionWrapper(
                        Coalesce(F("wallet_amount_paid"), Decimal("0")) - F("_lw"),
                        output_field=DecimalField(max_digits=12, decimal_places=2),
                    ),
                    Decimal("0"),
                    output_field=DecimalField(max_digits=12, decimal_places=2),
                ),
                _u=Greatest(
                    Least(
                        F("_rf"),
                        ExpressionWrapper(
                            F("_lw") - Coalesce(F("wallet_amount_paid"), Decimal("0")),
                            output_field=DecimalField(max_digits=12, decimal_places=2),
                        ),
                        output_field=DecimalField(max_digits=12, decimal_places=2),
                    ),
                    Decimal("0"),
                    output_field=DecimalField(max_digits=12, decimal_places=2),
                ),
            )
            .aggregate(_e=Sum("_nlw"), _u_sum=Sum("_u"))
        )
        extra_wallet = Decimal(str(_extra["_e"] or 0))
        _unreflected_refunds = Decimal(str(_extra["_u_sum"] or 0))

    _raw_wallet = ledger_wallet + legacy_wallet + extra_wallet - _unreflected_refunds
    _raw_cash = ledger_cash + legacy_cash

    if _raw_cash < 0:
        # Reconciliation gap: wallet_amount_paid exceeds order.total on at least one
        # legacy order (e.g. a tip was added after a full-wallet settlement, or a
        # post-placement discount reduced total below what was already paid). Clamping
        # to 0 keeps the dashboard from showing negative cash but means cash+wallet
        # no longer reconciles to gross revenue. Log so it can be investigated.
        import logging as _logging
        _logging.getLogger("payments").warning(
            "revenue.split: legacy_cash=%s < 0 (ledger_cash=%s, legacy_total=%s, "
            "legacy_wallet=%s) — clamping to 0; reconciliation gap = %s",
            _raw_cash, ledger_cash, legacy_total, legacy_wallet, abs(_raw_cash),
        )

    wallet = max(Decimal("0"), _raw_wallet)
    cash = max(Decimal("0"), _raw_cash)

    card = max(Decimal("0"), ledger_card)
    return {"wallet": wallet.quantize(Decimal("0.01")),
            "cash": cash.quantize(Decimal("0.01")),
            "card": card.quantize(Decimal("0.01"))}
