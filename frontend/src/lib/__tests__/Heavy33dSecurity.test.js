// Heavy33-D: explicit customer logout on a shared device cleared
// guest tracking tokens (heavy30-D) but left the cart store's
// persisted customer name/phone and recent orders (delivery
// address + lat/lng + item notes) in localStorage for the next
// user of the browser. Logout must purge those PII keys across
// hosts; the cart itself and table context stay (guest flow).
import { describe, it, expect, vi, beforeEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  extractApiErrorMessage: (err, fallback) => fallback,
}));

import api from "../../lib/api";
import { useCustomerStore } from "../../stores/customer";

const PII_KEYS = [
  "cart:customer-name:host.example",
  "cart:customer-phone:host.example",
  "cart:recent-orders:host.example",
  "cart:customer-phone:other.example",
  "trackingToken:ORD-1",
];
const KEEP_KEYS = ["cart:host.example", "cart:table-slug:host.example"];

const seed = () => {
  localStorage.clear();
  PII_KEYS.forEach((k) => localStorage.setItem(k, "secret"));
  KEEP_KEYS.forEach((k) => localStorage.setItem(k, "keep"));
};

describe("Heavy33d customer logout PII purge", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
    seed();
  });

  it("logout purges name/phone/recent-orders/tracking, keeps cart", async () => {
    api.delete.mockResolvedValue({ data: {} });
    const store = useCustomerStore();
    store.customer = { id: 7 };
    await store.logout();
    PII_KEYS.forEach((k) => expect(localStorage.getItem(k)).toBeNull());
    KEEP_KEYS.forEach((k) => expect(localStorage.getItem(k)).toBe("keep"));
    expect(store.customer).toBeNull();
  });

  it("logout purges even when the API call fails", async () => {
    api.delete.mockRejectedValue(new Error("offline"));
    await useCustomerStore().logout();
    PII_KEYS.forEach((k) => expect(localStorage.getItem(k)).toBeNull());
  });
});
