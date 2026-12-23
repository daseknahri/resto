// Heavy26-A UI (23 Dec 2026) — measured toast clearance.
//
// ToastHost sits above the mobile dock (safe + 5.5rem, safe + 1rem at
// lg), but fixed bottom stacks (menu/dish cart bars, marketplace
// cart + progress strip + back-to-top, owner 86 FAB, staff-chat toggle,
// driver banner/CTA) rise well above that line, so toasts landed on
// top of them — covering the cart total / CTA they often confirm.
// Each stack element registers its measured top edge here; the toast
// host bottom becomes max(dock clearance, highest stack top + 12px)
// via the --ui-toast-offset-px custom property. Measuring the real
// element keeps every breakpoint/safe-area/chip-row height correct
// without duplicating geometry constants per page.
import { onScopeDispose, watch } from "vue";

const clearances = new Map();
let nextId = 0;

function applyClearances() {
  if (typeof document === "undefined") return;
  const style = document.documentElement.style;
  const values = [...clearances.values()].filter((v) => Number.isFinite(v) && v > 0);
  if (!values.length) {
    style.removeProperty("--ui-toast-offset-px");
    return;
  }
  style.setProperty("--ui-toast-offset-px", `${Math.round(Math.max(...values))}px`);
}

// Register (px = distance from viewport bottom to stack top + gap) or
// clear (px = null) one stack's clearance. Exported for tests.
export function registerToastClearance(id, px) {
  if (px == null) clearances.delete(id);
  else clearances.set(id, px);
  applyClearances();
}

export function useToastClearance(elementRef) {
  const id = `toast-clearance-${++nextId}`;
  let observer = null;

  const measure = () => {
    const raw = elementRef?.value;
    const el = raw?.$el ?? raw;
    if (!el || typeof el.getBoundingClientRect !== "function" || typeof window === "undefined") {
      registerToastClearance(id, null);
      return;
    }
    const rect = el.getBoundingClientRect();
    // display:none (e.g. dish bar at sm+) reports a zero rect; an
    // element fully below the fold needs no clearance either.
    if (!rect.height || rect.top >= window.innerHeight) {
      registerToastClearance(id, null);
      return;
    }
    registerToastClearance(id, window.innerHeight - rect.top + 12);
  };

  const observe = () => {
    if (observer) observer.disconnect();
    observer = null;
    const raw = elementRef?.value;
    const el = raw?.$el ?? raw;
    if (el && typeof ResizeObserver !== "undefined" && el instanceof Element) {
      observer = new ResizeObserver(measure);
      observer.observe(el);
    }
    measure();
  };

  watch(() => elementRef?.value, observe, { immediate: true });
  if (typeof window !== "undefined") window.addEventListener("resize", measure);

  onScopeDispose(() => {
    if (observer) observer.disconnect();
    if (typeof window !== "undefined") window.removeEventListener("resize", measure);
    registerToastClearance(id, null);
  });
}
