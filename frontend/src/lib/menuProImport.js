/**
 * Menu Pro import doors + review (S2, 28 Dec 2026) — pure helpers, no I/O.
 *
 * Three doors land on one review screen: template pack (sample content is
 * seeded as draft by the backend), CSV (Menu Pro sends draft=1 so rows land
 * unpublished), manual rapide (created unpublished). Nothing from a door
 * publishes itself; the owner publishes row by row (or all) in review.
 * This module owns the truthful derivations: what counts as "ready",
 * how review groups by category, how backend CSV row errors read in
 * owner words, and manual-entry validation. The page owns fetching.
 */

/** A dish is ready for customers only when published, available, not demo,
 *  and its category is published too. */
export const isReadyDish = (dish, category) =>
  dish?.is_published === true &&
  dish?.is_available !== false &&
  dish?.is_demo !== true &&
  category?.is_published === true;

/**
 * Group dishes under their categories for the review list.
 * Categories keep server order; empty categories are dropped (review is
 * about items, not structure); dishes whose category is missing land in
 * one trailing unassigned group so nothing imported can hide.
 * Returns [{ category|null, dishes, ready, drafts }].
 */
export const groupReview = (categories = [], dishes = []) => {
  const byId = new Map((categories || []).map((c) => [String(c.id), c]));
  const groups = new Map();
  for (const dish of dishes || []) {
    const cat = byId.get(String(dish.category)) || null;
    const key = cat ? String(cat.id) : "__unassigned__";
    if (!groups.has(key)) groups.set(key, { category: cat, dishes: [] });
    groups.get(key).dishes.push(dish);
  }
  const ordered = [];
  for (const cat of categories || []) {
    const g = groups.get(String(cat.id));
    if (g) ordered.push(g);
  }
  const unassigned = groups.get("__unassigned__");
  if (unassigned) ordered.push(unassigned);
  return ordered.map((g) => ({
    ...g,
    ready: g.dishes.filter((d) => isReadyDish(d, g.category)).length,
    drafts: g.dishes.filter((d) => d.is_published !== true).length,
  }));
};

export const reviewCounts = (categories = [], dishes = []) => {
  const groups = groupReview(categories, dishes);
  return {
    total: (dishes || []).length,
    ready: groups.reduce((n, g) => n + g.ready, 0),
    drafts: (dishes || []).filter((d) => d.is_published !== true).length,
    missingPhotos: dishesMissingPhoto(dishes).length,
  };
};

/**
 * Map one backend CSV row error to a stable code + params so the page can
 * render it in the owner's language. Backend shapes (menu/views.py):
 *   Row 12: invalid price 'x' for 'Tajine' — skipped.
 *   Row 4: 'Tajine' already exists in 'Plats' — skipped.
 *   Row 7: missing name or category — skipped.
 *   Import stopped at 500 rows — split the file and re-import the rest.
 * Anything unrecognised stays { code: "unknown", raw } — never dropped.
 */
export const mapCsvError = (raw) => {
  const text = String(raw || "");
  let m = text.match(/^Row (\d+): invalid price '(.*)' for '(.*)'/);
  if (m) return { code: "invalidPrice", row: Number(m[1]), price: m[2], name: m[3], raw: text };
  m = text.match(/^Row (\d+): '(.*)' already exists in '(.*)'/);
  if (m) return { code: "duplicate", row: Number(m[1]), name: m[2], category: m[3], raw: text };
  m = text.match(/^Row (\d+): missing name or category/);
  if (m) return { code: "missingNameOrCategory", row: Number(m[1]), raw: text };
  if (/stopped at 500 rows/.test(text)) return { code: "rowCap", raw: text };
  return { code: "unknown", raw: text };
};

/**
 * Manual rapide validation. Price blank = ask (never invent a price);
 * comma decimals accepted (Moroccan keyboards); negative refused.
 * Returns { ok, code?, name, price } with price normalised to a number.
 */
export const validateManual = ({ name, price, categoryId, newCategory } = {}) => {
  const cleanName = String(name || "").trim();
  if (!cleanName) return { ok: false, code: "nameRequired" };
  const rawPrice = String(price ?? "").trim().replace(",", ".");
  if (!rawPrice) return { ok: false, code: "priceRequired" };
  if (!/^\d+(\.\d{1,2})?$/.test(rawPrice)) return { ok: false, code: "priceInvalid" };
  const hasCategory = Boolean(categoryId) || Boolean(String(newCategory || "").trim());
  if (!hasCategory) return { ok: false, code: "categoryRequired" };
  return { ok: true, name: cleanName, price: Number(rawPrice) };
};

