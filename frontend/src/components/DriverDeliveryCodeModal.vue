<template>
  <!-- Delivery code modal -->
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-[2000] flex items-end justify-center bg-black/60 p-3 backdrop-blur-sm sm:items-center"
      @click.self="requestClose"
    >
      <div
        ref="dialogRef"
        role="dialog"
        aria-modal="true"
        :aria-busy="submitting"
        :aria-label="t('driver.enterDeliveryCode')"
        class="max-h-[92dvh] w-full max-w-sm space-y-4 overflow-y-auto rounded-2xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
      >
        <div>
          <p class="text-sm font-semibold text-white">{{ t('driver.enterDeliveryCode') }}</p>
          <p class="mt-0.5 text-xs text-slate-400">{{ t('driver.codeReminder') }}</p>
        </div>
        <input
          v-model="codeInput"
          type="text"
          inputmode="numeric"
          pattern="[0-9]*"
          class="ui-input text-center text-lg tracking-[0.3em] font-bold"
          :placeholder="t('driver.enterDeliveryCode')"
          :aria-label="t('driver.enterDeliveryCode')"
          :aria-invalid="codeError && codeErrorField === 'code' ? 'true' : undefined"
          :aria-describedby="codeError && codeErrorField === 'code' ? 'driver-code-error' : undefined"
          :disabled="submitting"
          autocomplete="one-time-code"
          maxlength="6"
          @keydown.enter="onSubmit"
        />
        <div v-if="codeError" id="driver-code-error" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
          <p class="text-sm text-red-300">{{ codeError }}</p>
        </div>

        <!-- R6-10: cash collected on handover (COD only) — prefilled with the order
             total; the driver lowers it when the customer short-pays. The backend
             flips the order to PAID only when the collection covers the total. -->
        <div v-if="collectCash" class="space-y-2">
          <!-- Wave D-B: amount due explicit (after partials), tendered/change
               helper, and an explicit full/partial/refused state — an empty
               cash field no longer silently means "collected in full". -->
          <div class="flex items-center justify-between rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2">
            <span class="text-xs font-semibold text-amber-200">{{ t('driver.amountDueLabel') }}</span>
            <span class="text-lg font-bold tabular-nums text-amber-200">{{ fmtMoney(due) }}</span>
          </div>
          <div class="grid grid-cols-3 gap-2" role="radiogroup" :aria-label="t('driver.cashStateLabel')">
            <button
              v-for="st in CASH_STATES"
              :key="st"
              type="button"
              role="radio"
              :aria-checked="cashState === st"
              class="min-h-[44px] rounded-xl border px-2 py-2 text-xs font-bold"
              :class="cashState === st
                ? 'border-emerald-500/60 bg-emerald-900/25 text-emerald-100'
                : 'border-slate-700 bg-slate-800/50 text-slate-300'"
              :disabled="submitting"
              @click="pickCashState(st)"
            >{{ t(`driver.cashState_${st}`) }}</button>
          </div>
          <label class="text-xs font-semibold text-slate-300" for="cash-collected-input">{{ t('driver.cashCollectedLabel') }}</label>
          <input
            id="cash-collected-input"
            v-model="cashCollected"
            type="text"
            inputmode="decimal"
            class="ui-input text-lg font-bold tabular-nums"
            :placeholder="String(due)"
            :aria-label="t('driver.cashCollectedLabel')"
            :aria-invalid="codeError && codeErrorField === 'cashCollected' ? 'true' : undefined"
            :aria-describedby="codeError && codeErrorField === 'cashCollected' ? 'driver-code-error' : undefined"
            :disabled="submitting"
            @input="onCashCollectedInput"
          />
          <p class="text-[11px] text-slate-400">{{ t('driver.cashCollectedHint') }}</p>
          <!-- Short COD cash needs a reason (21 Dec 2026): partial/refused
               is explained to the owner, never a silent unpaid order. -->
          <template v-if="cashState !== 'full'">
            <label class="text-xs font-semibold text-slate-300" for="cash-short-reason-input">{{ t('driver.cashShortReasonLabel') }}</label>
            <input
              id="cash-short-reason-input"
              v-model="cashShortReason"
              type="text"
              maxlength="300"
              class="ui-input"
              :placeholder="t('driver.cashShortReasonPlaceholder')"
              :aria-label="t('driver.cashShortReasonLabel')"
              :aria-invalid="codeError && codeErrorField === 'cashShortReason' ? 'true' : undefined"
              :aria-describedby="codeError && codeErrorField === 'cashShortReason' ? 'driver-code-error' : undefined"
              :disabled="submitting"
            />
          </template>
          <label class="text-xs font-semibold text-slate-300" for="cash-tendered-input">{{ t('driver.tenderedLabel') }}</label>
          <div class="flex gap-2">
            <button
              v-for="chip in [50, 100, 200]"
              :key="chip"
              type="button"
              class="min-h-[44px] flex-1 rounded-xl border border-slate-600 px-2 py-2 text-sm font-bold text-slate-200"
              :disabled="submitting"
              @click="tendered = String(chip)"
            >{{ chip }}</button>
            <button
              type="button"
              class="min-h-[44px] flex-1 rounded-xl border border-slate-600 px-2 py-2 text-sm font-bold text-slate-200"
              :disabled="submitting"
              @click="tendered = String(due)"
            >{{ t('driver.tenderedExact') }}</button>
          </div>
          <input
            id="cash-tendered-input"
            v-model="tendered"
            type="text"
            inputmode="decimal"
            class="ui-input text-lg font-bold tabular-nums"
            :aria-label="t('driver.tenderedLabel')"
            :disabled="submitting"
          />
          <p v-if="change !== null" class="text-sm font-bold" :class="change >= 0 ? 'text-emerald-300' : 'text-red-300'" role="status">
            {{ change >= 0
              ? t('driver.changeDue', { amount: fmtMoney(change) })
              : t('driver.changeShort', { amount: fmtMoney(-change) }) }}
          </p>
        </div>

        <!-- Photo fallback: driver can't get the code → take a photo instead -->
        <div v-if="proofPhotoPreview" class="space-y-2">
          <img :src="proofPhotoPreview" alt="" class="w-full rounded-xl object-cover" style="max-height:120px" />
          <p class="text-[11px] text-slate-400">{{ t('driver.proofPhotoReady') }}</p>
        </div>
        <div v-else class="flex items-center gap-2">
          <div class="flex-1 border-t border-slate-700/60" />
          <span class="text-[11px] text-slate-500 shrink-0">{{ t('driver.proofPhotoOr') }}</span>
          <div class="flex-1 border-t border-slate-700/60" />
        </div>
        <label
          v-if="!proofPhotoPreview"
          class="ui-touch-target flex w-full cursor-pointer items-center justify-center gap-2 rounded-xl border border-slate-600 py-2.5 text-xs text-slate-300 hover:border-slate-400 focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-slate-400"
          :class="{ 'opacity-50 pointer-events-none': submitting }"
        >
          <AppIcon name="camera" class="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
          {{ t('driver.leaveAtDoor') }}
          <input
            ref="proofPhotoInputRef"
            type="file"
            accept="image/*"
            capture="environment"
            class="sr-only"
            :aria-invalid="codeError && codeErrorField === 'proofPhoto' ? 'true' : undefined"
            :aria-describedby="codeError && codeErrorField === 'proofPhoto' ? 'driver-code-error' : undefined"
            :disabled="submitting"
            @change="onProofPhotoSelected"
          />
        </label>
        <button
          v-else
          class="ui-touch-target w-full text-[11px] text-slate-400 hover:text-slate-200 disabled:opacity-50"
          :disabled="submitting"
          @click="clearProofPhoto"
        >
          {{ t('driver.proofPhotoRetake') }}
        </button>

        <div class="flex items-center justify-end gap-2 pt-1">
          <button class="ui-btn-outline ui-press px-3 py-2 text-xs disabled:opacity-50" :disabled="submitting" @click="requestClose">
            {{ t('common.cancel') }}
          </button>
          <button
            class="ui-btn-primary ui-press ui-touch-target inline-flex items-center gap-1.5 px-4 py-2 text-sm disabled:opacity-50"
            style="min-height: 48px"
            :disabled="(!codeInput.trim() && !proofPhotoFile) || submitting"
            :aria-busy="submitting"
            @click="onSubmit"
          >
            <svg v-if="submitting" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-4 w-4 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ submitting ? t('common.loading') : t('common.confirm') }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
