/**
 * Unit tests for WaiterSettleSheet — the inner body of WaiterPage's settle sheet
 * (cash / wallet / split-by-seat), a FRAGMENT child that owns NO payment logic
 * (RISK FE-2). The parent keeps the modal shell + focus trap + every settle
 * handler; here we verify the form models, the seat-split branch, the split
 * accordion, and that each action fires the right emit with the right payload.
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k) }),
}));

import WaiterSettleSheet from "../WaiterSettleSheet.vue";

const order = {
  id: 7,
  table_label: "T1",
  order_number: 5,
  currency: "MAD",
  fulfillment_type: "table",
  items: [{ id: 1, qty: 2, dish_name: "Pizza", subtotal: 20 }],
};

const baseProps = {
  order,
  seatGroups: [],
  seatGroupsLoading: false,
  seatGroupsError: "",
  cashChange: null,
  settleOutstanding: () => 50,
  fmtOrderPrice: (a, c) => `${a} ${c}`,
  seatGroupLabel: (s) => `Seat ${s.seat}`,
  splitBySeatMode: false,
  cashReceived: "",
  splitSectionOpen: false,
  splitAmount: "",
};

const mountIt = (props = {}) => mount(WaiterSettleSheet, { props: { ...baseProps, ...props } });
const byText = (w, text) => w.findAll("button").filter((b) => b.text().includes(text));

describe("WaiterSettleSheet", () => {
  it("renders the identity line, outstanding and item breakdown", () => {
    const w = mountIt();
    expect(w.text()).toContain("T1");
    expect(w.text()).toContain("50 MAD"); // settleOutstanding -> fmtOrderPrice
    expect(w.text()).toContain("Pizza");
    expect(w.text()).toContain("20 MAD");
  });

  it("shows the standard cash/wallet CTAs when not in seat-split mode", () => {
    const w = mountIt({ splitBySeatMode: false });
    expect(byText(w, "waiterPage.cashFull").length).toBe(1);
    expect(byText(w, "waiterPage.payWalletMethod").length).toBe(1);
    expect(w.find("#waiter-cash-received").exists()).toBe(true);
  });

  it("emits update:cashReceived as the cash input is typed", async () => {
    const w = mountIt();
    await w.find("#waiter-cash-received").setValue("60");
    // type="number" v-model coerces to a Number (unchanged from the original markup).
    expect(w.emitted("update:cashReceived")[0]).toEqual([60]);
  });

  it("shows the change line only when cashChange is set", () => {
    expect(mountIt({ cashChange: null }).text()).not.toContain("waiterPage.cashChange");
    expect(mountIt({ cashChange: "10.00" }).text()).toContain("waiterPage.cashChange");
  });

  it("emits payCash / payWallet from the primary CTAs", async () => {
    const w = mountIt();
    await byText(w, "waiterPage.cashFull")[0].trigger("click");
    await byText(w, "waiterPage.payWalletMethod")[0].trigger("click");
    expect(w.emitted("payCash")).toBeTruthy();
    expect(w.emitted("payWallet")).toBeTruthy();
  });

  it("emits payCash with 'full' from the big Cash-full button (Wave M M-21)", async () => {
    const w = mountIt();
    await byText(w, "waiterPage.cashFull")[0].trigger("click");
    expect(w.emitted("payCash")[0]).toEqual(["full"]);
  });

  it("emits payCash with no payload from the split-section Cash button (Wave M M-21)", async () => {
    // A stale typed amount must reach the parent as "no mode" (partial), never
    // as a full settle — the parent only treats the explicit 'full' as full.
    const w = mountIt({ splitSectionOpen: true, splitAmount: "20.00" });
    await byText(w, "waiterPage.payCash")[0].trigger("click");
    expect(w.emitted("payCash")[0]).toEqual([]);
  });

  it("toggles seat-split mode and requests a seat-group load when turning it on", async () => {
    const w = mountIt({ splitBySeatMode: false });
    await byText(w, "waiterPage.splitBySeat")[0].trigger("click");
    expect(w.emitted("update:splitBySeatMode")[0]).toEqual([true]);
    expect(w.emitted("loadSeatGroups")).toBeTruthy();
  });

  it("hides the seat-split toggle for non-table orders", () => {
    const w = mountIt({ order: { ...order, fulfillment_type: "delivery" } });
    expect(byText(w, "waiterPage.splitBySeat").length).toBe(0);
  });

  it("renders seat rows and emits per-seat pay actions with the seat payload", async () => {
    const seat = { seat: 2, subtotal: 25, items: [{ id: 1 }] };
    const w = mountIt({ splitBySeatMode: true, seatGroups: [seat] });
    expect(w.text()).toContain("Seat 2");
    await byText(w, "waiterPage.payCash")[0].trigger("click");
    await byText(w, "waiterPage.payWalletForSeat")[0].trigger("click");
    expect(w.emitted("payCashForSeat")[0]).toEqual([seat]);
    expect(w.emitted("payWalletForSeat")[0]).toEqual([seat]);
  });

  it("shows the seat-split loading and error states", () => {
    expect(mountIt({ splitBySeatMode: true, seatGroupsLoading: true }).find(".ui-skeleton").exists()).toBe(true);
    expect(mountIt({ splitBySeatMode: true, seatGroupsError: "boom" }).text()).toContain("boom");
  });

  it("quick-split ÷n sets splitAmount to the divided outstanding", async () => {
    const w = mountIt({ splitSectionOpen: true });
    await byText(w, "÷2")[0].trigger("click");
    expect(w.emitted("update:splitAmount")[0]).toEqual(["25.00"]); // 50 / 2
  });

  it("emits close from the cancel button", async () => {
    const w = mountIt();
    await byText(w, "common.cancel")[0].trigger("click");
    expect(w.emitted("close")).toBeTruthy();
  });

  it("renders comped settle lines at 0.00 with a Comped badge (R10-C / U1)", () => {
    const compedOrder = {
      ...order,
      items: [
        { id: 1, qty: 1, dish_name: "Soup", subtotal: 40, is_comped: true },
        { id: 2, qty: 1, dish_name: "Salad", subtotal: 10 },
      ],
    };
    const w = mountIt({ order: compedOrder });
    expect(w.text()).toContain("Soup");
    expect(w.text()).toContain("0 MAD"); // comped line bills 0, not 40
    expect(w.text()).toContain("10 MAD");
    expect(w.text()).toContain("waiterPage.compedBadge");
  });

  it("renders voided settle lines at 0 with a Voided badge (POS-KITCHEN 15 Dec)", () => {
    const voidedOrder = {
      ...order,
      items: [
        { id: 1, qty: 1, dish_name: "Soup", subtotal: 40, is_voided: true },
        { id: 2, qty: 1, dish_name: "Salad", subtotal: 10 },
      ],
    };
    const w = mountIt({ order: voidedOrder });
    expect(w.text()).toContain("Soup");
    expect(w.text()).toContain("0 MAD"); // voided line bills 0, not 40
    expect(w.text()).not.toContain("40 MAD");
    expect(w.text()).toContain("10 MAD");
    expect(w.text()).toContain("waiterPage.voidedBadge");
  });

  it("shows the seat amount on the row and a free marker on a fully-comped seat (R10-C / U2)", () => {
    // Realistic seatGroupLabel (mirrors WaiterPage.vue): the amount rides in the label.
    const label = (s) => `Seat ${s.seat} \u2014 ${s.subtotal} MAD`;
    const seats = [
      { seat: 1, subtotal: "0.00", items: [{ id: 1, is_comped: true }] },
      { seat: 2, subtotal: "60.00", items: [{ id: 2, is_comped: false }] },
    ];
    const w = mountIt({ splitBySeatMode: true, seatGroups: seats, seatGroupLabel: label });
    expect(w.text()).toContain("Seat 1 \u2014 0.00 MAD");
    expect(w.text()).toContain("Seat 2 \u2014 60.00 MAD");
    expect(w.text()).toContain("waiterPage.compedBadge");
  });

  it("shows no free marker on a seat with no comped lines (R10-C / U2 control)", () => {
    const label = (s) => `Seat ${s.seat} \u2014 ${s.subtotal} MAD`;
    const seats = [{ seat: 2, subtotal: "60.00", items: [{ id: 2, is_comped: false }] }];
    const w = mountIt({ splitBySeatMode: true, seatGroups: seats, seatGroupLabel: label });
    expect(w.text()).toContain("Seat 2 \u2014 60.00 MAD");
    expect(w.text()).not.toContain("waiterPage.compedBadge");
  });

  // ── R10-J (R10-10): a fully-comped (0.00) seat must not offer a payable action ──
  // DISABLE chosen over toast: the Comped badge already explains the 0.00, and a
  // disabled button is visible BEFORE the tap instead of failing after it. The
  // parent's early return (amount <= 0) stays as the backstop for other callers.
  it("R10-10: disables both seat pay buttons for a fully-comped 0.00 seat and emits nothing on click", async () => {
    const seats = [{ seat: 1, subtotal: "0.00", items: [{ id: 1, is_comped: true }] }];
    const w = mountIt({ splitBySeatMode: true, seatGroups: seats });
    const cashBtn = byText(w, "waiterPage.payCash")[0];
    const walletBtn = byText(w, "waiterPage.payWalletForSeat")[0];
    expect(cashBtn.attributes("disabled")).toBeDefined();
    expect(walletBtn.attributes("disabled")).toBeDefined();
    await cashBtn.trigger("click");
    await walletBtn.trigger("click");
    expect(w.emitted("payCashForSeat")).toBeUndefined();
    expect(w.emitted("payWalletForSeat")).toBeUndefined();
  });

  it("R10-10: keeps both seat pay buttons enabled for a payable seat (control)", async () => {
    const seats = [{ seat: 2, subtotal: "60.00", items: [{ id: 2, is_comped: false }] }];
    const w = mountIt({ splitBySeatMode: true, seatGroups: seats });
    const cashBtn = byText(w, "waiterPage.payCash")[0];
    const walletBtn = byText(w, "waiterPage.payWalletForSeat")[0];
    expect(cashBtn.attributes("disabled")).toBeUndefined();
    expect(walletBtn.attributes("disabled")).toBeUndefined();
    await cashBtn.trigger("click");
    await walletBtn.trigger("click");
    expect(w.emitted("payCashForSeat")[0]).toEqual([seats[0]]);
    expect(w.emitted("payWalletForSeat")[0]).toEqual([seats[0]]);
  });

  it("R10-10: disables the seat pay buttons when no subtotal rides along but every item is comped (fallback path)", async () => {
    // seatPayableAmount falls back to summing non-comped item subtotals when the
    // seat carries no subtotal (older seat-group shapes).
    const seats = [{ seat: 1, items: [{ id: 1, subtotal: 40, is_comped: true }] }];
    const w = mountIt({ splitBySeatMode: true, seatGroups: seats });
    expect(byText(w, "waiterPage.payCash")[0].attributes("disabled")).toBeDefined();
    expect(byText(w, "waiterPage.payWalletForSeat")[0].attributes("disabled")).toBeDefined();
  });
});

// ── W11-C (R11-M3): the seat pay buttons guard on `payable`, not `subtotal` ──
// A seat whose promo share zeroes its payable (subtotal > 0, payable 0.00)
// must not offer a pay button that silently does nothing (R10-10 again).
describe("WaiterSettleSheet R11-M3 — seat pay buttons guard on payable", () => {
  it("disables both seat pay buttons when payable is 0.00 even though subtotal is 30.00", async () => {
    const seats = [{ seat: 1, subtotal: "30.00", payable: "0.00", items: [{ id: 1, is_comped: false }] }];
    const w = mountIt({ splitBySeatMode: true, seatGroups: seats });
    const cashBtn = byText(w, "waiterPage.payCash")[0];
    const walletBtn = byText(w, "waiterPage.payWalletForSeat")[0];
    expect(cashBtn.attributes("disabled")).toBeDefined();
    expect(walletBtn.attributes("disabled")).toBeDefined();
    await cashBtn.trigger("click");
    await walletBtn.trigger("click");
    expect(w.emitted("payCashForSeat")).toBeUndefined();
    expect(w.emitted("payWalletForSeat")).toBeUndefined();
  });

  it("keeps both seat pay buttons enabled when payable is 25.00 (control)", async () => {
    const seats = [{ seat: 1, subtotal: "30.00", payable: "25.00", items: [{ id: 1, is_comped: false }] }];
    const w = mountIt({ splitBySeatMode: true, seatGroups: seats });
    expect(byText(w, "waiterPage.payCash")[0].attributes("disabled")).toBeUndefined();
    expect(byText(w, "waiterPage.payWalletForSeat")[0].attributes("disabled")).toBeUndefined();
  });

  it("falls back to subtotal when a seat carries no payable (older responses)", async () => {
    const seats = [{ seat: 1, subtotal: "30.00", items: [{ id: 1, is_comped: false }] }];
    const w = mountIt({ splitBySeatMode: true, seatGroups: seats });
    expect(byText(w, "waiterPage.payCash")[0].attributes("disabled")).toBeUndefined();
  });
});

describe("WaiterSettleSheet busy state (payment POST in flight)", () => {
  it("disables every pay/close control while busy", async () => {
    const w = mountIt({ busy: true, splitSectionOpen: true });
    for (const b of w.findAll("button")) {
      expect(b.attributes("disabled")).toBeDefined();
    }
    expect(w.find("#waiter-cash-received").attributes("disabled")).toBeDefined();
    await byText(w, "waiterPage.cashFull")[0].trigger("click");
    expect(w.emitted("payCash")).toBeUndefined();
  });

  it("controls are enabled when not busy (control)", () => {
    const w = mountIt({ busy: false });
    expect(byText(w, "waiterPage.cashFull")[0].attributes("disabled")).toBeUndefined();
  });
});
