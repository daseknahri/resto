/**
 * MenuQrCard — the public menu QR/link a menu-only client prints.
 * The QR must point at /browse (dishes), never /menu (Infos/lead page).
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../AppIcon.vue", () => ({
  default: { name: "AppIcon", props: ["name"], template: '<span class="app-icon" />' },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k }),
}));
const toDataURL = vi.fn(() => Promise.resolve("data:image/png;base64,QR"));
vi.mock("qrcode", () => ({ default: { toDataURL: (...a) => toDataURL(...a) } }));

import MenuQrCard from "../MenuQrCard.vue";

describe("MenuQrCard", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    toDataURL.mockClear();
  });

  it("encodes the /browse menu URL and shows it for copying", async () => {
    const w = mount(MenuQrCard);
    await flushPromises();
    const expected = `${window.location.origin}/browse`;
    expect(toDataURL).toHaveBeenCalledWith(expected, expect.anything());
    expect(w.text()).toContain(expected);
    expect(w.find("img").attributes("src")).toBe("data:image/png;base64,QR");
    const download = w.find('a[download="menu-qr.png"]');
    expect(download.exists()).toBe(true);
  });

  it("copies the menu link", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.assign(navigator, { clipboard: { writeText } });
    const w = mount(MenuQrCard);
    await flushPromises();
    await w.find("button").trigger("click");
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/browse`);
  });
});

describe("MenuQrCard copy feedback (QR/POS/driver round)", () => {
  beforeEach(() => { setActivePinia(createPinia()); toDataURL.mockClear(); });

  it("copied label resets after 2.5s", async () => {
    vi.useFakeTimers();
    try {
      Object.assign(navigator, { clipboard: { writeText: vi.fn(() => Promise.resolve()) } });
      const w = mount(MenuQrCard);
      await flushPromises();
      await w.find("button").trigger("click");
      await flushPromises();
      expect(w.find("button").text()).toContain("qrCopied");
      vi.advanceTimersByTime(2600);
      await flushPromises();
      expect(w.find("button").text()).toContain("qrCopyLink");
    } finally { vi.useRealTimers(); }
  });

  it("falls back to textarea copy when clipboard API rejects", async () => {
    Object.assign(navigator, { clipboard: { writeText: vi.fn(() => Promise.reject(new Error("denied"))) } });
    document.execCommand = vi.fn(() => true);
    const w = mount(MenuQrCard);
    await flushPromises();
    await w.find("button").trigger("click");
    await flushPromises();
    expect(document.execCommand).toHaveBeenCalledWith("copy");
    expect(w.find("button").text()).toContain("qrCopied");
  });
});

describe("MenuQrCard unpublished warning (menu polish 15 Dec)", () => {
  beforeEach(() => { setActivePinia(createPinia()); toDataURL.mockClear(); });

  it("warns when the menu is not published yet", async () => {
    const { useTenantStore } = await import("../../stores/tenant");
    useTenantStore().$patch({ meta: { profile: { is_menu_published: false } } });
    const w = mount(MenuQrCard);
    await flushPromises();
    expect(w.text()).toContain("qrUnpublished");
  });

  it("stays silent when published or meta unknown", async () => {
    const { useTenantStore } = await import("../../stores/tenant");
    useTenantStore().$patch({ meta: { profile: { is_menu_published: true } } });
    const w = mount(MenuQrCard);
    await flushPromises();
    expect(w.text()).not.toContain("qrUnpublished");
  });
});

describe("MenuQrCard print sheet (menu-owner panel 16 Dec)", () => {
  beforeEach(() => { setActivePinia(createPinia()); toDataURL.mockClear(); });
  it("opens a print window with name, QR and menu URL", async () => {
    const written = [];
    const fakeWin = { document: { write: (h) => written.push(h), close: vi.fn() } };
    const openSpy = vi.spyOn(window, "open").mockReturnValue(fakeWin);
    const w = mount(MenuQrCard);
    await flushPromises();
    await w.find('[data-testid="qr-print"]').trigger("click");
    expect(openSpy).toHaveBeenCalled();
    const html = written.join("");
    expect(html).toContain("data:image/png;base64,QR");
    expect(html).toContain(`${window.location.origin}/browse`);
    expect(html).toContain("qrPrintScan");
    openSpy.mockRestore();
  });
  it("popup blocked -> no crash, toast path", async () => {
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    const w = mount(MenuQrCard);
    await flushPromises();
    await w.find('[data-testid="qr-print"]').trigger("click");
    expect(openSpy).toHaveBeenCalled();
    openSpy.mockRestore();
  });
});
