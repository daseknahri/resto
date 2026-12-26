// Heavy55-A UI (25 Dec 2026) — fresh areas not covered by heavy54-A:
// AdminCommissionSettle armed confirm, OwnerNotifications filter fetch,
// OwnerAnalytics CSV export capture, ReservationManage retry load,
// RecipientTrackPage poll/retry fetch, Activate double submit.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const getQ = [];
const postQ = [];
const defer = (q, entry) => new Promise((res, rej) => q.push({ ...entry, res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn((url, opts) => defer(getQ, { url, opts })),
    post: vi.fn((url, body) => defer(postQ, { url, body })),
    patch: vi.fn((url, body) => defer(postQ, { url, body })),
    put: vi.fn((url, body) => defer(postQ, { url, body })),
    delete: vi.fn((url) => defer(postQ, { url })),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatPrice: (n) => `${Number(n).toFixed(2)} MAD`,
    formatNumber: (v) => String(v),
    formatDateTime: () => "",
    currentLocale: { value: "en" },
  }),
}));
const confirmQ = [];
const confirmMock = vi.fn(() => defer(confirmQ, { url: "confirm" }));
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
const { routeState, routerSpies } = vi.hoisted(() => ({
  routeState: { params: { token: "track-token" }, query: { token: "seed-token" }, path: "/activate" },
  routerSpies: { push: vi.fn(), replace: vi.fn() },
}));
vi.mock("vue-router", () => ({
  RouterLink: { name: "RouterLink", props: ["to"], template: "<a><slot /></a>" },
  useRoute: () => routeState,
  useRouter: () => routerSpies,
}));

import AdminCommissionSettle from "../../components/AdminCommissionSettle.vue";
import OwnerNotifications from "../../pages/OwnerNotifications.vue";
import OwnerAnalytics from "../../pages/OwnerAnalytics.vue";
import ReservationManage from "../../pages/ReservationManage.vue";
import RecipientTrackPage from "../../pages/RecipientTrackPage.vue";
import Activate from "../../pages/Activate.vue";

const btns = (w, text) => w.findAll("button").filter((b) => b.text().trim() === text);
const btn = (w, text) => btns(w, text)[0];
const rawClick = (el) => el.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  RouterLink: { template: "<a><slot /></a>" },
};
const gets = (frag) => getQ.filter((e) => e.url.includes(frag));
const posts = (frag) => postQ.filter((e) => e.url.includes(frag));
const downloads = [];

beforeEach(() => {
  getQ.length = 0; postQ.length = 0; confirmQ.length = 0; downloads.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
  routerSpies.push = vi.fn(); routerSpies.replace = vi.fn();
  routeState.params = { token: "track-token" };
  routeState.query = { token: "seed-token" };
  URL.createObjectURL = vi.fn(() => "blob:test");
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function () {
    downloads.push(this.download);
  });
});
afterEach(() => {
  wrappers.forEach((w) => w.unmount()); wrappers = [];
  vi.restoreAllMocks();
  vi.useRealTimers();
});

// ── AdminCommissionSettle ─────────────────────────────────────────────
const mountSettle = async () => {
  const w = track(shallowMount(AdminCommissionSettle, {
    props: { tenants: [{ id: 1, name: "Alpha" }, { id: 2, name: "Beta" }] },
    global: { stubs },
  }));
  await w.find("select").setValue("1");
  const inputs = w.findAll("input");
  await inputs[0].setValue("50"); // amount
  await inputs[1].setValue("REF-1"); // reference
  return w;
};
const settleBtn = (w) => btn(w, "dailyReady.adminSettleCta");

