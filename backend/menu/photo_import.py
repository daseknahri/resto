"""Menu-photo import: photo → dish DRAFTS the owner confirms (16 Dec 2026).

Highest-leverage onboarding fix from the completeness hunt: a Tangier snack
with a paper menu should not type every dish. Flow is deliberately two-step
and human-gated:

1. extract — owner uploads a menu photo; a vision model (OpenRouter, same
   provider/key as AI translate) returns structured categories/dishes.
   NOTHING is written. Prices the model cannot read come back null and the
   owner must fill them; the model is told never to invent a price.
2. confirm — owner edits the draft table in the UI and confirms; only then
   are dishes created, as DRAFTS (is_published=False) for a final review
   before publishing. Duplicates against the existing menu are skipped.

The parse/sanitize layer is pure and unit-tested; the provider call is the
only network seam and fails honest (503 not_configured without a key).
"""
import base64
import io
import json
import re
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation

MAX_CATEGORIES = 30
# Newwork23-D: header-declared pixel cap before decode (bomb guard);
# keep in sync with tenancy.api.MAX_IMAGE_PIXELS.
MAX_IMAGE_PIXELS = 64_000_000
MAX_DISHES = 200
MAX_PRICE = Decimal("999999.99")

_PROMPT = (
    "You are reading a photograph of a restaurant menu (it may be in French, "
    "Arabic, Darija or English, prices in Moroccan dirhams MAD). Extract every "
    "category and dish you can actually read. Return ONLY valid JSON, no "
    "markdown fences, in exactly this shape:\n"
    '{"categories": [{"name": "Category", "dishes": [{"name": "Dish", '
    '"description": "", "price": 45.0}]}]}\n'
    "Rules: price is a number in MAD as printed (e.g. 45, 45.50); if a price "
    "is unreadable or absent use null — NEVER invent or guess a price. Keep "
    "dish names as printed. Description only if printed on the menu, else "
    "empty string. Skip drinks-only price lists only if they have no dish "
    "names. If the image is not a menu, return {\"categories\": []}."
)


class PhotoImportNotConfigured(Exception):
    pass


class PhotoImportProviderError(Exception):
    pass


def _clean_price(value):
    """Model price → Decimal string or None (owner must fill). Never invent."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        # Accept "45", "45,50", "45 DH", "45.00 MAD" — strip currency words.
        cleaned = re.sub(r"(?i)\b(dh|mad|dirhams?)\b", "", value).strip()
        cleaned = cleaned.replace(",", ".").replace(" ", "")
        value = cleaned
    if isinstance(value, bool):
        return None
    # Heavy37 B: a unicode/underscore model read parsed onto a
    # price; never invent -- unreadable spelling is price_missing.
    # Heavy48 B: exponent/".5"/"10." model reads too -- never
    # invent a price from a non-plain spelling.
    if isinstance(value, str) and not re.fullmatch(
            r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
        return None
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    # Next34 B fresh: quantize invented a price from a sub-cent
    # model read (45.005 -> 45.01). The module rule is never invent
    # a price: a sub-cent read is price_missing, owner fills it.
    # Bound before quantize so huge/non-finite reads refuse cleanly.
    if not price.is_finite() or price <= 0 or price > MAX_PRICE:
        return None
    if price != price.quantize(Decimal("0.01")):
        return None
    return str(price.quantize(Decimal("0.01")))


def parse_extraction(raw_text):
    """Parse + sanitize the model's JSON into draft rows. Pure function.

    Returns {"categories": [{name, dishes: [{name, description, price,
    price_missing}]}], "dish_count": n, "missing_price_count": n}.
    Tolerates markdown fences and surrounding prose; drops empty/duplicate
    dish names within a category; caps categories/dishes.
    """
    text = str(raw_text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {"categories": [], "dish_count": 0, "missing_price_count": 0}
    try:
        data = json.loads(text[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return {"categories": [], "dish_count": 0, "missing_price_count": 0}
    raw_categories = data.get("categories") if isinstance(data, dict) else None
    if not isinstance(raw_categories, list):
        return {"categories": [], "dish_count": 0, "missing_price_count": 0}

    categories = []
    dish_count = 0
    missing = 0
    for raw_cat in raw_categories[:MAX_CATEGORIES]:
        if not isinstance(raw_cat, dict):
            continue
        cat_name = str(raw_cat.get("name") or "").strip()[:150] or "Menu"
        dishes = []
        seen = set()
        raw_dishes = raw_cat.get("dishes")
        if not isinstance(raw_dishes, list):
            continue
        for raw_dish in raw_dishes:
            if dish_count >= MAX_DISHES:
                break
            if not isinstance(raw_dish, dict):
                continue
            name = str(raw_dish.get("name") or "").strip()[:200]
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            price = _clean_price(raw_dish.get("price"))
            if price is None:
                missing += 1
            dishes.append({
                "name": name,
                "description": str(raw_dish.get("description") or "").strip()[:500],
                "price": price,
                "price_missing": price is None,
            })
            dish_count += 1
        if dishes:
            categories.append({"name": cat_name, "dishes": dishes})
    return {
        "categories": categories,
        "dish_count": dish_count,
        "missing_price_count": missing,
    }


def prepare_image(upload):
    """Validate + downscale an uploaded menu photo to a JPEG data URL.

    Pillow fail-closed like ImageUploadView: undecodable bytes are rejected,
    never forwarded. Long edge capped at 1600px (menu text stays readable,
    provider payload stays sane).
    """
    from PIL import Image, UnidentifiedImageError
    from PIL.Image import DecompressionBombError

    try:
        img = Image.open(upload)
        if img.width * img.height > MAX_IMAGE_PIXELS:
            raise ValueError("Image dimensions too large.")
        img.verify()
        upload.seek(0)
        img = Image.open(upload)
        if img.width * img.height > MAX_IMAGE_PIXELS:
            raise ValueError("Image dimensions too large.")
        img.draft("RGB", (3200, 3200))  # JPEG: shrink during decode
        # Thumbnail BEFORE convert: converting first allocates a full-size
        # RGB copy of a phone photo only to shrink it right after.
        img.thumbnail((1600, 1600))
        img = img.convert("RGB")
    except ValueError:
        raise
    except (UnidentifiedImageError, DecompressionBombError, OSError) as exc:
        raise ValueError("Could not decode image. Upload a valid JPEG, PNG, or WEBP photo.") from exc
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def extract_menu_from_photo(upload):
    """Photo → sanitized draft structure. Raises PhotoImport* on failure."""
    from django.conf import settings as _settings

    api_key = getattr(_settings, "OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise PhotoImportNotConfigured("Menu photo import is not configured.")
    model = (
        getattr(_settings, "OPENROUTER_VISION_MODEL", "").strip()
        or getattr(_settings, "OPENROUTER_MODEL", "google/gemma-3-12b-it:free").strip()
    )
    site_url = getattr(_settings, "PUBLIC_MENU_BASE_URL", "").strip() or "https://restomenu.app"
    data_url = prepare_image(upload)
    payload = json.dumps({
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": _PROMPT},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }],
        "temperature": 0.1,
        "max_tokens": 4096,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": site_url,
            "X-Title": "Kepoli",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        raise PhotoImportProviderError(f"provider HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, KeyError, IndexError,
            json.JSONDecodeError) as exc:
        raise PhotoImportProviderError(str(exc)) from exc
    return parse_extraction(content)
