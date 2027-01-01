// Photo-extract 503 routed panel (next145): when the vision key is
// absent the extract endpoint answers 503 code=not_configured. That
// must not be a dead end at the P1 first door: the dialog shows a
// named panel routing to the working doors (ZIP batch / one item /
// bulk photo attach when items already exist) and emits `route` so
// the parent page lands the owner in that mode. Other errors and the
// success path stay byte-identical.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";

const postMock = vi.fn();
vi.mock("../../lib/api", () => ({
  default: { post: (...a) => postMock(...a) },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k) }),
}));

import MenuPhotoImportDialog from "../MenuPhotoImportDialog.vue";

const stubs = { AppIcon: { template: "<i />" } };
let wrapper;
const mountDialog = (props = {}) => {
  wrapper = mount(MenuPhotoImportDialog, {
    props: { open: true, ...props },
    global: { stubs },
    attachTo: document.body,
  });
  return wrapper;
};
const q = (sel) => document.body.querySelector(sel);
const btnByText = (text) =>
  [...document.body.querySelectorAll("button")].find((b) =>
    b.textContent.includes(text)
  );

const pickAndExtract = async () => {
  wrapper.vm.selectedFile = { name: "menu.jpg" };
  await flushPromises();
  btnByText("photoImport.readPhoto").click();
  await flushPromises();
};

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = "";
});
afterEach(() => wrapper?.unmount());

describe("MenuPhotoImportDialog not_configured routed panel", () => {
  it("503 not_configured shows panel with ZIP/one/bulk routes when items exist", async () => {
    postMock.mockRejectedValue({
      response: { status: 503, data: { code: "not_configured" } },
    });
    mountDialog({ hasItems: true });
    await pickAndExtract();
    const panel = q('[data-testid="photo-import-not-configured"]');
    expect(panel).not.toBeNull();
    expect(panel.textContent).toContain("photoImport.routeTitle");
    expect(q('[data-testid="photo-import-route-zip"]')).not.toBeNull();
    expect(q('[data-testid="photo-import-route-one"]')).not.toBeNull();
    expect(q('[data-testid="photo-import-route-bulk"]')).not.toBeNull();
    // Photo is not silently discarded: the kept-photo note is shown.
    expect(panel.textContent).toContain("photoImport.routePhotoKept");
    q('[data-testid="photo-import-route-zip"]').click();
    await flushPromises();
    expect(wrapper.emitted("route")).toEqual([["zip"]]);
  });

  it("bulk route hidden on an empty menu; one-item route emits", async () => {
    postMock.mockRejectedValue({
      response: { status: 503, data: { code: "not_configured" } },
    });
    mountDialog({ hasItems: false });
    await pickAndExtract();
    expect(q('[data-testid="photo-import-not-configured"]')).not.toBeNull();
    expect(q('[data-testid="photo-import-route-bulk"]')).toBeNull();
    q('[data-testid="photo-import-route-one"]').click();
    await flushPromises();
    expect(wrapper.emitted("route")).toEqual([["one"]]);
  });

  it("non-503 extract error keeps the named error, no panel", async () => {
    postMock.mockRejectedValue({
      response: { status: 400, data: { detail: "Bad image." } },
    });
    mountDialog({ hasItems: true });
    await pickAndExtract();
    expect(q('[data-testid="photo-import-not-configured"]')).toBeNull();
    expect(document.body.textContent).toContain("Bad image.");
  });

  it("mocked success goes to review unchanged, no panel", async () => {
    postMock.mockResolvedValue({
      data: { categories: [{ name: "Plats", dishes: [{ name: "Tajine", price: 45 }] }] },
    });
    mountDialog({ hasItems: false });
    await pickAndExtract();
    expect(q('[data-testid="photo-import-not-configured"]')).toBeNull();
    expect(document.body.textContent).toContain("photoImport.reviewHint");
  });
});
