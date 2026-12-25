// Heavy40-A UI (25 Dec 2026) — heavy39-A residuals:
// 1. Teleported modals (StepCategories/StepSuperCategories editor +
//    quick-add, StepTheme TemplatePickerModal) render outside the
//    saving fieldset, so a programmatic Wizard save-and-exit while a
//    modal is open left modal fields editable mid-save (editor edits
//    the live row; rememberSaved snapshots them as saved).
// 2. StepTheme fields stayed editable while a logo/hero upload was
//    in flight (save button disabled, but colours/presets/template
//    picker/clear/drop could race the upload + snapshot).
// 3. ReservationPage menu-only WhatsApp anchor is never
//    fieldset-disabled, so after success it could re-open WhatsApp
//    with the locked values.
// 4. OwnerLoyalty onActivated revalidate applyConfig() overwrote
//    unsaved edits on revisit.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k) => k,
    formatPrice: (v) => `$${Number(v).toFixed(2)}`,
    formatCurrency: (n, c) => `${c || "MAD"} ${n}`,
    currentLocale: { value: "en" },
  }),
}));
vi.mock("../../components/TemplateGallery.vue", () => ({
  default: { template: '<button type="button" class="gallery-apply">apply</button>' },
}));

import TemplatePickerModal from "../../components/TemplatePickerModal.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const count = (s, re) => (s.match(re) || []).length;

describe("heavy40a teleported onboarding modals locked while saving", () => {
  it.each([
    "onboarding/StepCategories.vue",
    "onboarding/StepSuperCategories.vue",
  ])("%s editor + quick-add modals have their own saving fieldset + guards", (rel) => {
    const s = read(rel);
    // body fieldset (heavy39) + one per teleported modal
    expect(count(s, /<fieldset[^>]*:disabled="saving"/g)).toBeGreaterThanOrEqual(3);
    for (const fn of ["openEditor", "closeEditor", "openQuickModal", "closeQuickModal", "quickAdd"]) {
      expect(s).toMatch(new RegExp(`const ${fn} = (?:async )?\\([^)]*\\) => \\{\\s*if \\(saving\\.value\\) return;`));
    }
  });

  it("TemplatePickerModal disabled prop locks gallery + close paths (mounted)", async () => {
    const w = mount(TemplatePickerModal, {
      props: { open: true, disabled: true },
      global: { stubs: { AppIcon: { template: "<i />" } } },
      attachTo: document.body,
    });
    const apply = document.body.querySelector(".gallery-apply");
    expect(apply).toBeTruthy();
    expect(apply.matches(":disabled")).toBe(true);
    const closeBtn = document.body.querySelector('button[aria-label="common.close"]');
    expect(closeBtn.matches(":disabled")).toBe(true);
    await w.setProps({ disabled: false });
    expect(document.body.querySelector(".gallery-apply").matches(":disabled")).toBe(false);
    w.unmount();
  });

  it("TemplatePickerModal source: disabled prop, fieldset, guarded close", () => {
    const s = read("components/TemplatePickerModal.vue");
    expect(s).toMatch(/disabled: \{ type: Boolean, default: false \}/);
    // Heavy41 A: fieldset also locks while the gallery is applying.
    expect(s).toMatch(/<fieldset[^>]*:disabled="disabled \|\| galleryApplying"/);
    expect(s).toMatch(/if \(!props\.disabled && !galleryApplying\.value\) emit\("close"\);/);
    expect(s).not.toMatch(/@click\.self="\$emit\('close'\)"/);
  });
});

describe("heavy40a StepTheme upload-in-flight lock", () => {
  const s = read("onboarding/StepTheme.vue");
  it("body fieldset + template picker lock while saving or uploading", () => {
    expect(s).toMatch(/<fieldset[^>]*:disabled="saving \|\| uploadingLogo \|\| uploadingHero"/);
    expect(s).toMatch(/<TemplatePickerModal[^>]*:disabled="saving \|\| uploadingLogo \|\| uploadingHero"/);
  });
  it("programmatic save/upload/clear/preset/template paths guard busy state", () => {
    expect(s).toMatch(/if \(saving\.value \|\| uploadingLogo\.value \|\| uploadingHero\.value \|\| !profileLoaded\.value\) return;/);
    expect(count(s, /if \(!file \|\| saving\.value \|\| uploadingLogo\.value \|\| uploadingHero\.value\) return;/g)).toBe(2);
    expect(s).toMatch(/const clearLogo = async \(\) => \{\s*if \(saving\.value \|\| uploadingLogo\.value\) return;/);
    expect(s).toMatch(/const clearHero = async \(\) => \{\s*if \(saving\.value \|\| uploadingHero\.value\) return;/);
    expect(s).toMatch(/if \(isThemeDirty\.value \|\| saving\.value \|\| uploadingLogo\.value \|\| uploadingHero\.value\)/);
  });
});

describe("heavy40a ReservationPage WhatsApp anchor after success", () => {
  const s = read("pages/ReservationPage.vue");
  it("anchor href/aria/click locked while submitting or after success", () => {
    expect(s).toMatch(/:href="submitted \|\| lead\.submitting \? undefined : whatsappHref"/);
    expect(s).toMatch(/:aria-disabled="submitted \|\| lead\.submitting \? 'true' : undefined"/);
    expect(s).toMatch(/@click="onWhatsappReservationClick"/);
    expect(s).toMatch(/const onWhatsappReservationClick = \(event\) => \{\s*if \(submitted\.value \|\| lead\.submitting\) \{\s*event\.preventDefault\(\);\s*return;\s*\}/);
  });
});

describe("heavy40a OwnerLoyalty revalidate preserves unsaved edits", () => {
  const s = read("pages/OwnerLoyalty.vue");
  it("dirty baseline snapshot + fetchConfig skips applyConfig when dirty/saving", () => {
    // Heavy46-A pin flip: canonical numeric snapshot (_snapshot) replaces
    // the raw JSON snapshot (equivalent respelling no longer dirty-forever);
    // baseline/preserve semantics unchanged, proven mounted in Heavy46aUi.
    expect(s).toMatch(/const savedSnapshot = ref\(_snapshot\(\)\);/);
    expect(s).toMatch(/const isDirty = computed\(/);
    expect(s).toMatch(/const preserveEdits = \(\) => isDirty\.value \|\| saving\.value;/);
    expect(count(s, /if \(!preserveEdits\(\)\) applyConfig\(/g)).toBe(2);
    // cache still refreshed so a later clean revisit sees server values
    expect(s).toMatch(/writeCache\(LOYALTY_CACHE_KEY, res\.data\);/);
  });
  it("applyConfig re-baselines (load/save success makes form clean)", () => {
    expect(s).toMatch(/if \(data\.stats\) stats\.value = data\.stats;\s*savedSnapshot\.value = _snapshot\(\);/);
  });
});

describe("heavy40a mounted modal lock sanity", () => {
  beforeEach(() => { document.body.innerHTML = ""; });
  it("disabled modal does not emit close on overlay click", async () => {
    const w = mount(TemplatePickerModal, {
      props: { open: true, disabled: true },
      global: { stubs: { AppIcon: { template: "<i />" } } },
      attachTo: document.body,
    });
    const overlay = document.body.querySelector(".fixed");
    overlay.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    expect(w.emitted("close")).toBeFalsy();
    await w.setProps({ disabled: false });
    overlay.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    expect(w.emitted("close")).toBeTruthy();
    w.unmount();
  });
});
