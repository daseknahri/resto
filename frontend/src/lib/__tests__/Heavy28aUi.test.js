// Heavy28-A UI (23 Dec 2026) — hand-rolled trap migration + nested
// Escape/Tab stacking + SW navigation denylist + form error association.
// Confirm/Prompt/QuickAdd/WalletCharge/WaiterNewOrder (+ promotion /
// happy-hour drawers) each carried a wrap-at-ends-only trap: Tab from
// outside walked the background, WalletCharge had no Escape at all,
// and nested dialogs (Confirm over WaiterNewOrder) fought — both
// document Tab handlers ran, so the outer trap could pull focus out
// of the inner dialog. useFocusTrap is now stack-aware (only the
// topmost trap handles Tab/Escape) with onEscape + initialFocus.
// The SW served the SPA shell for ANY navigation, including /api/,
// /media/ PDFs and Django /admin/ — now denylisted.
/* eslint-disable vue/one-component-per-file -- two trap harness components */
import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { defineComponent, h, nextTick, ref } from "vue";
import { mount } from "@vue/test-utils";
import { useFocusTrap } from "../../composables/useFocusTrap.js";
import { NAVIGATION_DENYLIST } from "../swNavigationDenylist.js";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

const key = (k, shiftKey = false) =>
  document.dispatchEvent(
    new KeyboardEvent("keydown", { key: k, shiftKey, bubbles: true, cancelable: true }),
  );

function mountNested() {
  const outerOpen = ref(true);
  const innerOpen = ref(false);
  const outerEsc = vi.fn();
  const innerEsc = vi.fn();
  const Comp = defineComponent({
    setup() {
      const outerRef = ref(null);
      const innerRef = ref(null);
      useFocusTrap(outerRef, outerOpen, { onEscape: outerEsc });
      useFocusTrap(innerRef, innerOpen, { onEscape: innerEsc });
      return () =>
        h("div", [
          outerOpen.value
            ? h("div", { ref: outerRef, role: "dialog", id: "outer" }, [
                h("button", { id: "outer-first" }, "of"),
                h("button", { id: "outer-last" }, "ol"),
              ])
            : null,
          innerOpen.value
            ? h("div", { ref: innerRef, role: "dialog", id: "inner" }, [
                h("button", { id: "inner-first" }, "if"),
                h("button", { id: "inner-last" }, "il"),
              ])
            : null,
        ]);
    },
  });
  const w = mount(Comp, { attachTo: document.body });
  return { w, outerOpen, innerOpen, outerEsc, innerEsc };
}

describe("heavy28a useFocusTrap stacking", () => {
  it("only the topmost trap handles Tab and Escape", async () => {
    const { w, innerOpen, outerEsc, innerEsc } = mountNested();
    await nextTick(); await nextTick();
    expect(document.activeElement.id).toBe("outer-first");
    innerOpen.value = true;
    await nextTick(); await nextTick();
    expect(document.activeElement.id).toBe("inner-first");
    // Tab at inner last wraps inside inner — outer trap must not pull
    // focus to outer-first.
    document.getElementById("inner-last").focus();
    key("Tab");
    expect(document.activeElement.id).toBe("inner-first");
    // Shift+Tab at inner first wraps to inner last.
    key("Tab", true);
    expect(document.activeElement.id).toBe("inner-last");
    // Escape closes only the inner dialog.
    key("Escape");
    expect(innerEsc).toHaveBeenCalledTimes(1);
    expect(outerEsc).not.toHaveBeenCalled();
    innerOpen.value = false;
    await nextTick(); await nextTick();
    // Outer trap is top again: Escape reaches it, Tab wraps outer.
    key("Escape");
    expect(outerEsc).toHaveBeenCalledTimes(1);
    document.getElementById("outer-last").focus();
    key("Tab");
    expect(document.activeElement.id).toBe("outer-first");
    w.unmount();
  });

  it("initialFocus option wins over first focusable (Confirm cancel / Prompt input)", async () => {
    const open = ref(true);
    const Comp = defineComponent({
      setup() {
        const dialogRef = ref(null);
        const cancelRef = ref(null);
        useFocusTrap(dialogRef, open, { initialFocus: cancelRef });
        return () =>
          h("div", { ref: dialogRef, role: "dialog" }, [
            h("input", { id: "h28-input" }),
            h("button", { ref: cancelRef, id: "h28-cancel" }, "cancel"),
          ]);
      },
    });
    const w = mount(Comp, { attachTo: document.body });
    await nextTick(); await nextTick();
    expect(document.activeElement.id).toBe("h28-cancel");
    w.unmount();
  });
});

