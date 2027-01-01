"""Moroccan fiscal receipt (facture) service — 16 Dec 2026.

Issue-once semantics: the first issue allocates the next sequential number
for the calendar year (FiscalCounter locked inside the transaction) and
freezes an immutable snapshot; every later call returns the same receipt.
A reprint is never a new facture.

Money rules (mirrors menu/tax.py): menu prices are TVA-inclusive, the
charged total never changes. Per-line rate resolution at issue time:
OrderItem.tva_rate snapshot (category rate at placement) → legacy fallback
via dish→category → profile default vat_rate. Discounts (promotion/loyalty)
are allocated pro-rata across lines before the TVA breakout so HT+TVA
reconciles to what the customer actually paid for food; delivery fee and
tip are shown separately and excluded from the TVA base (existing rule in
order_vat_fields).

FLAGGED for the owner's accountant: exact mandatory mentions / TVA rates
per category are configuration here, not legal advice.
"""
import re
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

from .models import Dish, FiscalCounter, FiscalReceipt
from .pharmacy_guard import (
    public_profile_copy as _public_profile_copy)
from .tax import tva_breakdown_by_rate

_CENT = Decimal("0.01")


def _clean_identity(value, fallback=""):
    """Next127 C fresh (next126 residual lead): the snapshot
    froze stored identity text verbatim into the immutable
    facture -- control/invisible characters in a legacy/
    imported legal_name/address/ICE/customer_name (U+202E
    reverses the printed identity, NUL crashes the row
    create on Postgres) and non-string stored values
    (crash on .strip) issued as-is. Stored garbage reads
    unconfigured; sound text and ZWNJ/ZWJ + LRM/RLM/ALM
    marks keep their shapes."""
    if not isinstance(value, str):
        return fallback
    for _c in value:
        if (ord(_c) < 32 or 127 <= ord(_c) <= 159
                or ord(_c) == 0x200b
                or 0x2028 <= ord(_c) <= 0x202e
                or 0x2060 <= ord(_c) <= 0x2069
                or ord(_c) == 0xfeff):
            return fallback
    return value


