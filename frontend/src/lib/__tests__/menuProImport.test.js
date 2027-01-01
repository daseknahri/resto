import { describe, it, expect } from "vitest";
import {
  isReadyDish,
  groupReview,
  reviewCounts,
  mapCsvError,
  validateManual,
  buildCsvExample,
  photoKey,
  dishesMissingPhoto,
  photoAssignCandidates,
  planBulkPhotos,
  cardPreviewDishes,
  shouldSuggestCardLayout,
  fittingLite,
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
    expect(counts).toEqual({ total: 4, ready: 1, drafts: 1, missingPhotos: 3 });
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
    expect(reviewCounts([], [])).toEqual({ total: 0, ready: 0, drafts: 0, missingPhotos: 0 });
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

describe("bulk photos", () => {
  it("photoKey forgives case, accents, punctuation and copy suffixes", () => {
    expect(photoKey("Jus d'orange.JPG")).toBe(photoKey("jus-d-orange"));
    expect(photoKey("Tajine poulet (1).png")).toBe(photoKey("tajine  poulet"));
    expect(photoKey("Café crème.webp")).toBe("cafe creme");
  });

  it("missing-photo count excludes demo rows and rows with a photo", () => {
    const rows = [
      dish(1, 1),
      dish(2, 1, { image_url: "/media/x.jpg" }),
      dish(3, 1, { is_demo: true }),
      dish(4, 1, { image_url: "  " }),
    ];
    expect(dishesMissingPhoto(rows).map((d) => d.id)).toEqual([1, 4]);
  });

  it("matches files to items by name and reports every unsafe file", () => {
    const rows = [
      dish(1, 1, { name: "Tajine poulet" }),
      dish(2, 1, { name: "Jus d'orange" }),
      dish(3, 1, { name: "Soupe" }),
      dish(4, 1, { name: "Soupe" }),
      dish(5, 1, { name: "Exemple demo", is_demo: true }),
    ];
    const plan = planBulkPhotos(rows, [
      "tajine-poulet.jpg",
      "Jus d'orange (1).png",
      "soupe.jpg",
      "tajine poulet.webp",
      "inconnu.jpg",
      "exemple demo.jpg",
    ]);
    expect(plan.assignments.map((a) => [a.dishId, a.fileIndex])).toEqual([[1, 0], [2, 1]]);
    expect(plan.unmatched.map((u) => [u.fileName, u.reason])).toEqual([
      ["soupe.jpg", "ambiguous"],
      ["tajine poulet.webp", "duplicate"],
      ["inconnu.jpg", "noMatch"],
      ["exemple demo.jpg", "noMatch"],
    ]);
  });

  it("unmatched entries carry candidate ids; assign candidates never guess (A8)", () => {
    const rows = [
      dish(1, 1, { name: "Soupe", image_url: "/media/s.jpg" }),
      dish(2, 1, { name: "Soupe" }),
      dish(3, 1, { name: "Tajine" }),
      dish(4, 1, { name: "Demo", is_demo: true }),
    ];
    const plan = planBulkPhotos(rows, ["soupe.jpg", "inconnu.jpg"]);
    expect(plan.unmatched[0]).toMatchObject({ reason: "ambiguous", candidateDishIds: [1, 2] });
    // Ambiguous: exactly the same-name rows (replace stays possible, confirmed in page).
    expect(photoAssignCandidates(rows, plan.unmatched[0]).map((d) => d.id)).toEqual([1, 2]);
    // No-match: only rows still missing a photo, demo excluded.
    expect(photoAssignCandidates(rows, plan.unmatched[1]).map((d) => d.id)).toEqual([2, 3]);
    expect(photoAssignCandidates(rows, null).map((d) => d.id)).toEqual([2, 3]);
  });

  it("empty inputs plan nothing", () => {
    expect(planBulkPhotos([], [])).toEqual({ assignments: [], unmatched: [] });
    expect(planBulkPhotos([dish(1, 1)], []).assignments).toEqual([]);
  });
});

describe("batch ZIP + one-item multilingual (29 Dec)", () => {
  it("maps structured ZIP errors and keeps unknown visible", async () => {
    const { mapZipErrorDetail } = await import("../menuProImport");
    expect(mapZipErrorDetail({ code: "photoMissing", row: 3, file: "a.jpg" }))
      .toMatchObject({ code: "photoMissing", row: 3 });
    expect(mapZipErrorDetail({ code: "weird" }).code).toBe("unknown");
    expect(mapZipErrorDetail(null).code).toBe("unknown");
  });

  it("builds a multilingual payload, blanks omitted, FR primary", async () => {
    const { buildManualPayload } = await import("../menuProImport");
    expect(buildManualPayload({
      name_fr: "Tajine", name_ar: "طاجين", name_en: " ",
      description_en: "Slow cooked",
    })).toEqual({
      name: "Tajine",
      name_i18n: { fr: "Tajine", ar: "طاجين" },
      description: "Slow cooked",
      description_i18n: { en: "Slow cooked" },
    });
    expect(buildManualPayload({ name_ar: "طاجين" }).name).toBe("طاجين");
  });

  it("review search finds an item by any language, accent-forgiving", async () => {
    const { filterReviewDishes } = await import("../menuProImport");
    const rows = [
      dish(1, 1, { name: "Tajine poulet", name_i18n: { ar: "طاجين دجاج" } }),
      dish(2, 1, { name: "Café crème" }),
    ];
    expect(filterReviewDishes(rows, "cafe").map((d) => d.id)).toEqual([2]);
    expect(filterReviewDishes(rows, "طاجين").map((d) => d.id)).toEqual([1]);
    expect(filterReviewDishes(rows, "")).toHaveLength(2);
  });
});

describe("card-layout suggestion (A8 item 1)", () => {
  const withPhoto = dish(1, 1, { image_url: "/media/tajine.jpg" });
  it("preview uses real photographed dishes only, capped", () => {
    const rows = [withPhoto, dish(2, 1), dish(3, 1, { is_demo: true, image_url: "/media/demo.jpg" }),
      dish(4, 1, { image_url: "/media/soupe.jpg" }), dish(5, 1, { image_url: "/media/jus.jpg" })];
    expect(cardPreviewDishes(rows).map((d) => d.id)).toEqual([1, 4]);
  });
  it("suggests only after an attach, not already card, with a preview", () => {
    expect(shouldSuggestCardLayout({ attached: 1, layout: "row", dishes: [withPhoto] })).toBe(true);
    expect(shouldSuggestCardLayout({ attached: 1, layout: "compact", dishes: [withPhoto] })).toBe(true);
    expect(shouldSuggestCardLayout({ attached: 0, layout: "row", dishes: [withPhoto] })).toBe(false);
    expect(shouldSuggestCardLayout({ attached: 1, layout: "card", dishes: [withPhoto] })).toBe(false);
    expect(shouldSuggestCardLayout({ attached: 1, layout: "row", dishes: [dish(2, 1)] })).toBe(false);
    expect(shouldSuggestCardLayout({ attached: 1, layout: "row", dishes: [dish(3, 1, { is_demo: true, image_url: "/media/d.jpg" })] })).toBe(false);
  });
});

describe("fittingLite (next147-B)", () => {
  it("skippable: no answers preselects nothing and never walls", () => {
    expect(fittingLite()).toEqual({
      packKey: null, businessType: null, doors: ["qr"], skippable: true,
    });
    expect(fittingLite({ what: "unknown", where: "x", how: "y" }).packKey).toBeNull();
  });

  it("store first: a Tangier shop answering WhatsApp + cash gets the store pack", () => {
    const fit = fittingLite({ what: "store", where: "whatsapp", how: "cash" });
    expect(fit.packKey).toBe("convenience_store");
    expect(fit.businessType).toBe("grocery");
    expect(fit.doors).toEqual(["qr", "whatsapp"]);
  });

  it("cafe/restaurant/bakery/pharmacy map to their packs and doors", () => {
    expect(fittingLite({ what: "cafe", where: "in_store", how: "cash" }))
      .toMatchObject({ packKey: "cafe", businessType: "cafe", doors: ["qr", "caisse"] });
    expect(fittingLite({ what: "restaurant", where: "delivery", how: "cash" }))
      .toMatchObject({ packKey: "moroccan", businessType: "restaurant", doors: ["qr", "whatsapp", "delivery"] });
    expect(fittingLite({ what: "bakery" }))
      .toMatchObject({ packKey: "bakery_traditional", businessType: "bakery" });
    expect(fittingLite({ what: "pharmacy", where: "whatsapp", how: "transfer" }))
      .toMatchObject({ packKey: "parapharmacie", businessType: "pharmacy", doors: ["qr", "whatsapp"] });
  });

  it("how they are paid today never invents a wallet door", () => {
    for (const how of ["cash", "transfer", "card"]) {
      expect(fittingLite({ what: "store", how }).doors).not.toContain("wallet");
    }
  });
});