describe("Heavy55a AdminCommissionSettle armed confirm", () => {
  it("double click opens one confirm dialog only", async () => {
    const w = await mountSettle();
    rawClick(settleBtn(w).element);
    rawClick(settleBtn(w).element);
    await flushPromises();
    expect(confirmQ.length).toBe(1);
    confirmQ[0].res(false);
    await flushPromises();
    // lock released: can submit again
    rawClick(settleBtn(w).element);
    await flushPromises();
    expect(confirmQ.length).toBe(2);
    confirmQ[1].res(false);
    await flushPromises();
  });

  it("payload is captured at confirm-open; fields busy-disabled", async () => {
    const w = await mountSettle();
    rawClick(settleBtn(w).element);
    await flushPromises();
    expect(w.find("select").element.disabled).toBe(true);
    expect(w.findAll("input")[0].element.disabled).toBe(true);
    // forced edits while dialog open must not change the confirmed payload
    await w.find("select").setValue("2");
    await w.findAll("input")[0].setValue("99");
    await w.findAll("input")[1].setValue("REF-2");
    confirmQ[0].res(true);
    await flushPromises();
    expect(posts("settle-commission").length).toBe(1);
    expect(posts("settle-commission")[0].body.tenant_id).toBe(1);
    expect(posts("settle-commission")[0].body.amount).toBe("50.00");
    expect(posts("settle-commission")[0].body.reference).toBe("REF-1");
    posts("settle-commission")[0].res({ data: {} });
    await flushPromises();
  });

  it("mode switch during confirm does not switch the endpoint", async () => {
    const w = await mountSettle();
    rawClick(settleBtn(w).element);
    await flushPromises();
    const topup = btn(w, "dailyReady.adminSettleModeTopup");
    expect(topup.element.disabled).toBe(true);
    rawClick(topup.element);
    await flushPromises();
    confirmQ[0].res(true);
    await flushPromises();
    expect(posts("cash-topup").length).toBe(0);
    expect(posts("settle-commission").length).toBe(1);
    posts("settle-commission")[0].res({ data: {} });
    await flushPromises();
  });

  it("fields stay busy-disabled during the POST; submitted values clear on success", async () => {
    const w = await mountSettle();
    rawClick(settleBtn(w).element);
    await flushPromises();
    confirmQ[0].res(true);
    await flushPromises();
    // a next settlement cannot be typed over the in-flight one
    expect(w.findAll("input")[0].element.disabled).toBe(true);
    expect(w.findAll("input")[1].element.disabled).toBe(true);
    expect(w.find("select").element.disabled).toBe(true);
    posts("settle-commission")[0].res({ data: {} });
    await flushPromises();
    expect(w.findAll("input")[0].element.value).toBe("");
    expect(w.findAll("input")[1].element.value).toBe("");
    expect(w.findAll("input")[0].element.disabled).toBe(false);
  });
});

// ── OwnerNotifications ────────────────────────────────────────────────
const notifRow = (id, event) => ({
  id, event, channel: "push", status: "sent", created_at: "2026-12-25T10:00:00Z",
});
const mountNotifs = async () => {
  const w = track(shallowMount(OwnerNotifications, { global: { stubs } }));
  await flushPromises();
  gets("/owner/notifications/")[0].res({ data: { results: [], summary: {} } });
  await flushPromises();
  return w;
};

describe("Heavy55a OwnerNotifications stale fetch", () => {
  it("slow earlier filter response does not overwrite the newer filter", async () => {
    const w = await mountNotifs();
    const selects = w.findAll("select");
    await selects[0].setValue("push"); // fetch A
    await selects[1].setValue("sent"); // fetch B (newer)
    const q = gets("/owner/notifications/");
    expect(q.length).toBe(3);
    q[2].res({ data: { results: [notifRow(2, "new-event")], summary: { sent: 2 } } });
    await flushPromises();
    q[1].res({ data: { results: [notifRow(1, "old-event")], summary: { sent: 1 } } });
    await flushPromises();
    expect(w.text()).toContain("new-event");
    expect(w.text()).not.toContain("old-event");
  });

  it("stale error does not hide fresh rows behind the error branch", async () => {
    const w = await mountNotifs();
    const selects = w.findAll("select");
    await selects[0].setValue("sms");
    await selects[1].setValue("failed");
    const q = gets("/owner/notifications/");
    q[2].res({ data: { results: [notifRow(3, "fresh-event")], summary: {} } });
    await flushPromises();
    q[1].rej(new Error("boom"));
    await flushPromises();
    expect(w.text()).toContain("fresh-event");
    expect(w.text()).not.toContain("ownerNotifications.loadError");
  });

  it("stale finally does not clear loading while newer fetch is in flight", async () => {
    const w = await mountNotifs();
    const selects = w.findAll("select");
    await selects[0].setValue("email");
    await selects[1].setValue("skipped");
    const q = gets("/owner/notifications/");
    q[1].res({ data: { results: [notifRow(4, "stale-event")], summary: {} } });
    await flushPromises();
    // newer fetch still pending: refresh stays busy/disabled, stale rows not shown
    const refresh = btns(w, "common.loading")[0] || btn(w, "ownerNotifications.refresh");
    expect(refresh.element.disabled).toBe(true);
    expect(w.text()).not.toContain("stale-event");
    q[2].res({ data: { results: [notifRow(5, "latest-event")], summary: {} } });
    await flushPromises();
    expect(w.text()).toContain("latest-event");
  });
});

