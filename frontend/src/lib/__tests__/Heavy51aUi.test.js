// Heavy51-A UI (25 Dec 2026) — carried single-lock residuals:
// AdminWallet generate/fund confirms were unarmed (busy flag set only
// after the confirm, so a double click opened two confirms and both
// POSTed), revokeVoucher had no guard at all (second row overwrote the
// single revokingVoucherId), saveSettings completion overwrote a
// threshold edited mid-save, and the customers fetch had no sequence
// guard (slow earlier search/page overwrote the newer list);
// AdminDrivers reapprove/payout/approve/reject/car-reject confirms were
// unarmed and unserialized across actions, openDriver had no sequence
// guard (slow driver A detail overwrote driver B's panel + payout
// amount), the slide-over could close/switch mid-payout/vetting
// (completion re-read selected), and fetchDrivers had no sequence
// guard (slow rejected list overwrote the active list);
// OwnerRatings moderation overwrote the single moderatingId across
// rows, deleteReply confirm was unarmed, reply cancel switched the
// form mid-save, and loadMore landing after a refresh appended stale
// page 2 onto the fresh page 1.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const getD = [];
const adminGetD = [];
const mutD = [];
const adminMutD = [];
const defer = (q) => new Promise((res, rej) => q.push({ res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => defer(getD)),
    post: vi.fn(() => defer(mutD)),
    patch: vi.fn(() => defer(mutD)),
    put: vi.fn(() => defer(mutD)),
    delete: vi.fn(() => defer(mutD)),
  },
}));
vi.mock("../../lib/adminApi", () => ({
  default: {
    get: vi.fn(() => defer(adminGetD)),
    post: vi.fn(() => defer(adminMutD)),
    patch: vi.fn(() => defer(adminMutD)),
    put: vi.fn(() => defer(adminMutD)),
    delete: vi.fn(() => defer(adminMutD)),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatPrice: (n) => `${Number(n).toFixed(2)} MAD`,
    formatNumber: (v) => String(v),
    currentLocale: { value: "en" },
  }),
}));
const confirmD = [];
const confirmMock = vi.fn(() => defer(confirmD));
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
vi.mock("../../composables/useFocusTrap", () => ({ useFocusTrap: () => {} }));

import api from "../../lib/api";
import adminApi from "../../lib/adminApi";
import AdminWallet from "../../pages/AdminWallet.vue";
import AdminDrivers from "../../pages/AdminDrivers.vue";
import OwnerRatings from "../../pages/OwnerRatings.vue";

const btnExact = (w, text) => w.findAll("button").find((b) => b.text().trim() === text);
const btnsExact = (w, text) => w.findAll("button").filter((b) => b.text().trim() === text);
let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  AppIcon: { template: "<span />" },
  AdminCommissionSettle: { template: "<div />" },
  AdminDriverCashBoard: { template: "<div />" },
  AdminDriverScaleBoard: { template: "<div />" },
  RouterLink: { template: "<a><slot /></a>" },
};

beforeEach(() => {
  getD.length = 0; adminGetD.length = 0; mutD.length = 0; adminMutD.length = 0; confirmD.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
});
afterEach(() => { wrappers.forEach((w) => w.unmount()); wrappers = []; });

// ── AdminWallet ─────────────────────────────────────────────────────────────
const customer = (id, name) => ({ id, name, email: `${name}@x.io`, phone: "0600", wallet_balance: "10.00" });
const voucher = (id, code) => ({ id, code, amount: "50.00", is_used: false, is_revoked: false, expires_at: null, used_at: null });
const mountWallet = async ({ customers = [customer(1, "AlphaCust")], vouchers = [voucher(1, "CODE-A"), voucher(2, "CODE-B")] } = {}) => {
  const w = track(mount(AdminWallet, { global: { stubs } }));
  getD[0].res({ data: { results: customers, total: customers.length } }); // wallets
  adminGetD[0].res({ data: [{ id: 7, name: "TenantSeven", float_balance: "0.00" }] }); // tenants
  getD[1].res({ data: { vouchers } }); // vouchers
  adminGetD[1].res({ data: { wallet_charge_approval_threshold: "5.00" } }); // settings
  await flushPromises(); await flushPromises();
  return w;
};

