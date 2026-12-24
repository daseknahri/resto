"""Store track B (24 Dec 2026) — pharmacy/parapharmacy guardrails.

Morocco law 17-04 (per brief): medicines may not be sold or delivered
online; parapharmacy/cosmetics may. Kepoli therefore never
transactions a medicine on any channel (P1 WhatsApp handoff, P2
direct/marketplace checkout, staff append, reorder) for ANY tenant
type — a retail tenant selling medicines online is the same offence
as a pharmacy tenant doing it, and in-store pharmacy dispensing
(prescription/lot/expiry workflow) is out of scope for this product.

Detection is accident-prevention, not compliance proof: explicit
owner flags (attributes.regulated_medicine / prescription_only)
plus a curated FR/EN/AR name/category lexicon of INNs and common
Moroccan brand names. A determined owner can rename a product past
any keyword list; owner attestation + moderation stay required
(see record store-b-pharmacy-2026-12-24.md).

Also enforced here, same "cannot verify/sell online" logic:
- attributes.expiry_date in the past -> product_expired;
  present-but-unparseable -> product_expiry_unverified.
- attributes.min_age >= 18 -> age_restricted_online (guest COD
  checkout has no age verification at all).
Pure helpers, no DB (dish may be a model row or a stub).
"""
import re
import unicodedata
from datetime import date

MEDICINE_CODE = "medicine_not_sold_online"

# Normalised (accent-stripped, lower-case) single tokens. INNs,
# Moroccan/European brand names, and generic medicine words.
_MEDICINE_TOKENS = frozenset({
    # generic words
    "medicament", "medicaments", "medicine", "medicines",
    "ordonnance", "prescription", "antibiotique", "antibiotiques",
    "antibiotic", "antibiotics", "antalgique", "antalgiques",
    "antihistaminique", "antihistaminiques", "corticoide",
    "corticoides", "contraceptif", "contraceptifs", "contraceptive",
    # analgesics / anti-inflammatories
    "paracetamol", "doliprane", "dafalgan", "efferalgan", "aspirine",
    "aspirin", "aspegic", "ibuprofene", "ibuprofen", "advil",
    "nurofen", "diclofenac", "voltaren", "ketoprofene", "tramadol",
    "codeine", "morphine",
    # antibiotics / antivirals (suffixes below cover families)
    "amoxicilline", "amoxicillin", "augmentin", "aciclovir",
    "oseltamivir",
    # chronic / prescription staples
    "insuline", "insulin", "metformine", "metformin", "omeprazole",
    "salbutamol", "ventoline", "cetirizine", "loratadine",
    "prednisolone", "dexamethasone", "hydrocortisone",
    "sildenafil", "viagra",
    # Arabic
    "دواء", "أدوية", "ادوية", "باراسيتامول", "أنسولين", "انسولين",
})

# Multi-word phrases matched on the normalised text.
_MEDICINE_PHRASES = (
    "anti inflammatoire", "anti inflammatoires",
    "pilule contraceptive", "sirop antitussif",
    "مضاد حيوي", "وصفة طبية",
)

# INN family suffixes: a token ENDING in one of these is a medicine
# (amoxicilline, azithromycine, omeprazole, losartan, atorvastatine,
# diazepam, fluoxetine, ciprofloxacine, doxycycline, fluconazole).
_MEDICINE_SUFFIXES = (
    "cilline", "cillin", "mycine", "mycin", "prazole", "sartan",
    "statine", "statin", "azepam", "oxetine", "floxacine",
    "floxacin", "cycline", "conazole",
)

_CATEGORY_TOKENS = frozenset({
    "medicament", "medicaments", "medicine", "medicines",
    "ordonnance", "prescription", "antibiotique", "antibiotiques",
    "antalgique", "antalgiques", "أدوية", "ادوية",
})

_FLAG_KEYS = ("regulated_medicine", "prescription_only")
_TRUTHY = frozenset({"true", "1", "yes", "oui"})


