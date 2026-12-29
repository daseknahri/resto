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
const confirmMock = vi.fn(async () => true);
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: (...a) => confirmMock(...a) }),
}));
vi.mock("vue-router", () => ({
  RouterLink: {
    name: "RouterLink",
    props: ["to"],
    template: '<a :href="to"><slot /></a>',
  },
}));
const toDataURL = vi.fn(() => Promise.resolve("data:image/png;base64,QR"));
vi.mock("qrcode", () => ({ default: { toDataURL: (...a) => toDataURL(...a) } }));

import MenuQrCard from "../MenuQrCard.vue";

const setPublished = async (value) => {
  const { useTenantStore } = await import("../../stores/tenant");
  useTenantStore().$patch({ meta: { profile: { is_menu_published: value } } });
};

describe("MenuQrCard", () => {
  beforeEach(async () => {
    setActivePinia(createPinia());
    toDataURL.mockClear();
    confirmMock.mockClear();
    confirmMock.mockResolvedValue(true);
    await setPublished(true);
  });

  it("encodes the /browse menu URL and shows it for copying", async () => {
    const w = mount(MenuQrCard);
    await flushPromises();
    const expected = `${window.location.origin}/browse`;
    expect(toDataURL).toHaveBeenCalledWith(expected, expect.anything());
    expect(w.text()).toContain(expected);
    expect(w.find("img").attributes("src")).toBe("data:image/png;base64,QR");
    expect(w.find('[data-testid="qr-download"]').exists()).toBe(true);
    expect(w.find('[data-testid="qr-publish-first"]').exists()).toBe(false);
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
  beforeEach(async () => {
    setActivePinia(createPinia());
    toDataURL.mockClear();
    confirmMock.mockClear();
    confirmMock.mockResolvedValue(true);
    await setPublished(true);
  });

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

describe("MenuQrCard unpublished guard (29 Dec hardening)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    toDataURL.mockClear();
    confirmMock.mockClear();
    confirmMock.mockResolvedValue(true);
  });

  it("warns and makes publish the primary CTA when unpublished", async () => {
    await setPublished(false);
    const w = mount(MenuQrCard);
    await flushPromises();
    expect(w.text()).toContain("qrUnpublished");
    const cta = w.find('[data-testid="qr-publish-first"]');
    expect(cta.exists()).toBe(true);
    expect(cta.attributes("href")).toBe("/owner/profile?tab=publish");
    expect(cta.text()).toContain("qrPublishFirst");
  });

  it("unknown meta counts as unpublished (no silent usable QR)", async () => {
    const w = mount(MenuQrCard);
    await flushPromises();
    expect(w.text()).toContain("qrUnpublished");
    expect(w.find('[data-testid="qr-publish-first"]').exists()).toBe(true);
  });

  it("copy/print ask a named confirm first; declining blocks the action", async () => {
    await setPublished(false);
    confirmMock.mockResolvedValue(false);
    const writeText = vi.fn(() => Promise.resolve());
    Object.assign(navigator, { clipboard: { writeText } });
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    const w = mount(MenuQrCard);
    await flushPromises();
    const copyBtn = w.findAll("button").find((b) => b.text().includes("qrCopyLink"));
    await copyBtn.trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledWith(
      expect.objectContaining({ title: "ownerMenuBuilder.qrShareConfirmTitle" })
    );
    expect(writeText).not.toHaveBeenCalled();
    await w.find('[data-testid="qr-print"]').trigger("click");
    await flushPromises();
    expect(openSpy).not.toHaveBeenCalled();
    openSpy.mockRestore();
  });

  it("confirming the guard lets copy proceed; published never asks", async () => {
    await setPublished(false);
    const writeText = vi.fn(() => Promise.resolve());
    Object.assign(navigator, { clipboard: { writeText } });
    const w = mount(MenuQrCard);
    await flushPromises();
    const copyBtn = w.findAll("button").find((b) => b.text().includes("qrCopyLink"));
    await copyBtn.trigger("click");
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/browse`);

    confirmMock.mockClear();
    await setPublished(true);
    const w2 = mount(MenuQrCard);
    await flushPromises();
    expect(w2.text()).not.toContain("qrUnpublished");
    const copyBtn2 = w2.findAll("button").find((b) => b.text().includes("qrCopyLink"));
    await copyBtn2.trigger("click");
    await flushPromises();
    expect(confirmMock).not.toHaveBeenCalled();
  });
});

describe("MenuQrCard print sheet (menu-owner panel 16 Dec)", () => {
  beforeEach(async () => {
    setActivePinia(createPinia());
    toDataURL.mockClear();
    confirmMock.mockClear();
    confirmMock.mockResolvedValue(true);
    await setPublished(true);
  });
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
