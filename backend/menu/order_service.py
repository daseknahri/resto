"""Order domain service (RISK STRUCT-1).

`PlaceOrderView.post` is a ~1,100-line method that inlines the whole order pipeline
(pricing, delivery fee, promo, loyalty, wallet, stock, persistence). This module is the
home the register calls for — a tested domain service the view delegates to, mirroring
`accounts/wallet_service.py`. It is being grown one cohesive, behavior-preserving slice at a
time; the view keeps a thin function-local import at each call site (the codebase's standard
menu↔accounts/tenancy cycle-avoidance convention).

Slice 1: delivery-fee computation — a pre-atomic, side-effect-free sub-phase that already
delegated to the tested `tenancy` pricing/routing helpers, so moving it changes no behavior and
breaks no existing mock (no test patched these via `menu.views.*`).
"""
import hashlib
import json
import re
from datetime import datetime, timezone as _dt_timezone
from decimal import Decimal


def _fulfillment_value(fulfillment_type) -> str:
    """Normalise a fulfillment type to its plain string value.

    Callers pass ``Order.FulfillmentType`` members (a TextChoices enum, so
    ``.value`` is the stored string) or the raw string from a payload.
    Comparing by VALUE — instead of binding ``menu.models.Order`` at import
    time and comparing enum identity — keeps this module a leaf with no
    menu.models import: it is first imported function-locally inside
    checkout, and a stale/fake ``menu.models`` binding there (chunk-order
    test pollution, 14 Dec 2026: marketplace tests inject a fake
    ``menu.models`` into sys.modules, so the first import bound a MagicMock
    ``Order`` whose ``FulfillmentType.DELIVERY`` never equals the real enum
    and every later delivery fee silently computed as 0) must never change
    pricing. Values pinned to Order.FulfillmentType by test_order_service.
    """
    return str(getattr(fulfillment_type, "value", fulfillment_type) or "")


def compute_order_delivery_fee(profile, *, fulfillment_type, food_subtotal, delivery_lat, delivery_lng):
    """Compute the delivery fee for an order (RISK STRUCT-1, extracted from PlaceOrderView.post).

    Returns ``(fee: Decimal, distance_km: float | None, error_code: str | None)`` where
    ``error_code`` is ``"delivery_out_of_range"`` when the address is outside the delivery area
    (the caller maps this to a 400), else ``None``.

    Behavior is identical to the former inline block:
    * Non-delivery fulfillment → ``(Decimal("0"), None, None)`` (no fee, no computation).
    * Delivery → distance is computed ONLY when BOTH the restaurant and the address have a valid,
      real coordinate (a missing / ``(0,0)`` / out-of-range coord → distance unknown → the flat
      fallback fee, never a false "outside area"), then `tenancy.delivery_pricing.compute_delivery_fee`
      decides the fee and whether the address is out of range.
    """
    if _fulfillment_value(fulfillment_type) != "delivery":
        return Decimal("0"), None, None

    # Function-local (menu↔tenancy cycle-avoidance convention), matching the original call site.
    from tenancy.delivery_pricing import compute_delivery_fee, valid_coord
    from tenancy.routing import road_distance_km

    plat = getattr(profile, "lat", None)
    plng = getattr(profile, "lng", None)
    distance_km = None
    if valid_coord(plat, plng) and valid_coord(delivery_lat, delivery_lng):
        # Road distance (haversine × factor, or a real OSRM route when DELIVERY_OSRM_URL is set).
        distance_km = road_distance_km(plat, plng, delivery_lat, delivery_lng)

    pricing = compute_delivery_fee(profile, distance_km=distance_km, food_subtotal=food_subtotal)
    if pricing["out_of_range"]:
        return Decimal("0"), distance_km, "delivery_out_of_range"
    # Wave D-D zone polygons: an assigned active zone rejects drop-offs
    # outside its drawn shape (radius rule above still applies).
    # Fail-open on missing zone/coords — never a false reject.
    try:
        from accounts.delivery_scale import checkout_zone_out_of_range

        if checkout_zone_out_of_range(profile, delivery_lat, delivery_lng):
            return Decimal("0"), distance_km, "delivery_out_of_range"
    except Exception:
        pass
    return pricing["fee"], distance_km, None


def _plain_decimal_text(raw) -> bool:
    """Next65 B fresh: Decimal(str(...)) coerces respelled text --
    underscore (1_0), exponent (1e1), Arabic-Indic/fullwidth
    digits -- to a clean amount upstream of the money lanes that
    refuse those spellings. Plain decimal text only (optional
    sign, one dot); refuse, never reinterpret."""
    if not isinstance(raw, str):
        return True
    text = raw.strip()
    body = text[1:] if text[:1] in "+-" else text
    return bool(text) and text.isascii() and "_" not in text \
        and body.count(".") <= 1 \
        and body.replace(".", "", 1).isdigit()


def compute_order_tip(tip_raw, food_subtotal) -> Decimal:
    """Parse + clamp the customer gratuity (RISK STRUCT-1, extracted from PlaceOrderView.post).

    Any parse failure or a negative value -> ``Decimal("0")``; capped
    at 100% of the food subtotal when the subtotal is positive (a
    fat-finger runaway guard). When the subtotal is 0 (or negative)
    the cap does not apply, matching the original
    ``if _food_subtotal > 0 and ...`` guard.
    Next36 B carried: the last quantize() rounding lane -- a
    sub-cent tip rounded (5.017 -> 5.02) and NaN slipped through as
    a NaN tip. Strict like strict_tip_amount: sub-cent / bool /
    list / non-finite is no tip, never an invented amount.
    """
    if isinstance(tip_raw, bool) or not isinstance(
            tip_raw, (int, float, str, Decimal)) \
            or not _plain_decimal_text(tip_raw):
        return Decimal("0")
    try:
        tip = Decimal(str(tip_raw).strip())
    except Exception:
        return Decimal("0")
    if not tip.is_finite() or tip < Decimal("0"):
        return Decimal("0")
    try:
        if tip != tip.quantize(Decimal("0.01")):
            return Decimal("0")
    except Exception:
        return Decimal("0")
    tip = tip.quantize(Decimal("0.01"))
    if food_subtotal > Decimal("0") and tip > food_subtotal:
        return food_subtotal
    return tip


def strict_redeem_points(raw):
    """Strict checkout ``redeem_points`` parse (next9 B).

    Returns the int points requested (0 when absent), or None when
    the value is garbage: float/bool truncated silently before
    (120.9 -> 120, True -> 1) and an unparseable value silently
    became 0, so the customer believed points were redeemed while
    being charged full price. Digit strings from older clients
    still parse.
    """
    if raw is None or raw == "":
        return 0
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, str) and raw.strip().isascii() \
            and raw.strip().isdigit():
        # Next52 B fresh: any digit string int()ed blindly -- a
        # >4300-digit redeem raised ValueError (int-conversion
        # cap) as a checkout 500 instead of invalid_redeem_points,
        # and a merely huge one sized against a balance it could
        # never meet. Points beyond the fingerprint lane bound
        # (15 digits) refuse; clean digit strings still parse.
        if len(raw.strip()) > 15:
            return None
        return int(raw.strip())
    return None


