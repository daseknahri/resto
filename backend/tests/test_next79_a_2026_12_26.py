"""Kepoli next79 Track A: HappyHour category_ids real-int belt.

Fresh (next78 A residual): validate_days now refuses bool days, but
category_ids in the same serializer went straight into
Category.objects.filter(id__in=cat_ids) and the ``i not in
valid_ids`` check -- True == 1 and 1.0 == 1, so a bool/float id
scoped the rule to category 1 never typed as an id, and a
list/dict element could crash the query instead of a clean
validation error. Only real int ids reach the query now; unknown
real ids still refuse as unknown, [] (all categories) unchanged.
Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from menu.serializers import HappyHourSerializer

BASE = {"name": "Happy Hour", "days": [0, 1], "start_time": "16:00",
        "end_time": "19:00", "percent_off": 20, "is_active": True}


def _serializer(cat_ids):
    return HappyHourSerializer(data={**BASE, "category_ids": cat_ids})


def _category_mock(valid=(1,)):
    mock = MagicMock()
    mock.objects.filter.return_value.values_list.return_value = \
        list(valid)
    return mock


class Next79ATests(SimpleTestCase):
    def test_non_int_category_ids_refused_before_query(self):
        for cat_ids in ([True], [False], [1.0], ["1"], [None],
                        [[1]], [{"id": 1}], [1, True], [1, 2.0]):
            with self.subTest(cat_ids=repr(cat_ids)):
                mock = _category_mock()
                with patch("menu.models.Category", mock):
                    s = _serializer(cat_ids)
                    self.assertFalse(s.is_valid())
                self.assertIn("category_ids", s.errors)
                mock.objects.filter.assert_not_called()

    def test_real_category_ids_still_pass(self):
        for cat_ids in ([1], [], [1, 1]):
            with self.subTest(cat_ids=cat_ids):
                mock = _category_mock()
                with patch("menu.models.Category", mock):
                    s = _serializer(cat_ids)
                    self.assertTrue(s.is_valid(), s.errors)

    def test_unknown_real_id_still_refused_as_unknown(self):
        mock = _category_mock(valid=(1,))
        with patch("menu.models.Category", mock):
            s = _serializer([2])
            self.assertFalse(s.is_valid())
        self.assertIn("category_ids", s.errors)
        self.assertIn("Unknown", str(s.errors["category_ids"]))
