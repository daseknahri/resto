/**
 * Amin 7-step setup checklist (fitting slice 28 Dec, publish-step truth
 * 29 Dec 2026): pure derivation
 * behind OwnerDashboardReadiness. Matrix over each step's honest signal —
 * theme colour defaults must never count as design, a bare/invalid WhatsApp
 * number must never count as connected, and coreComplete is the anti-nag
 * gate for established tenants.
 */
import { describe, it, expect } from "vitest";
import {
  buildSetupChecklist,
  isSetupSettled,
  nextSetupStep,
  SETUP_STEP_KEYS,
} from "../setupChecklist";

const fullProfile = (over = {}) => ({
  logo_url: "https://cdn.example/logo.png",
  hero_url: "https://cdn.example/hero.jpg",
  tagline: "Wood-fired since 1998",
  description: "Family restaurant in the medina.",
  whatsapp: "0612345678",
  is_menu_published: true,
  ...over,
});

const step = (checklist, key) => checklist.steps.find((s) => s.key === key);

describe("buildSetupChecklist — shape", () => {
  it("always returns the seven amin steps in order, each deep-linked", () => {
    const c = buildSetupChecklist();
    expect(c.steps.map((s) => s.key)).toEqual(SETUP_STEP_KEYS);
    expect(c.total).toBe(7);
    expect(c.steps.every((s) => s.to.startsWith("/owner/"))).toBe(true);
    expect(step(c, "product").to).toBe("/owner/menu-builder?tab=dishes");
    expect(step(c, "logo").to).toBe("/owner/profile?tab=theme");
    expect(step(c, "design").to).toBe("/owner/profile?tab=theme");
    expect(step(c, "about").to).toBe("/owner/profile");
    expect(step(c, "whatsapp").to).toBe("/owner/profile");
    expect(step(c, "publish").to).toBe("/owner/profile?tab=publish");
    expect(step(c, "publish").ready).toBe(false);
  });

  it("P1 product step lands on the MenuPro import doors (one mapping)", () => {
    const c = buildSetupChecklist({ isMenuOnly: true });
    expect(step(c, "product").to).toBe("/owner/menu-pro/import");
  });

  it("empty input: nothing ready, 7 left, 0%, not settled", () => {
    const c = buildSetupChecklist();
    expect(c.doneCount).toBe(0);
    expect(c.stepsLeft).toBe(7);
    expect(c.score).toBe(0);
    expect(c.complete).toBe(false);
    expect(c.coreComplete).toBe(false);
    expect(isSetupSettled(c)).toBe(false);
  });

  it("tolerates null/garbage profile and counts", () => {
    const c = buildSetupChecklist({
      profile: null,
      visibleDishes: "x",
      ordersStarted30d: null,
      hasOrder: "yes",
    });
    expect(c.doneCount).toBe(0);
    expect(step(c, "firstOrder").ready).toBe(false);
  });
});

describe("buildSetupChecklist — step signals", () => {
  it("product needs a visible dish; categories alone never tick it", () => {
    expect(step(buildSetupChecklist({ visibleCategories: 3 }), "product").ready).toBe(false);
    expect(step(buildSetupChecklist({ visibleDishes: 1 }), "product").ready).toBe(true);
  });

  it("logo and design are separate: hero does not tick logo and vice versa", () => {
    const logoOnly = buildSetupChecklist({ profile: fullProfile({ hero_url: "" }) });
    expect(step(logoOnly, "logo").ready).toBe(true);
    expect(step(logoOnly, "design").ready).toBe(false);
    const heroOnly = buildSetupChecklist({ profile: fullProfile({ logo_url: "  " }) });
    expect(step(heroOnly, "logo").ready).toBe(false);
    expect(step(heroOnly, "design").ready).toBe(true);
  });

  it("theme colour defaults are not a design check", () => {
    const c = buildSetupChecklist({
      profile: { primary_color: "#123456", secondary_color: "#abcdef" },
    });
    expect(step(c, "design").ready).toBe(false);
    expect(step(c, "logo").ready).toBe(false);
  });

  it("about needs tagline AND description (either alone is not enough)", () => {
    expect(step(buildSetupChecklist({ profile: { tagline: "Hi" } }), "about").ready).toBe(false);
    expect(step(buildSetupChecklist({ profile: { description: "Hi" } }), "about").ready).toBe(false);
    expect(
      step(buildSetupChecklist({ profile: { tagline: " Hi ", description: " There " } }), "about").ready
    ).toBe(true);
  });

  it("whatsapp must resolve via toWaPhone (national format ok, bare digits refused)", () => {
    expect(step(buildSetupChecklist({ profile: { whatsapp: "0612345678" } }), "whatsapp").ready).toBe(true);
    expect(step(buildSetupChecklist({ profile: { whatsapp: "+212612345678" } }), "whatsapp").ready).toBe(true);
    expect(step(buildSetupChecklist({ profile: { whatsapp: "612345678" } }), "whatsapp").ready).toBe(false);
    expect(step(buildSetupChecklist({ profile: { whatsapp: "061234" } }), "whatsapp").ready).toBe(false);
    expect(step(buildSetupChecklist({ profile: { whatsapp: "" } }), "whatsapp").ready).toBe(false);
    // Phone field alone does not tick the WhatsApp step.
    expect(step(buildSetupChecklist({ profile: { phone: "0612345678" } }), "whatsapp").ready).toBe(false);
  });
});

