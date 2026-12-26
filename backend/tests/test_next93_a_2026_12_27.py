"""Kepoli next93 Track A: translate + deletion-reason belts.

Residual (next92 A): ETA cap 180 verified as the FE contract
(PREP_MINUTES_MAX in orderHandling.js + OwnerProfile stepper),
not a product ruling -- kept, eye question, no code change.
Fresh hunt (settings/account lane): TranslateView str()-coerced
text/target_lang/source_lang, so a list/dict/number text was
sent to the provider as its repr (burning translation credit)
and a garbage source_lang was echoed/accepted; deletion
reason str()-coerced and truncated [:500] into the stored
reason/audit/email. Real text within cap only now, refused
before any provider call/mutation; absent/fitting unchanged.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from tenancy.api import OwnerDeletionRequestView, TranslateView


@override_settings(OPENROUTER_API_KEY="test-key")
class Next93ATranslateTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(data=data)
        with patch("tenancy.api._can_edit_tenant_menu",
                   return_value=True), \
                patch.object(TranslateView, "_call_openrouter",
                             return_value="bonjour") as mock_call:
            resp = TranslateView().post(req)
            return resp, mock_call

    def test_text_nonstring_refused(self):
        for value in (["hello"], {"t": "hello"}, 123, True):
            with self.subTest(value=repr(value)):
                resp, mock_call = self._post(
                    {"text": value, "target_lang": "fr"})
                self.assertEqual(resp.status_code, 400, resp.data)
                mock_call.assert_not_called()

    def test_lang_nonstring_or_garbage_source_refused(self):
        for data in ({"text": "hello", "target_lang": ["fr"]},
                     {"text": "hello", "target_lang": 123},
                     {"text": "hello", "target_lang": "fr",
                      "source_lang": ["en"]},
                     {"text": "hello", "target_lang": "fr",
                      "source_lang": "xx"},
                     {"text": "hello", "target_lang": "fr",
                      "source_lang": 123}):
            with self.subTest(data=repr(data)):
                resp, mock_call = self._post(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                mock_call.assert_not_called()

    def test_fitting_proceeds(self):
        for data in ({"text": "hello", "target_lang": "fr"},
                     {"text": "hello", "target_lang": "FR",
                      "source_lang": "en"},
                     {"text": "hello", "target_lang": "ar",
                      "source_lang": "auto"},
                     {"text": "hello", "target_lang": "en",
                      "source_lang": None}):
            with self.subTest(data=repr(data)):
                resp, mock_call = self._post(data)
                self.assertEqual(resp.status_code, 200, resp.data)
                mock_call.assert_called_once()


class Next93ADeletionReasonTests(TransactionTestCase):
    def _post(self, data):
        user = SimpleNamespace(
            is_tenant_owner=True, tenant_id=7, email="o@x.ma")
        tenant = SimpleNamespace(id=7, pk=7, slug="resto",
                                 name="Resto")
        req = SimpleNamespace(data=data, user=user, tenant=tenant)
        return OwnerDeletionRequestView().post(req)

    def test_reason_nonstring_or_overlong_refused(self):
        for value in (["closing"], {"r": "closing"}, 123, True,
                      "x" * 501):
            with self.subTest(value=repr(value)[:40]):
                resp = self._post({"reason": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_reason")
