<template>
  <!-- Cashier-mode big-total modal — tap settle button to open -->
  <Teleport to="body">
    <Transition name="ui-fade">
      <div
        v-if="order"
        ref="dialogRef"
        class="fixed inset-0 z-[3500] flex items-end justify-center sm:items-center"
        role="dialog"
        aria-modal="true"
        :aria-label="t('ownerOrders.cashierModalTitle')"
        tabindex="-1"
        @click.self="emit('close')"
        @keydown.esc="emit('close')"
      >
        <div class="absolute inset-0 bg-slate-950/80 backdrop-blur-sm" aria-hidden="true" @click="emit('close')" />
        <div class="relative z-10 max-h-[92dvh] w-full max-w-sm overflow-y-auto rounded-t-3xl border border-slate-700/60 bg-slate-900 px-6 pb-8 pt-6 text-center shadow-2xl sm:rounded-2xl">
          <p class="text-sm font-medium uppercase tracking-widest text-slate-400">{{ t('ownerOrders.cashierModalTitle') }}</p>
          <p class="mt-2 font-mono text-6xl font-extrabold tabular-nums text-emerald-300 sm:text-7xl">
            {{ formatCurrency(outstandingAmount, order.currency) }}
          </p>
          <p v-if="paidSoFar > 0" class="mt-2 text-sm tabular-nums text-slate-400">
            {{ t('ownerOrders.paidLine') }} {{ formatCurrency(paidSoFar, order.currency) }} · {{ t('ownerOrders.total') }} {{ formatCurrency(order.total, order.currency) }}
          </p>
          <p v-if="order.table_label" class="mt-2 text-sm text-slate-400">
            {{ t('ownerOrders.fulfillmentTable', { table: order.table_label }) }}
          </p>
          <p class="mt-1 text-sm text-slate-500">#{{ order.order_number }}</p>
          <!-- Tender: cash into drawer vs card (TPE) recorded only -->
          <div class="mt-6 grid grid-cols-2 gap-2" role="radiogroup" :aria-label="t('dailyReady.cardTender')">
            <button
              type="button"
              role="radio"
              :aria-checked="method === 'cash'"
              class="ui-press rounded-xl border px-3 py-2.5 text-sm font-semibold"
              :class="method === 'cash' ? 'border-emerald-500/60 bg-emerald-500/15 text-emerald-200' : 'border-slate-700 text-slate-300'"
              @click="method = 'cash'"
            >{{ t('ownerOrders.methodCash') }}</button>
            <button
              type="button"
              role="radio"
              :aria-checked="method === 'card'"
              class="ui-press rounded-xl border px-3 py-2.5 text-sm font-semibold"
              :class="method === 'card' ? 'border-sky-500/60 bg-sky-500/15 text-sky-200' : 'border-slate-700 text-slate-300'"
              @click="method = 'card'"
            >{{ t('dailyReady.cardTender') }}</button>
          </div>
          <p v-if="method === 'card'" class="mt-2 text-xs text-slate-400">{{ t('dailyReady.cardTenderHint') }}</p>
          <label class="mt-6 block text-start">
            <span class="text-xs font-medium uppercase tracking-widest text-slate-400">{{ method === 'card' ? t('dailyReady.cardTender') : t('ownerOrders.cashierCashAmount') }}</span>
            <input
              v-model="cashAmount"
              type="number"
              step="0.01"
              min="0"
              inputmode="decimal"
              class="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-end font-mono text-lg tabular-nums text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              :placeholder="outstandingAmount"
            />
          </label>
          <!-- Tendered vs due (uiux23-b): "Cash received" is what the
               customer handed over. Over-tender shows the change to give
               and settles only the collected outstanding -- sending the
               tendered 200 for a 137.50 bill was refused overpay_cash.
               Mirrors the driver delivery-code modal's change helper. -->
          <p
            v-if="method === 'cash' && change !== null"
            class="mt-2 text-sm font-bold tabular-nums"
            :class="change >= 0 ? 'text-emerald-300' : 'text-amber-300'"
            role="status"
          >
            {{ change >= 0
              ? t('driver.changeDue', { amount: formatCurrency(change.toFixed(2), order.currency) })
              : t('driver.changeShort', { amount: formatCurrency((-change).toFixed(2), order.currency) }) }}
          </p>
          <div class="mt-6 flex gap-3">
            <button
              type="button"
              class="ui-btn-outline ui-press flex-1 py-3 text-sm"
              @click="emit('close')"
            >{{ t('common.cancel') }}</button>
            <button
              type="button"
              class="ui-press flex-[2] rounded-xl bg-emerald-600 py-3 text-sm font-semibold text-white shadow-md hover:bg-emerald-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              :disabled="settling"
              @click="onSettle"
            >
              <span v-if="settling" class="inline-block animate-spin h-4 w-4 border-2 border-white/60 border-t-white rounded-full me-2 align-middle" aria-hidden="true" />
              {{ t('ownerOrders.markPaid') }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
// Cashier-mode big-total modal of OwnerOrders.vue, extracted as a standalone
// presentational child (RISK FE-2). The `cashierOrder` state, the settle API
// call (`settleOrder`) and the `settlingOrderId` guard all stay owned by the
// parent (OwnerOrders.vue) — this component only renders the big-total screen
// for whatever order the parent passes in, and asks the parent to close it or
// settle it via emits. `formatCurrency` is passed down as a function (same
// convention as DriverPageDeliveryHistory's `fmtMoney`) so currency formatting
// stays single-sourced in the parent.
import { computed, ref, watch, nextTick } from 'vue';
import { useI18n } from '../composables/useI18n';

const { t } = useI18n();

const props = defineProps({
  /** The order driving the modal ({ total, outstanding, amount_paid, currency, table_label, order_number, status, id }); null = closed. */
  order: { type: Object, default: null },
  /** True while this order's settle request is in flight (drives the spinner + disabled state). */
  settling: { type: Boolean, default: false },
  /** Currency formatter (amount, currency) => string, owned by the parent. */
  formatCurrency: { type: Function, required: true },
});

const emit = defineEmits(['close', 'settle']);

// R11-01: the big number is the NET outstanding (already in the payload
// via R10-09), not the gross total; the total + paid-so-far ride as a
// sub-line. The cash input is prefilled with the outstanding — the
// remainder the owner collects at the table — and travels with the
// settle emit as cashAmount (null when cleared).
const outstandingAmount = computed(() => {
  const o = props.order;
  if (!o) return '0.00';
  // Next21 B fresh: drifted outstanding ("NaN"/"Infinity"/negative)
  // rendered as the big number and prefilled the cash input. Only
  // finite non-negative money counts; drift falls back to a finite
  // total, else 0.00 -- never collect against a non-number.
  const finite = (v) => {
    const n = Number(v);
    return Number.isFinite(n) && n >= 0 ? n.toFixed(2) : null;
  };
  return finite(o.outstanding) ?? finite(o.total) ?? '0.00';
});
const paidSoFar = computed(() => {
  const o = props.order;
  if (!o) return 0;
  return Math.max(0, (Number(o.total) || 0) - (Number(outstandingAmount.value) || 0));
});
const cashAmount = ref('');
const method = ref('cash');
// Tendered minus outstanding (cash only): >= 0 is change to give back,
// < 0 is still short. Null when the field is empty/non-numeric.
const change = computed(() => {
  if (cashAmount.value === '' || cashAmount.value === null) return null;
  const tendered = Number(cashAmount.value);
  const due = Number(outstandingAmount.value);
  if (!Number.isFinite(tendered) || !Number.isFinite(due)) return null;
  return Math.round((tendered - due) * 100) / 100;
});
// Settle records the COLLECTED amount: cap an over-tender at the
// outstanding (the excess is change, never drawer money -- the BE
// refuses overpay_cash). A short tender travels as typed (partial).
const onSettle = () => {
  const tendered = Number(cashAmount.value);
  const due = Number(outstandingAmount.value);
  const collected = cashAmount.value === '' || cashAmount.value === null
    ? null
    : (Number.isFinite(tendered) && Number.isFinite(due) && tendered > due
      ? outstandingAmount.value
      : cashAmount.value);
  emit('settle', method.value === 'card'
    ? { order: props.order, cashAmount: collected, method: 'card' }
    : { order: props.order, cashAmount: collected });
};
watch(() => props.order, (o) => {
  cashAmount.value = o ? String(outstandingAmount.value ?? '') : '';
  method.value = 'cash';
}, { immediate: true });

// Focus the dialog when it opens so Esc-to-close fires and assistive tech lands
// inside the modal (mirrors the focus handling on the app's other dialogs).
const dialogRef = ref(null);
watch(() => props.order, (o) => { if (o) nextTick(() => dialogRef.value?.focus()); }, { immediate: true });
</script>
