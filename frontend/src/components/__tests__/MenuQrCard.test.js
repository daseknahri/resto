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
