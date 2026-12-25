<template>
  <!-- Daily-readiness P1-1: cashier confirms a driver's COD hand-in.
       Visually distinct from driver cash-OUT (amber, cash comes IN).
       Contract (fix-be-record.md #1): GET /owner/driver-cash-handin/
       pending list WITHOUT codes; POST .../confirm/ {code, handin_id?}.
       Reject has no owner endpoint in the BE contract yet: the button
       posts to the assumed /owner/driver-cash-handin/reject/ {handin_id}
       and degrades to an honest message on 404/405. -->
  <section class="ui-panel ui-reveal space-y-3 border-amber-500/30 p-4 md:p-5" style="--ui-delay:60ms">
    <div class="flex items-start justify-between gap-3">
      <div class="space-y-0.5">
        <p class="ui-kicker text-amber-300">{{ t('dailyReady.handinTitle') }}</p>
        <p class="ui-subtle text-xs">{{ t('dailyReady.handinHint') }}</p>
      </div>
      <button
        type="button"
        class="ui-btn-outline ui-press ui-touch-target shrink-0 px-3 py-1.5 text-xs disabled:opacity-50"
        :disabled="loading"
        @click="fetchPending"
      >{{ t('common.refresh') }}</button>
    </div>

    <!-- Cash still with drivers (from Z-report driver_cash, passed by parent) -->
    <div v-if="heldByDriver.length" class="space-y-1.5">
      <p class="text-xs font-semibold text-slate-300">{{ t('dailyReady.handinHeldTitle') }}</p>
      <ul class="space-y-1">
        <li
          v-for="row in heldByDriver"
          :key="row.driverId ?? row.driverName"
          class="flex items-center justify-between gap-3 rounded-lg border border-slate-700/50 bg-slate-800/40 px-3 py-2 text-sm"
        >
          <span class="min-w-0 truncate text-slate-200">{{ row.driverName || ('#' + row.driverId) }}</span>
          <span class="shrink-0 font-bold tabular-nums text-amber-300">{{ fmtMoney(row.amount) }}</span>
        </li>
      </ul>
    </div>

    <p v-if="loading" class="text-xs text-slate-400" role="status">{{ t('common.loading') }}</p>
    <div v-else-if="loadError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
      <p class="flex-1 text-xs text-red-300">{{ t('dailyReady.handinLoadFailed') }}</p>
      <button type="button" class="shrink-0 text-xs font-semibold text-red-300 underline" @click="fetchPending">{{ t('common.retry') }}</button>
    </div>
    <template v-else>
      <p v-if="!pending.length" class="ui-empty-state rounded-xl px-3 py-3 text-center text-xs text-slate-400">
        {{ t('dailyReady.handinPendingEmpty') }}
      </p>
      <ul v-else class="space-y-1.5">
        <li
          v-for="h in pending"
          :key="h.id"
          class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/25 bg-amber-500/5 px-3 py-2 text-sm"
        >
          <span class="min-w-0">
            <span class="font-medium text-slate-100">{{ h.driver_name || ('#' + h.driver_id) }}</span>
            <span class="ms-2 text-[11px] text-slate-400">
              {{ t('dailyReady.handinWaiting', { min: waitingMin(h) }) }}
              <template v-if="h.expires_at"> · {{ t('dailyReady.handinExpiresAt', { time: fmtTime(h.expires_at) }) }}</template>
            </span>
          </span>
          <span class="flex shrink-0 items-center gap-2">
            <span class="font-bold tabular-nums text-amber-200">{{ fmtMoney(h.amount) }}</span>
            <button
              type="button"
              class="ui-press rounded-lg border border-red-500/40 px-2.5 py-1 text-[11px] font-semibold text-red-300 hover:bg-red-500/10 disabled:opacity-50"
              :disabled="busy"
              @click="rejectHandIn(h)"
            >{{ t('dailyReady.handinReject') }}</button>
          </span>
        </li>
      </ul>

      <div class="flex gap-2">
        <input
          v-model.trim="code"
          inputmode="numeric"
          maxlength="12"
          class="ui-input flex-1 py-2 text-sm"
          :placeholder="t('dailyReady.handinCodePlaceholder')"
          :aria-label="t('dailyReady.handinCodePlaceholder')"
          @keyup.enter="confirmHandIn"
        />
        <button
          type="button"
          class="ui-press ui-touch-target shrink-0 rounded-xl border border-amber-500/50 bg-amber-500/15 px-4 text-sm font-semibold text-amber-200 disabled:opacity-50"
          :disabled="!code || busy"
          @click="confirmHandIn"
        >{{ t('dailyReady.handinConfirm') }}</button>
      </div>
    </template>

    <p v-if="lastConfirmed" class="rounded-xl border border-emerald-500/30 bg-emerald-500/8 px-3 py-2.5 text-xs text-emerald-200" role="status">
      {{ t('dailyReady.handinConfirmed', { amount: fmtMoney(lastConfirmed.amount), name: lastConfirmed.driver_name || ('#' + lastConfirmed.driver_id) }) }}
      <template v-if="lastConfirmed.confirmed_by_role">
        · {{ t('dailyReady.handinConfirmedBy', { role: lastConfirmed.confirmed_by_role }) }}
      </template>
      <template v-if="lastConfirmed.confirmed_at"> · {{ fmtTime(lastConfirmed.confirmed_at) }}</template>
    </p>
    <div v-if="error" class="rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
      <p class="text-xs text-red-300">{{ error }}</p>
    </div>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue';
import { useI18n } from '../composables/useI18n';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useToastStore } from '../stores/toast';
import api from '../lib/api';
import { formatCurrencyString } from '../lib/intlFormatters';

