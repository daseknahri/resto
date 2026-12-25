// Heavy45-A UI (25 Dec 2026) — stale-async residuals carried from heavy44:
// 1. ReservationCalendar fetchWeek: rapid week navigation, the slower
//    earlier week's response overwrote the visible week's reservations,
//    a stale failure replaced the grid with the load-error state, and its
//    finally cleared the loading skeleton mid-fetch.
// 2. NotificationInbox fetchPage: a Load-more append started before a
//    refresh landed in the refreshed list (duplicates / regressed cursor);
//    a load-more failure hid the already-loaded list behind the error
//    state; a refresh started before mark-all-read resolved after it and
//    resurrected the unread badge/rows.
// 3. OwnerPromotions toggleFlashOptIn: single flashBusyId lock was
//    overwritten by a second sale's toggle and cleared by the first
//    toggle's finally, so the second sale could be re-toggled mid-POST
//    from stale opted_in (duplicate opt-in/opt-out).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const getD = [];
const postD = [];
const defer = (q) => new Promise((res, rej) => q.push({ res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => defer(getD)),
    post: vi.fn(() => defer(postD)),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => defer(postD)),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    currentLocale: { value: "en" },
  }),
}));

import api from "../../lib/api";
import ReservationCalendar from "../../components/ReservationCalendar.vue";
import NotificationInbox from "../../components/NotificationInbox.vue";
import OwnerPromotions from "../../pages/OwnerPromotions.vue";

const stubs = {
  RouterLink: { props: ["to"], template: "<a><slot /></a>" },
};
const btnByText = (w, text) => w.findAll("button").find((b) => b.text().includes(text));

beforeEach(() => {
  getD.length = 0;
  postD.length = 0;
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.get.mockImplementation(() => defer(getD));
  api.post.mockImplementation(() => defer(postD));
  api.delete.mockImplementation(() => defer(postD));
});

describe("heavy45-a ReservationCalendar stale week overwrite", () => {
  const guest = (id, name, offsetDays) => {
    const d = new Date();
    d.setDate(d.getDate() + offsetDays);
    d.setHours(12, 0, 0, 0);
    return { id, name, booked_for: d.toISOString(), party_size: 2, status: "new" };
  };

  it("slower earlier week response does not overwrite the visible week", async () => {
    const w = mount(ReservationCalendar, { global: { stubs } });
    // Initial week fetch = getD[0]; navigate to next week = getD[1].
    await w.find('[aria-label="reservationCalendar.nextWeek"]').trigger("click");
    expect(getD.length).toBe(2);
    getD[1].res({ data: { results: [guest(2, "NextWeekGuest", 7)] } });
    await flushPromises();
    expect(w.text()).toContain("NextWeekGuest");
    // Stale initial-week response lands late — must not replace the grid.
    getD[0].res({ data: { results: [guest(1, "ThisWeekGuest", 0)] } });
    await flushPromises();
    expect(w.text()).toContain("NextWeekGuest");
    expect(w.text()).not.toContain("ThisWeekGuest");
    w.unmount();
  });

  it("stale failure does not error the visible week or clear its loading", async () => {
    const w = mount(ReservationCalendar, { global: { stubs } });
    await w.find('[aria-label="reservationCalendar.nextWeek"]').trigger("click");
    getD[0].rej(new Error("slow failure")); // stale week fails
    await flushPromises();
    expect(w.text()).not.toContain("reservationCalendar.loadError");
    expect(w.find(".ui-skeleton").exists()).toBe(true); // current fetch still loading
    getD[1].res({ data: { results: [] } });
    await flushPromises();
    expect(w.text()).not.toContain("reservationCalendar.loadError");
    expect(w.text()).toContain("reservationCalendar.emptyDay");
    w.unmount();
  });
});

