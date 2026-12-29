"""Kepoli next120 Track B: money/checkout/fingerprint.

Recorded lead (next119 B residual) verified on base: the
Google provider identity C1 lanes refused (next119), but
the customer-typed name lane (_name_control_error, phone/
email/profile doors, next106) and the admin customer
search belt (next99) still judged C0/DEL only -- a C1
control (\\x80-\\x9f) in a typed name stored verbatim on
the customer row, and a C1 admin search ran verbatim
against the PII list. C1 controls now refuse at both
doors; exact non-ASCII names keep their pinned shape.
Wallet OFF.
"""
import itertools
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from accounts.models import Customer
from accounts.views import CustomerEmailVerifyView

_customer_seq = itertools.count(120001)
_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return f"10.120.{n // 250}.{n % 250 + 1}"


def _session(req):
    data = {}
    req.session = MagicMock()
    req.session.get = lambda k, d=None: data.get(k, d)
    req.session.__setitem__ = lambda s, k, v: data.__setitem__(k, v)
    req.session.pop = lambda k, d=None: data.pop(k, d)
    return req


class Next120BNameControlC1Tests(SimpleTestCase):
    def test_c1_typed_name_refused(self):
        from accounts.views import _name_control_error

        for bad in ("A\x80lice", "A\x9flice", "A\x85lice"):
            with self.subTest(name=repr(bad)):
                resp = _name_control_error(bad)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400)

    def test_sound_typed_name_passes(self):
        from accounts.views import _name_control_error

        for good in ("Alice", "مطعم الأطلس", "Renée", ""):
            with self.subTest(name=repr(good)):
                self.assertIsNone(_name_control_error(good))


class Next120BEmailVerifyNameC1Tests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _email_verify(self, name):
        req = _session(self.factory.post(
            "/api/customer/auth/email/verify/",
            {"email": "alice@example.com", "code": "123456",
             "name": name}, format="json",
            REMOTE_ADDR=_unique_ip()))
        customer = Customer(
            id=next(_customer_seq), name="",
            email="alice@example.com", email_verified=True)
        customer.save = MagicMock()
        with patch("accounts.views._verify_customer_otp") as otp, \
                patch("accounts.views.Customer.objects") as objects:
            otp.return_value = (True, None)
            filter_mock = MagicMock()
            filter_mock.__getitem__.return_value = []
            objects.filter.return_value = filter_mock
            objects.create.return_value = customer
            objects.get_or_create.return_value = (customer, True)
            view = CustomerEmailVerifyView()
            resp = view.post(view.initialize_request(req))
        return resp, otp

    def test_c1_name_refused_before_otp(self):
        for bad in ("A\x80lice", "A\x9flice"):
            with self.subTest(name=repr(bad)):
                resp, otp = self._email_verify(bad)
                self.assertEqual(resp.status_code, 400, resp.data)
                otp.assert_not_called()


class Next120BAdminCustomerSearchC1Tests(SimpleTestCase):
    def test_c1_admin_search_refused(self):
        from accounts.views import AdminCustomerListView

        for bad in ("ali\x80ce", "ali\x9fce", "ali\x85ce"):
            with self.subTest(search=repr(bad)):
                resp = AdminCustomerListView().get(SimpleNamespace(
                    query_params={"search": bad},
                    user=SimpleNamespace(id=1)))
                self.assertEqual(resp.status_code, 400, resp.data)