const props = defineProps({
  /** [{driverId, driverName, amount}] from Z-report driver_cash.held_by_driver. */
  heldByDriver: { type: Array, default: () => [] },
});
void props;

const emit = defineEmits(['confirmed']);
const { t, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const toast = useToastStore();

const pending = ref([]);
const loading = ref(true);
const loadError = ref(false);
const busy = ref(false);
const code = ref('');
const error = ref('');
const lastConfirmed = ref(null);
// Heavy54-A: sequence guard so a slow earlier pending-list fetch cannot
// resurrect a hand-in a newer fetch (or a confirm/reject) already cleared.
let pendingSeq = 0;

const fmtMoney = (v) => formatCurrencyString(currentLocale.value, v ?? 0, 'MAD', { maximumFractionDigits: 2 });
const fmtTime = (iso) => {
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { hour: '2-digit', minute: '2-digit' }).format(new Date(iso));
  } catch {
    return String(iso || '').slice(11, 16);
  }
};
const waitingMin = (h) => {
  const ms = h?.created_at ? Date.parse(h.created_at) : NaN;
  return Number.isFinite(ms) ? Math.max(0, Math.floor((Date.now() - ms) / 60000)) : 0;
};

const fetchPending = async () => {
  const seq = ++pendingSeq;
  loading.value = true;
  loadError.value = false;
  try {
    const { data } = await api.get('/owner/driver-cash-handin/');
    if (seq !== pendingSeq) return;
    pending.value = Array.isArray(data?.results) ? data.results : [];
  } catch {
    if (seq !== pendingSeq) return;
    loadError.value = true;
    pending.value = [];
  } finally {
    if (seq === pendingSeq) loading.value = false;
  }
};

const confirmHandIn = async () => {
  if (!code.value || busy.value) return;
  // Heavy54-A: capture the submitted code; completion only clears the
  // field if it still holds that code (a next code typed during the
  // POST was wiped).
  const submittedCode = code.value;
  error.value = '';
  busy.value = true;
  try {
    const { data } = await api.post('/owner/driver-cash-handin/confirm/', { code: submittedCode });
    lastConfirmed.value = data?.handin || null;
    if (code.value === submittedCode) code.value = '';
    toast.show(
      t('dailyReady.handinConfirmed', {
        amount: fmtMoney(lastConfirmed.value?.amount),
        name: lastConfirmed.value?.driver_name || '',
      }),
      'success',
    );
    emit('confirmed', lastConfirmed.value);
    await fetchPending();
  } catch (err) {
    error.value = err?.response?.data?.detail || t('dailyReady.handinFailed');
  } finally {
    busy.value = false;
  }
};

const rejectHandIn = async (h) => {
  if (busy.value) return;
  // Heavy54-A: arm busy BEFORE the confirm — a double click opened two
  // dialogs and both POSTed, and a code confirm could race the reject.
  const handInId = h.id;
  const amount = h.amount;
  const name = h.driver_name || ('#' + h.driver_id);
  busy.value = true;
  try {
    const ok = await confirm({
      title: t('dailyReady.handinRejectConfirmTitle'),
      body: t('dailyReady.handinRejectConfirmBody', { amount: fmtMoney(amount), name }),
      confirmLabel: t('dailyReady.handinReject'),
      danger: true,
    });
    if (!ok) return;
    error.value = '';
    // Owner reject contract (integration 13 Dec): tenant-scoped,
    // pending only; 404 = not this restaurant / already resolved.
    await api.post('/owner/driver-cash-handin/reject/', { handin_id: handInId });
    await fetchPending();
  } catch (err) {
    const status = err?.response?.status;
    error.value =
      status === 404 || status === 405
        ? t('dailyReady.handinRejectFailed')
        : err?.response?.data?.detail || t('dailyReady.handinRejectFailed');
  } finally {
    busy.value = false;
  }
};

onMounted(fetchPending);
</script>
