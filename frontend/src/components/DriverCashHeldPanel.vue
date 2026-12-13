<template>
  <!-- Cash-in-hand (Wave D-A D5): COD cash the driver physically holds and
       owes. Always visible on the driver home — red when > 0 — with the cap
       indicator and the hand-in flow (driver starts it, shows the code,
       admin/restaurant confirms the physical cash). -->
  <section
    class="ui-panel space-y-3 p-4 ui-reveal"
    :class="cash.hasCash ? 'border-red-500/40 bg-red-900/10' : ''"
    :aria-label="t('driver.cashHeldTitle')"
  >
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p class="ui-stat-label">{{ t('driver.cashHeldTitle') }}</p>
        <p
          v-if="cash.known"
          class="mt-1 text-2xl font-bold tabular-nums"
          :class="cash.hasCash ? 'text-red-300' : 'text-emerald-400'"
        >
          {{ fmtMoney(cash.cashHeld) }}
        </p>
        <p v-else class="mt-1 text-sm text-slate-400">
          {{ cash.unavailable ? t('driver.cashHeldUnavailable') : t('common.loading') }}
        </p>
        <p v-if="cash.hasCash" class="mt-0.5 text-xs text-slate-400">
          {{ t('driver.cashHeldHint') }}
        </p>
      </div>
      <button
        v-if="cash.hasCash && !cash.pendingHandIn"
        type="button"
        class="ui-btn-primary ui-press min-h-[48px] shrink-0 px-4 py-2 text-sm disabled:opacity-50"
        :disabled="cash.handInBusy"
        @click="toggleForm"
      >
        {{ t('driver.cashHandInCta') }}
      </button>
    </div>

    <!-- Cap indicator: at/over cap, no new COD jobs until hand-in. -->
    <div v-if="cash.known">
      <div
        class="h-2 overflow-hidden rounded-full bg-slate-700/60"
        role="progressbar"
        :aria-valuenow="Math.round(cash.capRatio * 100)"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-label="t('driver.cashCapLabel', { cap: fmtMoney(cash.cap) })"
      >
        <div
          class="h-full rounded-full transition-all"
          :class="cash.overCap ? 'bg-red-500' : cash.capRatio >= 0.75 ? 'bg-amber-400' : 'bg-emerald-500'"
          :style="{ width: `${Math.round(cash.capRatio * 100)}%` }"
        />
      </div>
      <p class="mt-1 text-[11px] tabular-nums text-slate-500">
        {{ t('driver.cashCapLabel', { cap: fmtMoney(cash.cap) }) }}
        <span v-if="cash.deadline === 'end_of_day'"> · {{ t('driver.cashHandInByEndOfDay') }}</span>
        <span v-else-if="cash.deadline"> · {{ t('driver.cashHandInDeadline', { when: fmtDateTime(cash.deadline) }) }}</span>
        <span v-if="cash.agedHours !== null && cash.hasCash">
          · {{ t('driver.cashAged', { hours: cash.agedHours }) }}
        </span>
      </p>
      <p v-if="cash.overCap" class="mt-1 text-xs font-semibold text-red-300" role="alert">
        {{ t('driver.cashOverCap') }}
      </p>
      <p v-else-if="cash.overdue && cash.hasCash" class="mt-1 text-xs font-semibold text-amber-300" role="alert">
        {{ t('driver.cashOverdue') }}
      </p>
      <p v-else-if="cash.loadError" class="mt-1 text-[11px] text-amber-300" role="status">
        {{ t('driver.cashHeldStale') }}
      </p>
    </div>

    <!-- Pending hand-in: show the code to whoever takes the cash. -->
    <div
      v-if="cash.pendingHandIn"
      class="space-y-2 rounded-2xl border border-amber-500/30 bg-amber-500/8 p-4 text-center"
    >
      <p class="text-xs font-medium text-amber-200">
        {{ t('driver.cashHandInShowCode', { amount: fmtMoney(cash.pendingHandIn.amount) }) }}
      </p>
      <p v-if="cash.pendingHandIn.code" class="text-4xl font-bold tracking-[0.35em] text-white tabular-nums">
        <span class="sr-only">{{ t('driver.cashHandInCode') }}: </span>{{ cash.pendingHandIn.code }}
      </p>
      <p class="text-[11px] text-slate-400">{{ t('driver.cashHandInPendingHint') }}</p>
      <button
        type="button"
        class="ui-btn-outline ui-press min-h-[44px] px-4 py-2 text-xs font-semibold disabled:opacity-50"
        :disabled="cash.handInBusy"
        @click="cash.cancelHandIn()"
      >{{ t('driver.cashHandInCancelCta') }}</button>
    </div>

    <!-- Hand-in amount form (partial hand-in allowed). -->
    <form v-else-if="showForm && cash.hasCash" class="space-y-2" @submit.prevent="submit">
      <label class="block text-xs font-medium text-slate-400" for="driver-cash-hand-in-amount">
        {{ t('driver.cashHandInAmountLabel') }}
      </label>
      <select
        v-if="cash.byTenant.length > 1"
        v-model="tenantInput"
        class="ui-input min-h-[48px] w-full text-base"
        :aria-label="t('driver.cashHandInTenantLabel')"
      >
        <option v-for="row in cash.byTenant" :key="row.tenant_id" :value="row.tenant_id">
          {{ row.restaurant_name || row.tenant_name || row.name || ('#' + row.tenant_id) }} · {{ fmtMoney(row.cash_held) }}
        </option>
      </select>
      <div class="flex gap-2">
        <input
          id="driver-cash-hand-in-amount"
          v-model="amountInput"
          type="number"
          inputmode="decimal"
          min="0"
          step="0.01"
          class="ui-input min-h-[48px] flex-1 text-base tabular-nums"
          :aria-invalid="Boolean(errorMessage)"
        />
        <button
          type="submit"
          class="ui-btn-primary ui-press min-h-[48px] shrink-0 px-4 py-2 text-sm disabled:opacity-50"
          :disabled="cash.handInBusy"
        >
          {{ cash.handInBusy ? t('common.loading') : t('driver.cashHandInConfirmCta') }}
        </button>
      </div>
      <p v-if="errorMessage" class="text-sm text-red-300" role="alert">{{ errorMessage }}</p>
    </form>
    <p v-else-if="errorMessage" class="text-sm text-red-300" role="alert">{{ errorMessage }}</p>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from '../composables/useI18n';
