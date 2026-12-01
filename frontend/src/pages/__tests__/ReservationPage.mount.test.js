/**
 * Mount smoke test for ReservationPage.vue (~653 lines) — the customer-facing
 * table-reservation booking page (name/phone/party-size/date/time → submit lead).
 *
 * WHY: the app's recurring production bug class is "a page white-screens on load
 * because a setup()-time error (TDZ, undefined map access, bad import) was never
 * caught by a test" (this same pass already caught a real WaiterPage TDZ). Mounting
 * the page runs its real setup() so any such crash fails CI here instead of in prod.
 *
 * HOW THIS PAGE GETS ITS RESTAURANT IDENTITY: no route param, no prop, no
 * vue-router at all (grep-confirmed: the SFC imports nothing from 'vue-router' and
 * the template has no RouterLink). It reads the subdomain-scoped tenant store —
 * `useTenantStore().resolvedMeta`, whose first branch just returns `state.meta`.
 * So the loaded case sets `tenant.meta` directly; nothing to mock on the router.
 *
 * Pattern-faithful to pages/__tests__/MarketplaceMenuPage.mount.test.js +
 * SuperAppHub.mount.test.js + OwnerHome.mount.test.js:
 *   - shallowMount (auto-stubs the one child component, AppIcon)
 *   - real pinia (tenant / lead / customer / cart / toast stores run for real) +
 *     a URL-routed mocked lib/api
 *   - useI18n mocked → deterministic keys (the SFC destructures `{ t }` ONLY)
 *
 * The page fires NO api call at mount: onMounted only fetches availability when a
 * date is already set, and `form.date` starts "". So the default `{ data: {} }`
 * mock is untouched at mount — it exists only to keep the real stores off the
 * network. There are no intervals/timers on this page (only three form watchers,
 * auto-torn-down); afterEach still unmounts for hygiene + parity with the others.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

// The SFC does: `const { t } = useI18n();` — only `t`. Return key verbatim.
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
  }),
}));

// URL-routed api mock (default { data: {} }). Nothing is fetched at mount; this
// only guarantees the real tenant/lead stores never touch the network. Per-test
// _routes can drive a fetched payload if the test opts into one.
let _routes = {};
const _match = (url) => {
  const hit = Object.keys(_routes).find((frag) => url.includes(frag));
  return hit ? _routes[hit] : { data: {} };
};
vi.mock("../../lib/api", () => ({
  // shared canonical extractor (added to lib/api; mock returns the fallback)
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn((url) => Promise.resolve(_match(url))),
    post: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

import { useTenantStore } from "../../stores/tenant";
import ReservationPage from "../ReservationPage.vue";

// shallowMount auto-stubs AppIcon (the only child); the page has no
// RouterLink/Transition/Teleport, so no manual stubs are needed.
const mountPage = () => shallowMount(ReservationPage);

describe("ReservationPage — mount smoke", () => {
  let wrapper;

  beforeEach(() => {
    // No page code calls tenant.fetchMeta() (the only staleCache/localStorage
    // user), but clear storage anyway so nothing bleeds between tests.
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

  // ── (1) default mount: no tenant meta, empty form → loading/empty path ──────
  // The core guard: setup() (the async onMounted pre-fill, the availability +
  // waitlist + validation closures, todayDateStr IIFE, and the three watchers)
  // must run and render with empty data without throwing.
  it("mounts without a setup() crash (no meta, empty form)", async () => {
    expect(() => {
      wrapper = mountPage();
    }).not.toThrow();

    await flushPromises();
    expect(wrapper.exists()).toBe(true);
    // Always-rendered, meta-independent own-template text — the crash anchor.
    expect(wrapper.text()).toContain("reservationPage.title");
    expect(wrapper.text()).toContain("reservationPage.bookingSummary");
    // Submit CTA present on the default (!lead.fullyBooked) path.
    expect(wrapper.text()).toContain("reservationPage.submitReservation");
  });

  // ── (2) loaded tenant meta: contact + external-booking sections render ──────
  // resolvedMeta returns state.meta (first getter branch), so setting tenant.meta
  // BEFORE mount drives the meta-derived computeds (capacityEnabled / phoneHref /
  // whatsappHref / reservationUrl) — the own-template paths that render only for a
  // loaded restaurant profile (a genuine loaded state, not a stubbed child).
  it("mounts a loaded restaurant (phone / whatsapp / reservation_url) and renders the contact + booking sections", async () => {
    const tenant = useTenantStore();
    tenant.meta = {
      name: "Chez Test",
      slug: "chez-test",
      profile: {
        phone: "+212600000000",
        whatsapp: "+212600000000",
        reservation_url: "https://book.example.com/chez-test",
        max_covers_per_slot: 20,
      },
    };

    expect(() => {
      wrapper = mountPage();
    }).not.toThrow();

    await flushPromises();
    expect(wrapper.exists()).toBe(true);
    // Contact-support CTAs render only when the loaded profile has phone/whatsapp.
    expect(wrapper.text()).toContain("reservationPage.callNow");
    expect(wrapper.text()).toContain("reservationPage.whatsappMessage");
    // External-booking block renders only when the loaded profile has reservation_url.
    expect(wrapper.text()).toContain("reservationPage.bookDirectly");
  });
});


// ── S2-E appended tests (C-13 / C-16 / C-24) ─────────────────────────────────
// Appended, never rewriting the base above: the base file stays an exact prefix.
// Reuses the module-scope helpers/imports from the base (mountPage,
// useTenantStore, shallowMount/flushPromises, the mocked lib/api + useI18n).
// lib/escape (safeExternalUrl) is left REAL, as in CustomerLeadPage.mount.test.js.

describe("ReservationPage — S2-E (C-13 / C-16 / C-24)", () => {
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

  const seedCapacityTenant = (reservationUrl) => {
    const tenant = useTenantStore();
    tenant.meta = {
      name: "Chez Test",
      slug: "chez-test",
      profile: {
        phone: "+212600000000",
        whatsapp: "+212600000000",
        ...(reservationUrl !== undefined ? { reservation_url: reservationUrl } : {}),
        max_covers_per_slot: 20,
      },
    };
  };

  const nameInput = () => wrapper.find('input[autocomplete="name"]');
  const phoneInput = () => wrapper.find('input[autocomplete="tel"]');
  const emailInput = () => wrapper.find('input[autocomplete="email"]');
  const partyInput = () => wrapper.find('input[type="number"]');
  const dateInput = () => wrapper.find('input[type="date"]');
  const timeInput = () => wrapper.find('input[type="time"]');
  const submitButton = () => wrapper.find("button.ui-btn-primary");

  // ── C-13: no dangling aria-describedby when no error is shown ──────────
  it("C-13: inputs carry no aria-describedby while their error is absent", async () => {
    wrapper = mountPage();
    await flushPromises();

    for (const input of [nameInput(), phoneInput(), emailInput(), partyInput(), dateInput(), timeInput()]) {
      expect(input.exists()).toBe(true);
      expect(input.attributes("aria-describedby")).toBeUndefined();
    }
  });

  // ── C-13: aria-describedby present once its error is shown ─────────────
  it("C-13: aria-describedby appears for exactly the fields that fail validation", async () => {
    wrapper = mountPage();
    await flushPromises();

    // Name too short + neither phone nor email → name/phone/email errors.
    await nameInput().setValue("A");
    // Past date → date error; party size 0 → party_size error.
    await partyInput().setValue(0);
    await dateInput().setValue("2000-01-01");
    await wrapper.vm.submitReservation();
    await flushPromises();
    await wrapper.vm.$nextTick();

    expect(nameInput().attributes("aria-describedby")).toBe("res-name-error");
    expect(phoneInput().attributes("aria-describedby")).toBe("res-phone-error");
    expect(emailInput().attributes("aria-describedby")).toBe("res-email-error");
    expect(partyInput().attributes("aria-describedby")).toBe("res-party-error");
    expect(dateInput().attributes("aria-describedby")).toBe("res-date-error");
    // No time error was raised, so the time input stays undescribed.
    expect(timeInput().attributes("aria-describedby")).toBeUndefined();
  });

  // ── C-16: failed availability fetch ─────────────────────────────────────
  it("C-16: failed availability fetch warns, labels no slot unlimited, and blocks submit", async () => {
    seedCapacityTenant();
    wrapper = mountPage();
    await flushPromises();

    const api = (await import("../../lib/api")).default;
    api.get.mockRejectedValueOnce(new Error("Network Error"));
    wrapper.vm.form.date = "2026-11-20";
    await wrapper.vm.onDateChange();
    await flushPromises();
    await wrapper.vm.$nextTick();

    // Warning is shown (mocked t echoes the key).
    expect(wrapper.text()).toContain("reservationPage.availabilityUnavailable");
    // No slot is labelled unlimited after a failed fetch.
    expect(wrapper.text()).toContain("reservationPage.slotAvailabilityUnknown");
    expect(wrapper.text()).not.toContain("reservationPage.slotUnlimited");
    // Submit is blocked: button disabled AND validate() refuses to submit.
    expect(submitButton().attributes("disabled")).not.toBeUndefined();
    api.post.mockClear();
    await wrapper.vm.submitReservation();
    await flushPromises();
    expect(api.post).not.toHaveBeenCalled();
  });

  // ── C-16: recovery — a later successful fetch clears the block ─────────
  it("C-16: a successful refetch clears the warning and unblocks submit", async () => {
    seedCapacityTenant();
    wrapper = mountPage();
    await flushPromises();

    const api = (await import("../../lib/api")).default;
    api.get.mockRejectedValueOnce(new Error("Network Error"));
    wrapper.vm.form.date = "2026-11-20";
    await wrapper.vm.onDateChange();
    await flushPromises();
    await wrapper.vm.$nextTick();
    expect(wrapper.text()).toContain("reservationPage.availabilityUnavailable");

    // Retry (same date change) now succeeds via the routed payload.
    _routes = {
      "/availability/": {
        data: { slots: [{ time: "12:00", datetime: "2026-11-20T12:00", used: 15, max: 20, available: 5, full: false }] },
      },
    };
    await wrapper.vm.onDateChange();
    await flushPromises();
    await wrapper.vm.$nextTick();

    expect(wrapper.text()).not.toContain("reservationPage.availabilityUnavailable");
    expect(submitButton().attributes("disabled")).toBeUndefined();
    // With real slot data back, the 12:00 slot is labelled from the payload.
    expect(wrapper.text()).toContain("reservationPage.slotUnlimited");
  });

  // ── C-24: unsafe reservation_url is neutralized ────────────────────────
  it("C-24: a javascript: reservation_url renders no external-booking link", async () => {
    seedCapacityTenant("javascript:alert(1)");
    wrapper = mountPage();
    await flushPromises();

    expect(wrapper.text()).not.toContain("reservationPage.bookDirectly");
    expect(wrapper.find('a[href^="javascript:"]').exists()).toBe(false);
  });

  // ── C-24: valid https reservation_url passes through ───────────────────
  it("C-24: a valid https reservation_url renders the external-booking link", async () => {
    seedCapacityTenant("https://book.example.com/chez-test");
    wrapper = mountPage();
    await flushPromises();

    expect(wrapper.text()).toContain("reservationPage.bookDirectly");
    expect(wrapper.find('a[href="https://book.example.com/chez-test"]').exists()).toBe(true);
  });
});

// ── W10-I (R10-06): the QR table context rides the submit payload ───────────
// Appended 2026-12-01. Base above untouched. cart.tableSlug loads from
// localStorage (`cart:table-slug:<hostname>`, jsdom hostname is localhost)
// at store init, so the key is set BEFORE mount; the submit then posts the
// slug to /leads/ (lead.submitLead passes the payload through as-is).
describe("ReservationPage — W10-I (R10-06 table_slug)", () => {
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

  const fillValidForm = async () => {
    const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
    await wrapper.find('input[autocomplete="name"]').setValue("Test Guest");
    await wrapper.find('input[autocomplete="tel"]').setValue("+212600000001");
    await wrapper.find('input[type="number"]').setValue(2);
    await wrapper.find('input[type="date"]').setValue(tomorrow);
    await wrapper.find('input[type="time"]').setValue("19:00");
  };

  it("sends table_slug from the QR cart context when submitting", async () => {
    localStorage.setItem("cart:table-slug:localhost", "t1");
    wrapper = mountPage();
    await flushPromises();

    await fillValidForm();
    const api = (await import("../../lib/api")).default;
    api.post.mockClear();
    await wrapper.vm.submitReservation();
    await flushPromises();

    expect(api.post).toHaveBeenCalledWith(
      "/leads/",
      expect.objectContaining({ table_slug: "t1", source: "table_reservation" })
    );
  });

  it("sends an empty table_slug without a QR table context", async () => {
    wrapper = mountPage();
    await flushPromises();

    await fillValidForm();
    const api = (await import("../../lib/api")).default;
    api.post.mockClear();
    await wrapper.vm.submitReservation();
    await flushPromises();

    expect(api.post).toHaveBeenCalledWith(
      "/leads/",
      expect.objectContaining({ table_slug: "" })
    );
  });
});
