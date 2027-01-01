/**
 * Mount smoke test for Cart.vue (the cart + checkout page, ~2464 lines) — the
 * highest-value surface in the app.
 *
 * WHY: the app's recurring production bug class is "a page white-screens on load
 * because a setup()-time error (TDZ, undefined-map access, an unguarded browser
 * API, a bad import) was never caught by a test". Cart.vue is especially exposed:
 * an async onMounted (fetchCustomer / saved-addresses / loyalty / COD-eligibility
 * + express-checkout & reorder-context restore + analytics + a keydown listener),
 * ~40 computeds (delivery pricing, ETA, wallet, loyalty, closed-now gates), and a
 * Leaflet map. Mounting runs the real setup() so any such crash fails CI here
 * instead of in production.
 *
 * THE LEAFLET TRAP (handled): the Leaflet map is LAZY. initLeafletMap() — which
 * does the dynamic import('leaflet') + addTileLayer() — is called ONLY from
 * watch(showMapModal) when the in-app map modal opens (a user action:
 * openInAppMapPicker / useCurrentLocation). A default cart mount never touches
 * Leaflet, so no `leaflet` mock is needed (Cart.vue has no static leaflet import);
 * ../../lib/mapTiles is still mocked defensively so no test can ever trip the
 * tile-layer boundary. Neither case drives the delivery-map step.
 *
 * Pattern-faithful to pages/__tests__/OwnerHome.mount.test.js (URL-routed api
 * mock, vi.hoisted RouterLink stub, real pinia, afterEach unmount):
 *   - shallowMount (auto-stubs the heavy Cart* children + the two modals)
 *   - real pinia — the cart/tenant/customer stores run for real, so the tests
 *     seed them to drive the empty-cart and loaded-order-panel branches
 *   - useI18n mocked to deterministic keys ({ formatPrice, itemCountLabel,
 *     formatDateTime, t } — the exact destructure Cart.vue uses)
 *   - vue-router mocked (Cart.vue imports { useRouter }; child components import
 *     { RouterLink })
 *
 * NOTE: tenant.isBrowseOnlyPlan is TRUE for an unconfigured tenant (an empty plan
 * derives ordering_mode="menu_only"), which renders the browse-only banner and
 * HIDES the whole order panel + empty state. A real checkout tenant can order, so
 * both tests seed an orderable plan (can_checkout) to exercise the real
 * empty-cart and order-panel render paths. Cart.vue's onMounted does NOT fetch
 * meta, so seeding the store directly is authoritative.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatPrice: (v) => String(v),
    itemCountLabel: (v) => String(v),
    formatDateTime: (v) => String(v),
    currentLocale: { value: "fr" },
  }),
}));

// URL-routed api mock: onMounted fires GETs (/customer/session/,
// /promo-code-check/?auto=1, and for a signed-in customer /customer/addresses/,
// /customer/loyalty/config/, /order-eligibility/) + an analytics POST. Default:
// everything resolves empty so the guest path renders. _routes is here for parity
// with the sibling smoke tests.
let _routes = {};
const _match = (url) => {
  const hit = Object.keys(_routes).find((frag) => url.includes(frag));
  return hit ? _routes[hit] : { data: {} };
};
vi.mock("../../lib/api", () => ({
  default: {
    get: vi.fn((url) => Promise.resolve(_match(url))),
    post: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

// Defensive: the Leaflet tile-layer boundary. Never reached by a default mount
// (the map is lazy — see the file header), but mocked so no test can trip it.
vi.mock("../../lib/mapTiles", () => ({ addTileLayer: vi.fn() }));

// Cart.vue imports { useRouter } from 'vue-router'; the template uses <RouterLink>
// and CartEmptyState.vue imports { RouterLink }. vi.hoisted: the vi.mock factory is
// hoisted above the imports and runs during import evaluation — before a plain
// const in the file body would initialize — so referencing a plain const there
// hits the TDZ ("0 test" collection error). vi.hoisted makes the stub available to
// the hoisted factory.
const RouterLinkStub = vi.hoisted(() => ({ name: "RouterLink", props: ["to"], template: "<a><slot /></a>" }));
vi.mock("vue-router", () => ({
  RouterLink: RouterLinkStub,
  useRoute: () => ({ params: {}, query: {} }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

import api from "../../lib/api";
import { useCartStore } from "../../stores/cart";
import { useCustomerStore } from "../../stores/customer";
import { useTenantStore } from "../../stores/tenant";
import { useToastStore } from "../../stores/toast";
import Cart from "../Cart.vue";
import CartEmptyState from "../../components/CartEmptyState.vue";
import CartLineItem from "../../components/CartLineItem.vue";
import CartOrderSummary from "../../components/CartOrderSummary.vue";

const mountCart = () =>
  shallowMount(Cart, {
    global: {
      stubs: {
        RouterLink: RouterLinkStub,
        Transition: { template: "<slot />" },
        Teleport: { template: "<slot />" },
      },
    },
  });

// A real checkout tenant can place orders (can_checkout). Without this,
// isBrowseOnlyPlan is true and the browse-only banner replaces the whole order
// panel + empty state — so seed it to exercise the real checkout render paths.
const seedOrderableTenant = () => {
  useTenantStore().meta = {
    plan: { can_checkout: true, currency: "MAD" },
    profile: {},
  };
};

describe("Cart — mount smoke", () => {
  let wrapper;

  beforeEach(() => {
    // Cart persists items + fulfillment/express context to localStorage and the
    // cart store's state factory hydrates from it — clear so each test starts blank.
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });

  afterEach(() => {
    // onMounted registers a window keydown listener; onBeforeUnmount removes it.
    // Unmount so no listener/state leaks between tests.
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });

  // ── (1) empty cart ────────────────────────────────────────────────────────
  // The core guard: the async onMounted + the whole template must render for an
  // empty cart and not throw. With an orderable tenant, the empty-cart branch
  // (<CartEmptyState v-else-if="!cart.items.length" />) renders and the order
  // panel stays absent.
  it("mounts with an empty cart without a setup() crash (empty-state branch)", async () => {
    seedOrderableTenant();

    expect(() => {
      wrapper = mountCart();
    }).not.toThrow();

    await flushPromises();
    expect(wrapper.exists()).toBe(true);
    // Empty-cart branch rendered (own-template v-else-if="!cart.items.length").
    // CartEmptyState is the extracted empty-state child (its heading is
    // cartPage.cartEmpty); asserting the child rendered proves the branch was taken.
    expect(wrapper.findComponent(CartEmptyState).exists()).toBe(true);
    // …and no line items for an empty cart.
    expect(wrapper.findAllComponents(CartLineItem).length).toBe(0);
  });

  // ── (2) non-empty cart ────────────────────────────────────────────────────
  // Seeds one real cart line so the main order panel renders: the item v-for
  // (CartLineItem), the delivery-pricing / ETA / wallet / loyalty computeds, the
  // order summary + CTA, and the guest sign-in wall — the own-template paths that
  // only run with a non-empty cart. Fulfillment stays on the default ('', NOT
  // delivery), so the delivery-map step / Leaflet is never touched.
  it("mounts a non-empty cart (order panel + line item) without a crash", async () => {
    seedOrderableTenant();
    const cart = useCartStore();
    cart.add({ slug: "burger", name: "Burger", price: 50, qty: 2, currency: "MAD" });
    expect(cart.items.length).toBe(1); // sanity: the seed took

    expect(() => {
      wrapper = mountCart();
    }).not.toThrow();

    await flushPromises();
    expect(wrapper.exists()).toBe(true);
    // The item v-for ran over the seeded cart.
    expect(wrapper.findAllComponents(CartLineItem).length).toBe(1);
    // Guest COD (hardening): the guest cash panel renders instead of the
    // old sign-in wall (proves the non-empty main branch rendered).
    expect(wrapper.text()).toContain("cartPage.guestCodTitle");
    expect(wrapper.text()).not.toContain("cartPage.orderAuthRequired");
  });
});

// ── H3: a rejected cart line must be actionable ─────────────────────────────
// The place-order endpoints reject unorderable lines as
// { code: "items_unavailable", slugs: [...] } (the WhatsApp / checkout-intent endpoints use
// `unavailable_slugs`). Cart.vue used to read only the latter, so the red "Unavailable items…
// Remove" block was unreachable and the customer got a generic error.
describe("Cart — items_unavailable rejection (H3)", () => {
  let wrapper;

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });

  const mountWithBurger = async () => {
    seedOrderableTenant();
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
  };

  const rejection = (data) => ({ response: { status: 400, data } });

  it("reads the place-order `slugs` field, names the line (not the slug) and shows the Remove block", async () => {
    await mountWithBurger();

    const msg = wrapper.vm.mapOrderApiError(rejection({ code: "items_unavailable", slugs: ["burger"] }));
    await flushPromises();

    // The error text names the cart line, never the raw slug.
    expect(msg).toBe('cartPage.itemsUnavailable({"items":"Burger"})');
    expect(wrapper.vm.unavailableSlugs).toEqual(["burger"]);
    // The (previously unreachable) red block renders with the line name + a Remove button.
    expect(wrapper.text()).toContain('cartPage.unavailableItemsDetected({"items":"Burger"})');
    expect(wrapper.text()).toContain("cartPage.removeUnavailableItems");
  });

  it("still honours the legacy `unavailable_slugs` field (WhatsApp / checkout-intent)", async () => {
    await mountWithBurger();
    wrapper.vm.mapOrderApiError(rejection({ code: "items_unavailable", unavailable_slugs: ["burger"] }));
    expect(wrapper.vm.unavailableSlugs).toEqual(["burger"]);
  });

  it("Remove drops exactly the rejected line from the cart and clears the block", async () => {
    await mountWithBurger();
    const cart = useCartStore();
    cart.add({ slug: "fries", name: "Fries", price: 20, qty: 1, currency: "MAD" });
    await flushPromises();
    wrapper.vm.mapOrderApiError(rejection({ code: "items_unavailable", slugs: ["burger"] }));
    await flushPromises();

    const removeBtn = wrapper.findAll("button").find((b) => b.text().includes("cartPage.removeUnavailableItems"));
    expect(removeBtn).toBeTruthy();
    await removeBtn.trigger("click");
    await flushPromises();

    expect(cart.items.map((i) => i.slug)).toEqual(["fries"]);
    expect(wrapper.vm.unavailableSlugs).toEqual([]);
  });

  it("lowering a quantity lapses a stale rejection so the customer can retry", async () => {
    await mountWithBurger();
    const cart = useCartStore();
    cart.increment(cart.items[0].key); // 2 → so a decrement below is a real edit
    await flushPromises();
    wrapper.vm.mapOrderApiError(rejection({ code: "items_unavailable", slugs: ["burger"] }));
    expect(wrapper.vm.unavailableSlugs).toEqual(["burger"]);

    cart.decrement(cart.items[0].key);
    await flushPromises();
    expect(wrapper.vm.unavailableSlugs).toEqual([]);
  });

  it("re-syncs the stale wallet balance on a 402 wallet_insufficient", async () => {
    await mountWithBurger();
    const customerStore = useCustomerStore();
    const spy = vi.spyOn(customerStore, "fetchCustomer");
    const msg = wrapper.vm.mapOrderApiError(rejection({ code: "wallet_insufficient" }));
    expect(msg).toBe("cartPage.walletInsufficientError");
    expect(spy).toHaveBeenCalledWith(true);
  });
});

// ── M1: "Cash on handover" + "Schedule for later" ────────────────────────────
// The server honours cash only for IMMEDIATE orders; a scheduled order silently falls back
// to the wallet. The cart must not promise cash while scheduling.
describe("Cart — cash on handover vs scheduled order (M1)", () => {
  let wrapper;

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });

  it("hides the cash option, explains why, and pays from the wallet while scheduling", async () => {
    seedOrderableTenant();
    useCustomerStore().setCustomer({ id: 1, name: "Ali", wallet_balance: "500.00" });
    // P0 truth: wallet rail is fail-closed; this M1 pin is the licence-ON world.
    useCustomerStore().platform = { wallet_real_money_enabled: true };
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    _routes["/order-eligibility/"] = { data: { cod_eligible: true } };
    wrapper = mountCart();
    await flushPromises();

    wrapper.vm.fulfillmentType = "pickup";
    wrapper.vm.paymentMethod = "cash";
    await flushPromises();

    // Immediate order: cash is offered and chosen.
    expect(wrapper.vm.codChosen).toBe(true);
    expect(wrapper.text()).toContain("cartPage.payMethodCash");
    expect(wrapper.vm.buildPayload().payment_method).toBe("cash");

    // Schedule for later: cash is neither offered nor chosen; the wallet is charged.
    wrapper.vm.scheduleEnabled = true;
    await flushPromises();
    expect(wrapper.vm.codChosen).toBe(false);
    expect(wrapper.text()).not.toContain("cartPage.payMethodCash");
    expect(wrapper.text()).not.toContain("cartPage.payCashOnHandoverTitle");
    expect(wrapper.text()).toContain("cartPage.cashNotForScheduled");
    const payload = wrapper.vm.buildPayload();
    expect(payload.payment_method).toBeUndefined();
    expect(payload.use_wallet).toBe(true);

    // Back to ASAP: the customer's cash choice is restored.
    wrapper.vm.scheduleEnabled = false;
    await flushPromises();
    expect(wrapper.vm.codChosen).toBe(true);
  });
});

// ── M8 / L6 / L14: the cart must quote what checkout charges and credits ─────
describe("Cart — checkout preview parity (auto promo, points, replay)", () => {
  let wrapper;

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
    api.post.mockImplementation(() => Promise.resolve({ data: {} }));
  });

  const LUNCH_10 = { name: "Lunch 10%", promo_type: "percentage", discount_value: "10.00", min_order_amount: "50.00" };

  // A signed-in pickup customer with a 100 MAD cart. Tip defaults to 0%
  // (explicit opt-in), so the charge is 100 - promo.
  const mountPickup = async ({ wallet = "105.00", price = 100, customer = {} } = {}) => {
    seedOrderableTenant();
    useCustomerStore().setCustomer({ id: 1, name: "Ali", wallet_balance: wallet, ...customer });
    useCustomerStore().platform = { wallet_real_money_enabled: true }; // licence-ON pin
    useCartStore().add({ slug: "burger", name: "Burger", price, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    wrapper.vm.fulfillmentType = "pickup";
    await flushPromises();
  };

  it("previews the auto-applied promo and wallet-gates on the discounted total (M8)", async () => {
    _routes["/promo-code-check/?auto=1"] = { data: { auto_promos: [LUNCH_10] } };
    await mountPickup({ wallet: "105.00" });

    expect(api.get).toHaveBeenCalledWith("/promo-code-check/?auto=1");
    const summary = wrapper.findComponent(CartOrderSummary);
    expect(summary.props("promoDiscount")).toBe(10);
    expect(summary.props("promoLabel")).toBe("Lunch 10%");
    expect(wrapper.vm.orderGrandTotal).toBe(90);
    // 105 covers the real 90 charge.
    expect(wrapper.vm.prepayShortfall).toBe(false);
    expect(wrapper.vm.validateForm()).toBe(true);
    // No code entered → no promo_code sent; the server auto-applies the same promo.
    expect(wrapper.vm.buildPayload().promo_code).toBeUndefined();
  });

  it("skips an auto promo whose minimum the cart doesn't reach", async () => {
    _routes["/promo-code-check/?auto=1"] = { data: { auto_promos: [LUNCH_10] } };
    await mountPickup({ price: 40 });
    expect(wrapper.vm.promoDiscount).toBe(0);
    expect(wrapper.findComponent(CartOrderSummary).props("promoLabel")).toBe("");
  });

  it("a typed code REPLACES the auto promo (server rule) and says when that costs more", async () => {
    _routes["/promo-code-check/?auto=1"] = { data: { auto_promos: [LUNCH_10] } };
    await mountPickup({ wallet: "500.00" });

    wrapper.vm.promoCode = "SAVE5";
    wrapper.vm.promoApplied = { name: "Save 5", promo_type: "fixed", discount_value: "5.00", min_order_amount: "0.00" };
    await flushPromises();

    expect(wrapper.vm.promoDiscount).toBe(5); // the code's, not max(code, auto)
    expect(wrapper.findComponent(CartOrderSummary).props("promoLabel")).toBe("Save 5");
    expect(wrapper.vm.orderGrandTotal).toBe(95);
    expect(wrapper.text()).toContain('cartPage.promoReplacesAuto({"name":"Lunch 10%"})');
    expect(wrapper.vm.buildPayload().promo_code).toBe("SAVE5");
  });

  it("projects points with the tier multiplier and the first-order bonus (L6)", async () => {
    _routes["/customer/loyalty/config/"] = {
      data: {
        enabled: true, points_per_unit: 10, redeem_threshold: 100, points_value: "0.0100",
        tier_enabled: true, tier_silver_threshold: 500, tier_gold_threshold: 2000,
        tier_silver_multiplier: "1.50", tier_gold_multiplier: "2.00",
        first_order_bonus_points: 50, first_order_bonus_eligible: true,
      },
    };
    await mountPickup({ customer: { lifetime_loyalty_points: 600, loyalty_points: 0 } });

    // floor(100 × 10 × 1.5) + 50 — not the old floor(100 × 10).
    expect(wrapper.vm.loyaltyEarnProjection).toBe(1550);
    expect(wrapper.text()).toContain('cartPage.loyaltyEarnProjection({"points":1550})');
  });

  it("announces a replayed order as already placed, not as a new one (L14)", async () => {
    await mountPickup({ wallet: "500.00" });
    const toast = useToastStore();
    const show = vi.spyOn(toast, "show");
    api.post.mockImplementation((url) =>
      Promise.resolve(
        String(url).includes("/place-order/")
          ? { data: { order_number: "ORD-AAA111", total: "110.00", idempotent_replay: true } }
          : { data: {} },
      ),
    );

    await wrapper.vm.placeInAppOrder();
    await flushPromises();

    expect(show).toHaveBeenCalledWith("cartPage_order.orderAlreadyPlaced", "info");
    expect(show).not.toHaveBeenCalledWith("cartPage_order.placeOrderSuccess", "success");
    // Same cart as the key was minted for, so the replayed order IS this cart's — it's done.
    expect(useCartStore().items).toHaveLength(0);
  });

  it("lost response, then an edit: replays the EARLIER order, says the edits weren't added, keeps the cart (L14)", async () => {
    await mountPickup({ wallet: "500.00" });
    const cart = useCartStore();
    const show = vi.spyOn(useToastStore(), "show");
    const placeCalls = () => api.post.mock.calls.filter(([url]) => String(url).includes("/place-order/"));
    let attempt = 0;
    api.post.mockImplementation((url) => {
      if (!String(url).includes("/place-order/")) return Promise.resolve({ data: {} });
      attempt += 1;
      // 1st: the order IS placed server-side but the response is lost. 2nd: the server replays it.
      return attempt === 1
        ? Promise.reject(new Error("Network Error"))
        : Promise.resolve({ data: { order_number: "ORD-OLD111", total: "110.00", idempotent_replay: true } });
    });

    await wrapper.vm.placeInAppOrder();
    await flushPromises();
    cart.increment(cart.items[0].key); // the customer edits the cart before retrying
    await flushPromises();
    await wrapper.vm.placeInAppOrder();
    await flushPromises();

    // Same key → no second order / charge.
    expect(placeCalls()).toHaveLength(2);
    expect(placeCalls()[1][1].idempotency_key).toBe(placeCalls()[0][1].idempotency_key);
    expect(show).toHaveBeenCalledWith("cartPage_order.orderAlreadyPlacedEditsKept", "warning", 9000);
    expect(show).not.toHaveBeenCalledWith("cartPage_order.placeOrderSuccess", "success");
    // The edited cart is kept (not cleared, not recorded as that order).
    expect(cart.items).toHaveLength(1);
    expect(cart.items[0].qty).toBe(2);
  });

  // Tip is explicit opt-in (hardening): labelled optional, default 0%.
  it("tip row reads 'Tip (optional)' and 0% is the pre-selected default", async () => {
    await mountPickup({ wallet: "500.00" });

    expect(wrapper.text()).toContain("cartPage.tipLabelOptional");
    expect(wrapper.vm.tipPercent).toBe(0);
    expect(wrapper.vm.tipAmount).toBe(0);
    const zeroBtn = wrapper.findAll("button").find((b) => b.text().trim() === "0%");
    expect(zeroBtn).toBeTruthy();
    expect(zeroBtn.attributes("aria-pressed")).toBe("true");
  });

  it("auto promo is visible with an opt-out that restores the full total", async () => {
    _routes["/promo-code-check/?auto=1"] = { data: { auto_promos: [LUNCH_10] } };
    await mountPickup({ wallet: "500.00" });
    expect(wrapper.find("[data-testid='auto-promo-banner']").exists()).toBe(true);
    expect(wrapper.text()).toContain("cartPage.autoPromoApplied");
    expect(wrapper.vm.promoDiscount).toBe(10);
    wrapper.vm.promoOptOut = true;
    await flushPromises();
    expect(wrapper.vm.promoDiscount).toBe(0);
    expect(wrapper.vm.orderGrandTotal).toBe(100);
    expect(wrapper.vm.buildPayload().promo_opt_out).toBe(true);
    expect(wrapper.text()).toContain("cartPage.autoPromoRestore");
  });
});

// ── Run 8 S2-C: C-03, C-06, C-07, C-13, C-21 ──────────────────────────────
// Cart.vue fixes for the Run 8 Lane C gap list (cart slice only):
//  - C-03: RTL toggle knobs carry `rtl:-translate-x-4` (express + wallet).
//  - C-06: startCheckout never surfaces raw backend `detail` (Cart.vue:2303
//    was `data.detail || t('cartPage.checkoutNotConfigured')`).
//  - C-07: mapOrderApiError(err, fallback) — the contextual fallback now wins
//    over the internal generic on unmapped errors.
//  - C-13: every `aria-describedby` is conditional on its error being present.
//  - C-21: disclosure chevrons carry `rtl:scale-x-[-1]`.
describe("Cart — Run 8 S2-C (C-03, C-06, C-07, C-13, C-21)", () => {
  let wrapper;

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
    api.post.mockImplementation(() => Promise.resolve({ data: {} }));
  });

  const rejection = (data) => ({ response: { status: 400, data } });

  const mountWithBurger = async () => {
    seedOrderableTenant();
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
  };

  // Signed-in pickup customer with a 100 MAD cart and a 500 MAD wallet, so
  // validateForm() passes (same shape as the M8 mountPickup helper above).
  // `whatsapp: true` additionally seeds the WhatsApp-ordering entitlement the
  // cart store's `canWhatsapp` gate reads (the codebase pattern — OwnerHome /
  // StepBrand / StepPublish all use `tenant.entitlements?.can_whatsapp_order`).
  const mountCheckout = async ({ wallet = "500.00", whatsapp = false } = {}) => {
    if (whatsapp) {
      useTenantStore().meta = {
        plan: { can_checkout: true, currency: "MAD" },
        profile: { whatsapp_number: "+212600000000" },
        entitlements: { can_whatsapp_order: true },
      };
    } else {
      seedOrderableTenant();
    }
    // Production sets the cart gates in fetchMeta -> syncCartEntitlements();
    // a direct meta assignment never fires it, so sync explicitly here.
    useTenantStore().syncCartEntitlements();
    useCustomerStore().setCustomer({ id: 1, name: "Ali", wallet_balance: wallet });
    useCustomerStore().platform = { wallet_real_money_enabled: true }; // licence-ON pin
    useCartStore().add({ slug: "burger", name: "Burger", price: 100, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    wrapper.vm.fulfillmentType = "pickup";
    await flushPromises();
  };

  // Signed-in customer on the delivery form (no wallet — the wallet switch is
  // not under test here).
  const mountDelivery = async () => {
    seedOrderableTenant();
    useCustomerStore().setCustomer({ id: 1, name: "Ali", wallet_balance: "0.00" });
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    wrapper.vm.fulfillmentType = "delivery";
    await flushPromises();
  };

  // ── C-07: contextual fallback ───────────────────────────────────────────
  it("returns the passed contextual fallback for an unmapped error (checkout call site)", async () => {
    await mountWithBurger();
    expect(
      wrapper.vm.mapOrderApiError(rejection({ code: "bogus_code_xyz" }), "cartPage.unableToStartCheckout")
    ).toBe("cartPage.unableToStartCheckout");
  });

  it("returns the passed contextual fallback for an unmapped error (WhatsApp call site)", async () => {
    await mountWithBurger();
    expect(
      wrapper.vm.mapOrderApiError(rejection({ code: "bogus_code_xyz" }), "cartPage.unableToPrepareWhatsAppOrder")
    ).toBe("cartPage.unableToPrepareWhatsAppOrder");
  });

  it("returns the passed contextual fallback for an unmapped error (place-order call site)", async () => {
    await mountWithBurger();
    expect(
      wrapper.vm.mapOrderApiError(rejection({ code: "bogus_code_xyz" }), "cartPage_order.placeOrderError")
    ).toBe("cartPage_order.placeOrderError");
  });

  it("still returns the internal generic when no fallback is passed", async () => {
    await mountWithBurger();
    expect(wrapper.vm.mapOrderApiError(rejection({ code: "bogus_code_xyz" }))).toBe(
      "cartPage.genericCheckoutError"
    );
  });

  it("a mapped code still wins over the passed fallback", async () => {
    await mountWithBurger();
    expect(
      wrapper.vm.mapOrderApiError(rejection({ code: "restaurant_closed" }), "cartPage.unableToStartCheckout")
    ).toBe("cartPage.restaurantCurrentlyClosed");
  });

  it("startCheckout surfaces its contextual fallback on an unmapped rejection", async () => {
    await mountCheckout();
    expect(useCartStore().canCheckout).toBe(true); // precondition: the CTA gate
    const show = vi.spyOn(useToastStore(), "show");
    api.post.mockImplementation((url) =>
      String(url).includes("/checkout-intent/")
        ? Promise.reject(rejection({ code: "bogus_code_xyz" }))
        : Promise.resolve({ data: {} })
    );

    await wrapper.vm.startCheckout();
    await flushPromises();

    expect(wrapper.vm.checkoutError).toBe("cartPage.unableToStartCheckout");
    expect(show).toHaveBeenCalledWith("cartPage.unableToStartCheckout", "error");
  });

  it("openWhatsApp surfaces its contextual fallback on an unmapped rejection", async () => {
    await mountCheckout({ whatsapp: true });
    expect(useCartStore().canWhatsapp).toBe(true); // precondition: the handoff gate
    const show = vi.spyOn(useToastStore(), "show");
    api.post.mockImplementation((url) =>
      String(url).includes("/order-handoff/")
        ? Promise.reject(rejection({ code: "bogus_code_xyz" }))
        : Promise.resolve({ data: {} })
    );

    await wrapper.vm.openWhatsApp();
    await flushPromises();

    expect(wrapper.vm.handoffError).toBe("cartPage.unableToPrepareWhatsAppOrder");
    expect(show).toHaveBeenCalledWith("cartPage.unableToPrepareWhatsAppOrder", "error");
  });

  it("openWhatsApp pre-opens the tab synchronously and navigates it (popup-blocker safe)", async () => {
    await mountCheckout({ whatsapp: true });
    const tab = { closed: false, opener: {}, location: { href: "" }, close: vi.fn() };
    const openSpy = vi.spyOn(window, "open").mockReturnValue(tab);
    let payload = null;
    api.post.mockImplementation((url, body) => {
      if (String(url).includes("/order-handoff/")) {
        payload = body;
        // The blank tab must already exist before the await resolves.
        expect(openSpy).toHaveBeenCalledWith("", "_blank");
        return Promise.resolve({ data: { url: "https://wa.me/212600000000?text=hi" } });
      }
      return Promise.resolve({ data: {} });
    });
    await wrapper.vm.openWhatsApp();
    await flushPromises();
    expect(tab.location.href).toBe("https://wa.me/212600000000?text=hi");
    expect(tab.opener).toBeNull();
    expect(payload.locale).toBe("fr");
    openSpy.mockRestore();
  });

  it("openWhatsApp closes the pre-opened tab on handoff failure", async () => {
    await mountCheckout({ whatsapp: true });
    const tab = { closed: false, opener: {}, location: { href: "" }, close: vi.fn() };
    const openSpy = vi.spyOn(window, "open").mockReturnValue(tab);
    api.post.mockImplementation((url) =>
      String(url).includes("/order-handoff/")
        ? Promise.reject(rejection({ code: "bogus_code_xyz" }))
        : Promise.resolve({ data: {} })
    );
    await wrapper.vm.openWhatsApp();
    await flushPromises();
    expect(tab.close).toHaveBeenCalled();
    expect(tab.location.href).toBe("");
    openSpy.mockRestore();
  });

  it("placeInAppOrder surfaces its contextual fallback on an unmapped rejection", async () => {
    await mountCheckout();
    const show = vi.spyOn(useToastStore(), "show");
    api.post.mockImplementation((url) =>
      String(url).includes("/place-order/")
        ? Promise.reject(rejection({ code: "bogus_code_xyz" }))
        : Promise.resolve({ data: {} })
    );

    await wrapper.vm.placeInAppOrder();
    await flushPromises();

    expect(wrapper.vm.placeOrderError).toBe("cartPage_order.placeOrderError");
    expect(show).toHaveBeenCalledWith("cartPage_order.placeOrderError", "error");
  });

  // ── C-06: raw backend detail never reaches the customer ────────────────
  it("startCheckout shows the localized generic, never raw detail, for an unmapped code", async () => {
    await mountCheckout();
    const show = vi.spyOn(useToastStore(), "show");
    const RAW = "Stripe account not connected for this tenant";
    api.post.mockImplementation((url) =>
      String(url).includes("/checkout-intent/")
        ? Promise.resolve({ data: { code: "bogus_code_xyz", detail: RAW } })
        : Promise.resolve({ data: {} })
    );

    await wrapper.vm.startCheckout();
    await flushPromises();

    expect(wrapper.vm.checkoutError).toBe("cartPage.checkoutNotConfigured");
    expect(show).toHaveBeenCalledWith("cartPage.checkoutNotConfigured", "info");
    expect(wrapper.vm.checkoutError).not.toContain("Stripe");
    expect(wrapper.text()).not.toContain(RAW);
  });

  it("startCheckout maps a known backend code to its localized message", async () => {
    await mountCheckout();
    api.post.mockImplementation((url) =>
      String(url).includes("/checkout-intent/")
        ? Promise.resolve({ data: { code: "restaurant_closed", detail: "Restaurant is closed right now" } })
        : Promise.resolve({ data: {} })
    );

    await wrapper.vm.startCheckout();
    await flushPromises();

    expect(wrapper.vm.checkoutError).toBe("cartPage.restaurantCurrentlyClosed");
    expect(wrapper.text()).not.toContain("Restaurant is closed right now");
  });

  it("startCheckout falls back to the localized generic when there is no code at all", async () => {
    await mountCheckout();
    api.post.mockImplementation((url) =>
      String(url).includes("/checkout-intent/")
        ? Promise.resolve({ data: { detail: "Something backend-y" } })
        : Promise.resolve({ data: {} })
    );

    await wrapper.vm.startCheckout();
    await flushPromises();

    expect(wrapper.vm.checkoutError).toBe("cartPage.checkoutNotConfigured");
    expect(wrapper.text()).not.toContain("Something backend-y");
  });

  // ── C-13: no dangling aria-describedby ──────────────────────────────────
  it("location button has no dangling aria-describedby until the GPS error exists", async () => {
    await mountDelivery();
    const locationButton = () =>
      wrapper.findAll("button").find((b) => b.text().includes("cartPage.useCurrentLocation"));
    expect(locationButton().exists()).toBe(true);
    expect(locationButton().attributes("aria-describedby")).toBeUndefined();
    expect(wrapper.find("#cart-location-error").exists()).toBe(false);

    wrapper.vm.locationError = "cartPage.unableToReadGps";
    await flushPromises();

    expect(locationButton().attributes("aria-describedby")).toBe("cart-location-error");
    expect(wrapper.find("#cart-location-error").exists()).toBe(true);
  });

  it("address textarea has no dangling aria-describedby until its field error exists", async () => {
    await mountDelivery();
    const addressArea = () =>
      wrapper.find('textarea[placeholder="cartPage.deliveryAddressPlaceholder"]');
    expect(addressArea().exists()).toBe(true);
    expect(addressArea().attributes("aria-describedby")).toBeUndefined();
    expect(wrapper.find("#cart-address-error").exists()).toBe(false);

    wrapper.vm.fieldErrors = { delivery_address: "cartPage.deliveryAddressRequiredError" };
    await flushPromises();

    expect(addressArea().attributes("aria-describedby")).toBe("cart-address-error");
    expect(wrapper.find("#cart-address-error").exists()).toBe(true);
  });

  it("map-URL, latitude and longitude inputs link their errors only when present", async () => {
    await mountDelivery();
    const mapInput = () => wrapper.find('input[placeholder="https://maps.google.com/..."]');
    expect(mapInput().exists()).toBe(true);
    expect(mapInput().attributes("aria-describedby")).toBeUndefined();

    wrapper.vm.fieldErrors = { delivery_location_url: "cartPage.provideMapLinkOrCurrentLocation" };
    await flushPromises();
    expect(mapInput().attributes("aria-describedby")).toBe("cart-map-url-error");
    expect(wrapper.find("#cart-map-url-error").exists()).toBe(true);

    // Lat/lng live behind the collapsed advanced toggle.
    wrapper.vm.locationAdvancedOpen = true;
    await flushPromises();
    const latInput = () => wrapper.find('input[placeholder="33.5731"]');
    const lngInput = () => wrapper.find('input[placeholder="-7.5898"]');
    expect(latInput().exists()).toBe(true);
    expect(lngInput().exists()).toBe(true);
    expect(latInput().attributes("aria-describedby")).toBeUndefined();
    expect(lngInput().attributes("aria-describedby")).toBeUndefined();

    wrapper.vm.fieldErrors = { delivery_lat: "x", delivery_lng: "y" };
    await flushPromises();
    expect(latInput().attributes("aria-describedby")).toBe("cart-lat-error");
    expect(lngInput().attributes("aria-describedby")).toBe("cart-lng-error");
  });

  // ── C-21: RTL-mirrored disclosure chevrons ──────────────────────────────
  it("location-options and advanced-location chevrons carry the RTL mirror class", async () => {
    await mountDelivery();
    // The advanced toggle is always rendered inside the delivery form.
    const advancedButton = () =>
      wrapper.findAll("button").find((b) => b.text().includes("cartPage.latitudeOptional"));
    expect(advancedButton().exists()).toBe(true);
    expect(advancedButton().find("span").classes()).toContain("rtl:scale-x-[-1]");

    // The "more location options" toggle appears once a pin/URL is set.
    wrapper.vm.deliveryLocationUrl = "https://maps.google.com/?q=33.5,-7.5";
    await flushPromises();
    const moreButton = () =>
      wrapper.findAll("button").find((b) => b.text().includes("cartPage.moreLocationOptions"));
    expect(moreButton().exists()).toBe(true);
    expect(moreButton().find("span").classes()).toContain("rtl:scale-x-[-1]");
  });

  // ── C-03: RTL toggle knobs ───────────────────────────────────────────────
  it("express-checkout knob mirrors its slide in RTL", async () => {
    await mountDelivery();
    const knob = () =>
      wrapper.find('button[aria-label="cartPage.expressCheckoutTitle"]').find("span");
    expect(knob().exists()).toBe(true);

    wrapper.vm.expressCheckout = false;
    await flushPromises();
    expect(knob().classes()).toContain("translate-x-[1px]");
    expect(knob().classes()).toContain("rtl:-translate-x-[1px]");

    wrapper.vm.expressCheckout = true;
    await flushPromises();
    expect(knob().classes()).toContain("translate-x-5");
    expect(knob().classes()).toContain("rtl:-translate-x-5");
  });

  it("wallet knob mirrors its slide in RTL", async () => {
    // No fulfillment chosen yet, so requiresPrepay is false and the wallet
    // opt-in block (with the switch) renders for a customer with credits.
    seedOrderableTenant();
    useCustomerStore().setCustomer({ id: 1, name: "Ali", wallet_balance: "500.00" });
    useCustomerStore().platform = { wallet_real_money_enabled: true }; // licence-ON pin
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();

    const knob = () =>
      wrapper.find('button[aria-label="cartPage.payWithCredits"]').find("span");
    expect(knob().exists()).toBe(true);

    wrapper.vm.useWallet = false;
    await flushPromises();
    expect(knob().classes()).toContain("translate-x-[1px]");
    expect(knob().classes()).toContain("rtl:-translate-x-[1px]");

    wrapper.vm.useWallet = true;
    await flushPromises();
    expect(knob().classes()).toContain("translate-x-5");
    expect(knob().classes()).toContain("rtl:-translate-x-5");
  });
});

describe("Cart — guest COD hardening", () => {
  let wrapper;
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });
  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });

  const mountGuest = async ({ price = 80, profile = {} } = {}) => {
    useTenantStore().meta = {
      plan: { can_checkout: true, currency: "MAD" },
      profile: { guest_cod_enabled: true, guest_cod_max_total: "300.00", delivery_enabled: true, ...profile },
    };
    _routes["/order-eligibility/"] = { data: { cod_eligible: false, guest_cod_enabled: true, guest_cod_max_total: "300.00" } };
    useCartStore().add({ slug: "tagine", name: "Tagine", price, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
  };

  it("guest sees COD panel, no auth wall, and payload carries guest_cod + contact", async () => {
    await mountGuest();
    expect(wrapper.find("[data-testid='guest-cod-panel']").exists()).toBe(true);
    expect(wrapper.vm.guestMode).toBe(true);
    wrapper.vm.fulfillmentType = "delivery";
    const cart = useCartStore();
    cart.setCustomerName("Yassine");
    cart.setCustomerPhone("+212612345678");
    wrapper.vm.deliveryAddress = "Rue 1, Tanger";
    wrapper.vm.deliveryLandmark = "Near the mosque";
    await flushPromises();
    expect(wrapper.find("[data-testid='guest-cod-payment']").exists()).toBe(true);
    expect(wrapper.vm.codChosen).toBe(true);
    expect(wrapper.vm.prepayShortfall).toBe(false);
    expect(wrapper.vm.validateForm()).toBe(true);
    const payload = wrapper.vm.buildPayload();
    expect(payload.guest_cod).toBe(true);
    expect(payload.payment_method).toBe("cash");
    expect(payload.customer_name).toBe("Yassine");
    expect(payload.customer_phone).toBe("+212612345678");
    expect(payload.use_wallet).toBeUndefined();
    expect(payload.scheduled_for).toBeUndefined();
  });

  it("guest validation requires name/phone and address+pin-or-landmark", async () => {
    await mountGuest();
    wrapper.vm.fulfillmentType = "delivery";
    await flushPromises();
    expect(wrapper.vm.validateForm()).toBe(false);
    expect(wrapper.vm.fieldErrors.customer_name).toBeTruthy();
    expect(wrapper.vm.fieldErrors.customer_phone).toBeTruthy();
    expect(wrapper.vm.fieldErrors.delivery_address).toBeTruthy();
    expect(wrapper.vm.fieldErrors.delivery_location_url).toBe("cartPage.pinRequiredError");
  });

  it("guest cap blocks an over-limit cart", async () => {
    await mountGuest({ price: 350 });
    wrapper.vm.fulfillmentType = "pickup";
    const cart = useCartStore();
    cart.setCustomerName("Yassine");
    cart.setCustomerPhone("+212612345678");
    await flushPromises();
    expect(wrapper.vm.validateForm()).toBe(false);
  });

  it("guest COD disabled falls back to the sign-in wall", async () => {
    useTenantStore().meta = {
      plan: { can_checkout: true, currency: "MAD" },
      profile: { guest_cod_enabled: false },
    };
    _routes["/order-eligibility/"] = { data: { cod_eligible: false, guest_cod_enabled: false, guest_cod_max_total: "300.00" } };
    useCartStore().add({ slug: "tagine", name: "Tagine", price: 80, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    expect(wrapper.vm.guestMode).toBe(false);
    expect(wrapper.text()).toContain("cartPage.orderAuthRequired");
  });

  it("saved addresses refetch once auth resolves", async () => {
    await mountGuest();
    _routes["/customer/addresses/"] = { data: [{ id: 1, label: "Home", address: "Rue 1" }] };
    useCustomerStore().setCustomer({ id: 9, name: "Ali", wallet_balance: "0.00" });
    await flushPromises();
    await flushPromises();
    expect(api.get).toHaveBeenCalledWith("/customer/addresses/");
    expect(wrapper.vm.savedAddresses).toHaveLength(1);
  });
});

// A7: public cart silent dead end when WhatsApp is the only channel but
// cannot be reached (entitlement off, or no resolvable number -> backend
// contact_missing only after the whole form). Banner up front + call
// fallback when a number is known; normal carts never see it.
describe("Cart \u2014 A7 no-order-channel banner", () => {
  let wrapper;
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });
  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });
  const seed = (meta, item = { slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" }) => {
    useTenantStore().meta = meta;
    useTenantStore().syncCartEntitlements();
    useCartStore().add(item);
  };
  const banner = () => wrapper.find('[data-testid="cart-no-order-channel"]');

  it("menu-only tenant with no WhatsApp/phone number: banner, no call link", async () => {
    seed({ plan: { can_checkout: false, currency: "MAD" }, profile: { menu_only_mode: true } });
    expect(useCartStore().canWhatsapp).toBe(true); // entitlement on; number missing
    wrapper = mountCart();
    await flushPromises();
    expect(banner().exists()).toBe(true);
    expect(wrapper.text()).toContain("cartPage.noOrderChannelTitle");
    expect(wrapper.find('[data-testid="cart-call-business"]').exists()).toBe(false);
  });

  it("menu-only tenant with a resolvable number: no banner", async () => {
    seed({
      plan: { can_checkout: false, currency: "MAD" },
      profile: { menu_only_mode: true, whatsapp: "0612345678" },
    });
    wrapper = mountCart();
    await flushPromises();
    expect(banner().exists()).toBe(false);
  });

  it("quote cart with WhatsApp entitlement off: banner + tel: call fallback", async () => {
    seed(
      {
        plan: { can_checkout: true, currency: "MAD" },
        profile: { phone: "+212612345678" },
        entitlements: { can_checkout: true, can_whatsapp_order: false, ordering_mode: "checkout" },
      },
      { slug: "devis", name: "Devis", price: 0, qty: 1, currency: "MAD", price_visibility: "on_request" }
    );
    expect(useCartStore().canWhatsapp).toBe(false);
    wrapper = mountCart();
    await flushPromises();
    expect(banner().exists()).toBe(true);
    const call = wrapper.find('[data-testid="cart-call-business"]');
    expect(call.exists()).toBe(true);
    expect(call.attributes("href")).toBe("tel:+212612345678");
  });

  it("normal checkout cart: no banner (place-order CTA exists)", async () => {
    seedOrderableTenant();
    useTenantStore().syncCartEntitlements();
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    expect(banner().exists()).toBe(false);
  });
});

describe("Cart -- P0 truth: wallet rail fails closed while OFF/unloaded", () => {
  let wrapper;
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });
  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });

  it("platform payload not loaded yet: wallet unavailable, method cash", async () => {
    seedOrderableTenant();
    useCustomerStore().setCustomer({ id: 1, name: "Ali", wallet_balance: "500.00" });
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    expect(useCustomerStore().platform).toBeNull();
    expect(wrapper.vm.walletUnavailable).toBe(true);
    expect(wrapper.vm.paymentMethod).toBe("cash");
    expect(wrapper.vm.canPayWithCredits).toBe(false);
  });

  it("explicit licence OFF: wallet unavailable, method cash", async () => {
    seedOrderableTenant();
    useCustomerStore().setCustomer({ id: 1, name: "Ali", wallet_balance: "500.00" });
    useCustomerStore().platform = { wallet_real_money_enabled: false };
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    expect(wrapper.vm.walletUnavailable).toBe(true);
    expect(wrapper.vm.paymentMethod).toBe("cash");
  });

  it("explicit licence ON: wallet rail available", async () => {
    seedOrderableTenant();
    useCustomerStore().setCustomer({ id: 1, name: "Ali", wallet_balance: "500.00" });
    useCustomerStore().platform = { wallet_real_money_enabled: true };
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    expect(wrapper.vm.walletUnavailable).toBe(false);
    expect(wrapper.vm.canPayWithCredits).toBe(true);
  });
});

describe("Cart -- P0-5 mixed priced+devis banner", () => {
  let wrapper;
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });
  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });

  it("mixed cart names the split; priced-only and devis-only do not", async () => {
    seedOrderableTenant();
    useTenantStore().syncCartEntitlements();
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    useCartStore().add({ slug: "devis", name: "Devis", price: 0, qty: 1, currency: "MAD", price_visibility: "on_request" });
    wrapper = mountCart();
    await flushPromises();
    const banner = wrapper.find('[data-testid="mixed-quote-banner"]');
    expect(banner.exists()).toBe(true);
    expect(banner.text()).toContain("cartPage.mixedQuoteBanner");
  });

  it("priced-only cart: no mixed banner", async () => {
    seedOrderableTenant();
    useTenantStore().syncCartEntitlements();
    useCartStore().add({ slug: "burger", name: "Burger", price: 50, qty: 1, currency: "MAD" });
    wrapper = mountCart();
    await flushPromises();
    expect(wrapper.find('[data-testid="mixed-quote-banner"]').exists()).toBe(false);
  });
});
