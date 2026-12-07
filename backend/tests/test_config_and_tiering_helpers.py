"""
Tests for config utility helpers and tiering feature-flag functions:
  - config.exceptions._bool_env / _float_env
  - config.api._check_db / _check_cache / health_view
  - tenancy.tiering.normalize_plan_feature_flag_key
  - tenancy.tiering.is_valid_plan_feature_flag_key
  - tenancy.tiering.plan_feature_flag_catalog

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from config.exceptions import _bool_env, _float_env
from config import api as config_api
from tenancy.tiering import (
    normalize_plan_feature_flag_key,
    is_valid_plan_feature_flag_key,
    plan_feature_flag_catalog,
    PLAN_FEATURE_FLAG_CATALOG,
)


# ══════════════════════════════════════════════════════════════════════════════
# config.exceptions._bool_env
# ══════════════════════════════════════════════════════════════════════════════

class BoolEnvTests(SimpleTestCase):
    def test_returns_default_when_not_set(self):
        with patch.dict("os.environ", {}, clear=False):
            import os; os.environ.pop("_TEST_BOOL_FLAG", None)
            self.assertFalse(_bool_env("_TEST_BOOL_FLAG"))
            self.assertTrue(_bool_env("_TEST_BOOL_FLAG", default=True))

    def test_true_values(self):
        for val in ("1", "true", "True", "TRUE", "yes", "YES", "on", "ON"):
            with patch.dict("os.environ", {"_TBF": val}):
                self.assertTrue(_bool_env("_TBF"), f"Expected True for {val!r}")

    def test_false_values(self):
        for val in ("0", "false", "no", "off", "random"):
            with patch.dict("os.environ", {"_TBF": val}):
                self.assertFalse(_bool_env("_TBF"), f"Expected False for {val!r}")

    def test_whitespace_stripped(self):
        with patch.dict("os.environ", {"_TBF": "  true  "}):
            self.assertTrue(_bool_env("_TBF"))


# ══════════════════════════════════════════════════════════════════════════════
# config.exceptions._float_env
# ══════════════════════════════════════════════════════════════════════════════

class FloatEnvTests(SimpleTestCase):
    def test_returns_default_when_not_set(self):
        import os; os.environ.pop("_TEST_FLOAT", None)
        self.assertEqual(_float_env("_TEST_FLOAT"), 0.0)
        self.assertEqual(_float_env("_TEST_FLOAT", default=5.0), 5.0)

    def test_parses_float(self):
        with patch.dict("os.environ", {"_TFF": "3.14"}):
            self.assertAlmostEqual(_float_env("_TFF"), 3.14)

    def test_returns_default_on_non_numeric(self):
        with patch.dict("os.environ", {"_TFF": "abc"}):
            self.assertEqual(_float_env("_TFF", default=99.0), 99.0)

    def test_returns_default_on_empty_string(self):
        with patch.dict("os.environ", {"_TFF": ""}):
            self.assertEqual(_float_env("_TFF", default=7.0), 7.0)

    def test_returns_default_on_negative(self):
        with patch.dict("os.environ", {"_TFF": "-1.0"}):
            self.assertEqual(_float_env("_TFF", default=2.0), 2.0)

    def test_zero_is_valid(self):
        with patch.dict("os.environ", {"_TFF": "0"}):
            self.assertEqual(_float_env("_TFF", default=5.0), 0.0)

    def test_integer_string_parsed(self):
        with patch.dict("os.environ", {"_TFF": "30"}):
            self.assertEqual(_float_env("_TFF"), 30.0)


# ══════════════════════════════════════════════════════════════════════════════
# config.api._check_db / _check_cache / health_view
# ══════════════════════════════════════════════════════════════════════════════

class CheckDbTests(SimpleTestCase):
    def test_returns_ok_true_on_success(self):
        cursor_mock = MagicMock()
        cursor_mock.__enter__ = lambda s: cursor_mock
        cursor_mock.__exit__ = lambda s, *a: None
        txn_mock = MagicMock()
        txn_mock.atomic.return_value.__exit__.return_value = False
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", txn_mock):
            conn_mock.cursor.return_value = cursor_mock
            result = config_api._check_db()
        self.assertTrue(result["ok"])
        self.assertIsNotNone(result["latency_ms"])
        self.assertIsInstance(result["latency_ms"], int)

    def test_returns_ok_false_on_exception(self):
        txn_mock = MagicMock()
        txn_mock.atomic.return_value.__exit__.return_value = False
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", txn_mock):
            conn_mock.cursor.side_effect = Exception("db down")
            result = config_api._check_db()
        self.assertFalse(result["ok"])
        self.assertIsNone(result["latency_ms"])

    def _reset_probe_cache(self):
        config_api._schema_probe_cache = {"at": None, "schema": None, "result": None}

    def _probe_cursor(self, found_tables):
        cursor_mock = MagicMock()
        cursor_mock.__enter__ = lambda s: cursor_mock
        cursor_mock.__exit__ = lambda s, *a: None
        cursor_mock.fetchall.return_value = [(t,) for t in found_tables]
        return cursor_mock

    def _probe_txn(self):
        txn_mock = MagicMock()
        txn_mock.atomic.return_value.__exit__.return_value = False
        return txn_mock

    def _probe_calls(self, cursor_mock):
        return [c for c in cursor_mock.execute.call_args_list if "information_schema" in str(c)]

    def test_schema_probe_healthy_schema_ok(self):
        """R12-P09: healthy tenant schema -> db ok, schema_ok True, no missing."""
        self._reset_probe_cache()
        tables = list(config_api._SCHEMA_PROBE_TABLES)
        cursor_mock = self._probe_cursor(tables)
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", self._probe_txn()):
            conn_mock.schema_name = "tenant1"
            conn_mock.cursor.return_value = cursor_mock
            result = config_api._check_db()
        self.assertTrue(result["ok"])
        self.assertTrue(result["schema_ok"])
        self.assertEqual(result["missing_tables"], [])

    def test_schema_probe_flags_missing_table(self):
        """R12-P09: a schema missing one expected table -> schema_ok False,
        missing_tables names exactly the missing table; db ok stays True."""
        self._reset_probe_cache()
        tables = list(config_api._SCHEMA_PROBE_TABLES)
        cursor_mock = self._probe_cursor(tables[:-1])
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", self._probe_txn()):
            conn_mock.schema_name = "tenant1"
            conn_mock.cursor.return_value = cursor_mock
            result = config_api._check_db()
        self.assertTrue(result["ok"])
        self.assertFalse(result["schema_ok"])
        self.assertEqual(result["missing_tables"], [tables[-1]])

    def test_schema_probe_skipped_on_public_schema(self):
        """R12-P09: on the public host the probe is skipped (tenant tables
        do not exist there) - schema_ok True, and the information_schema
        query never runs."""
        self._reset_probe_cache()
        cursor_mock = self._probe_cursor([])
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", self._probe_txn()):
            conn_mock.schema_name = "public"
            conn_mock.cursor.return_value = cursor_mock
            result = config_api._check_db()
        self.assertTrue(result["ok"])
        self.assertTrue(result["schema_ok"])
        self.assertEqual(result["missing_tables"], [])
        self.assertEqual(self._probe_calls(cursor_mock), [])

    def test_schema_probe_error_reports_schema_not_down(self):
        """R12-P09: a probe query failure must not flip ok to False (down) -
        connectivity already proved fine, so it reports schema_ok False
        (degraded) with every table unproven."""
        self._reset_probe_cache()
        tables = list(config_api._SCHEMA_PROBE_TABLES)
        cursor_mock = MagicMock()
        cursor_mock.__enter__ = lambda s: cursor_mock
        cursor_mock.__exit__ = lambda s, *a: None
        cursor_mock.fetchall.side_effect = Exception("information_schema down")
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", self._probe_txn()):
            conn_mock.schema_name = "tenant1"
            conn_mock.cursor.return_value = cursor_mock
            result = config_api._check_db()
        self.assertTrue(result["ok"])
        self.assertFalse(result["schema_ok"])
        self.assertEqual(result["missing_tables"], tables)

    def test_schema_probe_failed_is_not_cached(self):
        """R12-P09: a failed probe is re-checked on the next request, never
        cached - a schema that recovers must stop reporting degraded."""
        self._reset_probe_cache()
        tables = list(config_api._SCHEMA_PROBE_TABLES)
        cursor_mock = self._probe_cursor(tables[:-1])
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", self._probe_txn()):
            conn_mock.schema_name = "tenant1"
            conn_mock.cursor.return_value = cursor_mock
            first = config_api._check_db()
            self.assertFalse(first["schema_ok"])
            cursor_mock.fetchall.return_value = [(t,) for t in tables]
            second = config_api._check_db()
        self.assertTrue(second["schema_ok"])
        self.assertEqual(second["missing_tables"], [])

    def test_schema_probe_ok_is_cached_within_ttl(self):
        """R12-P09: an evaluated ok probe is cached 1h per schema - a second
        call does not re-run the information_schema query."""
        self._reset_probe_cache()
        tables = list(config_api._SCHEMA_PROBE_TABLES)
        cursor_mock = self._probe_cursor(tables)
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", self._probe_txn()):
            conn_mock.schema_name = "tenant1"
            conn_mock.cursor.return_value = cursor_mock
            first = config_api._check_db()
            self.assertTrue(first["schema_ok"])
            cursor_mock.fetchall.return_value = []
            second = config_api._check_db()
        self.assertTrue(second["schema_ok"])
        self.assertEqual(len(self._probe_calls(cursor_mock)), 1)

    def test_schema_probe_recaches_on_schema_change(self):
        """R12-P09: the cache is keyed by schema name - a different schema
        re-probes instead of reusing the first schema's verdict."""
        self._reset_probe_cache()
        tables = list(config_api._SCHEMA_PROBE_TABLES)
        cursor_mock = self._probe_cursor(tables)
        with patch("config.api.connection") as conn_mock, patch("config.api.transaction", self._probe_txn()):
            conn_mock.schema_name = "tenant1"
            conn_mock.cursor.return_value = cursor_mock
            first = config_api._check_db()
            self.assertTrue(first["schema_ok"])
            conn_mock.schema_name = "tenant2"
            cursor_mock.fetchall.return_value = []
            second = config_api._check_db()
        self.assertFalse(second["schema_ok"])
        self.assertEqual(second["missing_tables"], tables)


