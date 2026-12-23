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
 * Heavy27-A: arms when mounted already-open, pulls Tab back in when
 * focus is outside the dialog (backdrop click, programmatic move),
 * skips hidden endpoints, and returns focus to the trigger on close
 * AND on unmount-while-open (route change dropped it to <body>).
 */
export function useFocusTrap(dialogRef, openSignal) {
  let returnFocus = null;
  let active = false;
  // Captured at activation: Vue may null the template ref before
  // onBeforeUnmount runs, which would hide that focus was inside.
  let container = null;

  const trap = (e) => {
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
    document.addEventListener('keydown', trap);
    await nextTick();
    if (!active) return;
    container = dialogRef.value;
    if (!dialogRef.value?.contains(document.activeElement)) {
      visibleFocusable(dialogRef.value || document.createElement("div"))[0]?.focus();
    }
  };

  const deactivate = () => {
    if (!active) return;
    active = false;
    document.removeEventListener('keydown', trap);
    restoreFocus();
  };

  watch(openSignal, (open) => (open ? activate() : deactivate()), { immediate: true });

  onBeforeUnmount(() => {
    const wasActive = active;
    const focusInside = (dialogRef.value || container)?.contains(document.activeElement);
    active = false;
    document.removeEventListener('keydown', trap);
    // Only reclaim focus if it was inside the dying dialog (or already
    // dropped to <body> by the DOM removal); never steal it back from
    // a real element the user already moved to.
    const dropped = !document.activeElement || document.activeElement === document.body;
    if (wasActive && (focusInside || dropped)) restoreFocus();
    else returnFocus = null;
  });
}
