// Heavy24-A UI (23 Dec 2026) — fresh-eyes mobile/a11y/onboarding visual:
// fixed bottom bars ignored the dock + safe-area (overlap on notched
// phones), .safe-b was used but never defined, dialog vh sizing clipped
// under mobile browser chrome, toasts covered the mobile dock, the
// onboarding step rail never scrolled the active step into view, and
// several search fields were placeholder-only. Source contracts in the
// Heavy24C style.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const css = read("styles/tailwind.css");

describe("heavy24a-ui safe-area bottom bars", () => {
  it(".safe-b is defined (DriverPage bar + DriverOfferModal used a dead class)", () => {
    expect(css).toMatch(/\.safe-b\s*\{[^}]*padding-bottom:\s*calc\(var\(--safe-b-pad,[^)]*\)\s*\+\s*var\(--safe-bottom\)\)/);
    const offer = read("components/DriverOfferModal.vue");
    expect(offer).toContain("--safe-b-pad: 2rem");
  });
  it("menu + dish cart bars clear dock + safe-area on notched phones", () => {
    // Was bottom-[5.15rem]: dock is 64px + safe inset (34px notched =
    // 98px top edge), so the bar overlapped the dock by ~16px.
    expect(read("pages/Menu.vue")).toContain("bottom-[calc(5.15rem+var(--safe-bottom))]");
    expect(read("pages/DishPage.vue")).toContain("bottom-[calc(5.15rem+var(--safe-bottom))]");
  });
  it("marketplace cart/strips/scroll-top clear the landing dock", () => {
    const page = read("pages/MarketplaceMenuPage.vue");
    // Cart was margin-bottom safe+1rem: parked ON the lg:hidden dock.
    // Heavy26-A moved the geometry into .ui-mkt-cart/.ui-mkt-strip CSS
    // classes (lg drops the stack to the corner; back-to-top lifted
    // above the stack instead of sitting on the cart bar).
    expect(page).toContain("ui-mkt-cart");
    expect(css).toMatch(/\.ui-mkt-cart\s*\{[^}]*margin-bottom:\s*calc\(var\(--safe-bottom\) \+ 5\.15rem\)/);
    expect(page).not.toContain("bottom: calc(var(--safe-bottom) + 4.5rem)");
    expect(css).toMatch(/\.ui-mkt-strip\s*\{[^}]*bottom:\s*calc\(var\(--safe-bottom\) \+ 8\.75rem\)/);
    expect(page).toContain("ui-mkt-backtop--stack");
    // Root clearance: pb-32 utility silently beat ui-safe-bottom.
    expect(page).toContain("ui-dock-cart-clearance");
    expect(css).toMatch(/\.ui-dock-cart-clearance\s*\{[^}]*padding-bottom:\s*calc\(12\.5rem \+ var\(--safe-bottom\)\)/);
  });
  it("owner FAB + staff chat + driver banner clear dock/bar + safe-area", () => {
    expect(read("pages/OwnerOrders.vue")).toContain("bottom-[calc(5.5rem+var(--safe-bottom))] end-4 md:bottom-6");
    const chat = read("components/OwnerStaffChat.vue");
    expect(chat.match(/bottom-\[calc\(5rem\+var\(--safe-bottom\)\)\] end-3/g)).toHaveLength(2);
    expect(read("pages/DriverPage.vue")).toContain("bottom-[calc(4.5rem+var(--safe-bottom))]");
  });
  it("flush bottom sheets pad content past the home indicator", () => {
    expect(read("components/BusyModeControl.vue")).toContain("pb-[calc(1.25rem+var(--safe-bottom))]");
    expect(read("components/BusyModeControl.vue")).toContain("sm:pb-5");
    expect(read("components/WalletChargeSheet.vue")).toContain("pb-[calc(1.25rem+var(--safe-bottom))]");
    expect(read("pages/CustomerLeadPage.vue")).toContain("pb-[calc(1rem+var(--safe-bottom))]");
  });
});

