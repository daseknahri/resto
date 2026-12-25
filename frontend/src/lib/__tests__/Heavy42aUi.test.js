// Heavy42-A UI (25 Dec 2026) — fresh busy/re-entry + field-error gaps:
// 1. FiscalReceiptDialog's async order watch had no stale guard
//    (OwnerOrders fetchTrack has one): open order A (slow issue POST),
//    close, open order B (fast) — A's receipt then landed under B's
//    dialog, so print/ESC-POS printed A's facture and the PDF
//    filename (receipt.display_number) mismatched the PDF endpoint
//    (props.order.id). A stale error/loading flip had the same shape.
// 2. Cart scheduled_for field error was the only checkout field error
//    without an id / aria-describedby / aria-invalid association
//    (delivery_address, lat, lng, map-url all have it).
// 3. 86-board / dish-panel / promo toggles used a single togglingId:
//    toggling dish A then dish B overwrote the lock, A's finally
//    cleared B's lock, and B could be re-toggled mid-PATCH from the
//    stale is_available (same value PATCHed twice, flip lost; promo
//    optimistic flip + out-of-order PATCHes could leave server != UI).
//    OwnerOrders bulk mark/reset also ran concurrently with a toggle
//    (bulk local rewrite vs in-flight toggle PATCH landing after).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount, flushPromises } from "@vue/test-utils";

const deferreds = [];
vi.mock("../../lib/api", () => ({
  default: {
    post: vi.fn(
      () =>
        new Promise((res, rej) => deferreds.push({ res, rej })),
    ),
    get: vi.fn(() => Promise.reject(new Error("no pdf in test"))),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k, currentLocale: { value: "en" } }),
}));
vi.mock("../../composables/usePrintTicket", () => ({
  usePrintTicket: () => ({ printFiscalReceipt: vi.fn() }),
}));

import FiscalReceiptDialog from "../../components/FiscalReceiptDialog.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

const receiptFor = (n) => ({
  display_number: n,
  legal_name: "STE Test",
  ice: "001",
  tva_breakdown: [],
  total_ttc: "10.00",
  currency: "MAD",
});

describe("heavy42-a FiscalReceiptDialog stale receipt", () => {
  beforeEach(() => {
    deferreds.length = 0;
    document.body.innerHTML = "";
  });

  it("slow order A receipt does not land under order B dialog", async () => {
    const w = mount(FiscalReceiptDialog, {
      props: { order: { id: 1 } },
      attachTo: document.body,
    });
    await flushPromises();
    expect(deferreds.length).toBe(1); // A issue POST in flight
    await w.setProps({ order: null }); // close
    await w.setProps({ order: { id: 2 } }); // open B
    await flushPromises();
    expect(deferreds.length).toBe(2);
    deferreds[1].res({ data: receiptFor("B-2") }); // B fast
    await flushPromises();
    expect(document.body.textContent).toContain("B-2");
    deferreds[0].res({ data: receiptFor("A-1") }); // A slow, stale
    await flushPromises();
    expect(document.body.textContent).toContain("B-2");
    expect(document.body.textContent).not.toContain("A-1");
    w.unmount();
  });

  it("stale A error does not replace B receipt", async () => {
    const w = mount(FiscalReceiptDialog, {
      props: { order: { id: 1 } },
      attachTo: document.body,
    });
    await flushPromises();
    await w.setProps({ order: { id: 2 } });
    await flushPromises();
    deferreds[1].res({ data: receiptFor("B-2") });
    await flushPromises();
    deferreds[0].rej({ response: { data: { detail: "A failed" } } });
    await flushPromises();
    expect(document.body.textContent).toContain("B-2");
    expect(document.body.textContent).not.toContain("A failed");
    w.unmount();
  });
});

describe("heavy42-a Cart scheduled_for field error", () => {
  it("error is field-associated like sibling checkout errors", () => {
    const cart = read("pages/Cart.vue");
    expect(cart).toContain('id="cart-scheduled-for-error"');
    expect(cart).toContain(
      ":aria-describedby=\"fieldErrors.scheduled_for ? 'cart-scheduled-for-error' : undefined\"",
    );
    expect(cart).toContain(
      ":aria-invalid=\"fieldErrors.scheduled_for ? 'true' : undefined\"",
    );
  });
});

describe("heavy42-a toggle serialization", () => {
  it("OwnerOrders 86 toggle blocks while any toggle/bulk in flight", () => {
    const src = read("pages/OwnerOrders.vue");
    expect(src).toContain(
      "if (orders86TogglingId.value !== null || orders86Resetting.value || orders86MarkingUnavailable.value) return;",
    );
    expect(src).toContain(
      "if (orders86TogglingId.value === dish.id) orders86TogglingId.value = null;",
    );
  });

  it("OwnerOrders bulk mark/reset block while toggle/other bulk in flight", () => {
    const src = read("pages/OwnerOrders.vue");
    expect(src).toContain(
      "if (orders86Resetting.value || orders86MarkingUnavailable.value || orders86TogglingId.value !== null) return;",
    );
    expect(src).toContain(
      "if (orders86MarkingUnavailable.value || orders86Resetting.value || orders86TogglingId.value !== null) return;",
    );
  });

  it("OwnerKitchen 86 toggle serializes", () => {
    const src = read("pages/OwnerKitchen.vue");
    expect(src).toContain("if (eightySixTogglingId.value !== null) return;");
    expect(src).toContain(
      "if (eightySixTogglingId.value === dish.id) eightySixTogglingId.value = null;",
    );
  });

  it("OwnerDashboardDishPanel toggle serializes", () => {
    const src = read("components/OwnerDashboardDishPanel.vue");
    expect(src).toContain("if (togglingId.value !== null) return;");
    expect(src).toContain(
      "if (togglingId.value === dish.id) togglingId.value = null;",
    );
  });

  it("OwnerPromotions toggle serializes", () => {
    const src = read("pages/OwnerPromotions.vue");
    expect(src).toContain("if (togglingId.value !== null) return;");
    expect(src).toContain(
      "if (togglingId.value === promo.id) togglingId.value = null;",
    );
  });

  it("86 board buttons cross-disable while busy", () => {
    const orders = read("components/OwnerOrders86Board.vue");
    expect(orders).toContain(
      ':disabled="markingUnavailable || resetting || togglingId !== null"',
    );
    expect(orders).toContain(
      ':disabled="resetting || markingUnavailable || togglingId !== null"',
    );
    expect(orders).toContain(
      ':disabled="togglingId !== null || markingUnavailable || resetting"',
    );
    const kitchen = read("components/OwnerKitchen86Board.vue");
    expect(kitchen).toContain(':disabled="togglingId !== null"');
    const panel = read("components/OwnerDashboardDishPanel.vue");
    expect(panel).toContain(':disabled="togglingId !== null"');
  });
});
