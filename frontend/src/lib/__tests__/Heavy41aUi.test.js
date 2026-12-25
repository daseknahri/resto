// Heavy41-A UI (25 Dec 2026) — fresh busy-lock gaps:
// 1. TemplatePickerModal never listened to TemplateGallery's
//    update:applying (StepStart does), so the modal could close
//    mid-apply; reopening mounted a second gallery and a second
//    apply could run under the first, whose applied emit then
//    landed in the new session. Gallery filter chips + sample
//    toggle also stayed editable while applying, and applyTemplate
//    had no re-entry guard during the confirm await.
// 2. MenuPhotoImportDialog: pickFile swapped the photo mid-extract
//    (extract result for the old photo landed under the new
//    preview); review-stage name/price inputs + remove stayed
//    editable while confirming (payload snapshotted at confirm
//    start, edits silently lost); missing-price error was not
//    field-associated.
// 3. StepDishes bulk-price: action/scope/round stayed editable
//    during preview/apply — changing them mid-preview cleared the
//    preview, the old preview then landed, and Apply rebuilt the
//    payload from the NEW values (applied != previewed).
// 4. StepDishes dish editor (teleported) had no saving fieldset:
//    edits during saveDishNow were snapshot by rememberSaved as
//    saved though never sent. saveAndNext had no re-entry guard
//    and could persist the same dish concurrently with the editor.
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
  default: {
    emits: ["applied", "update:applying"],
    template:
      '<button type="button" class="gallery-apply" @click="$emit(\'update:applying\', true)">apply</button>' +
      '<button type="button" class="gallery-done" @click="$emit(\'update:applying\', false)">done</button>',
  },
}));

import TemplatePickerModal from "../../components/TemplatePickerModal.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const count = (s, re) => (s.match(re) || []).length;

describe("heavy41a template picker locks while gallery applying", () => {
  beforeEach(() => { document.body.innerHTML = ""; });

  it("mounted: applying locks fieldset + overlay close until done", async () => {
    const w = mount(TemplatePickerModal, {
      props: { open: true },
      global: { stubs: { AppIcon: { template: "<i />" } } },
      attachTo: document.body,
    });
    const overlay = document.body.querySelector(".fixed");
    document.body.querySelector(".gallery-apply").click();
    await w.vm.$nextTick();
    expect(document.body.querySelector(".gallery-apply").matches(":disabled")).toBe(true);
    expect(document.body.querySelector('button[aria-label="common.close"]').matches(":disabled")).toBe(true);
    overlay.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    expect(w.emitted("close")).toBeFalsy();
    document.body.querySelector(".gallery-done").dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    await w.vm.$nextTick();
    expect(document.body.querySelector(".gallery-apply").matches(":disabled")).toBe(false);
    overlay.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    expect(w.emitted("close")).toBeTruthy();
    w.unmount();
  });

  it("source: modal wires update:applying into fieldset + requestClose", () => {
    const s = read("components/TemplatePickerModal.vue");
    expect(s).toMatch(/@update:applying="galleryApplying = \$event"/);
    expect(s).toMatch(/<fieldset[^>]*:disabled="disabled \|\| galleryApplying"/);
    expect(s).toMatch(/if \(!props\.disabled && !galleryApplying\.value\) emit\("close"\);/);
  });

  it("gallery chips/sample lock while applying; confirm re-entry guarded", () => {
    const s = read("components/TemplateGallery.vue");
    expect(count(s, /:disabled="!!applyingKey"/g)).toBeGreaterThanOrEqual(4);
    expect(s).toMatch(/const confirming = ref\(false\);/);
    expect(s).toMatch(/if \(applyingKey\.value \|\| confirming\.value\) return;/);
  });
});

describe("heavy41a photo import busy locks", () => {
  const s = read("components/MenuPhotoImportDialog.vue");
  it("pickFile/reset/remove guard busy; file input disabled while extracting", () => {
    expect(s).toMatch(/if \(!file \|\| extracting\.value \|\| confirming\.value\) return;/);
    expect(s).toMatch(/const reset = \(\) => \{\s*if \(extracting\.value \|\| confirming\.value\) return;/);
    expect(s).toMatch(/const removeDish = \(ci, di\) => \{\s*if \(confirming\.value\) return;/);
    expect(s).toMatch(/type="file"[\s\S]*?:disabled="extracting"/);
  });
  it("review stage is a confirming fieldset; missing-price error associated", () => {
    expect(s).toMatch(/<fieldset[^>]*v-else-if="stage === 'review'"[^>]*:disabled="confirming"/);
    expect(s).toMatch(/:aria-describedby="dish\.price === null \|\| dish\.price === '' \? `photo-import-price-error-\$\{ci\}-\$\{di\}` : undefined"/);
    expect(s).toMatch(/:id="`photo-import-price-error-\$\{ci\}-\$\{di\}`"/);
  });
});

describe("heavy41a StepDishes bulk-price + editor locks", () => {
  const s = read("onboarding/StepDishes.vue");
  it("bulk action/scope/round disabled while previewing or applying", () => {
    // value input + close/cancel/preview/apply already had it; the
    // three parameter controls must join them.
    expect(count(s, /:disabled="bulkPriceLoading \|\| bulkPriceApplying"/g)).toBeGreaterThanOrEqual(7);
    expect(s).toMatch(/<select v-model="bulkPriceCategoryId"[^>]*:disabled="bulkPriceLoading \|\| bulkPriceApplying"/);
    expect(s).toMatch(/const openBulkPriceModal = \(\) => \{[\s\S]{0,200}?if \(bulkPriceLoading\.value \|\| bulkPriceApplying\.value\) return;/);
  });
  it("dish editor body+footer in savingDishNow fieldset", () => {
    expect(s).toMatch(/<fieldset[^>]*:disabled="savingDishNow"/);
    expect(s).toMatch(/const openDishEditor = \(localId\) => \{\s*if \(savingDishNow\.value\) return;/);
  });
  it("saveAndNext re-entry + editor-concurrent guard", () => {
    expect(s).toMatch(/const saveAndNext = async \(\) => \{[\s\S]{0,300}?if \(saving\.value \|\| savingDishNow\.value\) return;/);
  });
});
