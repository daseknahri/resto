"""
Phase 3 — multi-branch FIRST SLICE (REAL-DB tests).

Covers the slice end-to-end inside a real tenant schema:

  * the backfill data migration: schema creation gives every tenant a
    default branch, and migrating a pre-branch schema (menu 0077) with
    existing orders/sections forward stamps them to that default —
    and migrating back down removes the branch structures cleanly
    (both-directions proof);
  * resolve_order_branch precedence (picker slug → table's section →
    default);
  * owner branch CRUD incl. the exactly-one-default rule, the plan
    max_branches gate (D5), and PROTECT on delete-with-orders;
  * the owner order list's ?branch= filter.

Provisioning mirrors production (and the statement suite): the Tenant row
is saved with auto_create_schema=False, then create_schema() builds the
schema outside any transaction — the naive path hits MULTITENANCY-1.
Opt-in via the DB stage (PYTEST_REQUIRE_DB=1), like the other DB suites.
"""
import os
from decimal import Decimal
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import MagicMock, patch

from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory

from accounts.models import User

SCHEMA = "branch_slice_test"
PRE_BRANCH_MENU = ("menu", "0077_order_estimated_ready_at")


def _owner(tenant_id=1, user_id=42):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.id = user_id
    return u


def _tenant_ns(max_branches=0, tenant_id=1):
    profile = SimpleNamespace(
        timezone="UTC",
        service_day_cutover_hour=0,
        plan=SimpleNamespace(max_branches=max_branches),
    )
    return SimpleNamespace(id=tenant_id, profile=profile)