class CheckCacheTests(SimpleTestCase):
    def test_returns_ok_true_when_value_round_trips(self):
        with patch("config.api.cache") as cache_mock:
            cache_mock.get.return_value = "1"
            result = config_api._check_cache()
        self.assertTrue(result["ok"])
        self.assertIsInstance(result["latency_ms"], int)

    def test_returns_ok_false_when_value_missing(self):
        with patch("config.api.cache") as cache_mock:
            cache_mock.get.return_value = None
            result = config_api._check_cache()
        self.assertFalse(result["ok"])

    def test_returns_ok_false_on_cache_exception(self):
        with patch("config.api.cache") as cache_mock:
            cache_mock.set.side_effect = Exception("redis down")
            result = config_api._check_cache()
        self.assertFalse(result["ok"])
        self.assertIsNone(result["latency_ms"])


class DatabaseOptionsTests(SimpleTestCase):
    """R12-P08: DATABASES default OPTIONS carry a bounded connect_timeout."""

    def test_databases_has_connect_timeout(self):
        from django.conf import settings

        options = settings.DATABASES["default"].get("OPTIONS", {})
        self.assertIn("connect_timeout", options)
        self.assertGreaterEqual(options["connect_timeout"], 2)
        self.assertLessEqual(options["connect_timeout"], 5)


