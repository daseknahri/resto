<template>
  <Teleport to="body">
    <Transition name="confirm-fade">
      <div
        v-if="modal.visible.value"
        class="fixed inset-0 z-[9990] flex items-center justify-center p-4 backdrop-blur-sm"
        style="background-color: var(--color-overlay)"
        role="presentation"
        @click.self="cancel"
      >
        <div
          ref="dialogRef"
          role="alertdialog"
          aria-modal="true"
          tabindex="-1"
          :aria-labelledby="dialogTitleId"
          :aria-describedby="modal.options.value.body ? dialogBodyId : undefined"
          class="confirm-dialog ui-glass w-full max-w-sm"
        >
          <!-- Header -->
          <div class="border-b border-slate-800 px-5 py-4">
            <h2 :id="dialogTitleId" class="text-base font-semibold text-slate-100">
              {{ modal.options.value.title || t("confirmModal.defaultTitle") }}
            </h2>
          </div>

          <!-- Body -->
          <div class="px-5 py-4">
            <p :id="dialogBodyId" class="ui-subtle">
              {{ modal.options.value.body || t("confirmModal.defaultBody") }}
            </p>
          </div>

          <!-- Actions -->
          <div class="flex items-center justify-end gap-3 border-t border-slate-800 px-5 py-3">
            <button
              ref="cancelBtnRef"
              class="ui-btn-outline ui-touch-target px-4 text-sm"
              @click="cancel"
            >
              {{ modal.options.value.cancelLabel || t("common.cancel") }}
            </button>
            <button
              class="ui-touch-target px-4 text-sm"
              :class="modal.options.value.danger !== false ? 'ui-btn-danger' : 'ui-btn-primary'"
              @click="ok"
            >
              {{ modal.options.value.confirmLabel || t("confirmModal.confirmBtn") }}
              <span v-if="modal.options.value.danger !== false" class="sr-only">{{ t("confirmModal.dangerHint") }}</span>
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { ref } from "vue";
import { useI18n } from "../composables/useI18n";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useFocusTrap } from "../composables/useFocusTrap";

const { t } = useI18n();
const modal = useConfirmModal();

const dialogTitleId = "confirm-modal-title";
const dialogBodyId  = "confirm-modal-body";

const cancelBtnRef = ref(null);
const dialogRef    = ref(null);

// Heavy28-A: shared stack-aware trap; Cancel is the safe initial focus
// for a destructive confirm, Escape cancels only this layer.
const ok     = () => modal._settle(true);
const cancel = () => modal._settle(false);

useFocusTrap(dialogRef, () => modal.visible.value, {
  onEscape: cancel,
  initialFocus: cancelBtnRef,
});
</script>

<style scoped>
/* Backdrop fade */
.confirm-fade-enter-active,
.confirm-fade-leave-active {
  transition: opacity var(--motion-fast, 180ms) ease;
}
.confirm-fade-enter-from,
.confirm-fade-leave-to {
  opacity: 0;
}

/* Dialog panel scale + fade entry */
.confirm-fade-enter-active .confirm-dialog {
  transition:
    opacity var(--motion-base, 260ms) var(--ease-fluid, cubic-bezier(0.22, 1, 0.36, 1)),
    transform var(--motion-base, 260ms) var(--ease-fluid, cubic-bezier(0.22, 1, 0.36, 1));
}
.confirm-fade-leave-active .confirm-dialog {
  transition:
    opacity var(--motion-fast, 180ms) ease,
    transform var(--motion-fast, 180ms) ease;
}
.confirm-fade-enter-from .confirm-dialog {
  opacity: 0;
  transform: scale(0.94) translateY(8px);
}
.confirm-fade-leave-to .confirm-dialog {
  opacity: 0;
  transform: scale(0.96);
}

/* Respect prefers-reduced-motion: suppress transform, keep opacity */
@media (prefers-reduced-motion: reduce) {
  .confirm-fade-enter-active .confirm-dialog,
  .confirm-fade-leave-active .confirm-dialog {
    transition: opacity var(--motion-fast, 180ms) ease;
  }
  .confirm-fade-enter-from .confirm-dialog,
  .confirm-fade-leave-to .confirm-dialog {
    transform: none;
  }
}
</style>
