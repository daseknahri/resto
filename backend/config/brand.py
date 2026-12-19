"""Brand architecture (user rulings 16 + 19 Dec 2026).

Kepoli is the brand for everything: super app, restaurant product,
owner workspace, POS, public menu, platform email. The old restaurant-
vertical name was deleted 19 Dec 2026; do not reintroduce it. The
driver-facing sub-brand is "Rihla by Kepoli", always qualified (never
the bare driver name alone, never with "Express": crowded-name
evidence in the 19 Dec name check). Per-tenant restaurant names are
NOT controlled here — each tenant keeps its own name (tenant.name).

No domain or legal entity is invented here: the fallback domain/mailbox
stay env-configurable placeholders until the owner confirms them, and
the legal entity is explicitly "nothing for now" (16 Dec 2026).
"""

BRAND = {
    "platform": {
        "name": "Kepoli",
        "name_lower": "kepoli",
        "monogram": "K",
        "tagline": "Order. Delivered. Earn.",
        "description": (
            "Order from restaurants and shops, get it delivered, or earn "
            "as a rider — all on Kepoli."
        ),
    },
    "verticals": {
        "restaurant": {
            "name": "Kepoli",
            "name_lower": "kepoli",
            "monogram": "K",
            "description": "Kepoli — QR menu, WhatsApp ordering and POS for restaurants.",
        },
    },
    "driver": {
        "name": "Rihla by Kepoli",
        "name_lower": "rihla-by-kepoli",
        "description": (
            "Rihla by Kepoli — accept deliveries, navigate, and track "
            "your earnings."
        ),
    },
}

PLATFORM_NAME = BRAND["platform"]["name"]
PLATFORM_NAME_LOWER = BRAND["platform"]["name_lower"]
PLATFORM_TAGLINE = BRAND["platform"]["tagline"]
PLATFORM_DESCRIPTION = BRAND["platform"]["description"]
VERTICAL_NAME = BRAND["verticals"]["restaurant"]["name"]
VERTICAL_NAME_LOWER = BRAND["verticals"]["restaurant"]["name_lower"]
DRIVER_BRAND_NAME = BRAND["driver"]["name"]
DRIVER_BRAND_NAME_LOWER = BRAND["driver"]["name_lower"]
