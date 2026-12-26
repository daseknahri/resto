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
_TRUTHY = frozenset({"true", "1", "yes", "oui", "on"})


# Heavy39 C: zero-width/format chars and Arabic tatweel split a
# medicine token past the lexicon ("Paraceta\u200bmol", tatweel in
# the Arabic word for medicine) -- they carry no meaning in a
# product name, so drop them before tokenising.
_FORMAT_CHARS = frozenset(
    "\u00ad\u0640\u200b\u200c\u200d\u200e\u200f"
    "\u202a\u202b\u202c\u202d\u202e\u2060\ufeff")


# Heavy41 C: Cyrillic/Greek lookalike letters spell a medicine
# past the Latin lexicon ("P\u0430racetamol" with a Cyrillic a,
# "D\u03bfliprane" with a Greek omicron) -- fold them to the
# Latin letter they imitate before tokenising.
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0455": "s", "\u0456": "i", "\u0458": "j",
    "\u03b1": "a", "\u03b2": "b", "\u03b5": "e", "\u03b7": "n",
    "\u03b9": "i", "\u03ba": "k", "\u03bc": "u", "\u03bd": "v",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t", "\u03c5": "u",
    "\u03c7": "x", "\u03c9": "w",
})


# Heavy42 C: symbol leetspeak inside a word ("Dolipr@ne") -- fold
# before tokenising, the tokenizer would split on the symbol.
_SYMBOL_LEET = str.maketrans({"@": "a", "$": "s"})


def _normalise(text) -> str:
    if not isinstance(text, str):
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(
        c for c in decomposed
        if not unicodedata.combining(c) and c not in _FORMAT_CHARS)
    return stripped.lower().translate(_HOMOGLYPHS).translate(
        _SYMBOL_LEET)


def _tokens(text):
    return re.findall(r"[^\W_]+", _normalise(text), flags=re.UNICODE)


# Heavy39 C: dosage-concatenated catalogue names ("Doliprane1000",
# "Paracetamol500mg", "Amoxicilline500") -- the stem before a
# trailing dosage is the medicine word.
_DOSAGE_TAIL = re.compile(
    r"^(.+?)(\d+(?:[.,]\d+)?(?:mg|mcg|ug|ml|g|iu|%)?)$")


# Heavy42 C: digit leetspeak ("D0liprane", "P4r4cetamol",
# "1buprofene") -- judged as an extra variant of every token, so
# joined separator-split windows fold too. Ordinary catalogue
# numbers stay safe: "B12"->"biz", "SPF50"->"spfso", "Omega3"->
# "omegae" match no lexicon token or INN suffix.
_LEET_DIGITS = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
     "8": "b"})


def _leet_fold(token):
    return token.translate(_LEET_DIGITS)


def _token_variants(token):
    """Token plus its Arabic definite-article / dosage stems."""
    variants = {token}
    # Heavy39 C: definite-article forms missed the lexicon.
    if token.startswith("\u0627\u0644") and len(token) > 4:
        variants.add(token[2:])
    match = _DOSAGE_TAIL.match(token)
    if match:
        variants.add(match.group(1))
    variants |= {_leet_fold(v) for v in list(variants)}
    return variants