class HealthViewTests(SimpleTestCase):
    def _request(self, tenant=None, user=None):
        # Run 8 G3b W5 (A-49): health_view is a DRF @api_view now — a direct call
        # needs a real HttpRequest (DRF dispatch asserts it). Anonymous callers get
        # the coarse status/checks/time payload; schema + tenant only for
        # authenticated callers, so the tenant tests pass an authenticated user.
        from rest_framework.test import APIRequestFactory, force_authenticate

        req = APIRequestFactory().get("/api/health/")
        if user is not None:
            force_authenticate(req, user=user)
        req.tenant = tenant
        return req

    def _admin_user(self):
        user = MagicMock()
        user.is_authenticated = True
        user.is_active = True
        return user

    # OPS-5-B: health_view now has five checks: db, cache, celery, channel_layer, media.
    # Tests that need all-ok must patch all five so env-specific probes don't leak in.
    _CELERY_OK = {"ok": True, "detail": "celery_off: CELERY_BROKER_URL not set (by design)"}
    _CHANNEL_OK = {"ok": True, "detail": "ok"}
    _MEDIA_OK = {"ok": True, "detail": "/media"}

    def _patch_all_ok(self):
        """Context-manager stack that makes all five probes return ok."""
        return (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 5}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 2}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        )

    def test_all_ok_returns_200(self):
        with (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 5}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 2}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request())
        self.assertEqual(response.status_code, 200)
        body = response.data
        self.assertEqual(body["status"], "ok")

    def test_db_down_returns_503(self):
        with (
            patch.object(config_api, "_check_db", return_value={"ok": False, "latency_ms": None}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 2}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request())
        self.assertEqual(response.status_code, 503)
        body = response.data
        self.assertEqual(body["status"], "down")

    def test_cache_down_returns_200_degraded(self):
        with (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 5}),
            patch.object(config_api, "_check_cache", return_value={"ok": False, "latency_ms": None}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request())
        self.assertEqual(response.status_code, 200)
        body = response.data
        self.assertEqual(body["status"], "degraded")

    def test_response_includes_checks_key(self):
        with (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 1}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 1}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request())
        body = response.data
        self.assertIn("db", body["checks"])
        self.assertIn("cache", body["checks"])

    def test_tenant_included_when_present(self):
        tenant = SimpleNamespace(id=42, slug="demo", name="Demo Resto")
        with (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 1}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 1}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request(tenant=tenant, user=self._admin_user()))
        body = response.data
        self.assertEqual(body["tenant"]["id"], 42)
        self.assertEqual(body["tenant"]["slug"], "demo")

    def test_no_tenant_returns_null(self):
        with patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 1}):
            with patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 1}):
                response = config_api.health_view(self._request(tenant=None, user=self._admin_user()))
        body = response.data
        self.assertIsNone(body["tenant"])

    def test_schema_probe_failed_returns_200_degraded(self):
        """R12-P09: a failed schema probe maps to degraded (200), never down -
        one tenant broken is not a platform outage."""
        with (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 5, "schema_ok": False, "missing_tables": ["menu_order"]}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 2}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request())
        self.assertEqual(response.status_code, 200)
        body = response.data
        self.assertEqual(body["status"], "degraded")

    def test_schema_probe_healthy_keeps_ok(self):
        """R12-P09: healthy schema -> db ok unchanged, status ok, new keys present
        (authenticated request, so missing_tables is not A-49-stripped)."""
        with (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 5, "schema_ok": True, "missing_tables": []}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 2}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request(user=self._admin_user()))
        self.assertEqual(response.status_code, 200)
        body = response.data
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["checks"]["db"]["schema_ok"])
        self.assertEqual(body["checks"]["db"]["missing_tables"], [])

    def test_missing_tables_hidden_from_anonymous(self):
        """R12-P09 / A-49: anonymous callers keep the schema_ok boolean but
        never the missing_tables list (schema internals)."""
        with (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 5, "schema_ok": False, "missing_tables": ["menu_order"]}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 2}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request())
        body = response.data
        self.assertEqual(body["status"], "degraded")
        self.assertFalse(body["checks"]["db"]["schema_ok"])
        self.assertNotIn("missing_tables", body["checks"]["db"])

    def test_missing_tables_shown_to_authenticated(self):
        """R12-P09 / A-49: authenticated callers see the missing_tables list."""
        with (
            patch.object(config_api, "_check_db", return_value={"ok": True, "latency_ms": 5, "schema_ok": False, "missing_tables": ["menu_order"]}),
            patch.object(config_api, "_check_cache", return_value={"ok": True, "latency_ms": 2}),
            patch.object(config_api, "_check_celery", return_value=self._CELERY_OK),
            patch.object(config_api, "_check_channel_layer", return_value=self._CHANNEL_OK),
            patch.object(config_api, "_check_media", return_value=self._MEDIA_OK),
        ):
            response = config_api.health_view(self._request(user=self._admin_user()))
        body = response.data
        self.assertEqual(body["status"], "degraded")
        self.assertEqual(body["checks"]["db"]["missing_tables"], ["menu_order"])