describe("buildSetupChecklist — first order by product", () => {
  it("P1 menu-only: orders started ever ticks it, deep-links to launch", () => {
    const none = buildSetupChecklist({ isMenuOnly: true, ordersStarted30d: 0, hasOrder: true });
    expect(step(none, "firstOrder").ready).toBe(false);
    expect(step(none, "firstOrder").to).toBe("/owner/launch");
    const some = buildSetupChecklist({ isMenuOnly: true, ordersStarted30d: 2 });
    expect(step(some, "firstOrder").ready).toBe(true);
    // Ever, not 30d: an old handoff outside the window still ticks, and
    // the tick never moves backwards when the window empties.
    const ever = buildSetupChecklist({
      isMenuOnly: true,
      ordersStarted30d: 0,
      ordersStartedEver: 1,
    });
    expect(step(ever, "firstOrder").ready).toBe(true);
  });

  it("P2/P3: an in-system order ticks it, deep-links to orders", () => {
    const none = buildSetupChecklist({ isMenuOnly: false, ordersStarted30d: 9, hasOrder: false });
    expect(step(none, "firstOrder").ready).toBe(false);
    expect(step(none, "firstOrder").to).toBe("/owner/orders");
    const some = buildSetupChecklist({ isMenuOnly: false, hasOrder: true });
    expect(step(some, "firstOrder").ready).toBe(true);
  });
});

describe("buildSetupChecklist — complete vs coreComplete", () => {
  it("all seven ready (incl. published) → complete, settled, 100%", () => {
    const c = buildSetupChecklist({
      profile: fullProfile(),
      visibleDishes: 4,
      visibleCategories: 2,
      hasOrder: true,
    });
    expect(c.complete).toBe(true);
    expect(c.coreComplete).toBe(true);
    expect(c.stepsLeft).toBe(0);
    expect(c.score).toBe(100);
    expect(isSetupSettled(c)).toBe(true);
  });

  it("core done but polish missing → settled (no nag), not complete", () => {
    const c = buildSetupChecklist({
      profile: fullProfile({ logo_url: "", hero_url: "", tagline: "", description: "" }),
      visibleDishes: 1,
      isMenuOnly: true,
      ordersStarted30d: 1,
    });
    expect(c.complete).toBe(false);
    expect(c.coreComplete).toBe(true);
    // logo/design/about open; publish ticked (profile published).
    expect(c.stepsLeft).toBe(3);
    expect(isSetupSettled(c)).toBe(true);
  });

  it("everything but publish done is NOT 100% / 0 left (publish truth)", () => {
    const c = buildSetupChecklist({
      profile: fullProfile({ is_menu_published: false }),
      visibleDishes: 4,
      hasOrder: true,
    });
    expect(step(c, "publish").ready).toBe(false);
    expect(c.complete).toBe(false);
    expect(c.stepsLeft).toBe(1);
    expect(c.score).toBe(86);
    expect(nextSetupStep(c).key).toBe("publish");
    expect(isSetupSettled(c)).toBe(false);
  });

  it("unpublished menu blocks coreComplete even with product/whatsapp/order", () => {
    const c = buildSetupChecklist({
      profile: fullProfile({ is_menu_published: false }),
      visibleDishes: 1,
      hasOrder: true,
    });
    expect(c.published).toBe(false);
    expect(c.coreComplete).toBe(false);
    expect(isSetupSettled(c)).toBe(false);
  });

  it.each([
    ["product", { visibleDishes: 0 }],
    ["whatsapp", { profile: fullProfile({ whatsapp: "" }), visibleDishes: 1 }],
    ["firstOrder", { visibleDishes: 1, hasOrder: false }],
  ])("missing core step %s blocks coreComplete", (_key, over) => {
    const c = buildSetupChecklist({
      profile: fullProfile(),
      visibleDishes: 1,
      hasOrder: true,
      ...over,
    });
    expect(c.coreComplete).toBe(false);
  });
});

