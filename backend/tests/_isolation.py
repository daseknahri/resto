"""Shared public-schema reset for DB-backed TransactionTestCase bases.

Chunk-pollution fix (14 Dec 2026). Several delivery/COD test files each
hand-listed a subset of models to raw-delete in ``setUp`` because a
previous test file in the same chunk can leave committed public-schema
rows behind (and can leave ``search_path`` on a tenant schema). The
hand-lists drifted: ``test_delivery_wave_db`` forgot ``DriverPayout``
(FK to Customer -> ForeignKeyViolation when an earlier file left a
payout row), and ``test_delivery_wave_da_integration`` used ORM
``.delete()`` on Customer, whose cascade collector walks tenant-schema
relations (``menu_loyaltytransaction``) that do not exist in public
(-> UndefinedTable when an earlier file left customers behind). Both
passed isolated and failed only in chunk order.

``reset_public_schema_state()`` is the one correct version:

* pins ``search_path`` to public (these tests are public-schema only);
* raw-deletes EVERY concrete model of the public-schema apps that hold
  customer/driver/money state (``accounts`` + ``sales``, including
  auto-created M2M through tables), children before parents via a
  topological sort over FK/O2O fields — so a future model with an FK
  to Customer/DeliveryJob/User is covered automatically instead of
  breaking whichever file forgot to list it;
* raw delete (no cascade collector) so tenant-schema relations are
  never touched;
* nulls the two external/self references that would otherwise block
  the raw deletes: ``Customer.referred_by`` (self-FK) and
  ``tenancy.Tenant.owner`` (FK to accounts.User; tenancy rows
  themselves are left alone — plans/tenants are not this reset's
  business).

Deleting ``accounts.User`` too is safe for TransactionTestCase bases:
Django already truncates every table after each such test, so no test
in these bases can rely on a pre-existing user/config row surviving
from a previous test — only on rows its own setUp creates after the
reset.

Not named test_*.py, so pytest never collects it; import it as
``from tests._isolation import reset_public_schema_state``.
"""

_PUBLIC_STATE_APPS = ("accounts", "sales")


def _models_children_first():
    """All concrete accounts+sales models, FK children before parents."""
    from django.apps import apps

    models = []
    for label in _PUBLIC_STATE_APPS:
        models.extend(
            apps.get_app_config(label).get_models(include_auto_created=True)
        )
    model_set = set(models)
    # children[parent] = models that FK to parent and must delete first.
    children = {m: set() for m in models}
    for model in models:
        for field in model._meta.get_fields():
            if not getattr(field, "concrete", False):
                continue
            related = getattr(field, "related_model", None)
            if related in model_set and related is not model:
                children[related].add(model)

    ordered = []
    done = set()
    visiting = set()

    def visit(model):
        if model in done or model in visiting:
            return
        visiting.add(model)
        for child in sorted(children[model], key=lambda m: m._meta.label):
            visit(child)
        visiting.discard(model)
        done.add(model)
        ordered.append(model)

    for model in sorted(models, key=lambda m: m._meta.label):
        visit(model)
    # `ordered` is parents-after-children already? visit() appends a model
    # only after visiting its children, so children come first. 
    return ordered


def reset_public_schema_state():
    """Clear leftover public-schema state before a DB test (see module doc)."""
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SET search_path TO public")
        # External/self references that block raw deletes below. Table and
        # column names come from model metadata, never from input.
        from accounts.models import Customer
        from tenancy.models import Tenant

        cur.execute(
            f'UPDATE "{Customer._meta.db_table}" SET referred_by_id = NULL '
            "WHERE referred_by_id IS NOT NULL"
        )
        cur.execute(
            f'UPDATE "{Tenant._meta.db_table}" SET owner_id = NULL '
            "WHERE owner_id IS NOT NULL"
        )
    for model in _models_children_first():
        model.objects.all()._raw_delete(using="default")
