"""Menu Pro batch ZIP import (29 Dec 2026).

The app hands the owner a ZIP *form* (README + menu.csv + photos/) so a
human or an AI can fill the whole menu in one pass, in French, Arabic
and English, then upload the same ZIP back. Everything lands as DRAFT
for the review screen - a ZIP never publishes anything, and a blank
price is never invented (the row is skipped and named back).

Safety: the archive is read fully in memory, nothing is extracted to
disk and nothing is executed. Entry names are validated (no absolute
paths, no ``..``, no drive letters, no symlinks, no encrypted entries),
with caps on entry count, per-file and total uncompressed size, and
compression ratio (zip-bomb guard). Only ``menu.csv`` and image files
under ``photos/`` are read; anything else is ignored and named back.
Photos go through the same decode/optimize/storage path as the normal
image upload (Pillow re-encode to WebP), so a polyglot file cannot
land as-is.

Columns (menu.csv, header row required, comma or semicolon):
    category_fr, category_ar, category_en,
    name_fr, name_ar, name_en,
    description_fr, description_ar, description_en,
    price, photo, available, tags, allergens
Legacy aliases category_name / dish_name / description map to the
French columns. Primary name/description = French, else Arabic, else
English; every provided language is kept in name_i18n /
description_i18n (trimmed only if the tenant plan allows fewer
languages than provided, with a warning - never silently).
"""
import csv
import io
import posixpath
import re
import unicodedata
import uuid
import zipfile
from datetime import datetime
from decimal import Decimal, InvalidOperation

MAX_ZIP_BYTES = 30 * 1024 * 1024          # uploaded archive
MAX_ENTRIES = 600
MAX_TOTAL_UNCOMPRESSED = 80 * 1024 * 1024
MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_PHOTO_BYTES = 8 * 1024 * 1024         # same cap as image upload
MAX_ROWS = 500
MAX_RATIO = 100                           # uncompressed/compressed
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
LOCALES = ("fr", "ar", "en")

COLUMNS = [
    "category_fr", "category_ar", "category_en",
    "name_fr", "name_ar", "name_en",
    "description_fr", "description_ar", "description_en",
    "price", "photo", "available", "tags", "allergens",
]
_ALIASES = {
    "category_name": "category_fr", "category": "category_fr",
    "dish_name": "name_fr", "name": "name_fr", "dish": "name_fr",
    "description": "description_fr", "desc": "description_fr",
    "photo_file": "photo", "image": "photo", "image_file": "photo",
    "is_available": "available", "availability": "available",
}

_README = """KEPOLI MENU FORM - fill this folder, zip it, upload it back
============================================================

HOW IT WORKS (3 steps)
1. Fill menu.csv - one line per item. Keep the first line (column names) exactly as it is.
2. Put item photos in the photos/ folder.
3. Zip the whole folder (menu.csv + photos/) and upload the ZIP in Kepoli.
   Everything arrives as DRAFT: you check names and prices, then publish.
   Nothing becomes visible to customers by itself.

FOR AN AI ASSISTANT FILLING THIS FORM
- Output exactly: menu.csv (UTF-8, comma-separated, header unchanged) + photos/ images.
- One row per item. Fill name_fr, name_ar, name_en when you know them;
  leave a language blank rather than guessing a translation.
- price = selling price in MAD as a plain number (45 or 45.50). NEVER invent
  a price: if the price is unknown, leave it blank - that row will be skipped
  and reported, which is correct.
- category_fr/ar/en = the menu section (e.g. Plats / الأطباق / Mains).
  Reuse the exact same category spelling on every row of that section.
- photo = the file name inside photos/ (e.g. tajine-poulet.jpg), or blank.
  If blank, a photo file named like the item (tajine-poulet.jpg for
  "Tajine poulet") is matched automatically.
- available = yes or no (blank = yes). tags/allergens: words separated by ;
- Delete the two "Exemple -" rows before uploading (they are skipped anyway).
- Do not add other files or scripts; only menu.csv and photos are read.

COLUMNS
category_fr, category_ar, category_en   section name per language
name_fr, name_ar, name_en               item name per language (at least one)
description_fr/ar/en                    short description per language (optional)
price                                   MAD, plain number, required
photo                                   file name in photos/ (optional)
available                               yes/no (optional)
tags, allergens                         optional, separated by ;
"""

