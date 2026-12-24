// Guest order-tracking token storage (audit A1, 14 Dec 2026).
//
// Guest-COD / guest-pickup orders have no account, so the signed token
// minted at placement is the credential that unlocks the full order body
// on the tracking page. It arrives in the place-order response (and in
// shared ?t= tracking links); we persist it per order number so refresh,
// the track-order banner and menu links keep working without the query
// string. Losing it is recoverable via Find-my-order (phone + order
// number re-mints one server-side).

const KEY_PREFIX = "trackingToken:";

export function storeTrackingToken(orderNumber, token) {
  if (!orderNumber || !token) return;
  try {
    localStorage.setItem(`${KEY_PREFIX}${orderNumber}`, String(token));
  } catch {
    /* storage unavailable (private mode) — the ?t= link still works */
  }
}

// Heavy30-D: guest tracking tokens are bearer credentials for the
// full order body; an explicit customer logout on a shared device
// must not leave them behind for the next user of the browser.
export function clearTrackingTokens() {
  try {
    const doomed = []
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i)
      if (key && key.startsWith(KEY_PREFIX)) doomed.push(key)
    }
    doomed.forEach((key) => localStorage.removeItem(key))
  } catch {
    /* storage unavailable */
  }
}

// Heavy33-D: explicit customer logout must also drop the cart
// store's persisted PII -- customer name/phone and recent orders
// (delivery address + lat/lng + item notes) -- across hosts, for
// the next user of a shared browser. Cart items/table context
// stay: they are the guest flow, not account PII.
const CUSTOMER_PII_PREFIXES = [
  "cart:customer-name:",
  "cart:customer-phone:",
  "cart:recent-orders:",
];

export function clearCustomerPiiStorage() {
  try {
    const doomed = [];
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i);
      if (key && CUSTOMER_PII_PREFIXES.some((p) => key.startsWith(p))) {
        doomed.push(key);
      }
    }
    doomed.forEach((key) => localStorage.removeItem(key));
  } catch {
    /* storage unavailable */
  }
}

export function readTrackingToken(orderNumber) {
  if (!orderNumber) return "";
  try {
    return localStorage.getItem(`${KEY_PREFIX}${orderNumber}`) || "";
  } catch {
    return "";
  }
}

// Router query fragment for the order-status route: { t } when we hold a
// token for this order (explicit one wins), {} otherwise.
export function trackingQuery(orderNumber, token) {
  const resolved = token || readTrackingToken(orderNumber);
  return resolved ? { t: resolved } : {};
}
