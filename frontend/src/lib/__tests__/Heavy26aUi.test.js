// Heavy26-A UI (23 Dec 2026) — heavy25-A residuals + fresh eyes:
// toasts overlapped the menu/dish/marketplace bottom stack (and sat at
// z-40 under every modal, so modal-fired error toasts were invisible),
// marketplace back-to-top sat ON the cart bar covering its price, the
// marketplace stack floated dock-height on desktop where no dock exists,
// desktop fine-pointer targets had no floor, 9/10px badge microtext, and
// fixed chrome printed on every page.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { effectScope, ref } from "vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const css = read("styles/tailwind.css");

describe("heavy26a toast clearance registry", () => {
  it("registry keeps the max clearance and cleans up to no var", async () => {
    const { registerToastClearance } = await import("../../composables/useToastClearance.js");
    const el = document.documentElement;
    registerToastClearance("proof-a", 140);
    registerToastClearance("proof-b", 210);
    expect(el.style.getPropertyValue("--ui-toast-offset-px")).toBe("210px");
    registerToastClearance("proof-b", null);
    expect(el.style.getPropertyValue("--ui-toast-offset-px")).toBe("140px");
    registerToastClearance("proof-a", null);
    expect(el.style.getPropertyValue("--ui-toast-offset-px")).toBe("");
  });

  it("composable measures the stack element top and unregisters on scope stop", async () => {
    const { useToastClearance } = await import("../../composables/useToastClearance.js");
    const bar = ref({
      getBoundingClientRect: () => ({ top: window.innerHeight - 190, height: 52, width: 300 }),
    });
    const scope = effectScope();
    scope.run(() => useToastClearance(bar));
    // 190px from viewport bottom to bar top + 12px gap.
    expect(document.documentElement.style.getPropertyValue("--ui-toast-offset-px")).toBe("202px");
    scope.stop();
    expect(document.documentElement.style.getPropertyValue("--ui-toast-offset-px")).toBe("");
  });

  it("toast host bottom respects measured clearance and sits above modals", () => {
    expect(css).toMatch(/\.ui-toast-host\s*\{[^}]*bottom:\s*max\(calc\(var\(--safe-bottom\) \+ 5\.5rem\), var\(--ui-toast-offset-px, 0px\)\)/);
    expect(css).toMatch(/@media \(min-width: 1024px\)\s*\{\s*\.ui-toast-host\s*\{[^}]*bottom:\s*max\(calc\(var\(--safe-bottom\) \+ 1rem\), var\(--ui-toast-offset-px, 0px\)\)/);
    const toast = read("components/ToastHost.vue");
    // Was z-40: QuickAddSheet z-[3000], checkout, wallet sheet and every
    // dialog backdrop hid modal-fired toasts (e.g. select-required error).
    expect(toast.match(/z-\[10000\]/g)).toHaveLength(2);
    expect(toast).not.toContain("z-40");
  });

  it("every fixed bottom stack registers its clearance", () => {
    expect(read("pages/Menu.vue")).toContain("useToastClearance(menuCartBarRef)");
    expect(read("pages/DishPage.vue")).toContain("useToastClearance(dishBarRef)");
    const mkt = read("pages/MarketplaceMenuPage.vue");
    expect(mkt).toContain("useToastClearance(checkoutTriggerRef)");
    expect(mkt).toContain("useToastClearance(mktStripRef)");
    expect(mkt).toContain("useToastClearance(mktBackTopRef)");
    expect(read("components/OwnerStaffChat.vue")).toContain("useToastClearance(toggleBtnEl)");
    expect(read("pages/OwnerOrders.vue")).toContain("useToastClearance(owner86FabRef)");
    const driver = read("pages/DriverPage.vue");
    expect(driver).toContain("useToastClearance(driverCashBannerRef)");
    expect(driver).toContain("useToastClearance(driverGoOnlineBarRef)");
  });
});

describe("heavy26a marketplace stack over landing dock", () => {
  it("cart/strip/back-to-top use stack classes with lg geometry (no dock at lg)", () => {
    const page = read("pages/MarketplaceMenuPage.vue");
    expect(page).toContain("ui-mkt-cart");
    expect(page.match(/ui-mkt-strip/g)).toHaveLength(2);
    expect(page).not.toContain("margin-bottom: calc(var(--safe-bottom) + 5.15rem)");
    expect(page).not.toContain("bottom: calc(var(--safe-bottom) + 8.75rem)");
    expect(css).toMatch(/\.ui-mkt-cart\s*\{[^}]*margin-bottom:\s*calc\(var\(--safe-bottom\) \+ 5\.15rem\)/);
    expect(css).toMatch(/\.ui-mkt-strip\s*\{[^}]*bottom:\s*calc\(var\(--safe-bottom\) \+ 8\.75rem\)/);
    // Landing dock is lg:hidden: at lg the stack drops to the corner
    // instead of floating 5.15rem/8.75rem above the viewport bottom.
    expect(css).toMatch(/@media \(min-width: 1024px\)\s*\{[^}]*\.ui-mkt-cart\s*\{[^}]*margin-bottom:\s*calc\(var\(--safe-bottom\) \+ 1\.25rem\)/);
    expect(css).toMatch(/\.ui-mkt-strip\s*\{[^}]*bottom:\s*calc\(var\(--safe-bottom\) \+ 4\.85rem\)/);
    expect(css).toMatch(/\.ui-dock-cart-clearance\s*\{[^}]*padding-bottom:\s*calc\(8\.5rem \+ var\(--safe-bottom\)\)/);
  });

  it("back-to-top clears the cart/strip stack and hides under checkout", () => {
    const page = read("pages/MarketplaceMenuPage.vue");
    // Was bottom-[calc(6rem+safe)] end-4: squarely on the cart bar
    // (bottom 5.15rem, ~52px tall) covering its price end.
    expect(page).not.toContain("bottom-[calc(6rem+var(--safe-bottom))]");
    expect(page).toContain("ui-mkt-backtop");
    expect(page).toContain("ui-mkt-backtop--stack");
    expect(page).toMatch(/v-if="showBackToTop && !checkoutOpen"/);
    expect(css).toMatch(/\.ui-mkt-backtop--stack\s*\{[^}]*bottom:\s*calc\(var\(--safe-bottom\) \+ 12\.25rem\)/);
  });
});

describe("heavy26a desktop targets + badge microtext", () => {
  it("fine-pointer floor reaches WCAG AA 24px (chips 31px, links 17px before)", () => {
    expect(css).toMatch(/@media \(pointer: fine\)\s*\{[\s\S]{0,900}min-height:\s*1\.5rem/);
    expect(css).toMatch(/@media \(pointer: fine\)\s*\{[\s\S]{0,900}min-width:\s*1\.5rem/);
    expect(css).toMatch(/@media \(pointer: fine\)\s*\{[\s\S]{0,1200}input\[type="checkbox"\][\s\S]{0,200}width:\s*1rem/);
  });

  it("9/10px badge microtext floors at the house 11px microtext size", () => {
    // 48 uses of text-[9px] + 464 of text-[10px] across 94 files; one
    // unlayered floor aligns them with the 726 existing text-[11px] uses.
    expect(css).toMatch(/\.text-\\\[9px\\\][^{]*\{[^}]*font-size:\s*11px/);
    expect(css).toMatch(/\.text-\\\[10px\\\][^{]*\{[^}]*font-size:\s*11px/);
    expect(css).toMatch(/\.ui-route-badge[^{]*\{[^}]*font-size:\s*11px/);
  });
});

describe("heavy26a print chrome", () => {
  it("fixed dock/toast/cart/dish chrome does not print on every page", () => {
    expect(css).toMatch(/@media print\s*\{[\s\S]{0,400}\.ui-bottom-dock[\s\S]{0,300}display:\s*none/);
    expect(css).toMatch(/@media print\s*\{[\s\S]{0,400}\.ui-toast-host/);
    expect(css).toMatch(/@media print\s*\{[\s\S]{0,400}\.ui-cart-bar/);
    expect(read("components/OwnerStaffChat.vue")).toContain("print:hidden");
    expect(read("pages/OwnerOrders.vue")).toMatch(/owner86FabRef[\s\S]{0,400}print:hidden/);
    expect(read("pages/DriverPage.vue")).toContain("print:hidden");
    expect(read("pages/MarketplaceMenuPage.vue")).toMatch(/ui-mkt-backtop[^"]*print:hidden/);
  });
});