_EXAMPLE_ROWS = [
    ["Plats", "الأطباق", "Mains", "Exemple - Tajine poulet", "مثال - طاجين دجاج",
     "Example - Chicken tajine", "Poulet, citron confit, olives", "", "",
     "45", "", "yes", "", ""],
    ["Boissons", "المشروبات", "Drinks", "Exemple - Jus d'orange", "مثال - عصير برتقال",
     "Example - Orange juice", "Presse minute", "", "", "15", "", "yes", "", ""],
]


def build_template_zip() -> bytes:
    """The app-given form: README (AI instructions) + menu.csv + photos/."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.txt", _README)
        csv_buf = io.StringIO()
        writer = csv.writer(csv_buf)
        writer.writerow(COLUMNS)
        writer.writerows(_EXAMPLE_ROWS)
        # BOM so Excel shows Arabic/French correctly on open.
        zf.writestr("menu.csv", "\ufeff" + csv_buf.getvalue())
        zf.writestr("photos/README.txt",
                    "Put item photos in this folder (jpg, png, webp).\n"
                    "Name each file in the photo column of menu.csv,\n"
                    "or name the file like the item: tajine-poulet.jpg\n")
    return buf.getvalue()


class ZipImportError(Exception):
    """Fatal, owner-readable failure (nothing was imported)."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _entry_problem(info):
    name = info.filename
    if info.flag_bits & 0x1:
        return "encrypted"
    # Symlink (unix file type in external attributes).
    if (info.external_attr >> 16) & 0o170000 == 0o120000:
        return "symlink"
    if "\\" in name or name.startswith("/") or re.match(r"^[a-zA-Z]:", name):
        return "unsafe_path"
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return "unsafe_path"
    if info.file_size > 10 * 1024 * 1024 and info.compress_size > 0 \
            and info.file_size / info.compress_size > MAX_RATIO:
        return "suspicious_ratio"
    return None


def _read_archive(raw: bytes):
    """Validate + read the archive in memory. Returns (csv_text, photos,
    warnings) where photos maps lower-cased basename -> bytes."""
    if len(raw) > MAX_ZIP_BYTES:
        raise ZipImportError("too_large", "ZIP too large (max 30 MB).")
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise ZipImportError("bad_zip", "That file is not a readable ZIP.")
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > MAX_ENTRIES:
        raise ZipImportError("too_many_files",
                             f"ZIP has too many files (max {MAX_ENTRIES}).")
    total = sum(i.file_size for i in infos)
    if total > MAX_TOTAL_UNCOMPRESSED:
        raise ZipImportError("too_large", "ZIP contents too large (max 80 MB).")

    warnings = []
    csv_candidates = []
    photos = {}
    seen = set()
    for info in infos:
        name = info.filename
        base = posixpath.basename(name)
        if name.startswith("__MACOSX/") or base in (".DS_Store", "Thumbs.db"):
            continue
        problem = _entry_problem(info)
        if problem:
            raise ZipImportError(
                "unsafe_zip",
                f"ZIP contains an unsafe file ({base}). Nothing was imported.")
        parts = [p for p in name.split("/") if p not in ("", ".")]
        lower_parts = [p.lower() for p in parts]
        if base.lower() == "menu.csv" and len(parts) <= 2:
            csv_candidates.append(info)
            continue
        if base.lower().startswith("readme"):
            continue
        ext = posixpath.splitext(base)[1].lower()
        if "photos" in lower_parts[:-1] and ext in PHOTO_EXTS:
            key = base.lower()
            if key in seen:
                warnings.append({"code": "fileIgnored", "file": base})
                continue
            seen.add(key)
            if info.file_size > MAX_PHOTO_BYTES:
                warnings.append({"code": "photoTooLarge", "file": base})
                continue
            photos[key] = (base, zf.read(info))
            continue
        warnings.append({"code": "fileIgnored", "file": base})

    if not csv_candidates:
        raise ZipImportError(
            "no_menu_csv",
            "No menu.csv found in the ZIP. Download the form, fill menu.csv, "
            "zip it with the photos folder, and upload that ZIP.")
    if len(csv_candidates) > 1:
        raise ZipImportError(
            "many_menu_csv",
            "The ZIP contains more than one menu.csv. Keep one menu.csv.")
    info = csv_candidates[0]
    if info.file_size > MAX_CSV_BYTES:
        raise ZipImportError("too_large", "menu.csv too large (max 2 MB).")
    data = zf.read(info)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    return text, photos, warnings


