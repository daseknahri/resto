/** Harden24 D: facture rows reconcile, offline flush crash-safety,
 * permanent-4xx not queued, shift-summary error is a code (i18n). */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useWaiterStore } from "../waiter";
import api from "../../lib/api";
import { buildEscPosReceipt, buildFiscalReceiptHtml } from "../../lib/thermal";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), patch: vi.fn(), post: vi.fn() },
}));
vi.mock("../../lib/idempotency", () => ({
  newIdempotencyKey: vi.fn(() => "test-key"),
}));
const ls = (() => { let s = {}; return {
  getItem: vi.fn((k) => s[k] ?? null),
  setItem: vi.fn((k, v) => { s[k] = String(v); }),
  removeItem: vi.fn((k) => { delete s[k]; }),
  clear: vi.fn(() => { s = {}; }),
}; })();
Object.defineProperty(globalThis, "localStorage", { value: ls, writable: true });

const receipt = {
  legal_name: "Atlas", display_number: "2026-000001", order_number: "O1",
  currency: "MAD", vat_label: "TVA",
  lines: [{ qty: 1, name: "Tajine", gross_ttc: "100.00", paid_ttc: "90.00", comped: false }],
  discount: "10.00", delivery_fee: "15.00", tip_amount: "5.00",
  other_adjustment: "0.00",
  total_ht: "81.82", total_tva: "8.18", total_ttc: "110.00",
  tva_breakdown: [{ rate: "10.00", gross_ttc: "90.00", net_ht: "81.82", tva_amount: "8.18" }],
  payments: [{ method: "cash", amount: "110.00" }],
  issued_at: "2026-12-23T10:00:00Z",
};

describe("facture reconciliation (harden24-d)", () => {
  it("ESC/POS line rows are gross so discount is subtracted once", () => {
    const text = new TextDecoder("latin1").decode(buildEscPosReceipt(receipt, { widthMm: 80 }));
    expect(text).toMatch(/Tajine\s+100\.00/);
    expect(text).toMatch(/Remise\s+-10\.00/);
    expect(text).toMatch(/TOTAL TTC\s+110\.00 MAD/);
  });
  it("HTML line rows are gross so discount is subtracted once", () => {
    const html = buildFiscalReceiptHtml(receipt, { widthMm: 80 });
    expect(html).toContain(">100.00<");
    expect(html).not.toContain(">90.00<");
  });
  it("legacy snapshot without gross/adjustment still reconciles", () => {
    const legacy = { ...receipt, other_adjustment: undefined,
      lines: [{ qty: 1, name: "Tajine", paid_ttc: "90.00", comped: false }] };
    const text = new TextDecoder("latin1").decode(buildEscPosReceipt(legacy, { widthMm: 80 }));
    // paid lines already net discount: no second Remise subtraction
    expect(text).not.toContain("Remise");
    expect(text).toMatch(/Tajine\s+90\.00/);
  });
});

describe("offline queue (harden24-d)", () => {
  beforeEach(() => { setActivePinia(createPinia()); vi.clearAllMocks(); ls.clear(); });

  it("flush keeps op persisted until server confirms (crash-safe)", async () => {
    const waiter = useWaiterStore(); waiter.staffId = 7; waiter.isOnline = true;
    waiter.enqueueSessionOp({ action: "pay", sessionId: 5,
      body: { method: "cash", amount: "50.00" }, idempotency_key: "pay-1" });
    let resolvePost; api.post.mockReturnValue(new Promise((r) => { resolvePost = r; }));
    const flushing = waiter.flushQueue({});
    // Mid-flight: a crash/reload here must not lose the cash pay.
    const persisted = JSON.parse(ls.getItem("kepoli.waiterQueue.v1") || "[]");
    expect(persisted.some((e) => e.idempotency_key === "pay-1")).toBe(true);
    expect(waiter.offlineQueue.some((e) => e.idempotency_key === "pay-1")).toBe(true);
    resolvePost({ data: {} });
    await flushing;
    expect(waiter.offlineQueue).toHaveLength(0);
    expect(JSON.parse(ls.getItem("kepoli.waiterQueue.v1") || "[]")).toHaveLength(0);
  });

  it("advanceStatus permanent 403 is not queued for replay", async () => {
    const waiter = useWaiterStore(); waiter.staffId = 7; waiter.isOnline = true;
    waiter.orders = [{ id: 9, status: "pending", fulfillment_type: "table", payment_status: "paid" }];
    api.patch.mockRejectedValue({ response: { status: 403, data: { code: "forbidden" } } });
    const ok = await waiter.advanceStatus(9);
    expect(ok).toBe(false);
    expect(waiter.offlineQueue).toHaveLength(0);
    expect(waiter.orders[0].status).toBe("pending");
  });

  it("shift summary failure stores a code, not English prose", async () => {
    const waiter = useWaiterStore();
    api.get.mockRejectedValue(new Error("down"));
    await waiter.fetchShiftSummary();
    expect(waiter.shiftSummaryError).toBe("shift_summary_failed");
  });
});