def strict_tip_amount(raw, food_subtotal):
    """Strict checkout ``tip_amount`` parse (next9 B).

    Returns the 2dp tip (capped at 100% of the food subtotal, the
    established fat-finger guard), or None when garbage: bool became
    a 1.00 tip before, sub-cent values rounded silently, and
    unparseable/negative values silently became 0. Absent/zero is a
    clean no-tip.
    """
    if raw is None or raw == "":
        return Decimal("0")
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)) \
            or not _plain_decimal_text(raw):
        return None
    try:
        tip = Decimal(str(raw).strip())
    except Exception:
        return None
    if not tip.is_finite() or tip < Decimal("0"):
        return None
    try:
        # Next52 B fresh: quantize() on a huge exponent tip
        # ("1e999", a 30-digit amount) raised InvalidOperation --
        # a checkout 500 instead of invalid_tip_amount. Bound by
        # refusal, like the absorb helper above.
        if tip != tip.quantize(Decimal("0.01")):
            return None
    except Exception:
        return None
    tip = tip.quantize(Decimal("0.01"))
    if food_subtotal > Decimal("0") and tip > food_subtotal:
        return food_subtotal
    return tip


def strict_promo_code(raw):
    """Strict checkout ``promo_code`` parse (next37 B carried).

    Returns the normalised code ("" when absent), or None when the
    value is not text: str() coerced a numeric code (123456) into
    matching a digit promo the customer never typed as a code.
    """
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str):
        return None
    return raw.strip().upper()


def resolve_prepay_and_wallet(*, user, linked_customer, profile, fulfillment_type, total,
                              is_scheduled, payment_method, use_wallet_flag,
                              guest_cod=False, confirmation_cod=False):
    """Resolve the prepay / cash-on-handover / wallet money-gate (RISK STRUCT-1, extracted from
    PlaceOrderView.post).

    Returns ``(requires_prepay, cod_order, use_wallet, wallet_deduction, error)`` — the four locals
    the order pipeline consumes downstream, plus ``error`` = a ``(detail_dict, http_status)`` tuple
    the caller returns as a Response, or ``None`` when the gate passes.

    Behavior is byte-identical to the former inline block: staff/owner orders (waiter settles in
    person) are EXEMPT; a customer pickup/delivery order with a positive total must either be a
    COD-eligible cash-on-handover (repeat customer, not a scheduled order) or be fully covered by
    wallet balance — else 403 ``auth_required`` (no signed-in customer) or 402 ``wallet_insufficient``.
    Wallet is used when prepay-required-and-not-COD or the client opted in, deducting
    ``min(balance, total)`` (and disabled if that is ≤ 0).
    """
    from accounts.models import User

    is_staff = bool(
        user is not None
        and getattr(user, "is_authenticated", False)
        and getattr(user, "role", None) in (User.Roles.TENANT_OWNER, User.Roles.TENANT_STAFF)
    )
    requires_prepay = (
        not is_staff
        and _fulfillment_value(fulfillment_type) in ("pickup", "delivery")
    )

    # Next15 B carried (use_wallet): bool("false") debited the
    # wallet -- the opposite of the client's intent. A present
    # non-boolean flag is a 400 before any deduction.
    if use_wallet_flag is not None and not isinstance(use_wallet_flag, bool):
        return requires_prepay, False, False, Decimal("0"), (
            {"detail": "use_wallet must be a boolean.",
             "code": "bad_use_wallet"},
            400,
        )

    cod_order = False
    if requires_prepay and total > Decimal("0"):
        # Guest COD (hardening 12 Dec 2026): no account/OTP, cash on
        # handover, held for the confirmation call. The caller has already
        # run the guest guards (cap/rate/duplicate/blocklist).
        if guest_cod and linked_customer is None and not is_scheduled:
            return requires_prepay, True, False, Decimal("0"), None
        if linked_customer is None:
            return requires_prepay, cod_order, False, Decimal("0"), (
                {"detail": "Sign in to place a pickup or delivery order. Cash on handover may be available after sign-in.",
                 "code": "auth_required"},
                403,
            )
        pm = str(payment_method or "").strip().lower()
        # Function-local so the patch target stays `menu.views._cod_eligible` (tests patch it there).
        from menu.views import _cod_eligible
        if pm == "cash" and not is_scheduled and _cod_eligible(profile, linked_customer.id):
            cod_order = True
        elif pm == "cash" and not is_scheduled and confirmation_cod:
            # A3 (user decision 14 Dec 2026): a signed-in customer who is not
            # yet trusted-COD eligible gets COD-with-confirmation — the same
            # discipline as guest COD (cap/blocklist/rate guards already run
            # by the caller, order held awaiting the confirmation call)
            # instead of the wallet dead-end. Signing in must never make a
            # customer worse off than a guest.
            cod_order = True
        else:
            # Wallet-OFF (21 Dec 2026 P1-next B): the wallet lane is a
            # clean 403 with the cash alternative named, never a debit
            # 500 or a "top up" dead end for a wallet that cannot be
            # topped up until the licence lands.
            from accounts.wallet_service import wallet_real_money_enabled
            if not wallet_real_money_enabled():
                return requires_prepay, cod_order, False, Decimal("0"), (
                    {"detail": "Wallet payment is not available yet. Please pay cash on handover where offered, or call the restaurant.",
                     "code": "wallet_real_money_disabled",
                     "amount_due": str(total)},
                    403,
                )
            wallet_avail = Decimal(str(linked_customer.wallet_balance or "0"))
            if wallet_avail < total:
                return requires_prepay, cod_order, False, Decimal("0"), (
                    {"detail": "Your wallet balance doesn't cover this order. Please top up your wallet.",
                     "code": "wallet_insufficient",
                     "balance": str(wallet_avail), "amount_due": str(total)},
                    402,
                )

    use_wallet = ((requires_prepay and not cod_order) or use_wallet_flag is True) and linked_customer is not None
    wallet_deduction = Decimal("0")
    if use_wallet:
        available = Decimal(str(linked_customer.wallet_balance or "0"))
        wallet_deduction = min(available, total)
        if wallet_deduction <= Decimal("0"):
            use_wallet = False
            wallet_deduction = Decimal("0")
    if use_wallet and wallet_deduction > Decimal("0"):
        # Opt-in wallet spend (e.g. dine-in tab) while licence-off:
        # refuse cleanly here instead of debiting into a 500. Staff
        # orders are exempt above only from prepay; a wallet debit is
        # a wallet debit whoever placed it.
        from accounts.wallet_service import wallet_real_money_enabled
        if not wallet_real_money_enabled():
            return requires_prepay, cod_order, False, Decimal("0"), (
                {"detail": "Wallet payment is not available yet. Please pay at the restaurant.",
                 "code": "wallet_real_money_disabled",
                 "amount_due": str(total)},
                403,
            )
    return requires_prepay, cod_order, use_wallet, wallet_deduction, None


