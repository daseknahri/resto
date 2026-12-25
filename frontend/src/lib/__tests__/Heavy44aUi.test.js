// Heavy44-A UI (25 Dec 2026) — fresh lanes not covered heavy<=43:
// 1. ReservationPage fetchAvailability: rapid date change, the slower
//    earlier response overwrote the new date's slots (full slot shown
//    open / open slot shown full), a stale failure set availabilityError
//    and blocked submit for the new date, and its finally cleared the
//    loading flag while the current fetch was still in flight.
// 2. OwnerCustomers loadCustomers: segment/sort/search resets and the
//    Load-more append raced — an out-of-order reset replaced the current
//    filter's list, and an append started under the old filter landed in
//    the new filter's list and corrupted currentOffset.
// 3. Activate resend block lives INSIDE the activation <form>: Enter in
//    the resend-email field implicit-submitted activation with the
//    expired token instead of resending; the resend error was not
//    field-associated (no aria-invalid/describedby, error had no id);
//    requestResend had no busy guard.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const deferreds = [];
const defer = () => new Promise((res, rej) => deferreds.push({ res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => defer()),
    post: vi.fn(() => defer()),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    currentLocale: { value: "en" },
  }),
}));
const { routeState } = vi.hoisted(() => ({
  routeState: { params: {}, query: { token: "expired-token" } },
}));
vi.mock("vue-router", () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(() => Promise.resolve()) }),
}));

import api from "../../lib/api";
import { useTenantStore } from "../../stores/tenant";
import { useActivationStore } from "../../stores/activation";
import ReservationPage from "../../pages/ReservationPage.vue";
import OwnerCustomers from "../../pages/OwnerCustomers.vue";
import Activate from "../../pages/Activate.vue";

const stubs = {
  AppIcon: { name: "AppIcon", props: ["name"], template: '<span class="app-icon" />' },
  RouterLink: { props: ["to"], template: "<a><slot /></a>" },
};
const btnByText = (w, text) => w.findAll("button").find((b) => b.text().includes(text));

beforeEach(() => {
  deferreds.length = 0;
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.get.mockImplementation(() => defer());
  api.post.mockImplementation(() => defer());
});

describe("heavy44-a ReservationPage availability stale overwrite", () => {
  const mountPage = () => {
    const tenant = useTenantStore();
    tenant.meta = {
      name: "Chez Test",
      slug: "chez-test",
      profile: { max_covers_per_slot: 20 },
    };
    return mount(ReservationPage, { global: { stubs } });
  };
  const pickDate = async (w, date) => {
    const input = w.find('input[type="date"]');
    await input.setValue(date); // VTU setValue fires input + change
  };

  it("slower earlier date response does not overwrite the new date's slots", async () => {
    const w = mountPage();
    await pickDate(w, "2026-12-26"); // fetch A (deferred 0)
    await pickDate(w, "2026-12-27"); // fetch B (deferred 1)
    expect(deferreds.length).toBe(2);
    // B (current date) resolves first: 19:00 full.
    deferreds[1].res({ data: { slots: [{ time: "19:00", full: true, available: 0 }] } });
    await flushPromises();
    expect(w.text()).toContain("reservationPage.slotFull");
    // A (stale date) resolves late: 19:00 open — must not relabel B.
    deferreds[0].res({ data: { slots: [{ time: "19:00", full: false, available: 9 }] } });
    await flushPromises();
    expect(w.text()).toContain("reservationPage.slotFull");
    const slotBtn = btnByText(w, "19:00");
    expect(slotBtn.attributes("disabled")).toBeDefined();
    w.unmount();
  });

  it("stale failure does not block submit or clear loading for the new date", async () => {
    const w = mountPage();
    await pickDate(w, "2026-12-26");
    await pickDate(w, "2026-12-27");
    deferreds[0].rej(new Error("slow failure")); // stale A fails
    await flushPromises();
    // No availability-unavailable banner for the current date, and the
    // loading indicator for B is still up.
    expect(w.text()).not.toContain("reservationPage.availabilityUnavailable");
    expect(w.find('[role="status"]').exists()).toBe(true);
    deferreds[1].res({ data: { slots: [] } });
    await flushPromises();
    expect(w.text()).not.toContain("reservationPage.availabilityUnavailable");
    w.unmount();
  });
});