// ── OwnerAnalytics export ─────────────────────────────────────────────
describe("Heavy55a OwnerAnalytics export capture", () => {
  it("CSV filename uses the period captured at export start", async () => {
    const w = track(shallowMount(OwnerAnalytics, { global: { stubs } }));
    await flushPromises();
    // order.fetchOrders mount GET
    gets("/owner/orders/").forEach((e) => e.res({ data: { results: [] } }));
    await flushPromises();
    await btn(w, "7d").trigger("click");
    const exportBtn = w.findAll("button").find((b) => b.text().includes("ownerAnalytics.exportCsv"));
    rawClick(exportBtn.element);
    await flushPromises();
    expect(gets("/owner/analytics/export/").length).toBe(1);
    expect(gets("/owner/analytics/export/")[0].opts.params.days).toBe(7);
    await btn(w, "90d").trigger("click");
    gets("/owner/analytics/export/")[0].res({ data: "a,b" });
    await flushPromises();
    expect(downloads).toEqual(["analytics-7d.csv"]);
  });
});

// ── ReservationManage ─────────────────────────────────────────────────
const resData = (name) => ({
  restaurant: name, name: "Guest", booked_for: "2026-12-26T19:00:00Z",
  party_size: 2, status: "confirmed", cancelled: false, is_past: false, can_cancel: true,
});
const mountResManageFail = async () => {
  const w = track(shallowMount(ReservationManage, { props: { token: "tok1" }, global: { stubs } }));
  await flushPromises();
  gets("/reservations/manage/")[0].rej({ response: { status: 500 } });
  await flushPromises();
  return w;
};

describe("Heavy55a ReservationManage stale load", () => {
  it("double-tap retry: slow earlier load does not overwrite the newer", async () => {
    const w = await mountResManageFail();
    const retry = btn(w, "common.retry");
    rawClick(retry.element);
    rawClick(retry.element);
    await flushPromises();
    const q = gets("/reservations/manage/");
    // either serialized (one fetch) or sequence-guarded (two, latest wins)
    q[q.length - 1].res({ data: resData("Newer Place") });
    await flushPromises();
    if (q.length > 2) q[1].res({ data: resData("Older Place") });
    await flushPromises();
    expect(w.text()).toContain("Newer Place");
    expect(w.text()).not.toContain("Older Place");
  });

  it("stale 404 from earlier retry does not replace the loaded card", async () => {
    const w = await mountResManageFail();
    const retry = btn(w, "common.retry");
    rawClick(retry.element);
    rawClick(retry.element);
    await flushPromises();
    const q = gets("/reservations/manage/");
    q[q.length - 1].res({ data: resData("Loaded Place") });
    await flushPromises();
    if (q.length > 2) q[1].rej({ response: { status: 404 } });
    await flushPromises();
    expect(w.text()).toContain("Loaded Place");
    expect(w.text()).not.toContain("reservationManage.notFound");
  });
});

// ── RecipientTrackPage ────────────────────────────────────────────────
const trackData = (status, extra = {}) => ({
  status, recipient_name: "Sara", eta_minutes: 12,
  courier: { first_name: "Omar", vehicle: "Moto" },
  delivery_code: "1234", pickup_address: "A street", dropoff_address: "B street",
  ...extra,
});

