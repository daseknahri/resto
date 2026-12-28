import { describe, it, expect } from "vitest";
import {
  isReadyDish,
  groupReview,
  reviewCounts,
  mapCsvError,
  validateManual,
  buildCsvExample,
} from "../menuProImport";

const cat = (id, extra = {}) => ({ id, name: `Cat${id}`, is_published: true, ...extra });
const dish = (id, category, extra = {}) => ({
  id, category, name: `Dish${id}`, price: "10.00",
  is_published: true, is_available: true, is_demo: false, ...extra,
});

describe("isReadyDish / reviewCounts", () => {
  it("ready only when published + available + non-demo + category published", () => {
    expect(isReadyDish(dish(1, 1), cat(1))).toBe(true);
    expect(isReadyDish(dish(1, 1, { is_published: false }), cat(1))).toBe(false);
    expect(isReadyDish(dish(1, 1, { is_available: false }), cat(1))).toBe(false);
    expect(isReadyDish(dish(1, 1, { is_demo: true }), cat(1))).toBe(false);
    expect(isReadyDish(dish(1, 1), cat(1, { is_published: false }))).toBe(false);
    expect(isReadyDish(dish(1, 1), null)).toBe(false);
  });

  it("counts total / ready / drafts truthfully (drafts never count ready)", () => {
    const counts = reviewCounts(
      [cat(1), cat(2, { is_published: false })],
      [dish(1, 1), dish(2, 1, { is_published: false }), dish(3, 2), dish(4, 1, { is_demo: true })],
    );
    expect(counts).toEqual({ total: 4, ready: 1, drafts: 1 });
  });
});

describe("groupReview", () => {
  it("groups in category order, drops empty categories, keeps unassigned last", () => {
    const groups = groupReview(
      [cat(2), cat(1), cat(3)],
      [dish(1, 1), dish(2, 2), dish(3, 99), dish(4, 1, { is_published: false })],
    );
    expect(groups.map((g) => g.category?.id ?? null)).toEqual([2, 1, null]);
    expect(groups[1].dishes.map((d) => d.id)).toEqual([1, 4]);
    expect(groups[1].ready).toBe(1);
    expect(groups[1].drafts).toBe(1);
  });

  it("empty catalogue groups to nothing", () => {
    expect(groupReview([], [])).toEqual([]);
    expect(reviewCounts([], [])).toEqual({ total: 0, ready: 0, drafts: 0 });
  });
});

describe("mapCsvError", () => {
  it("maps backend row errors to owner-word codes with params", () => {
    expect(mapCsvError("Row 12: invalid price '' for 'Tajine' — skipped."))
      .toMatchObject({ code: "invalidPrice", row: 12, name: "Tajine" });
    expect(mapCsvError("Row 4: 'Tajine' already exists in 'Plats' — skipped."))
      .toMatchObject({ code: "duplicate", row: 4, name: "Tajine", category: "Plats" });
    expect(mapCsvError("Row 7: missing name or category — skipped."))
      .toMatchObject({ code: "missingNameOrCategory", row: 7 });
    expect(mapCsvError("Import stopped at 500 rows — split the file and re-import the rest."))
      .toMatchObject({ code: "rowCap" });
  });

  it("never drops an unrecognised error", () => {
    expect(mapCsvError("something else")).toEqual({ code: "unknown", raw: "something else" });
  });
});

describe("validateManual", () => {
  const base = { name: "Tajine", price: "45", categoryId: 1 };
  it("accepts a clean entry and comma decimals", () => {
    expect(validateManual(base)).toEqual({ ok: true, name: "Tajine", price: 45 });
    expect(validateManual({ ...base, price: "45,50" }).price).toBe(45.5);
    expect(validateManual({ name: "X", price: "0", newCategory: "Plats" }).ok).toBe(true);
  });
  it("blank price asks, never invents; bad price and missing fields refuse", () => {
    expect(validateManual({ ...base, price: "" }).code).toBe("priceRequired");
    expect(validateManual({ ...base, price: "abc" }).code).toBe("priceInvalid");
    expect(validateManual({ ...base, price: "-5" }).code).toBe("priceInvalid");
    expect(validateManual({ ...base, name: " " }).code).toBe("nameRequired");
    expect(validateManual({ name: "X", price: "5" }).code).toBe("categoryRequired");
  });
});

describe("buildCsvExample", () => {
  it("uses backend-required headers and marked example rows", () => {
    const csv = buildCsvExample();
    expect(csv.split("\n")[0]).toBe("category_name,dish_name,price");
    expect(csv).toContain("Exemple -");
  });
});
