"""FakeTenant recompute regression (production seed run, 1 Dec 2026).

The production `seed_test_data` run completed with the right counts but its
log carried 4 tracebacks: `Failed to recompute denormalized rating for
tenant schema=test` (x3) and `... promos ...` (x1), each
`TypeError: Field 'id' expected a number but got <FakeTenant object>` from
`menu/ratings.py:48` and `menu/promos_denorm.py:93`.

Root cause: both recompute functions aggregate correctly inside
`schema_context(schema_name)`, then do `Profile.objects.filter(tenant=tenant)`
on the public schema with the raw `tenant` argument — which is a
django-tenants FakeTenant (schema_name only, no pk) whenever the recompute
is triggered outside the tenant schema context. `schema_context()` sets
`connection.tenant` to a FakeTenant, so every signal-fired recompute from a
`schema_context` block (the seeder, a cap redemption) hit it, the
best-effort handler swallowed it, and the denormalized Profile columns were
left stale.

The fix resolves the real Tenant row by schema_name before the Profile
filter when the caller carries no pk. These tests pin that behaviour with
the REAL FakeTenant class, mocked models, no DB:

  - FakeTenant caller -> Tenant.objects.get(schema_name=...) is used and
    Profile is updated with the RESOLVED row, no exception, no
    "Failed to recompute" log (both functions).
  - A real-tenant-shaped caller (pk set) takes the fast path: no extra
    Tenant lookup, Profile filtered by the passed row (existing mocked
    contracts in test_b8_rating_denorm.py / test_promo_denorm.py keep
    passing unchanged).
  - An unresolvable schema stays best-effort: no raise, the failure IS
    logged (the bust must never break a rating/promo save).

House style: SimpleTestCase + MagicMock, no real DB or schema switch.
"""
import sys
from contextlib import contextmanager
from datetime import date
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _fake_tenant(schema_name="bistro"):
    """A real django-tenants FakeTenant — schema_name only, no pk/slug/id."""
    from django_tenants.postgresql_backend.base import FakeTenant

    return FakeTenant(schema_name=schema_name)


def _real_tenant(schema_name="bistro", tid=1):
    """A real-tenant-shaped caller: carries a pk (set_tenant request path)."""
    t = MagicMock()
    t.id = tid
    t.pk = tid
    t.schema_name = schema_name
    t.name = "Bistro"
    t.slug = "bistro"
    return t


@contextmanager
def _noop_schema_context(*a, **k):
    yield


def _install_fake_menu_models(**models):
    """Temporarily replace sys.modules['menu.models'] with fakes."""
    fake = MagicMock()
    for name, model in models.items():
        setattr(fake, name, model)
    original = sys.modules.get("menu.models")
    sys.modules["menu.models"] = fake
    return original


def _restore_menu_models(original):
    if original is None:
        sys.modules.pop("menu.models", None)
    else:
        sys.modules["menu.models"] = original


# ═══════════════════════════════════════════════════════════════════════════════
# recompute_tenant_rating with a FakeTenant caller
# ═══════════════════════════════════════════════════════════════════════════════

