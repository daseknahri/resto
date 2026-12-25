"""Kepoli next61 Track C: derived hand-in retry key distinctness.

Fresh (next60 C residual): the derived retry idempotency key
f"{key}:retry:{id}"[:120] truncates back to the original key for a
120-char key (terminal replay then exhausts retries), and keys
differing only near the tail / terminal ids differing past the
truncation point collapse onto one derived key. The derived key
must stay within 120, never equal the original, and stay distinct
per original key and per terminal row. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next61CTests(TransactionTestCase):
    def test_derived_retry_key_short_unchanged(self):
        from accounts.cash_service import _derived_handin_retry_key

        self.assertEqual(
            _derived_handin_retry_key("abc", 7), "abc:retry:7")
        key = "k" * 110
        derived = _derived_handin_retry_key(key, 7)
        self.assertEqual(derived, f"{key}:retry:7")
        self.assertLessEqual(len(derived), 120)

    def test_derived_retry_key_long_distinct(self):
        from accounts.cash_service import _derived_handin_retry_key

        key = "k" * 120
        derived = _derived_handin_retry_key(key, 7)
        self.assertLessEqual(len(derived), 120)
        self.assertNotEqual(derived, key)
        # Distinct per terminal row, even for large ids.
        self.assertNotEqual(
            _derived_handin_retry_key(key, 7),
            _derived_handin_retry_key(key, 8))
        self.assertNotEqual(
            _derived_handin_retry_key(key, 123456789),
            _derived_handin_retry_key(key, 123456790))
        # Distinct per original key differing only at the tail.
        other = "k" * 119 + "z"
        self.assertNotEqual(
            _derived_handin_retry_key(key, 7),
            _derived_handin_retry_key(other, 7))
        # Deterministic: same inputs, same derived key (replay
        # finds the fresh row it minted).
        self.assertEqual(
            _derived_handin_retry_key(key, 7),
            _derived_handin_retry_key(key, 7))
