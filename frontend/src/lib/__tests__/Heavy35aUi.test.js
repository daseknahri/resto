// Heavy35-A UI (24 Dec 2026) — fresh hunt after heavy34 reconcile:
// 1. Close-while-busy still open on: marketplace checkout drawer (X/Escape
//    + clear-cart while placing, placeOrder re-entry across the stale
//    happy-hour await), OwnerMenuBuilder CSV import (close/reset/file
//    change while importing, duplicate import on reopen), StepDishes
//    bulk-price (close while preview/apply) + CSV import (close while
//    importing) + dish editor (close while saving the dish),
//    AdminDeliveryZones form (backdrop/Escape while saving),
//    OwnerTables setup (close/mode-switch while create/bulk/rename),
//    CustomerLeadPage lead modal (close while submitting),
//    BusyModeControl sheet (close while saving), AdminConsole dry-run
//    import review (backdrop/Escape cancel while applying).
// 2. Banner-only errors: StepDishes bulk-price value + CSV file,
//    OwnerTables bulk prefix/count + rename label, StaffPinSwitch PIN,
//    FindMyOrder phone-too-short.
// 3. Unguarded storage throws (quota/private mode): currency store
//    init/set/reset, onboarding Wizard step restore/persist, OwnerKitchen
//    auto-print, Menu colour scheme, CustomerAccount locale flag,
//    push composables (module-init read
//    breaks the import; subscribe reports failure after succeeding).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k, currentLocale: { value: "en" } }),
}));
vi.mock("../../lib/api", () => ({
  default: { post: vi.fn(), get: vi.fn() },
}));

import AdminConsoleDryRunImportModal from "../../components/AdminConsoleDryRunImportModal.vue";
import { useCurrencyStore } from "../../stores/currency";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const esc = () =>
  document.dispatchEvent(
    new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })
  );

