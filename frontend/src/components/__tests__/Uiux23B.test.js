/**
 * Uiux23 Track B (23 Dec 2026): P2 owner board + customer ordering +
 * Rihla driver operator journeys.
 *
 * 1. Owner cashier modal: "Cash received" is tendered money. Typing the
 *    200 the customer handed over for a 137.50 bill must show the change
 *    to give and settle the collected 137.50 -- not send 200 to the BE,
 *    which refuses overpay_cash and (parent closed the modal on emit)
 *    forced a reopen + retype. Card tender must not be labelled cash.
 * 2. Customer order status: an unpaid COD delivery/pickup order read
 *    "Pay at your table when you leave". It must say pay cash on
 *    handover + the amount; only table orders pay at the table.
 * 3. Cart checkout: validation errors must scroll/focus the first
 *    invalid field (marketplace checkout already does), and the
 *    place-order / WhatsApp CTAs disabled for unavailable items must
 *    say so on the button (banner can be off-screen on a phone).
 * 4. Owner dispatch failed-delivery actions (redispatch / refund-cancel
 *    / pay no-show + confirm/back) and rating stars were ~24px taps.
 * 5. Rihla papers: replacing a submitted document sends an approved
 *    driver back to pending review -- that needs a confirm first, and
 *    the uploading document must show its own busy state.
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k),
  }),
}));

import OwnerOrdersCashierModal from "../OwnerOrdersCashierModal.vue";
import DriverPapersChecklist from "../DriverPapersChecklist.vue";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(join(here, rel), "utf8");

const formatCurrency = (amount, currency = "MAD") => `${currency} ${amount}`;
const mountCashier = (order) =>
  mount(OwnerOrdersCashierModal, {
    props: { order, settling: false, formatCurrency },
    global: { stubs: { teleport: true } },
  });
const settleBtn = (w) =>
  w.findAll("button").find((b) => b.text().includes("ownerOrders.markPaid"));

describe("owner cashier tendered/change (uiux23-b)", () => {
  it("shows change due and settles the collected amount, not the tendered", async () => {
    const o = { id: 1, order_number: "7", total: "137.50", outstanding: "137.50", currency: "MAD" };
    const w = mountCashier(o);
    await w.find('input[type="number"]').setValue("200");
    expect(w.text()).toContain("driver.changeDue");
    expect(w.text()).toContain("62.5");
    await settleBtn(w).trigger("click");
    expect(w.emitted("settle")[0][0].cashAmount).toBe("137.50");
  });

  it("shows the shortfall when tendered is below the bill and settles as typed", async () => {
    const o = { id: 1, order_number: "7", total: "137.50", outstanding: "137.50", currency: "MAD" };
    const w = mountCashier(o);
    await w.find('input[type="number"]').setValue("100");
    expect(w.text()).toContain("driver.changeShort");
    await settleBtn(w).trigger("click");
    expect(w.emitted("settle")[0][0].cashAmount).toBe(100);
  });

  it("card tender is not labelled 'cash received' and shows no change line", async () => {
    const o = { id: 1, order_number: "7", total: "137.50", outstanding: "137.50", currency: "MAD" };
    const w = mountCashier(o);
    const cardBtn = w.findAll("button").find((b) => b.text().includes("dailyReady.cardTender"));
    await cardBtn.trigger("click");
    await w.find('input[type="number"]').setValue("200");
    expect(w.text()).not.toContain("ownerOrders.cashierCashAmount");
    expect(w.text()).not.toContain("driver.changeDue");
    await settleBtn(w).trigger("click");
    expect(w.emitted("settle")[0][0]).toMatchObject({ cashAmount: "137.50", method: "card" });
  });

  it("cashier modal uses logical direction classes (RTL)", () => {
    const s = src("../OwnerOrdersCashierModal.vue");
    expect(s).not.toContain("text-left");
    expect(s).not.toContain("text-right");
    expect(s).not.toContain("mr-2");
  });

  it("owner board closes the cashier modal only on settle success", () => {
    const s = src("../../pages/OwnerOrders.vue");
    expect(s).not.toContain('@settle="settleOrder($event); cashierOrder = null"');
    expect(s).toContain("cashierOrder = null");
  });
});

describe("customer COD status truth (uiux23-b)", () => {
  it("unpaid delivery/pickup says pay cash on handover, table says pay at table", () => {
    const s = src("../../pages/OrderStatus.vue");
    expect(s).toContain("payCashOnHandoverTitle");
    // payAtTable must be gated on the table fulfillment, not the default.
    expect(s).toMatch(/fulfillment_type === 'table'[^<]*payAtTable|payAtTable[^<]*fulfillment_type === 'table'/s);
  });
});

describe("cart checkout validation + disabled reason (uiux23-b)", () => {
  it("validateForm scrolls/focuses the first invalid field", () => {
    const s = src("../../pages/Cart.vue");
    expect(s).toContain("scrollIntoView");
    expect(s).toContain("cart-guest-name");
    expect(s).toContain("cart-guest-phone");
  });

  it("place-order and WhatsApp labels name the unavailable-items block", () => {
    const s = src("../../pages/Cart.vue");
    const hits = s.split("cartHasUnavailableShort").length - 1;
    expect(hits).toBeGreaterThanOrEqual(2);
  });

  it("saved-address delete is a real tap target in both checkouts", () => {
    expect(src("../../pages/Cart.vue")).toMatch(/ui-tap-expand[^>]*deleteSavedAddress|deleteSavedAddress[^>]*ui-tap-expand/s);
    expect(src("../MarketplaceCheckoutDelivery.vue")).toContain("ui-tap-expand");
  });
});

describe("owner dispatch tap targets (uiux23-b)", () => {
  it("failed-delivery actions carry a 44px touch target", () => {
    const s = src("../../pages/OwnerOrders.vue");
    for (const key of ["djRedispatch", "djRefundCancel", "djPayNoshow", "djRefundCancelYes"]) {
      const idx = s.indexOf(`t('ownerOrders.${key}')`);
      expect(idx).toBeGreaterThan(-1);
      const before = s.slice(Math.max(0, idx - 600), idx);
      expect(before).toMatch(/ui-touch-target|min-h-\[44px\]/);
    }
  });
});

describe("rihla papers replace guard (uiux23-b)", () => {
  it("checklist shows which document is uploading", () => {
    const w = mount(DriverPapersChecklist, {
      props: {
        papers: { id: true, licence: false, insurance: false, registration: false },
        uploading: true,
        uploadingKind: "licence",
      },
    });
    const licenceRow = w.find('[data-paper="licence"]');
    expect(licenceRow.text()).toContain("common.loading");
    const idRow = w.find('[data-paper="id"]');
    expect(idRow.text()).not.toContain("common.loading");
  });

  it("papers rows wrap instead of clipping the replace button at 390px FR", () => {
    const s = src("../DriverPapersChecklist.vue");
    expect(s).toContain("flex-wrap");
    expect(s).not.toContain("shrink-0");
  });

  it("driver page confirms before replacing a submitted document", () => {
    const s = src("../../pages/DriverPage.vue");
    expect(s).toContain("useConfirmModal");
    expect(s).toMatch(/papersHint/);
    const uploadIdx = s.indexOf("const uploadDoc");
    const slice = s.slice(uploadIdx, uploadIdx + 1600);
    expect(slice).toContain("confirm(");
  });
});