import { useDriverCashStore } from '../stores/driverCash';

defineProps({
  fmtMoney: { type: Function, required: true },
});

const { t, currentLocale } = useI18n();
const cash = useDriverCashStore();

const showForm = ref(false);
const amountInput = ref('');
const tenantInput = ref(null);

const toggleForm = () => {
  showForm.value = !showForm.value;
  if (showForm.value) {
    amountInput.value = String(cash.cashHeld ?? '');
    tenantInput.value = cash.byTenant[0]?.tenant_id ?? null;
  }
};

const ERROR_KEYS = {
  bad_amount: 'driver.cashHandInBadAmount',
  exceeds_held: 'driver.cashHandInExceedsHeld',
  exceeds_cash_held: 'driver.cashHandInExceedsHeld',
  no_cash_held: 'driver.cashHandInExceedsHeld',
  tenant_required: 'driver.cashHandInTenantLabel',
  already_pending: 'driver.cashHandInAlreadyPending',
  unavailable: 'driver.cashHeldUnavailable',
};
const errorMessage = computed(() => {
  if (!cash.handInError) return '';
  return t(ERROR_KEYS[cash.handInError] || 'driver.cashHandInFailed');
});

const fmtDateTime = (iso) => {
  try {
    return new Date(iso).toLocaleString(currentLocale.value || undefined, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return String(iso || '');
  }
};

const submit = async () => {
  const amount = Number(String(amountInput.value).replace(',', '.'));
  const pending = await cash.initiateHandIn(amount, cash.byTenant.length > 1 ? tenantInput.value : null);
  if (pending) showForm.value = false;
};
</script>
