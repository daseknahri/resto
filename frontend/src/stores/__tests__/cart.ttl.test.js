/**
 * QR table-context TTL (daily readiness P1-3): stale table + cart cleared,
 * fresh context kept, legacy no-timestamp table grace-stamped.
 */
import { describe, it, expect, beforeEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useCartStore } from "../cart";

const host = () => window.location.hostname;
const seed = ({ tableAt, cartAt, items = true }) => {
  localStorage.clear();
  localStorage.setItem(`cart:table:${host()}`, "Table 5");
  localStorage.setItem(`cart:table-slug:${host()}`, "table-5");
  if (tableAt !== null) localStorage.setItem(`cart:table-at:${host()}`, String(tableAt));
  if (items) {
    localStorage.setItem(
      `cart:${host()}`,
      JSON.stringify([{ slug: "tagine", name: "Tagine", price: 60, qty: 1, currency: "MAD" }]),
    );
  }
  if (cartAt !== null) localStorage.setItem(`cart:saved-at:${host()}`, String(cartAt));
};

describe("cart table-context TTL", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("fresh table context + cart survive", () => {
    seed({ tableAt: Date.now() - 60000, cartAt: Date.now() - 60000 });
    setActivePinia(createPinia());
    const cart = useCartStore();
    expect(cart.tableLabel).toBe("Table 5");
    expect(cart.items).toHaveLength(1);
    expect(cart.tableContextExpired).toBe(false);
  });

  it("expired table clears table + cart and flags the notice", () => {
    seed({ tableAt: Date.now() - 5 * 3600000, cartAt: Date.now() - 5 * 3600000 });
    setActivePinia(createPinia());
    const cart = useCartStore();
    expect(cart.tableLabel).toBe("");
    expect(cart.tableSlug).toBe("");
    expect(cart.items).toHaveLength(0);
    expect(cart.tableContextExpired).toBe(true);
  });

  it("legacy table with no timestamp gets a grace stamp, kept", () => {
    seed({ tableAt: null, cartAt: null });
    setActivePinia(createPinia());
    const cart = useCartStore();
    expect(cart.tableLabel).toBe("Table 5");
    expect(cart.tableSlug).toBe("table-5");
    expect(cart.items).toHaveLength(1);
    expect(cart.tableContextExpired).toBe(false);
    expect(Number(localStorage.getItem(`cart:table-at:${host()}`))).toBeGreaterThan(0);
  });

  it("cart older than 24h is cleared even without a table", () => {
    seed({ tableAt: Date.now(), cartAt: Date.now() - 25 * 3600000 });
    localStorage.setItem(`cart:table:${host()}`, "");
    localStorage.setItem(`cart:table-slug:${host()}`, "");
    setActivePinia(createPinia());
    const cart = useCartStore();
    expect(cart.items).toHaveLength(0);
    expect(cart.cartExpired).toBe(true);
  });

  it("setTableContext stamps the TTL clock", () => {
    setActivePinia(createPinia());
    const cart = useCartStore();
    cart.setTableContext("Table 9", "table-9");
    expect(cart.tableContextAt).toBeGreaterThan(0);
    expect(cart.expireStaleContext(Date.now() + 60000)).toBe(false);
    expect(cart.expireStaleContext(Date.now() + 5 * 3600000)).toBe(true);
    expect(cart.tableLabel).toBe("");
  });
});

describe("cart customer name sanitizer (QR guest identity)", () => {
  beforeEach(() => { localStorage.clear(); setActivePinia(createPinia()); });

  it("keeps Arabic names (required for guest COD / WhatsApp)", () => {
    const cart = useCartStore();
    cart.setCustomerName("\u0645\u062d\u0645\u062f \u0627\u0644\u0639\u0644\u0645\u064a");
    expect(cart.customerName).toBe("\u0645\u062d\u0645\u062f \u0627\u0644\u0639\u0644\u0645\u064a");
  });

  it("keeps accented French names and curly apostrophes", () => {
    const cart = useCartStore();
    cart.setCustomerName("L\u00e9a d\u2019Arc");
    expect(cart.customerName).toBe("L\u00e9a d\u2019Arc");
  });

  it("still strips markup characters", () => {
    const cart = useCartStore();
    cart.setCustomerName("<Sara>{x}");
    expect(cart.customerName).toBe("Sarax");
  });
});
