// Uiux23a (23 Dec 2026) — proven UI gaps from 390/1440 renders, track A.
// Source contracts in the p0Guards style: each assertion names the render
// measurement that failed before the fix.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

describe("uiux23a service icons render as icons, not raw names", () => {
  it("Home uses AppIcon for svc.icon (was literal 'food/bag/taxi' text)", () => {
    const home = read("pages/Home.vue");
    expect(home).toContain('<AppIcon :name="svc.icon"');
    expect(home).not.toContain(">{{ svc.icon }}</div>");
  });
  it("Marketplace more-services sheet uses AppIcon for svc.icon", () => {
    const mkt = read("pages/Marketplace.vue");
    expect(mkt).toContain('<AppIcon :name="svc.icon"');
    expect(mkt).not.toContain(">{{ svc.icon }}</span>");
  });
});

describe("uiux23a pricing card badge/pill overlap + truncated plan name", () => {
  it("recommended badge is in flow, plan name not truncated", () => {
    const home = read("pages/Home.vue");
    // Was: absolute end-5 top-5 badge overlapping the Disponible pill, and
    // "Commandes en lig..." truncated at 390px.
    expect(home).not.toMatch(/absolute end-5 top-5[^"]*planRecommended|planRecommended[\s\S]{0,80}absolute end-5/);
    expect(home).not.toContain('class="mt-2 truncate text-xl font-bold');
  });
});

describe("uiux23a onboarding header fits 390px", () => {
  it("step/draft/save row can wrap instead of clipping save-and-exit", () => {
    const wiz = read("onboarding/Wizard.vue");
    // Was: shrink-0 row measured 542px wide in a 390px viewport; the
    // save-and-exit button was cut off at the right edge.
    expect(wiz).not.toContain('class="flex shrink-0 flex-wrap items-center gap-1.5"');
    expect(wiz).toContain("min-w-0");
  });
});

describe("uiux23a 44px tap targets (measured renders)", () => {
  const css = read("styles/tailwind.css");
  it("ui-touch-target enforces width as well as height (theme/profile 32px wide)", () => {
    const block = css.match(/\.ui-touch-target \{([^}]*)\}/)?.[1] || "";
    expect(block).toContain("min-height: 2.75rem");
    expect(block).toContain("min-width: 2.75rem");
  });
  it("pill nav / buttons / segmented tabs are 44px on desktop too (were 32-42)", () => {
    // The 2.75rem rule must not live only inside the max-width:640px block.
    const mobileBlock = css.indexOf("@media (max-width: 640px)");
    const pillRule = css.search(/\.ui-pill-nav \{[^}]*min-height: 2\.75rem/);
    expect(pillRule).toBeGreaterThan(-1);
    expect(pillRule).toBeLessThan(mobileBlock);
    expect(css).toMatch(/\.ui-segmented-button \{[^}]*min-height: 2\.75rem/);
  });
  it("footer/top links are 44px tall (were 20px at 390)", () => {
    expect(css).toMatch(/\.ui-top-link \{[^}]*min-height: 2\.75rem/);
  });
  it("owner dock + settings trigger are 44px (were 37px / 31px)", () => {
    const owner = read("layouts/OwnerLayout.vue");
    expect(owner).not.toContain("min-height: 2.12rem");
    expect(owner).not.toContain("min-height: 1.95rem");
    expect(owner).not.toContain("min-width: 1.95rem");
  });
  it("reservation quick-time chips are 44px (were 34px)", () => {
    const res = read("pages/ReservationPage.vue");
    expect(res).toContain("min-h-[2.75rem]");
  });
});

describe("uiux23a signup error association", () => {
  it("LeadCapture inputs expose aria-invalid + describedby error/hint ids", () => {
    const lead = read("pages/LeadCapture.vue");
    expect(lead).toContain("aria-invalid");
    expect(lead).toContain("aria-describedby");
    expect(lead).toContain('id="signup-restaurant-error"');
  });
});