// The proof-of-delivery code modal of DriverPage.vue, extracted as a self-contained
// drawer (RISK FE-2). The driver enters the 6-digit delivery PIN, or falls back to a
// proof photo (camera file input) when they can't get the code. Non-money.
//
// The drawer owns the whole modal (Teleport + backdrop + dialog) + its a11y focus
// trap (shared useFocusTrap, keyed on `open`), AND the self-contained photo-proof UI:
// the file input, the object-URL thumbnail lifecycle (create on select, revoke on
// clear / close / unmount) and the file-input reset. The code / error / selected-file
// STATE stays owned by the parent via two-way models — because the parent's
// submitDeliveryCode reads `codeInput` + `proofPhotoFile` and writes `codeError`
// verbatim (that critical delivery-completion path is untouched). The parent also
// keeps open/submitting state, opening (advance('delivered')) and close/return-focus.
//
// The focus trap replaces the parent's old explicit `codeFirstRef.focus()` on open —
// the code input is the dialog's first focusable, so useFocusTrap focuses it anyway.
import { computed, ref, watch, onBeforeUnmount } from 'vue';
import { useI18n } from '../composables/useI18n';
import { useFocusTrap } from '../composables/useFocusTrap';
import AppIcon from './AppIcon.vue';
import { changeDue } from '../lib/deliveryWaveDb';

