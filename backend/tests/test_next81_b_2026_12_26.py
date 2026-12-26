"""Kepoli next81 Track B: staff-invite email shape belt.

Fresh (next80 B residual): profile/OTP/admin-PATCH doors apply
_email_shape_ok (<=254, exactly one @, non-empty local/domain, no
whitespace) on the untruncated address, but the staff-invite door
truncated to 254 via _strict_text_value BEFORE its regex and the
regex admits whitespace -- "a b@example.com" created a staff
account, and a 255-char address was silently stored truncated to
a different 254-char address. Same shape on the untruncated
address now (domain-dot regex kept), hard 400 before any create.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.views import OwnerStaffListCreateView

BAD_EMAILS = (
    "a b@example.com",
    "a@exam ple.com",
    "a\tb@example.com",
    "a" * 243 + "@example.com",    # 255 chars: was truncated to .co
    "a" * 250 + "@example.com",    # 262 chars
)


class Next81BTests(SimpleTestCase):
    def _post(self, email):
        import accounts.models as accts
        created = SimpleNamespace(
            id=20, email=email.strip().lower(), username="amina")
        with patch.object(accts.User, "objects") as obj_mock:
            obj_mock.filter.return_value.exists.return_value = False
            obj_mock.create_user.return_value = created
            resp = OwnerStaffListCreateView().post(SimpleNamespace(
                data={"name": "Amina Staff", "email": email},
                tenant=None))
        return resp, obj_mock

    def test_bad_email_refused_no_create(self):
        for email in BAD_EMAILS:
            with self.subTest(email=email[:40], length=len(email)):
                resp, obj_mock = self._post(email)
                self.assertEqual(resp.status_code, 400, resp.data)
                obj_mock.create_user.assert_not_called()

    def test_plain_valid_email_still_creates(self):
        resp, obj_mock = self._post("Amina@Example.com")
        self.assertEqual(resp.status_code, 201, resp.data)
        _args, kwargs = obj_mock.create_user.call_args
        self.assertEqual(kwargs["email"], "amina@example.com")

    def test_missing_and_dotless_email_still_refused(self):
        for email in ("", "notanemail", "amina@localhost"):
            with self.subTest(email=email):
                resp, obj_mock = self._post(email)
                self.assertEqual(resp.status_code, 400, resp.data)
                obj_mock.create_user.assert_not_called()