describe("heavy51-a AdminWallet armed confirms + stale fetch", () => {
  it("generate vouchers confirm is armed: double click opens one confirm, one POST", async () => {
    const w = await mountWallet();
    await w.find("#voucher-amount").setValue("50");
    await btnExact(w, "adminWallet.voucherGenerate").trigger("click");
    await btnExact(w, "adminWallet.voucherGenerating")?.trigger("click").catch(() => {});
    const again = btnExact(w, "adminWallet.voucherGenerate");
    if (again) await again.trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: { codes: ["NEW-1"], created: 1 } });
    await flushPromises();
    getD.at(-1).res({ data: { vouchers: [voucher(3, "NEW-1")] } }); // fetchVouchers refresh
    await flushPromises();
    expect(w.text()).toContain("NEW-1");
  });

  it("fund float confirm is armed: double click opens one confirm, one POST", async () => {
    const w = await mountWallet();
    await w.find("#fund-restaurant").setValue(7);
    await w.find("#fund-amount").setValue("100");
    await btnExact(w, "adminWallet.fundBtn").trigger("click");
    const again = btnExact(w, "adminWallet.fundBtn") || btnExact(w, "adminWallet.fundSaving");
    if (again) await again.trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises();
    expect(adminApi.post).toHaveBeenCalledTimes(1);
    expect(adminApi.post.mock.calls[0][1]).toMatchObject({ tenant_id: 7, amount: "100.00" });
    adminMutD[0].res({ data: { float_balance: "100.00" } });
    await flushPromises();
  });

  it("revoke voucher serializes across rows and arms its confirm", async () => {
    const w = await mountWallet();
    await btnsExact(w, "adminWallet.voucherRevoke")[0].trigger("click"); // CODE-A confirm pending
    await btnsExact(w, "adminWallet.voucherRevoke").at(-1).trigger("click"); // CODE-B
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises(); // revoke POST pending
    expect(api.post).toHaveBeenCalledTimes(1);
    await btnsExact(w, "adminWallet.voucherRevoke").at(-1).trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: {} });
    await flushPromises();
    // Lock released: CODE-B revoke now opens its confirm.
    await btnsExact(w, "adminWallet.voucherRevoke").at(-1).trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(2);
    confirmD[1].res(false);
    await flushPromises();
  });

  it("slow earlier customers fetch does not overwrite the newer list", async () => {
    const w = await mountWallet();
    await btnExact(w, "adminWallet.refresh").trigger("click"); // fetch A pending
    const checkbox = w.find('input[type="checkbox"]');
    await checkbox.setValue(true); // showZero fetch B pending
    expect(getD.length).toBeGreaterThanOrEqual(4);
    getD.at(-1).res({ data: { results: [customer(2, "BetaCust")], total: 1 } }); // B lands first
    await flushPromises();
    expect(w.text()).toContain("BetaCust");
    getD.at(-2).res({ data: { results: [customer(1, "AlphaCust")], total: 1 } }); // stale A lands
    await flushPromises();
    expect(w.text()).toContain("BetaCust");
    expect(w.text()).not.toContain("AlphaCust");
  });

  it("saveSettings completion does not overwrite a threshold edited mid-save", async () => {
    const w = await mountWallet();
    await w.find("#threshold-input").setValue("10");
    await btnExact(w, "adminWallet.thresholdSave").trigger("click"); // PATCH pending
    expect(adminApi.patch).toHaveBeenCalledTimes(1);
    await w.find("#threshold-input").setValue("99");
    adminMutD[0].res({ data: { wallet_charge_approval_threshold: "10.00" } });
    await flushPromises();
    expect(w.find("#threshold-input").element.value).toBe("99");
  });
});

// ── AdminDrivers ────────────────────────────────────────────────────────────
const driver = (id, name, extra = {}) => ({
  id, name, phone: "0600", email: `${name}@x.io`, approved: true, is_online: false,
  completed_jobs: 3, total_jobs: 4, avg_rating: 4.5, created_at: "2026-01-01T00:00:00Z",
  owed: "80.00", paid: "20.00", vehicle: "Car", plate: "1-A-1", zone: "Tanger",
  driver_vehicle_type: "car", driver_car_approved: false, phone_verified: true,
  papers: { id: true, licence: true, insurance: true, registration: true },
  driver_licence_expiry: "2030-01-01", driver_insurance_expiry: "2030-01-01",
  position_updated_at: null, driver_rejection_reason: "",
  ...extra,
});
const detail = (owed) => ({
  earned: "200.00", paid: "20.00", owed, ledger_owed: owed, wallet_balance: owed,
  cashout_total: "0.00", deliveries: [], payouts: [], limit: 20,
});
const mountDrivers = async (drivers) => {
  const w = track(mount(AdminDrivers, { global: { stubs } }));
  getD[0].res({ data: { results: drivers, total: drivers.length, stats: null } });
  await flushPromises(); await flushPromises();
  return w;
};
const openRow = async (w, name) => {
  const row = w.findAll("tr").find((r) => r.text().includes(name));
  await row.trigger("click");
};

