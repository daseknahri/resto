/**
 * Unit tests for MarketplaceCheckoutPayNow — the pay-now panel of the Marketplace
 * checkout drawer (RISK FE-2). paymentMethod is a two-way model; the wallet/cash
 * panels + shortfall nudge are gated by parent-computed props.
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k) }),
}));

import MarketplaceCheckoutPayNow from "../MarketplaceCheckoutPayNow.vue";

const base = {
  paymentMethod: "wallet", codEligible: false, codChosen: false, walletCoversTotal: true,
  walletBalance: 200, currency: "DH", orderTotal: 100, walletBalanceNum: 200,
  fmtPrice: (n) => `$${Number(n).toFixed(2)}`,
};
const stubs = { global: { stubs: { RouterLink: { template: "<a><slot /></a>" } } } };
const mountIt = (props = {}) => mount(MarketplaceCheckoutPayNow, { props: { ...base, ...props }, ...stubs });

describe("MarketplaceCheckoutPayNow", () => {
  it("shows the wallet/cash selector only when COD is eligible", () => {
    expect(mountIt({ codEligible: false }).text()).not.toContain("mktMenu.payMethodWallet");
    const w = mountIt({ codEligible: true, paymentMethod: "wallet" });
    const btns = w.findAll('button[aria-pressed]');
    expect(btns).toHaveLength(2);
    expect(btns[0].attributes("aria-pressed")).toBe("true"); // wallet active
  });

  it("replaces the cash option with an explanation while a scheduled order blocks cash", () => {
    // M1: the server ignores cash for scheduled orders (falls back to the wallet), so the
    // selector must not offer it — and the customer is told why instead of silently charged.
    const w = mountIt({ codEligible: true, scheduleBlocksCash: true, paymentMethod: "cash", codChosen: false });
    expect(w.findAll('button[aria-pressed]')).toHaveLength(0);
    expect(w.text()).toContain("mktMenu.cashNotForScheduled");
    // The wallet panel (what will actually be charged) is what shows.
    expect(w.text()).toContain("mktMenu.payFromWalletTitle");
    expect(w.text()).not.toContain("mktMenu.payCashOnHandoverTitle");
  });

  it("shows no schedule/cash note for a customer who was never cash-eligible", () => {
    expect(mountIt({ codEligible: false, scheduleBlocksCash: true }).text()).not.toContain("mktMenu.cashNotForScheduled");
  });

  it("emits update:paymentMethod when a method is chosen", async () => {
    const w = mountIt({ codEligible: true, paymentMethod: "wallet" });
    await w.findAll('button[aria-pressed]')[1].trigger("click"); // cash
    expect(w.emitted("update:paymentMethod")[0]).toEqual(["cash"]);
  });

  it("shows the cash-on-handover panel when cod is chosen", () => {
    expect(mountIt({ codChosen: true }).text()).toContain("mktMenu.payCashOnHandoverTitle");
    // ...and hides the wallet panel in that case.
    expect(mountIt({ codChosen: true }).text()).not.toContain("mktMenu.payFromWalletTitle");
  });

  it("shows the wallet panel with the balance line when cod is not chosen", () => {
    // The balance line is now formatted via fmtPrice(walletBalanceNum) for parity with the
    // shortfall line below (was a raw `${walletBalance} ${currency}` = "200 DH").
    const w = mountIt({ codChosen: false, walletBalanceNum: 200 });
    expect(w.text()).toContain("mktMenu.payFromWalletTitle");
    expect(w.text()).toContain('mktMenu.walletBalanceLine:{"balance":"$200.00"}');
  });

  it("shows the shortfall notice + top-up link only when the wallet is short", () => {
    expect(mountIt({ walletCoversTotal: true }).text()).not.toContain("mktMenu.walletShortNotice");
    const w = mountIt({ walletCoversTotal: false, orderTotal: 100, walletBalanceNum: 70 });
    expect(w.text()).toContain('mktMenu.walletShortNotice:{"amount":"$30.00"}'); // 100 - 70
    expect(w.text()).toContain("mktMenu.topUpWallet");
  });
});

describe("MarketplaceCheckoutPayNow confirmation-COD (21 Dec 2026)", () => {
  it("shows the confirmation-call note when cash needs staff confirmation", () => {
    const w = mountIt({ codEligible: true, codChosen: true, codConfirmationRequired: true });
    expect(w.text()).toContain("cartPage.guestCodConfirmCallNote");
  });

  it("hides the note for trusted COD", () => {
    const w = mountIt({ codEligible: true, codChosen: true, codConfirmationRequired: false });
    expect(w.text()).not.toContain("cartPage.guestCodConfirmCallNote");
  });
});

describe("MarketplaceCheckoutPayNow wallet unavailable (21 Dec 2026)", () => {
  it("disables wallet, shows honest copy and hides top-up shortfall", () => {
    const w = mountIt({
      codEligible: true, paymentMethod: "wallet", codChosen: false,
      walletUnavailable: true, walletCoversTotal: false,
      orderTotal: 100, walletBalanceNum: 70,
    });
    const walletButton = w.findAll("button[aria-pressed]")[0];
    expect(walletButton.attributes("disabled")).toBeDefined();
    expect(walletButton.attributes("aria-pressed")).toBe("false");
    expect(w.text()).toContain("mktMenu.walletUnavailableShort");
    expect(w.text()).toContain("mktMenu.walletUnavailable");
    expect(w.text()).not.toContain("mktMenu.walletShortNotice");
    expect(w.text()).not.toContain("mktMenu.topUpWallet");
  });

  it("cash panel still shows while wallet is unavailable", () => {
    const w = mountIt({
      codEligible: true, paymentMethod: "cash", codChosen: true,
      walletUnavailable: true,
    });
    expect(w.text()).toContain("mktMenu.payCashOnHandoverTitle");
  });
});