def _text_is_medicine(text, *, category=False) -> bool:
    normalised = _normalise(text)
    tokens = _tokens(text)
    # Heavy42 C: hyphenated phrases ("Anti-inflammatoire",
    # "Sirop-antitussif") never contain the spaced phrase in the
    # raw normalised text -- judge the joined-token form (and its
    # leet fold, "4nti inflammatoire") as well.
    _joined = " ".join(tokens)
    _joined_leet = " ".join(_leet_fold(t) for t in tokens)
    if any(phrase in normalised or phrase in _joined
           or phrase in _joined_leet
           for phrase in _MEDICINE_PHRASES):
        return True
    lexicon = _CATEGORY_TOKENS if category else _MEDICINE_TOKENS
    for token in tokens:
        for variant in _token_variants(token):
            if variant in lexicon:
                return True
            if not category and len(variant) > 6 and variant.endswith(
                    _MEDICINE_SUFFIXES):
                return True
    # Heavy41 C: separator-split spellings ("Doli.prane",
    # "Para cetamol", spaced letters) tokenise into fragments no
    # single-token check catches -- judge joined windows of
    # consecutive tokens with the same lexicon/suffix rules.
    for start in range(len(tokens)):
        joined = ""
        for end in range(start, min(len(tokens), start + 12)):
            joined += tokens[end]
            if len(joined) > 24:
                break
            if end == start:
                continue
            for variant in _token_variants(joined):
                if variant in lexicon:
                    return True
                if not category and len(variant) > 6 \
                        and variant.endswith(_MEDICINE_SUFFIXES):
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
        # Heavy39 C: legacy/import rows carry 1 / 1.0, not just
        # the serializer-normalised "true".
        if (isinstance(raw, (int, float))
                and not isinstance(raw, bool) and raw == 1):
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
        # Heavy39 C: a medicine named only as the brand under a
        # generic product name ("Boite 30", brand "Doliprane").
        if _text_is_medicine(_attrs(dish).get("brand")):
            return MEDICINE_CODE
        # Heavy46 C: sku/unit are customer-visible text (catalogue +
        # WhatsApp quote line) and the slug is the public URL -- a
        # medicine named only there ("DOLIPRANE-1000" sku,
        # "boite paracetamol" unit, /doliprane-1000 slug) under a
        # generic product name transacted online.
        for _key in ("sku", "unit"):
            if _text_is_medicine(_attrs(dish).get(_key)):
                return MEDICINE_CODE
        if _text_is_medicine(getattr(dish, "slug", "")):
            return MEDICINE_CODE
        # Heavy47 C: barcode is free text (not a numeric-only lane)
        # shipped in the public payload, and image/gallery URLs are
        # public display text -- a medicine named only in the
        # barcode ("DOLIPRANE-1000") or the photo filename
        # (doliprane-1000.jpg) under a generic product name sold.
        # Numeric EAN barcodes and parapharmacy filenames pass.
        if _text_is_medicine(_attrs(dish).get("barcode")):
            return MEDICINE_CODE
        if _text_is_medicine(getattr(dish, "image_url", "")):
            return MEDICINE_CODE
        gallery = getattr(dish, "gallery_urls", None)
        if isinstance(gallery, str):
            gallery = [gallery]
        if isinstance(gallery, (list, tuple)):
            for url in gallery:
                if _text_is_medicine(url):
                    return MEDICINE_CODE
        # Heavy45 C: customer-visible lanes the guard never judged --
        # a medicine named only in the description (+i18n) or in
        # public tags under a generic product name displayed and
        # transacted online. Same lexicon, same accident-prevention
        # stance as name/brand (owner rewords a false positive).
        if _text_is_medicine(getattr(dish, "description", "")):
            return MEDICINE_CODE
        desc_i18n = getattr(dish, "description_i18n", None)
        if isinstance(desc_i18n, dict):
            for value in desc_i18n.values():
                if _text_is_medicine(value):
                    return MEDICINE_CODE
        tags = getattr(dish, "tags", None)
        if isinstance(tags, str):
            tags = [tags]
        if isinstance(tags, (list, tuple)):
            for tag in tags:
                if _text_is_medicine(tag):
                    return MEDICINE_CODE
        # Heavy48 C: allergens are free text on the CSV-import /
        # legacy lane (the serializer allowlists them, the import
        # does not) and display publicly; currency is free text in
        # the public payload. A medicine named only there sold.
        allergens = getattr(dish, "allergens", None)
        if isinstance(allergens, str):
            allergens = [allergens]
        if isinstance(allergens, (list, tuple)):
            for allergen in allergens:
                if _text_is_medicine(allergen):
                    return MEDICINE_CODE
        if _text_is_medicine(getattr(dish, "currency", "")):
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
            # Heavy46 C: category description (+i18n) and slug are
            # customer-visible prose/URL the guard never judged --
            # "Doliprane en stock" under a generic category sold.
            # Description is prose like the dish description, so the
            # full lexicon applies (not the category-name subset).
            if _text_is_medicine(
                    getattr(category, "description", "")):
                return MEDICINE_CODE
            cat_desc_i18n = getattr(
                category, "description_i18n", None)
            if isinstance(cat_desc_i18n, dict):
                for value in cat_desc_i18n.values():
                    if _text_is_medicine(value):
                        return MEDICINE_CODE
            if _text_is_medicine(getattr(category, "slug", "")):
                return MEDICINE_CODE
            # Heavy47 C: category cover image URL, same lane.
            if _text_is_medicine(getattr(category, "image_url", "")):
                return MEDICINE_CODE
            # Heavy45 C: the section (super-category) above the
            # category was never judged -- "Medicaments" section +
            # generic "Douleur" category sold past the guard.
            super_category = getattr(category, "super_category", None)
            if super_category is not None:
                if _text_is_medicine(
                        getattr(super_category, "name", ""),
                        category=True):
                    return MEDICINE_CODE
                sc_i18n = getattr(super_category, "name_i18n", None)
                if isinstance(sc_i18n, dict):
                    for value in sc_i18n.values():
                        if _text_is_medicine(value, category=True):
                            return MEDICINE_CODE
                # Heavy46 C: section description (+i18n) and slug,
                # same unjudged customer-visible lanes as category.
                if _text_is_medicine(
                        getattr(super_category, "description", "")):
                    return MEDICINE_CODE
                sc_desc_i18n = getattr(
                    super_category, "description_i18n", None)
                if isinstance(sc_desc_i18n, dict):
                    for value in sc_desc_i18n.values():
                        if _text_is_medicine(value):
                            return MEDICINE_CODE
                if _text_is_medicine(
                        getattr(super_category, "slug", "")):
                    return MEDICINE_CODE
                # Heavy47 C: section cover image URL, same lane.
                if _text_is_medicine(
                        getattr(super_category, "image_url", "")):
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


