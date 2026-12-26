/**
 * Heavy59-A UI: OwnerInventory stock/threshold commits.
 * parseInt respelled "1e3"->1 / "5.9"->5 and huge values lost
 * precision; the 600ms debounce timers also survived unmount
 * (search debounce was cleared, stock/threshold were not), so a
 * patch could fire after leaving the screen / switching tenant.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatNumber: (v) => String(v),
    formatCurrency: (v) => String(v),
    currentLocale: { value: "en" },
  }),
}));

let _routes = {};
const _match = (url) => {
  const hit = Object.keys(_routes).find((frag) => url.includes(frag));
  return hit ? _routes[hit] : { data: {} };
};
vi.mock("../../lib/api", () => ({
  default: {
    get: vi.fn((url) => Promise.resolve(_match(url))),
    post: vi.fn(() => Promise.resolve({ data: {} })),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

import OwnerInventory from "../OwnerInventory.vue";
import api from "../../lib/api";

const mountInv = async () => {
  _routes = {
    "/dishes/": {
      data: [
        { id: 1, name: "Dish", is_published: true, is_available: true,
          stock_qty: 4, low_stock_threshold: 3, category_name: "Mains" },
      ],
    },
  };
  const wrapper = shallowMount(OwnerInventory, {
    global: { stubs: { Transition: { template: "<slot />" } } },
  });
  await flushPromises();
  return wrapper;
};

describe("OwnerInventory heavy59-A stock commit belt", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });
  afterEach(() => {
    vi.useRealTimers();
    _routes = {};
  });

  it("refuses respelled/fractional/huge stock values", async () => {
    const wrapper = await mountInv();
    vi.useFakeTimers();
    const input = wrapper.find("#inv-stock-1");
    expect(input.exists()).toBe(true);
    for (const bad of ["1e3", "5.9", "999999999999999999", "-2"]) {
      await input.setValue(bad);
      await input.trigger("change");
      await vi.advanceTimersByTimeAsync(1000);
      expect(api.patch, bad).not.toHaveBeenCalled();
    }
    wrapper.unmount();
  });

  it("debounced patch does not fire after unmount", async () => {
    const wrapper = await mountInv();
    vi.useFakeTimers();
    const input = wrapper.find("#inv-stock-1");
    await input.setValue("12");
    await input.trigger("change");
    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(1000);
    expect(api.patch).not.toHaveBeenCalled();
  });

  it("valid stock value still patches after debounce", async () => {
    const wrapper = await mountInv();
    vi.useFakeTimers();
    const input = wrapper.find("#inv-stock-1");
    await input.setValue("12");
    await input.trigger("change");
    await vi.advanceTimersByTimeAsync(700);
    expect(api.patch).toHaveBeenCalled();
    wrapper.unmount();
  });
});
