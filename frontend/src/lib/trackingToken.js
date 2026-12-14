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
