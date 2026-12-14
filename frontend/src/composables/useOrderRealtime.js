import { useRealtimeChannel } from "./useRealtimeChannel";
import { readTrackingToken } from "../lib/trackingToken";

/**
 * Live status for a single order on the customer tracking page (guest channel —
 * audit A1: guest delivery/pickup orders need the signed tracking token,
 * carried as ?t= exactly like the HTTP status endpoint; anonymous table
 * orders and signed-in owners need none).
 * Thin wrapper over the generic channel client.
 *
 * Usage:
 *   const rt = useOrderRealtime(() => orderNumber.value, (event, payload) => { ... });
 *   onMounted(rt.connect); onBeforeUnmount(rt.disconnect);
 */
export function useOrderRealtime(getOrderNumber, onEvent) {
  return useRealtimeChannel(() => {
    if (typeof window === "undefined") return "";
    const num = typeof getOrderNumber === "function" ? getOrderNumber() : getOrderNumber;
    if (!num) return "";
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const token = readTrackingToken(num);
    const query = token ? `?t=${encodeURIComponent(token)}` : "";
    return `${proto}://${window.location.host}/ws/order/${encodeURIComponent(num)}/${query}`;
  }, onEvent);
}
