<template>
  <div>
    <p class="ui-kicker">{{ t('waiterPage.settleTitle') }}</p>
    <p class="mt-0.5 tabular-nums text-xs text-slate-400">
      {{ order.table_label || ('#' + order.order_number) }} ·
      {{ fmtOrderPrice(settleOutstanding(order), order.currency) }}
    </p>
  </div>
  <!-- Item breakdown -->
  <!-- R10-C / U1: a comped line bills 0 — render it at 0.00 with the Comped
       badge (struck-through name), so the visible lines always sum to the
       outstanding header above. The staff payload already carries
       item.is_comped; the stored subtotal stays at full price. -->
  <ul v-if="order.items?.length" class="max-h-28 overflow-y-auto divide-y divide-slate-700/40 rounded-lg border border-slate-700/50 bg-slate-800/50" :aria-label="t('waiterPage.settleItemsLabel')">
    <li
      v-for="item in order.items"
      :key="item.id"
      class="flex items-center justify-between gap-2 px-2.5 py-1.5 text-xs"
    >
      <!-- POS-KITCHEN 15 Dec: a voided line bills 0 too (it was rendered at
           full price, so the visible lines did not sum to the outstanding
           header and the customer saw a removed dish charged). Mirrors the
           comped-line treatment above. -->
      <span class="min-w-0 truncate text-slate-300"><span class="text-slate-500">{{ item.qty }}×</span> <span :class="(item.is_comped || item.is_voided) ? 'text-slate-500 line-through' : ''">{{ item.dish_name }}</span> <span v-if="item.is_voided" class="ms-1 inline-flex shrink-0 items-center rounded-full border border-red-500/40 bg-red-500/10 px-1.5 py-px text-[10px] font-semibold text-red-300">{{ t('waiterPage.voidedBadge') }}</span> <span v-else-if="item.is_comped" class="ms-1 inline-flex shrink-0 items-center rounded-full border border-slate-600/70 bg-slate-800 px-1.5 py-px text-[10px] font-semibold text-slate-400">{{ t('waiterPage.compedBadge') }}</span></span>
      <span class="shrink-0 tabular-nums" :class="(item.is_comped || item.is_voided) ? 'text-slate-500' : 'text-slate-400'">{{ fmtOrderPrice((item.is_comped || item.is_voided) ? 0 : (item.subtotal ?? item.unit_price * item.qty), order.currency) }}</span>
    </li>
  </ul>
  <!-- Split-by-seat toggle (only for dine-in/table orders with seat data) -->
  <div
    v-if="order.fulfillment_type === 'table'"
    class="flex items-center gap-1.5"
  >
    <button
      type="button"
      class="ui-press ui-touch-target flex-1 rounded-lg border py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-violet-500/60"
      :class="splitBySeatMode
        ? 'border-violet-500/60 bg-violet-500/15 text-violet-300'
        : 'border-slate-600/70 bg-slate-800/60 text-slate-300 hover:border-slate-500 hover:text-slate-100'"
      :disabled="busy"
      @click="toggleSeatSplit"
    >{{ t('waiterPage.splitBySeat') }}</button>
  </div>

  <!-- Seat-split view -->
  <template v-if="splitBySeatMode">
    <div v-if="seatGroupsLoading" class="space-y-1.5">
      <div v-for="i in 2" :key="i" class="ui-skeleton h-10 rounded-lg" />
    </div>
    <div v-else-if="seatGroupsError" class="text-xs text-red-400">{{ seatGroupsError }}</div>
    <div v-else-if="seatGroups.length" class="space-y-1.5">
      <div
        v-for="seat in seatGroups"
        :key="seat.seat"
        class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-700/60 bg-slate-800/50 px-3 py-2"
      >
        <div class="min-w-0 flex-1">
          <p class="text-xs font-semibold text-slate-200">{{ seatGroupLabel(seat) }} <span v-if="isSeatFullyComped(seat)" class="ms-1 inline-flex items-center rounded-full border border-slate-600/70 bg-slate-800 px-1.5 py-px text-[10px] font-semibold text-slate-400">{{ t('waiterPage.compedBadge') }}</span></p>
          <p class="text-[10px] text-slate-500">{{ seat.items.length === 1 ? t('waiterPage.seatItemsCount_one', { n: seat.items.length }) : t('waiterPage.seatItemsCount_other', { n: seat.items.length }) }}</p>
        </div>
        <div class="flex w-full shrink-0 items-center gap-1.5 sm:w-auto">
          <button
            class="ui-press ui-touch-target min-w-0 flex-1 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1.5 text-xs font-semibold text-emerald-300 transition-colors hover:border-emerald-400 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-emerald-500/60 disabled:opacity-50"
            :disabled="busy || seatPayableAmount(seat) <= 0"
            type="button" @click="emit('payCashForSeat', seat)"
          >{{ t('waiterPage.payCash') }}</button>
          <button
            class="ui-press ui-touch-target min-w-0 flex-1 rounded-lg border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 px-2.5 py-1.5 text-xs font-semibold text-[var(--color-secondary)] transition-colors hover:border-[var(--color-secondary)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/60 disabled:opacity-50"
            :disabled="busy || seatPayableAmount(seat) <= 0"
            type="button" @click="emit('payWalletForSeat', seat)"
          >{{ t('waiterPage.payWalletForSeat') }}</button>
          <button
            class="ui-press ui-touch-target min-w-0 flex-1 rounded-lg border border-sky-500/40 bg-sky-500/10 px-2.5 py-1.5 text-xs font-semibold text-sky-300 transition-colors hover:border-sky-400 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-sky-500/60 disabled:opacity-50"
            :disabled="busy || seatPayableAmount(seat) <= 0"
            type="button" @click="emit('payCardForSeat', seat)"
          >{{ t('dailyReady.payCard') }}</button>
        </div>
      </div>
    </div>
    <div v-else class="rounded-lg border border-dashed border-slate-700/60 px-3 py-4 text-center text-xs text-slate-500">{{ t('waiterPage.seatSplitEmpty') }}</div>
  </template>

  <!-- Standard settle controls (hidden when seat-split mode is on) -->
  <template v-else>
    <!-- Cash received input + change calculator -->
    <div class="rounded-lg border border-slate-700/50 bg-slate-800/40 p-3 space-y-2">
      <label class="block text-[11px] font-medium text-slate-400" for="waiter-cash-received">{{ t('waiterPage.cashReceived') }}</label>
      <input
        id="waiter-cash-received"
        v-model="cashReceived"
        type="number"
        inputmode="decimal"
        step="0.01"
        min="0"
        class="w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm tabular-nums text-slate-100 focus:border-[var(--color-secondary)] focus:outline-none"
        :placeholder="fmtOrderPrice(settleOutstanding(order), order.currency)"
        :disabled="busy"
      />
      <p class="text-[11px] leading-relaxed text-slate-500">{{ t('waiterPage.cashReceivedHint') }}</p>
      <div v-if="cashChange !== null" class="flex items-center justify-between text-sm tabular-nums">
        <span class="text-slate-400">{{ t('waiterPage.cashChange') }}</span>
        <span :class="Number(cashChange) >= 0 ? 'font-bold text-emerald-300' : 'font-bold text-red-400'">
          {{ Number(cashChange) >= 0 ? '+' : '' }}{{ fmtOrderPrice(Number(cashChange), order.currency) }}
        </span>
      </div>
    </div>
    <!-- Primary CTA: Cash full amount — one tap.
         Wave M M-21: emits 'full' explicitly — the parent must ignore any stale
         splitAmount typed earlier (the split accordion may have been opened and
         closed without clearing it). The split-section Cash button below passes
         nothing and keeps the typed partial. -->
    <button
      type="button"
      class="ui-press ui-touch-target w-full flex items-center justify-center gap-2 rounded-xl border border-emerald-500/50 bg-emerald-500/15 px-4 py-4 text-emerald-300 transition-colors hover:border-emerald-400 hover:bg-emerald-500/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
      :disabled="busy"
      @click="emit('payCash', 'full')"
    >
      <span class="text-xl" aria-hidden="true">💵</span>
      <span class="text-base font-bold">{{ t('waiterPage.cashFull', { amount: fmtOrderPrice(settleOutstanding(order), order.currency) }) }}</span>
    </button>
    <!-- Secondary CTA: Wallet — equally prominent -->
    <button
      type="button"
      class="ui-press ui-touch-target w-full flex items-center justify-center gap-2 rounded-xl border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 px-4 py-4 text-[var(--color-secondary)] transition-colors hover:border-[var(--color-secondary)] hover:bg-[var(--color-secondary)]/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
      :disabled="busy"
      @click="emit('payWallet')"
    >
      <span class="text-xl" aria-hidden="true">💳</span>
      <span class="text-base font-bold">{{ t('waiterPage.payWalletMethod') }}</span>
    </button>
    <!-- Card (TPE) — recording only, never enters the cash drawer -->
    <button
      type="button"
      class="ui-press ui-touch-target w-full flex items-center justify-center gap-2 rounded-xl border border-sky-500/40 bg-sky-500/10 px-4 py-4 text-sky-300 transition-colors hover:border-sky-400 hover:bg-sky-500/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40"
      :disabled="busy"
      @click="emit('payCard', 'full')"
    >
      <span class="text-base font-bold">{{ t('dailyReady.payCard') }} · {{ fmtOrderPrice(settleOutstanding(order), order.currency) }}</span>
    </button>
    <!-- Collapsible split section -->
    <div class="rounded-lg border border-slate-700/60 bg-slate-800/40">
      <button
        type="button"
        class="ui-press ui-touch-target flex w-full items-center justify-between px-3 py-2.5 text-xs font-semibold text-slate-400 hover:text-slate-200 focus-visible:outline-none"
        :aria-expanded="splitSectionOpen"
        :disabled="busy"
        @click="splitSectionOpen = !splitSectionOpen"
      >
        <span>{{ t('waiterPage.splitSection') }}</span>
        <span class="text-slate-500 transition-transform" :class="splitSectionOpen ? 'rotate-180' : ''">▾</span>
      </button>
      <div v-if="splitSectionOpen" class="space-y-2 px-3 pb-3">
        <label class="block text-xs font-medium text-slate-300" :for="'settle-amount-' + order.id">
          {{ t('waiterPage.splitAmount') }}
        </label>
        <!-- Quick-split buttons: ÷2 ÷3 ÷4 ÷5 -->
        <div class="flex gap-1.5">
          <button
            v-for="n in [2, 3, 4, 5]"
            :key="n"
            type="button"
            class="ui-press ui-touch-target flex-1 rounded-lg border border-slate-600/70 bg-slate-800/60 py-1.5 text-xs font-semibold text-slate-300 transition-colors hover:border-slate-500 hover:text-slate-100 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/60"
            :disabled="busy"
            @click="splitAmount = (settleOutstanding(order) / n).toFixed(2)"
          >÷{{ n }}</button>
        </div>
        <input
          :id="'settle-amount-' + order.id"
          v-model="splitAmount"
          type="number"
          inputmode="decimal"
          step="0.01"
          min="0.01"
          :max="settleOutstanding(order)"
          class="w-full rounded-lg border border-slate-600 bg-slate-800 px-3 py-2 text-sm tabular-nums text-slate-100 focus:border-[var(--color-secondary)] focus:outline-none"
          :disabled="busy"
          :aria-invalid="!splitAmountValid"
          aria-describedby="settle-split-hint"
        />
        <p id="settle-split-hint" class="text-[11px] leading-relaxed" :class="splitAmountValid ? 'text-slate-500' : 'text-amber-300'" :role="splitAmountValid ? undefined : 'alert'">
          {{ splitAmountValid ? t('waiterPage.splitHint') : t('waiterPage.splitAmountInvalid', { amount: fmtOrderPrice(settleOutstanding(order), order.currency) }) }}
        </p>
        <div class="grid grid-cols-3 gap-2 pt-1">
          <button
            class="ui-press ui-touch-target flex flex-col items-center gap-1 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3 py-3 text-emerald-300 transition-colors hover:border-emerald-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
            type="button"
            data-testid="split-pay"
            :disabled="busy || !splitAmountValid"
            @click="emit('payCash')"
          >
            <span class="text-xl" aria-hidden="true">💵</span>
            <span class="text-sm font-semibold">{{ t('waiterPage.payCash') }}</span>
          </button>
          <button
            class="ui-press ui-touch-target flex flex-col items-center gap-1 rounded-xl border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 px-3 py-3 text-[var(--color-secondary)] transition-colors hover:border-[var(--color-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
            type="button"
            data-testid="split-pay"
            :disabled="busy || !splitAmountValid"
            @click="emit('payWallet')"
          >
            <span class="text-xl" aria-hidden="true">💳</span>
            <span class="text-sm font-semibold">{{ t('waiterPage.payWalletMethod') }}</span>
          </button>
          <button
            class="ui-press ui-touch-target flex flex-col items-center gap-1 rounded-xl border border-sky-500/40 bg-sky-500/10 px-3 py-3 text-sky-300 transition-colors hover:border-sky-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40"
            type="button"
            data-testid="split-pay"
            :disabled="busy || !splitAmountValid"
            @click="emit('payCard')"
          >
            <span class="text-sm font-semibold">{{ t('dailyReady.payCard') }}</span>
          </button>
        </div>
      </div>
    </div>
  </template>

  <button
    type="button"
    class="ui-press ui-touch-target w-full px-3 py-2 text-xs font-medium text-slate-400 hover:text-slate-200 focus-visible:outline-none"
    :disabled="busy"
    @click="emit('close')"
  >
    {{ t('common.cancel') }}
  </button>