def _dec(value) -> Decimal:
    # Heavy52 B fresh (heavy51-B residual): Decimal(str(...))
    # coerced respelled stored text -- Arabic-Indic/fullwidth,
    # underscore, exponent, ".5"/"10." shorthand -- into the
    # fiscal snapshot, True read as 1, and NaN/Infinity passed
    # through to quantize. Plain decimal text only for strings;
    # sub-cent plain text keeps (rates/gross), stored
    # Decimal/int/float unchanged, non-finite/bool reads 0.
    if isinstance(value, bool) or (value is not None and not isinstance(
            value, (int, float, str, Decimal))):
        return Decimal(0)
    if isinstance(value, str) and not re.fullmatch(
            r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
        return Decimal(0)
    try:
        amount = Decimal(str(value if value is not None else 0))
    except Exception:
        return Decimal(0)
    return amount if amount.is_finite() else Decimal(0)


def _money(value) -> str:
    return str(_dec(value).quantize(_CENT, ROUND_HALF_UP))


def build_snapshot(order, profile, tenant_name=""):
    """Freeze everything the printed facture shows. Pure read, no writes."""
    items = [i for i in order.items.all() if not i.is_voided]
    # Legacy lines (pre-snapshot) resolve their category rate by dish slug.
    legacy_slugs = [i.dish_slug for i in items if i.tva_rate is None]
    legacy_rates = {}
    if legacy_slugs:
        for dish in Dish.objects.filter(slug__in=legacy_slugs).select_related("category"):
            if dish.category is not None and dish.category.tva_rate is not None:
                legacy_rates[dish.slug] = dish.category.tva_rate
    default_rate = _dec(getattr(profile, "vat_rate", 0)) if profile else Decimal(0)

    lines = []
    gross_total = Decimal(0)
    for item in items:
        gross = Decimal(0) if item.is_comped else _dec(item.subtotal)
        rate = item.tva_rate
        if rate is None:
            rate = legacy_rates.get(item.dish_slug, default_rate)
        gross_total += gross
        lines.append({
            "name": _clean_identity(item.dish_name),
            "qty": item.qty,
            "unit_price": _money(item.unit_price),
            "gross_ttc": _money(gross),
            "tva_rate": str(_dec(rate).quantize(_CENT, ROUND_HALF_UP)),
            "comped": bool(item.is_comped),
            "_gross": gross,
            "_rate": _dec(rate),
        })

    # Allocate order-level discounts pro-rata so the TVA base is the food
    # amount actually paid (total - delivery - tip), matching order_vat_fields.
    discount = _dec(order.promotion_discount) + _dec(order.loyalty_discount)
    taxable = _dec(order.total) - _dec(order.delivery_fee) - _dec(order.tip_amount)
    if taxable < 0:
        taxable = Decimal(0)
    if gross_total > 0 and discount > 0:
        factor = max(Decimal(0), (gross_total - discount) / gross_total)
    elif gross_total > 0 and taxable < gross_total and discount == 0:
        # Totals recomputed elsewhere (void/comp paths): trust the order total.
        factor = taxable / gross_total
    else:
        factor = Decimal(1)
    tva_lines = []
    allocated = Decimal(0)
    for idx, line in enumerate(lines):
        if idx == len(lines) - 1 and lines:
            net_gross = taxable - allocated  # last line absorbs rounding
            if net_gross < 0:
                net_gross = Decimal(0)
        else:
            net_gross = (line["_gross"] * factor).quantize(_CENT, ROUND_HALF_UP)
            allocated += net_gross
        line["paid_ttc"] = _money(net_gross)
        tva_lines.append((net_gross, line["_rate"]))
        del line["_gross"], line["_rate"]

    breakdown = tva_breakdown_by_rate(tva_lines)
    total_ht = sum((_dec(b["net_ht"]) for b in breakdown), Decimal(0))
    total_tva = sum((_dec(b["tva_amount"]) for b in breakdown), Decimal(0))

    # Harden24-D: explicit residual so printed rows reconcile exactly:
    # gross lines - discount + delivery + tip + other_adjustment
    # == total_ttc. Non-zero when totals were recomputed elsewhere
    # (void/comp) or carry a charge outside lines/discount/fees.
    other_adjustment = (
        _dec(order.total) - (gross_total - discount
                             + _dec(order.delivery_fee)
                             + _dec(order.tip_amount))
    ).quantize(_CENT, ROUND_HALF_UP)
    payments = [
        {"method": _clean_identity(p.method),
         "amount": _money(p.amount)}
        for p in order.payments.all()
    ]
    _tenant_name = _clean_identity(tenant_name)
    _legal_name = _clean_identity(
        getattr(profile, "legal_name", "") if profile else "")
    _ice = _clean_identity(
        getattr(profile, "ice", "") if profile else "")
    if not (_ice.isascii() and _ice.isdigit()
            and len(_ice) == 15):
        # Respelled stored ICE reads unconfigured, like
        # the settings door (exactly 15 digits or blank).
        _ice = ""
    _currency = _clean_identity(order.currency, "MAD")
    if not (len(_currency) == 3 and _currency.isascii()
            and _currency.isalpha()
            and _currency == _currency.upper()):
        _currency = "MAD"
    return {
        "legal_name": _legal_name.strip() or _tenant_name,
        "tenant_name": _tenant_name,
        "address": _clean_identity(getattr(profile, "address", "")) if profile else "",
        "phone": _clean_identity(getattr(profile, "phone", "")) if profile else "",
        "ice": _ice,
        "rc_number": _clean_identity(getattr(profile, "rc_number", "")) if profile else "",
        "if_number": _clean_identity(getattr(profile, "if_number", "")) if profile else "",
        "patente_number": _clean_identity(getattr(profile, "patente_number", "")) if profile else "",
        "vat_label": _clean_identity(getattr(profile, "vat_label", ""), "TVA").strip() or "TVA",
        # Heavy51 C: legacy medicine receipt copy scrubbed.
        "receipt_message": _public_profile_copy(
            _clean_identity(getattr(profile, "receipt_message", ""))
            if profile else ""),
        "order_number": _clean_identity(order.order_number),
        "fulfillment_type": _clean_identity(order.fulfillment_type),
        "table_label": _clean_identity(order.table_label),
        "customer_name": _clean_identity(order.customer_name),
        "currency": _currency,
        "lines": lines,
        "discount": _money(discount),
        "other_adjustment": _money(other_adjustment),
        "delivery_fee": _money(order.delivery_fee),
        "tip_amount": _money(order.tip_amount),
        "total_ttc": _money(order.total),
        "total_ht": _money(total_ht),
        "total_tva": _money(total_tva),
        "tva_breakdown": breakdown,
        "payments": payments,
        "payment_status": _clean_identity(order.payment_status),
    }


def issue_receipt(order, profile, tenant_name="", user_id=None):
    """Return (receipt, created). Idempotent per order; gapless per year."""
    existing = FiscalReceipt.objects.filter(order=order).first()
    if existing is not None:
        return existing, False
    year = timezone.localtime().year
    with transaction.atomic():
        # Re-check under lock: two concurrent issues for the same order must
        # not mint two numbers (the OneToOne would also refuse the second).
        existing = (
            FiscalReceipt.objects.select_for_update().filter(order=order).first()
        )
        if existing is not None:
            return existing, False
        counter, _ = FiscalCounter.objects.select_for_update().get_or_create(
            year=year, defaults={"last_number": 0}
        )
        counter.last_number += 1
        counter.save(update_fields=["last_number", "updated_at"])
        # Snapshot AFTER the counter lock (harden24-D): issuers are
        # serialized, so a concurrent issue cannot freeze a snapshot
        # taken before the winning issue committed.
        snapshot = build_snapshot(order, profile, tenant_name=tenant_name)
        receipt = FiscalReceipt.objects.create(
            order=order,
            year=year,
            number=counter.last_number,
            snapshot=snapshot,
            issued_by_user_id=user_id,
        )
    return receipt, True


def _clean_money_text(value):
    """Next143 A fresh (next142 residual lead): the
    stored snapshot money lanes were never cleaned on
    read, so a garbage total/discount/line/payment/
    breakdown amount (respelled, non-text, NaN/Infinity
    text, padded, huge) served verbatim in the payload
    and printed on the PDF. Plain write shape only
    (the _money 2dp text build_snapshot freezes);
    garbage reads zero."""
    if not isinstance(value, str):
        return "0.00"
    _body = value[1:] if value.startswith("-") else value
    _int, _dot, _frac = _body.partition(".")
    # Plain integer money text ("110") is the pinned
    # legacy shape (next128 C), kept verbatim.
    if (_dot and (len(_frac) != 2
                  or not _frac.isascii()
                  or not _frac.isdigit())) \
            or not _int.isascii() or not _int.isdigit() \
            or not 1 <= len(_int) <= 15 \
            or (len(_int) > 1 and _int.startswith("0")):
        return "0.00"
    return value


def _clean_rate_text(value):
    _rate = _clean_money_text(value)
    return _rate if not _rate.startswith("-") \
        and Decimal(_rate) <= 100 else "0.00"


def _clean_snapshot(snapshot):
    """Next128 C fresh (next127 residual lead): the READ
    lane (thermal/browser payload + PDF) spread the
    stored snapshot unchecked, so a pre-belt/imported
    snapshot's garbage identity, respelled ICE/currency,
    non-dict lines/payments, or keys overriding the
    receipt id/number/year served/printed as-is (a
    non-dict snapshot crashed the spread). Stored
    garbage reads unconfigured, exactly as build time
    (next127 C); sound snapshots keep their shapes."""
    if not isinstance(snapshot, dict):
        return {}
    # Next144 A fresh (next143 residual lead): the known
    # identity/money lanes clean above, but unknown
    # snapshot keys and row extra keys still passed
    # through verbatim -- a forged/control/bidi/nested/
    # huge extra key served next to the cleaned lanes.
    # Known build_snapshot keys only, top level and
    # rows; sound snapshots keep their shapes.
    cleaned = {
        _k: _v for _k, _v in snapshot.items()
        if _k in ("legal_name", "tenant_name", "address",
                  "phone", "ice", "rc_number",
                  "if_number", "patente_number",
                  "vat_label", "receipt_message",
                  "order_number", "fulfillment_type",
                  "table_label", "customer_name",
                  "currency", "lines", "discount",
                  "delivery_fee", "tip_amount",
                  "total_ttc", "total_ht", "total_tva",
                  "tva_breakdown", "payments",
                  "payment_status")
    }
    for _field in ("tenant_name", "address", "phone",
                   "rc_number", "if_number", "patente_number",
                   "receipt_message", "order_number",
                   "fulfillment_type", "table_label",
                   "customer_name", "payment_status"):
        if _field in cleaned:
            cleaned[_field] = _clean_identity(cleaned[_field])
    if "legal_name" in cleaned or "tenant_name" in cleaned:
        cleaned["legal_name"] = (
            _clean_identity(cleaned.get("legal_name")).strip()
            or cleaned.get("tenant_name", ""))
    if "ice" in cleaned:
        _ice = _clean_identity(cleaned["ice"])
        cleaned["ice"] = _ice if (
            _ice.isascii() and _ice.isdigit()
            and len(_ice) == 15) else ""
    if "vat_label" in cleaned:
        cleaned["vat_label"] = (
            _clean_identity(cleaned["vat_label"], "TVA").strip()
            or "TVA")
    if "currency" in cleaned:
        _currency = _clean_identity(cleaned["currency"], "MAD")
        cleaned["currency"] = _currency if (
            len(_currency) == 3 and _currency.isascii()
            and _currency.isalpha()
            and _currency == _currency.upper()) else "MAD"
    _row_keys = {
        "lines": ("name", "qty", "unit_price",
                  "gross_ttc", "paid_ttc", "tva_rate",
                  "comped"),
        "payments": ("method", "amount"),
        "tva_breakdown": ("rate", "gross_ttc",
                          "net_ht", "tva_amount"),
    }
    for _field, _text_key in (("lines", "name"),
                              ("payments", "method")):
        if _field in cleaned:
            _rows = cleaned[_field]
            cleaned[_field] = [
                {**{_k: _v for _k, _v in _row.items()
                    if _k in _row_keys[_field]},
                 _text_key: _clean_identity(_row.get(_text_key))}
                if _text_key in _row else {
                    _k: _v for _k, _v in _row.items()
                    if _k in _row_keys[_field]}
                for _row in _rows if isinstance(_row, dict)
            ] if isinstance(_rows, list) else []
    if "tva_breakdown" in cleaned:
        _rows = cleaned["tva_breakdown"]
        cleaned["tva_breakdown"] = [
            {_k: _v for _k, _v in _row.items()
             if _k in _row_keys["tva_breakdown"]}
            for _row in _rows
            if isinstance(_row, dict)
        ] if isinstance(_rows, list) else []
    # Next143 A: stored money/qty/comped/rate lanes
    # clean like the identity lanes above.
    for _field in ("discount", "delivery_fee",
                   "tip_amount", "total_ttc",
                   "total_ht", "total_tva"):
        if _field in cleaned:
            cleaned[_field] = _clean_money_text(
                cleaned[_field])
    for _row in cleaned.get("lines", []):
        for _field in ("unit_price", "gross_ttc",
                       "paid_ttc"):
            if _field in _row:
                _row[_field] = _clean_money_text(
                    _row[_field])
        if "tva_rate" in _row:
            _row["tva_rate"] = _clean_rate_text(
                _row["tva_rate"])
        if "qty" in _row:
            _qty = _row["qty"]
            _row["qty"] = _qty if (
                isinstance(_qty, int)
                and not isinstance(_qty, bool)
                and 0 <= _qty <= 10 ** 9) else 0
        if "comped" in _row:
            _row["comped"] = _row["comped"] is True
    for _row in cleaned.get("payments", []):
        if "amount" in _row:
            _row["amount"] = _clean_money_text(
                _row["amount"])
    for _row in cleaned.get("tva_breakdown", []):
        if "rate" in _row:
            _row["rate"] = _clean_rate_text(_row["rate"])
        for _field in ("gross_ttc", "net_ht",
                       "tva_amount"):
            if _field in _row:
                _row[_field] = _clean_money_text(
                    _row[_field])
    return cleaned


def _clean_receipt_part(value, low, high):
    # Next142 A: payload year/number clean like
    # display_number; garbage reads unconfigured (0).
    if isinstance(value, bool) \
            or not isinstance(value, int) \
            or not low <= value <= high:
        return 0
    return value


def receipt_payload(receipt, created=False):
    payload = _clean_snapshot(receipt.snapshot)
    payload.update({
        "id": receipt.id,
        "number": _clean_receipt_part(
            receipt.number, 1, 10 ** 18),
        "year": _clean_receipt_part(
            receipt.year, 2000, 2100),
        "display_number": receipt.display_number,
        "issued_at": receipt.issued_at.isoformat() if receipt.issued_at else None,
        "created": created,
    })
    return payload


def render_receipt_pdf(receipt) -> bytes:
    """A4 facture PDF via reportlab (already a dependency). Latin script:
    Arabic/Darija names are transliterated by omission of glyphs reportlab's
    Helvetica cannot draw — the thermal/browser print view is the RTL path."""
    import io

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    s = _clean_snapshot(receipt.snapshot)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    x = 20 * mm
    y = height - 20 * mm

    def line(text, size=10, bold=False, dy=6 * mm, align_x=None):
        nonlocal y
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        safe = str(text or "").encode("latin-1", "replace").decode("latin-1")
        c.drawString(align_x if align_x is not None else x, y, safe)
        y -= dy

    def money(v):
        return f"{_dec(v):.2f} {s.get('currency', 'MAD')}"

    line(s.get("legal_name") or s.get("tenant_name"), size=16, bold=True, dy=8 * mm)
    if s.get("address"):
        line(s["address"])
    if s.get("phone"):
        line(f"Tel: {s['phone']}")
    fiscal_bits = [
        f"ICE: {s['ice']}" if s.get("ice") else "",
        f"RC: {s['rc_number']}" if s.get("rc_number") else "",
        f"IF: {s['if_number']}" if s.get("if_number") else "",
        f"Patente: {s['patente_number']}" if s.get("patente_number") else "",
    ]
    fiscal_bits = [b for b in fiscal_bits if b]
    if fiscal_bits:
        line("  |  ".join(fiscal_bits), size=9)
    y -= 4 * mm
    line(f"Facture N° {receipt.display_number}", size=13, bold=True, dy=8 * mm)
    issued = receipt.issued_at.strftime("%d/%m/%Y %H:%M") if receipt.issued_at else ""
    line(f"Date: {issued}    Commande: {s.get('order_number', '')}")
    if s.get("table_label"):
        line(f"Table: {s['table_label']}")
    if s.get("customer_name"):
        line(f"Client: {s['customer_name']}")
    y -= 4 * mm
    line("Designation", bold=True, dy=0)
    line("Qte", bold=True, dy=0, align_x=120 * mm)
    line("PU TTC", bold=True, dy=0, align_x=140 * mm)
    line("Total TTC", bold=True, dy=7 * mm, align_x=165 * mm)
    for item in s.get("lines", []):
        line(str(item.get("name", ""))[:48], dy=0)
        line(str(item.get("qty", "")), dy=0, align_x=120 * mm)
        line(f"{_dec(item.get('unit_price')):.2f}", dy=0, align_x=140 * mm)
        gross = item.get('gross_ttc')
        line(f"{_dec(gross if gross is not None else item.get('paid_ttc')):.2f}",
             dy=6 * mm, align_x=165 * mm)
        if y < 45 * mm:
            c.showPage()
            y = height - 20 * mm
    y -= 2 * mm
    _gross_mode = any(i.get("gross_ttc") is not None
                      for i in s.get("lines", []))
    if _gross_mode and _dec(s.get("discount")) > 0:
        line(f"Remise: -{money(s['discount'])}")
    if _dec(s.get("delivery_fee")) > 0:
        line(f"Frais de livraison: {money(s['delivery_fee'])}")
    if _dec(s.get("tip_amount")) > 0:
        line(f"Pourboire: {money(s['tip_amount'])}")
    # Legacy snapshots have no other_adjustment: derive the residual
    # (gross lines when present, else paid lines which already net
    # the discount -- then the Remise row above would double-count,
    # so only derive when gross lines exist).
    _adj = s.get("other_adjustment")
    if _adj is None and _gross_mode:
        _adj = _dec(s.get("total_ttc")) - (
            sum((_dec(i.get("gross_ttc")) for i in s.get("lines", [])),
                Decimal(0))
            - _dec(s.get("discount")) + _dec(s.get("delivery_fee"))
            + _dec(s.get("tip_amount")))
    if _adj is not None and _dec(_adj) != 0:
        line(f"Ajustement: {money(_adj)}")
    label = s.get("vat_label") or "TVA"
    for b in s.get("tva_breakdown", []):
        if _dec(b.get("rate")) > 0:
            line(
                f"{label} {b['rate']}% — Base HT {money(b['net_ht'])}  "
                f"{label} {money(b['tva_amount'])}  TTC {money(b['gross_ttc'])}",
                size=9,
            )
    line(f"Total HT: {money(s.get('total_ht'))}")
    line(f"Total {label}: {money(s.get('total_tva'))}")
    line(f"TOTAL TTC: {money(s.get('total_ttc'))}", size=12, bold=True, dy=8 * mm)
    for p in s.get("payments", []):
        line(f"Paiement {p.get('method', '')}: {money(p.get('amount'))}", size=9)
    if s.get("receipt_message"):
        y -= 3 * mm
        line(s["receipt_message"], size=9)
    c.showPage()
    c.save()
    return buf.getvalue()
