/**
 * Brand architecture (user rulings 16 + 19 Dec 2026):
 *   Kepoli = the brand for everything (super app, restaurant product,
 *            owner workspace, POS, public menu). The old restaurant-
 *            vertical name was deleted 19 Dec 2026; do not reintroduce it.
 *   Rihla by Kepoli = driver-facing sub-brand, always qualified
 *            (never the bare driver name alone, never with "Express":
 *            crowded-name evidence in the 19 Dec name check).
 * Per-tenant restaurant names are NOT controlled here (tenant.meta.name).
 *
 * Domain / contact read from VITE_* env vars. PLACEHOLDER: fallback
 * domain + mailbox stay on kepoli.app until the owner confirms the
 * production domain/mailbox — do not invent one. Legal entity: none
 * for now (16 Dec 2026), legal pages carry the placeholder note.
 */

export const BRAND = {
  platform: {
    name: "Kepoli",
    nameLower: "kepoli",
    monogram: "K",
    tagline: "Order. Delivered. Earn.",
    description:
      "Order from restaurants and shops, get it delivered, or earn as a rider — all on Kepoli.",
  },
  verticals: {
    restaurant: {
      name: "Kepoli",
      nameLower: "kepoli",
      monogram: "K",
      description: "Kepoli — QR menu, WhatsApp ordering and POS for restaurants.",
    },
  },
  driver: {
    name: "Rihla by Kepoli",
    nameLower: "rihla-by-kepoli",
    description:
      "Rihla by Kepoli — accept deliveries, navigate, and track your earnings.",
  },
};

export const PLATFORM_NAME = BRAND.platform.name;
export const PLATFORM_NAME_LOWER = BRAND.platform.nameLower;
export const PLATFORM_TAGLINE = BRAND.platform.tagline;
export const PLATFORM_DESCRIPTION = BRAND.platform.description;
export const PLATFORM_MONOGRAM = BRAND.platform.monogram;
export const VERTICAL_NAME = BRAND.verticals.restaurant.name;
export const VERTICAL_NAME_LOWER = BRAND.verticals.restaurant.nameLower;
export const VERTICAL_MONOGRAM = BRAND.verticals.restaurant.monogram;
export const DRIVER_BRAND_NAME = BRAND.driver.name;
export const DRIVER_BRAND_NAME_LOWER = BRAND.driver.nameLower;
export const DRIVER_BRAND_DESCRIPTION = BRAND.driver.description;

export const BRAND_DOMAIN =
  (typeof import.meta !== "undefined" && import.meta.env?.VITE_BRAND_DOMAIN) ||
  "menu.kepoli.app";

/** Cash/support WhatsApp (user ruling 19 Dec 2026: same number for
 * Gestion Auto + Kepoli). Env override for a future dedicated line. */
export const SUPPORT_WHATSAPP =
  (typeof import.meta !== "undefined" && import.meta.env?.VITE_SUPPORT_WHATSAPP) ||
  "0618201196";

export const SUPPORT_EMAIL =
  (typeof import.meta !== "undefined" && import.meta.env?.VITE_SUPPORT_EMAIL) ||
  "contact@kepoli.app";

export const DEMO_MENU_URL =
  (typeof import.meta !== "undefined" && import.meta.env?.VITE_PUBLIC_DEMO_URL) ||
  `https://${BRAND_DOMAIN}/menu`;

export default {
  BRAND,
  PLATFORM_NAME,
  PLATFORM_NAME_LOWER,
  PLATFORM_TAGLINE,
  PLATFORM_DESCRIPTION,
  PLATFORM_MONOGRAM,
  VERTICAL_NAME,
  DRIVER_BRAND_NAME,
  DRIVER_BRAND_NAME_LOWER,
  DRIVER_BRAND_DESCRIPTION,
  BRAND_DOMAIN,
  SUPPORT_EMAIL,
  SUPPORT_WHATSAPP,
  DEMO_MENU_URL,
};