</template>

<script setup>
// The inner body of WaiterPage.vue's settle sheet (cash / wallet / split-by-seat),
// extracted as a FRAGMENT child (RISK FE-2). Like the customer-rating form, it has
// no wrapper root, so its blocks stay direct children of the parent's role="dialog"
// panel — the panel's `space-y-3` rhythm and the parent-owned focus trap (querying
// that dialog via `settleDialogRef` + the shared FOCUSABLE_BILL selector) are both
// untouched. This is money-path UI, so it owns ZERO payment logic: every settle
// action stays in the parent and is invoked via an emit; the parent keeps the modal
// shell (Teleport / Transition / backdrop), the idempotency-key minting, the seat-
// split fetch, the cashReceived-clear watch, and the settleChooser state.
//
// Two-way form state (cashReceived / splitAmount / splitBySeatMode / splitSectionOpen)
// stays owned by the parent's refs via defineModel, so the parent's handlers read the
// exact same values. `cashChange` (a parent computed) and `settleOutstanding` /
// `fmtOrderPrice` / `seatGroupLabel` (parent helpers) come in as props. Actions are
// emits: close / loadSeatGroups / payCash / payWallet / payCashForSeat / payWalletForSeat.
import { computed } from 'vue';
import { useI18n } from '../composables/useI18n';

