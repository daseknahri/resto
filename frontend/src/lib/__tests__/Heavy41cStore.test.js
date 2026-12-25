// Heavy41 C store (25 Dec 2026): CustomerAccount order lists read
// "Preparing" for shops (heavy40 residual). Rows now carry
// business_type; labels reuse ownerOrders.statusPacking, no new copy.
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k),
    formatPrice: (n) => `$${n}`,
    formatCurrency: (n, c) => `${c || "MAD"} ${n}`,
    currentLocale: { value: "en" },
  }),
}));

import CustomerAccountOrders from "../../components/CustomerAccountOrders.vue";

const RouterLinkStub = {
  name: "RouterLink",
  props: ["to"],
  template: '<a class="rl"><slot /></a>',
};
const AppIconStub = { props: ["name"], template: "<i />" };
const ACTIVE = new Set(
  ["pending", "confirmed", "preparing", "ready", "out_for_delivery"]);

const mountComp = (props = {}) =>
  mount(CustomerAccountOrders, {
    props: {
      verticalFilterOptions: [],
      selectedVertical: "",
      orderSearch: "",
      marketplaceOrders: [],
      filteredMarketplaceOrders: [],
      loadingMarketplaceOrders: false,
      loadingMoreMarketplaceOrders: false,
      marketplaceOrdersHasMore: false,
      isAuthenticated: true,
      tenantName: "",
      apiOrders: [],
      loadingOrders: false,
      ordersError: false,
      ordersHasMore: false,
      loadingMoreOrders: false,
      recentOrders: [],
      activeStatuses: ACTIVE,
      expandedOrders: new Set(),
      cancellingOrderNumber: null,
      verticalSvcLabels: {},
      ...props,
    },
    global: { stubs: { RouterLink: RouterLinkStub, AppIcon: AppIconStub } },
  });

const tenantOrder = (overrides = {}) => ({
  order_number: "1001",
  status: "preparing",
  created_at: "2026-12-25T10:00:00Z",
  total: 40,
  fulfillment_type: "pickup",
  can_cancel: false,
  has_rating: false,
  items: [],
  ...overrides,
});

const marketplaceOrder = (overrides = {}) => ({
  order_number: "2001",
  restaurant_name: "Magic Stic",
  restaurant_slug: "magic-stic",
  status: "preparing",
  created_at: "2026-12-25T10:00:00Z",
  total: 40,
  can_cancel: false,
  items_snapshot: [],
  ...overrides,
});

describe("Heavy41c account-list shop vocab", () => {
  it("tenant shop order pill + mini-rail read Packing", () => {
    const w = mountComp({
      apiOrders: [tenantOrder({ business_type: "retail" })],
    });
    expect(w.text()).toContain("ownerOrders.statusPacking");
    expect(w.text()).not.toContain("orderStatus.statusPreparing");
  });

  it("tenant restaurant order still reads Preparing", () => {
    const w = mountComp({
      apiOrders: [tenantOrder({ business_type: "restaurant" })],
    });
    expect(w.text()).toContain("orderStatus.statusPreparing");
    expect(w.text()).not.toContain("ownerOrders.statusPacking");
  });

  it("marketplace shop/pharmacy rows read Packing, cafe Preparing", () => {
    const shop = mountComp({
      marketplaceOrders: [marketplaceOrder({ business_type: "pharmacy" })],
      filteredMarketplaceOrders: [
        marketplaceOrder({ business_type: "pharmacy" })],
    });
    expect(shop.text()).toContain("ownerOrders.statusPacking");
    const cafe = mountComp({
      marketplaceOrders: [marketplaceOrder({ business_type: "cafe" })],
      filteredMarketplaceOrders: [
        marketplaceOrder({ business_type: "cafe" })],
    });
    expect(cafe.text()).toContain("orderStatus.statusPreparing");
    expect(cafe.text()).not.toContain("ownerOrders.statusPacking");
  });

  it("CustomerAccount page wires business_type into statusLabel", () => {
    const page = readFileSync(
      "src/pages/CustomerAccount.vue", "utf8");
    expect(page).toContain("statusLabel(order.status, order.business_type)");
    expect(page).toContain("statusLabel(ord.status, ord.business_type)");
    expect(page).toContain("customerStatusKey(s, businessType)");
  });
});
