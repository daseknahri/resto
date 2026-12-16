"""Brand architecture (user decision, 16 Dec 2026).

Kepoli is the super app / platform brand; Rostoy is the restaurant
vertical under Kepoli. Platform-level surfaces (super-app hub, blog,
platform legal, platform manifests, platform email) say Kepoli.
Restaurant-vertical surfaces (restaurant landing, owner workspace, POS,
public menu) say Rostoy. Per-tenant restaurant names are NOT controlled
here — each tenant keeps its own name (tenant.name).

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
            "name": "Rostoy",
            "name_lower": "rostoy",
            "monogram": "R",
            "description": "Rostoy by Kepoli — QR menu, WhatsApp ordering and POS for restaurants.",
        },
    },
}

PLATFORM_NAME = BRAND["platform"]["name"]
PLATFORM_NAME_LOWER = BRAND["platform"]["name_lower"]
PLATFORM_TAGLINE = BRAND["platform"]["tagline"]
PLATFORM_DESCRIPTION = BRAND["platform"]["description"]
VERTICAL_NAME = BRAND["verticals"]["restaurant"]["name"]
VERTICAL_NAME_LOWER = BRAND["verticals"]["restaurant"]["name_lower"]