const { t } = useI18n();

const props = defineProps({
  /** The order being settled (settleChooser). */
  order: { type: Object, required: true },
  /** Per-seat groupings from the seat-split fetch (seatGroups). */
  seatGroups: { type: Array, default: () => [] },
  /** Whether the seat-split fetch is in flight (seatGroupsLoading). */
  seatGroupsLoading: { type: Boolean, default: false },
  /** Error text for the seat-split fetch, or '' (seatGroupsError). */
  seatGroupsError: { type: String, default: '' },
  /** Change due for the typed cash amount, or null (parent computed cashChange). */
  cashChange: { type: [String, Number], default: null },
  /** Helper: outstanding amount for an order (settleOutstanding). */
  settleOutstanding: { type: Function, required: true },
  /** Helper: format a price in the order's currency (fmtOrderPrice). */
  fmtOrderPrice: { type: Function, required: true },
  /** Helper: human-readable label for a seat group (seatGroupLabel). */
  seatGroupLabel: { type: Function, required: true },
  /** Payment POST in flight: every control disabled, sheet stays open. */
  busy: { type: Boolean, default: false },
});

/** Seat-split mode toggle (splitBySeatMode), two-way. */
const splitBySeatMode = defineModel('splitBySeatMode', { type: Boolean, default: false });
/** Cash-received input (cashReceived), two-way. */
const cashReceived = defineModel('cashReceived', { type: [String, Number], default: '' });
/** "Split amount" accordion open state (splitSectionOpen), two-way. */
const splitSectionOpen = defineModel('splitSectionOpen', { type: Boolean, default: false });
/** Split-amount input (splitAmount), two-way. */
const splitAmount = defineModel('splitAmount', { type: [String, Number], default: '' });