const { t } = useI18n();

const props = defineProps({
  /** Whether the modal is open (codeModalOpen) — also the focus-trap signal. */
  open: { type: Boolean, default: false },
  /** True while the delivery-code / photo submit is in flight (codeSubmitting). */
  submitting: { type: Boolean, default: false },
  /** R6-10: True when this job is COD (the driver collects cash on handover). */
  collectCash: { type: Boolean, default: false },
  /** R6-10: the order total, used as the cash field's placeholder / default. */
  orderTotal: { type: [String, Number], default: '' },
  /** Wave D-B: explicit amount due (after partials); falls back to orderTotal. */
  amountDue: { type: [String, Number], default: '' },
  /** Money formatter; identity-ish fallback keeps unit mounts simple. */
  fmtMoney: { type: Function, default: (v) => String(v ?? '') },
});

/** The typed delivery PIN (codeInput), two-way — the parent's submit reads it. */
const codeInput = defineModel('codeInput', { type: String, default: '' });
/** The error message (codeError), two-way — the parent's submit writes it. */
const codeError = defineModel('codeError', { type: String, default: '' });
/** Heavy33-A: which field codeError names (code|cashCollected|cashShortReason|proofPhoto|''). */
const codeErrorField = defineModel('codeErrorField', { type: String, default: '' });
/** The selected proof-photo File (proofPhotoFile), two-way — the parent's submit reads it. */
const proofPhotoFile = defineModel('proofPhotoFile', { type: Object, default: null });
/** R6-10: the cash actually collected on handover (cashCollectedInput), two-way —
    the parent's submit reads it. Prefilled with the order total; the driver lowers
    it when the customer short-pays. */
const cashCollected = defineModel('cashCollected', { type: String, default: '' });
/** Wave D-B explicit cash state: full | partial | refused. */
const cashState = defineModel('cashState', { type: String, default: 'full' });
/** Wave D-B tendered amount for the change helper. */
const tendered = defineModel('tendered', { type: String, default: '' });
/** Short-COD reason (partial/refused), two-way — parent submit reads it. */
const cashShortReason = defineModel('cashShortReason', { type: String, default: '' });