def resolve_available_dishes(slugs, *, now_local=None):
    """Return ``{slug: Dish}`` for the currently-orderable dishes among ``slugs`` (RISK STRUCT-1,
    slice 2 — item resolution).

    Filters to published + available dishes in a published, non-temporarily-disabled category, with
    the combo-component and option-group relations prefetched (the pipeline needs them downstream).
    A combo dish whose own row is available is ALSO dropped when a component makes it unmakeable
    (a 86'd or sold-out component) — mirroring the menu display so the server can't accept a combo
    the menu already hides. This is byte-identical in the storefront (``PlaceOrderView``) and
    marketplace (``MarketplacePlaceOrderView``) order paths. Schema-agnostic — it runs against
    whatever tenant schema the caller has already established (ambient for the storefront,
    ``schema_context`` for the marketplace). The caller compares the returned keys against ``slugs``
    to build its own ``items_unavailable`` response, keeping the DRF response contract in the view.

    ``now_local`` (M7): when a tenant-LOCAL tz-aware "now" is passed, a dish whose
    ``availability_schedule`` window is currently CLOSED is ALSO dropped — enforcing the
    time-limited-dish window at order time, not just hiding it in the menu display
    (``DishSerializer.get_is_schedule_available``). When ``None`` (the default) NO schedule
    filtering happens, so every existing caller / test stays byte-identical.
    """
    # Function-local import (codebase menu↔accounts cycle-avoidance convention) — also keeps the
    # order paths' existing `menu.models`-patching tests valid after this extraction.
    from menu.models import Dish
    from menu.visibility import CUSTOMER_VISIBLE_DISH_FILTER
    # Orderable = what the public menu SHOWS (menu.visibility — incl. the parent section's
    # published/paused flags, which a direct API call or stale menu could otherwise bypass)
    # AND available.
    resolved = {
        d.slug: d
        for d in Dish.objects.filter(
            slug__in=slugs,
            is_available=True,
            **CUSTOMER_VISIBLE_DISH_FILTER,
        )
        .select_related("category")
        .prefetch_related("combo_components__component", "option_groups__options")
    }
    # A combo's own row can pass the availability gate above yet still be unmakeable because a
    # component dish is 86'd (``is_available=False``) or a finite component is sold out. The menu
    # display already hides it (``MenuItemSerializer.get_combo_unavailable``) and the client blocks
    # it, but a stale PWA menu / a direct API call could still POST it. Drop it here with the SAME
    # predicate so the caller's existing ``slug not in dishes_map`` check rejects it as
    # ``items_unavailable`` — no view change, no drift between what the menu shows and what we accept.
    # The same reasoning applies to a time-limited dish outside its availability window (M7).
    return {
        slug: d
        for slug, d in resolved.items()
        if not _combo_component_unavailable(d) and not _dish_schedule_closed(d, now_local)
    }


def _combo_component_unavailable(dish) -> bool:
    """True when ``dish`` is a combo made unorderable by one of its components — ANY component with
    ``is_available=False`` or finite ``stock_qty <= 0``.

    Byte-for-byte the predicate of ``menu.serializers.MenuItemSerializer.get_combo_unavailable`` (the
    display flag the client blocks on), so the order path and the menu agree on what a combo's
    components make available. Relies on the ``combo_components__component`` prefetch done in
    ``resolve_available_dishes`` (adds no queries), and degrades to "available" on any error exactly
    as the display does, so it never rejects a combo the menu showed as orderable.
    """
    try:
        comps = dish.combo_components.all()
        if not comps:
            return False
        for cc in comps:
            comp = cc.component
            if not comp.is_available:
                return True
            if comp.stock_qty is not None and comp.stock_qty <= 0:
                return True
        return False
    except Exception:
        return False


def _dish_schedule_closed(dish, now_local) -> bool:
    """True when ``dish`` has a time-limited ``availability_schedule`` whose window is
    currently CLOSED at the tenant-local ``now_local`` — so the order path drops it exactly
    as the menu display (``DishSerializer.get_is_schedule_available``) hides it (M7).

    ``now_local is None`` → schedule filtering is OFF (returns False), keeping every caller
    that hasn't opted in byte-identical. Uses the SINGLE shared windowing rule
    (``schedule_window.day_time_window_open``) so the display and order-time verdicts can't
    drift. Reuses the already-loaded dish (no extra query) and degrades to "available"
    (returns False) on ANY error — a malformed schedule must never reject an otherwise
    orderable dish, mirroring ``_combo_component_unavailable``.
    """
    if now_local is None:
        return False  # opt-in only: no now_local → legacy behavior, no schedule gate
    try:
        schedule = getattr(dish, "availability_schedule", None)
        if not isinstance(schedule, dict):
            return False  # no (usable) schedule → always available by schedule
        from menu.schedule_window import day_time_window_open  # stdlib-only, no cycle
        return not day_time_window_open(
            schedule.get("days"),
            schedule.get("time_start"),
            schedule.get("time_end"),
            now_local=now_local,
        )
    except Exception:
        return False


def resolve_option_map(option_ids):
    """Return ``{id: DishOption}`` for ``option_ids`` with each option's ``dish`` select_related
    (RISK STRUCT-1, slice 2).

    The ``select_related("dish")`` is load-bearing security, not a perf nicety: both order paths bind
    every option to its dish and reject a foreign / cross-dish id, so a negative-``price_delta``
    option can't be smuggled onto a cheap dish to drive a wallet-prepaid total down (OPS-5f). Shared
    verbatim by both order paths.
    """
    from menu.models import DishOption  # function-local (see resolve_available_dishes)
    if not option_ids:
        return {}
    return {o.id: o for o in DishOption.objects.filter(id__in=option_ids).select_related("dish")}


def price_line_options(dish, option_ids, options_map, base_unit_price):
    """Bind + validate one order line's selected options and fold in their price (RISK
    STRUCT-1, slice 2 — per-item validation + line building).

    Given a dish, its ``base_unit_price`` (the caller's own happy-hour-adjusted unit price —
    passed in so each order path keeps its distinct happy-hour rule source and its
    ``effective_unit_price`` patch target), this centralizes the two security guards + the
    money math that were byte-identical in ``PlaceOrderView`` and ``MarketplacePlaceOrderView``:

    * **OPS-5f option binding** — every selected option id must resolve to a real option whose
      ``dish`` IS this dish. A foreign / cross-dish / unknown id can't be smuggled in to attach a
      negative ``price_delta`` to a cheap dish (the ``select_related("dish")`` that makes
      ``opt.dish`` cheap lives in `resolve_option_map`). Any invalid id → a ``stale_options`` error.
    * **B2 group-select** — ``OptionGroup.min_select`` / ``max_select`` enforced server-side (via
      `menu.views._validate_option_group_selections`, imported function-locally so its patch target
      and the menu↔accounts cycle-avoidance convention both hold).
    * **Pricing** — ``price_delta`` summed ONLY over the validated, dish-bound options, in selection
      order, and the per-option snapshot list built for the order-line record.

    Returns ``(unit_price, option_snapshots, error)`` where ``error`` is a ready-to-return DRF
    payload dict (the caller wraps it in ``Response(..., 400)``) for the first failing guard, or
    ``None`` on success — in which case ``unit_price`` = ``base_unit_price`` + Σ bound ``price_delta``
    and ``option_snapshots`` = ``[{"id","name","price_delta"}, ...]``.

    Behavior-identical to both former inline loops: the storefront interleaved the price-add with the
    binding loop but early-returned on any invalid id, so on success (all ids valid) the accumulated
    price and snapshot order match this bind-then-price form exactly.
    """
    from menu.views import _validate_option_group_selections  # function-local (cycle + patch target)

    invalid_option_ids = []
    bound_options = []
    # Next55 B carried: str(oid).isdigit() parsed Arabic-Indic
    # ids onto a real option (charging its price_delta), a
    # >4300-digit id crashed int(), and a string container was
    # read char-by-char. Strict list of bigint ids (ASCII digit
    # strings canonicalise); garbage refuses as stale_options.
    if option_ids is None:
        option_ids = []
    if not isinstance(option_ids, (list, tuple)):
        return None, None, {
            "detail": f"Some selected options are no longer valid for '{dish.name}'.",
            "code": "stale_options",
            "dish_slug": dish.slug,
            "invalid_option_ids": [
                option_ids[:64] if isinstance(option_ids, str)
                else option_ids],
        }
    # An option is selected or not — a repeated id ([5, 5]) must not charge its price_delta
    # twice, nor count twice against max_select. Dedupe, keeping selection order.
    _seen = set()
    for oid in option_ids:
        clean = None
        if isinstance(oid, bool):
            clean = None
        elif isinstance(oid, int) and 1 <= oid <= 2 ** 63 - 1:
            clean = oid
        elif isinstance(oid, str) and len(oid) <= 19 \
                and oid.isascii() and oid.isdigit() \
                and 1 <= int(oid) <= 2 ** 63 - 1:
            clean = int(oid)
        if clean is None:
            invalid_option_ids.append(
                oid[:64] if isinstance(oid, str) else oid)
            continue
        if clean in _seen:
            continue
        _seen.add(clean)
        opt = options_map.get(clean)
        opt_dish_slug = getattr(getattr(opt, "dish", None), "slug", None) if opt is not None else None
        if opt is None or opt_dish_slug != dish.slug:
            invalid_option_ids.append(oid)
            continue
        bound_options.append(opt)
    # Next58 B fresh: direct checkout caps option_ids at 25 per
    # line (OrderItemInputSerializer), but this shared helper --
    # the marketplace / staff-append lane -- folded an unbounded
    # distinct selection into the unit price + snapshot. Distinct
    # selections past 25 refuse; duplicates still dedupe above.
    if len(_seen) > 25:
        return None, None, {
            "detail": f"Some selected options are no longer valid for '{dish.name}'.",
            "code": "stale_options",
            "dish_slug": dish.slug,
            "invalid_option_ids": sorted(_seen)[25:50],
        }
    if invalid_option_ids:
        return None, None, {
            "detail": f"Some selected options are no longer valid for '{dish.name}'.",
            "code": "stale_options",
            "dish_slug": dish.slug,
            "invalid_option_ids": invalid_option_ids,
        }

    group_err = _validate_option_group_selections(dish, [opt.id for opt in bound_options])
    if group_err:
        return None, None, group_err

    unit_price = base_unit_price
    option_snapshots = []
    for opt in bound_options:
        unit_price += Decimal(str(opt.price_delta))
        option_snapshots.append({"id": opt.id, "name": opt.name, "price_delta": str(opt.price_delta)})
    return unit_price, option_snapshots, None


