/**
 * Mount smoke test for AdminFlashSales.vue (the platform-admin flash-sales page,
 * ~281 lines — platform-sponsored, cross-tenant discount campaigns restaurants opt
 * into: a create form + a list with schedule/discount/status + activate/pause/delete).
 *
 * WHY: this is the app's recurring production bug class — an admin page white-screens
 * because a setup()-time error (a TDZ ReferenceError, an undefined lookup, an unguarded
 * browser API, a bad Intl call) throws inside <script setup> and was never caught by a
 * test. AdminFlashSales' setup() wires two composables/stores (useI18n / useToastStore),
 * builds `fmtDate` (an Intl.DateTimeFormat over currentLocale.value), a reactive create
 * `form`, and runs onMounted(fetchSales) → api.get('/admin/flash-sales/'). shallowMount
 * runs the page's OWN setup() + own template (the header, the create panel, and — once
 * loaded — the flash-sales v-for with its discount chip, live/paused/scheduled status
 * pills, fmtDate schedule line and redemption counter), auto-stubbing the only child
 * (AppIcon), so any setup-time crash fails CI here instead of shipping a blank page.
 *
 * Pattern-faithful to pages/__tests__/AdminCustomers.mount.test.js +
 * OwnerReservations.mount.test.js (URL-routed api mock + real pinia + mocked useI18n),
 * with the page-specific differences verified against the source:
 *   1. The api boundary is ONLY `lib/api` (`import api from '../lib/api'` — grep for
 *      `adminApi` on this page returns NO match, so there is no second module to mock).
 *      The page uses api.get (mount) + api.post/patch/delete (user actions only);
 *      get/post/put/patch/delete are all exposed for shape-parity. The single mount GET
 *      is /admin/flash-sales/; its empty tolerance is
 *      `Array.isArray(res.data) ? res.data : (res.data?.results || [])`, so the default
 *      `{ data: {} }` → not an array → `results` undefined → `[]` → the empty state.
 *   2. The page imports NOTHING from vue-router (`grep "from 'vue-router'"` → no match)
 *      and renders NO <router-link> — so there is no router module to mock and no
 *      vi.hoisted RouterLink stub is needed.
 *
 * Left REAL (jsdom-safe, and none touched at mount):
 *   - the toast store (real Pinia; `toast.show` only fires from create/toggle/delete
 *     user-action handlers, never at mount).
 * The page registers NO interval / poll / observer / WebSocket / scrollIntoView / Teleport
 * at mount — it fetches once in onMounted and only re-fetches on the manual "Refresh"
 * button. The lone <Transition> wraps the inline delete-confirm, whose content is behind
 * `v-if="deleteConfirmId === fs.id"` (null at mount) — nothing renders inside it — so no
 * Transition/Teleport stub is required. afterEach unmounts to settle the in-flight mount
 * fetch between tests. localStorage.clear() in beforeEach is cheap hygiene for the
 * staleCache-backed-store convention (the toast store here is not cache-backed, but the
 * clear keeps this test uniform with the other admin mount smokes and future-proofs it).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

// useI18n destructure in AdminFlashSales is { t, currentLocale } — the mock MUST return
// both or the setup destructure throws, and fmtDate reads `currentLocale.value` as the
// locale arg of Intl.DateTimeFormat. t echoes the key (params appended as JSON) so
// assertions can target the stable i18n keys the page's own template renders.
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    currentLocale: { value: "en" },
  }),
}));

// One URL-routed matcher for the single mocked axios instance (lib/api). The mount GET
// (/admin/flash-sales/) defaults to `{ data: {} }` so the empty path renders; a test sets
// _routes to drive the loaded path. _routes/_match are module-level and referenced ONLY
// from the lazy vi.fn closures below (which run at CALL time, never in the hoisted factory
// body) → TDZ-safe. get/post/put/patch/delete are all exposed (the page uses
// api.get/post/patch/delete).
let _routes = {};
const _match = (url) => {
  const hit = Object.keys(_routes).find((frag) => url.includes(frag));
  return hit ? _routes[hit] : { data: {} };
};
vi.mock("../../lib/api", () => ({
  default: {
    get: vi.fn((url) => Promise.resolve(_match(url))),
    post: vi.fn(() => Promise.resolve({ data: {} })),
    put: vi.fn(() => Promise.resolve({ data: {} })),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

import api from "../../lib/api";
import AdminFlashSales from "../AdminFlashSales.vue";

const mountPage = () => shallowMount(AdminFlashSales);

// Relative dates only (1 Jan 2027): the old fixed 2026-12-31 active_until
// expired at midnight and turned this file permanently red (the FE
// recount "1 known" failure). Every fixture date is now offset from
// today so the suite cannot rot on a calendar boundary again.
const DAY_MS = 86400000;
const isoDays = (n) => new Date(Date.now() + n * DAY_MS).toISOString();
const localInputDays = (n) => {
  const d = new Date(Date.now() + n * DAY_MS);
  const pad = (v) => String(v).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T10:00`;
};

// A realistic flash-sale row with the fields the page's own list template reads:
// id, name, discount_value, is_live / is_active (drive the status pill), description,
// active_from/active_until (fmtDate → Intl.DateTimeFormat), redemption_count/max_redemptions.
const flashSale = (overrides = {}) => ({
  id: 1,
  name: "Weekend 15% off",
  discount_value: 15,
  is_live: true,
  is_active: true,
  description: "All restaurants, Fri-Sun.",
  active_from: isoDays(-1),
  active_until: isoDays(2),
  redemption_count: 42,
  max_redemptions: 500,
  ...overrides,
});

describe("AdminFlashSales — mount smoke", () => {
  let wrapper;

  beforeEach(() => {
    // Cheap hygiene for the staleCache-backed-store convention (clear before each mount).
    localStorage.clear();
    setActivePinia(createPinia());
    _routes = {};
    vi.clearAllMocks();
  });

  afterEach(() => {
    // Unmount settles the in-flight /admin/flash-sales/ mount fetch so nothing leaks
    // between tests. No interval/listener/WS/Teleport is registered at mount.
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    _routes = {};
  });

  // ── (1) default mount: empty flash-sales list ─────────────────────────────
  // The core guard: the whole setup() (two composable/store wires, fmtDate, the reactive
  // create form, the onMounted GET /admin/flash-sales/) and the whole own-template must
  // render with empty data and not throw. `loading` starts true (skeletons render first);
  // after flushPromises the mount fetch resolves down its empty branch (default { data: {} }
  // → not an array → results undefined → sales=[] → loading=false), so the empty-state
  // panel renders. The header title is the always-rendered crash anchor.
  it("mounts with an empty flash-sales list (default mount GET) without a setup() crash", async () => {
    expect(() => {
      wrapper = mountPage();
    }).not.toThrow();

    await flushPromises(); // onMounted → fetchSales → GET /admin/flash-sales/

    expect(wrapper.exists()).toBe(true);
    // Header title (always rendered, outside every v-if) — the crash-guard anchor.
    expect(wrapper.text()).toContain("adminFlashSales.title");
    // Create panel heading (also always rendered) — confirms the form scaffold mounted.
    expect(wrapper.text()).toContain("adminFlashSales.createTitle");
    // Empty /admin/flash-sales/ (default { data: {} } → sales=[]) → the empty-state branch,
    // confirming the list fetch resolved without throwing.
    expect(wrapper.text()).toContain("adminFlashSales.empty");
  });

  // ── (2) loaded mount: realistic flash-sales payload (live + paused) ───────
  // Drives the page's OWN loaded template (not delegated to a stubbed child): the
  // flash-sales v-for, exercising the discount chip, the mixed status branches
  // (is_live → live pill; !is_active → paused pill; else → scheduled), fmtDate over
  // active_from/active_until (Intl.DateTimeFormat over currentLocale.value) and the
  // redemptions counter (t with { count, max } params, max || '∞'). These are the
  // array-render + Intl paths that only run with a non-empty sales array.
  it("mounts with a loaded flash-sales list (live + paused, string/null max) without a crash", async () => {
    _routes = {
      "/admin/flash-sales/": {
        data: [
          flashSale({ id: 1, name: "Weekend 15% off", is_live: true, is_active: true }),
          flashSale({
            id: 2,
            name: "Ramadan Special",
            discount_value: 25,
            is_live: false,
            is_active: false,
            description: "",
            active_from: isoDays(-30),
            active_until: isoDays(-1),
            redemption_count: 0,
            max_redemptions: null,
          }),
        ],
      },
    };

    expect(() => {
      wrapper = mountPage();
    }).not.toThrow();

    await flushPromises();

    expect(wrapper.exists()).toBe(true);
    const text = wrapper.text();
    // Header still renders.
    expect(text).toContain("adminFlashSales.title");
    // Flash-sale rows rendered from the fetched payload (own-template v-for, not a child).
    expect(text).toContain("Weekend 15% off");
    expect(text).toContain("Ramadan Special");
    // Status pills from the page's own v-for: is_live → live pill, !is_active → paused pill.
    // Their presence proves the mixed-state sales array-render path ran clean.
    expect(text).toContain("adminFlashSales.live");
    expect(text).toContain("adminFlashSales.paused");
  });
});

const findButton = (wrapper, text) =>
  wrapper.findAll("button").find((b) => b.text().includes(text));

describe("AdminFlashSales — edit (A-01) + max_redemptions validation (A-02)", () => {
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

  it("shows an Edit button per sale", async () => {
    _routes = { "/admin/flash-sales/": { data: [flashSale()] } };
    wrapper = mountPage();
    await flushPromises();
    expect(wrapper.text()).toContain("Weekend 15% off");
    expect(findButton(wrapper, "adminFlashSales.edit")).toBeTruthy();
  });

  it("Edit prefills the form and submitting PATCHes the sale", async () => {
    // Sale dates must be in the future: the edit form re-validates (end in future).
    _routes = {
      "/admin/flash-sales/": {
        data: [
          flashSale({
            active_from: isoDays(-7),
            active_until: isoDays(7),
          }),
        ],
      },
    };
    wrapper = mountPage();
    await flushPromises();
    api.patch.mockResolvedValue({
      data: flashSale({ name: "Weekend 20% off", max_redemptions: 20 }),
    });

    await findButton(wrapper, "adminFlashSales.edit").trigger("click");
    // Form is prefilled from the row (name + cap) and the heading switches to edit mode.
    expect(wrapper.vm.form.name).toBe("Weekend 15% off");
    expect(String(wrapper.vm.form.max_redemptions)).toBe("500");
    expect(wrapper.text()).toContain("adminFlashSales.editTitle");

    wrapper.vm.form.name = "Weekend 20% off";
    wrapper.vm.form.max_redemptions = "20";
    await findButton(wrapper, "adminFlashSales.editSave").trigger("click");
    await flushPromises();

    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(api.patch).toHaveBeenCalledWith(
      "/admin/flash-sales/1/",
      expect.objectContaining({ name: "Weekend 20% off", max_redemptions: 20 }),
    );
    expect(api.post).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("Weekend 20% off");
  });

  it("Cancel edit clears the form back to create mode", async () => {
    _routes = { "/admin/flash-sales/": { data: [flashSale()] } };
    wrapper = mountPage();
    await flushPromises();
    await findButton(wrapper, "adminFlashSales.edit").trigger("click");
    expect(wrapper.vm.form.name).toBe("Weekend 15% off");
    await findButton(wrapper, "adminFlashSales.cancelEdit").trigger("click");
    expect(wrapper.vm.form.name).toBe("");
    expect(wrapper.text()).toContain("adminFlashSales.createTitle");
    expect(api.patch).not.toHaveBeenCalled();
  });

  it.each(["0", "-3", "1.5", "abc"])(
    "rejects max_redemptions=%s on create without calling the API",
    async (bad) => {
      _routes = { "/admin/flash-sales/": { data: [] } };
      wrapper = mountPage();
      await flushPromises();
      wrapper.vm.form.name = "Sale";
      wrapper.vm.form.discount_value = "10";
      wrapper.vm.form.active_from = localInputDays(1);
      wrapper.vm.form.active_until = localInputDays(30);
      wrapper.vm.form.max_redemptions = bad;
      await findButton(wrapper, "adminFlashSales.create").trigger("click");
      await flushPromises();
      expect(wrapper.text()).toContain("adminFlashSales.maxRedemptionsInvalid");
      expect(api.post).not.toHaveBeenCalled();
    },
  );

  it("accepts a valid max_redemptions on create and sends it as a number", async () => {
    _routes = { "/admin/flash-sales/": { data: [] } };
    wrapper = mountPage();
    await flushPromises();
    api.post.mockResolvedValue({ data: flashSale({ id: 8, name: "New Sale", max_redemptions: 5 }) });
    wrapper.vm.form.name = "New Sale";
    wrapper.vm.form.discount_value = "10";
    wrapper.vm.form.active_from = localInputDays(1);
    wrapper.vm.form.active_until = localInputDays(30);
    wrapper.vm.form.max_redemptions = "5";
    await findButton(wrapper, "adminFlashSales.create").trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/flash-sales/",
      expect.objectContaining({ max_redemptions: 5 }),
    );
  });
});
describe("AdminFlashSales — active on create (A-03) + discount/unlimited i18n (A-04/A-05)", () => {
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

  const fillCreateForm = () => {
    wrapper.vm.form.name = "New Sale";
    wrapper.vm.form.discount_value = "10";
    wrapper.vm.form.active_from = localInputDays(1);
    wrapper.vm.form.active_until = localInputDays(30);
  };

  // A-03: the create form defaults to active — a future-dated sale can still be
  // created live without an extra pause step, and the checkbox is checked.
  it("create form defaults to active on (checkbox checked)", async () => {
    _routes = { "/admin/flash-sales/": { data: [] } };
    wrapper = mountPage();
    await flushPromises();
    expect(wrapper.vm.form.is_active).toBe(true);
    const checkbox = wrapper.find('input[type="checkbox"]');
    expect(checkbox.exists()).toBe(true);
    expect(checkbox.element.checked).toBe(true);
    expect(wrapper.text()).toContain("adminFlashSales.activeOnCreate");
  });

  // A-03: unchecking the box creates a paused (draft) sale — is_active: false
  // reaches the POST payload.
  it("unchecking active-on-create sends is_active false on create", async () => {
    _routes = { "/admin/flash-sales/": { data: [] } };
    wrapper = mountPage();
    await flushPromises();
    api.post.mockResolvedValue({ data: flashSale({ id: 9, name: "New Sale", is_active: false }) });
    fillCreateForm();
    wrapper.vm.form.is_active = false;
    await findButton(wrapper, "adminFlashSales.create").trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/flash-sales/",
      expect.objectContaining({ is_active: false }),
    );
  });

  // A-03: the default (checked) create still sends is_active: true explicitly,
  // so the server default is never load-bearing.
  it("checked active-on-create sends is_active true on create", async () => {
    _routes = { "/admin/flash-sales/": { data: [] } };
    wrapper = mountPage();
    await flushPromises();
    api.post.mockResolvedValue({ data: flashSale({ id: 9, name: "New Sale" }) });
    fillCreateForm();
    await findButton(wrapper, "adminFlashSales.create").trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/flash-sales/",
      expect.objectContaining({ is_active: true }),
    );
  });

  // A-03: editing a paused sale must NOT reactivate it — the edit PATCH carries
  // no is_active (toggleActive owns that field), and the checkbox is hidden.
  it("edit does not send is_active and hides the checkbox", async () => {
    _routes = {
      "/admin/flash-sales/": {
        data: [
          flashSale({
            is_active: false,
            is_live: false,
            active_from: isoDays(1),
            active_until: isoDays(30),
          }),
        ],
      },
    };
    wrapper = mountPage();
    await flushPromises();
    api.patch.mockResolvedValue({ data: flashSale({ is_active: false, is_live: false }) });
    await findButton(wrapper, "adminFlashSales.edit").trigger("click");
    expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false);
    await findButton(wrapper, "adminFlashSales.editSave").trigger("click");
    await flushPromises();
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(api.patch.mock.calls[0][1]).not.toHaveProperty("is_active");
  });

  // A-05: the discount placeholder is an i18n key now, not a hardcoded "15".
  it("discount input uses the i18n placeholder key, not a hardcoded 15", async () => {
    _routes = { "/admin/flash-sales/": { data: [] } };
    wrapper = mountPage();
    await flushPromises();
    expect(wrapper.html()).toContain("adminFlashSales.discountPlaceholder");
    expect(wrapper.html()).not.toContain('placeholder="15"');
  });

  // A-05: unlimited redemptions render the translated `unlimited` key, not a
  // literal ∞ glyph.
  it("unlimited redemptions render the translated unlimited key, not ∞", async () => {
    _routes = {
      "/admin/flash-sales/": {
        data: [flashSale({ redemption_count: 0, max_redemptions: null })],
      },
    };
    wrapper = mountPage();
    await flushPromises();
    expect(wrapper.text()).toContain(
      'adminFlashSales.redemptions({"count":0,"max":"adminFlashSales.unlimited"})',
    );
    expect(wrapper.text()).not.toContain("∞");
  });

  // A-04: with the server now sending the stripped string ("15"), the chip
  // renders −15%, never the raw Decimal scale −15.00%.
  it("renders a stripped string discount as −15% (no raw Decimal scale)", async () => {
    _routes = {
      "/admin/flash-sales/": { data: [flashSale({ discount_value: "15" })] },
    };
    wrapper = mountPage();
    await flushPromises();
    expect(wrapper.text()).toContain("−15%");
    expect(wrapper.text()).not.toContain("15.00%");
  });
});
