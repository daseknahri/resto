"""
Tests for promotion-related views:
  - OwnerPromotionListCreateView  GET/POST /api/owner/promotions/
  - OwnerPromotionDetailView      GET/PATCH/DELETE /api/owner/promotions/<id>/
  - PromoCodeCheckView            GET /api/promo-code-check/?code=XXX

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.views import OwnerPromotionDetailView, OwnerPromotionListCreateView, PromoCodeCheckView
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


def _tenant(tenant_id=1):
    return SimpleNamespace(id=tenant_id)


def _make_promo(promo_id=1, name="Happy Hour", promo_type="percentage",
                discount_value="10.00", min_order_amount="0.00",
                is_active=True, max_uses=None, use_count=0, code="HAPPY",
                is_platform_flash=False):
    p = MagicMock()
    p.id = promo_id
    p.name = name
    p.description = ""
    p.promo_type = promo_type
    p.discount_value = Decimal(discount_value)
    p.min_order_amount = Decimal(min_order_amount)
    p.days = []
    p.time_start = ""
    p.time_end = ""
    p.active_from = None
    p.active_until = None
    p.is_active = is_active
    p.max_uses = max_uses
    p.use_count = use_count
    p.is_platform_flash = is_platform_flash
    p.code = code
    p.created_at = MagicMock()
    p.created_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"
    return p


# ── OwnerPromotionListCreateView ──────────────────────────────────────────────

class OwnerPromotionListCreateViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerPromotionListCreateView.as_view()

    def _get(self, user=None, tenant=None):
        req = self.factory.get("/api/owner/promotions/")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def _post(self, data, user=None, tenant=None):
        req = self.factory.post("/api/owner/promotions/", data, format="json")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    # ── Auth ──────────────────────────────────────────────────────────────────

    def test_get_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_post_outsider_returns_403(self):
        resp = self._post({"name": "Test"}, user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    # ── GET list ──────────────────────────────────────────────────────────────

    @patch("menu.views.Promotion.objects")
    def test_get_returns_list(self, mock_promo_objs):
        promo = _make_promo()
        mock_promo_objs.all.return_value = [promo]

        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsInstance(resp.data, list)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["name"], "Happy Hour")

    @patch("menu.views.Promotion.objects")
    def test_get_empty_list(self, mock_promo_objs):
        mock_promo_objs.all.return_value = []
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data, [])

    # ── POST validation ───────────────────────────────────────────────────────

    def test_post_missing_name_returns_400(self):
        resp = self._post({"promo_type": "percentage", "discount_value": "10"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "missing_name")

    def test_post_invalid_promo_type_returns_400(self):
        resp = self._post({"name": "Deal", "promo_type": "bogus"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_type")

    # ── POST happy path ───────────────────────────────────────────────────────

    @patch("menu.views.Promotion.objects")
    def test_post_creates_promotion_and_returns_201(self, mock_promo_objs):
        promo = _make_promo(name="Lunch Deal", promo_type="fixed",
                            discount_value="5.00", code="LUNCH")
        mock_promo_objs.create.return_value = promo
        # No other active promo shares this code (B3 duplicate-code guard).
        mock_promo_objs.filter.return_value.exists.return_value = False

        resp = self._post({
            "name": "Lunch Deal",
            "promo_type": "fixed",
            "discount_value": "5.00",
            "code": "LUNCH",
        })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        for field in ("id", "name", "promo_type", "discount_value", "is_active", "code"):
            self.assertIn(field, resp.data, f"Missing field: {field}")
        self.assertEqual(resp.data["name"], "Lunch Deal")
        mock_promo_objs.create.assert_called_once()

    @patch("menu.views.Promotion.objects")
    def test_post_free_delivery_type_accepted(self, mock_promo_objs):
        promo = _make_promo(promo_type="free_delivery")
        mock_promo_objs.create.return_value = promo

        resp = self._post({"name": "Free Delivery Weekend", "promo_type": "free_delivery"})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    # ── B3: duplicate active code guard ──────────────────────────────────────
    # Promotion.code is non-unique at the DB level; checkout does
    # Promotion.objects.get(code__iexact=..., is_active=True), which raises
    # MultipleObjectsReturned (500) if two ACTIVE promotions share a code. These
    # views must reject that combination with a 400 before it can happen.

    @patch("menu.views.Promotion.objects")
    def test_post_duplicate_active_code_returns_400(self, mock_promo_objs):
        """Creating an active promo with a code already used by another ACTIVE
        promo must be rejected with 400 {code: 'duplicate_code'}."""
        mock_promo_objs.filter.return_value.exists.return_value = True

        resp = self._post({"name": "Second Happy Hour", "code": "HAPPY", "is_active": True})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "duplicate_code")
        mock_promo_objs.create.assert_not_called()
        # Verify the dup check queried case-insensitively for active promos.
        filter_kwargs = mock_promo_objs.filter.call_args[1]
        self.assertEqual(filter_kwargs.get("code__iexact"), "HAPPY")
        self.assertTrue(filter_kwargs.get("is_active"))

    @patch("menu.views.Promotion.objects")
    def test_post_same_code_ok_when_other_is_inactive(self, mock_promo_objs):
        """Reusing a code is fine as long as no OTHER promo with that code is active."""
        mock_promo_objs.filter.return_value.exists.return_value = False
        promo = _make_promo(name="New Promo", code="STALE")
        mock_promo_objs.create.return_value = promo

        resp = self._post({"name": "New Promo", "code": "STALE", "is_active": True})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mock_promo_objs.create.assert_called_once()

    @patch("menu.views.Promotion.objects")
    def test_post_duplicate_code_ok_when_new_promo_inactive(self, mock_promo_objs):
        """Creating an INACTIVE promo should not trigger the dup-active-code check
        even if another active promo already uses that code."""
        promo = _make_promo(name="Draft Promo", code="HAPPY", is_active=False)
        mock_promo_objs.create.return_value = promo

        resp = self._post({"name": "Draft Promo", "code": "HAPPY", "is_active": False})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mock_promo_objs.create.assert_called_once()
        # No need to consult the DB for a duplicate since the new promo is inactive.
        mock_promo_objs.filter.assert_not_called()

    @patch("menu.views.Promotion.objects")
    def test_post_no_code_skips_duplicate_check(self, mock_promo_objs):
        """A promo with no code at all should never hit the duplicate-code guard."""
        promo = _make_promo(name="No Code Promo", code="")
        mock_promo_objs.create.return_value = promo

        resp = self._post({"name": "No Code Promo", "is_active": True})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mock_promo_objs.filter.assert_not_called()


# ── OwnerPromotionDetailView ──────────────────────────────────────────────────

class OwnerPromotionDetailViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerPromotionDetailView.as_view()

    def _get(self, promo_id, user=None, tenant=None):
        req = self.factory.get(f"/api/owner/promotions/{promo_id}/")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req, promo_id=promo_id)

    def _patch(self, promo_id, data, user=None, tenant=None):
        req = self.factory.patch(f"/api/owner/promotions/{promo_id}/", data, format="json")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req, promo_id=promo_id)

    def _delete(self, promo_id, user=None, tenant=None):
        req = self.factory.delete(f"/api/owner/promotions/{promo_id}/")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req, promo_id=promo_id)

    # ── Auth / not-found ──────────────────────────────────────────────────────

    def test_get_outsider_returns_403(self):
        resp = self._get(1, user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("menu.views.Promotion.objects")
    def test_get_not_found_returns_404(self, mock_promo_objs):
        mock_promo_objs.filter.return_value.first.return_value = None
        resp = self._get(999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    # ── GET ───────────────────────────────────────────────────────────────────

    @patch("menu.views.Promotion.objects")
    def test_get_returns_promotion(self, mock_promo_objs):
        promo = _make_promo(promo_id=1, name="Happy Hour")
        mock_promo_objs.filter.return_value.first.return_value = promo

        resp = self._get(1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["name"], "Happy Hour")

    # ── PATCH ─────────────────────────────────────────────────────────────────

    @patch("menu.views.Promotion.objects")
    def test_patch_updates_name(self, mock_promo_objs):
        promo = _make_promo(promo_id=1, name="Old Name")
        mock_promo_objs.filter.return_value.first.return_value = promo
        # No other active promo shares this code (B3 duplicate-code guard).
        mock_promo_objs.filter.return_value.exclude.return_value.exists.return_value = False

        resp = self._patch(1, {"name": "New Name"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(promo.name, "New Name")
        promo.save.assert_called_once()

    @patch("menu.views.Promotion.objects")
    def test_patch_updates_is_active(self, mock_promo_objs):
        promo = _make_promo(is_active=True)
        mock_promo_objs.filter.return_value.first.return_value = promo

        resp = self._patch(1, {"is_active": False})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(promo.is_active)

    @patch("menu.views.Promotion.objects")
    def test_patch_blank_max_uses_does_not_500(self, mock_promo_objs):
        """Live-hardening regression: clearing the max_uses number field ("") must not
        int("") → ValueError → 500. The guard swallows the bad parse and leaves it unchanged."""
        promo = _make_promo(promo_id=1, max_uses=5, is_active=True)
        mock_promo_objs.filter.return_value.first.return_value = promo
        mock_promo_objs.filter.return_value.exclude.return_value.exists.return_value = False

        resp = self._patch(1, {"max_uses": ""})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(promo.max_uses, 5)  # unchanged on bad input
        promo.save.assert_called_once()

    @patch("menu.views.Promotion.objects")
    def test_patch_invalid_promo_type_rejected(self, mock_promo_objs):
        promo = _make_promo(promo_type="percentage")
        mock_promo_objs.filter.return_value.first.return_value = promo
        # No other active promo shares this code (B3 duplicate-code guard).
        mock_promo_objs.filter.return_value.exclude.return_value.exists.return_value = False

        resp = self._patch(1, {"promo_type": "bogus"})
        # Next16 B: strict promo config -- hard 400, nothing saved
        # (was silently ignored with a 200).
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(promo.promo_type, "percentage")
        promo.save.assert_not_called()

    # ── B3: duplicate active code guard (PATCH) ──────────────────────────────

    @patch("menu.views.Promotion.objects")
    def test_patch_duplicate_active_code_returns_400(self, mock_promo_objs):
        """Editing a promo's code to match another ACTIVE promo's code must 400."""
        promo = _make_promo(promo_id=1, code="OLD", is_active=True)
        # _get_promo() uses Promotion.objects.filter(pk=...).first(); the dup
        # check uses a SEPARATE Promotion.objects.filter(code__iexact=...).exclude(...).
        # Route both through the same mock but distinguish by kwargs.
        def _filter_side_effect(*args, **kwargs):
            if "pk" in kwargs:
                m = MagicMock()
                m.first.return_value = promo
                return m
            m = MagicMock()
            m.exclude.return_value.exists.return_value = True
            return m
        mock_promo_objs.filter.side_effect = _filter_side_effect

        resp = self._patch(1, {"code": "TAKEN"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "duplicate_code")
        promo.save.assert_not_called()

    @patch("menu.views.Promotion.objects")
    def test_patch_keeping_own_code_is_ok(self, mock_promo_objs):
        """Editing a promo while keeping its own code must NOT trigger the
        duplicate-code guard (the exclude(pk=p.pk) must exclude itself)."""
        promo = _make_promo(promo_id=1, code="MINE", is_active=True, name="Old Name")

        def _filter_side_effect(*args, **kwargs):
            if "pk" in kwargs:
                m = MagicMock()
                m.first.return_value = promo
                return m
            # Excluding itself means no OTHER active promo shares the code.
            m = MagicMock()
            m.exclude.return_value.exists.return_value = False
            return m
        mock_promo_objs.filter.side_effect = _filter_side_effect

        resp = self._patch(1, {"name": "New Name", "code": "MINE"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        promo.save.assert_called_once()

    @patch("menu.views.Promotion.objects")
    def test_patch_duplicate_code_ok_when_becoming_inactive(self, mock_promo_objs):
        """Setting is_active=False in the same PATCH must skip the dup-active
        guard entirely, even if another active promo shares the code."""
        promo = _make_promo(promo_id=1, code="HAPPY", is_active=True)
        mock_promo_objs.filter.return_value.first.return_value = promo

        resp = self._patch(1, {"code": "HAPPY", "is_active": False})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        promo.save.assert_called_once()
        # filter() should only have been called once (for _get_promo), never for the dup check.
        mock_promo_objs.filter.assert_called_once()

    # ── DELETE ────────────────────────────────────────────────────────────────

    @patch("menu.views.Promotion.objects")
    def test_delete_returns_204(self, mock_promo_objs):
        promo = _make_promo()
        mock_promo_objs.filter.return_value.first.return_value = promo

        resp = self._delete(1)
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        promo.delete.assert_called_once()


# ── PromoCodeCheckView ────────────────────────────────────────────────────────

class PromoCodeCheckViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = PromoCodeCheckView.as_view()

    def _get(self, code=None, tenant=None):
        params = {"code": code} if code is not None else {}
        req = self.factory.get("/api/promo-code-check/", params)
        req.user = MagicMock(is_authenticated=False)
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_no_code_returns_400(self):
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(resp.data["valid"])

    # NOTE: the view now resolves the code via filter(code__iexact=...).order_by("id").first()
    # (NOT .get) so a duplicate active code can't raise MultipleObjectsReturned → 500. These
    # tests mock that path; _first sets what the lookup resolves to.
    def _first(self, mock_promo_objs, value):
        mock_promo_objs.filter.return_value.order_by.return_value.first.return_value = value

    @patch("menu.views.Promotion.objects")
    def test_unknown_code_returns_200_invalid(self, mock_promo_objs):
        self._first(mock_promo_objs, None)
        resp = self._get(code="NOPE")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["valid"])

    @patch("menu.views.Promotion.objects")
    def test_usage_cap_reached_returns_invalid(self, mock_promo_objs):
        promo = _make_promo(max_uses=10, use_count=10)
        self._first(mock_promo_objs, promo)
        resp = self._get(code="FULL")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["valid"])

    @patch("menu.views._is_promo_active_now")
    @patch("menu.views.Promotion.objects")
    def test_not_active_now_returns_invalid(self, mock_promo_objs, mock_active_now):
        promo = _make_promo(max_uses=None)
        self._first(mock_promo_objs, promo)
        mock_active_now.return_value = False

        resp = self._get(code="OFFHOURS")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["valid"])

    @patch("menu.views._is_promo_active_now")
    @patch("menu.views.Promotion.objects")
    def test_valid_code_returns_200_with_details(self, mock_promo_objs, mock_active_now):
        promo = _make_promo(
            name="Happy Hour", promo_type="percentage",
            discount_value="15.00", min_order_amount="20.00",
            max_uses=None,
        )
        self._first(mock_promo_objs, promo)
        mock_active_now.return_value = True

        resp = self._get(code="HAPPY")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["valid"])
        self.assertEqual(resp.data["name"], "Happy Hour")
        self.assertEqual(resp.data["promo_type"], "percentage")
        self.assertEqual(resp.data["discount_value"], "15.00")
        self.assertEqual(resp.data["min_order_amount"], "20.00")

    @patch("menu.views._is_promo_active_now")
    @patch("menu.views.Promotion.objects")
    def test_code_lookup_is_case_insensitive(self, mock_promo_objs, mock_active_now):
        """The view uppercases the code before lookup (iexact handled by ORM)."""
        promo = _make_promo(code="HAPPY")
        self._first(mock_promo_objs, promo)
        mock_active_now.return_value = True

        self._get(code="happy")
        # Verify the filter lookup was called with the uppercased code
        call_kwargs = mock_promo_objs.filter.call_args[1]
        self.assertEqual(call_kwargs.get("code__iexact"), "HAPPY")

    @patch("menu.views._is_promo_active_now")
    @patch("menu.views.Promotion.objects")
    def test_duplicate_active_code_uses_first_no_500(self, mock_promo_objs, mock_active_now):
        """Live-hardening regression: two active promos sharing a code (no DB unique constraint)
        must NOT MultipleObjectsReturned → 500; the view resolves via filter().order_by().first()
        and returns the first match. The crash-prone .get() must be gone."""
        promo = _make_promo(name="Dup", max_uses=None)
        self._first(mock_promo_objs, promo)
        mock_active_now.return_value = True
        resp = self._get(code="DUP")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["valid"])
        mock_promo_objs.get.assert_not_called()


# ── PromoCodeCheckView ?auto=1 (M8: cart preview of auto-applied promos) ──────

class AutoPromoPreviewTests(SimpleTestCase):
    """M8: checkout auto-applies the best live code-less promo, but the cart only previewed a
    typed code — so it quoted (and wallet-gated) a higher total than it charged. ?auto=1 lists
    the promos PlaceOrderView's auto-apply loop would consider right now, so the cart can pick
    the same one. Before the fix ?auto=1 was a code-less call → 400 "No code provided."."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = PromoCodeCheckView.as_view()

    def _get_auto(self):
        req = self.factory.get("/api/promo-code-check/", {"auto": "1"})
        req.user = MagicMock(is_authenticated=False)
        req.tenant = _tenant()
        return self.view(req)

    @patch("menu.views.Profile")
    @patch("menu.views._is_promo_active_now")
    @patch("menu.views.Promotion.objects")
    def test_lists_live_uncapped_auto_promos_in_checkout_order(self, mock_objs, mock_active, mock_profile):
        lunch = _make_promo(promo_id=1, name="Lunch 10%", code="", discount_value="10.00",
                            min_order_amount="50.00")
        capped = _make_promo(promo_id=2, name="Capped", code="", max_uses=5, use_count=5)
        night = _make_promo(promo_id=3, name="Night", code="")
        free_del = _make_promo(promo_id=4, name="Free delivery", promo_type="free_delivery", code="",
                               discount_value="0.00", max_uses=10, use_count=3)
        mock_objs.filter.return_value = [lunch, capped, night, free_del]
        mock_active.side_effect = lambda promo, now_local=None: promo is not night
        mock_profile.objects.filter.return_value.first.return_value = None

        resp = self._get_auto()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Capped and out-of-window promos are dropped; order is the queryset's (= checkout's).
        self.assertEqual([p["name"] for p in resp.data["auto_promos"]], ["Lunch 10%", "Free delivery"])
        # Only what the preview needs — never the usage counters.
        self.assertEqual(resp.data["auto_promos"][0], {
            "name": "Lunch 10%",
            "promo_type": "percentage",
            "discount_value": "10.00",
            "min_order_amount": "50.00",
        })

    @patch("menu.views.Profile")
    @patch("menu.views._is_promo_active_now", return_value=True)
    @patch("menu.views.Promotion.objects")
    def test_uses_checkouts_queryset_so_code_protected_promos_never_leak(self, mock_objs, _active, mock_profile):
        """The SAME filter as PlaceOrderView's auto-apply loop, with no re-ordering: a promo with
        a code is redeemable only by typing it (#455), so it must never be listed."""
        mock_objs.filter.return_value = []
        mock_profile.objects.filter.return_value.first.return_value = None

        resp = self._get_auto()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["auto_promos"], [])
        mock_objs.filter.assert_called_once_with(is_active=True, code="")

    @patch("menu.views._profile_now")
    @patch("menu.views.Profile")
    @patch("menu.views._is_promo_active_now", return_value=True)
    @patch("menu.views.Promotion.objects")
    def test_window_is_evaluated_on_the_tenant_local_clock(self, mock_objs, mock_active, mock_profile, mock_now):
        """Same clock as checkout (_profile_now(profile)), so a "Tue 14:00-16:00" promo previews
        exactly when the order would get it."""
        promo = _make_promo(code="")
        mock_objs.filter.return_value = [promo]
        profile = SimpleNamespace(timezone="Africa/Casablanca")
        mock_profile.objects.filter.return_value.first.return_value = profile
        mock_now.return_value = "TENANT-NOW"

        self._get_auto()

        mock_now.assert_called_once_with(profile)
        mock_active.assert_called_once_with(promo, now_local="TENANT-NOW")