def promo_block_reason(promo):
    """MEDICINE_CODE when a promotion names a medicine.

    Heavy48 C: promo name/description/code are customer-visible
    (cart preview, promo-code check, applied_promotion_name on the
    order) and the discount transacts -- a medicine named only in
    the promo ("Doliprane -20%", code DOLIPRANE20) over a generic
    catalogue advertised and discounted online. Promo may be a
    Promotion row or a dict. Parapharmacy promos pass.
    """
    try:
        if isinstance(promo, dict):
            values = (promo.get("name"), promo.get("description"),
                      promo.get("code"))
        else:
            values = (getattr(promo, "name", ""),
                      getattr(promo, "description", ""),
                      getattr(promo, "code", ""))
        for value in values:
            if _text_is_medicine(value):
                return MEDICINE_CODE
    except Exception:
        return None
    return None


def happy_hour_block_reason(rule):
    """MEDICINE_CODE when a happy-hour rule names a medicine.

    Heavy48 C: the rule name ships in the public happy_hour
    payload and the discount transacts at checkout -- same lane
    as promo_block_reason.
    """
    try:
        name = rule.get("name") if isinstance(rule, dict) \
            else getattr(rule, "name", "")
        if _text_is_medicine(name):
            return MEDICINE_CODE
    except Exception:
        return None
    return None


def flash_sale_block_reason(sale):
    """MEDICINE_CODE when a platform flash sale names a medicine.

    Heavy49 C: the sale name ships in the public marketplace
    flash_sale payload, the discount transacts at marketplace
    checkout, and the directory lights flash_sale_active -- a
    medicine-named sale ("Doliprane -20%") advertised and
    discounted online even though it is platform-created, not
    owner evasion. Same lane as promo_block_reason; parapharmacy
    sales pass. Sale may be a PlatformFlashSale row or a dict.
    """
    try:
        if isinstance(sale, dict):
            values = (sale.get("name"), sale.get("description"))
        else:
            values = (getattr(sale, "name", ""),
                      getattr(sale, "description", ""))
        for value in values:
            if _text_is_medicine(value):
                return MEDICINE_CODE
    except Exception:
        return None
    return None


def broadcast_block_reason(*texts):
    """MEDICINE_CODE when owner broadcast copy names a medicine.

    Heavy50 C: the owner campaign broadcast (push + email to past
    customers) and the winback custom message were never judged --
    "Doliprane -20% today" advertised a medicine online even though
    the catalogue/checkout lanes refuse it. Same lexicon as
    promo/flash-sale copy; parapharmacy broadcasts pass.
    """
    try:
        for value in texts:
            if _text_is_medicine(value):
                return MEDICINE_CODE
    except Exception:
        return None
    return None


def safe_broadcast_text(custom, fallback):
    """Owner custom broadcast body, or the neutral fallback.

    Heavy50 C: a medicine-named winback message falls back to the
    generic body instead of advertising the medicine (blank custom
    copy already fell back). Parapharmacy copy passes through.
    """
    text = custom.strip() if isinstance(custom, str) else ""
    if not text or broadcast_block_reason(text):
        return fallback
    return text


