"""Kepoli next124 Track A: billing/signup/settings-import.

Fresh family verified on base: the settings-import header
text, slug/currency/image_url lanes refuse C0/DEL/C1 +
invisible bidi/format controls (next107-119), and the menu
serializers refuse them in names/descriptions/i18n
(next122 C), but the settings-import category/dish/option/
table name, description, label and i18n text lanes only
judged type/length -- control/invisible text imported
verbatim pre-wipe and spoofed the public menu identity
(a U+202E reverses what follows; a NUL crashes the row
create on Postgres). They now refuse pre-wipe like the
serializer belts. Multiline descriptions keep newline/tab,
ZWNJ/ZWJ + LRM/RLM/ALM script marks and exact non-ASCII
stay allowed; slug/currency/image and clone lanes unchanged.
Wallet OFF.
"""
from django.test import SimpleTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e", "\u2066",
       "\u200b", "\u2028", "\ufeff")
BAD_MULTI = ("\x00", "\x85", "\u202e", "\ufeff")


def _validate(categories=None, tables=None):
    from sales.views import (
        _validate_settings_import_payload as validate,
    )

    return validate(categories or [], tables or [])


class Next124ASettingsImportTextBeltTests(SimpleTestCase):
    def test_bad_category_name_description_refused(self):
        for bad in BAD:
            with self.subTest(field="name", bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains" + bad + "today"}])
        for bad in BAD_MULTI:
            with self.subTest(field="description",
                              bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains",
                                "description":
                                "Fresh" + bad + "daily"}])

    def test_bad_dish_name_description_refused(self):
        for bad in BAD:
            with self.subTest(field="name", bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains", "dishes": [
                        {"name": "Tajine" + bad + "Royal"}]}])
        for bad in BAD_MULTI:
            with self.subTest(field="description",
                              bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains", "dishes": [
                        {"name": "Tajine",
                         "description":
                         "Slow" + bad + "cooked"}]}])

    def test_bad_option_name_and_table_label_refused(self):
        for bad in BAD:
            with self.subTest(field="option", bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains", "dishes": [
                        {"name": "Tajine", "options": [
                            {"name": "Extra" + bad + "sauce"}]}]}])
            with self.subTest(field="table", bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _validate([], [{"label":
                                    "Table" + bad + "1"}])

    def test_bad_i18n_text_refused(self):
        for bad in BAD:
            with self.subTest(field="name_i18n", bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains",
                                "name_i18n": {
                                    "fr": "Plats" + bad + "x"}}])
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains", "dishes": [
                        {"name": "Tajine",
                         "name_i18n": {
                             "ar": "طاجين" + bad + "x"}}]}])
        for bad in BAD_MULTI:
            with self.subTest(field="description_i18n",
                              bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains",
                                "description_i18n": {
                                    "fr": "Frais" + bad + "x"}}])
                with self.assertRaises(ValueError):
                    _validate([{"name": "Mains", "dishes": [
                        {"name": "Tajine", "options": [
                            {"name": "Sauce",
                             "name_i18n": {
                                 "fr": "Sauce" + bad + "x"}}]}]}])

    def test_sound_import_text_still_valid(self):
        # Multiline descriptions, ZWJ/RLM script marks and
        # exact non-ASCII keep their pinned shapes.
        _validate(
            [{"name": "مريم\u200dالزهراء\u200f",
              "description": "Line one\nLine two\tend",
              "description_i18n": {
                  "fr": "Ligne un\nLigne deux"},
              "name_i18n": {"fr": "Plats du jour"},
              "dishes": [{
                  "name": "Tajine Royal",
                  "description": "Slow cooked\nserves two",
                  "options": [{"name": "Extra sauce"}]}]}],
            [{"label": "Table 1"}])
