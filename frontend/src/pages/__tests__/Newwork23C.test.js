/**
 * newwork23 track C proof — product/UI/money fresh-eyes on surfaces
 * harden24/uiux23 did not cover: OwnerWallet shared-wallet counter
 * top-up + shared-settlement load + search/history races, customer
 * wallet tx labels/sign + redeem/send/top-up guards,
 * AdminCommissionSettle money identity, OwnerCustomers grant modal.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const confirmMock = vi.hoisted(() => vi.fn(async () => true));
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    currentLocale: { value: "en" },
    formatPrice: (v) => String(v),
    formatCurrency: (v) => String(v),
  }),
}));

let _get = null;
let _post = null;
vi.mock("../../lib/api", () => ({
  default: {
    get: vi.fn((url, cfg) => _get(url, cfg)),
    post: vi.fn((url, body) => _post(url, body)),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
  extractApiErrorMessage: (err, fallback = "") => err?.response?.data?.detail || fallback,
}));

const routeState = vi.hoisted(() => ({ query: {}, params: {} }));
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: routeState.params, query: routeState.query }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  RouterLink: { name: "RouterLink", props: ["to"], template: "<a><slot /></a>" },
}));

import api from "../../lib/api";
import OwnerWallet from "../OwnerWallet.vue";
import AdminCommissionSettle from "../../components/AdminCommissionSettle.vue";

const CUSTOMERS = [
  { customer_id: 5, name: "Sara K", phone: "0600000000", email: "", wallet_balance: "88.50" },
  { customer_id: 6, name: "Omar B", phone: "0611111111", email: "", wallet_balance: "10.00" },
];

function defaultGet(url) {
  if (url.includes("/owner/wallet/float/")) return Promise.resolve({ data: { float_balance: "842.50" } });
  if (url.includes("/owner/wallet/shared/")) return Promise.resolve({ data: { enabled: true, wallet_real_money_enabled: true, settlement_balance_owed_to_owner: "120.00" } }); // licence ON: counter top-up pins; OFF hiding pinned in OwnerWallet.mount
  if (url.includes("/owner/customers/")) return Promise.resolve({ data: { customers: CUSTOMERS } });
  if (url.includes("/owner/wallet/history/")) return Promise.resolve({ data: { transactions: [] } });
  if (url.includes("/owner/z-report/")) return Promise.resolve({ data: {} });
  return Promise.resolve({ data: {} });
}

async function mountWallet({ sharedFailsFirst = false } = {}) {
  routeState.query = { q: "sara" };
  let sharedCalls = 0;
  const baseGet = _get;
  _get = (url, cfg) => {
    if (sharedFailsFirst && url.includes("/owner/wallet/shared/")) {
      sharedCalls += 1;
      if (sharedCalls === 1) return Promise.reject(new Error("boom"));
    }
    return baseGet(url, cfg);
  };
  const w = shallowMount(OwnerWallet, {
    global: { stubs: { Transition: { template: "<slot />" } } },
  });
  await flushPromises();
  return w;
}

async function selectSara(w) {
  const row = w.findAll("button").find((b) => b.text().includes("Sara K"));
  await row.trigger("click");
  await flushPromises();
}
const counterBtn = (w) => w.findAll("button").find((b) => b.text().includes("sharedCounterBtn"));

describe("newwork23-c OwnerWallet counter top-up", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    vi.clearAllMocks();
    confirmMock.mockResolvedValue(true);
    _get = defaultGet;
    _post = () => Promise.resolve({ data: { new_balance: "138.50", settlement_balance_owed_to_owner: "70.00" } });
  });
  afterEach(() => { routeState.query = {}; });

  it("refuses a junk/negative/3dp counter amount before any confirm or POST", async () => {
    const w = await mountWallet();
    await selectSara(w);
    for (const bad of ["-5", "10.999", "0"]) {
      await w.find("#topup-amount").setValue(bad);
      await counterBtn(w).trigger("click");
      await flushPromises();
      expect(api.post).not.toHaveBeenCalled();
      expect(confirmMock).not.toHaveBeenCalled();
      expect(w.text()).toContain("ownerWallet.amountInvalid");
    }
  });

  it("confirms amount+customer, posts normalized amount, clears the form on success", async () => {
    const w = await mountWallet();
    await selectSara(w);
    await w.find("#topup-amount").setValue("50");
    await counterBtn(w).trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    expect(JSON.stringify(confirmMock.mock.calls[0][0])).toContain("Sara K");
    expect(api.post).toHaveBeenCalledTimes(1);
    const [url, body] = api.post.mock.calls[0];
    expect(url).toBe("/owner/wallet/shared/");
    expect(body.amount).toBe("50.00");
    expect(body.customer_id).toBe(5);
    // Success must be unmistakable: amount cleared so a second tap cannot
    // silently repeat the same top-up, and history is refreshed.
    expect(w.find("#topup-amount").element.value).toBe("");
    const historyGets = api.get.mock.calls.filter(([u]) => u.includes("/owner/wallet/history/5/"));
    expect(historyGets.length).toBeGreaterThanOrEqual(2);
  });

  it("reuses one idempotency key across a failed counter retry", async () => {
    let calls = 0;
    _post = () => {
      calls += 1;
      return calls === 1
        ? Promise.reject({ response: { data: { detail: "network" } } })
        : Promise.resolve({ data: { new_balance: "138.50", settlement_balance_owed_to_owner: "70.00" } });
    };
    const w = await mountWallet();
    await selectSara(w);
    await w.find("#topup-amount").setValue("50");
    await counterBtn(w).trigger("click");
    await flushPromises();
    await counterBtn(w).trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(2);
    expect(api.post.mock.calls[0][1].idempotency_key).toBeTruthy();
    expect(api.post.mock.calls[1][1].idempotency_key).toBe(api.post.mock.calls[0][1].idempotency_key);
  });

  it("a failed shared-settlement load is visible with a working retry, not silently hidden", async () => {
    const w = await mountWallet({ sharedFailsFirst: true });
    expect(w.text()).toContain("ownerWallet.sharedLoadError");
    const retry = w.findAll("button").find((b) => b.text().includes("common.retry"));
    expect(retry).toBeTruthy();
    await retry.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("ownerWallet.sharedTitle");
    expect(w.text()).not.toContain("ownerWallet.sharedLoadError");
  });

  it("history rows label the tx type in i18n, never the raw code", async () => {
    const baseGet = _get;
    _get = (url, cfg) => url.includes("/owner/wallet/history/")
      ? Promise.resolve({ data: { transactions: [
          { id: 1, type: "transfer_out", amount: "12.25", note: "", created_at: "2026-09-02T12:30:00Z" },
          { id: 2, type: "cashout", amount: "30.00", note: "", created_at: "2026-09-02T12:30:00Z" },
        ] } })
      : baseGet(url, cfg);
    const w = await mountWallet();
    await selectSara(w);
    expect(w.text()).toContain("customerAccount.walletTxTransferOut");
    expect(w.text()).toContain("customerAccount.walletTxCashout");
    expect(w.text()).not.toContain("transfer_out");
  });

  it("a stale history response for the previous customer cannot overwrite the current one", async () => {
    let releaseSara;
    const baseGet = _get;
    _get = (url, cfg) => {
      if (url.includes("/owner/wallet/history/5/")) {
        return new Promise((resolve) => { releaseSara = () => resolve({ data: { transactions: [
          { id: 1, type: "topup", amount: "11.00", note: "SARA-TX", created_at: "2026-09-02T12:30:00Z" },
        ] } }); });
      }
      if (url.includes("/owner/wallet/history/6/")) {
        return Promise.resolve({ data: { transactions: [
          { id: 2, type: "topup", amount: "22.00", note: "OMAR-TX", created_at: "2026-09-02T12:30:00Z" },
        ] } });
      }
      return baseGet(url, cfg);
    };
    const w = await mountWallet();
    await selectSara(w); // Sara history in flight (deferred)
    const omar = w.findAll("button").find((b) => b.text().includes("Omar B"));
    await omar.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("OMAR-TX");
    releaseSara();
    await flushPromises();
    expect(w.text()).toContain("OMAR-TX");
    expect(w.text()).not.toContain("SARA-TX");
  });
});

describe("newwork23-c AdminCommissionSettle money identity", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    confirmMock.mockResolvedValue(true);
    _get = defaultGet;
    _post = () => Promise.resolve({ data: { ok: true } });
  });

  const mountSettle = () => mount(AdminCommissionSettle, {
    props: { tenants: [{ id: 12, name: "Chez Hassan" }] },
  });
  const cta = (w) => w.findAll("button").find((b) => b.text().includes("adminSettleCta"));

  it("refuses a 3dp amount instead of silently rounding it, and names the tenant in the confirm", async () => {
    const w = mountSettle();
    await w.find("select").setValue("12");
    const inputs = w.findAll("input");
    await inputs[0].setValue("10.999");
    await inputs[1].setValue("REF-1");
    await cta(w).trigger("click");
    await flushPromises();
    expect(api.post).not.toHaveBeenCalled();
    expect(confirmMock).not.toHaveBeenCalled();

    await inputs[0].setValue("10.99");
    await cta(w).trigger("click");
    await flushPromises();
    expect(JSON.stringify(confirmMock.mock.calls[0][0])).toContain("Chez Hassan");
    expect(api.post.mock.calls[0][1].amount).toBe("10.99");
  });

  it("refuses a future received-at on a cash top-up", async () => {
    const w = mountSettle();
    await w.findAll("button").find((b) => b.text().includes("adminSettleModeTopup")).trigger("click");
    await w.find("select").setValue("12");
    const inputs = w.findAll("input");
    await inputs[0].setValue("100");
    await inputs[1].setValue("RCPT-1");
    const future = new Date(Date.now() + 86400000).toISOString().slice(0, 16);
    await inputs[2].setValue(future);
    await cta(w).trigger("click");
    await flushPromises();
    expect(api.post).not.toHaveBeenCalled();
    expect(w.text()).toContain("dailyReady.adminTopupFuture");
  });

  it("binds the idempotency key to the payload: same retry reuses, changed payload mints fresh", async () => {
    let calls = 0;
    _post = () => {
      calls += 1;
      return calls <= 2
        ? Promise.reject({ response: { data: { detail: "network" } } })
        : Promise.resolve({ data: { ok: true } });
    };
    const w = mountSettle();
    await w.find("select").setValue("12");
    const inputs = w.findAll("input");
    await inputs[1].setValue("REF-1");
    await cta(w).trigger("click");
    await flushPromises();
    await cta(w).trigger("click"); // exact retry
    await flushPromises();
    expect(api.post.mock.calls[1][1].idempotency_key).toBe(api.post.mock.calls[0][1].idempotency_key);
    await inputs[1].setValue("REF-2"); // changed payload after failure
    await cta(w).trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(3);
    expect(api.post.mock.calls[2][1].idempotency_key).not.toBe(api.post.mock.calls[0][1].idempotency_key);
  });
});

describe("newwork23-c source contracts (CustomerAccount / OwnerCustomers)", () => {
  const here = dirname(fileURLToPath(import.meta.url));
  const read = (rel) => readFileSync(join(here, rel), "utf8");

  it("customer wallet labels earning+cashout and signs cashout as outflow", () => {
    const src = read("../CustomerAccount.vue");
    expect(src).toMatch(/earning:\s*'customerAccount\.walletTxEarning'/);
    expect(src).toMatch(/cashout:\s*'customerAccount\.walletTxCashout'/);
    expect(src).toMatch(/OUTFLOW_TYPES = new Set\(\[[^\]]*'cashout'/);
  });

  it("redeem/send/top-up handlers refuse re-entry while in flight and validate strictly", () => {
    const src = read("../CustomerAccount.vue");
    expect(src).toMatch(/const redeemPoints = async \(\) => \{\s*if \(redeeming\.value\) return;/);
    expect(src).toMatch(/const sendCredit = async \(\) => \{\s*if \(sending\.value\) return;/);
    expect(src).toMatch(/const initTopUp = async \(\) => \{\s*if \(topUpLoading\.value \|\| topUpCoolingDown\.value\) return;/);
    // redeem sends the validated integer, not the raw input binding
    expect(src).toContain("points: pts,");
    expect(src).not.toContain("points: redeemAmount.value,");
  });

  it("grant-points modal traps focus and uses logical margins (RTL)", () => {
    const src = read("../OwnerCustomers.vue");
    expect(src).toContain("useFocusTrap(grantDialogRef");
    expect(src).not.toMatch(/class="ml-1 /);
  });
});
