// Heavy24-C (23 Dec 2026) — fresh-eyes UI/UX: tap floor, input zoom,
// contrast, RTL leftovers, allergen legibility, dropzone focus, dvh.
// Source contracts in the Uiux23a style; render measurements in the
// track record (owner-home links 17px, order chips 31px, checkbox 13px,
// slate-500 rgb(100,116,139) = 3.75:1 on slate-900).
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const css = read("styles/tailwind.css");

describe("heavy24c coarse-pointer tap floor (293 raw small buttons)", () => {
  it("buttons, role=button and standalone links reach 44px on touch", () => {
    const block = css.match(/@media \(pointer: coarse\) \{([\s\S]*?)\n\}/)?.[1] || "";
    expect(block).toContain("min-height: 2.75rem");
    expect(block).toMatch(/button:not\(\.ui-tap-expand\)/);
    expect(block).toContain('[role="button"]');
    // ui-tap-expand keeps its compact visual box (pseudo-element is 44px).
    expect(block).not.toMatch(/\.ui-tap-expand\s*[,{]/);
  });
  it("checkbox/radio label rows are 44px and the box itself is 20px", () => {
    const block = css.match(/@media \(pointer: coarse\) \{([\s\S]*?)\n\}/)?.[1] || "";
    expect(block).toMatch(/label:has\(> input\[type="checkbox"\]\)/);
    expect(block).toMatch(/input\[type="checkbox"\][\s\S]{0,200}width: 1\.25rem/);
  });
  it("form fields are 16px on touch so iOS does not zoom (179 text-sm inputs)", () => {
    const block = css.match(/@media \(pointer: coarse\) \{([\s\S]*?)\n\}/)?.[1] || "";
    expect(block).toMatch(/input:not\(\[type="checkbox"\]\)[\s\S]{0,300}font-size: 1rem/);
    expect(block).toContain("select");
    expect(block).toContain("textarea");
  });
});

describe("heavy24c dark-theme muted-text contrast (WCAG AA 4.5:1)", () => {
  it("slate-500/600 text is lifted on dark surfaces only", () => {
    // Was #64748b (3.75:1 on slate-900, 4.24:1 on slate-950) and
    // #475569 (2.36:1) across 926 + 150 uses of small muted text.
    expect(css).toMatch(/:not\(\[data-menu-theme="light"\]\)[^{]*\.text-slate-500 \{[^}]*color: #93a5bb/);
    expect(css).toMatch(/:not\(\[data-menu-theme="light"\]\)[^{]*\.text-slate-600 \{[^}]*color: #8494ab/);
    expect(css).toContain(':not([data-owner-theme="light"])');
    expect(css).toContain(':not([data-menu-theme="warm"])');
  });
  it("allergen line is legible (was 9px amber-500/55 = 3.38:1)", () => {
    const dish = read("components/DishCard.vue");
    expect(dish).not.toContain("text-[9px] text-amber-500/55");
    expect(dish).toContain("text-[11px] font-medium text-amber-400");
  });
});

describe("heavy24c RTL physical leftovers", () => {
  it("OwnerBilling table aligns logically", () => {
    const billing = read("pages/OwnerBilling.vue");
    expect(billing).not.toMatch(/class="[^"]*\btext-(left|right)\b/);
    expect(billing).toContain("text-start");
    expect(billing).toContain("text-end");
  });
  it("StepDishes uses logical padding/margin", () => {
    const step = read("onboarding/StepDishes.vue");
    expect(step).not.toMatch(/class="[^"]*\bpl-1\b/);
    expect(step).not.toContain("file:mr-3");
    expect(step).toContain("ps-1");
    expect(step).toContain("file:me-3");
  });
});

describe("heavy24c keyboard-visible file dropzones", () => {
  it("photo-import and menu-builder dropzones ring on focus-within", () => {
    for (const rel of ["components/MenuPhotoImportDialog.vue", "pages/OwnerMenuBuilder.vue"]) {
      expect(read(rel)).toContain("focus-within:ring-2");
    }
    // The builder dropzone div was tabindex=-1 with dead key handlers:
    // keyboard users tab to the sr-only input, which must show focus.
    expect(read("pages/OwnerMenuBuilder.vue")).not.toContain('tabindex="-1"\n                  class="flex items-center justify-center rounded-xl border-2 border-dashed');
  });
});

describe("heavy24c mobile viewport height + readiness links", () => {
  it("shells use dvh, not vh (browser chrome jump)", () => {
    for (const rel of ["App.vue", "layouts/AdminLayout.vue", "layouts/PlainLayout.vue",
      "pages/CustomerAccount.vue", "pages/Marketplace.vue", "pages/MarketplaceMenuPage.vue",
      "pages/RecipientTrackPage.vue", "pages/RidePage.vue", "pages/SendPackagePage.vue",
      "components/ErrorBoundary.vue"]) {
      const src = read(rel);
      expect(src, rel).not.toContain("min-h-screen");
      expect(src, rel).toContain("min-h-dvh");
    }
  });
  it("readiness checklist action links are 44px on every pointer (were 17px)", () => {
    const readiness = read("components/OwnerDashboardReadiness.vue");
    expect(readiness).toMatch(/RouterLink[\s\S]{0,400}min-h-\[44px\][^"]*items-center/);
  });
});
