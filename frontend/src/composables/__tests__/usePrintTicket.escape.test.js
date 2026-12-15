/**
 * Gap round c: table_label was the one unescaped interpolation in the
 * print-ticket document.write HTML.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("../useI18n", () => ({
  useI18n: () => ({
    t: (key, params) => (params?.table ? `Table ${params.table}` : key),
    formatNumber: (n) => String(n),
    currentLocale: { value: "fr" },
  }),
}));
vi.mock("../../stores/toast", () => ({ useToastStore: () => ({ show: vi.fn() }) }));
vi.mock("../../stores/tenant", () => ({ useTenantStore: () => ({ meta: null }) }));

import { usePrintTicket } from "../usePrintTicket";

describe("usePrintTicket escaping", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("escapes a markup table label in the printed ticket", () => {
    const written = [];
    const win = {
      document: { write: (h) => written.push(h), close: vi.fn() },
      focus: vi.fn(), print: vi.fn(), close: vi.fn(),
    };
    vi.spyOn(window, "open").mockReturnValue(win);
    const { printTicket } = usePrintTicket();
    printTicket({
      order_number: "ORD-1", fulfillment_type: "table",
      table_label: '<img src=x onerror="alert(1)">',
      items: [], total: "10.00", currency: "MAD",
      created_at: new Date().toISOString(),
    });
    const html = written.join("");
    expect(html).not.toContain('<img src=x onerror');
    expect(html).toContain("&lt;img");
  });
});