const emit = defineEmits([
  'close', 'loadSeatGroups', 'payCash', 'payWallet', 'payCard', 'payCashForSeat', 'payWalletForSeat', 'payCardForSeat',
]);

// R10-C / U2: a seat whose every line is comped bills 0.00 — mark it free
// explicitly instead of leaving a bare 0.00 that reads like a missing
// price. The amount itself already rides on the row via seatGroupLabel
// ("Seat 1 — MAD 60.00"); the R10-02 backend fix makes that figure net,
// so a fully-comped seat now reads "Seat 1 — MAD 0.00" + this badge.
// (U2 as filed said the rows show no amount — they do, via the label;
// the real gap was the gross figure + the missing free marker.)
const isSeatFullyComped = (seat) =>
  Array.isArray(seat?.items) && seat.items.length > 0 && seat.items.every((i) => i.is_comped);
// R10-10 (W10-J): a fully-comped (0.00) seat still showed enabled Pay Cash /
// Pay Wallet buttons; tapping one silently did nothing (the parent's
// payCashForSeat/payWalletForSeat return early on amount <= 0). CHOICE:
// DISABLE the buttons (not a "nothing to pay" toast) — the Comped badge
// already explains the 0.00, and a disabled button is visible before the
// tap instead of failing after it. The parent's early-return stays as the
// backstop for any other caller. The payable figure is the same one the
// parent guards on: seat.payable (R11-M3: the seat's share of the order
// total incl. its promo/tip shares); when a seat carries no payable,
// fall back to seat.subtotal, then to summing its non-comped lines.
const seatPayableAmount = (seat) => {
  const payable = Number(seat?.payable ?? seat?.subtotal);
  if (Number.isFinite(payable)) return payable;
  return (seat?.items || []).reduce(
    (sum, item) => sum + (item?.is_comped ? 0 : Number(item?.subtotal ?? (item?.unit_price ?? 0) * (item?.qty ?? 0)) || 0),
    0,
  );
};


// Preserve the parent's inline toggle handler verbatim: flip the mode, and when
// turning it ON, ask the parent to (re)load the seat groups.
// Uiux23C: the parent resolves an empty/<=0 split amount to the FULL
// outstanding balance, so an invalid split amount must never reach a
// tender tap. Valid = a number in (0, outstanding].
const splitAmountValid = computed(() => {
  const amt = Number(splitAmount.value);
  return Number.isFinite(amt) && amt > 0
    && amt <= props.settleOutstanding(props.order) + 0.005;
});

const toggleSeatSplit = () => {
  splitBySeatMode.value = !splitBySeatMode.value;
  if (splitBySeatMode.value) emit('loadSeatGroups');
};
</script>