def public_owner_reply(text):
    """Customer-visible owner rating reply, scrubbed of medicines.

    Heavy50 C: the owner reply is owner marketing copy shipped to
    the customer (order status / account) -- a legacy reply naming
    a medicine ("back in stock, order online") advertised it.
    New medicine replies are refused at write; this scrubs stored
    ones at the customer emitters. Owner surfaces keep the text.
    """
    if not isinstance(text, str) or not text:
        return ""
    return "" if broadcast_block_reason(text) else text


def public_owner_note(text):
    """Customer-visible order owner note, scrubbed of medicines.

    Heavy56 C: owner_note is dual-use -- kitchen/staff boards read
    it, but it also ships to the customer (direct + marketplace
    order status, status email "Note from the team") and was never
    judged, so "Doliprane back in stock, order online" advertised
    a medicine. Customer emitters scrub it here; owner/staff
    payloads keep the stored text (no write refusal: an internal
    note recording a refused medicine request stays recordable).
    Parapharmacy notes pass through.
    """
    return public_owner_reply(text)


def public_promotion_name(text):
    """Customer-visible applied-promotion snapshot, scrubbed.

    Heavy57 C: promo name/description/code are medicine-judged at
    apply time since heavy48, but the stored applied_promotion_name
    snapshot (legacy/import rows from before that) still shipped
    verbatim to the customer on every marketplace emitter --
    "Doliprane -20%" advertised a medicine on the receipt/status.
    Customer emitters scrub it here; owner/staff payloads keep the
    stored text. Parapharmacy promo names pass through.
    """
    return public_owner_reply(text)


def public_profile_copy(text):
    """Customer-visible owner profile copy, scrubbed of medicines.

    Heavy51 C: profile description / menu-disabled note / receipt
    message / delivery-zone description are owner marketing copy
    shipped publicly (meta, directory, order status, receipt) and
    were never judged -- "Doliprane en stock, commandez en ligne"
    advertised a medicine online. New copy is refused at write
    (ProfileSerializer); this scrubs legacy stored copy at the
    customer emitters. Tenant name/tagline stay unjudged
    (parapharmacy naming is legitimate); parapharmacy copy passes.
    """
    if not isinstance(text, str) or not text:
        return ""
    return "" if broadcast_block_reason(text) else text


def public_profile_tags(tags):
    """Public profile tags with medicine tags dropped (heavy51 C)."""
    if not isinstance(tags, (list, tuple)):
        return []
    return [tag for tag in tags
            if isinstance(tag, str) and tag
            and not broadcast_block_reason(tag)]


def option_group_block_reason(name, name_i18n=None):
    """MEDICINE_CODE when an option GROUP name is a medicine.

    Heavy45 C: the group name ("Doliprane") over generic options
    ("Boite 30") was neither judged at selection nor hidden publicly.
    """
    try:
        if _text_is_medicine(name):
            return MEDICINE_CODE
        if isinstance(name_i18n, dict):
            for value in name_i18n.values():
                if _text_is_medicine(value):
                    return MEDICINE_CODE
    except Exception:
        return None
    return None


