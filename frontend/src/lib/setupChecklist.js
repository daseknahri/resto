/**
 * Amin-style 7-step setup checklist (fitting slice 28 Dec, publish-step
 * truth hardening 29 Dec 2026).
 *
 * Pure derivation — no fetching, no store access — so the readiness card
 * (OwnerDashboardReadiness.vue) and unit tests share one definition of
 * "set up". Every step is auto-checked from data the owner surface already
 * loads and deep-links to the exact place that fixes it:
 *
 *   product    — at least one customer-visible item (demo rows excluded by
 *                the caller; a seeded demo menu is not the owner's product)
 *   logo       — profile.logo_url set
 *   design     — profile.hero_url set (the cover/design proxy; theme colour
 *                defaults are NOT an honest design check, so they never count)
 *   about      — tagline AND description both written
 *   whatsapp   — profile.whatsapp resolves to a real wa.me number
 *                (lib/phone toWaPhone — "normalize, never guess")
 *   publish    — profile.is_menu_published is true. Publish is a real
 *                derived step (29 Dec): without it the checklist could
 *                read 100% / 0 left on a menu customers cannot see.
 *   firstOrder — P1 menu-only: a WhatsApp order was EVER started
 *                (analytics order_handoff_click, all-time count; the
 *                30-day window stays in analytics and must never untick
 *                an established tenant); P2/P3: at least one in-system
 *                order exists.
 *
 * `coreComplete` is the anti-nag gate: once the menu is published and the
 * product / WhatsApp / first-order core is done, an established tenant is
 * not chased for polish steps (logo/design/about) forever. `complete`
 * means all seven.
 */
import { toWaPhone } from "./phone";

export const SETUP_STEP_KEYS = [
  "product",
  "logo",
  "design",
  "about",
  "whatsapp",
  "publish",
  "firstOrder",
];

const hasText = (value) => String(value || "").trim().length > 0;
const positive = (value) => Number(value) > 0;

/**
 * @param {object} input
 * @param {object} [input.profile] tenant profile (logo_url, hero_url,
 *   tagline, description, whatsapp, is_menu_published)
 * @param {number} [input.visibleDishes] customer-visible, non-demo dishes
 * @param {number} [input.visibleCategories] customer-visible categories
 *   (context for the product step; visibility already implies a category)
 * @param {boolean} [input.isMenuOnly] P1 menu-only product mode
 * @param {number} [input.ordersStarted30d] P1 WhatsApp orders started (30d,
 *   legacy fallback signal only — see ordersStartedEver)
 * @param {number} [input.ordersStartedEver] P1 WhatsApp orders started,
 *   all time (monotonic: once ticked, firstOrder never unticks)
 * @param {boolean} [input.hasOrder] P2/P3: any in-system order exists
 * @returns {{steps: Array<{key: string, ready: boolean, to: string}>,
 *   stepsLeft: number, doneCount: number, total: number, score: number,
 *   complete: boolean, published: boolean, coreComplete: boolean}}
 */
export function buildSetupChecklist({
  profile = {},
  visibleDishes = 0,
  visibleCategories = 0,
  isMenuOnly = false,
  ordersStarted30d = 0,
  ordersStartedEver = 0,
  hasOrder = false,
} = {}) {
  const p = profile && typeof profile === "object" ? profile : {};
  const published = p.is_menu_published === true;

  const steps = [
    {
      key: "product",
      // A visible dish already sits in a visible category, so the dish
      // count is the honest product signal; visibleCategories is accepted
      // for context/future steps and never substitutes for a real item.
      ready: positive(visibleDishes),
      // P1 product step lands on the MenuPro import doors (the guided
      // path the hub promises), not the full builder — one mapping
      // everywhere, no hub-vs-checklist disagreement. P2/P3 keep the
      // builder dishes tab.
      to: isMenuOnly ? "/owner/menu-pro/import" : "/owner/menu-builder?tab=dishes",
    },
    {
      key: "logo",
      ready: hasText(p.logo_url),
      to: "/owner/profile?tab=theme",
    },
    {
      key: "design",
      ready: hasText(p.hero_url),
      to: "/owner/profile?tab=theme",
    },
    {
      key: "about",
      ready: hasText(p.tagline) && hasText(p.description),
      to: "/owner/profile",
    },
    {
      key: "whatsapp",
      ready: Boolean(toWaPhone(p.whatsapp || "")),
      to: "/owner/profile",
    },
    {
      key: "publish",
      // Unknown/missing published state counts as unpublished — the
      // honest default (same rule as the QR card guard).
      ready: published,
      to: "/owner/profile?tab=publish",
    },
    {
      key: "firstOrder",
      // Ever, not 30d: max() keeps the legacy 30d signal as a fallback
      // for an older backend without the all-time count, and the tick
      // can only move forward.
      ready: isMenuOnly
        ? positive(ordersStartedEver) || positive(ordersStarted30d)
        : hasOrder === true,
      // owner-launch is reachable for menu-only tenants (not in the
      // router's MENU_ONLY_BLOCKED_ROUTES); P2/P3 land on their orders.
      to: isMenuOnly ? "/owner/launch" : "/owner/orders",
    },
  ];

  const doneCount = steps.filter((step) => step.ready).length;
  const total = steps.length;
  const stepsLeft = total - doneCount;
  const readyByKey = Object.fromEntries(steps.map((step) => [step.key, step.ready]));

  return {
    steps,
    stepsLeft,
    doneCount,
    total,
    score: total ? Math.round((doneCount / total) * 100) : 0,
    complete: stepsLeft === 0,
    published,
    coreComplete: Boolean(
      published && readyByKey.product && readyByKey.whatsapp && readyByKey.firstOrder
    ),
    // Echoed for callers/tests that want the menu context beside the steps.
    visibleCategories: Number(visibleCategories) || 0,
  };
}

/**
 * Deterministic assistant next step (28 Dec 2026): the single next action
 * is the first incomplete step in amin order. Consumes checklist state
 * only — it never re-derives a step signal, stores nothing, and returns
 * null once all seven are done or coreComplete hides the nag (polish steps
 * left open on an established tenant are not a "next step").
 *
 * @param {ReturnType<typeof buildSetupChecklist>} checklist
 * @returns {{key: string, ready: boolean, to: string} | null}
 */
export function nextSetupStep(checklist) {
  if (!checklist || !Array.isArray(checklist.steps)) return null;
  if (checklist.complete || checklist.coreComplete) return null;
  return checklist.steps.find((step) => step && step.ready !== true) || null;
}

/** True when the checklist card should stop showing (published + done/core done). */
export function isSetupSettled(checklist) {
  // Published is required on both paths: all six steps done on an
  // unpublished menu still leaves the owner with a menu nobody can see.
  return Boolean(
    checklist && checklist.published && (checklist.complete || checklist.coreComplete)
  );
}

export default buildSetupChecklist;