def _normalise(text) -> str:
    if not isinstance(text, str):
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.lower()


def _tokens(text):
    return re.findall(r"[^\W_]+", _normalise(text), flags=re.UNICODE)


def _text_is_medicine(text, *, category=False) -> bool:
    normalised = _normalise(text)
    if any(phrase in normalised for phrase in _MEDICINE_PHRASES):
        return True
    tokens = _tokens(text)
    lexicon = _CATEGORY_TOKENS if category else _MEDICINE_TOKENS
    for token in tokens:
        if token in lexicon:
            return True
        if not category and len(token) > 6 and token.endswith(
                _MEDICINE_SUFFIXES):
            return True
    return False


def _attrs(dish) -> dict:
    attrs = getattr(dish, "attributes", None)
    return attrs if isinstance(attrs, dict) else {}


def _flagged(dish) -> bool:
    attrs = _attrs(dish)
    for key in _FLAG_KEYS:
        raw = attrs.get(key)
        if raw is True:
            return True
        if isinstance(raw, str) and raw.strip().lower() in _TRUTHY:
            return True
    return False


def medicine_block_reason(dish):
    """MEDICINE_CODE when this product must never be transacted
    online, else None. Checks explicit flags, product name (+i18n),
    category name (+i18n), and combo components (one level)."""
    try:
        if _flagged(dish):
            return MEDICINE_CODE
        if _text_is_medicine(getattr(dish, "name", "")):
            return MEDICINE_CODE
        name_i18n = getattr(dish, "name_i18n", None)
        if isinstance(name_i18n, dict):
            for value in name_i18n.values():
                if _text_is_medicine(value):
                    return MEDICINE_CODE
        category = getattr(dish, "category", None)
        if category is not None:
            if _text_is_medicine(getattr(category, "name", ""),
                                 category=True):
                return MEDICINE_CODE
            cat_i18n = getattr(category, "name_i18n", None)
            if isinstance(cat_i18n, dict):
                for value in cat_i18n.values():
                    if _text_is_medicine(value, category=True):
                        return MEDICINE_CODE
        # A combo containing a medicine is a medicine sale.
        components = getattr(dish, "combo_components", None)
        if components is not None:
            rows = components.all() if hasattr(components, "all") else components
            for row in rows or []:
                comp = getattr(row, "component", None)
                if comp is not None and medicine_block_reason(comp):
                    return MEDICINE_CODE
    except Exception:
        # Never let a guard bug break ordinary ordering; the explicit
        # flag/name checks above run first and are exception-safe on
        # plain data. (Combo prefetch errors land here.)
        return None
    return None


def product_block_reason(dish, *, today=None):
    """First online-sale block code for this product, or None.

    medicine_not_sold_online | product_expired |
    product_expiry_unverified | age_restricted_online
    """
    reason = medicine_block_reason(dish)
    if reason:
        return reason
    attrs = _attrs(dish)
    raw_expiry = attrs.get("expiry_date")
    if isinstance(raw_expiry, str) and raw_expiry.strip():
        try:
            expiry = date.fromisoformat(raw_expiry.strip())
        except ValueError:
            return "product_expiry_unverified"
        if expiry < (today or date.today()):
            return "product_expired"
    raw_age = attrs.get("min_age")
    if raw_age is not None and str(raw_age).strip() != "":
        try:
            min_age = int(str(raw_age).strip())
        except (TypeError, ValueError):
            return "age_restricted_online"
        if min_age >= 18:
            return "age_restricted_online"
    return None


BLOCK_DETAILS = {
    MEDICINE_CODE: (
        "Medicines are not sold or delivered online. "
        "Please ask in store."),
    "product_expired": "This product is past its expiry date.",
    "product_expiry_unverified": (
        "This product's expiry date could not be verified."),
    "age_restricted_online": (
        "Age-restricted products cannot be ordered online."),
}