class RecomputeRatingFakeTenantTests(SimpleTestCase):
    """menu.ratings.recompute_tenant_rating resolves a FakeTenant caller."""

    def _run(self, agg, tenant):
        """Invoke recompute with Rating + Profile + Tenant mocked.

        Returns (mock_profile, mock_tenant_model, resolved_row).
        """
        from menu import ratings as ratings_mod

        mock_rating = MagicMock()
        # Ratings moderation: recompute excludes hidden before aggregating.
        mock_rating.objects.exclude.return_value.aggregate.return_value = agg

        mock_profile = MagicMock()

        resolved = MagicMock(name="resolved-tenant-row")
        resolved.slug = "bistro"
        mock_tenant_model = MagicMock()
        mock_tenant_model.objects.get.return_value = resolved

        original = _install_fake_menu_models(Rating=mock_rating)
        try:
            with patch("django_tenants.utils.schema_context", _noop_schema_context), \
                    patch("tenancy.models.Profile", mock_profile), \
                    patch("tenancy.models.Tenant", mock_tenant_model), \
                    patch("accounts.views._bust_public_list_cache"), \
                    patch("accounts.views._bust_marketplace_menu_cache"):
                ratings_mod.recompute_tenant_rating(tenant)
        finally:
            _restore_menu_models(original)
        return mock_profile, mock_tenant_model, resolved

    def test_faketenant_resolves_and_updates_profile(self):
        """The production-seed case: FakeTenant in, Profile updated, no error log."""

        tenant = _fake_tenant("bistro")
        with self.assertNoLogs("menu.ratings", level="ERROR"):
            mock_profile, mock_tenant_model, resolved = self._run(
                {"avg": 4.3333, "cnt": 3}, tenant
            )
        mock_tenant_model.objects.get.assert_called_once_with(schema_name="bistro")
        mock_profile.objects.filter.assert_called_once_with(tenant=resolved)
        update_kwargs = mock_profile.objects.filter.return_value.update.call_args.kwargs
        self.assertEqual(update_kwargs["rating_avg"], 4.3)
        self.assertEqual(update_kwargs["rating_count"], 3)

    def test_faketenant_empty_edge_sets_none_and_zero(self):
        """No ratings via a FakeTenant caller -> avg=None, count=0, no error log."""
        with self.assertNoLogs("menu.ratings", level="ERROR"):
            mock_profile, _, _ = self._run({"avg": None, "cnt": 0}, _fake_tenant())
        update_kwargs = mock_profile.objects.filter.return_value.update.call_args.kwargs
        self.assertIsNone(update_kwargs["rating_avg"])
        self.assertEqual(update_kwargs["rating_count"], 0)

    def test_real_tenant_takes_fast_path_without_lookup(self):
        """A caller with a pk (normal request path) never hits Tenant.objects.get."""
        mock_profile, mock_tenant_model, _ = self._run(
            {"avg": 4.0, "cnt": 1}, _real_tenant()
        )
        mock_tenant_model.objects.get.assert_not_called()
        # Filtered by the passed row, exactly as the pre-fix contract asserts
        # in test_b8_rating_denorm.py.
        self.assertEqual(mock_profile.objects.filter.call_count, 1)
        self.assertEqual(
            mock_profile.objects.filter.call_args.kwargs["tenant"].pk, 1
        )

    def test_unresolvable_schema_stays_best_effort(self):
        """Tenant.objects.get raising must not propagate — but IS logged."""
        from menu import ratings as ratings_mod

        mock_rating = MagicMock()
        mock_rating.objects.aggregate.return_value = {"avg": 4.0, "cnt": 1}
        mock_tenant_model = MagicMock()
        mock_tenant_model.objects.get.side_effect = Exception("no such tenant")

        original = _install_fake_menu_models(Rating=mock_rating)
        try:
            with patch("django_tenants.utils.schema_context", _noop_schema_context), \
                    patch("tenancy.models.Profile", MagicMock()), \
                    patch("tenancy.models.Tenant", mock_tenant_model), \
                    patch("accounts.views._bust_public_list_cache"), \
                    patch("accounts.views._bust_marketplace_menu_cache"):
                with self.assertLogs("menu.ratings", level="ERROR") as logs:
                    ratings_mod.recompute_tenant_rating(_fake_tenant())
        finally:
            _restore_menu_models(original)
        self.assertTrue(
            any("Failed to recompute denormalized rating" in m for m in logs.output),
            logs.output,
        )

    def test_faketenant_public_schema_still_noop(self):
        """A FakeTenant for the public schema short-circuits before any lookup."""
        from django_tenants.utils import get_public_schema_name
        from menu import ratings as ratings_mod

        with patch("tenancy.models.Profile") as mock_profile, \
                patch("tenancy.models.Tenant") as mock_tenant_model:
            ratings_mod.recompute_tenant_rating(
                _fake_tenant(schema_name=get_public_schema_name())
            )
        mock_profile.objects.filter.assert_not_called()
        mock_tenant_model.objects.get.assert_not_called()


# ═══════════════════════════════════════════════════════════════════════════════
# recompute_tenant_promos with a FakeTenant caller
# ═══════════════════════════════════════════════════════════════════════════════