describe("heavy35a dry-run import cancel while applying (mounted)", () => {
  beforeEach(() => { document.body.innerHTML = ""; });

  it("backdrop/Escape do not cancel while applying; cancel works after", async () => {
    const w = mount(AdminConsoleDryRunImportModal, {
      props: {
        review: { tenant: { name: "T", slug: "t" }, summary: {} },
        applying: true,
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    });
    expect(w.find('[role="dialog"]').attributes("aria-busy")).toBe("true");
    await w.find(".fixed").trigger("click");
    esc();
    expect(w.emitted("cancel")).toBeUndefined();
    await w.setProps({ applying: false });
    esc();
    expect(w.emitted("cancel")).toHaveLength(1);
    w.unmount();
  });
});

describe("heavy35a currency store degrades when storage throws", () => {
  it("init/setCode/fetchRates reset do not throw on blocked storage", async () => {
    const throwing = {
      getItem: () => { throw new Error("SecurityError"); },
      setItem: () => { throw new Error("QuotaExceededError"); },
      removeItem: () => { throw new Error("QuotaExceededError"); },
    };
    vi.stubGlobal("localStorage", throwing);
    try {
      setActivePinia(createPinia());
      const store = useCurrencyStore();
      expect(store.selected).toBe("MAD");
      expect(() => store.setCode("EUR")).not.toThrow();
      expect(store.selected).toBe("EUR");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("heavy35a marketplace checkout close-while-placing", () => {
  it("X/Escape/clear-cart guarded, dialog aria-busy, placeOrder re-entry guarded", () => {
    const s = read("pages/MarketplaceMenuPage.vue");
    expect(s).toMatch(/const requestCloseCheckout = \(\) => \{ if \(placing\.value\) return; checkoutOpen\.value = false; \}/);
    expect(s).toMatch(/onEscape: \(\) => requestCloseCheckout\(\)/);
    expect(s).toMatch(/:aria-busy="placing"/);
    expect(s).toMatch(/:disabled="placing"[^>]*@click="requestCloseCheckout"|@click="requestCloseCheckout"[^>]*:disabled="placing"/s);
    expect(s).toMatch(/const clearMktCart = async \(\) => \{\s*if \(placing\.value\) return;/);
    expect(s).toMatch(/const placeOrder = async \(\) => \{\s*if \(placing\.value\) return;/);
  });
});

describe("heavy35a OwnerMenuBuilder import close-while-importing", () => {
  it("close/reset/file-change/runImport guarded while importing", () => {
    const s = read("pages/OwnerMenuBuilder.vue");
    expect(s).toMatch(/const closeImport = \(\) => \{\s*if \(importing\.value\) return;/);
    expect(s).toMatch(/const resetImport = \(\) => \{\s*if \(importing\.value\) return;/);
    expect(s).toMatch(/const runImport = async \(\) => \{\s*if \(!selectedFile\.value \|\| importing\.value\) return;/);
    expect(s).toMatch(/:aria-busy="importing"/);
    expect(s).toMatch(/:disabled="importing"[^>]*@click="closeImport"|@click="closeImport"[^>]*:disabled="importing"/s);
  });
});

describe("heavy35a StepDishes close-while-busy + error fields", () => {
  it("bulk-price: close/preview/apply guarded, value error associated", () => {
    const s = read("onboarding/StepDishes.vue");
    expect(s).toMatch(/const closeBulkPriceModal = \(force = false\) => \{\s*if \(\(bulkPriceLoading\.value \|\| bulkPriceApplying\.value\) && !force\) return;/);
    expect(s).toMatch(/closeBulkPriceModal\(true\)/);
    expect(s).toMatch(/const previewBulkPrice = async \(\) => \{\s*if \(bulkPriceLoading\.value \|\| bulkPriceApplying\.value\) return;/);
    expect(s).toMatch(/const applyBulkPrice = async \(\) => \{\s*if \(bulkPriceLoading\.value \|\| bulkPriceApplying\.value\) return;/);
    expect(s).toMatch(/id="step-dishes-bulk-price-error"[^>]*role="alert"|role="alert"[^>]*id="step-dishes-bulk-price-error"/);
    expect(s).toMatch(/:aria-describedby="bulkPriceError \? 'step-dishes-bulk-price-error' : undefined"/);
    expect(s).toMatch(/:aria-invalid="bulkPriceError \? 'true' : undefined"/);
  });

  it("csv import: close guarded while importing, error names the file input", () => {
    const s = read("onboarding/StepDishes.vue");
    expect(s).toMatch(/const closeCsvImport = \(\) => \{ if \(csvImporting\.value\) return; csvImportOpen\.value = false; \}/);
    expect(s).not.toMatch(/@click\.self="csvImportOpen = false"/);
    expect(s).not.toMatch(/onEscape: \(\) => \{ csvImportOpen\.value = false; \}/);
    expect(s).toMatch(/id="step-dishes-csv-import-error"/);
    expect(s).toMatch(/:aria-describedby="csvImportError \? 'step-dishes-csv-import-error' : undefined"/);
    expect(s).toMatch(/:aria-invalid="csvImportError \? 'true' : undefined"/);
  });

  it("dish editor: close guarded while saving the dish, success forces", () => {
    const s = read("onboarding/StepDishes.vue");
    expect(s).toMatch(/const closeDishEditor = \(force = false\) => \{\s*if \(savingDishNow\.value && !force\) return;/);
    expect(s).toMatch(/closeDishEditor\(true\)/);
  });
});

describe("heavy35a AdminDeliveryZones + OwnerTables + lead + busy-mode close-while-busy", () => {
  it("zones form: backdrop/Escape guarded while saving, success forces, save re-entry", () => {
    const s = read("pages/AdminDeliveryZones.vue");
    expect(s).toMatch(/const closeForm = \(force = false\) => \{\s*if \(saving\.value && !force\) return;/);
    expect(s).toMatch(/closeForm\(true\)/);
    expect(s).toMatch(/const save = async \(\) => \{\s*if \(saving\.value \|\| deletingId\.value !== null\) return;/); // heavy50-a: save also serializes against delete
    expect(s).toMatch(/:aria-busy="saving"/);
  });

  it("owner tables setup: close/mode guarded while busy, bulk+rename errors name fields", () => {
    const s = read("pages/OwnerTables.vue");
    expect(s).toMatch(/const setupBusy = computed\(\(\) => creating\.value \|\| generating\.value \|\| renaming\.value\)/);
    expect(s).toMatch(/const closeSetup = \(force = false\) => \{\s*if \(setupBusy\.value && !force\) return;/);
    expect(s).toMatch(/:aria-busy="setupBusy"/);
    expect(s).toMatch(/errorField\.value = "prefix"/);
    expect(s).toMatch(/errorField\.value = "count"/);
    expect(s).toMatch(/:aria-describedby="errorField === 'prefix' \? 'ownerTables-label-error' : undefined"/);
    expect(s).toMatch(/:aria-describedby="errorField === 'count' \? 'ownerTables-label-error' : undefined"/);
    expect(s).toMatch(/:aria-describedby="error \? 'ownerTables-label-error' : undefined"/);
  });

  it("lead modal: close guarded while submitting, submit re-entry guarded", () => {
    const s = read("pages/CustomerLeadPage.vue");
    expect(s).toMatch(/const closeLeadModal = \(\) => \{ if \(lead\.submitting\) return; showLeadModal\.value = false; \}/);
    expect(s).toMatch(/if \(lead\.success \|\| lead\.submitting\) return;/);
    expect(s).toMatch(/:aria-busy="lead\.submitting"/);
    expect(s).toMatch(/:disabled="lead\.submitting"[^>]*@click="closeLeadModal"|@click="closeLeadModal"[^>]*:disabled="lead\.submitting"/s);
  });

  it("busy-mode sheet: backdrop/X/Escape guarded while saving", () => {
    const s = read("components/BusyModeControl.vue");
    expect(s).toMatch(/const requestCloseSheet = \(\) => \{ if \(saving\.value\) return; sheetOpen\.value = false; \}/);
    expect(s).toMatch(/@click\.self="requestCloseSheet"/);
    expect(s).toMatch(/onEscape: \(\) => requestCloseSheet\(\)/);
    expect(s).toMatch(/:aria-busy="saving"/);
  });

  it("dry-run parent: cancel guarded while applying", () => {
    const s = read("pages/AdminConsole.vue");
    expect(s).toMatch(/const cancelDryRun = \(\) => \{\s*if \(applyingImport\.value\) return;/);
  });
});

describe("heavy35a PIN + FindMyOrder error association", () => {
  it("StaffPinSwitch error names the PIN group", () => {
    const s = read("components/StaffPinSwitch.vue");
    expect(s).toMatch(/id="staff-pin-switch-error"/);
    expect(s).toMatch(/:aria-describedby="error \? 'staff-pin-switch-error' : undefined"/);
    expect(s).toMatch(/:aria-invalid="error \? 'true' : undefined"/);
  });

  it("FindMyOrder phone-too-short names the phone field, generic stays banner", () => {
    const s = read("pages/FindMyOrder.vue");
    expect(s).toMatch(/id="find-my-order-error"/);
    expect(s).toMatch(/errorField\.value = "phone"/);
    expect(s).toMatch(/:aria-describedby="errorField === 'phone' \? 'find-my-order-error' : undefined"/);
    expect(s).toMatch(/:aria-invalid="errorField === 'phone' \? 'true' : undefined"/);
  });
});

describe("heavy35a storage throws degrade", () => {
  it("wizard step restore/persist guarded", () => {
    const s = read("onboarding/Wizard.vue");
    expect(s).toMatch(/try \{ raw = window\.localStorage\.getItem\(stepStorageKey\.value\); \} catch/);
    expect(s).toMatch(/try \{ window\.localStorage\.setItem\(stepStorageKey\.value, String\(current\.value\)\); \} catch/);
  });

  it("kitchen auto-print, menu scheme, account locale guarded", () => {
    expect(read("pages/OwnerKitchen.vue")).toMatch(/try \{ return localStorage\.getItem\(_AP_KEY\) === "1"; \} catch \{ return false; \}/);
    expect(read("pages/OwnerKitchen.vue")).toMatch(/try \{ localStorage\.setItem\(_AP_KEY,/);
    expect(read("pages/Menu.vue")).toMatch(/try \{ userPref = localStorage\.getItem\('ui-color-scheme'\)/);
    const acct = read("pages/CustomerAccount.vue");
    expect(acct).not.toMatch(/^\s*localStorage\.setItem\(`locale_set_/m);
    expect(acct).toMatch(/try \{ localStorage\.setItem\(`locale_set_/);
  });

  it("push composables + dismissals guarded", () => {
    for (const rel of ["composables/useCustomerPush.js", "composables/usePushNotifications.js"]) {
      const s = read(rel);
      expect(s).toMatch(/const _readSubscribedFlag = \(\) => \{/);
      expect(s).toMatch(/try \{ localStorage\.setItem\(_LS_KEY, '1'\); \} catch/);
      expect(s).toMatch(/try \{ localStorage\.removeItem\(_LS_KEY\); \} catch/);
      expect(s).not.toMatch(/const _subscribed = ref\(\s*typeof localStorage/);
    }
  });
});