def selected_options_block_reason(options):
    """MEDICINE_CODE when a SELECTED variant/option is a medicine.

    Heavy40 C: the dish-level guard judged only the product, so a
    medicine named as the chosen variant under a generic product
    ("Boite 30", variant "Doliprane 1000", or brand-only) sold on
    every path. Options may be DishOption rows or snapshot dicts;
    name, name_i18n and brand are judged with the same lexicon.
    Unselected variants are not judged -- they are not transacted.
    """
    try:
        for opt in options or []:
            if isinstance(opt, dict):
                name = opt.get("name")
                name_i18n = opt.get("name_i18n")
                brand = opt.get("brand")
                sku = opt.get("sku")
                unit_label = opt.get("unit_label")
                barcode = opt.get("barcode")
                image_url = opt.get("image_url")
                # Heavy45 C: snapshot dicts carry group_name (see
                # price_line_options); legacy snapshots may nest it.
                group = opt.get("group")
                group_name = opt.get("group_name") or (
                    group.get("name") if isinstance(group, dict) else None)
                group_i18n = opt.get("group_name_i18n") or (
                    group.get("name_i18n")
                    if isinstance(group, dict) else None)
            else:
                name = getattr(opt, "name", "")
                name_i18n = getattr(opt, "name_i18n", None)
                brand = getattr(opt, "brand", "")
                sku = getattr(opt, "sku", "")
                unit_label = getattr(opt, "unit_label", "")
                barcode = getattr(opt, "barcode", "")
                image_url = getattr(opt, "image_url", "")
                group = getattr(opt, "group", None)
                group_name = getattr(group, "name", None)
                group_i18n = getattr(group, "name_i18n", None)
            if _text_is_medicine(name) or _text_is_medicine(brand):
                return MEDICINE_CODE
            # Heavy46 C: variant sku/unit_label are customer-visible
            # (catalogue + WhatsApp line + order snapshot) -- a
            # medicine named only there sold under a generic variant.
            if _text_is_medicine(sku) \
                    or _text_is_medicine(unit_label):
                return MEDICINE_CODE
            # Heavy47 C: variant barcode (public + order snapshot)
            # and variant image URL are the same unjudged lanes as
            # the dish-level barcode/photo filename.
            if _text_is_medicine(barcode) \
                    or _text_is_medicine(image_url):
                return MEDICINE_CODE
            if isinstance(name_i18n, dict):
                for value in name_i18n.values():
                    if _text_is_medicine(value):
                        return MEDICINE_CODE
            if option_group_block_reason(group_name, group_i18n):
                return MEDICINE_CODE
    except Exception:
        return None
    return None


def product_block_reason(dish, *, today=None, _seen=None):
    """First online-sale block code for this product, or None.

    medicine_not_sold_online | product_expired |
    product_expiry_unverified | age_restricted_online
    """
    # Heavy47 C: a combo is only as sellable as its components --
    # medicine_block_reason already recursed, but an expired /
    # expiry-unverified / age-restricted component inside a generic
    # combo transacted online. Judge components with the full
    # product rules (seen-set guards a malformed self-reference).
    if _seen is None:
        _seen = set()
    if id(dish) in _seen:
        return None
    _seen = _seen | {id(dish)}
    reason = medicine_block_reason(dish)
    if reason:
        return reason
    attrs = _attrs(dish)
    raw_expiry = attrs.get("expiry_date")
    # Heavy39 C: present-but-non-string expiry (import drift: int,
    # list, dict) was ignored; unverifiable means blocked, like an
    # unparseable string. Blank/None stays no-expiry-recorded.
    if raw_expiry is not None and not isinstance(raw_expiry, str):
        return "product_expiry_unverified"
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
    try:
        components = getattr(dish, "combo_components", None)
        if components is not None:
            rows = components.all() \
                if hasattr(components, "all") else components
            for row in rows or []:
                comp = getattr(row, "component", None)
                if comp is not None:
                    reason = product_block_reason(
                        comp, today=today, _seen=_seen)
                    if reason:
                        return reason
    except Exception:
        # Same stance as medicine_block_reason: a guard bug on the
        # combo prefetch must not break ordinary ordering; the
        # dish's own checks above already ran.
        return None
    return None


def order_items_block_reason(items, dishes_by_slug=None):
    """First online-sale block code for an existing order's lines.

    Heavy42 C (dispatch-time re-check, store-B residual): placement
    guards judge the catalogue at order time, but a row renamed or
    flagged as a medicine afterwards -- or a legacy/import line
    whose snapshot names one -- still confirmed, dispatched and
    completed. Judge BOTH the placement snapshots (dish name,
    selected-variant snapshots, combo component snapshots) and the
    current catalogue row per slug. Voided lines are not handed
    over and are skipped. Pure/defensive: malformed rows never
    raise and never block on their own.
    """
    try:
        for item in items or []:
            if getattr(item, "is_voided", False) is True:
                continue
            if _text_is_medicine(getattr(item, "dish_name", "")):
                return MEDICINE_CODE
            reason = selected_options_block_reason(
                getattr(item, "options", None))
            if reason:
                return reason
            for comp in getattr(item, "combo_components", None) or []:
                name = comp.get("name") if isinstance(comp, dict) \
                    else getattr(comp, "name", "")
                if _text_is_medicine(name):
                    return MEDICINE_CODE
            slug = getattr(item, "dish_slug", "")
            dish = (dishes_by_slug or {}).get(slug) \
                if isinstance(slug, str) else None
            if dish is not None:
                reason = product_block_reason(dish)
                if reason:
                    return reason
    except Exception:
        return None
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
