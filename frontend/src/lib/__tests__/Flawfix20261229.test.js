// Flawfix 2026-12-29 (test-all flaws 3/6): quote items must not show
// a numeric 0.00 price next to "Price on request"; the P2 owner home
// must not call the P3 cash-drawer API; shop trades must not show
// kitchen prep ETA wording.
import { describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k) => k,
    formatPrice: (n) => `${Number(n || 0).toFixed(2)} MAD`,
    formatNumber: (v) => String(v),
    currentLocale: { value: "fr" },
  }),
}));
vi.mock("vue-router", () => ({
  useRouter: () => ({ push: vi.fn() }),
  RouterLink: { template: "<a><slot /></a>" },
}));

import DishCard from "../../components/DishCard.vue";

const quoteDish = {
  id: 1, name: "Nettoyage canape (devis)", price: "0.00",
  effective_price: "0.00", is_available: true,
  selling_mode: "quote", attributes: {},
};
const pricedDish = {
  id: 2, name: "Tajine poulet", price: "47.00",
  effective_price: "47.00", is_available: true, attributes: {},
};

describe("DishCard quote price truth", () => {
  for (const layout of ["row", "card", "compact"]) {
    it(`${layout}: quote item shows badge, never 0.00`, () => {
      setActivePinia(createPinia());
      const w = mount(DishCard, {
        props: { dish: quoteDish, layout, categorySlug: "services" },
        global: { stubs: { AppIcon: true, QuickAddSheet: true } },
      });
      expect(w.text()).toContain("menu.priceOnRequest");
      expect(w.text()).not.toContain("0.00");
    });
    it(`${layout}: priced item still shows its price`, () => {
      setActivePinia(createPinia());
      const w = mount(DishCard, {
        props: { dish: pricedDish, layout, categorySlug: "plats" },
        global: { stubs: { AppIcon: true, QuickAddSheet: true } },
      });
      expect(w.text()).toContain("47.00");
    });
  }
});

describe("plan/trade gates (source pins)", () => {
  const src = (rel) => readFileSync(resolve(process.cwd(), rel), "utf-8");
  it("OwnerHome drawer fetch is full_pos only (P2 403 fix)", () => {
    const home = src("src/pages/OwnerHome.vue");
    const i = home.indexOf("const fetchDrawerState");
    expect(home.slice(i, i + 400)).toContain('tenant.productCode !== "full_pos"');
  });
  it("Menu prep ETA is food-trade only (Magic wording fix)", () => {
    const menu = src("src/pages/Menu.vue");
    const i = menu.indexOf("const prepEta");
    expect(menu.slice(i, i + 500)).toContain("tenant.businessType");
    expect(menu.slice(i, i + 500)).toContain("'restaurant', 'cafe', 'bakery'");
  });
});
