/**
 * Menu Pro hub step flow (28 Dec 2026) — pure route map, no state.
 *
 * Menu Pro is the P1 (menu-only, 99 MAD) guided path: one hub page that
 * walks the owner through the editors that already exist, in the order a
 * real menu goes live. This module owns ONLY the order + deep links; every
 * step lands on an existing surface (no new editor, no backend, no wallet):
 *
 *   products       OwnerMenuBuilder dishes tab (StepDishes: price/photo/
 *                  options/availability; photo + CSV import live there too)
 *   design         OwnerProfile theme tab (StepTheme: logo, hero/cover,
 *                  colours, presets)
 *   aboutWhatsapp  OwnerProfile profile tab (StepBrand: tagline,
 *                  description, WhatsApp number orders arrive on)
 *   publish        OwnerProfile publish tab (StepPublish)
 *   share          public menu preview (/browse, new tab) — the QR card
 *                  itself is embedded on the hub (MenuQrCard reuse)
 *   firstOrders    OwnerMenuAnalytics (scans + WhatsApp orders started)
 *
 * Every owner route here must stay reachable for menu-only tenants, i.e.
 * never appear in the router's MENU_ONLY_BLOCKED_ROUTES. The unit test
 * pins that contract.
 */
export const MENU_PRO_STEPS = [
  { key: "products", to: "/owner/menu-builder?tab=dishes", external: false },
  { key: "design", to: "/owner/profile?tab=theme", external: false },
  { key: "aboutWhatsapp", to: "/owner/profile", external: false },
  { key: "publish", to: "/owner/profile?tab=publish", external: false },
  { key: "share", to: "/browse", external: true },
  { key: "firstOrders", to: "/owner/menu-analytics", external: false },
];

export default MENU_PRO_STEPS;
