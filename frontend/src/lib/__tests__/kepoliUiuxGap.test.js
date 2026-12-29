/**
 * UI/UX gap slice (28 Dec 2026, base Menu Pro 45360081): source pins for
 * flows whose behaviour lives in large SFCs without a cheap mount seam.
 * - OwnerOrders correct-method must never offer wallet as a target
 *   (backend rejects cash/card -> wallet with 400; it was a dead button).
 * - OwnerLayout settings menu links Menu Pro (discoverability beyond the
 *   menu-builder toolbar).
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(join(here, rel), "utf8");

describe("kepoli uiux gap pins", () => {
  it("correct-method options are cash/card only, default never wallet", () => {
    const s = read("../../pages/OwnerOrders.vue");
    expect(s).toContain('const correctMethodOptions = ["cash", "card"];');
    expect(s).not.toContain("v-for=\"method in ['cash', 'wallet']\"");
    expect(s).not.toContain('newMethod: p.method === "cash" ? "wallet"');
    expect(s).toContain('newMethod: p.method === "cash" ? "card" : "cash"');
  });

  it("settings menu links Menu Pro hub", () => {
    const s = read("../../layouts/OwnerLayout.vue");
    expect(s).toMatch(/owner-settings-item[^>]*owner-menu-pro/);
    expect(s).toContain('t("menuPro.openHub")');
  });

  it("wallet page gates money sections on the licence flag", () => {
    const s = read("../../pages/OwnerWallet.vue");
    expect(s).toContain('data-testid="wallet-unavailable"');
    expect(s).toContain("wallet_real_money_enabled === true");
    expect(s).not.toMatch(/<section class="ui-panel ui-reveal space-y-3 p-4 md:p-5" style="--ui-delay:120ms">/);
  });
});
