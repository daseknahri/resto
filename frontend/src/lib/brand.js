/**
 * Brand architecture (user decision, 16 Dec 2026):
 *   Kepoli = super app / platform (hub, blog, platform legal/manifests)
 *   Rostoy = restaurant vertical under Kepoli (restaurant landing,
 *            owner workspace, POS, public menu)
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
      name: "Rostoy",
      nameLower: "rostoy",
      monogram: "R",
      description: "Rostoy by Kepoli — QR menu, WhatsApp ordering and POS for restaurants.",
    },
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

export const BRAND_DOMAIN =
  (typeof import.meta !== "undefined" && import.meta.env?.VITE_BRAND_DOMAIN) ||
  "menu.kepoli.app";

/** Cash/support WhatsApp (user ruling 19 Dec 2026: same number for
 * Gestion Auto + Rostoy). Env override for a future dedicated line. */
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
  BRAND_DOMAIN,
  SUPPORT_EMAIL,
  SUPPORT_WHATSAPP,
  DEMO_MENU_URL,
};