class RecomputePromosFakeTenantTests(SimpleTestCase):
    """menu.promos_denorm.recompute_tenant_promos resolves a FakeTenant caller."""

    def _promo_model(self, **kwargs):
        m = MagicMock()
        m.promo_type = kwargs.get("promo_type", "percentage")
        m.discount_value = kwargs.get("discount_value", "20.00")
        m.days = kwargs.get("days", [])
        m.time_start = kwargs.get("time_start", "")
        m.time_end = kwargs.get("time_end", "")
        m.active_from = kwargs.get("active_from", None)
        m.active_until = kwargs.get("active_until", None)
        return m

    def _run(self, promo_models, tenant):
        """Invoke recompute with Promotion + Profile + Tenant mocked.

        Returns (mock_profile, mock_tenant_model, resolved_row).
        """
        from menu import promos_denorm as mod

        mock_promotion = MagicMock()
        ordered = MagicMock()
        ordered.__getitem__ = lambda s, k: promo_models
        mock_promotion.objects.filter.return_value.filter.return_value.order_by.return_value = ordered

        mock_profile = MagicMock()

        resolved = MagicMock(name="resolved-tenant-row")
        resolved.slug = "bistro"
        mock_tenant_model = MagicMock()
        mock_tenant_model.objects.get.return_value = resolved

        original = _install_fake_menu_models(Promotion=mock_promotion)
        try:
            with patch("django_tenants.utils.schema_context", _noop_schema_context), \
                    patch("tenancy.models.Profile", mock_profile), \
                    patch("tenancy.models.Tenant", mock_tenant_model), \
                    patch("accounts.views._bust_public_list_cache"):
                mod.recompute_tenant_promos(tenant)
        finally:
            _restore_menu_models(original)
        return mock_profile, mock_tenant_model, resolved

    def test_faketenant_resolves_and_updates_profile(self):
        """The production-seed case: FakeTenant in, promos written, no error log."""
        promo = self._promo_model(
            promo_type="percentage",
            discount_value="25.00",
            days=["mon", "tue"],
            time_start="09:00",
            time_end="17:00",
            active_from=date(2026, 1, 1),
            active_until=date(2026, 12, 31),
        )
        with self.assertNoLogs("menu.promos_denorm", level="ERROR"):
            mock_profile, mock_tenant_model, resolved = self._run(
                [promo], _fake_tenant("bistro")
            )
        mock_tenant_model.objects.get.assert_called_once_with(schema_name="bistro")
        mock_profile.objects.filter.assert_called_once_with(tenant=resolved)
        promos = mock_profile.objects.filter.return_value.update.call_args.kwargs[
            "marketplace_promos"
        ]
        self.assertEqual(len(promos), 1)
        self.assertEqual(promos[0]["discount_value"], "25.00")
        self.assertEqual(promos[0]["active_from"], "2026-01-01")

    def test_faketenant_empty_edge_writes_empty_list(self):
        """No promos via a FakeTenant caller -> empty list, no error log."""
        with self.assertNoLogs("menu.promos_denorm", level="ERROR"):
            mock_profile, _, _ = self._run([], _fake_tenant())
        promos = mock_profile.objects.filter.return_value.update.call_args.kwargs[
            "marketplace_promos"
        ]
        self.assertEqual(promos, [])

    def test_real_tenant_takes_fast_path_without_lookup(self):
        """A caller with a pk (normal request path) never hits Tenant.objects.get."""
        mock_profile, mock_tenant_model, _ = self._run(
            [self._promo_model()], _real_tenant()
        )
        mock_tenant_model.objects.get.assert_not_called()
        self.assertEqual(mock_profile.objects.filter.call_count, 1)
        self.assertEqual(
            mock_profile.objects.filter.call_args.kwargs["tenant"].pk, 1
        )

    def test_unresolvable_schema_stays_best_effort(self):
        """Tenant.objects.get raising must not propagate — but IS logged."""
        from menu import promos_denorm as mod

        mock_promotion = MagicMock()
        ordered = MagicMock()
        ordered.__getitem__ = lambda s, k: []
        mock_promotion.objects.filter.return_value.filter.return_value.order_by.return_value = ordered
        mock_tenant_model = MagicMock()
        mock_tenant_model.objects.get.side_effect = Exception("no such tenant")

        original = _install_fake_menu_models(Promotion=mock_promotion)
        try:
            with patch("django_tenants.utils.schema_context", _noop_schema_context), \
                    patch("tenancy.models.Profile", MagicMock()), \
                    patch("tenancy.models.Tenant", mock_tenant_model), \
                    patch("accounts.views._bust_public_list_cache"):
                with self.assertLogs("menu.promos_denorm", level="ERROR") as logs:
                    mod.recompute_tenant_promos(_fake_tenant())
        finally:
            _restore_menu_models(original)
        self.assertTrue(
            any("Failed to recompute denormalized promos" in m for m in logs.output),
            logs.output,
        )

    def test_faketenant_public_schema_still_noop(self):
        """A FakeTenant for the public schema short-circuits before any lookup."""
        from django_tenants.utils import get_public_schema_name
        from menu import promos_denorm as mod

        with patch("tenancy.models.Profile") as mock_profile, \
                patch("tenancy.models.Tenant") as mock_tenant_model:
            mod.recompute_tenant_promos(
                _fake_tenant(schema_name=get_public_schema_name())
            )
        mock_profile.objects.filter.assert_not_called()
        mock_tenant_model.objects.get.assert_not_called()
