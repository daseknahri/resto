// Heavy38 C store residuals (25 Dec 2026): guest-COD owner toggle,
// matrix bulk price edit, shop-vocab owner order labels, proactive
// stock-shortage override button.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { applyVariantBulkPrice } from "../shopCatalog";
import { ownerOrderLabelKey } from "../deliveryVocab";

const src = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const stepPublish = src("../../onboarding/StepPublish.vue");
const stepDishes = src("../../onboarding/StepDishes.vue");
const ownerOrders = src("../../pages/OwnerOrders.vue");

describe("Heavy38c guest-COD owner toggle", () => {
  it("toggle + cap render beside account-required with stable ids", () => {
    expect(stepPublish).toContain('id="sp-guest-cod-enabled"');
    expect(stepPublish).toContain('id="sp-guest-cod-max-total"');
    expect(stepPublish).toContain("form.guest_cod_enabled");
    expect(stepPublish).toContain("form.guest_cod_max_total");
    expect(stepPublish).toContain("stepPublish.guestCod");
    // account-required blocks guests: the hint must say so in place
    expect(stepPublish).toContain("stepPublish.guestCodBlockedHint");
  });

  it("load/save/resync carry both fields (no silent revert)", () => {
    expect(stepPublish).toMatch(
      /form\.guest_cod_enabled = data\?\.guest_cod_enabled !== false/);
    expect(stepPublish).toMatch(
      /guest_cod_enabled: Boolean\(form\.guest_cod_enabled\)/);
    expect(stepPublish).toMatch(
      /guest_cod_max_total: Math\.max\(0, Number\(form\.guest_cod_max_total\) \|\| 0\)/);
    expect(stepPublish).toMatch(
      /form\.guest_cod_enabled = saved\?\.guest_cod_enabled !== false/);
  });
});

describe("Heavy38c matrix bulk price edit", () => {
  it("applyVariantBulkPrice sets every grouped + flat variant", () => {
    const dish = {
      options: [{ name: "Extra", price_absolute: null }],
      option_groups: [
        { options: [{ name: "M / Red", price_absolute: 100 },
                    { name: "L / Red", price_absolute: null }] },
        { options: [{ name: "Gift wrap", price_absolute: 5 }] },
      ],
    };
    expect(applyVariantBulkPrice(dish, 149)).toBe(4);
    expect(dish.options[0].price_absolute).toBe(149);
    expect(dish.option_groups[0].options.map((o) => o.price_absolute))
      .toEqual([149, 149]);
    expect(dish.option_groups[1].options[0].price_absolute).toBe(149);
  });

  it("invalid price changes nothing and returns 0", () => {
    const dish = { option_groups: [{ options: [{ price_absolute: 10 }] }] };
    for (const bad of ["", null, undefined, -5, "abc", NaN]) {
      expect(applyVariantBulkPrice(dish, bad)).toBe(0);
      expect(dish.option_groups[0].options[0].price_absolute).toBe(10);
    }
    expect(applyVariantBulkPrice(null, 10)).toBe(0);
    expect(applyVariantBulkPrice({}, 10)).toBe(0);
  });

  it("StepDishes wires a bulk-apply button to the matrix price", () => {
    expect(stepDishes).toContain("applyVariantBulkPrice");
    expect(stepDishes).toContain("stepDishes.variantMatrixBulkPrice");
    expect(stepDishes).toContain("applyMatrixBulkPrice(editingDish)");
  });
});

describe("Heavy38c shop-vocab owner order labels", () => {
  it("shops pack, restaurants prepare, pharmacy packs too", () => {
    for (const bt of ["retail", "grocery", "bakery", "other", "pharmacy"]) {
      expect(ownerOrderLabelKey(bt, "start"), bt)
        .toBe("ownerOrders.startPacking");
      expect(ownerOrderLabelKey(bt, "preparing"), bt)
        .toBe("ownerOrders.statusPacking");
      expect(ownerOrderLabelKey(bt, "ready"), bt)
        .toBe("ownerOrders.markPacked");
    }
    for (const bt of ["restaurant", "cafe", "", null]) {
      expect(ownerOrderLabelKey(bt, "start"), String(bt))
        .toBe("ownerOrders.startPreparing");
      expect(ownerOrderLabelKey(bt, "preparing"), String(bt))
        .toBe("ownerOrders.statusPreparing");
      expect(ownerOrderLabelKey(bt, "ready"), String(bt))
        .toBe("ownerOrders.markReady");
    }
  });

  it("OwnerOrders uses the vocab helper for action + status", () => {
    expect(ownerOrders).toContain("ownerOrderLabelKey");
    expect(ownerOrders).toContain("tenant.businessType");
  });
});

describe("Heavy38c stock-shortage override button", () => {
  it("pending shortage order shows a proactive override button", () => {
    expect(ownerOrders).toContain("o.stock_shortage");
    expect(ownerOrders).toContain("ownerOrders.stockShortageOverride");
    expect(ownerOrders).toMatch(/confirmWithStockOverride\(o\)/);
  });
});

describe("Heavy38c i18n parity surface", () => {
  it("new keys exist in en/fr/ar", () => {
    for (const rel of ["../../i18n/messages-en.js",
                       "../../i18n/messages-fr.js",
                       "../../i18n/messages-ar.js"]) {
      const text = src(rel);
      for (const key of ["guestCod", "guestCodHint", "guestCodMaxTotal",
                         "guestCodBlockedHint", "variantMatrixBulkPrice",
                         "variantMatrixBulkPriceApplied",
                         "startPacking", "statusPacking", "markPacked"]) {
        expect(text, `${rel} ${key}`).toContain(key);
      }
    }
  });
});