/**
 * Downloadable 3-column CSV example. Headers must stay the backend's
 * required names (category_name, dish_name, price); example rows are
 * clearly marked and land as drafts if imported unchanged, so they can
 * never publish as-is.
 */
export const buildCsvExample = () =>
  [
    "category_name,dish_name,price",
    "Plats,Exemple - Tajine poulet,45",
    "Plats,Exemple - Couscous legumes,40",
    "Boissons,Exemple - Jus d'orange,15",
    "",
  ].join("\n");

/**
 * Bulk photo attach (Menu Pro review, 28 Dec 2026). Rows from every door
 * land without photos; the owner picks many photos in one pass and each
 * file is matched to an item by name: a file called "Tajine poulet.jpg"
 * attaches to the item "Tajine poulet". Matching is forgiving about
 * case, accents and punctuation ("jus-d-orange.png" = "Jus d'orange")
 * and a trailing copy suffix ("tajine (1).jpg"), but never guesses:
 * a file matching no item, two items with the same name, or a second
 * file for an item already matched in the same pass is reported back
 * unmatched with a reason, so the owner attaches it by hand on the row.
 * Demo/example rows never receive photos here.
 */
export const photoKey = (value) =>
  String(value || "")
    .replace(/\.[a-z0-9]{2,5}$/i, "")
    .replace(/\s*\(\d+\)\s*$/, "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim()
    .replace(/\s+/g, " ");

export const dishesMissingPhoto = (dishes = []) =>
  (dishes || []).filter((d) => d?.is_demo !== true && !String(d?.image_url || "").trim());

export const planBulkPhotos = (dishes = [], fileNames = []) => {
  const byKey = new Map();
  for (const dish of dishes || []) {
    if (dish?.is_demo === true) continue;
    const key = photoKey(dish?.name);
    if (!key) continue;
    if (!byKey.has(key)) byKey.set(key, []);
    byKey.get(key).push(dish);
  }
  const assignments = [];
  const unmatched = [];
  const claimed = new Set();
  (fileNames || []).forEach((fileName, fileIndex) => {
    const matches = byKey.get(photoKey(fileName)) || [];
    if (!matches.length) {
      unmatched.push({ fileIndex, fileName, reason: "noMatch", candidateDishIds: [] });
    } else if (matches.length > 1) {
      unmatched.push({ fileIndex, fileName, reason: "ambiguous", candidateDishIds: matches.map((d) => d.id) });
    } else if (claimed.has(matches[0].id)) {
      unmatched.push({ fileIndex, fileName, reason: "duplicate", candidateDishIds: [matches[0].id] });
    } else {
      claimed.add(matches[0].id);
      assignments.push({ dishId: matches[0].id, dishName: matches[0].name, fileIndex, fileName });
    }
  });
  return { assignments, unmatched };
};

/**
 * Tap-to-assign candidates for one unmatched bulk file (A8, 31 Dec).
 * Ambiguous same-name files offer exactly the same-name items (the owner
 * picks the right row; never guessed). Every other unmatched file offers
 * the items still missing a photo. Demo rows never appear. A candidate
 * that already has a photo is a replace — the page confirms it by name
 * before uploading.
 */
export const photoAssignCandidates = (dishes = [], entry = null) => {
  const ids = entry?.candidateDishIds || [];
  if (entry?.reason === "ambiguous" && ids.length) {
    return (dishes || []).filter((d) => d?.is_demo !== true && ids.includes(d.id));
  }
  return dishesMissingPhoto(dishes);
};


/**
 * Batch ZIP door (29 Dec 2026). The app hands the owner a ZIP form
 * (README + menu.csv + photos/) to fill by hand or give to an AI; the
 * upload lands as drafts in this same review. Backend answers with
 * structured error_details; this maps one to a stable code + params
 * for owner-word rendering. Unknown codes stay visible, never dropped.
 */
export const ZIP_ERROR_CODES = [
  "invalidPrice", "duplicate", "missingNameOrCategory", "rowCap",
  "exampleSkipped", "photoMissing", "photoInvalid", "photoTooLarge",
  "fileIgnored", "availableUnreadable", "translationsTrimmed",
];

export const mapZipErrorDetail = (detail) => {
  if (!detail || typeof detail !== "object") {
    return { code: "unknown", raw: String(detail || "") };
  }
  if (ZIP_ERROR_CODES.includes(detail.code)) return { ...detail };
  return { code: "unknown", raw: detail.code || JSON.stringify(detail) };
};

/**
 * One-item door payload: FR/AR/EN names + descriptions, primary =
 * French else Arabic else English, every filled language kept in
 * name_i18n / description_i18n. Blank languages are omitted, never
 * guessed. Price/category validation stays validateManual's job.
 */
export const buildManualPayload = (manual = {}) => {
  const pick = (prefix) => {
    const out = {};
    for (const loc of ["fr", "ar", "en"]) {
      const value = String(manual[`${prefix}_${loc}`] ?? "").trim();
      if (value) out[loc] = value;
    }
    return out;
  };
  const nameI18n = pick("name");
  const descI18n = pick("description");
  const primary = (map) => map.fr || map.ar || map.en || "";
  return {
    name: primary(nameI18n),
    name_i18n: nameI18n,
    description: primary(descI18n),
    description_i18n: descI18n,
  };
};

/** Daily edit: find one item in seconds among many, in any language. */
export const filterReviewDishes = (dishes = [], query = "") => {
  const key = photoKey(query);
  if (!key) return dishes || [];
  return (dishes || []).filter((dish) => {
    const haystacks = [
      dish?.name,
      ...Object.values(dish?.name_i18n || {}),
    ].map(photoKey);
    return haystacks.some((h) => h.includes(key));
  });
};

/**
 * Card-layout ("grandes photos") suggestion (A8 item 1, 31 Dec). After a
 * bulk attach added at least one real photo, offer the big-photo card
 * layout with a preview of the owner's own dishes — never auto-switch.
 * No suggestion when nothing attached, when the layout already is card,
 * or when no real (non-demo) dish has a photo to preview.
 */
export const cardPreviewDishes = (dishes = [], limit = 2) =>
  (dishes || [])
    .filter((d) => d?.is_demo !== true && String(d?.image_url || "").trim())
    .slice(0, limit);

export const shouldSuggestCardLayout = ({ attached = 0, layout = "", dishes = [] } = {}) =>
  Number(attached) > 0 && layout !== "card" && cardPreviewDishes(dishes).length > 0;


/**
 * Fitting-lite (next147-B, 1 Jan 2027): three skippable questions —
 * what do you sell / where do orders arrive / how do clients pay today —
 * preselect a starter pack and name the doors that fit. Pure derivation,
 * no I/O, never a wall: blank or unknown answers preselect nothing and
 * the full gallery stays one tap away. "How" never invents a wallet
 * door (wallet stays OFF until licence + owner go); cash / transfer /
 * card-on-delivery all ride the WhatsApp/QR doors that exist today.
 * Store first: a Tangier shop gets the convenience-store pack shape.
 */
const FITTING_PACKS = {
  store: { packKey: "convenience_store", businessType: "grocery" },
  cafe: { packKey: "cafe", businessType: "cafe" },
  restaurant: { packKey: "moroccan", businessType: "restaurant" },
  bakery: { packKey: "bakery_traditional", businessType: "bakery" },
  pharmacy: { packKey: "parapharmacie", businessType: "pharmacy" },
};

export const fittingLite = ({ what, where, how } = {}) => {
  const pack = FITTING_PACKS[what] || null;
  const doors = ["qr"];
  if (where === "whatsapp" || where === "delivery") doors.push("whatsapp");
  if (where === "delivery") doors.push("delivery");
  if (where === "in_store") doors.push("caisse");
  // how: cash / transfer / card — recorded by the caller if wanted,
  // but no door changes today and no wallet door is ever suggested.
  void how;
  return {
    packKey: pack ? pack.packKey : null,
    businessType: pack ? pack.businessType : null,
    doors,
    skippable: true,
  };
};

export default {
  isReadyDish, groupReview, reviewCounts, mapCsvError, validateManual,
  buildCsvExample, photoKey, dishesMissingPhoto, planBulkPhotos, photoAssignCandidates,
  mapZipErrorDetail, buildManualPayload, filterReviewDishes,
  cardPreviewDishes, shouldSuggestCardLayout, fittingLite,
};
