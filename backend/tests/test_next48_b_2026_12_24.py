"""Kepoli next48 Track B: marketplace url/branch/item-slug lanes.

Carried (next47 residuals): the marketplace lane stores
delivery_location_url only when it starts with a lowercase
http:// or https:// (anything else is stored ""), resolves the
branch through ``data.get("branch") or ""`` (falsy garbage reads
as no branch; a truthy container crashes resolution into an
unstamped order), and reads an item's slug exactly (no dish_slug
fallback, no strip -- a missing/padded slug is refused) -- yet
the fingerprint modelled none of it: a retry respelling a
dropped URL or a falsy branch false-mismatched, while a
dish_slug-only or padded-slug replay returned the clean order.
Marketplace now canonicalises exactly those lanes; direct keeps
its serializer spellings (dish_slug fallback, stripped slug).
Wallet OFF.
"""
from django.test import TransactionTestCase


class Next48BTests(TransactionTestCase):
    def _fp(self, data, source="marketplace"):
        from menu.order_service import \
            checkout_idempotency_fingerprint as fp
        return fp(data, source=source)

    def test_marketplace_url_scheme_absorb(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        clean = self._fp(base)
        # Non-http(s)-prefix URLs are stored "" by the lane.
        for url in ("javascript:alert(1)", "data:text/html,x",
                    "ftp://maps.example/pin", "//maps.example/pin",
                    "maps.example/pin", "HTTPS://maps.example/pin",
                    "Http://maps.example/pin", " https://x.example "):
            with self.subTest(url=url):
                # The padded https URL strips to a kept URL, so it
                # is not absorbed; every other spelling is "".
                if url.strip().startswith("https://"):
                    self.assertNotEqual(
                        self._fp({**base,
                                  "delivery_location_url": url}), clean)
                else:
                    self.assertEqual(
                        self._fp({**base,
                                  "delivery_location_url": url}), clean)
        kept = self._fp({**base,
                         "delivery_location_url":
                         "https://maps.example/Pin?A=B"})
        self.assertNotEqual(kept, clean)
        # Garbage type is refused by strict-text: distinct.
        self.assertNotEqual(
            self._fp({**base, "delivery_location_url": 123}), clean)
        # Direct lane stores the URL verbatim: no absorb there.
        self.assertNotEqual(
            self._fp({**base,
                      "delivery_location_url": "ftp://maps.example/pin"},
                     source="direct"),
            self._fp(base, source="direct"))

    def test_branch_garbage_absorb(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        for source in ("marketplace", "direct"):
            clean = self._fp(base, source=source)
            # Falsy garbage reads as no branch (``or ""``).
            for branch in (0, False, [], {}, ""):
                with self.subTest(source=source, branch=branch):
                    self.assertEqual(
                        self._fp({**base, "branch": branch},
                                 source=source), clean)
            # A truthy container crashes resolution into an
            # unstamped order: one canonical lane, distinct from
            # the default-branch (missing) order.
            unstamped = self._fp({**base, "branch": ["main"]},
                                 source=source)
            self.assertNotEqual(unstamped, clean)
            self.assertEqual(
                self._fp({**base, "branch": {"slug": "main"}},
                         source=source), unstamped)
            # A real slug still differs; garbage scalars name no
            # active branch and stay distinct.
            self.assertNotEqual(
                self._fp({**base, "branch": "main"}, source=source),
                clean)
            self.assertNotEqual(
                self._fp({**base, "branch": 123}, source=source), clean)

    def test_marketplace_item_slug_exact(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        clean = self._fp(base)
        # No dish_slug fallback and no strip on this lane: each of
        # these is refused there, so none may replay the clean
        # order.
        for item in ({"dish_slug": "tagine", "qty": 1},
                     {"slug": "", "dish_slug": "tagine", "qty": 1},
                     {"slug": 0, "dish_slug": "tagine", "qty": 1},
                     {"slug": " tagine ", "qty": 1},
                     {"slug": "tagine ", "qty": 1}):
            with self.subTest(item=item):
                self.assertNotEqual(
                    self._fp({**base, "items": [item]}), clean)
        # Direct keeps the fallback / strip spellings.
        direct_clean = self._fp(base, source="direct")
        self.assertEqual(
            self._fp({**base, "items": [
                {"dish_slug": "tagine", "qty": 1}]}, source="direct"),
            direct_clean)
        self.assertEqual(
            self._fp({**base, "items": [
                {"slug": " tagine ", "qty": 1}]}, source="direct"),
            direct_clean)
