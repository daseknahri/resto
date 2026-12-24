<template>
  <!-- ── TABLE QR CODE MODAL — shows a table's ordering-page QR for guests to scan ── -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0 scale-95"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0 scale-95"
    >
      <div
        v-if="qrDataUrl"
        class="fixed inset-0 z-[5000] flex items-center justify-center bg-black/70 p-6 backdrop-blur-sm"
        @click.self="emit('close')"
      >
        <div
          ref="dialogRef"
          class="flex flex-col items-center gap-4 rounded-2xl bg-slate-50 p-6 shadow-2xl"
          role="dialog"
          aria-modal="true"
          :aria-label="t('waiterPage.showQR')"
        >
          <p class="max-w-[calc(100vw-6rem)] break-words text-center text-sm font-semibold text-slate-700">{{ qrTableLabel }}</p>
          <img :src="qrDataUrl" :alt="t('waiterPage.qrCodeAlt', { label: qrTableLabel })" class="h-56 w-56 rounded-lg" />
          <p class="text-xs text-slate-600">{{ t('waiterPage.qrScanHint') }}</p>
          <button
            ref="closeBtn"
            type="button"
            class="ui-touch-target rounded-lg bg-slate-200 px-5 text-sm font-semibold text-slate-700 hover:bg-slate-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-500"
            @click="emit('close')"
          >{{ t('common.close') }}</button>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
// Table QR-code modal of WaiterPage.vue, extracted as a standalone
// presentational child (RISK FE-2). QR generation (`showTableQR`, the
// dynamic `qrcode` import) and the `qrDataUrl`/`qrTableLabel` state stay
// owned by the parent — this component only renders the already-generated
// data URL + label and asks the parent to clear them via the `close` emit.
// No order-entry, cart, payment, or live-order fetch/poll logic here.
import { ref } from 'vue';
import { useI18n } from '../composables/useI18n';
import { useFocusTrap } from '../composables/useFocusTrap';

const { t } = useI18n();

const props = defineProps({
  /** Generated QR-code image data URL. Empty string hides the modal. */
  qrDataUrl: { type: String, default: '' },
  /** Table label shown above the code and in the image's alt text. */
  qrTableLabel: { type: String, default: '' },
});

const emit = defineEmits(['close']);

// Heavy30-A: stack-aware trap (was focus-close-button only: Tab walked
// the background, Escape dead with focus outside, no focus return, and
// a mounted-already-open modal never focused at all). Initial focus
// stays the close button.
const closeBtn = ref(null);
const dialogRef = ref(null);
useFocusTrap(dialogRef, () => props.qrDataUrl, { onEscape: () => emit('close'), initialFocus: closeBtn });
</script>
