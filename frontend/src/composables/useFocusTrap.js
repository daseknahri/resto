import { onBeforeUnmount, watch, nextTick } from "vue";

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

// Hidden controls must not be trap endpoints: focusing one is a no-op,
// which stranded keyboard users (heavy27-A). checkVisibility covers
// display/visibility/content-visibility in real browsers; the attribute
// checks cover jsdom and aria-hidden subtrees.
const isFocusableVisible = (el) => {
  if (el.closest("[hidden], [aria-hidden='true']")) return false;
  if (typeof el.checkVisibility === "function") {
    return el.checkVisibility({ checkOpacity: false, checkVisibilityCSS: true });
  }
  return true;
};

const visibleFocusable = (container) =>
  Array.from(container.querySelectorAll(FOCUSABLE)).filter(isFocusableVisible);

/**
 * Keyboard focus trap for modal dialogs.
 *
 * @param {Ref<HTMLElement|null>} dialogRef  - Template ref pointing to the dialog container
 * @param {Ref<boolean|any>|Function} openSignal - Truthy (or getter) while open
 *
 * Usage:
 *   const dialogRef = ref(null);
 *   useFocusTrap(dialogRef, showModal);
 *
 * Heavy28-A: stack-aware — only the topmost trap handles Tab/Escape
 * (options.onEscape), options.initialFocus picks the first control.
 * Heavy27-A: arms when mounted already-open, pulls Tab back in when
 * focus is outside the dialog (backdrop click, programmatic move),
 * skips hidden endpoints, and returns focus to the trigger on close
 * AND on unmount-while-open (route change dropped it to <body>).
 */
// Heavy28-A: module-level trap stack. Nested dialogs (Confirm over
// WaiterNewOrder, customize sheet inside it) each registered a document
// Tab handler and ALL of them ran — the outer trap could pull focus out
// of the inner dialog, and Escape could close both layers. Only the
// topmost (most recently activated) trap now handles Tab/Escape.
const trapStack = [];

/**
 * Heavy31-A: Escape-only layer for NON-modal surfaces (chat panel,
 * sheets, menus, tooltip, inline editors). Shares the trap stack, so
 * only the topmost layer answers Escape — a modal above the surface
 * wins, and the surface never double-closes under it (the old
 * subtree @keydown.esc was dead with focus outside, and document
 * handlers fired under modals). No Tab trap, no focus management:
 * callers keep their own focus-in/return behaviour.
 */
export function useEscapeDismiss(openSignal, onEscape) {
  let active = false;
  const entry = {};
  const handler = (e) => {
    if (trapStack[trapStack.length - 1] !== entry) return;
    if (e.key !== 'Escape') return;
    e.preventDefault();
    onEscape();
  };
  const leaveStack = () => {
    const i = trapStack.indexOf(entry);
    if (i >= 0) trapStack.splice(i, 1);
  };
  const activate = () => {
    if (active) return;
    active = true;
    trapStack.push(entry);
    document.addEventListener('keydown', handler);
  };
  const deactivate = () => {
    if (!active) return;
    active = false;
    leaveStack();
    document.removeEventListener('keydown', handler);
  };
  watch(openSignal, (open) => (open ? activate() : deactivate()), { immediate: true });
  onBeforeUnmount(deactivate);
}

export function useFocusTrap(dialogRef, openSignal, options = {}) {
  const { onEscape = null, initialFocus = null } = options;
  let returnFocus = null;
  let active = false;
  const entry = {};
  // Captured at activation: Vue may null the template ref before
  // onBeforeUnmount runs, which would hide that focus was inside.
  let container = null;

  const trap = (e) => {
    if (trapStack[trapStack.length - 1] !== entry) return;
    if (e.key === 'Escape' && onEscape) {
      e.preventDefault();
      onEscape();
      return;
    }
    const box = dialogRef.value || container;
    if (!box || e.key !== 'Tab') return;
    const focusable = visibleFocusable(box);
    if (!focusable.length) {
      e.preventDefault();
      return;
    }
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const inside = box.contains(document.activeElement);
    if (e.shiftKey) {
      if (!inside || document.activeElement === first) { e.preventDefault(); last.focus(); }
    } else if (!inside || document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  const restoreFocus = () => {
    if (returnFocus && returnFocus.isConnected && typeof returnFocus.focus === "function") {
      returnFocus.focus();
    }
    returnFocus = null;
  };

  const activate = async () => {
    if (active) return;
    active = true;
    returnFocus = document.activeElement;
    trapStack.push(entry);
    document.addEventListener('keydown', trap);
    await nextTick();
    if (!active) return;
    container = dialogRef.value;
    // initialFocus (ref or element) preserves deliberate safe defaults —
    // Confirm focuses Cancel, Prompt its input — over first-focusable.
    const preferred = initialFocus?.value ?? initialFocus;
    if (preferred && dialogRef.value?.contains(preferred)) {
      preferred.focus();
    } else if (!dialogRef.value?.contains(document.activeElement)) {
      visibleFocusable(dialogRef.value || document.createElement("div"))[0]?.focus();
    }
  };

  const leaveStack = () => {
    const i = trapStack.indexOf(entry);
    if (i >= 0) trapStack.splice(i, 1);
  };

  const deactivate = () => {
    if (!active) return;
    active = false;
    leaveStack();
    document.removeEventListener('keydown', trap);
    restoreFocus();
  };

  watch(openSignal, (open) => (open ? activate() : deactivate()), { immediate: true });

  onBeforeUnmount(() => {
    const wasActive = active;
    const focusInside = (dialogRef.value || container)?.contains(document.activeElement);
    active = false;
    leaveStack();
    document.removeEventListener('keydown', trap);
    // Only reclaim focus if it was inside the dying dialog (or already
    // dropped to <body> by the DOM removal); never steal it back from
    // a real element the user already moved to.
    const dropped = !document.activeElement || document.activeElement === document.body;
    if (wasActive && (focusInside || dropped)) restoreFocus();
    else returnFocus = null;
  });
}
