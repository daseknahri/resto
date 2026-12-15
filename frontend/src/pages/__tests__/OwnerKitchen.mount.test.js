/**
 * Mount smoke test for OwnerKitchen.vue (the Kitchen Display System / KDS, ~1333 lines).
 *
 * WHY: the app's recurring production bug class is "a page white-screens on load because a
 * setup()-time error (TDZ, an undefined-map access, an unguarded browser API) was never caught
 * by a test". OwnerKitchen is heavily exposed: a `<script setup>` with ~740 lines of refs /
 * computeds / helpers, a localStorage-backed auto-print + sound preference read AT setup, a
 * `useWakeLock()` call, a `useOwnerRealtime(cb)` live-WebSocket registration, a `usePrintTicket()`
 * / `useConfirmModal()` / `useNowTicker()` chain, an async onMounted (setFlushCallbacks →
 * setupConnectivityListeners → fullscreenchange + visibilitychange listeners → waiter.fetchOrders
 * → seed the seen-order set), a KeepAlive live-loop (clock + 10s poll + WS connect) behind
 * onActivated, a dozen order-derived computeds (activeOrders / stationFilters / prepStationFilters
 * / allDayItems + their fallback watchers) and a stubbed OwnerKitchenOrderCard v-for. Mounting
 * runs all of that for real, so a crash in any of it fails CI here instead of in production.
 *
 * Pattern-faithful to pages/__tests__/OwnerOrders.mount.test.js (the closest analog — an owner
 * board that mocks a live WebSocket, has a lazy AudioContext new-order chime, polls on an
 * interval and reads a store): shallowMount (auto-stubs the heavy children — BusyModeControl,
 * OwnerKitchenFilterBars, OwnerKitchenNewOrderBanner, OwnerKitchen86Board, OwnerKitchenOrderCard),
 * real pinia (the waiter / toast stores run for real), a URL-routed lib/api mock, and mocked
 * useI18n + useOwnerRealtime.
 *
 * Left REAL (jsdom-safe): useNowTicker (30s ticker — its interval starts in onMounted, so it DOES
 * run under a bare mount; unmount clears it), useWakeLock (feature-detects `"wakeLock" in
 * navigator`, false in jsdom → every acquire() short-circuits, so no wakeLock call), usePrintTicket
 * (a pure factory — only touches the DOM when a print button is clicked), useConfirmModal (pure),
 * and the waiter / toast stores. waiter.fetchOrders() hits GET /staff/orders/ and tolerates an
 * empty `{ data: {} }` (reads `res.data?.results` → []), so the fresh-kitchen path renders.
 *
 * Mocked (a NETWORK/ENV boundary, exactly like lib/api): useOwnerRealtime. The page registers a
 * kitchen-local WS (`useOwnerRealtime(cb)`) and, on activation, calls connect(); the real
 * composable opens a live WebSocket to `wss://<host>/ws/owner/` and schedules reconnect timers.
 * The stub keeps the page's OWN realtime wiring exercised: the `useOwnerRealtime(cb)` call, the
 * `computed(() => kitchenRealtime.connectionState?.value ?? "connecting")` read (→ the live/polling
 * top-bar chip), and the onUnmounted disconnect(). Its return shape mirrors the real
 * useRealtimeChannel: `{ connect, disconnect, connected, connectionState }` (connectionState a ref).
 *
 * NOT stubbed (verified from source, noted for the next reader):
 *   - AudioContext — created LAZILY inside _ensureAudioCtx(), called only from toggleKitchenSound
 *     (a user click on the sound toggle) or playAlert (the new-order chime). playAlert only fires
 *     from checkNewOrders(), reached via doPoll() — and doPoll() runs in onActivated / the poll
 *     interval / a visibilitychange, none of which fire under a bare mount. So NO AudioContext is
 *     constructed at mount. (jsdom has none anyway, and _ensureAudioCtx + playAlert are try/caught.)
 *   - The clock + 10s poll + WS connect live-loop is gated behind onActivated, which ONLY fires
 *     under a <KeepAlive> host (this is a bare mount) — so those intervals never start here. The
 *     setup() body + the async onMounted (the actual white-screen surface) run fully; onUnmounted
 *     still runs on unmount and clears the useNowTicker interval + removes the window/document
 *     listeners registered in onMounted.
 *   - Fullscreen / navigator.vibrate — only touched in click handlers or the fullscreenchange
 *     handler, never at mount (onUnmounted's exitFullscreen is guarded on document.fullscreenElement,
 *     null in jsdom).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

// useI18n destructure in OwnerKitchen is { t, formatDateTime, currentLocale } — the mock MUST
// return all three or setup throws on the destructure.
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k) => k, // key verbatim → assertions read the raw key
    formatDateTime: (v) => String(v),
    currentLocale: { value: "en" },
  }),
}));

// URL-routed api mock: onMounted fires a GET (/staff/orders/ via the waiter store). Default:
// everything resolves empty so the fresh-kitchen path renders. Tests set _routes to drive the
// loaded path. (_match is referenced only from inside the lazy vi.fn closures below, never from a
// hoisted factory, so no TDZ.)
let _routes = {};
const _match = (url) => {
  const hit = Object.keys(_routes).find((frag) => url.includes(frag));
  return hit ? _routes[hit] : { data: {} };
};
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (e) => String(e?.message || e || ""),
  default: {
    get: vi.fn((url) => Promise.resolve(_match(url))),
    post: vi.fn(() => Promise.resolve({ data: {} })),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

// useOwnerRealtime is a network boundary (a live WebSocket). Stub it so connect()/disconnect() are
// no-ops and connectionState is inert. The page reads `connectionState?.value` in a computed, so
// the stub must expose a `.value`. Shape mirrors the real useRealtimeChannel return.
vi.mock("../../composables/useOwnerRealtime", () => ({
  useOwnerRealtime: () => ({
    connect: vi.fn(),
    disconnect: vi.fn(),
    connected: { value: false },
    connectionState: { value: "polling" },
  }),
}));

import OwnerKitchen from "../OwnerKitchen.vue";
import { useSessionStore } from "../../stores/session";
// Imported ONLY to count rendered order tickets via findAllComponents — it stays stubbed by
// shallowMount (its setup never runs), so the import is a benign module eval (it only imports
// `computed` + the already-mocked useI18n). Order-number text lives inside this child's template,
// so with the card stubbed the loaded assertion counts stub instances, not order-number text.
import OwnerKitchenOrderCard from "../../components/OwnerKitchenOrderCard.vue";

const mountKitchen = () => shallowMount(OwnerKitchen);

// A minimal-but-realistic active kitchen ticket carrying exactly the fields the board's computeds
// read: status (ACTIVE_STATUSES gate + stationFilters), fulfillment_type (station filter),
// table_label / order_number / customer_name (search), and items with station / is_voided / qty /
// course / is_ready (prepStationFilters + allDayItems + the fired-course helpers). Deliberately
// keeps delivery_job null and fired_course sane so the row stays on its simple path.
const ticket = (overrides = {}) => ({
  id: 1,
  order_number: "K100",
  status: "preparing",
  fulfillment_type: "table",
  table_label: "T3",
  customer_name: "Sara",
  created_at: new Date().toISOString(),
  scheduled_for: null,
  fired_course: 1,
  delivery_job: null,
  items: [
    { id: 11, dish_name: "Cheeseburger", qty: 2, course: 0, station: "grill", is_ready: false, is_voided: false },
    { id: 12, dish_name: "Fries", qty: 1, course: 0, station: "fry", is_ready: false, is_voided: false },
  ],
  ...overrides,
});

describe("OwnerKitchen — mount smoke", () => {
  let wrapper;

  beforeEach(() => {
    // The auto-print + sound preferences read localStorage at setup (kepoli.kitchen.autoPrint,
    // kitchen:sound). Clear it first so no stale value bleeds between tests.
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });

  afterEach(() => {
    // onMounted starts the useNowTicker 30s interval and adds window online/offline + document
    // fullscreenchange/visibilitychange listeners; unmount runs onUnmounted → clearInterval +
    // removeEventListener + realtime.disconnect() so no timer/listener leaks between tests.
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });

  // ── (1) empty queue: no active orders ─────────────────────────────────────
  // The core guard: the whole `<script setup>` + the async onMounted (fetchOrders + seed the
  // seen-order set) + the full template must render with empty data and NOT throw.
  it("mounts an empty kitchen board (no orders) without a setup() crash", async () => {
    expect(() => {
      wrapper = mountKitchen();
    }).not.toThrow();

    await flushPromises();
    expect(wrapper.exists()).toBe(true);
    // Top-bar kicker (always rendered) — the crash-guard anchor.
    expect(wrapper.text()).toContain("kitchen.title");
    // Empty orders → the "All clear" empty state renders.
    expect(wrapper.text()).toContain("kitchen.allClear");
  });

  // ── (2) loaded queue with active tickets ──────────────────────────────────
  // Drives the order-derived computeds + the card v-for (activeOrders / allActiveOrders /
  // stationFilters / prepStationFilters + their fallback watchers) — the own-template paths that
  // only run with a non-empty orders array.
  it("mounts a loaded board with active tickets without a crash", async () => {
    _routes = {
      "/staff/orders/": {
        data: {
          results: [
            ticket({ id: 1, order_number: "K100", status: "preparing", fulfillment_type: "table" }),
            ticket({ id: 2, order_number: "K101", status: "pending", fulfillment_type: "pickup", table_label: "", customer_name: "Omar" }),
          ],
        },
      },
    };

    expect(() => {
      wrapper = mountKitchen();
    }).not.toThrow();

    await flushPromises();

    expect(wrapper.exists()).toBe(true);
    expect(wrapper.text()).toContain("kitchen.title");
    // Two active tickets → the order grid renders two OwnerKitchenOrderCard instances (stubbed).
    // Their presence proves activeOrders (the ACTIVE_STATUSES filter) + the v-for ran with data.
    expect(wrapper.findAllComponents(OwnerKitchenOrderCard)).toHaveLength(2);
    // The "All clear" empty state must be gone now that the board has active tickets.
    expect(wrapper.text()).not.toContain("kitchen.allClear");
  });
});

describe("OwnerKitchen — S3-D B-45 markAllReady terminal order", () => {
  let wrapper;

  // Own isolation (S2 lesson): the base describe's beforeEach does NOT run for
  // appended describes, so this hook repeats the full reset here.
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

  // Drive markAllReady through the card stub's @mark-all-ready emit: the card
  // is auto-stubbed by shallowMount, so emitting on the stub invokes the
  // parent's handler with the order object — no child setup runs. The ticket's
  // items are all course 0 with fired_course 1, so lowestHeldCourse() is null
  // and no held-course confirm is reached.
  const emitMarkAllReady = async (order) => {
    const card = wrapper.findComponent(OwnerKitchenOrderCard);
    expect(card.exists()).toBe(true);
    card.vm.$emit("mark-all-ready", order);
    await flushPromises();
  };

  const mountWithTicket = async () => {
    _routes = { "/staff/orders/": { data: { results: [ticket()] } } };
    wrapper = mountKitchen();
    await flushPromises();
    expect(wrapper.findAllComponents(OwnerKitchenOrderCard)).toHaveLength(1);
  };

  // B-45: the old catch showed the generic markAllFailed for bad_status too,
  // discarding the terminal-order distinction. Now the kitchen gets a distinct
  // message saying the order is already finished.
  it("shows a distinct terminal-order message when the order is already finished (B-45)", async () => {
    await mountWithTicket();
    const api = (await import("../../lib/api")).default;
    api.post.mockRejectedValueOnce({ response: { data: { code: "bad_status" } } });

    await emitMarkAllReady(ticket());

    const { useToastStore } = await import("../../stores/toast");
    const toast = useToastStore();
    expect(toast.message).toBe("kitchen.markAllFailedTerminal");
    expect(toast.type).toBe("error");
    expect(toast.visible).toBe(true);
  });

  // The generic branch is unchanged: any other failure still shows markAllFailed.
  it("keeps the generic message for a non-terminal mark-all failure (B-45)", async () => {
    await mountWithTicket();
    const api = (await import("../../lib/api")).default;
    api.post.mockRejectedValueOnce(new Error("network down"));

    await emitMarkAllReady(ticket());

    const { useToastStore } = await import("../../stores/toast");
    const toast = useToastStore();
    expect(toast.message).toBe("kitchen.markAllFailed");
    expect(toast.type).toBe("error");
    expect(toast.visible).toBe(true);
  });
});

// ── U3 (R10-J): KDS tap targets are 44px ────────────────────────────────────
// The include-held toggle (~33px) and the error Retry button (~26px) were the
// sub-44px targets in OwnerKitchen's own template (the card buttons live in
// OwnerKitchenOrderCard.test.js). The error case drives the real path:
// fetchOrders rejects → waiter.error is set → the banner renders.
describe("OwnerKitchen — U3 (R10-J) tap targets", () => {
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

  it("include-held toggle carries ui-touch-target when the all-day section is on", async () => {
    wrapper = mountKitchen();
    await flushPromises();
    wrapper.vm.allDay = true;
    await wrapper.vm.$nextTick();
    const toggle = wrapper.findAll("button").find((b) => b.text().includes("kitchen.includeHeld"));
    expect(toggle).toBeTruthy();
    expect(toggle.classes()).toContain("ui-touch-target");
  });

  it("POS-KITCHEN: staff without an open shift get a clock-in banner that clocks in", async () => {
    const session = useSessionStore();
    session.user = { id: 9, role: "tenant_staff", permissions: { kitchen: true, manage_orders: false } };
    _routes = { "my-shift": { data: null } };
    const api = (await import("../../lib/api")).default;
    api.post.mockClear();
    wrapper = mountKitchen();
    await flushPromises();
    await wrapper.vm.$nextTick();
    const banner = wrapper.find('[data-testid="kitchen-clock-in-banner"]');
    expect(banner.exists()).toBe(true);
    await wrapper.find('[data-testid="kitchen-clock-in-btn"]').trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith("/staff/clock-in/", {});
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-testid="kitchen-clock-in-banner"]').exists()).toBe(false);
  });

  it("POS-KITCHEN: owner never sees the clock-in banner", async () => {
    const session = useSessionStore();
    session.user = { id: 1, role: "tenant_owner", permissions: { kitchen: true, manage_orders: true } };
    _routes = { "my-shift": { data: null } };
    wrapper = mountKitchen();
    await flushPromises();
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-testid="kitchen-clock-in-banner"]').exists()).toBe(false);
  });

  it("error Retry button carries ui-touch-target when the order fetch fails", async () => {
    const api = (await import("../../lib/api")).default;
    api.get.mockRejectedValueOnce(new Error("boom"));
    wrapper = mountKitchen();
    await flushPromises();
    await wrapper.vm.$nextTick();
    expect(wrapper.text()).toContain("Failed to load orders.");
    const retry = wrapper.findAll("button").find((b) => b.text().includes("common.retry"));
    expect(retry).toBeTruthy();
    expect(retry.classes()).toContain("ui-touch-target");
  });
});