describe("heavy44-a OwnerCustomers stale reset/append", () => {
  const cust = (id, name) => ({
    id, name, type: "guest", segment: "new", order_count: 1,
    total_spend: "10.00", avg_order_value: "10.00", currency: "MAD",
  });
  const page = (rows, hasMore = false) => ({
    data: { results: rows, has_more: hasMore, summary: { total: 9, new: 1, returning: 1, at_risk: 1 } },
  });

  it("out-of-order segment resets keep the latest filter's list", async () => {
    const w = mount(OwnerCustomers, { global: { stubs } });
    deferreds[0].res(page([cust(1, "Initial Irene")]));
    await flushPromises();
    await btnByText(w, "ownerCustomers.segmentNew").trigger("click"); // reset A
    await btnByText(w, "ownerCustomers.segmentReturning").trigger("click"); // reset B
    expect(deferreds.length).toBe(3);
    deferreds[2].res(page([cust(2, "Returning Rita")])); // B first
    await flushPromises();
    deferreds[1].res(page([cust(3, "Stale Sam")])); // A late
    await flushPromises();
    expect(w.text()).toContain("Returning Rita");
    expect(w.text()).not.toContain("Stale Sam");
    w.unmount();
  });

  it("load-more append from the old filter does not land in the new filter", async () => {
    const w = mount(OwnerCustomers, { global: { stubs } });
    deferreds[0].res(page([cust(1, "First Fiona")], true));
    await flushPromises();
    await btnByText(w, "ownerCustomers.loadMore").trigger("click"); // append (1)
    await btnByText(w, "ownerCustomers.segmentNew").trigger("click"); // reset (2)
    deferreds[2].res(page([cust(2, "New Nadia")], true));
    await flushPromises();
    deferreds[1].res(page([cust(3, "Old Omar")])); // stale append late
    await flushPromises();
    expect(w.text()).toContain("New Nadia");
    expect(w.text()).not.toContain("Old Omar");
    // Offset not corrupted: next load-more asks from 1 (Nadia only), not 2.
    await btnByText(w, "ownerCustomers.loadMore").trigger("click");
    const lastCall = api.get.mock.calls[api.get.mock.calls.length - 1];
    expect(lastCall[1].params.offset).toBe(1);
    expect(lastCall[1].params.segment).toBe("new");
    w.unmount();
  });
});

describe("heavy44-a Activate resend Enter / error association / double-submit", () => {
  const mountPage = () => {
    useActivationStore().$patch({ tokenExpiredOrUsed: true });
    return mount(Activate, { global: { stubs } });
  };

  it("Enter in the resend email resends instead of submitting activation", async () => {
    const w = mountPage();
    const input = w.find("#activate-resend-email-input");
    await input.setValue("owner@example.com");
    await input.trigger("keydown.enter");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post.mock.calls[0][0]).toBe("/resend-activation/");
    w.unmount();
  });

  it("resend while one is in flight does not post twice", async () => {
    const w = mountPage();
    const input = w.find("#activate-resend-email-input");
    await input.setValue("owner@example.com");
    const resendBtn = btnByText(w, "activateAccount.resendAction");
    await resendBtn.trigger("click");
    await input.trigger("keydown.enter");
    await resendBtn.trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    deferreds[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).toContain("activateAccount.resendConfirmation");
    w.unmount();
  });

  it("empty resend email error is field-associated", async () => {
    const w = mountPage();
    await btnByText(w, "activateAccount.resendAction").trigger("click");
    await flushPromises();
    const input = w.find("#activate-resend-email-input");
    expect(input.attributes("aria-invalid")).toBe("true");
    const describedby = input.attributes("aria-describedby");
    expect(describedby).toBeTruthy();
    const err = w.find(`#${describedby}`);
    expect(err.exists()).toBe(true);
    expect(err.text()).toContain("activateAccount.resendEmailRequired");
    expect(api.post).not.toHaveBeenCalled();
    w.unmount();
  });
});
