"""R13-G4 M-23/C-9 (with-PG): _validate_option_group_selections query counts.

The order paths already fetch dishes via resolve_available_dishes (which
prefetches option_groups__options); this proves the helper itself never
re-queries per group: a bare dish costs at most 2 queries (one prefetch for
groups, one for options) no matter how many groups it has, and a prefetched
dish costs 0.
"""
import itertools
from decimal import Decimal

import pytest
from django.test import TransactionTestCase
from django_tenants.utils import schema_context

import _dbprobe

from menu.views import _validate_option_group_selections

SCHEMA = "r13_g4_prefetch"

_phone_seq = itertools.count(600130010)


@pytest.mark.skipif(not _dbprobe.db_available(), reason="Postgres not available locally")
class ValidateOptionGroupPrefetchPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant

        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(name="R13 G4 prefetch plan", code="r13-g4-prefetch")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R13 G4 Prefetch Tenant",
            slug="r13-g4-prefetch",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r13-g4-prefetch").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        from menu.models import Category, Dish, DishOption, OptionGroup, SuperCategory

        with schema_context(SCHEMA):
            DishOption.objects.all().delete()
            OptionGroup.objects.all().delete()
            Dish.objects.all().delete()
            Category.objects.all().delete()
            SuperCategory.objects.all().delete()
            sc = SuperCategory.objects.create(
                name="Lunch", slug="lunch", is_published=True, is_temporarily_disabled=False
            )
            cat = Category.objects.create(
                name="Mains", slug="mains", super_category=sc,
                is_published=True, is_temporarily_disabled=False,
            )
            self.dish = Dish.objects.create(
                name="Tagine", slug="tagine", category=cat,
                price=Decimal("45.00"), is_published=True,
            )
            self.option_ids = []
            for gi in range(3):
                group = OptionGroup.objects.create(
                    dish=self.dish, name=f"Group {gi}",
                    min_select=1, max_select=1, position=gi,
                )
                for oi in range(2):
                    opt = DishOption.objects.create(
                        dish=self.dish, group=group, name=f"Opt {gi}-{oi}",
                        price_delta=Decimal("0"), position=oi,
                    )
                    if oi == 0:
                        self.option_ids.append(opt.id)

    def test_bare_dish_costs_at_most_two_queries(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        from menu.models import Dish

        with schema_context(SCHEMA):
            dish = Dish.objects.get(pk=self.dish.pk)
            with CaptureQueriesContext(connection) as ctx:
                err = _validate_option_group_selections(dish, self.option_ids)
            selects = [q for q in ctx if q["sql"].lstrip().upper().startswith("SELECT")]
            # 2 SELECTs (option_groups + options) — the SET search_path lines
            # django-tenants emits around them are not data queries.
            self.assertLessEqual(len(selects), 2)
            self.assertIsNone(err)

    def test_prefetched_dish_costs_zero_queries(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        from menu.models import Dish

        with schema_context(SCHEMA):
            dish = (
                Dish.objects.filter(pk=self.dish.pk)
                .prefetch_related("option_groups__options")
                .get()
            )
            with CaptureQueriesContext(connection) as ctx:
                err = _validate_option_group_selections(dish, self.option_ids)
            selects = [q for q in ctx if q["sql"].lstrip().upper().startswith("SELECT")]
            self.assertEqual(len(selects), 0)
            self.assertIsNone(err)
