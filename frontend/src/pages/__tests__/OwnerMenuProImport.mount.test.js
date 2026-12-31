/**
 * Mount test for OwnerMenuProImport.vue (Menu Pro S2 doors + review).
 * Pins: four doors render (photo door reuses the builder dialog),
 * review groups/counts come from fetched
 * catalogue, manual rapide creates an unpublished draft and stays on
 * screen (add-and-continue), CSV import sends draft=1.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { flushPromises, shallowMount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k) }),
}));
const confirmMock = vi.fn(async () => true);
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPatch = vi.fn();
vi.mock("../../lib/api", () => ({
  default: {
    get: (...a) => apiGet(...a),
    post: (...a) => apiPost(...a),
    patch: (...a) => apiPatch(...a),
    delete: vi.fn(async () => ({})),
  },
}));

const dishUpsert = vi.fn(async (d) => ({ id: 99, ...d }));
const uploadImage = vi.fn(async (file) => ({ url: `/media/${file.name}` }));
const categoryUpsert = vi.fn(async (c) => ({ id: 7, ...c }));
const superList = vi.fn(async () => [{ id: 3, name: "Menu", position: 0 }]);
const profileGet = vi.fn(async () => ({ menu_card_layout: "row" }));
const profileSave = vi.fn(async (p) => ({ ...p }));
vi.mock("../../lib/onboardingApi", () => ({
  dishApi: { upsert: (...a) => dishUpsert(...a), remove: vi.fn(async () => {}) },
  categoryApi: { upsert: (...a) => categoryUpsert(...a) },
  superCategoryApi: { list: (...a) => superList(...a), upsert: vi.fn(async (g) => ({ id: 3, ...g })) },
  uploadApi: { image: (...a) => uploadImage(...a) },
  profileApi: { get: (...a) => profileGet(...a), save: (...a) => profileSave(...a) },
}));

import OwnerMenuProImport from "../OwnerMenuProImport.vue";

let wrapper;
afterEach(() => wrapper?.unmount());
beforeEach(async () => {
  vi.clearAllMocks();
  setActivePinia(createPinia());
  const { useTenantStore } = await import("../../stores/tenant");
  // Unknown profile by default: completion next-action routes to guide.
  useTenantStore().$patch({ meta: null });
  apiGet.mockImplementation(async (url) =>
    url === "/categories/"
      ? { data: [{ id: 1, name: "Plats", is_published: true }] }
      : {
          data: [
            { id: 1, category: 1, name: "Tajine", price: "45.00", is_published: true, is_available: true, is_demo: false },
            { id: 2, category: 1, name: "Exemple soupe", price: "20.00", is_published: false, is_available: true, is_demo: false },
          ],
        }
  );
});

const mount = async () => {
  wrapper = shallowMount(OwnerMenuProImport, {
    global: {
      stubs: {
        RouterLink: { props: ["to"], template: '<a :href="to"><slot /></a>' },
        TemplateGallery: { template: '<div data-testid="gallery-stub" />' },
        MenuPhotoImportDialog: {
          props: ["open"],
          template: '<div data-testid="photo-dialog-stub" :data-open="String(open)" />',
        },
      },
    },
  });
  await flushPromises();
  return wrapper;
};

describe("OwnerMenuProImport", () => {
  it("renders two primary ways + collapsed other ways, truthful counter", async () => {
    await mount();
    // Two ways first (29 Dec): batch ZIP / one item. Items already exist
    // in this fixture, so the page opens on one-item (daily add).
    expect(wrapper.find('[data-testid="menu-pro-mode-batch"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="menu-pro-mode-one"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="menu-pro-door-manual"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="menu-pro-door-zip"]').exists()).toBe(false);
    await wrapper.find('[data-testid="menu-pro-mode-batch"]').trigger("click");
    expect(wrapper.find('[data-testid="menu-pro-door-zip"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="menu-pro-zip-download"]').exists()).toBe(true);
    // Other ways collapsed, functionality kept: photo / CSV / template.
    const tabs = wrapper
      .findAll('[role="tab"]')
      .map((b) => b.attributes("data-testid"))
      .filter((id) => id.startsWith("menu-pro-door-tab-"));
    expect(tabs).toEqual([
      "menu-pro-door-tab-photo",
      "menu-pro-door-tab-csv",
      "menu-pro-door-tab-template",
    ]);
    expect(wrapper.find('[data-testid="menu-pro-door-photo"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="menu-pro-door-template"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="menu-pro-door-csv"]').exists()).toBe(false);
    // Sticky review summary carries counts + publish-all while drafts exist.
    const sticky = wrapper.find('[data-testid="menu-pro-review-sticky"]');
    expect(sticky.exists()).toBe(true);
    expect(sticky.text()).toContain('"ready":1');
    expect(wrapper.find('[data-testid="menu-pro-sticky-publish-all"]').exists()).toBe(true);
    // No completion banner while drafts remain.
    expect(wrapper.find('[data-testid="menu-pro-import-next"]').exists()).toBe(false);
    await wrapper.find('[data-testid="menu-pro-door-tab-template"]').trigger("click");
    expect(wrapper.find('[data-testid="menu-pro-door-template"]').exists()).toBe(true);
    await wrapper.find('[data-testid="menu-pro-door-tab-csv"]').trigger("click");
    expect(wrapper.find('[data-testid="menu-pro-door-csv"]').exists()).toBe(true);
    // Photo door: same dialog as the builder toolbar, closed until opened.
    await wrapper.find('[data-testid="menu-pro-door-tab-photo"]').trigger("click");
    expect(wrapper.find('[data-testid="menu-pro-door-photo"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="photo-dialog-stub"]').attributes("data-open")).toBe("false");
    await wrapper.find('[data-testid="menu-pro-door-photo-open"]').trigger("click");
    expect(wrapper.find('[data-testid="photo-dialog-stub"]').attributes("data-open")).toBe("true");
    expect(wrapper.find('[data-testid="menu-pro-review-counts"]').text()).toContain('"ready":1');
    expect(wrapper.find('[data-testid="menu-pro-review-counts"]').text()).toContain('"total":2');
    expect(wrapper.find('[data-testid="menu-pro-review-row-2"]').exists()).toBe(true);
  });

  it("manual rapide creates an unpublished draft and clears for the next item", async () => {
    await mount();
    await wrapper.find('[data-testid="menu-pro-mode-one"]').trigger("click");
    await wrapper.find('[data-testid="menu-pro-manual-name"]').setValue("Couscous");
    await wrapper.find('[data-testid="menu-pro-manual-price"]').setValue("40,50");
    // Daily default: first existing category preselected, no error tap.
    expect(wrapper.find('[data-testid="menu-pro-manual-category"]').element.value).toBe("1");
    await wrapper.find('[data-testid="menu-pro-manual-category"]').setValue("1");
    await wrapper.find('[data-testid="menu-pro-door-manual"] form').trigger("submit");
    await flushPromises();
    expect(dishUpsert).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Couscous", price: 40.5, category: 1, is_published: false })
    );
    expect(wrapper.find('[data-testid="menu-pro-manual-name"]').element.value).toBe("");
  });

  it("manual rapide new category attaches to the first section (super_category NOT NULL)", async () => {
    await mount();
    await wrapper.find('[data-testid="menu-pro-mode-one"]').trigger("click");
    await wrapper.find('[data-testid="menu-pro-manual-name"]').setValue("Soupe");
    await wrapper.find('[data-testid="menu-pro-manual-price"]').setValue("20");
    await wrapper.find('[data-testid="menu-pro-manual-category"]').setValue("");
    await wrapper.find('[data-testid="menu-pro-manual-new-category"]').setValue("Entrees");
    await wrapper.find('[data-testid="menu-pro-door-manual"] form').trigger("submit");
    await flushPromises();
    expect(categoryUpsert).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Entrees", super_category: 3 })
    );
    expect(dishUpsert).toHaveBeenCalledWith(expect.objectContaining({ category: 7, is_published: false }));
  });

  it("manual rapide refuses a blank price instead of inventing one", async () => {
    await mount();
    await wrapper.find('[data-testid="menu-pro-mode-one"]').trigger("click");
    await wrapper.find('[data-testid="menu-pro-manual-name"]').setValue("Couscous");
    await wrapper.find('[data-testid="menu-pro-manual-category"]').setValue("1");
    await wrapper.find('[data-testid="menu-pro-door-manual"] form').trigger("submit");
    await flushPromises();
    expect(dishUpsert).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("menuProImport.valPriceRequired");
  });

  it("CSV import sends draft=1 so rows land in review unpublished", async () => {
    apiPost.mockResolvedValue({
      data: { created_dishes: 1, created_categories: 0, skipped: 1, errors: ["Row 3: invalid price '' for 'Soupe' — skipped."] },
    });
    await mount();
    await wrapper.find('[data-testid="menu-pro-door-tab-csv"]').trigger("click");
    const input = wrapper.find('[data-testid="menu-pro-csv-file"]');
    const file = new File(["category_name,dish_name,price\nPlats,Soupe,\n"], "menu.csv", { type: "text/csv" });
    Object.defineProperty(input.element, "files", { value: [file] });
    await input.trigger("change");
    await wrapper.find('[data-testid="menu-pro-csv-import"]').trigger("click");
    await flushPromises();
    expect(apiPost).toHaveBeenCalledTimes(1);
    const formData = apiPost.mock.calls[0][1];
    expect(formData.get("draft")).toBe("1");
    expect(wrapper.find('[data-testid="menu-pro-csv-result"]').text()).toContain("menuProImport.errInvalidPrice");
  });
  it("bulk photos match by filename, patch image_url, and name unmatched files", async () => {
    apiPatch.mockImplementation(async (url, patch) => ({ data: { id: 1, ...patch } }));
    await mount();
    expect(wrapper.find('[data-testid="menu-pro-photo-bulk"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="menu-pro-row-photo-1"]').exists()).toBe(true);
    const input = wrapper.find('[data-testid="menu-pro-photo-bulk-file"]');
    const files = [
      new File(["x"], "tajine.jpg", { type: "image/jpeg" }),
      new File(["x"], "inconnu.jpg", { type: "image/jpeg" }),
    ];
    Object.defineProperty(input.element, "files", { value: files });
    await input.trigger("change");
    await flushPromises();
    expect(uploadImage).toHaveBeenCalledTimes(1);
    expect(uploadImage.mock.calls[0][0].name).toBe("tajine.jpg");
    expect(apiPatch).toHaveBeenCalledWith("/dishes/1/", { image_url: "/media/tajine.jpg" });
    const result = wrapper.find('[data-testid="menu-pro-photo-result"]');
    expect(result.exists()).toBe(true);
    expect(result.text()).toContain('"attached":1');
    expect(result.text()).toContain("menuProImport.photoUnmatchedNoMatch");
    expect(result.text()).toContain("inconnu.jpg");
  });

  it("unmatched bulk file tap-assigns to a missing-photo item only (A8)", async () => {
    apiPatch.mockImplementation(async (url, patch) => ({ data: { id: 2, ...patch } }));
    await mount();
    const input = wrapper.find('[data-testid="menu-pro-photo-bulk-file"]');
    Object.defineProperty(input.element, "files", {
      value: [new File(["x"], "inconnu.jpg", { type: "image/jpeg" })],
    });
    await input.trigger("change");
    await flushPromises();
    expect(uploadImage).not.toHaveBeenCalled();
    await wrapper.find('[data-testid="menu-pro-photo-assign-0"]').trigger("click");
    expect(wrapper.find('[data-testid="menu-pro-photo-assign-picker-0"]').exists()).toBe(true);
    // Cancel leaves state untouched.
    await wrapper.find('[data-testid="menu-pro-photo-assign-0"]').trigger("click");
    expect(wrapper.find('[data-testid="menu-pro-photo-assign-picker-0"]').exists()).toBe(false);
    expect(apiPatch).not.toHaveBeenCalled();
    await wrapper.find('[data-testid="menu-pro-photo-assign-0"]').trigger("click");
    await wrapper.find('[data-testid="menu-pro-photo-assign-dish-2"]').trigger("click");
    await flushPromises();
    expect(uploadImage).toHaveBeenCalledTimes(1);
    expect(uploadImage.mock.calls[0][0].name).toBe("inconnu.jpg");
    expect(apiPatch).toHaveBeenCalledWith("/dishes/2/", { image_url: "/media/inconnu.jpg" });
    const result = wrapper.find('[data-testid="menu-pro-photo-result"]');
    expect(result.text()).toContain('"attached":1');
    expect(result.text()).toContain('"unmatched":0');
  });

  it("ambiguous assign offers same-name rows and confirms replace by name (A8)", async () => {
    apiGet.mockImplementation(async (url) =>
      url === "/categories/"
        ? { data: [{ id: 1, name: "Plats", is_published: true }] }
        : {
            data: [
              { id: 1, category: 1, name: "Soupe", price: "20.00", is_published: true, is_available: true, is_demo: false, image_url: "/media/old.jpg" },
              { id: 2, category: 1, name: "Soupe", price: "22.00", is_published: true, is_available: true, is_demo: false },
              { id: 3, category: 1, name: "Tajine", price: "45.00", is_published: true, is_available: true, is_demo: false },
            ],
          }
    );
    apiPatch.mockImplementation(async (url, patch) => ({ data: { id: 1, ...patch } }));
    await mount();
    const input = wrapper.find('[data-testid="menu-pro-photo-bulk-file"]');
    Object.defineProperty(input.element, "files", {
      value: [new File(["x"], "soupe.jpg", { type: "image/jpeg" })],
    });
    await input.trigger("change");
    await flushPromises();
    await wrapper.find('[data-testid="menu-pro-photo-assign-0"]').trigger("click");
    const picker = wrapper.find('[data-testid="menu-pro-photo-assign-picker-0"]');
    expect(picker.find('[data-testid="menu-pro-photo-assign-dish-1"]').exists()).toBe(true);
    expect(picker.find('[data-testid="menu-pro-photo-assign-dish-2"]').exists()).toBe(true);
    expect(picker.find('[data-testid="menu-pro-photo-assign-dish-3"]').exists()).toBe(false);
    await picker.find('[data-testid="menu-pro-photo-assign-dish-1"]').trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledWith(
      expect.objectContaining({ title: "menuProImport.photoAssignReplaceTitle" })
    );
    expect(apiPatch).toHaveBeenCalledWith("/dishes/1/", { image_url: "/media/soupe.jpg" });
  });

  it("card preview after bulk attach: apply then revert persists layout (A8 item 1)", async () => {
    apiPatch.mockImplementation(async (url, patch) => ({ data: { id: 1, ...patch } }));
    await mount();
    expect(wrapper.find('[data-testid="menu-pro-card-preview"]').exists()).toBe(false);
    const input = wrapper.find('[data-testid="menu-pro-photo-bulk-file"]');
    Object.defineProperty(input.element, "files", {
      value: [new File(["x"], "tajine.jpg", { type: "image/jpeg" })],
    });
    await input.trigger("change");
    await flushPromises();
    const panel = wrapper.find('[data-testid="menu-pro-card-preview"]');
    expect(panel.exists()).toBe(true);
    expect(panel.find("img").attributes("src")).toBe("/media/tajine.jpg");
    await wrapper.find('[data-testid="menu-pro-card-apply"]').trigger("click");
    await flushPromises();
    expect(profileSave).toHaveBeenCalledWith(expect.objectContaining({ menu_card_layout: "card" }));
    expect(wrapper.find('[data-testid="menu-pro-card-revert"]').exists()).toBe(true);
    await wrapper.find('[data-testid="menu-pro-card-revert"]').trigger("click");
    await flushPromises();
    expect(profileSave).toHaveBeenLastCalledWith(expect.objectContaining({ menu_card_layout: "row" }));
    expect(wrapper.find('[data-testid="menu-pro-card-preview"]').exists()).toBe(false);
  });

  it("no card preview when layout already card (A8 item 1)", async () => {
    profileGet.mockResolvedValue({ menu_card_layout: "card" });
    apiPatch.mockImplementation(async (url, patch) => ({ data: { id: 1, ...patch } }));
    await mount();
    const input = wrapper.find('[data-testid="menu-pro-photo-bulk-file"]');
    Object.defineProperty(input.element, "files", {
      value: [new File(["x"], "tajine.jpg", { type: "image/jpeg" })],
    });
    await input.trigger("change");
    await flushPromises();
    expect(wrapper.find('[data-testid="menu-pro-card-preview"]').exists()).toBe(false);
  });

  it("publish-all confirm names photoless drafts (A8)", async () => {
    apiPatch.mockImplementation(async (url, patch) => ({ data: { id: 2, ...patch } }));
    await mount();
    await wrapper.find('[data-testid="menu-pro-publish-all"]').trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledWith(
      expect.objectContaining({
        body: expect.stringContaining('menuProImport.publishAllNoPhoto:{"n":1}'),
      })
    );
  });

  it("per-row photo uploads and patches that row only", async () => {
    apiPatch.mockImplementation(async (url, patch) => ({ data: { id: 2, ...patch } }));
    await mount();
    const input = wrapper.find('[data-testid="menu-pro-row-photo-2"]');
    const file = new File(["x"], "soupe.png", { type: "image/png" });
    Object.defineProperty(input.element, "files", { value: [file] });
    await input.trigger("change");
    await flushPromises();
    expect(uploadImage).toHaveBeenCalledTimes(1);
    expect(apiPatch).toHaveBeenCalledWith("/dishes/2/", { image_url: "/media/soupe.png" });
  });

  it("completion banner + sticky next-action when ready and no drafts", async () => {
    const { useTenantStore } = await import("../../stores/tenant");
    useTenantStore().$patch({
      meta: {
        profile: {
          logo_url: "https://cdn.example/logo.png",
          hero_url: "https://cdn.example/hero.jpg",
          tagline: "Wood-fired since 1998",
          description: "Family restaurant in the medina.",
          whatsapp: "0612345678",
          is_menu_published: false,
        },
      },
    });
    apiGet.mockImplementation(async (url) =>
      url === "/categories/"
        ? { data: [{ id: 1, name: "Plats", is_published: true }] }
        : {
            data: [
              { id: 1, category: 1, name: "Tajine", price: "45.00", is_published: true, is_available: true, is_demo: false },
            ],
          }
    );
    await mount();
    const banner = wrapper.find('[data-testid="menu-pro-import-next"]');
    expect(banner.exists()).toBe(true);
    expect(banner.text()).toContain("menuProImport.nextTitle");
    // Next derived step is publish (everything else done, unpublished).
    const cta = wrapper.find('[data-testid="menu-pro-import-next-cta"]');
    expect(cta.attributes("href")).toBe("/owner/profile?tab=publish");
    expect(cta.text()).toContain("ownerHome.setupActionPublish");
    const stickyNext = wrapper.find('[data-testid="menu-pro-sticky-next"]');
    expect(stickyNext.exists()).toBe(true);
    expect(stickyNext.attributes("href")).toBe("/owner/profile?tab=publish");
    expect(wrapper.find('[data-testid="menu-pro-sticky-publish-all"]').exists()).toBe(false);
  });

  it("ZIP batch import sends draft=1 and renders owner-word errors", async () => {
    apiPost.mockResolvedValue({
      data: {
        created_dishes: 2, created_categories: 1, skipped: 1,
        photos_attached: 1, drafts: true, errors: [],
        error_details: [
          { code: "invalidPrice", row: 4, name: "Soupe" },
          { code: "photoMissing", row: 2, name: "Tajine", file: "tajine.jpg" },
        ],
      },
    });
    await mount();
    await wrapper.find('[data-testid="menu-pro-mode-batch"]').trigger("click");
    const input = wrapper.find('[data-testid="menu-pro-zip-file"]');
    const file = new File(["zip"], "menu.zip", { type: "application/zip" });
    Object.defineProperty(input.element, "files", { value: [file] });
    await input.trigger("change");
    await wrapper.find('[data-testid="menu-pro-zip-import"]').trigger("click");
    await flushPromises();
    expect(apiPost).toHaveBeenCalledTimes(1);
    expect(apiPost.mock.calls[0][1].get("draft")).toBe("1");
    const result = wrapper.find('[data-testid="menu-pro-zip-result"]');
    expect(result.text()).toContain('"created":2');
    expect(result.text()).toContain("menuProImport.errInvalidPrice");
    expect(result.text()).toContain("menuProImport.errPhotoMissing");
  });

  it("one item keeps FR/AR/EN and add-and-publish publishes in one tap", async () => {
    await mount();
    await wrapper.find('[data-testid="menu-pro-mode-one"]').trigger("click");
    await wrapper.find('[data-testid="menu-pro-manual-name"]').setValue("Tajine");
    await wrapper.find('[data-testid="menu-pro-manual-name-ar"]').setValue("طاجين");
    await wrapper.find('[data-testid="menu-pro-manual-name-en"]').setValue("Tajine EN");
    await wrapper.find('[data-testid="menu-pro-manual-price"]').setValue("45");
    await wrapper.find('[data-testid="menu-pro-manual-category"]').setValue("1");
    await wrapper.find('[data-testid="menu-pro-manual-add-publish"]').trigger("click");
    await flushPromises();
    expect(dishUpsert).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "Tajine",
        name_i18n: { fr: "Tajine", ar: "طاجين", en: "Tajine EN" },
        is_published: true,
      })
    );
  });

  it("A8 item3: review row keeps one primary action at phone width, rest behind overflow", async () => {
    await mount();
    // Dish 1 published -> Photo primary; dish 2 draft -> Publier primary.
    // Secondary actions carry the <=480px collapse class; desktop (>480px)
    // shows all four and hides the toggle (min-[481px]:hidden).
    const actionsOf = (id) =>
      wrapper
        .find(`[data-testid="menu-pro-review-actions-${id}"]`)
        .findAll("[data-row-action]")
        .map((b) => [b.attributes("data-row-action"), b.classes().includes("max-[480px]:hidden")]);
    expect(actionsOf(1)).toEqual([
      ["photo", false],
      ["availability", true],
      ["publish", true],
      ["delete", true],
    ]);
    expect(actionsOf(2)).toEqual([
      ["photo", true],
      ["availability", true],
      ["publish", false],
      ["delete", true],
    ]);
    const more1 = wrapper.find('[data-testid="menu-pro-row-more-1"]');
    expect(more1.classes()).toContain("min-[481px]:hidden");
    expect(more1.attributes("aria-expanded")).toBe("false");
    expect(more1.attributes("aria-label")).toContain("menuProImport.rowMoreActions");
    // Opening the overflow reveals every action (none collapsed), and
    // only for that row; tapping again collapses back to the primary.
    await more1.trigger("click");
    expect(wrapper.find('[data-testid="menu-pro-row-more-1"]').attributes("aria-expanded")).toBe("true");
    expect(actionsOf(1).every(([, collapsed]) => !collapsed)).toBe(true);
    expect(actionsOf(2).filter(([, collapsed]) => collapsed)).toHaveLength(3);
    await wrapper.find('[data-testid="menu-pro-row-more-1"]').trigger("click");
    expect(actionsOf(1).filter(([, collapsed]) => collapsed)).toHaveLength(3);
  });
});
