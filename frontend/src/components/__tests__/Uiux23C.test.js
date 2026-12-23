/**
 * Uiux23C proof (23 Dec 2026): P3 waiter/table/guest QR/bill UI gaps.
 * - TableSessionPanel: waiter must SEE pending round items before
 *   confirming (confirm-every-round ruling), money formatted, pay
 *   errors translated (never raw codes), split pay cannot fire in a
 *   mode with nothing picked / no split fetched, stale split from
 *   another table never renders.
 * - WaiterSettleSheet: invalid split amount disables split tenders
 *   (parent treats empty/<=0 as FULL outstanding -- money trap).
 * - GuestTableBill: transient poll failure keeps the bill on screen.
 * - WaiterOfflineIndicator: offline + queued shows both facts.
 * - WaiterTableQRModal: close is a touch target with visible focus.
 * - WaiterFloorTileGrid: expand toggle uses aria-expanded.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const get = vi.fn();
const post = vi.fn();
vi.mock("../../lib/api", () => ({
  default: { get: (...a) => get(...a), post: (...a) => post(...a) },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k),
    formatPrice: (n) => `${Number(n).toFixed(2)} MAD`,
  }),
}));

import TableSessionPanel from "../TableSessionPanel.vue";
import WaiterSettleSheet from "../WaiterSettleSheet.vue";
import GuestTableBill from "../GuestTableBill.vue";
import WaiterOfflineIndicator from "../WaiterOfflineIndicator.vue";
import WaiterTableQRModal from "../WaiterTableQRModal.vue";
import WaiterFloorTileGrid from "../WaiterFloorTileGrid.vue";
import { useTableSessionStore } from "../../stores/tableSession";
import { useCartStore } from "../../stores/cart";

const session = {
  id: 9,
  table_label: "Table 7",
  status: "dining",
  bill: { total: "120.00", paid: "0.00", balance: "120.00" },
  rounds: [
    {
      order_id: 1, round_number: 1, status: "pending",
      confirm_state: "pending_confirm", participant_label: "Guest 1",
      signed: false, total: "80.00",
      items: [
        { id: 11, dish_name: "Tagine poulet", qty: 2, amount: "80.00", is_voided: false, is_comped: false },
      ],
    },
    {
      order_id: 2, round_number: 2, status: "confirmed",
      confirm_state: "confirmed", participant_label: "Guest 2",
      signed: true, total: "40.00",
      items: [
        { id: 12, dish_name: "Mint tea", qty: 1, amount: "40.00", is_voided: false, is_comped: false },
      ],
    },
  ],
};

const mountPanel = (sess = session) => {
  setActivePinia(createPinia());
  return mount(TableSessionPanel, { props: { session: sess } });
};
const byText = (w, text) => w.findAll("button").filter((b) => b.text().includes(text));

describe("Uiux23C TableSessionPanel", () => {
  beforeEach(() => { get.mockReset(); post.mockReset(); });

  it("shows pending round items + formatted money before confirm", () => {
    const w = mountPanel();
    const pending = w.find('[data-testid="pending-round-1"]');
    expect(pending.exists()).toBe(true);
    expect(pending.text()).toContain("Tagine poulet");
    expect(pending.text()).toContain("80.00 MAD");
    expect(w.text()).toContain("120.00 MAD");
    expect(w.text()).not.toContain("pending_confirm");
  });

  it("item split with nothing picked cannot pay; hint explains", async () => {
    const w = mountPanel();
    await w.find("select").setValue("item");
    const pay = byText(w, "tableSession.payCash")[0];
    expect(pay.attributes("disabled")).toBeDefined();
    expect(w.text()).toContain("tableSession.pickItemsFirst");
    const box = w.find('input[type="checkbox"]');
    expect(box.exists()).toBe(true);
    await box.setValue(true);
    expect(byText(w, "tableSession.payCash")[0].attributes("disabled")).toBeUndefined();
  });

  it("seat split main pay disabled until split fetched (no seat_not_found tap)", async () => {
    const w = mountPanel();
    await w.find("select").setValue("seat");
    expect(byText(w, "tableSession.payCash")[0].attributes("disabled")).toBeDefined();
    expect(w.text()).toContain("tableSession.showSplitFirst");
  });

  it("equal split invalid shares cannot pay", async () => {
    const w = mountPanel();
    await w.find("select").setValue("equal");
    const shares = w.find('input[type="number"]');
    await shares.setValue(1);
    expect(byText(w, "tableSession.payCash")[0].attributes("disabled")).toBeDefined();
    await shares.setValue(3);
    // still needs the split preview so the waiter sees the share amount
    expect(byText(w, "tableSession.payCash")[0].attributes("disabled")).toBeDefined();
  });

  it("stale split from another session never renders seat buttons", async () => {
    const w = mountPanel();
    const store = useTableSessionStore();
    store.split = {
      mode: "seat", _sessionId: 999, _mode: "seat",
      seats: [{ split_key: "seat:1", seat: 1, amount: "55.00", paid: false }],
    };
    await w.find("select").setValue("seat");
    expect(w.text()).not.toContain("55.00");
  });

  it("pay error is translated, never the raw code", async () => {
    const w = mountPanel();
    const store = useTableSessionStore();
    store.pay = vi.fn().mockResolvedValue({ errorCode: "seat_not_found", queued: false });
    await byText(w, "tableSession.payCash")[0].trigger("click");
    await flushPromises();
    expect(w.text()).not.toContain("seat_not_found");
    const alert = w.find('[role="alert"]');
    expect(alert.exists()).toBe(true);
    expect(alert.text()).toContain("tableSession.actionFailed");
  });

  it("queued offline pay reads as queued, not as a raw code/error", async () => {
    const w = mountPanel();
    const store = useTableSessionStore();
    store.pay = vi.fn().mockResolvedValue({ errorCode: "queued_offline", queued: true });
    await byText(w, "tableSession.payCash")[0].trigger("click");
    await flushPromises();
    expect(w.text()).not.toContain("queued_offline");
    expect(w.text()).toContain("tableSession.queuedOffline");
  });
});

describe("Uiux23C WaiterSettleSheet split amount", () => {
  const base = {
    order: { id: 7, table_label: "T1", order_number: 5, currency: "MAD", fulfillment_type: "table", items: [] },
    seatGroups: [], seatGroupsLoading: false, seatGroupsError: "",
    cashChange: null, settleOutstanding: () => 50,
    fmtOrderPrice: (a, c) => `${a} ${c}`, seatGroupLabel: (s) => `Seat ${s.seat}`,
    splitBySeatMode: false, cashReceived: "", splitSectionOpen: true, splitAmount: "",
  };
  it.each([[""], ["0"], ["-5"], ["60"], ["abc"]])(
    "split tenders disabled for invalid amount %j",
    (amt) => {
      const w = mount(WaiterSettleSheet, { props: { ...base, splitAmount: amt } });
      const splitBtns = w.findAll('[data-testid="split-pay"]');
      expect(splitBtns.length).toBe(3);
      splitBtns.forEach((b) => expect(b.attributes("disabled")).toBeDefined());
      expect(w.find("#settle-amount-7").attributes("aria-invalid")).toBe("true");
      expect(w.text()).toContain("waiterPage.splitAmountInvalid");
    },
  );
  it("split tenders enabled for a valid partial amount", () => {
    const w = mount(WaiterSettleSheet, { props: { ...base, splitAmount: "20.00" } });
    w.findAll('[data-testid="split-pay"]').forEach((b) =>
      expect(b.attributes("disabled")).toBeUndefined());
  });
});

describe("Uiux23C GuestTableBill poll failure", () => {
  it("keeps the bill visible when a refresh poll fails", async () => {
    setActivePinia(createPinia());
    const cart = useCartStore();
    cart.setTableContext("Table 7", "t7");
    const payload = {
      table_label: "Table 7", status: "dining",
      own: { signed: true },
      bill: { total: "50.00", balance: "50.00", own_share: "50.00", own_pending_total: "0.00" },
      rounds: [],
    };
    get.mockResolvedValueOnce({ data: payload });
    const w = mount(GuestTableBill, { props: { tableSlug: "t7" } });
    await flushPromises();
    expect(w.find('[data-testid="guest-table-bill"]').exists()).toBe(true);
    get.mockRejectedValueOnce(new Error("offline"));
    await byText(w, "common.refresh")[0].trigger("click");
    await flushPromises();
    expect(w.find('[data-testid="guest-table-bill"]').exists()).toBe(true);
  });
});

describe("Uiux23C offline / QR / floor", () => {
  it("offline with queued ops shows both facts", () => {
    const w = mount(WaiterOfflineIndicator, {
      props: { online: false, queueLength: 2 },
      global: { stubs: { transition: false } },
    });
    expect(w.text()).toContain("waiterPage.offline");
    expect(w.text()).toContain("waiterPage.syncingQueue");
  });

  it("QR close button is a touch target with a focus ring", () => {
    const w = mount(WaiterTableQRModal, {
      props: { qrDataUrl: "data:image/png;base64,x", qrTableLabel: "Table 5" },
      global: { stubs: { teleport: true } },
    });
    const btn = w.find("button");
    expect(btn.classes()).toContain("ui-touch-target");
    expect(btn.classes().join(" ")).toMatch(/focus-visible:ring/);
  });

  it("floor tile toggle exposes aria-expanded, not aria-pressed", () => {
    const w = mount(WaiterFloorTileGrid, {
      props: {
        tiles: [{ tableKey: "t1", tableLabel: "T1", tableStatus: "open", orders: [], totalOutstanding: 0 }],
        expandedKey: "t1",
        floorTileClass: () => "", floorDotClass: () => "",
        tableStatusBadgeClass: () => "", fmtOrderPrice: (a) => `${a}`,
      },
    });
    const tile = w.find("button");
    expect(tile.attributes("aria-expanded")).toBe("true");
    expect(tile.attributes("aria-pressed")).toBeUndefined();
  });
});
