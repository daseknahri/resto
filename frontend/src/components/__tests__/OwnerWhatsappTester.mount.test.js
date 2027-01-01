/**
 * Mount tests for components/OwnerWhatsappTester.vue (next141 C,
 * gap hunt P1-3): the owner proves the WhatsApp number that receives
 * every order and sees the verbatim customer message before relying
 * on it. A number toWaPhone cannot resolve must show the fix door,
 * never a dead wa.me link.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
  }),
}));

import OwnerWhatsappTester from "../OwnerWhatsappTester.vue";
import { useTenantStore } from "../../stores/tenant";

describe("OwnerWhatsappTester", () => {
  let wrapper;

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
  });

  const mountTester = async (meta) => {
    useTenantStore().$patch({ meta });
    wrapper = mount(OwnerWhatsappTester, {
      global: { stubs: { RouterLink: { template: "<a><slot /></a>" } } },
    });
    await flushPromises();
    return wrapper;
  };

  it("resolvable WhatsApp number: verbatim preview + wa.me test link to that number", async () => {
    await mountTester({
      name: "Chez Testville",
      profile: { whatsapp: "0612345678", phone: "" },
    });
    expect(wrapper.find("[data-test='wa-test-message']").text()).toContain(
      'menuPro.waTestMessage({"name":"Chez Testville"})',
    );
    const cta = wrapper.find("[data-test='wa-test-cta']");
    expect(cta.exists()).toBe(true);
    expect(cta.attributes("href")).toContain("https://wa.me/212612345678?text=");
    expect(wrapper.find("[data-test='wa-test-missing']").exists()).toBe(false);
  });

  it("falls back to the shop phone when no WhatsApp number is set", async () => {
    await mountTester({
      name: "Chez Testville",
      profile: { whatsapp: "", phone: "+212698765432" },
    });
    expect(wrapper.find("[data-test='wa-test-cta']").attributes("href")).toContain(
      "https://wa.me/212698765432?text=",
    );
  });

  it("unresolvable number: fix door, no dead wa.me link", async () => {
    await mountTester({
      name: "Chez Testville",
      profile: { whatsapp: "612345678", phone: "" },
    });
    expect(wrapper.find("[data-test='wa-test-missing']").exists()).toBe(true);
    expect(wrapper.find("[data-test='wa-test-cta']").exists()).toBe(false);
    expect(wrapper.html()).not.toContain("wa.me");
  });
});
