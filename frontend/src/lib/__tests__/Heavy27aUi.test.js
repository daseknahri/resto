// Heavy27-A UI (23 Dec 2026) — dialog keyboard/focus fresh eyes:
// seven aria-modal dialogs had no focus trap, no initial focus and no
// focus return (their @keydown.esc sat on the backdrop, unreachable
// until a click inside); useFocusTrap only wrapped at the ends, so Tab
// from outside walked the background, it never armed when a dialog
// mounted already-open, and unmounting open dropped focus to <body>.
// Plus RTL switch knobs overflowing their track, staff-chat claiming
// aria-modal with no trap/Esc, and the notification inbox at a fixed
// 320px inside a 320px viewport.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { defineComponent, h, nextTick, ref } from "vue";
import { mount } from "@vue/test-utils";
import { useFocusTrap } from "../../composables/useFocusTrap.js";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

function mountTrap({ initiallyOpen = false } = {}) {
  const open = ref(initiallyOpen);
  const Comp = defineComponent({
    setup() {
      const dialogRef = ref(null);
      useFocusTrap(dialogRef, open);
      return () =>
        h("div", [
          open.value
            ? h("div", { ref: dialogRef, role: "dialog" }, [
                h("button", { hidden: true, id: "hidden-btn" }, "hidden"),
                h("button", { id: "first" }, "first"),
                h("button", { id: "last" }, "last"),
              ])
            : null,
        ]);
    },
  });
  // Trigger lives OUTSIDE the dialog subtree (parent page), as in real
  // use: unmounting the dialog must be able to return focus to it.
  const trigger = document.createElement("button");
  trigger.id = "trigger";
  document.body.appendChild(trigger);
  const w = mount(Comp, { attachTo: document.body });
  return { w, open, cleanup: () => trigger.remove() };
}

const tab = (shiftKey = false) =>
  document.dispatchEvent(
    new KeyboardEvent("keydown", { key: "Tab", shiftKey, bubbles: true, cancelable: true }),
  );

describe("heavy27a useFocusTrap", () => {
  it("arms when mounted already-open, skips hidden, traps and returns focus", async () => {
    const { w, open, cleanup } = mountTrap({ initiallyOpen: true });
    await nextTick();
    await nextTick();
    // Initial focus lands on the first VISIBLE control, not the hidden one.
    expect(document.activeElement.id).toBe("first");
    // Tab from the last control wraps to the first.
    document.getElementById("last").focus();
    tab();
    expect(document.activeElement.id).toBe("first");
    // Shift+Tab from the first wraps to the last.
    tab(true);
    expect(document.activeElement.id).toBe("last");
    // Focus outside the dialog (backdrop click / programmatic) is pulled
    // back in instead of Tab walking the page behind the modal.
    document.getElementById("trigger").focus();
    tab();
    expect(document.activeElement.id).toBe("first");
    document.getElementById("trigger").focus();
    tab(true);
    expect(document.activeElement.id).toBe("last");
    w.unmount();
    cleanup();
    void open;
  });

  it("returns focus to the trigger on close and on unmount-while-open", async () => {
    const { w, open, cleanup } = mountTrap();
    const trigger = document.getElementById("trigger");
    trigger.focus();
    open.value = true;
    await nextTick();
    await nextTick();
    expect(document.activeElement.id).toBe("first");
    open.value = false;
    await nextTick();
    expect(document.activeElement.id).toBe("trigger");

    // Re-open, then unmount the whole subtree while still open (route
    // change): focus must go back to the trigger, not drop to <body>.
    trigger.focus();
    open.value = true;
    await nextTick();
    await nextTick();
    expect(document.activeElement.id).toBe("first");
    w.unmount();
    expect(document.activeElement.id).toBe("trigger");
    cleanup();
  });
});

describe("heavy27a dialog adoption", () => {
  it("every formerly untrapped aria-modal dialog uses the trap", () => {
    for (const f of [
      "FiscalReceiptDialog",
      "MenuPhotoImportDialog",
      "OwnerKitchen86Board",
      "OwnerOrders86Board",
      "OwnerOrdersTrackModal",
      "TemplatePickerModal",
      "StaffPinSwitch",
    ]) {
      const src = read(`components/${f}.vue`);
      expect(src, f).toContain("useFocusTrap(");
      expect(src, f).toContain('ref="dialogRef"');
    }
  });

  it("staff chat is a non-modal panel with Escape, not a fake modal", () => {
    const src = read("components/OwnerStaffChat.vue");
    expect(src).not.toContain('aria-modal="true"');
    // Heavy31-A: Escape moved from the panel subtree to the shared
    // stack-aware useEscapeDismiss layer (dead with focus outside).
    expect(src).toContain("useEscapeDismiss(isOpen, close)");
  });

  it("notification inbox has no nested dialog and fits 320px", () => {
    const src = read("components/NotificationInbox.vue");
    expect(src).not.toContain('role="dialog"');
    expect(src).toContain("w-[min(20rem,calc(100vw-1rem))]");
  });
});

describe("heavy27a RTL switch knobs", () => {
  it("loyalty, promotion and winback knobs mirror in RTL", () => {
    const loyalty = read("pages/OwnerLoyalty.vue");
    expect(loyalty.match(/rtl:-translate-x-5/g)).toHaveLength(2);
    expect(loyalty).toContain("start-0.5");
    expect(read("components/OwnerPromotionCard.vue")).toContain("rtl:-translate-x-4");
    const winback = read("components/OwnerWinbackCard.vue");
    expect(winback).toContain("after:start-[2px]");
    expect(winback).toContain("rtl:peer-checked:after:-translate-x-4");
  });
});