def deplete_stock(locked_dishes, stock_updates, pk_to_slug, comp_stock_agg, comp_pk_to_name):
    """Validate + decrement dish and combo-component stock under the caller's row locks
    (RISK STRUCT-1, slice 3 — stock depletion).

    MUST be called inside the caller's ``transaction.atomic()`` block, passing the
    ``select_for_update``-locked ``{pk: Dish}`` map (the lock + the ``_OutOfStock`` raise stay
    in the view, with the transaction). Returns the slug/name of the FIRST sold-out item —
    dish slug first, then component name — so the caller raises its own out-of-stock exception
    (which rolls the whole order back), or ``None`` after applying every decrement.

    Byte-identical to the former inline blocks in ``PlaceOrderView`` and
    ``MarketplacePlaceOrderView``, with ``raise _OutOfStock(x)`` replaced by ``return x`` at the
    seam. Equivalent because the caller re-raises inside the same atomic block: a short component
    (found after the dish decrements have run) still rolls those decrements back exactly as before.

    ``stock_updates``: list of ``(dish_pk, ordered_qty)``. ``comp_stock_agg``:
    ``{component_pk: total_qty}`` (already aggregated). ``pk_to_slug`` / ``comp_pk_to_name`` are the
    sold-out message sources. A decrement that reaches 0 also flips ``is_available=False`` +
    ``stock_auto_zeroed=True`` (the marker the 5am auto-reset cron uses to tell auto- from
    owner-zeroed dishes).
    """
    from menu.models import Dish  # function-local (cycle-avoidance + patch-target parity)

    # Dish stock: validate every combo-dish before decrementing any (parity with both views).
    for _pk, _ordered in stock_updates:
        _ld = locked_dishes.get(_pk)
        if _ld and _ld.stock_qty is not None and _ld.stock_qty < _ordered:
            return pk_to_slug.get(_pk, "")
    for _pk, _ordered in stock_updates:
        _ld = locked_dishes.get(_pk)
        if _ld and _ld.stock_qty is not None:
            _new = max(0, _ld.stock_qty - _ordered)
            _fields = {"stock_qty": _new}
            if _new == 0:
                _fields["is_available"] = False
                _fields["stock_auto_zeroed"] = True
            Dish.objects.filter(pk=_pk).update(**_fields)

    # Component stock: validate then decrement.
    for _cpk, _cqty in comp_stock_agg.items():
        _ld = locked_dishes.get(_cpk)
        if _ld and _ld.stock_qty is not None and _ld.stock_qty < _cqty:
            return comp_pk_to_name.get(_cpk, "")
    for _cpk, _cqty in comp_stock_agg.items():
        _ld = locked_dishes.get(_cpk)
        if _ld and _ld.stock_qty is not None:
            _cnew = max(0, _ld.stock_qty - _cqty)
            _cfields = {"stock_qty": _cnew}
            if _cnew == 0:
                _cfields["is_available"] = False
                _cfields["stock_auto_zeroed"] = True
            Dish.objects.filter(pk=_cpk).update(**_cfields)

    return None


def deplete_ingredients(order_items_data, dishes_map):
    """Deplete recipe-linked ingredient stock for a placed order (RISK STRUCT-1, slice 3b —
    B3 Phase 2). Byte-identical in both order paths; MUST run inside the caller's atomic block.

    Aggregates ordered qty per dish (integer pks only), then for every ``RecipeLine`` on those
    dishes decrements ``Ingredient.stock_quantity`` by ``recipe_qty × ordered_qty`` via an ``F()``
    update. Negative stock is allowed by design (it flags variance / under-stocking for the owner);
    no exceptions — a recipe/ingredient issue never blocks checkout.
    """
    from django.db.models import F  # function-local
    from menu.models import Ingredient, RecipeLine

    _dish_qty_map = {}
    for _item_d in order_items_data:
        _d = dishes_map[_item_d["dish_slug"]]
        if isinstance(_d.pk, int):
            _dish_qty_map[_d.pk] = _dish_qty_map.get(_d.pk, 0) + _item_d["qty"]
    if not _dish_qty_map:
        return
    _recipe_lines = RecipeLine.objects.filter(
        dish_id__in=list(_dish_qty_map.keys())
    ).only("dish_id", "ingredient_id", "quantity")
    _ing_depletion = {}
    for _rl in _recipe_lines:
        _delta = _rl.quantity * _dish_qty_map[_rl.dish_id]
        _ing_depletion[_rl.ingredient_id] = _ing_depletion.get(_rl.ingredient_id, Decimal("0")) + _delta
    for _ing_pk, _delta in _ing_depletion.items():
        Ingredient.objects.filter(pk=_ing_pk).update(stock_quantity=F("stock_quantity") - _delta)


def restock_ingredients(dish_qty_map):
    """Return recipe-linked ingredient stock for cancelled/voided items (gap-hunt
    2026-11-22, R P1-1). Mirror of deplete_ingredients with the sign flipped: for
    every ``RecipeLine`` on the given dishes, increments ``Ingredient.stock_quantity``
    by ``recipe_qty x ordered_qty`` via an ``F()`` update. MUST run inside the caller's
    atomic block. Only TOP-LEVEL dishes belong here -- combo components' ingredients
    were never depleted at placement (deplete_ingredients sees only order_items_data),
    so component pks must NOT be passed in, or stock would be over-credited.
    """
    from django.db.models import F  # function-local
    from menu.models import Ingredient, RecipeLine

    if not dish_qty_map:
        return
    _recipe_lines = RecipeLine.objects.filter(
        dish_id__in=list(dish_qty_map.keys())
    ).only("dish_id", "ingredient_id", "quantity")
    _ing_restock = {}
    for _rl in _recipe_lines:
        _delta = _rl.quantity * dish_qty_map[_rl.dish_id]
        _ing_restock[_rl.ingredient_id] = _ing_restock.get(_rl.ingredient_id, Decimal("0")) + _delta
    for _ing_pk, _delta in _ing_restock.items():
        Ingredient.objects.filter(pk=_ing_pk).update(stock_quantity=F("stock_quantity") + _delta)