describe("nextSetupStep — deterministic assistant next step", () => {
  it.each([
    ["product", {}],
    ["logo", { visibleDishes: 1 }],
    ["design", { visibleDishes: 1, profile: { logo_url: "l.png" } }],
    ["about", { visibleDishes: 1, profile: { logo_url: "l.png", hero_url: "h.jpg" } }],
    [
      "whatsapp",
      {
        visibleDishes: 1,
        profile: { logo_url: "l.png", hero_url: "h.jpg", tagline: "T", description: "D" },
      },
    ],
    [
      "publish",
      {
        visibleDishes: 1,
        hasOrder: false,
        profile: {
          logo_url: "l.png",
          hero_url: "h.jpg",
          tagline: "T",
          description: "D",
          whatsapp: "0612345678",
          is_menu_published: false,
        },
      },
    ],
    [
      "firstOrder",
      {
        visibleDishes: 1,
        hasOrder: false,
        profile: {
          logo_url: "l.png",
          hero_url: "h.jpg",
          tagline: "T",
          description: "D",
          whatsapp: "0612345678",
          is_menu_published: true,
        },
      },
    ],
  ])("first incomplete step %s is the next step, deep-linked", (key, input) => {
    const next = nextSetupStep(buildSetupChecklist(input));
    expect(next.key).toBe(key);
    expect(next.ready).toBe(false);
    expect(next.to.startsWith("/owner/")).toBe(true);
  });

  it("all seven done → null", () => {
    const c = buildSetupChecklist({
      profile: fullProfile(),
      visibleDishes: 1,
      hasOrder: true,
    });
    expect(c.complete).toBe(true);
    expect(nextSetupStep(c)).toBeNull();
  });

  it("coreComplete with polish steps open → null (no nag)", () => {
    const c = buildSetupChecklist({
      profile: fullProfile({ logo_url: "", hero_url: "", tagline: "", description: "" }),
      visibleDishes: 1,
      isMenuOnly: true,
      ordersStarted30d: 1,
    });
    expect(c.coreComplete).toBe(true);
    expect(c.stepsLeft).toBe(3);
    expect(nextSetupStep(c)).toBeNull();
  });

  it("demo-only menu (caller excludes demo rows) → product is next", () => {
    // visibleDishes counts non-demo rows only; a seeded demo menu passes 0.
    expect(nextSetupStep(buildSetupChecklist({ visibleDishes: 0 })).key).toBe("product");
  });

  it("first-order signal passes through: P1 ever vs P2/P3 existence", () => {
    const done = {
      visibleDishes: 1,
      profile: fullProfile(),
    };
    const p1 = nextSetupStep(
      buildSetupChecklist({ ...done, isMenuOnly: true, ordersStarted30d: 0, hasOrder: true })
    );
    expect(p1.key).toBe("firstOrder");
    expect(p1.to).toBe("/owner/launch");
    const p2 = nextSetupStep(
      buildSetupChecklist({ ...done, isMenuOnly: false, ordersStarted30d: 9, hasOrder: false })
    );
    expect(p2.key).toBe("firstOrder");
    expect(p2.to).toBe("/owner/orders");
  });

  it("tolerates null/garbage checklist state", () => {
    expect(nextSetupStep(null)).toBeNull();
    expect(nextSetupStep(undefined)).toBeNull();
    expect(nextSetupStep({})).toBeNull();
    expect(nextSetupStep({ steps: "nope" })).toBeNull();
    expect(nextSetupStep({ steps: [] })).toBeNull();
  });
});
