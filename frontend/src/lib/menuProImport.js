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

export default { isReadyDish, groupReview, reviewCounts, mapCsvError, validateManual, buildCsvExample };