# ══════════════════════════════════════════════════════════════════════════════
# tenancy.tiering feature-flag helpers
# ══════════════════════════════════════════════════════════════════════════════

class NormalizePlanFeatureFlagKeyTests(SimpleTestCase):
    def test_strips_whitespace(self):
        self.assertEqual(normalize_plan_feature_flag_key("  customer_reservations  "), "customer_reservations")

    def test_lowercases(self):
        self.assertEqual(normalize_plan_feature_flag_key("CUSTOMER_RESERVATIONS"), "customer_reservations")

    def test_none_returns_empty(self):
        self.assertEqual(normalize_plan_feature_flag_key(None), "")

    def test_empty_returns_empty(self):
        self.assertEqual(normalize_plan_feature_flag_key(""), "")

    def test_known_key_returned_as_is(self):
        self.assertEqual(normalize_plan_feature_flag_key("advanced_analytics"), "advanced_analytics")


class IsValidPlanFeatureFlagKeyTests(SimpleTestCase):
    def test_known_key_valid(self):
        for key in PLAN_FEATURE_FLAG_CATALOG:
            self.assertTrue(is_valid_plan_feature_flag_key(key), f"{key!r} should be valid")

    def test_unknown_key_invalid(self):
        self.assertFalse(is_valid_plan_feature_flag_key("unknown_feature"))

    def test_none_invalid(self):
        self.assertFalse(is_valid_plan_feature_flag_key(None))

    def test_empty_invalid(self):
        self.assertFalse(is_valid_plan_feature_flag_key(""))

    def test_whitespace_padded_known_key_valid(self):
        first_key = next(iter(PLAN_FEATURE_FLAG_CATALOG))
        self.assertTrue(is_valid_plan_feature_flag_key(f"  {first_key}  "))

    def test_uppercase_known_key_valid(self):
        first_key = next(iter(PLAN_FEATURE_FLAG_CATALOG))
        self.assertTrue(is_valid_plan_feature_flag_key(first_key.upper()))


class PlanFeatureFlagCatalogTests(SimpleTestCase):
    def test_returns_list(self):
        result = plan_feature_flag_catalog()
        self.assertIsInstance(result, list)

    def test_length_matches_catalog(self):
        result = plan_feature_flag_catalog()
        self.assertEqual(len(result), len(PLAN_FEATURE_FLAG_CATALOG))

    def test_each_entry_has_required_fields(self):
        for entry in plan_feature_flag_catalog():
            self.assertIn("key", entry)
            self.assertIn("label", entry)
            self.assertIn("description", entry)

    def test_keys_match_catalog(self):
        catalog_keys = set(PLAN_FEATURE_FLAG_CATALOG.keys())
        result_keys = {entry["key"] for entry in plan_feature_flag_catalog()}
        self.assertEqual(catalog_keys, result_keys)

    def test_labels_are_non_empty_strings(self):
        for entry in plan_feature_flag_catalog():
            self.assertIsInstance(entry["label"], str)
            self.assertTrue(entry["label"], f"label for {entry['key']!r} is empty")