describe("heavy51-a AdminDrivers single-lock + stale detail/fetch", () => {
  it("reapprove serializes across rows and arms its confirm", async () => {
    const w = await mountDrivers([]);
    await btnExact(w, "adminDrivers.showRejected").trigger("click");
    getD[1].res({ data: { results: [driver(1, "RejAlpha", { approved: false }), driver(2, "RejBeta", { approved: false })], total: 2, stats: null } });
    await flushPromises();
    await btnsExact(w, "adminDrivers.reapprove")[0].trigger("click"); // confirm pending
    await btnsExact(w, "adminDrivers.reapprove").at(-1).trigger("click"); // other row
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises(); // approve POST pending
    expect(api.post).toHaveBeenCalledTimes(1);
    await btnsExact(w, "adminDrivers.reapprove").at(-1).trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("RejAlpha");
    expect(w.text()).toContain("RejBeta");
  });

  it("slow driver A detail does not overwrite driver B panel or payout amount", async () => {
    const w = await mountDrivers([driver(1, "DriverAlpha"), driver(2, "DriverBeta")]);
    await openRow(w, "DriverAlpha"); // detail A pending (getD[1])
    await openRow(w, "DriverBeta"); // detail B pending (getD[2])
    getD[2].res({ data: detail("40.00") }); // B lands first
    await flushPromises();
    expect(w.text()).toContain("DriverBeta");
    getD[1].res({ data: detail("80.00") }); // stale A lands
    await flushPromises();
    const amount = w.find('input[aria-label="adminDrivers.amount"]');
    expect(amount.element.value).toBe("40.00");
  });

  it("payout confirm is armed and the slide-over cannot close mid-payout", async () => {
    const w = await mountDrivers([driver(1, "DriverAlpha")]);
    await openRow(w, "DriverAlpha");
    getD[1].res({ data: detail("80.00") });
    await flushPromises();
    await btnExact(w, "adminDrivers.payOut").trigger("click"); // confirm pending
    const again = btnExact(w, "adminDrivers.payOut") || btnExact(w, "common.loading");
    if (again) await again.trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises(); // payout POST pending
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post.mock.calls[0][0]).toContain("/admin/drivers/1/payout/");
    const close = w.findAll("button").find((b) => b.attributes("aria-label") === "common.close");
    await close.trigger("click"); // busy-close must be blocked
    await flushPromises();
    expect(w.text()).toContain("adminDrivers.recordPayout");
    mutD[0].res({ data: { owed: "0.00", paid: "100.00" } });
    await flushPromises(); // openDriver refresh GET pending
    getD.at(-1).res({ data: detail("0.00") });
    await flushPromises();
    expect(w.text()).toContain("DriverAlpha");
  });

  it("approve confirm is armed and blocks car-approve while vetting", async () => {
    const w = await mountDrivers([driver(1, "PendingAlpha", { approved: false })]);
    await openRow(w, "PendingAlpha");
    getD[1].res({ data: detail("0.00") });
    await flushPromises();
    await btnExact(w, "adminDrivers.approve").trigger("click"); // confirm pending
    await btnExact(w, "adminDrivers.approve").trigger("click");
    await btnExact(w, "adminConsole.carApprove").trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledTimes(0);
    confirmD[0].res(true);
    await flushPromises(); // approve POST pending
    expect(api.post).toHaveBeenCalledTimes(1);
    await btnExact(w, "adminConsole.carApprove").trigger("click");
    expect(api.post).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: {} });
    await flushPromises();
    // Lock released: car-approve now posts.
    await btnExact(w, "adminConsole.carApprove").trigger("click");
    expect(api.post).toHaveBeenCalledTimes(2);
    mutD[1].res({ data: {} });
    await flushPromises();
  });

  it("slow rejected fetch does not overwrite the newer active list", async () => {
    const w = await mountDrivers([driver(1, "ActiveAlpha")]);
    await btnExact(w, "adminDrivers.showRejected").trigger("click"); // fetch A pending
    await btnExact(w, "adminDrivers.showActive").trigger("click"); // fetch B pending
    getD.at(-1).res({ data: { results: [driver(1, "ActiveAlpha")], total: 1, stats: null } }); // B first
    await flushPromises();
    getD.at(-2).res({ data: { results: [driver(2, "RejectedBeta", { approved: false })], total: 1, stats: null } }); // stale A
    await flushPromises();
    expect(w.text()).toContain("ActiveAlpha");
    expect(w.text()).not.toContain("RejectedBeta");
  });
});

