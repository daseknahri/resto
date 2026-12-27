"""Kepoli next95 Track B: other admin-queue ?status= lanes.

Residual (next94 B): rating-moderation queue garbage ?status=
was belted, but the same silent-empty shape remained on the
driver-incidents SOS board (raw filter), the admin delivery-jobs
board (raw filter; ?tenant_id= int() respelling fresh same
door) and the admin tier-upgrade list (strip/lower filter) --
a typo read as "no cases/jobs/requests". Fresh same door:
incident action str()-coerced + strip/lower (" Acknowledge "
acknowledged an SOS). Exact enum text only now, refused before
any query/audit; absent/empty keeps the unfiltered list, exact
values (the FE filters) unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

from accounts.models import DeliveryJob, DriverIncident
from accounts.views import (
    AdminDeliveryJobListView,
    AdminDriverIncidentsView,
)
from sales.views import AdminTierUpgradeRequestListView


def _req(params=None, data=None):
    return SimpleNamespace(query_params=params or {}, data=data or {})


class Next95BIncidentsTests(TransactionTestCase):
    def _fake(self):
        fake = MagicMock()
        fake.Status = DriverIncident.Status
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.__getitem__.return_value = []
        fake.objects.select_related.return_value = qs
        fake.objects.filter.return_value.count.return_value = 0
        return fake

    def test_garbage_status_refused_before_query(self):
        for value in ("garbage", "OPEN", " open ", "acknowledge"):
            with self.subTest(value=value):
                fake = self._fake()
                with patch("accounts.models.DriverIncident", fake):
                    resp = AdminDriverIncidentsView().get(
                        _req({"status": value}))
                self.assertEqual(resp.status_code, 400, resp.data)
                fake.objects.select_related.assert_not_called()

    def test_exact_or_absent_status_proceeds(self):
        for params in ({}, {"status": ""}, {"status": "open"},
                       {"status": "acknowledged"},
                       {"status": "resolved"}):
            with self.subTest(params=params):
                fake = self._fake()
                with patch("accounts.models.DriverIncident", fake):
                    resp = AdminDriverIncidentsView().get(
                        _req(params))
                self.assertEqual(resp.status_code, 200, resp.data)

    def _post(self, data):
        incident = SimpleNamespace(
            status=DriverIncident.Status.OPEN,
            acknowledged_at=None, acknowledged_by_user_id=None,
            resolved_at=None, resolved_by_user_id=None,
            save=MagicMock())
        fake = MagicMock()
        fake.Status = DriverIncident.Status
        chain = fake.objects.select_related.return_value
        chain.filter.return_value.first.return_value = incident
        req = _req(data=data)
        req.user = SimpleNamespace(id=7)
        with patch("accounts.models.DriverIncident", fake), \
                patch("accounts.delivery_scale.serialize_incident",
                      return_value={"id": 5}):
            resp = AdminDriverIncidentsView().post(req, incident_id=5)
        return resp, fake, incident

    def test_respelled_action_refused_before_lookup(self):
        for value in (" Acknowledge ", "ACKNOWLEDGE", "resolve ",
                      123, True, None, ""):
            with self.subTest(value=repr(value)):
                resp, fake, incident = self._post({"action": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                fake.objects.select_related.assert_not_called()
                incident.save.assert_not_called()

    def test_exact_action_proceeds(self):
        resp, _fake, incident = self._post(
            {"action": "acknowledge"})
        self.assertEqual(resp.status_code, 200, resp.data)
        incident.save.assert_called()


class Next95BDeliveryJobsTests(TransactionTestCase):
    def _get(self, params):
        fake = MagicMock()
        fake.Status = DeliveryJob.Status
        fake.objects.select_related.side_effect = RuntimeError(
            "reached-lookup")
        with patch("accounts.models.DeliveryJob", fake), \
                patch("sales.audit.log_admin_action") as audit:
            try:
                resp = AdminDeliveryJobListView().get(_req(params))
            except RuntimeError:
                return None, fake, audit
        return resp, fake, audit

    def test_garbage_status_refused_before_audit(self):
        for value in ("garbage", "SEARCHING", " searching ",
                      "picked-up"):
            with self.subTest(value=value):
                resp, fake, audit = self._get({"status": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)
                audit.assert_not_called()
                fake.objects.select_related.assert_not_called()

    def test_respelled_tenant_id_refused_before_audit(self):
        for value in ("1_0", "+5", "٥", " 5 ", "5.0", "-5", "0"):
            with self.subTest(value=value):
                resp, fake, audit = self._get(
                    {"tenant_id": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)
                audit.assert_not_called()

    def test_exact_or_absent_proceeds_past_belt(self):
        for params in ({}, {"status": ""},
                       {"status": "searching"},
                       {"status": "arrived_at_customer"},
                       {"tenant_id": "5"},
                       {"status": "frozen", "tenant_id": "12"}):
            with self.subTest(params=params):
                resp, _fake, audit = self._get(params)
                self.assertIsNone(resp)  # reached the lookup
                audit.assert_called()


class Next95BTierUpgradeTests(TransactionTestCase):
    def _get(self, params):
        with patch("sales.views.schema_context",
                   side_effect=RuntimeError("reached-query")) as ctx:
            try:
                resp = AdminTierUpgradeRequestListView().get(
                    _req(params))
            except RuntimeError:
                return None, ctx
        return resp, ctx

    def test_garbage_status_refused_before_query(self):
        for value in ("garbage", "PENDING", " pending ",
                      "cancelled"):
            with self.subTest(value=value):
                resp, ctx = self._get({"status": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)
                ctx.assert_not_called()

    def test_exact_or_absent_proceeds_past_belt(self):
        for params in ({}, {"status": ""}, {"status": "pending"},
                       {"status": "approved"},
                       {"status": "canceled"}):
            with self.subTest(params=params):
                resp, ctx = self._get(params)
                self.assertIsNone(resp)  # reached the query
                ctx.assert_called()