describe("heavy28a hand-rolled traps migrated", () => {
  const migrated = [
    "components/ConfirmModal.vue",
    "components/PromptModal.vue",
    "components/QuickAddSheet.vue",
    "components/WalletChargeSheet.vue",
    "components/WaiterNewOrder.vue",
    "components/OwnerPromotionFormDrawer.vue",
    "components/OwnerHappyHourFormDrawer.vue",
  ];
  it.each(migrated)("%s uses useFocusTrap, no hand-rolled trap left", (rel) => {
    const s = read(rel);
    expect(s).toContain("useFocusTrap");
    expect(s).not.toMatch(/const (trapFocus|_trapKeydown|FOCUSABLE|TRAP_SELECTORS|FOCUSABLE_SEL)\b/);
  });

  it("WalletCharge gains Escape-to-close; Waiter customize sheet is its own stacked trap", () => {
    expect(read("components/WalletChargeSheet.vue")).toMatch(/onEscape: requestClose/); // heavy33a: guarded close
    const waiter = read("components/WaiterNewOrder.vue");
    expect(waiter).toMatch(/useFocusTrap\(customizeRef/);
    expect(waiter).not.toContain("@keydown.esc");
  });
});

describe("heavy28a SW navigation denylist", () => {
  const denied = (path) => NAVIGATION_DENYLIST.some((re) => re.test(path));
  it("denies backend/file navigations, allows real SPA routes", () => {
    for (const p of [
      "/api/menu/orders/", "/api-auth/login/", "/media/dishes/x.jpg",
      "/static/admin/css/base.css", "/admin/", "/admin/login/",
      "/robots.txt", "/sitemap.xml", "/manifest.webmanifest",
      "/sw.js", "/assets/index-abc.js", "/receipt.pdf",
    ]) expect(denied(p), p).toBe(true);
    for (const p of [
      "/", "/owner/orders", "/admin-console", "/admin-wallets",
      "/order/chez-hassan", "/orders/ABC-123", "/blog/my-article",
      "/m/menu-slug", "/t/table-1", "/track/token123", "/driver",
      "/waiter", "/signin", "/ride", "/account",
    ]) expect(denied(p), p).toBe(false);
  });

  it("sw.js wires the denylist into NavigationRoute", () => {
    const s = read("sw.js");
    expect(s).toContain("swNavigationDenylist");
    expect(s).toMatch(/NavigationRoute\([\s\S]*?denylist: NAVIGATION_DENYLIST/);
  });
});

describe("heavy28a form error association", () => {
  it("AdminCommissionSettle ties amount/date errors to their fields", () => {
    const s = read("components/AdminCommissionSettle.vue");
    expect(s).toContain("errorField");
    expect(s).toMatch(/:aria-invalid="errorField === 'amount'/);
    expect(s).toMatch(/:aria-invalid="errorField === 'receivedAt'/);
    expect(s).toContain("admin-settle-error");
  });

  it("promotion/happy-hour drawers describe the dialog by their error banner", () => {
    for (const rel of [
      "components/OwnerPromotionFormDrawer.vue",
      "components/OwnerHappyHourFormDrawer.vue",
    ]) {
      const s = read(rel);
      expect(s, rel).toMatch(/:aria-describedby="error \? '[^']+-error' : undefined"/);
      expect(s, rel).toMatch(/id="[^"]+-error"[^>]*role="alert"|role="alert"[^>]*id=/);
    }
  });
});