describe("Heavy55a RecipientTrackPage stale poll", () => {
  it("overlapping polls: slow earlier response does not resurrect live state after terminal", async () => {
    vi.useFakeTimers();
    const w = track(shallowMount(RecipientTrackPage, { global: { stubs } }));
    await flushPromises();
    gets("/track/")[0].res({ data: trackData("in_progress") });
    await flushPromises();
    // poll 1 starts, stays slow
    await vi.advanceTimersByTimeAsync(8000);
    // poll 2 starts while poll 1 in flight
    await vi.advanceTimersByTimeAsync(8000);
    const q = gets("/track/");
    if (q.length > 2) {
      // newer poll lands terminal first
      q[2].res({ data: trackData("completed") });
      await flushPromises();
      q[1].res({ data: trackData("in_progress") });
      await flushPromises();
    } else {
      q[1].res({ data: trackData("completed") });
      await flushPromises();
    }
    expect(w.text()).toContain("recipientTrack.statusCompleted");
    expect(w.text()).not.toContain("recipientTrack.statusInProgress");
  });

  it("stale poll failure does not count toward the updates-paused banner", async () => {
    vi.useFakeTimers();
    const w = track(shallowMount(RecipientTrackPage, { global: { stubs } }));
    await flushPromises();
    gets("/track/")[0].res({ data: trackData("accepted") });
    await flushPromises();
    await vi.advanceTimersByTimeAsync(8000); // poll A
    await vi.advanceTimersByTimeAsync(8000); // poll B
    const q = gets("/track/");
    if (q.length > 2) {
      q[2].res({ data: trackData("arrived") });
      await flushPromises();
      q[1].rej(new Error("slow fail"));
      await flushPromises();
      // one more genuine failure: banner needs 2+ consecutive, stale must not be one
      await vi.advanceTimersByTimeAsync(8000);
      const q2 = gets("/track/");
      q2[q2.length - 1].rej(new Error("fail"));
      await flushPromises();
      expect(w.text()).not.toContain("orderStatus.pollFailed");
      expect(w.text()).toContain("recipientTrack.statusArrived");
    } else {
      q[1].rej(new Error("fail"));
      await flushPromises();
      expect(w.text()).not.toContain("orderStatus.pollFailed");
    }
  });

  it("double-tap retry on load error: stale 404 does not replace loaded track", async () => {
    const w = track(shallowMount(RecipientTrackPage, { global: { stubs } }));
    await flushPromises();
    gets("/track/")[0].rej({ response: { status: 500 } });
    await flushPromises();
    const retry = btn(w, "common.retry");
    rawClick(retry.element);
    rawClick(retry.element);
    await flushPromises();
    const q = gets("/track/");
    q[q.length - 1].res({ data: trackData("accepted") });
    await flushPromises();
    if (q.length > 2) q[1].rej({ response: { status: 404 } });
    await flushPromises();
    expect(w.text()).toContain("recipientTrack.statusAccepted");
    expect(w.text()).not.toContain("recipientTrack.notFound");
  });
});

// ── Activate ──────────────────────────────────────────────────────────
const mountActivate = async () => {
  const w = track(shallowMount(Activate, { global: { stubs } }));
  await flushPromises();
  const inputs = w.findAll("input");
  // token seeded from query; password + confirm are next password inputs
  const pw = inputs.filter((i) => i.element.type === "password");
  await pw[0].setValue("password123");
  await pw[1].setValue("password123");
  return w;
};

describe("Heavy55a Activate double submit", () => {
  it("double submit posts /activate/ once only", async () => {
    const w = await mountActivate();
    const form = w.find("form");
    form.element.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    form.element.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    await flushPromises();
    expect(posts("/activate/").length).toBe(1);
    posts("/activate/")[0].res({ data: {} });
    await flushPromises();
    // session fetch after success
    gets("/").forEach((e) => { try { e.res({ data: {} }); } catch { /* settled */ } });
    await flushPromises();
  });

  it("second submit while in flight does not clear field errors / repost with edited password", async () => {
    const w = await mountActivate();
    const form = w.find("form");
    form.element.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    await flushPromises();
    expect(posts("/activate/").length).toBe(1);
    const pw = w.findAll("input").filter((i) => i.element.type === "password");
    await pw[0].setValue("otherpass99");
    await pw[1].setValue("otherpass99");
    form.element.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    await flushPromises();
    expect(posts("/activate/").length).toBe(1);
    expect(posts("/activate/")[0].body.password).toBe("password123");
    posts("/activate/")[0].res({ data: {} });
    await flushPromises();
    gets("/").forEach((e) => { try { e.res({ data: {} }); } catch { /* settled */ } });
    await flushPromises();
  });
});
