/**
 * Thermal printing (16 Dec 2026): 58/80mm layouts, kitchen ticket without
 * prices, fiscal receipt with ICE/TVA, ESC/POS bytes.
 */
import { describe, expect, it } from "vitest";
import {
  buildEscPosReceipt,
  buildFiscalReceiptHtml,
  buildKitchenTicketHtml,
  normalizePaperWidth,
} from "../thermal";

const order = {
  order_number: "A-42",
  table_label: "T3",
  fulfillment_type: "table",
  customer_name: "Sara <script>",
  customer_note: "Sans piment",
  fired_course: 1,
  created_at: "2026-12-16T20:00:00Z",
  items: [
    { qty: 2, dish_name: "Tajine", subtotal: "130.00", station: "grill", course: 1, options: [{ name: "Extra citron" }], note: "" },
    { qty: 1, dish_name: "Thé", subtotal: "15.00", station: "bar", course: 0, options: [], note: "Sans sucre" },
    { qty: 1, dish_name: "Dessert", subtotal: "40.00", station: "grill", course: 3, options: [], note: "" },
    { qty: 1, dish_name: "Annulé", subtotal: "10.00", station: "grill", course: 1, is_voided: true },
  ],
};

const receipt = {
  legal_name: "Cafe Atlas SARL",
  tenant_name: "Atlas",
  address: "1 Rue de Tanger",
  phone: "0612345678",
  ice: "123456789012345",
  rc_number: "RC-77",
  if_number: "IF-88",
  patente_number: "PAT-99",
  display_number: "2026-000042",
  order_number: "A-42",
  table_label: "T3",
  customer_name: "Sara",
  currency: "MAD",
  vat_label: "TVA",
  lines: [
    { qty: 1, name: "Tajine", paid_ttc: "110.00", comped: false },
    { qty: 1, name: "Vin", paid_ttc: "120.00", comped: false },
  ],
  discount: "0.00",
  delivery_fee: "0.00",
  tip_amount: "0.00",
  total_ht: "200.00",
  total_tva: "30.00",
  total_ttc: "230.00",
  tva_breakdown: [
    { rate: "10.00", gross_ttc: "110.00", net_ht: "100.00", tva_amount: "10.00" },
    { rate: "20.00", gross_ttc: "120.00", net_ht: "100.00", tva_amount: "20.00" },
  ],
  payments: [{ method: "cash", amount: "230.00" }],
  receipt_message: "Merci",
  issued_at: "2026-12-16T20:05:00Z",
};

describe("thermal paper widths", () => {
  it("normalizes to 58 or 80 only", () => {
    expect(normalizePaperWidth(58)).toBe(58);
    expect(normalizePaperWidth("58")).toBe(58);
    expect(normalizePaperWidth(80)).toBe(80);
    expect(normalizePaperWidth(72)).toBe(80);
    expect(normalizePaperWidth(undefined)).toBe(80);
  });

  it("58mm layout is narrower with matching @page", () => {
    const html58 = buildKitchenTicketHtml(order, { widthMm: 58 });
    const html80 = buildKitchenTicketHtml(order, { widthMm: 80 });
    expect(html58).toContain("size:58mm auto");
    expect(html58).toContain("width:220px");
    expect(html80).toContain("size:80mm auto");
    expect(html80).toContain("width:300px");
  });
});

describe("kitchen ticket", () => {
  it("groups by station, hides prices and voided, flags held course", () => {
    const html = buildKitchenTicketHtml(order, {
      widthMm: 80,
      labels: { kitchenTicket: "CUISINE", held: "EN ATTENTE", kitchen: "Cuisine" },
    });
    expect(html).toContain("GRILL");
    expect(html).toContain("BAR");
    expect(html).toContain("2x");
    expect(html).toContain("EN ATTENTE");
    expect(html).not.toContain("130.00");
    expect(html).not.toContain("Annulé");
    expect(html).toContain("Sans piment");
  });

  it("escapes customer-typed text", () => {
    const html = buildKitchenTicketHtml(order, { widthMm: 80 });
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
  });
});

describe("fiscal receipt html", () => {
  it("carries identity, sequential number and per-rate TVA", () => {
    const html = buildFiscalReceiptHtml(receipt, { widthMm: 80 });
    expect(html).toContain("Cafe Atlas SARL");
    expect(html).toContain("ICE: 123456789012345");
    expect(html).toContain("RC: RC-77");
    expect(html).toContain("IF: IF-88");
    expect(html).toContain("2026-000042");
    expect(html).toContain("TVA 10.00%");
    expect(html).toContain("TVA 20.00%");
    expect(html).toContain("TOTAL TTC");
    expect(html).toContain("230.00 MAD");
  });
});

describe("ESC/POS bytes", () => {
  it("starts with init, ends with cut, carries ICE and total", () => {
    const bytes = buildEscPosReceipt(receipt, { widthMm: 80 });
    expect(bytes[0]).toBe(0x1b);
    expect(bytes[1]).toBe(0x40);
    const tail = [...bytes.slice(-4)];
    expect(tail).toEqual([0x1d, 0x56, 0x42, 0x00]);
    const text = new TextDecoder("latin1").decode(bytes);
    expect(text).toContain("ICE: 123456789012345");
    expect(text).toContain("Facture N 2026-000042");
    expect(text).toContain("TOTAL TTC");
    expect(text).toContain("230.00 MAD");
  });

  it("58mm rows fit 32 chars and drawer kick is optional", () => {
    const bytes = buildEscPosReceipt(receipt, { widthMm: 58, drawerKick: true });
    const text = new TextDecoder("latin1").decode(bytes);
    for (const line of text.split("\n")) {
      // strip ESC/POS control sequences before measuring printable width
      // eslint-disable-next-line no-control-regex -- ESC/POS control bytes are the subject
      const printable = line.replace(/\x1b[@aE][\x00-\x02]?/g, "").replace(/\x1b\x70..../g, "").replace(/\x1dV../g, "");
      expect(printable.length).toBeLessThanOrEqual(32);
    }
    expect([...bytes]).toContain(0x70); // ESC p drawer kick present
    const noKick = buildEscPosReceipt(receipt, { widthMm: 58 });
    expect(noKick.length).toBeLessThan(bytes.length);
  });
});
