import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../AppIcon.vue", () => ({
  default: { name: "AppIcon", props: ["name"], template: '<span class="app-icon" />' },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (key, params) => (params?.tenant ? `${key}:${params.tenant}` : key) }),
}));
vi.mock("../../stores/tenant", () => ({
  useTenantStore: () => ({ meta: { name: "Chez Test", slug: "chez-test" } }),
}));

import ProductUpgradeCard from "../ProductUpgradeCard.vue";

describe("ProductUpgradeCard (P1 -> P2 prompt)", () => {
  it("links WhatsApp to the shared support number naming the restaurant", () => {
    const w = mount(ProductUpgradeCard, {
      global: { stubs: { RouterLink: { template: "<a><slot /></a>" } } },
    });
    const href = w.find('[data-testid="upgrade-whatsapp"]').attributes("href");
    expect(href.startsWith("https://wa.me/212618201196?text=")).toBe(true);
    expect(decodeURIComponent(href)).toContain("Chez Test");
    expect(w.text()).toContain("ownerMenuBuilder.upgradeBenefitDelivery");
  });
});
