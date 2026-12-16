"""Central platform brand constants — single source of truth for the umbrella
"Rostoy" platform brand on the backend (email subjects/signatures, etc.).

Per-tenant restaurant/store names are NOT controlled here — each tenant keeps its
own name (tenant.name). This is only the PLATFORM brand.
"""

PLATFORM_NAME = "Rostoy"
PLATFORM_NAME_LOWER = "rostoy"
PLATFORM_TAGLINE = "Order. Delivered. Earn."
PLATFORM_DESCRIPTION = (
    "Order from restaurants and shops, get it delivered, or earn as a rider — all on Rostoy."
)