const CASH_STATES = ['full', 'partial', 'refused'];
const due = computed(() => {
  const explicit = Number(String(props.amountDue).replace(',', '.'));
  if (props.amountDue !== '' && Number.isFinite(explicit)) return explicit;
  const total = Number(String(props.orderTotal).replace(',', '.'));
  return Number.isFinite(total) ? total : 0;
});
const change = computed(() => changeDue(tendered.value, due.value));
const pickCashState = (st) => {
  cashState.value = st;
  if (st === 'full') cashCollected.value = String(due.value);
  else if (st === 'refused') cashCollected.value = '0';
  else if (cashCollected.value === String(due.value) || cashCollected.value === '0') cashCollected.value = '';
};
// Typing a different collected amount is a partial collection, explicitly.
const onCashCollectedInput = () => {
  const c = Number(String(cashCollected.value).replace(',', '.'));
  if (Number.isFinite(c) && c !== due.value && cashState.value === 'full') cashState.value = 'partial';
};
// Keep the collected amount pinned to the explicit state while open.
watch(() => props.open, (open) => {
  if (open && props.collectCash) pickCashState(cashState.value || 'full');
});

const emit = defineEmits(['close', 'submit']);

// Heavy33-A: every close path (backdrop/cancel/Escape) is guarded while the
// delivery submit is in flight — closing hid the error/success and a reopened
// modal inherited the in-flight state. Success closes via the parent directly.
const requestClose = () => { if (props.submitting) return; emit('close'); };

// Single guarded submit path for both the confirm button and the code field's
// Enter key. The button's :disabled already blocks a click while submitting or
// with no proof, but @keydown.enter bypassed that guard — letting a fast double
// Enter re-fire the parent's (unguarded) submit and double-submit the delivery.
// Mirror the button's disabled condition here so every entry point is gated.
const onSubmit = () => {
  if (props.submitting) return;
  if (!codeInput.value.trim() && !proofPhotoFile.value) return;
  if (props.collectCash && cashState.value === 'partial') {
    const c = Number(String(cashCollected.value).replace(',', '.'));
    if (!Number.isFinite(c) || c < 0) return;
  }
  if (props.collectCash && cashState.value !== 'full'
      && cashShortReason.value.trim().length < 3) {
    codeError.value = t('driver.cashShortReasonRequired');
    codeErrorField.value = 'cashShortReason';
    return;
  }
  emit('submit');
};

// ── Proof-photo UI (self-contained: input ref + object-URL thumbnail) ──
const proofPhotoInputRef = ref(null);
const proofPhotoPreview = ref(''); // Object URL for the in-modal thumbnail

const clearProofPhoto = () => {
  if (proofPhotoPreview.value) URL.revokeObjectURL(proofPhotoPreview.value);
  proofPhotoFile.value = null;
  proofPhotoPreview.value = '';
  if (proofPhotoInputRef.value) proofPhotoInputRef.value.value = '';
};

const onProofPhotoSelected = (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  clearProofPhoto();
  proofPhotoFile.value = file;
  proofPhotoPreview.value = URL.createObjectURL(file);
  // Clear the code input so only one proof path is active at a time.
  codeInput.value = '';
  codeError.value = '';
  codeErrorField.value = '';
};

// Clear the photo when the modal closes (the parent's closeCodeModal used to do
// this); also revoke the object URL on unmount to avoid a leak.
watch(() => props.open, (open) => { if (!open) clearProofPhoto(); });
onBeforeUnmount(() => { if (proofPhotoPreview.value) URL.revokeObjectURL(proofPhotoPreview.value); });

// D-8: Tab focus-trap + open/return focus handling (shared helper), keyed on `open`.
const dialogRef = ref(null);
useFocusTrap(dialogRef, () => props.open, { onEscape: requestClose });
</script>