describe("heavy45-a NotificationInbox refresh/append/mark-read races", () => {
  const row = (id, read = true) => ({
    id, type: "delivery.delivered", vertical: "food",
    title: `Title ${id}`, body: "body", url: "/orders/X",
    is_read: read, created_at: new Date().toISOString(),
  });
  const mountInbox = () => mount(NotificationInbox, { global: { stubs } });

  it("load-more append started before a refresh does not land in the refreshed list", async () => {
    const w = mountInbox();
    getD[0].res({ data: { notifications: [row(1)], unread_count: 0, has_more: true, next_before: "c1" } });
    await flushPromises();
    await btnByText(w, "notifications.loadMore").trigger("click"); // append = getD[1]
    w.vm.refresh(); // refresh = getD[2]
    expect(getD.length).toBe(3);
    getD[2].res({ data: { notifications: [row(9)], unread_count: 0, has_more: false, next_before: null } });
    await flushPromises();
    expect(w.text()).toContain("Title 9");
    getD[1].res({ data: { notifications: [row(2)], unread_count: 0, has_more: true, next_before: "c2" } });
    await flushPromises();
    expect(w.text()).toContain("Title 9");
    expect(w.text()).not.toContain("Title 2");
    expect(btnByText(w, "notifications.loadMore")).toBeUndefined();
    w.unmount();
  });

  it("load-more failure keeps the loaded list visible with the error", async () => {
    const w = mountInbox();
    getD[0].res({ data: { notifications: [row(1)], unread_count: 0, has_more: true, next_before: "c1" } });
    await flushPromises();
    await btnByText(w, "notifications.loadMore").trigger("click");
    getD[1].rej(new Error("network"));
    await flushPromises();
    expect(w.text()).toContain("Title 1");
    expect(w.text()).toContain("notifications.error");
    w.unmount();
  });

  it("refresh started before mark-all-read does not resurrect unread", async () => {
    const w = mountInbox();
    getD[0].res({ data: { notifications: [row(1, false)], unread_count: 1, has_more: false } });
    await flushPromises(); // open = mark-all-read POST in flight (postD[0])
    expect(postD.length).toBe(1);
    w.vm.refresh(); // refresh = getD[1], started before mark-all resolves
    postD[0].res({ data: { unread_count: 0 } });
    await flushPromises();
    // Stale refresh payload still carries the pre-mark unread state.
    getD[1].res({ data: { notifications: [row(1, false)], unread_count: 1, has_more: false } });
    await flushPromises();
    const emitted = w.emitted("update-unread");
    expect(emitted[emitted.length - 1]).toEqual([0]);
    expect(btnByText(w, "notifications.markAllRead")).toBeUndefined();
    w.unmount();
  });
});

describe("heavy45-a OwnerPromotions flash-sale toggle lock", () => {
  it("second sale cannot toggle while the first is in flight; lock frees after", async () => {
    const sale = (id, name) => ({
      id, name, opted_in: false,
      starts_at: "2026-09-12T18:00:00Z", ends_at: "2026-09-12T22:00:00Z",
      discount_percent: 25,
    });
    api.get.mockImplementation((url) =>
      Promise.resolve(
        url.includes("flash-sales")
          ? { data: [sale(10, "SaleA"), sale(11, "SaleB")] }
          : { data: [] }
      )
    );
    const flashStub = {
      name: "OwnerFlashSaleOptInCard",
      props: ["sale", "index", "fmtFlashDate", "busy"],
      emits: ["toggle"],
      template:
        '<button type="button" @click="$emit(\'toggle\', sale)">{{ sale.name }} busy={{ busy }}</button>',
    };
    const w = mount(OwnerPromotions, {
      global: {
        stubs: {
          ...stubs,
          OwnerFlashSaleOptInCard: flashStub,
          OwnerPromotionCard: true,
          OwnerPromotionsEmptyState: true,
          OwnerHappyHourRuleCard: true,
          OwnerWinbackCard: true,
          OwnerReferralCard: true,
          OwnerPromotionFormDrawer: true,
          OwnerHappyHourFormDrawer: true,
        },
      },
    });
    await flushPromises();
    await btnByText(w, "SaleA").trigger("click"); // opt-in POST in flight
    expect(api.post).toHaveBeenCalledTimes(1);
    await btnByText(w, "SaleB").trigger("click"); // must not start a second toggle
    expect(api.post).toHaveBeenCalledTimes(1);
    postD[0].res({ data: {} });
    await flushPromises();
    await btnByText(w, "SaleB").trigger("click"); // lock freed — now it runs
    expect(api.post).toHaveBeenCalledTimes(2);
    postD[1].res({ data: {} });
    await flushPromises();
    w.unmount();
  });
});
