import { useRealtimeChannel } from "./useRealtimeChannel";

/**
 * Driver real-time channel (Wave D-A screen-off offer delivery).
 *
 * Connects to `ws/driver/` — the server binds the socket to the approved
 * driver in the customer session (4403 for anyone else; the generic channel
 * then stops reconnecting and polling takes over). Events (`{event, payload}`
 * frames, see backend accounts/driver_realtime.py):
 *   driver.connected   {driver_id}                       hello / auth proof
 *   offer_new          {job_id, order_number, restaurant_name, payout,
 *                       delivery_fee, collect_cash, cod_amount, is_open_pool,
 *                       offer_expires_at, deep_link}
 *   offer_cancelled    {job_id, order_number, reason, deep_link}
 *   job_cancelled      {job_id, order_number, deep_link}
 *   hand_in_confirmed  {amount, currency, deep_link}
 *
 * Payloads are decision money only (no customer PII); the handler should
 * refetch jobs over the authenticated API rather than render from the frame.
 * Reconnect/backoff + connectionState come from useRealtimeChannel; polling
 * remains the fallback whenever the socket is not live.
 *
 * Usage:
 *   const rt = useDriverRealtime((event, payload) => { ... });
 *   rt.connect();  // once the driver dashboard is up
 *   rt.disconnect(); // on unmount
 */
export function useDriverRealtime(onEvent) {
  return useRealtimeChannel(() => {
    if (typeof window === "undefined") return "";
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    return `${proto}://${window.location.host}/ws/driver/`;
  }, onEvent);
}