describe("heavy24a-ui toast clears the mobile dock", () => {
  it("toast host sits above the dock until lg (landing dock is lg:hidden)", () => {
    expect(css).toMatch(/\.ui-toast-host\s*\{[^}]*bottom:\s*max\(calc\(var\(--safe-bottom\) \+ 5\.5rem\), var\(--ui-toast-offset-px, 0px\)\)/);
    expect(css).toMatch(/@media \(min-width: 1024px\)\s*\{\s*\.ui-toast-host\s*\{[^}]*bottom:\s*max\(calc\(var\(--safe-bottom\) \+ 1rem\), var\(--ui-toast-offset-px, 0px\)\)/);
    const toast = read("components/ToastHost.vue");
    expect(toast.match(/ui-toast-host/g)).toHaveLength(2);
    expect(toast).not.toContain('style="bottom: calc(var(--safe-bottom) + 1rem)"');
  });
});

describe("heavy24a-ui dialog viewport sizing", () => {
  it("no vh-sized dialogs/sheets remain (92vh clips under mobile chrome)", () => {
    const files = [
      "components/AdminConsoleDeliveryPricingDrawer.vue",
      "components/AdminConsoleLiveOrdersModal.vue",
      "components/CustomerAuthModal.vue",
      "components/FiscalReceiptDialog.vue",
      "components/MenuPhotoImportDialog.vue",
      "components/NotificationInbox.vue",
      "components/OwnerHappyHourFormDrawer.vue",
      "components/OwnerPromotionFormDrawer.vue",
      "components/OwnerStaffChat.vue",
      "components/QuickAddSheet.vue",
      "components/TemplatePickerModal.vue",
      "components/WaiterNewOrder.vue",
      "onboarding/StepCategories.vue",
      "onboarding/StepDishes.vue",
      "onboarding/StepSuperCategories.vue",
      "pages/Cart.vue",
      "pages/CustomerAccount.vue",
      "pages/CustomerLeadPage.vue",
      "pages/DishPage.vue",
      "pages/OwnerMenuBuilder.vue",
      "pages/OwnerTables.vue",
      "pages/RidePage.vue",
      "pages/SendPackagePage.vue",
      "pages/WaiterPage.vue",
      "pages/OwnerKitchen.vue",
    ];
    for (const f of files) {
      expect(read(f), f).not.toMatch(/(?:max-h|min-h|h)-\[\d+vh\]/);
      expect(read(f), f).not.toContain("100vh");
    }
    expect(read("components/CustomerAuthModal.vue")).toContain("max-h-[92dvh]");
  });
});

describe("heavy24a-ui onboarding rail + search labels", () => {
  it("wizard scrolls the active step into view (mobile rail is 200px/step)", () => {
    const wizard = read("onboarding/Wizard.vue");
    expect(wizard).toContain('ref="stepRailRef"');
    expect(wizard).toContain("scrollIntoView");
    expect(wizard).toContain("prefers-reduced-motion");
  });
  it("placeholder-only search fields carry an aria-label (existing copy)", () => {
    expect(read("onboarding/StepCategories.vue")).toMatch(/type="search"[^>]*:aria-label="t\('common\.search'\)"/);
    expect(read("onboarding/StepDishes.vue")).toMatch(/type="search"[^>]*:aria-label="t\('common\.search'\)"/);
    // OwnerTables + WaiterPage search already carry sr-only labels — clean.
    const admin = read("pages/AdminConsole.vue");
    expect(admin.match(/type="search"[^>]*aria-label=/g)).toHaveLength(3);
  });
});

describe("heavy24a-ui platform visual defaults", () => {
  it("text-size-adjust + tap highlight + forced-colors focus", () => {
    expect(css).toContain("-webkit-text-size-adjust: 100%");
    expect(css).toContain("-webkit-tap-highlight-color: transparent");
    expect(css).toMatch(/@media \(forced-colors: active\)/);
    expect(css).toMatch(/forced-colors: active\)[\s\S]{0,600}:focus-visible[\s\S]{0,200}outline: 2px solid Highlight/);
  });
});
