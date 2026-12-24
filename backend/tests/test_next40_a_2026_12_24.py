"""Kepoli next40 Track A: settings-import body/mode/container/i18n.

Carried (next39 residual): the admin tenant settings-import door
read a non-object body as {} and dropped it silently instead of a
clean bad_body 400.
Fresh: a falsy garbage ``mode`` (False/0/"") defaulted to the
destructive "replace" import; falsy non-list ``dishes``/``options``
containers (False/0/"") read as [] so the menu wipe imported empty
categories; non-string i18n text str()-coerced to "['x']" and was
stored. All refuse before any wipe. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next40ATests(TransactionTestCase):
    def test_settings_import_nonobject_body_and_bad_mode_refused(self):
        from sales.views import AdminTenantSettingsImportView

        for bad in ([{"categories": []}], "import", 123, True):
            with self.subTest(body=bad):
                resp = AdminTenantSettingsImportView().post(
                    SimpleNamespace(data=bad, user=None), tenant_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_body")
        for mode in (False, 0, "", None, ["dry_run"], 123):
            with self.subTest(mode=mode):
                resp = AdminTenantSettingsImportView().post(
                    SimpleNamespace(
                        data={"mode": mode, "payload": {"categories": []}},
                        user=None),
                    tenant_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_mode")

    def test_settings_import_falsy_containers_refused(self):
        from sales.views import _validate_settings_import_payload

        for bad in (False, 0, "", {"dish": 1}):
            with self.subTest(dishes=bad):
                with self.assertRaises(ValueError):
                    _validate_settings_import_payload(
                        [{"name": "Mains", "dishes": bad}], None)
            with self.subTest(options=bad):
                with self.assertRaises(ValueError):
                    _validate_settings_import_payload(
                        [{"name": "Mains", "dishes": [
                            {"name": "Tagine", "options": bad}]}], None)
        # Clean / missing / null containers still pass.
        _validate_settings_import_payload(
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "options": []}]}], None)
        _validate_settings_import_payload([{"name": "Mains"}], None)
        _validate_settings_import_payload(
            [{"name": "Mains", "dishes": None}], None)

    def test_settings_import_i18n_text_nonstring_refused(self):
        from sales.views import _coerce_i18n_dict

        for bad in (["Tagine"], 123, True, {"fr": "x"}):
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    _coerce_i18n_dict({"fr": bad}, field_name="name_i18n",
                                      max_length=150)
        self.assertEqual(
            _coerce_i18n_dict({"fr": " Tajine ", "ar": ""},
                              field_name="name_i18n", max_length=150),
            {"fr": "Tajine"})