@skipUnless(os.environ.get("PYTEST_REQUIRE_DB") == "1", "requires the DB stage")
class BranchSliceTests(TransactionTestCase):
    def _fixture_teardown(self):
        # The stock TransactionTestCase teardown flush (TRUNCATE) cannot run
        # while this suite's real tenant schema exists: its tables hold
        # cross-schema FKs to public tables (menu_order -> accounts_customer)
        # and Postgres refuses to truncate a referenced table. The suite
        # cleans up after itself deterministically instead — rows deleted in
        # setUp, schema dropped in tearDownClass. (Cf. the django-tenants +
        # TransactionTestCase truncation note in test_wallet_service.py.)
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        cls._plan = Plan.objects.create(name="Branch slice plan", code="branch-slice")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="Branch Test Tenant",
            slug="branch-slice-test",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

    @classmethod
    def tearDownClass(cls):
        try:
            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            from tenancy.models import Plan

            Plan.objects.filter(code="branch-slice").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import Branch, Order, TableLink, TableSection

            Order.objects.all().delete()
            TableLink.objects.all().delete()
            TableSection.objects.all().delete()
            Branch.objects.all().delete()
            Branch.objects.create(
                name="Branch Test Tenant", slug="main",
                is_default=True, is_active=True,
            )

    # ── helpers ───────────────────────────────────────────────────────────

    def _default_branch(self):
        from menu.models import Branch

        with schema_context(SCHEMA):
            return Branch.objects.get(is_default=True)

    def _make_order(self, number, branch=None, status_val="completed"):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.MARKETPLACE,
                status=status_val,
                customer_name="Branch Tester",
                total=Decimal("100.00"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("10.00"),
                commission_rate_applied=Decimal("10.00"),
                currency="MAD",
                branch=branch,
            )

    # ── backfill migration ────────────────────────────────────────────────

    def test_default_branch_exists_after_provisioning(self):
        branch = self._default_branch()
        self.assertEqual(branch.slug, "main")
        self.assertEqual(branch.name, "Branch Test Tenant")
        self.assertTrue(branch.is_active)

    def test_backfill_both_directions(self):
        """Migrate the schema back to pre-branch menu 0077, create rows,
        migrate forward again: rows are stamped to the (re-created)
        default branch; the reverse pass itself must not error."""
        from django.db.migrations.executor import MigrationExecutor

        from menu.models import Branch, Order, TableSection

        with schema_context(SCHEMA):
            executor = MigrationExecutor(connection)
            executor.migrate([PRE_BRANCH_MENU])
            old_apps = executor.loader.project_state([PRE_BRANCH_MENU]).apps
            OldOrder = old_apps.get_model("menu", "Order")
            OldSection = old_apps.get_model("menu", "TableSection")
            OldOrder.objects.create(
                order_number="BR-OLD-1",
                source="marketplace",
                status="completed",
                customer_name="Legacy",
                total=Decimal("50.00"),
                commission_amount=Decimal("5.00"),
                commission_rate_applied=Decimal("10.00"),
                currency="MAD",
            )
            OldSection.objects.create(name="Legacy Hall")

            executor.loader.build_graph()
            executor.migrate(executor.loader.graph.leaf_nodes())

            default = Branch.objects.get(is_default=True)
            self.assertEqual(
                Order.objects.get(order_number="BR-OLD-1").branch_id, default.id
            )
            self.assertEqual(
                TableSection.objects.get(name="Legacy Hall").branch_id, default.id
            )

    # ── order stamping resolution ─────────────────────────────────────────

    def test_resolve_order_branch_precedence(self):
        from menu.models import Branch, TableLink, TableSection
        from menu.order_service import resolve_order_branch

        with schema_context(SCHEMA):
            default = Branch.objects.get(is_default=True)
            annex = Branch.objects.create(name="Annex", slug="annex")
            section = TableSection.objects.create(name="Annex Floor", branch=annex)
            TableLink.objects.create(label="A1", slug="a1-table", section=section)

            self.assertEqual(resolve_order_branch().id, default.id)
            self.assertEqual(
                resolve_order_branch(table_slug="a1-table").id, annex.id
            )
            self.assertEqual(
                resolve_order_branch(branch_slug="annex").id, annex.id
            )
            # Explicit slug beats the table's branch.
            TableLink.objects.create(label="M1", slug="m1-table")
            self.assertEqual(
                resolve_order_branch(
                    table_slug="a1-table", branch_slug="main"
                ).id,
                default.id,
            )
            # R6-17: unknown slug raises instead of silently falling back
            # to the default — the order must not land at a location the
            # customer did not choose.
            from menu.order_service import BranchUnavailableError
            with self.assertRaises(BranchUnavailableError):
                resolve_order_branch(branch_slug="nope")

    # ── owner CRUD ────────────────────────────────────────────────────────

    def _call(self, view, method, path, data=None, tenant=None):
        if method == "get":
            req = self.factory.get(path)
        elif method == "post":
            req = self.factory.post(path, data or {}, format="json")
        elif method == "patch":
            req = self.factory.patch(path, data or {}, format="json")
        else:
            req = self.factory.delete(path)
        req.user = _owner()
        req.tenant = tenant or _tenant_ns()
        with schema_context(SCHEMA):
            return view(req, **({"pk": data.pop("_pk")} if data and "_pk" in data else {}))

    def test_owner_branch_crud_and_default_rule(self):
        from menu.models import Branch
        from menu.views import OwnerBranchDetailView, OwnerBranchListCreateView

        list_view = OwnerBranchListCreateView.as_view()
        detail_view = OwnerBranchDetailView.as_view()

        resp = self._call(list_view, "get", "/api/owner/branches/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)  # just the default

        resp = self._call(
            list_view, "post", "/api/owner/branches/",
            {"name": "Annex", "slug": "annex", "phone": "+212600000000"},
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        annex_id = resp.data["id"]

        resp = self._call(
            detail_view, "patch", f"/api/owner/branches/{annex_id}/",
            {"_pk": annex_id, "is_default": True},
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        with schema_context(SCHEMA):
            defaults = list(Branch.objects.filter(is_default=True))
            self.assertEqual(len(defaults), 1)
            self.assertEqual(defaults[0].id, annex_id)

        # The (new) default cannot be deleted.
        resp = self._call(
            detail_view, "delete", f"/api/owner/branches/{annex_id}/",
            {"_pk": annex_id},
        )
        self.assertEqual(resp.status_code, 400)

    def test_plan_branch_limit_gate(self):
        from menu.views import OwnerBranchListCreateView

        list_view = OwnerBranchListCreateView.as_view()
        # max_branches=1 and the default branch already occupies it.
        resp = self._call(
            list_view, "post", "/api/owner/branches/",
            {"name": "Second", "slug": "second"},
            tenant=_tenant_ns(max_branches=1),
        )
        self.assertEqual(resp.status_code, 400)

    def test_delete_branch_with_orders_is_protected(self):
        from menu.models import Branch
        from menu.views import OwnerBranchDetailView

        with schema_context(SCHEMA):
            annex = Branch.objects.create(name="Annex", slug="annex")
        self._make_order("BR-PROT-1", branch=annex)
        detail_view = OwnerBranchDetailView.as_view()
        resp = self._call(
            detail_view, "delete", f"/api/owner/branches/{annex.id}/",
            {"_pk": annex.id},
        )
        self.assertEqual(resp.status_code, 400)

    # ── R7-18: deactivation guard ───────────────────────────────────────

    def test_deactivating_sole_active_default_branch_is_refused(self):
        """R7-18 belt-and-braces: PATCH is_active=false on the default while
        it is the only active branch is a 400 — otherwise every order would
        400 (no active branch) or land at a closed location."""
        from menu.views import OwnerBranchDetailView

        default = self._default_branch()
        detail_view = OwnerBranchDetailView.as_view()
        resp = self._call(
            detail_view, "patch", f"/api/owner/branches/{default.id}/",
            {"_pk": default.id, "is_active": False},
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "cannot_deactivate_last_active_branch")
        self.assertTrue(self._default_branch().is_active)

    def test_deactivating_default_with_another_active_branch_succeeds(self):
        """R7-18: with Annex active, deactivating the default works — and the
        resolver falls back to the remaining active branch."""
        from menu.models import Branch
        from menu.order_service import resolve_order_branch
        from menu.views import OwnerBranchDetailView

        with schema_context(SCHEMA):
            annex = Branch.objects.create(name="Annex", slug="annex")
        default = self._default_branch()
        detail_view = OwnerBranchDetailView.as_view()
        resp = self._call(
            detail_view, "patch", f"/api/owner/branches/{default.id}/",
            {"_pk": default.id, "is_active": False},
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        with schema_context(SCHEMA):
            self.assertFalse(Branch.objects.get(pk=default.id).is_active)
            self.assertEqual(resolve_order_branch().id, annex.id)

    # ── R7-18: resolver with real rows ──────────────────────────────────

    def test_resolver_raises_when_no_active_branch_at_all(self):
        """R7-18: branches exist but none is active -> the resolver raises
        (the place-order/marketplace callers map it to 400 branch_unavailable
        with no order created). The state is set via the model: the PATCH
        guard above would refuse it, but the state is still reachable (e.g.
        default deactivated while Annex was active, then Annex deactivated)."""
        from menu.models import Branch
        from menu.order_service import BranchUnavailableError, resolve_order_branch

        with schema_context(SCHEMA):
            Branch.objects.filter(is_default=True).update(is_active=False)
            with self.assertRaises(BranchUnavailableError):
                resolve_order_branch()

    def test_table_order_to_active_branch_still_resolves(self):
        """Control for the inactive-table test below: the same setup with
        the branch active resolves to it."""
        from menu.models import Branch, TableLink, TableSection
        from menu.order_service import resolve_order_branch

        with schema_context(SCHEMA):
            main = Branch.objects.get(is_default=True)
            section = TableSection.objects.create(name="Main Hall", branch=main)
            TableLink.objects.create(label="M1", slug="m1-table", section=section)
            self.assertEqual(resolve_order_branch(table_slug="m1-table").id, main.id)

    def test_table_order_to_inactive_branch_raises(self):
        """R7-18: a table whose section belongs to an inactive branch -> the
        QR order raises instead of stamping to the closed location."""
        from menu.models import Branch, TableLink, TableSection
        from menu.order_service import BranchUnavailableError, resolve_order_branch

        with schema_context(SCHEMA):
            main = Branch.objects.get(is_default=True)
            section = TableSection.objects.create(name="Main Hall", branch=main)
            TableLink.objects.create(label="M1", slug="m1-table", section=section)
            Branch.objects.filter(pk=main.pk).update(is_active=False)
            with self.assertRaises(BranchUnavailableError):
                resolve_order_branch(table_slug="m1-table")

    # ── R7-19: unwired fields are ignored and absent ────────────────────

    def test_branch_timezone_and_hours_are_ignored_and_absent(self):
        """R7-19: PATCHing timezone/business_hours_schedule is ignored (DRF
        drops unknown fields) and the fields are absent from the response —
        the API no longer promises a per-branch override. Other fields in
        the same PATCH still apply."""
        from menu.models import Branch
        from menu.views import OwnerBranchDetailView

        default = self._default_branch()
        detail_view = OwnerBranchDetailView.as_view()
        resp = self._call(
            detail_view, "patch", f"/api/owner/branches/{default.id}/",
            {"_pk": default.id, "name": "Renamed",
             "timezone": "Europe/Paris",
             "business_hours_schedule": {"mon": [["18:00", "23:00"]]}},
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["name"], "Renamed")
        self.assertNotIn("timezone", resp.data)
        self.assertNotIn("business_hours_schedule", resp.data)
        with schema_context(SCHEMA):
            row = Branch.objects.get(pk=default.id)
            self.assertEqual(row.timezone, "")
            self.assertIsNone(row.business_hours_schedule)

    # ── reports filter ────────────────────────────────────────────────────

    def test_owner_order_list_branch_filter(self):
        from menu.models import Branch
        from menu.views import OwnerOrderListView

        default = self._default_branch()
        with schema_context(SCHEMA):
            annex = Branch.objects.create(name="Annex", slug="annex")
        self._make_order("BR-LIST-MAIN", branch=default)
        self._make_order("BR-LIST-ANNEX", branch=annex)

        view = OwnerOrderListView.as_view()
        req = self.factory.get(
            "/api/owner/orders/", {"mode": "history", "branch": str(annex.id)}
        )
        req.user = _owner()
        req.tenant = _tenant_ns()
        with schema_context(SCHEMA):
            resp = view(req)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        numbers = [row["order_number"] for row in resp.data["results"]]
        self.assertEqual(numbers, ["BR-LIST-ANNEX"])

# ── R6-17: explicit slug with no active branch raises ──────────────────────────
# (Mock-level: the decision point is the resolver. The DB precedence test above
# is updated to expect the raise too.)


class ResolveOrderBranchUnavailableTests(SimpleTestCase):
    """R6-17: an explicit branch slug that matches no ACTIVE branch raises
    BranchUnavailableError instead of silently falling back to the default.
    Only a MISSING slug falls through to the table/default chain."""

    def _branch_mock(self, mock_branch, found):
        mock_branch.objects.filter.return_value.first.return_value = found

    @patch("menu.models.Branch")
    def test_unknown_slug_raises(self, mock_branch):
        from menu.order_service import BranchUnavailableError, resolve_order_branch
        self._branch_mock(mock_branch, None)
        with self.assertRaises(BranchUnavailableError):
            resolve_order_branch(branch_slug="nope")

    @patch("menu.models.Branch")
    def test_inactive_slug_raises(self, mock_branch):
        # An inactive branch is invisible to the is_active=True filter, so the
        # resolver sees the same miss as an unknown slug.
        from menu.order_service import BranchUnavailableError, resolve_order_branch
        self._branch_mock(mock_branch, None)
        with self.assertRaises(BranchUnavailableError):
            resolve_order_branch(branch_slug="closed-branch")

    @patch("menu.models.Branch")
    def test_no_slug_falls_back_to_default(self, mock_branch):
        from menu.order_service import resolve_order_branch
        default = SimpleNamespace(id=1, slug="main")
        self._branch_mock(mock_branch, default)
        self.assertEqual(resolve_order_branch().id, 1)
        # No slug was supplied, so the explicit-slug filter never ran.
        mock_branch.objects.filter.assert_called_once()
        self.assertEqual(
            mock_branch.objects.filter.call_args[1],
            {"is_default": True, "is_active": True},
        )


    @patch("menu.models.TableLink")
    @patch("menu.models.Branch")
    def test_inactive_table_branch_raises(self, mock_branch, mock_tablelink):
        """R7-18: the table chain raises when the section's branch is inactive."""
        from menu.order_service import BranchUnavailableError, resolve_order_branch

        branch = SimpleNamespace(slug="main", is_active=False)
        link = SimpleNamespace(section_id=1, section=SimpleNamespace(branch=branch))
        mock_tablelink.objects.filter.return_value.select_related.return_value.first.return_value = link
        with self.assertRaises(BranchUnavailableError):
            resolve_order_branch(table_slug="m1-table")

    @patch("menu.models.TableLink")
    @patch("menu.models.Branch")
    def test_table_with_no_section_raises(self, mock_branch, mock_tablelink):
        """R8-31: a table whose link has no section yields no branch — the
        caller asked for a specific table, so this raises instead of
        falling through to the default branch."""
        from menu.order_service import BranchUnavailableError, resolve_order_branch

        link = SimpleNamespace(section_id=None, section=None)
        mock_tablelink.objects.filter.return_value.select_related.return_value.first.return_value = link
        with self.assertRaises(BranchUnavailableError):
            resolve_order_branch(table_slug="orphan-table")

    @patch("menu.models.TableLink")
    @patch("menu.models.Branch")
    def test_table_with_section_but_no_branch_raises(self, mock_branch, mock_tablelink):
        """R8-31: a section with no branch is the same error — no silent
        fallback to the default branch."""
        from menu.order_service import BranchUnavailableError, resolve_order_branch

        link = SimpleNamespace(section_id=1, section=SimpleNamespace(branch=None))
        mock_tablelink.objects.filter.return_value.select_related.return_value.first.return_value = link
        with self.assertRaises(BranchUnavailableError):
            resolve_order_branch(table_slug="orphan-table")

    @patch("menu.models.TableLink")
    @patch("menu.models.Branch")
    def test_table_with_section_branch_resolves(self, mock_branch, mock_tablelink):
        """R8-31 control: a table with a section still resolves to the
        section's branch (existing behaviour preserved)."""
        from menu.order_service import resolve_order_branch

        branch = SimpleNamespace(slug="annex", is_active=True)
        link = SimpleNamespace(section_id=1, section=SimpleNamespace(branch=branch))
        mock_tablelink.objects.filter.return_value.select_related.return_value.first.return_value = link
        self.assertEqual(resolve_order_branch(table_slug="a1-table").slug, "annex")
        mock_branch.objects.filter.assert_not_called()

    @patch("menu.models.Branch")
    def test_no_active_branch_raises(self, mock_branch):
        """R7-18: branches exist but none is active -> raise, not None."""
        from menu.order_service import BranchUnavailableError, resolve_order_branch

        _qs = mock_branch.objects.filter.return_value
        _qs.first.return_value = None
        _qs.order_by.return_value.first.return_value = None
        mock_branch.objects.exists.return_value = True
        with self.assertRaises(BranchUnavailableError):
            resolve_order_branch()

    @patch("menu.models.Branch")
    def test_no_branches_at_all_returns_none(self, mock_branch):
        """R7-18: a tenant with NO branches at all keeps the legacy None
        (unstamped, never an error)."""
        from menu.order_service import resolve_order_branch

        _qs = mock_branch.objects.filter.return_value
        _qs.first.return_value = None
        _qs.order_by.return_value.first.return_value = None
        mock_branch.objects.exists.return_value = False
        self.assertIsNone(resolve_order_branch())
