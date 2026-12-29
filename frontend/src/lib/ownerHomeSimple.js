/**
 * Simple owner home derivation (29 Dec 2026, Istaftih-inspired).
 *
 * Pure — no fetching, no store access. OwnerHome renders exactly what
 * this returns above the fold:
 *   - ONE next action (setup checklist step while setup is unsettled,
 *     otherwise the operational next action — OwnerNextAction)
 *   - at most 4 primary cards
 * Everything else lives in grouped secondary sections that stay
 * collapsed unless something inside needs the owner today
 * (auto-surface: sold-out items, paused delivery/menu, an open cash
 * drawer, new reservations). No feature is deleted and no route
 * changes: grouping is presentation only.
 *
 * First-time vs daily is the checklist's own settled state
 * (setupChecklist.isSetupSettled): unsettled = guided setup shows;
 * settled = setup disappears and the daily owner sees today, orders
 * and the one next action only.
 */
export function deriveOwnerHome({
  isMenuOnly = false,
  setupSettled = false,
  pendingOrders = 0,
  soldOutCount = 0,
  newReservations = 0,
  deliveryPaused = false,
  menuDisabled = false,
  drawerOpen = false,
} = {}) {
  const pending = Math.max(0, Number(pendingOrders) || 0);
  const soldOut = Math.max(0, Number(soldOutCount) || 0);
  const reservations = Math.max(0, Number(newReservations) || 0);

  // P1 (menu + WhatsApp): Menu, WhatsApp, QR/Share, Design/Settings.
  // P2/P3: Menu, Orders (live badge), Tables & QR, Settings.
  const primaryCards = isMenuOnly
    ? [
        { key: "menu", badge: 0 },
        { key: "whatsapp", badge: 0 },
        { key: "qr", badge: 0 },
        { key: "design", badge: 0 },
      ]
    : [
        { key: "menu", badge: 0 },
        { key: "orders", badge: pending },
        { key: "qr", badge: 0 },
        { key: "design", badge: 0 },
      ];

  const operationsNeedsOwner =
    soldOut > 0 || deliveryPaused || menuDisabled || drawerOpen;

  return {
    // Guided first time until setup settles; daily after that.
    mode: setupSettled ? "daily" : "setup",
    showSetup: !setupSettled,
    primaryCards,
    groups: [
      {
        key: "operations",
        autoOpen: operationsNeedsOwner,
        badge: soldOut,
      },
      {
        key: "insights",
        autoOpen: reservations > 0,
        badge: reservations,
      },
      { key: "more", autoOpen: false, badge: 0 },
    ],
  };
}

export default deriveOwnerHome;