class BranchUnavailableError(ValueError):
    """Raised by resolve_order_branch when the order cannot be stamped to an
    ACTIVE branch (R6-17 explicit slug; R7-18 table chain / no active branch
    at all). Callers map it to a 400 ``branch_unavailable`` — silently
    substituting another branch (or stamping to a closed one) would fulfil
    the order at a location the customer did not choose."""


def resolve_order_branch(*, table_slug=None, branch_slug=None):
    """Multi-branch (Phase 3): decide which Branch a new order belongs to.

    Precedence: the explicit branch slug (storefront picker selection,
    decision D3) → the dine-in table's section's branch → the tenant's
    default branch → the first ACTIVE branch (defensive; the backfill
    guarantees a default exists). An INACTIVE branch is unavailable on
    every chain (R7-18): the table chain raises when the section's branch
    is inactive, and the default/fallback chains filter is_active=True.
    Returns None only when the tenant has no branches at all — callers
    treat None as "unstamped", never as an error. Raises
    BranchUnavailableError when an explicit branch_slug matches no ACTIVE
    branch, when the table yields no branch or its branch is inactive, or when branches exist
    but none is active: only a MISSING slug falls through silently to
    the table/default chain.
    """
    from .models import Branch, TableLink

    if branch_slug:
        branch = Branch.objects.filter(slug=branch_slug, is_active=True).first()
        if branch is not None:
            return branch
        # R6-17: an explicit slug that names no active branch is an error,
        # not "no preference". Falling back to the default would cook the
        # order at a location the customer did not choose, with no signal.
        raise BranchUnavailableError(branch_slug)
    if table_slug:
        link = (
            TableLink.objects.filter(slug=table_slug)
            .select_related("section__branch")
            .first()
        )
        if link is not None:
            # R8-31: the caller asked for a specific table, so a link
            # that yields no branch (no section, or a section with no
            # branch) is an error, not "no preference" — falling
            # through would cook the order at the default branch with
            # no signal. A missing link (unknown slug) still falls
            # through to the default chain as today.
            if link.section_id is None:
                raise BranchUnavailableError(table_slug)
            branch = getattr(link.section, "branch", None)
            if branch is None:
                raise BranchUnavailableError(table_slug)
            # R7-18: an inactive branch is unavailable, not a silent
            # fallback — a QR order at a closed location's table must
            # 400, not cook at the closed branch.
            if not branch.is_active:
                raise BranchUnavailableError(branch.slug)
            return branch
    # R7-18: the default chain and the fallback both consider ACTIVE
    # branches only — a deactivated default must not keep receiving
    # orders through either chain.
    branch = Branch.objects.filter(is_default=True, is_active=True).first()
    if branch is not None:
        return branch
    branch = Branch.objects.filter(is_active=True).order_by("sort_order", "id").first()
    if branch is not None:
        return branch
    # No ACTIVE branch exists at all. If the tenant has branches they are
    # all closed — the order cannot be fulfilled anywhere, so this is a
    # 400 (branch_unavailable), not an unstamped order at a closed
    # location. A tenant with NO branches at all keeps the legacy None
    # (unstamped, never an error — the backfill guarantees a branch, so
    # this is defensive only).
    if Branch.objects.exists():
        raise BranchUnavailableError("no-active-branch")
    return None


def _idem_bad_repr(value) -> str:
    # Next42 B carried: bad-lane formatting repr()d the garbage, so a
    # >4300-digit int in a text/money/token/container lane crashed
    # the fingerprint (computed before the replay try-block, a 500)
    # exactly like the next41 int lanes. Never repr blindly.
    try:
        return repr(value)
    except Exception:
        return f"{type(value).__name__}:huge"


def _idem_norm_int(value, default=0):
    # Next36 B fresh: int() truncated a float lane (qty 1.9 -> 1,
    # redeem 0.9 -> 0) and bool read as the default, so a replay
    # with a changed garbage lane fingerprinted as the clean order.
    # Garbage fingerprints as a distinct negative sentinel (option
    # ids filter >= 0, so it can never join a clean set); integral
    # floats / digit strings keep matching their int spelling.
    if isinstance(value, bool) or isinstance(value, (list, tuple, dict)):
        return -1_000_000 - _idem_bad_lane_hash(value)
    # Next41 B fresh: int lanes crashed the fingerprint (computed
    # before the replay try-block, so a 500) -- Decimal
    # NaN/Infinity raised in to_integral_value/int(), a
    # >4300-digit qty string raised in int(), a huge int raised
    # in json.dumps. Anything beyond a sane lane bound is
    # garbage-distinct; clean qty/seat/course/option/redeem
    # values are far inside it.
    if isinstance(value, int) and abs(value) > 10 ** 15:
        return -1_000_000 - _idem_bad_lane_hash(value)
    if isinstance(value, float):
        if value.is_integer() and abs(value) <= 10 ** 15:
            return int(value)
        return -1_000_000 - _idem_bad_lane_hash(value)
    # Next39 B fresh: a garbage string ("abc", "1.5") fell back to
    # the lane default, so qty="abc" fingerprinted as qty=1 and a
    # same-key replay returned the first order. Only a clean digit
    # string (or int / integral float above) matches its int.
    if value is None or value == "":
        return default
    if isinstance(value, str):
        _raw = value.strip()
        # Next72 B fresh: \d matches Arabic-Indic/fullwidth
        # digits and int() converts them, so qty="١" fingerprinted
        # as qty=1. ASCII digits only; respelled text is garbage.
        if not re.fullmatch(r"[+-]?[0-9]+", _raw) or len(
                _raw.lstrip("+-")) > 15:
            return -1_000_000 - _idem_bad_lane_hash(value)
        return int(_raw)
    if isinstance(value, Decimal):
        if (value.is_finite() and abs(value) <= 10 ** 15
                and value == value.to_integral_value()):
            return int(value)
        return -1_000_000 - _idem_bad_lane_hash(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1_000_000 - _idem_bad_lane_hash(value)


def _idem_bad_lane_hash(value) -> int:
    try:
        raw = repr(value)
    except Exception:
        # Next41 B fresh: repr() of a >4300-digit int raises.
        raw = f"{type(value).__name__}:huge"
    return int(hashlib.sha256(
        raw.encode("utf-8", "surrogatepass")).hexdigest()[:8], 16)


def _idem_norm_money(value) -> str:
    # Next36 B fresh: quantize() collapsed a sub-cent tip lane onto
    # the clean amount (10.015 -> "10.02"), so a same-key replay
    # with a refusable tip returned the first order. Sub-cent /
    # bool / list / non-finite fingerprints distinctly; clean
    # respellings (10, "10.00", "10.020") still match.
    if value is None or value == "":
        return "0.00"
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        return f"bad:{_idem_bad_repr(value)}"
    # Next71 B fresh: Decimal(str(...)) collapsed respelled string
    # money -- underscore (1_0), exponent (1e1), Arabic-Indic/
    # fullwidth digits -- onto the clean amount, so a same-key
    # replay with a refusable respelled tip returned the first
    # order. Respelled text fingerprints distinctly; plain
    # spellings and JSON numbers still match.
    if isinstance(value, str):
        _text = value.strip()
        _body = _text[1:] if _text[:1] in "+-" else _text
        if not _text.isascii() or _body.count(".") > 1 \
                or not _body.replace(".", "", 1).isdigit():
            return f"bad:{_idem_bad_repr(value)}"
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount != amount.quantize(
                Decimal("0.01")):
            return f"bad:{_idem_bad_repr(value)}"
        return str(amount.quantize(Decimal("0.01")))
    except Exception:
        return f"bad:{_idem_bad_repr(value)}"


def _idem_norm_text(value) -> str:
    # Next37 B fresh: str() collapsed garbage text lanes onto clean
    # ones (customer_name 123 == "123"), so a same-key replay with a
    # changed non-string lane returned the first order. Non-string
    # lanes fingerprint distinctly; case/whitespace respellings of
    # real text still match.
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    return re.sub(r"\s+", " ", value).strip().lower()


def _idem_norm_code(value) -> str:
    # Next43 B fresh: promo_code fingerprinted through the generic
    # text norm, which collapses internal whitespace runs, while
    # checkout's strict_promo_code preserves them -- "SAVE  10" /
    # "SAVE\t10" replayed the "SAVE 10" order. Strip+upper only,
    # exactly the checkout normalisation.
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    return value.strip().upper()


def _idem_norm_choice(value, *, absorb_case=False) -> str:
    # Next44 B carried: fulfillment_type / locale fingerprinted
    # through the generic text norm (lower-case + whitespace
    # collapse) while direct checkout's ChoiceFields are exact --
    # "PICKUP" / "EN" are refused there, yet a same-key replay
    # merged onto the clean order. Strip only; case is part of the
    # lane. The marketplace lane lower-cases fulfillment_type
    # before use, so it absorbs case there (absorb_case).
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    raw = value.strip()
    return raw.lower() if absorb_case else raw


def _idem_norm_slug(value) -> str:
    # Next41 B fresh: item/branch slugs fingerprinted lower-cased
    # while checkout resolves them exact-case (slug="TAGINE" is
    # items_unavailable, branch="MAIN" branch_unavailable), so a
    # case-changed replay returned the first order. Strip only;
    # case is part of the lane. (table_slug stays lower-cased:
    # its serializer lower-cases before lookup.)
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    return value.strip()


def _idem_norm_url(value) -> str:
    # Next42 B fresh: delivery_location_url lower-cased through the
    # generic text norm while checkout stores it verbatim and URL
    # paths/queries are case-sensitive -- a case-changed map pin
    # replayed the first order. Scheme/host respellings still match.
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    raw = value.strip()
    if not raw:
        return ""
    from urllib.parse import urlsplit, urlunsplit
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    if not parts.scheme or not parts.netloc:
        return raw
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(),
                       parts.path, parts.query, parts.fragment))


