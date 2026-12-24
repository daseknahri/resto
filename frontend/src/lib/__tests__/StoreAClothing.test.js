// Store-A clothing/retail variants proof tests (24 Dec 2026).
// Gaps: no size x colour matrix entry (owner hand-types every
// combination row), a product whose required variant group is fully
// sold out still reads orderable on cards, and the per-variant photo
// the owner set is never shown when the customer picks that variant.
import { describe, expect, it } from "vitest";
import {
  dishVariantsSoldOut,
  selectedVariantImage,
  variantMatrixRows,
} from "../shopCatalog";

describe("StoreA clothing variants", () => {
  it("matrix rows cover every size x colour with SKU/stock/price", () => {
    const rows = variantMatrixRows("S, M, L", "Red, Blue", {
      skuPrefix: "TEE",
      stockQty: 5,
      priceAbsolute: 199,
    });
    expect(rows).toHaveLength(6);
    expect(rows[0]).toEqual({
      name: "S / Red", sku: "TEE-S-RED", stock_qty: 5, price_absolute: 199,
    });
    expect(rows[5].name).toBe("L / Blue");
    expect(rows[5].sku).toBe("TEE-L-BLUE");
  });

  it("matrix dedupes inputs, skips existing rows, single axis works", () => {
    const rows = variantMatrixRows("M, m, L;", "", {
      existingNames: ["M"],
    });
    expect(rows.map((r) => r.name)).toEqual(["L"]);
    expect(rows[0].sku).toBe("");
    expect(rows[0].stock_qty).toBeNull();
    expect(rows[0].price_absolute).toBeNull();
  });

  it("matrix caps runaway combinations and sanitises SKUs", () => {
    const sizes = Array.from({ length: 30 }, (_, i) => `S${i}`).join(",");
    const colors = Array.from({ length: 30 }, (_, i) => `C${i}`).join(",");
    expect(variantMatrixRows(sizes, colors, {}).length).toBeLessThanOrEqual(200);
    const [row] = variantMatrixRows("XL / tall", "Rouge fonce", { skuPrefix: "t shirt!" });
    expect(row.sku).toMatch(/^[A-Z0-9-]+$/);
    expect(row.sku.length).toBeLessThanOrEqual(64);
  });

  it("required group fully sold out = dish sold out; optional is not", () => {
    const dead = { name: "M / Red", stock_qty: 0, is_available: true };
    const live = { name: "L / Red", stock_qty: 2, is_available: true };
    expect(dishVariantsSoldOut({
      option_groups: [{ min_select: 1, options: [dead] }], options: [],
    })).toBe(true);
    expect(dishVariantsSoldOut({
      option_groups: [{ min_select: 1, options: [dead, live] }], options: [],
    })).toBe(false);
    expect(dishVariantsSoldOut({
      option_groups: [{ min_select: 0, options: [dead] }], options: [],
    })).toBe(false);
    expect(dishVariantsSoldOut({
      option_groups: [], options: [{ ...dead, is_required: true }],
    })).toBe(true);
    expect(dishVariantsSoldOut({ option_groups: [], options: [] })).toBe(false);
    expect(dishVariantsSoldOut(null)).toBe(false);
  });

  it("selected variant photo wins, unsafe URLs never render", () => {
    expect(selectedVariantImage([
      { name: "M / Red", image_url: "" },
      { name: "M / Blue", image_url: "https://example.com/blue.jpg" },
    ])).toBe("https://example.com/blue.jpg");
    expect(selectedVariantImage([
      { name: "X", image_url: "javascript:alert(1)" },
    ])).toBe("");
    expect(selectedVariantImage([])).toBe("");
  });
});