def _parse_rows(text):
    first = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if first.count(";") > first.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = []
    for raw in reader.fieldnames or []:
        key = str(raw or "").strip().lower().replace(" ", "_")
        headers.append(_ALIASES.get(key, key))
    reader.fieldnames = headers
    if "price" not in headers or not ({"name_fr", "name_ar", "name_en"} & set(headers)):
        raise ZipImportError(
            "missing_columns",
            "menu.csv must keep the form columns (name_fr/name_ar/name_en and "
            "price). Download the form again and copy your lines into it.")
    return list(reader)


def _clean(value, limit):
    return str(value or "").strip()[:limit]


def _i18n(row, prefix, limit, max_languages, warnings, row_num):
    values = {}
    for loc in LOCALES:
        text = _clean(row.get(f"{prefix}_{loc}"), limit)
        if text:
            values[loc] = text
    if max_languages and len(values) > max_languages:
        kept = dict(list(values.items())[:max_languages])
        warnings.append({"code": "translationsTrimmed", "row": row_num,
                         "name": next(iter(values.values()), "")})
        return kept
    return values


def _primary(values):
    for loc in LOCALES:
        if values.get(loc):
            return values[loc]
    return ""


def _parse_price(raw):
    text = str(raw or "").strip()
    text = re.sub(r"(?i)\s*(mad|dh|dirhams?|درهم)\s*$", "", text).strip()
    text = text.replace("\u00a0", "").replace(" ", "")
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    if not re.fullmatch(r"[0-9]+(\.[0-9]{1,2})?", text or ""):
        return None
    try:
        price = Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    if price < 0 or price > Decimal("999999.99"):
        return None
    return price


def _parse_available(raw):
    text = str(raw or "").strip().lower()
    if text in ("", "yes", "y", "true", "1", "oui", "نعم", "available"):
        return True
    if text in ("no", "n", "false", "0", "non", "لا", "unavailable", "sold out"):
        return False
    return None


def _photo_key(value):
    text = posixpath.splitext(str(value or ""))[0]
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w]+", " ", text.lower(), flags=re.UNICODE).strip()