def _idem_norm_phone(value) -> str:
    # Next38 B carried: str() collapsed a numeric phone (612345678)
    # and a list phone onto the clean digit string, so a same-key
    # replay with a changed garbage phone returned the first order.
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    # Next41 B fresh: letter garbage digit-stripped onto missing
    # ("abc" -> "") or the clean phone ("+212612345678x"), while
    # checkout refuses it -- a same-key replay returned the first
    # order. Only the serializer's phone alphabet respells clean.
    if not re.fullmatch(r"[0-9+\-\s()]+", value.strip()) or (
            value.strip().count("+") > 1
            or ("+" in value.strip() and not value.strip().startswith("+"))):
        return f"bad:{_idem_bad_repr(value)}"
    # Next43 B carried: last-9-digits collapsed country codes, so a
    # same-key replay with +33 instead of +212 (same national
    # digits) returned the first order. Canonicalise to full
    # international digits: Moroccan trunk/bare/country respellings
    # of one number still match, another country code does not.
    raw = value.strip()
    digits = re.sub(r"\D", "", raw)
    if digits in ("0", "00"):
        return digits
    if raw.startswith("+"):
        return digits
    if digits.startswith("00"):
        return digits[2:]
    if digits.startswith("0"):
        return "212" + digits[1:]
    if digits.startswith("212") and len(digits) == 12:
        return digits
    if len(digits) == 9:
        return "212" + digits
    return digits


def _idem_norm_coord(value) -> str:
    """Coordinate spelling absorbed (33.5 == "33.500000"); a moved pin
    is a different dropoff and must change the fingerprint (next7-B)."""
    # Next38 B carried: a list/bool coord str()-collapsed onto its
    # repr string and a non-finite float onto "inf"; garbage coords
    # fingerprint distinctly, numeric spellings still match.
    if value is None or value == "":
        return ""
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        return f"bad:{_idem_bad_repr(value)}"
    # Next72 B fresh: Decimal(str(...)) collapsed respelled string
    # coords -- exponent (3.35e1), underscore (33_5), Arabic-Indic/
    # fullwidth digits -- onto the clean pin, so a same-key replay
    # with a refusable respelled pin returned the first order.
    # Respelled text fingerprints distinctly; plain spellings and
    # JSON numbers still match.
    if isinstance(value, str):
        _text = value.strip()
        _body = _text[1:] if _text[:1] in "+-" else _text
        if not _text.isascii() or _body.count(".") > 1 \
                or not _body.replace(".", "", 1).isdigit():
            return f"bad:{_idem_bad_repr(value)}"
    try:
        coord = Decimal(str(value).strip())
    except Exception:
        return f"bad:{_idem_bad_repr(value)}"
    if not coord.is_finite():
        return f"bad:{_idem_bad_repr(value)}"
    try:
        return str(coord.quantize(Decimal("0.000001")))
    except Exception:
        # Next40 B fresh: a huge-exponent coord ("1e999") is finite
        # but quantize raised InvalidOperation, crashing checkout.
        return f"bad:{_idem_bad_repr(value)}"


def _idem_mkt_coord(value, lo, hi) -> str:
    # Next51 B fresh: the marketplace lane parses coords through
    # _parse_coord -- out-of-range / garbage / bool / container /
    # non-finite absorb to None (no pin stored) -- yet each
    # spelling fingerprinted distinct, false-mismatching a retry.
    # Canonicalise exactly that absorb; valid pins keep the norm.
    if value is None or isinstance(value, bool):
        return ""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return ""
    if parsed != parsed or parsed in (float("inf"), float("-inf")) \
            or not lo <= parsed <= hi:
        return ""
    # Next72 B: canonicalise the float _parse_coord would store, so
    # the marketplace absorb lane keeps matching respelled pins.
    return _idem_norm_coord(parsed)


def _idem_norm_token(value) -> str:
    """Hash a bearer-ish token before it enters the canonical blob:
    the fingerprint only needs equality, never the raw token."""
    # Next38 B carried: a numeric token (123) hashed as the string
    # "123", collapsing onto the real participant token lane.
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    raw = value.strip()
    return hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw else ""


def _idem_norm_schedule(value) -> str:
    # Next38 B carried: a numeric/list scheduled_for str()-collapsed
    # onto its digit/repr string spelling.
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    raw = value.strip()
    if not raw:
        return ""
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt_timezone.utc)
    return parsed.astimezone(_dt_timezone.utc).isoformat()


def _idem_norm_bool(value):
    # Next40 B carried: guest_cod/promo_opt_out fingerprinted
    # "true"/"1"/1 as True while checkout is `is True` only, so a
    # same-key replay with a garbage bool returned the first order.
    # Only a real True is on; garbage is distinct from on and off.
    if value is True:
        return True
    if value is None or value is False:
        return False
    return f"bad:{_idem_bad_repr(value)}"


def _idem_mkt_text(value, limit) -> str:
    # Next47 B carried: the marketplace lane strict-text truncates
    # (strip()[:limit]) before use, so a retry differing only past
    # the truncation point placed the identical order yet
    # false-mismatched. Truncate exactly like the lane, then the
    # generic text norm; garbage types the lane refuses stay
    # distinct through that norm.
    if isinstance(value, str):
        return _idem_norm_text(value.strip()[:limit])
    return _idem_norm_text(value)