// ── OwnerRatings ────────────────────────────────────────────────────────────
const rating = (id, name, extra = {}) => ({
  id, score: 5, comment: `comment-${name}`, customer_name: name,
  created_at: "2026-01-01T00:00:00Z", order_number: `ORD-${id}`,
  owner_reply: "", owner_reply_at: null, moderation_status: "",
  ...extra,
});
const mountRatings = async (ratings, extra = {}) => {
  const w = track(mount(OwnerRatings, { global: { stubs } }));
  getD[0].res({ data: { ratings, count: ratings.length, average: 5, page: 1, has_more: false, ...extra } });
  await flushPromises(); await flushPromises();
  return w;
};

describe("heavy51-a OwnerRatings single-lock + stale loadMore", () => {
  it("deleteReply confirm is armed: double click opens one confirm, one DELETE", async () => {
    const w = await mountRatings([rating(1, "CustAlpha", { owner_reply: "thanks", owner_reply_at: "2026-01-02T00:00:00Z" })]);
    await btnExact(w, "ownerRatings.replyDelete").trigger("click"); // confirm pending
    const again = btnExact(w, "ownerRatings.replyDelete") || btnExact(w, "ownerRatings.replyDeleting");
    if (again) await again.trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises();
    expect(api.delete).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("thanks");
  });

  it("moderation serializes across rows: withdraw cannot race a report submit", async () => {
    const w = await mountRatings([
      rating(1, "CustAlpha"),
      rating(2, "CustBeta", { moderation_status: "reported" }),
    ]);
    await w.find('[data-testid="rating-report-open"]').trigger("click");
    await w.find('[data-testid="rating-report-submit"]').trigger("click"); // POST pending
    expect(api.post).toHaveBeenCalledTimes(1);
    await w.find('[data-testid="rating-report-withdraw"]').trigger("click");
    expect(api.delete).toHaveBeenCalledTimes(0);
    mutD[0].res({ data: { moderation_status: "reported" } });
    await flushPromises();
    // Lock released: withdraw now works.
    await w.findAll('[data-testid="rating-report-withdraw"]').at(-1).trigger("click");
    expect(api.delete).toHaveBeenCalledTimes(1);
    mutD[1].res({ data: { moderation_status: "" } });
    await flushPromises();
  });

  it("reply form cannot be cancelled/closed mid-save", async () => {
    const w = await mountRatings([rating(1, "CustAlpha")]);
    await btnExact(w, "ownerRatings.replyAddPrompt").trigger("click");
    await w.find("textarea").setValue("merci");
    await btnExact(w, "ownerRatings.replySave").trigger("click"); // POST pending
    expect(api.post).toHaveBeenCalledTimes(1);
    await btnExact(w, "common.cancel").trigger("click"); // busy-close blocked
    await flushPromises();
    expect(w.find("textarea").exists()).toBe(true);
    mutD[0].res({ data: { owner_reply: "merci", owner_reply_at: "2026-01-02T00:00:00Z" } });
    await flushPromises();
    expect(w.text()).toContain("merci");
  });

  it("loadMore landing after a refresh does not append stale page 2", async () => {
    const w = await mountRatings([rating(1, "CustAlpha")], { count: 2, has_more: true });
    await btnExact(w, "ownerRatings.loadMore").trigger("click"); // page2 GET pending
    await btnExact(w, "ownerRatings.refresh").trigger("click"); // refresh GET pending
    getD.at(-1).res({ data: { ratings: [rating(3, "CustFresh")], count: 1, average: 5, page: 1, has_more: false } });
    await flushPromises();
    expect(w.text()).toContain("CustFresh");
    getD.at(-2).res({ data: { ratings: [rating(2, "CustStale")], count: 2, average: 5, page: 2, has_more: false } });
    await flushPromises();
    expect(w.text()).toContain("CustFresh");
    expect(w.text()).not.toContain("CustStale");
  });
});
