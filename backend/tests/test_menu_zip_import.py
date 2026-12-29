"""Menu Pro batch ZIP import (29 Dec 2026): app-given form, multilingual
rows + photos land as drafts, blank price never invented, unsafe
archives refused. Unit-level with fake models (no DB)."""
import io
import zipfile

from django.test import SimpleTestCase

from menu.zip_import import (
    COLUMNS, ZipImportError, build_template_zip, import_zip,
)


class _QS:
    def __init__(self, rows):
        self.rows = rows

    def exists(self):
        return bool(self.rows)

    def count(self):
        return len(self.rows)


class _Manager:
    def __init__(self, model):
        self.model = model

    def all(self):
        return list(self.model.rows)

    def count(self):
        return len(self.model.rows)

    def create(self, **kwargs):
        obj = self.model(**kwargs)
        self.model.rows.append(obj)
        return obj

    def filter(self, **kwargs):
        rows = self.model.rows
        if "category" in kwargs:
            rows = [r for r in rows if r.category is kwargs["category"]]
        if "name__iexact" in kwargs:
            rows = [r for r in rows
                    if r.name.lower() == kwargs["name__iexact"].lower()]
        return _QS(rows)


def _fake_model():
    class Fake:
        rows = []

        def __init__(self, **kwargs):
            self.name_i18n = {}
            self.__dict__.update(kwargs)

        def save(self, update_fields=None):
            pass

    Fake.objects = _Manager(Fake)
    return Fake


def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


HEADER = ",".join(COLUMNS)


def _row(**kw):
    vals = {c: "" for c in COLUMNS}
    vals.update(kw)
    return ",".join(f'"{vals[c]}"' if "," in vals[c] else vals[c]
                    for c in COLUMNS)


class ZipImportTests(SimpleTestCase):
    def setUp(self):
        self.Category = _fake_model()
        self.Dish = _fake_model()
        self.stored = []

    def _import(self, raw, **kw):
        def store(base, data, tenant_slug, build_absolute_uri):
            if data == b"not-an-image":
                raise ValueError("bad image")
            self.stored.append(base)
            return f"https://cdn.example/{base}"

        return import_zip(
            raw, default_super_cat=object(),
            make_slug=lambda name, model: name.lower().replace(" ", "-"),
            category_model=self.Category, dish_model=self.Dish,
            store_photo=store, **kw)

    def test_template_zip_is_the_form(self):
        zf = zipfile.ZipFile(io.BytesIO(build_template_zip()))
        names = zf.namelist()
        self.assertIn("menu.csv", names)
        self.assertIn("README.txt", names)
        self.assertTrue(any(n.startswith("photos/") for n in names))
        readme = zf.read("README.txt").decode()
        self.assertIn("NEVER invent", readme)
        self.assertIn("name_ar", zf.read("menu.csv").decode("utf-8-sig"))

    def test_unchanged_template_imports_nothing(self):
        result = self._import(build_template_zip())
        self.assertEqual(result["created_dishes"], 0)
        self.assertEqual(result["skipped"], 2)
        self.assertEqual([e["code"] for e in result["errors"]],
                         ["exampleSkipped", "exampleSkipped"])

    def test_multilingual_rows_and_photo_land_as_drafts(self):
        csv_text = "\n".join([
            HEADER,
            _row(category_fr="Plats", category_ar="الأطباق",
                 category_en="Mains", name_fr="Tajine poulet",
                 name_ar="طاجين دجاج", name_en="Chicken tajine",
                 description_fr="Citron confit", price="45,50",
                 photo="tajine.jpg", available="yes", tags="populaire;maison"),
            _row(category_fr="Plats", name_fr="Couscous", price="40",
                 available="non"),
        ])
        raw = _zip({"menu.csv": csv_text, "photos/tajine.jpg": b"jpeg-bytes",
                    "notes.exe": b"MZ"})
        result = self._import(raw)
        self.assertEqual(result["created_dishes"], 2)
        self.assertEqual(result["created_categories"], 1)
        self.assertEqual(result["photos_attached"], 1)
        dish = self.Dish.rows[0]
        self.assertFalse(dish.is_published)          # draft, never auto
        self.assertEqual(str(dish.price), "45.50")   # comma decimal kept
        self.assertEqual(dish.name_i18n["ar"], "طاجين دجاج")
        self.assertEqual(dish.name_i18n["en"], "Chicken tajine")
        self.assertEqual(self.Category.rows[0].name_i18n["en"], "Mains")
        self.assertEqual(dish.tags, ["populaire", "maison"])
        self.assertFalse(self.Dish.rows[1].is_available)
        self.assertIn("fileIgnored", [e["code"] for e in result["errors"]])

    def test_blank_price_skipped_never_invented_and_duplicate_named(self):
        csv_text = "\n".join([
            HEADER,
            _row(category_fr="Plats", name_fr="Soupe", price=""),
            _row(category_fr="Plats", name_fr="Tajine", price="45"),
            _row(category_fr="Plats", name_fr="tajine", price="50"),
        ])
        result = self._import(_zip({"menu.csv": csv_text}))
        self.assertEqual(result["created_dishes"], 1)
        codes = [e["code"] for e in result["errors"]]
        self.assertEqual(codes, ["invalidPrice", "duplicate"])
        self.assertEqual(result["errors"][0]["row"], 2)

    def test_photo_auto_match_by_item_name_and_missing_named(self):
        csv_text = "\n".join([
            HEADER,
            _row(category_fr="Plats", name_fr="Jus d'orange", price="15"),
            _row(category_fr="Plats", name_fr="Soupe", price="20",
                 photo="absente.jpg"),
        ])
        raw = _zip({"menu.csv": csv_text,
                    "photos/jus-d-orange.png": b"png",
                    "photos/bad.jpg": b"not-an-image"})
        result = self._import(raw)
        self.assertEqual(result["photos_attached"], 1)
        self.assertIn("photoMissing", [e["code"] for e in result["errors"]])
        self.assertEqual(self.Dish.rows[1].image_url, "")

    def test_zip_slip_and_missing_menu_csv_refused(self):
        with self.assertRaises(ZipImportError) as ctx:
            self._import(_zip({"../menu.csv": HEADER, "menu.csv": HEADER}))
        self.assertEqual(ctx.exception.code, "unsafe_zip")
        with self.assertRaises(ZipImportError) as ctx:
            self._import(_zip({"photos/a.jpg": b"x"}))
        self.assertEqual(ctx.exception.code, "no_menu_csv")
        with self.assertRaises(ZipImportError):
            self._import(b"not a zip at all")

    def test_folder_wrapped_and_semicolon_csv_accepted(self):
        header = ";".join(COLUMNS)
        row = ";".join(["Plats", "", "", "Tajine", "", "", "", "", "",
                        "45", "", "", "", ""])
        raw = _zip({"mon-menu/menu.csv": header + "\n" + row,
                    "mon-menu/photos/tajine.jpg": b"jpg"})
        result = self._import(raw)
        self.assertEqual(result["created_dishes"], 1)
        self.assertEqual(result["photos_attached"], 1)

    def test_plan_language_cap_trims_with_warning(self):
        csv_text = "\n".join([
            HEADER,
            _row(category_fr="Plats", name_fr="Tajine", name_ar="طاجين",
                 name_en="Tajine EN", price="45"),
        ])
        result = self._import(_zip({"menu.csv": csv_text}), max_languages=1)
        self.assertEqual(list(self.Dish.rows[0].name_i18n), ["fr"])
        self.assertIn("translationsTrimmed",
                      [e["code"] for e in result["errors"]])