def _idem_mkt_qty(entry) -> int:
    # Next47 B carried: marketplace qty is max(1, min(99, int(qty)))
    # -- 1.9/True read as 1, 100 as 99 -- while the fingerprint kept
    # each spelling distinct (and a refused spelling, qty="x"/None,
    # must never replay the clean order). Model int()+clamp
    # exactly; unparseable/container qty is garbage-distinct.
    if "qty" not in entry:
        return 1
    value = entry.get("qty")
    if isinstance(value, (list, tuple, dict)):
        return -1_000_000 - _idem_bad_lane_hash(value)
    try:
        qty = int(value)
    except (TypeError, ValueError, OverflowError):
        return -1_000_000 - _idem_bad_lane_hash(value)
    return max(1, min(99, qty))


def _idem_mkt_option_ids(raw_options):
    # Next47 B carried: marketplace option ids must be digit-shaped
    # (str(oid).isdigit() in price_line_options) or the lane refuses
    # stale_options -- yet -1 filtered out, 5.0/"+5"/" 5" collapsed
    # onto [5]/[], so a refused replay returned the clean order.
    # Digit ints / digit strings canonicalise; anything else is
    # garbage-distinct.
    option_ids = set()
    for oid in raw_options:
        if isinstance(oid, bool):
            option_ids.add(-1_000_000 - _idem_bad_lane_hash(oid))
        elif isinstance(oid, int) and oid >= 0 and oid <= 10 ** 15:
            option_ids.add(oid)
        elif isinstance(oid, str) and oid.isdigit() \
                and len(oid) <= 15:
            option_ids.add(int(oid))
        else:
            option_ids.add(-1_000_000 - _idem_bad_lane_hash(oid))
    return sorted(option_ids)


def _idem_norm_branch(value) -> str:
    # Next48 B carried: both lanes resolve the branch through
    # ``data.get("branch") or ""``, so falsy garbage (0/False/[]/{})
    # reads as no branch (the default) yet fingerprinted distinct
    # and false-mismatched a retry; a truthy container crashes
    # resolution into an unstamped order, one canonical lane
    # distinct from the default. Real slugs keep the strip/exact
    # case spelling; garbage scalars name no active branch.
    if not value:
        return ""
    if isinstance(value, (list, tuple, dict, set)):
        return "bad:branch-unstamped"
    return _idem_norm_slug(value)


def _idem_mkt_item_slug(entry) -> str:
    # Next48 B carried: the marketplace lane reads an item's slug
    # exactly -- no dish_slug fallback, no strip -- and refuses a
    # missing/padded slug, yet the fingerprint fell back and
    # stripped, so such a replay returned the clean order. Exact
    # text only; anything else is garbage-distinct.
    value = entry.get("slug")
    if isinstance(value, str) and value and value == value.strip():
        return value
    return f"bad:{_idem_bad_repr(value)}"


def _idem_mkt_url(value) -> str:
    # Next48 B carried: the marketplace lane stores the location
    # URL only when the stripped/truncated text starts with a
    # lowercase http:// or https:// -- anything else (javascript:,
    # ftp:, protocol-relative, an uppercase scheme) is stored "",
    # yet fingerprinted distinct and false-mismatched a retry.
    # Garbage types strict-text refuses stay distinct.
    if value is None:
        return ""
    if not isinstance(value, str):
        return f"bad:{_idem_bad_repr(value)}"
    raw = value.strip()[:500]
    if not raw.startswith(("http://", "https://")):
        return ""
    return _idem_norm_url(raw)


def _idem_mkt_guest_cod(value) -> bool:
    # Next49 B fresh: next40 modelled guest_cod as direct
    # checkout's ``is True`` only, but the marketplace lane
    # accepts True/"true"/"1"/1 as COD intent and reads every
    # other spelling as no intent -- yet the fingerprint kept
    # the accepted spellings garbage-distinct from True and the
    # refused spellings distinct from off, so a same-key retry
    # respelling the intent false-mismatched. Canonicalise
    # exactly the marketplace lane (numeric 1.0/Decimal(1) match
    # the lane's ``in (True, "true", "1", 1)`` equality too).
    if value is True or value in ("true", "1"):
        return True
    return (isinstance(value, (int, float, Decimal))
            and not isinstance(value, bool) and value == 1)


