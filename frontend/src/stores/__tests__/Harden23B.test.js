/**
 * Harden23 Track B (23 Dec 2026): offline wallet refusal is
 * case-insensitive (a "Wallet"/"WALLET" tender must never enter the
 * offline queue -- replay would 403 and the op would drop), and the
 * ESC/POS facture carries the same reconciling rows as the HTML
 * facture (discount/delivery/tip/payments/phone/date) so the printed
 * lines add up to TOTAL TTC.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useTableSessionStore } from "../tableSession";
import { useWaiterStore } from "../waiter";
import { buildEscPosReceipt } from "../../lib/thermal";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), patch: vi.fn(), post: vi.fn() },
}));
vi.mock("../../lib/idempotency", () => ({
  newIdempotencyKey: vi.fn(() => "test-key"),
}));

const localStorageMock = (() => {
  let store = {};
  return {
    getItem: vi.fn((k) => store[k] ?? null),
    setItem: vi.fn((k, v) => { store[k] = String(v); }),
    removeItem: vi.fn((k) => { delete store[k]; }),
    clear: vi.fn(() => { store = {}; }),
  };
})();
Object.defineProperty(globalThis, "localStorage", {
  value: localStorageMock, writable: true,
});

describe("offline wallet refusal (harden23-b)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    localStorageMock.clear();
  });

  it("enqueueSessionOp refuses wallet in any case", () => {
    const waiter = useWaiterStore();
    waiter.staffId = 7;
    expect(waiter.enqueueSessionOp({
      action: "pay", method: "Wallet", sessionId: 1,
    })).toBe(false);
    expect(waiter.enqueueSessionOp({
      action: "pay", sessionId: 1, body: { method: "WALLET" },
    })).toBe(false);
    expect(waiter.offlineQueue).toHaveLength(0);
  });

  it("offline pay with Wallet method is refused, not queued", async () => {
    const waiter = useWaiterStore();
    waiter.staffId = 7;
    const store = useTableSessionStore();
    const orig = Object.getOwnPropertyDescriptor(globalThis, "navigator");
    Object.defineProperty(globalThis, "navigator", {
      value: { onLine: false }, configurable: true,
    });
    try {
      const out = await store.pay(5, { method: "Wallet", amount: "30.00" });
      expect(out.queued).toBe(false);
      expect(out.errorCode).toBe("wallet_offline_refused");
      expect(waiter.offlineQueue).toHaveLength(0);
    } finally {
      if (orig) Object.defineProperty(globalThis, "navigator", orig);
    }
  });
});

describe("ESC/POS facture reconciliation (harden23-b)", () => {
  it("carries discount, delivery, tip, payments, phone and date", () => {
    const receipt = {
      legal_name: "Cafe Atlas SARL",
      address: "1 Rue de Tanger",
      phone: "0612345678",
      ice: "123456789012345",
      rc_number: "RC-77",
      display_number: "2026-000042",
      order_number: "A-42",
      table_label: "T3",
      customer_name: "Sara",
      currency: "MAD",
      vat_label: "TVA",
      // Harden24-D: real snapshots carry gross_ttc (100) alongside
      // paid_ttc (90, discount-netted); rows print gross so the
      // Remise row subtracts the discount exactly once.
      lines: [{ qty: 1, name: "Tajine", gross_ttc: "100.00", paid_ttc: "90.00", comped: false }],
      discount: "10.00",
      delivery_fee: "15.00",
      tip_amount: "5.00",
      total_ht: "81.82",
      total_tva: "8.18",
      total_ttc: "110.00",
      tva_breakdown: [
        { rate: "10.00", gross_ttc: "90.00", net_ht: "81.82", tva_amount: "8.18" },
      ],
      payments: [{ method: "cash", amount: "110.00" }],
      receipt_message: "Merci",
      issued_at: "2026-12-16T20:05:00Z",
    };
    const bytes = buildEscPosReceipt(receipt, { widthMm: 80 });
    const text = new TextDecoder("latin1").decode(bytes);
    expect(text).toContain("0612345678");
    expect(text).toContain("2026");
    expect(text).toContain("Remise");
    expect(text).toContain("-10.00");
    expect(text).toContain("Livraison");
    expect(text).toContain("15.00");
    expect(text).toContain("Pourboire");
    expect(text).toContain("5.00");
    expect(text).toContain("Paiement cash");
    expect(text).toContain("110.00");
  });
});