def import_zip(raw, *, default_super_cat, make_slug, tenant_slug="public",
               build_absolute_uri=None, max_languages=3,
               category_model=None, dish_model=None, store_photo=None):
    """Import a filled form ZIP as drafts. Returns a result dict with
    created counts, skipped count and structured owner-word errors.
    Models/storage are injectable for tests; production defaults wire
    the real models and the shared image optimize/storage path."""
    if category_model is None or dish_model is None:
        from .models import Category, Dish
        category_model = category_model or Category
        dish_model = dish_model or Dish
    if store_photo is None:
        store_photo = _default_store_photo

    text, photos, warnings = _read_archive(raw)
    rows = _parse_rows(text)
    errors = list(warnings)
    created_categories = created_dishes = skipped = photos_attached = 0

    # Existing categories matched by any language name.
    cat_by_name = {}
    for cat in category_model.objects.all():
        names = [cat.name] + list((cat.name_i18n or {}).values())
        for n in names:
            if n:
                cat_by_name.setdefault(str(n).strip().lower(), cat)

    photo_by_key = {}
    for base, data in photos.values():
        photo_by_key.setdefault(_photo_key(base), []).append((base, data))

    for row_num, row in enumerate(rows, start=2):
        if row_num - 1 > MAX_ROWS:
            skipped += 1
            errors.append({"code": "rowCap", "row": row_num})
            break
        name_i18n = _i18n(row, "name", 200, max_languages, errors, row_num)
        cat_i18n = _i18n(row, "category", 150, max_languages, errors, row_num)
        name = _primary(name_i18n)
        cat_name = _primary(cat_i18n)
        price_raw = str(row.get("price") or "").strip()
        if not name and not cat_name and not price_raw:
            continue  # blank line
        if name.lower().startswith(("exemple", "example")):
            skipped += 1
            errors.append({"code": "exampleSkipped", "row": row_num, "name": name})
            continue
        if not name or not cat_name:
            skipped += 1
            errors.append({"code": "missingNameOrCategory", "row": row_num,
                           "name": name})
            continue
        price = _parse_price(price_raw)
        if price is None:
            skipped += 1
            errors.append({"code": "invalidPrice", "row": row_num,
                           "name": name, "price": price_raw})
            continue
        available = _parse_available(row.get("available"))
        if available is None:
            available = True
            errors.append({"code": "availableUnreadable", "row": row_num,
                           "name": name})

        category = None
        for candidate in [cat_name] + list(cat_i18n.values()):
            category = cat_by_name.get(candidate.strip().lower())
            if category:
                break
        if category is None:
            category = category_model.objects.create(
                super_category=default_super_cat,
                name=cat_name,
                name_i18n=cat_i18n,
                slug=make_slug(cat_name, category_model),
                position=category_model.objects.count(),
            )
            created_categories += 1
            for candidate in [cat_name] + list(cat_i18n.values()):
                cat_by_name.setdefault(candidate.strip().lower(), category)
        else:
            # Fill missing category translations, never overwrite.
            merged = dict(category.name_i18n or {})
            changed = False
            for loc, val in cat_i18n.items():
                if not merged.get(loc):
                    merged[loc] = val
                    changed = True
            if changed:
                category.name_i18n = merged
                category.save(update_fields=["name_i18n"])

        if dish_model.objects.filter(
                category=category, name__iexact=name).exists():
            skipped += 1
            errors.append({"code": "duplicate", "row": row_num,
                           "name": name, "category": cat_name})
            continue

        desc_i18n = _i18n(row, "description", 2000, max_languages,
                          errors, row_num)

        def _split(field):
            raw_val = str(row.get(field) or "")
            return [t.strip().lower()[:50]
                    for t in re.split(r"[;,|]", raw_val) if t.strip()][:20]

        # Photo: explicit file name wins; else unique name match.
        image_url = ""
        photo_ref = _clean(row.get("photo"), 255)
        photo_entry = None
        if photo_ref:
            base = posixpath.basename(photo_ref.replace("\\", "/"))
            photo_entry = photos.get(base.lower())
            if photo_entry is None:
                errors.append({"code": "photoMissing", "row": row_num,
                               "name": name, "file": base})
        else:
            matches = []
            for candidate in [name] + list(name_i18n.values()):
                matches = photo_by_key.get(_photo_key(candidate), [])
                if matches:
                    break
            if len(matches) == 1:
                photo_entry = matches[0]
        if photo_entry is not None:
            base, data = photo_entry
            try:
                image_url = store_photo(
                    base, data, tenant_slug=tenant_slug,
                    build_absolute_uri=build_absolute_uri) or ""
                if image_url:
                    photos_attached += 1
            except Exception:
                image_url = ""
                errors.append({"code": "photoInvalid", "row": row_num,
                               "name": name, "file": base})

        dish_model.objects.create(
            category=category,
            name=name,
            name_i18n=name_i18n,
            slug=make_slug(name, dish_model),
            description=_primary(desc_i18n),
            description_i18n=desc_i18n,
            price=price,
            image_url=image_url,
            tags=_split("tags"),
            allergens=_split("allergens"),
            is_published=False,   # ZIP rows are always drafts for review
            is_available=available,
            position=dish_model.objects.filter(category=category).count(),
        )
        created_dishes += 1

    return {
        "created_categories": created_categories,
        "created_dishes": created_dishes,
        "skipped": skipped,
        "photos_attached": photos_attached,
        "errors": errors[:50],
    }


def _default_store_photo(base, data, *, tenant_slug, build_absolute_uri):
    """Same path as ImageUploadView: Pillow decode + WebP re-encode,
    tenant-scoped storage path. Raises ValueError on a bad image."""
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage
    from tenancy.api import _optimize_image

    class _Upload(io.BytesIO):
        name = base

    optimized, ext, _ct, _variant = _optimize_image(
        _Upload(data), variant="dish")
    now = datetime.utcnow()
    rel_path = f"uploads/{tenant_slug}/{now:%Y/%m}/{uuid.uuid4().hex}.{ext}"
    saved = default_storage.save(rel_path, ContentFile(optimized))
    url = default_storage.url(saved)
    if url.startswith("/") and build_absolute_uri:
        url = build_absolute_uri(url)
    return url