def checkout_idempotency_fingerprint(data, *, customer_id=None,
                                     source="direct") -> str:
    """Canonical fingerprint of a checkout request (next6-B).

    Checkout idempotency replay was lane-blind: the same key with a
    changed cart / customer / channel returned the first order (and,
    on the direct lane, its tracking token). The fingerprint is
    stamped on the order at placement (Order.idempotency_fingerprint)
    and a replay whose canonical request differs is refused as
    idempotency_mismatch instead of silently returning another
    checkout's order. Canonicalisation absorbs the harmless retry
    variations (item order, qty "1" vs 1, tip "10" vs "10.00",
    scheduled_for offset spelling, option-id repeats the pricing
    helper dedupes); anything that changes what the kitchen makes,
    who pays, where it goes or what it costs changes the hash.
    """
    data = data if isinstance(data, dict) else {}
    items = []
    # Next38 B fresh: the items container was iterated blindly --
    # items="ab" fingerprinted as two char entries, a dict as its
    # keys, an int crashed; option_ids="12" read as options {1, 2}
    # and option_ids=5 crashed. Non-list containers and non-dict
    # entries fingerprint distinctly instead.
    _raw_items = data.get("items")
    if _raw_items is not None and not isinstance(_raw_items, (list, tuple)):
        items.append([f"bad:{_idem_bad_repr(_raw_items)}"])
        _raw_items = []
    for entry in _raw_items or []:
        if not isinstance(entry, dict):
            items.append([f"bad:{_idem_bad_repr(entry)}"])
            continue
        _raw_options = entry.get("option_ids")
        if _raw_options is None:
            option_ids = []
        elif source == "marketplace" and isinstance(
                _raw_options, (list, tuple)):
            option_ids = _idem_mkt_option_ids(_raw_options)
        elif isinstance(_raw_options, (list, tuple)):
            # Next39 B: keep the garbage sentinel (<= -1_000_000) so
            # option_ids=[3, "x"] does not collapse onto [3]; clean
            # negative ids stay filtered as before.
            option_ids = sorted({
                _idem_norm_int(o, -1) for o in _raw_options
                if _idem_norm_int(o, -1) >= 0
                or _idem_norm_int(o, -1) <= -1_000_000
            })
        else:
            option_ids = f"bad:{_idem_bad_repr(_raw_options)}"
        # Next40 B fresh: a falsy garbage slug (0/False/[]/{}) fell
        # through to dish_slug and collapsed onto the clean entry.
        _slug_raw = entry.get("slug")
        if _slug_raw is None or _slug_raw == "":
            _slug_raw = entry.get("dish_slug")
        items.append([
            # Next48 B carried: marketplace slug is exact (see
            # _idem_mkt_item_slug); direct keeps fallback/strip.
            _idem_mkt_item_slug(entry) if source == "marketplace"
            else _idem_norm_slug(_slug_raw),
            # Next47 B carried: marketplace qty int()+clamp and item
            # note str()-coerce+truncate at 120, exactly the lane.
            _idem_mkt_qty(entry) if source == "marketplace"
            else _idem_norm_int(entry.get("qty"), 1),
            option_ids,
            _idem_norm_text(str(entry.get("note") or "")[:120])
            if source == "marketplace"
            else _idem_norm_text(entry.get("note")),
            # Next46 B fresh: the marketplace lane never reads an
            # item's seat / course (course is snapshotted from the
            # category), yet both fingerprinted distinct there, so
            # a same-key retry respelling either false-mismatched.
            0 if source == "marketplace"
            else _idem_norm_int(entry.get("seat"), 0),
            # Next39 B fresh: course "1"/True/1.0/list collapsed
            # onto missing (None); garbage fingerprints distinctly.
            None if source == "marketplace"
            else (entry.get("course")
                  if isinstance(entry.get("course"), int)
                  and not isinstance(entry.get("course"), bool)
                  and abs(entry.get("course")) <= 10 ** 15
                  else (None if entry.get("course") is None
                        else f"bad:{_idem_bad_repr(entry.get('course'))}")),
        ])
    items.sort(key=lambda row: json.dumps(row, sort_keys=True))
    # Next45 B carried+fresh: canonicalise exactly what each lane
    # does with fulfillment_type / locale. Marketplace falls back
    # to pickup for an unknown/blank fulfillment and ignores locale
    # entirely; direct ``ary`` writes the Arabic message like
    # ``ar``; a direct table_slug forces fulfillment_type=table
    # whatever the client sent. Garbage types stay distinct (the
    # lanes refuse them, so they must never replay a clean order).
    _fulfillment = _idem_norm_choice(
        data.get("fulfillment_type"),
        absorb_case=(source == "marketplace"))
    _locale = _idem_norm_choice(data.get("locale"))
    if source == "marketplace":
        if isinstance(data.get("fulfillment_type"), str) or \
                data.get("fulfillment_type") is None:
            if _fulfillment not in ("pickup", "delivery"):
                _fulfillment = "pickup"
        _locale = ""
    else:
        if _locale == "ary":
            _locale = "ar"
        _table_slug_raw = data.get("table_slug")
        if isinstance(_table_slug_raw, str) and re.fullmatch(
                r"[-a-zA-Z0-9_]+", _table_slug_raw.strip()) and \
                not _fulfillment.startswith("bad:"):
            _fulfillment = "table"
    # Next46 B fresh: the marketplace lane never reads table_slug /
    # table_label / promo_code / participant_token / fired_course /
    # promo_opt_out (no table context, no promo-code entry, promos
    # auto-apply), yet each fingerprinted distinct there -- a
    # same-key retry respelling any of them false-mismatched
    # instead of replaying, the next45 locale failure. Canonicalise
    # exactly what the lane ignores; direct reads them all.
    _mkt = source == "marketplace"

    def _lane_text(key, limit):
        # Next47 B carried: marketplace strict-text limits (see
        # _idem_mkt_text); direct reads the full text.
        if _mkt:
            return _idem_mkt_text(data.get(key), limit)
        return _idem_norm_text(data.get(key))

    canonical = {
        "source": str(source or "direct"),
        "customer_id": customer_id or None,
        "restaurant": _lane_text("restaurant", 200),
        "items": items,
        "fulfillment_type": _fulfillment,
        "table_slug": "" if _mkt
        else _idem_norm_text(data.get("table_slug")),
        "branch": _idem_norm_branch(data.get("branch")),
        "customer_name": _lane_text("customer_name", 80),
        "customer_phone": _idem_norm_phone(
            data.get("customer_phone").strip()[:30]
            if _mkt and isinstance(data.get("customer_phone"), str)
            else data.get("customer_phone")),
        "delivery_address": _lane_text("delivery_address", 180),
        # Next49 B fresh: a falsy scheduled_for (0/False/[]/{})
        # is no schedule in the marketplace lane (``if
        # _sched_raw:``) yet fingerprinted distinct and
        # false-mismatched a retry; direct's serializer refuses
        # it, so it stays distinct there.
        "scheduled_for": (
            "" if _mkt and not data.get("scheduled_for")
            else _idem_norm_schedule(data.get("scheduled_for"))),
        "payment_method": _lane_text("payment_method", 30),
        # Next50 B carried: marketplace guest_cod intent needs a
        # guest -- signed-in it is ignored by the lane yet
        # fingerprinted, false-mismatching a respelled retry.
        "guest_cod": (
            False if _mkt and customer_id
            else _idem_mkt_guest_cod(data.get("guest_cod")) if _mkt
            else _idem_norm_bool(data.get("guest_cod"))),
        # Next15 B: only a real True is wallet-on; "false"/1/list
        # fingerprint as off (and are refused at checkout).
        # Next50 B carried: a guest's marketplace use_wallet is
        # ignored (``is True and linked is not None``) yet True
        # fingerprinted distinct from off.
        "use_wallet": (
            False if _mkt and not customer_id
            else data.get("use_wallet") is True),
        "tip_amount": _idem_norm_money(data.get("tip_amount")),
        # Next37 B carried: numeric promo fingerprinted as digit code.
        "promo_code": "" if _mkt
        else _idem_norm_code(data.get("promo_code")),
        "redeem_points": _idem_norm_int(data.get("redeem_points"), 0),
        # next7-B: dropoff / attribution fields the first fingerprint
        # missed -- same key with a moved pin, a different landmark or
        # another table participant replayed the first order (driver
        # sent to the old pin, round owned by the wrong phone).
        "customer_note": _lane_text("customer_note", 300),
        "table_label": "" if _mkt
        else _idem_norm_text(data.get("table_label")),
        "delivery_quarter": _lane_text("delivery_quarter", 120),
        "delivery_landmark": _lane_text("delivery_landmark", 200),
        "delivery_floor": _lane_text("delivery_floor", 60),
        "delivery_instructions": _lane_text(
            "delivery_instructions", 300),
        "delivery_location_url": (
            _idem_mkt_url(data.get("delivery_location_url"))
            if _mkt
            else _idem_norm_url(data.get("delivery_location_url"))),
        "delivery_lat": (
            _idem_mkt_coord(data.get("delivery_lat"), -90, 90)
            if _mkt else _idem_norm_coord(data.get("delivery_lat"))),
        "delivery_lng": (
            _idem_mkt_coord(data.get("delivery_lng"), -180, 180)
            if _mkt else _idem_norm_coord(data.get("delivery_lng"))),
        "locale": _locale,
        "promo_opt_out": False if _mkt
        else _idem_norm_bool(data.get("promo_opt_out")),
        "fired_course": None if _mkt else (
            _idem_norm_int(data.get("fired_course"), 0)
            if data.get("fired_course") is not None else None),
        "participant_token": "" if _mkt
        else _idem_norm_token(data.get("participant_token")),
    }
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def checkout_replay_mismatch(existing, fingerprint, *, customer_id=None,
                             phone="", fulfillment_type="") -> bool:
    """True when a replay must be refused (next6-B).

    Fingerprinted orders compare hashes exactly. Legacy orders
    (placed before the stamp, fingerprint blank) fall back to the
    lane fields that cannot drift after placement: a signed order
    never replays to a guest or another account, and a supplied
    contact phone / fulfillment type that contradicts the stored
    order refuses. Missing request fields stay unknown (the stale-
    body retry contract), and non-string stored values (mock
    harnesses) read as unknown rather than mismatch.
    """
    stored = getattr(existing, "idempotency_fingerprint", "")
    if isinstance(stored, str) and stored:
        return stored != fingerprint
    existing_customer = getattr(existing, "customer_id", None)
    if isinstance(existing_customer, int)             and not isinstance(existing_customer, bool):
        if not customer_id or int(customer_id) != existing_customer:
            return True
    elif customer_id and existing_customer is None:
        # Guest order, signed replay: a different lane than placement.
        # (Staff-preview orders also land customer-less; a signed
        # customer replaying a staff key is refused, staff retry with
        # no linked customer still replays.)
        return True
    existing_phone = getattr(existing, "customer_phone", "")
    if isinstance(existing_phone, str) and existing_phone and phone:
        if _idem_norm_phone(existing_phone) != _idem_norm_phone(phone):
            return True
    existing_fulfillment = getattr(existing, "fulfillment_type", "")
    if isinstance(existing_fulfillment, str) and existing_fulfillment             and fulfillment_type:
        if _idem_norm_text(existing_fulfillment) !=                 _idem_norm_text(fulfillment_type):
            return True
    return False
