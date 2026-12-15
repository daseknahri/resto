/**
 * Gap round c: Arabic/accented table labels must survive the QR scan.
 * The old ASCII \w sanitizer stripped "طاولة 1" to "1" and
 * "Terrasse été" to "Terrasse t" in banner/cart/WhatsApp message.
 */
import { describe, it, expect, beforeEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useCartStore } from "../cart";

describe("cart table label unicode", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it("keeps Arabic table label", () => {
    const cart = useCartStore();
    cart.setTableContext("طاولة 1", "table-1");
    expect(cart.tableLabel).toBe("طاولة 1");
  });

  it("keeps accented French table label", () => {
    const cart = useCartStore();
    cart.setTableContext("Terrasse été #2", "terrasse-2");
    expect(cart.tableLabel).toBe("Terrasse été #2");
  });

  it("still strips markup characters", () => {
    const cart = useCartStore();
    cart.setTableLabel('<img src=x onerror="1">');
    expect(cart.tableLabel).not.toContain("<");
    expect(cart.tableLabel).not.toContain(">");
  });
});
