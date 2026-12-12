<template>
  <!-- Cash outstanding board (Wave D-A D5, admin half): COD cash held per
       driver, aged, with the hand-in confirm action. The driver starts the
       hand-in and shows a code; the admin confirms only when the physical
       cash is in hand — confirming credits/tops up per the settlement model.
       Contract: GET /admin/driver-cash/ ->
         { results: [{ driver_id, driver_name, phone, cash_held, cap,
                       deadline, aged_since,
                       pending_hand_in: { id, amount, code, created_at } }],
           total_outstanding }
       POST /admin/driver-cash/hand-ins/{id}/confirm/
         { amount, idempotency_key }
       A 404 (backend half not landed yet) renders an honest unavailable
       note instead of breaking the drivers page. -->
  <section class="ui-panel space-y-3 p-4" :aria-label="t('adminDrivers.cashBoardTitle')">
    <div class="flex items-start justify-between gap-3">
      <div>
        <h2 class="text-base font-semibold text-white">{{ t('adminDrivers.cashBoardTitle') }}</h2>
        <p class="mt-0.5 text-xs text-slate-400">{{ t('adminDrivers.cashBoardHint') }}</p>
      </div>
      <div class="shrink-0 text-end">
        <p class="ui-stat-label">{{ t('adminDrivers.cashTotalOutstanding') }}</p>
        <p class="text-lg font-bold tabular-nums" :class="totalOutstanding > 0 ? 'text-red-300' : 'text-emerald-400'">
          {{ fmtMoney(totalOutstanding) }}
        </p>
      </div>
    </div>

    <p v-if="loading" class="text-sm text-slate-400" aria-busy="true">{{ t('common.loading') }}</p>
    <p v-else-if="unavailable" class="text-sm text-slate-400" role="status">
      {{ t('adminDrivers.cashBoardUnavailable') }}
    </p>
    <div v-else-if="loadError" class="flex items-center justify-between gap-3" role="alert">
      <p class="text-sm text-red-300">{{ t('adminDrivers.cashBoardError') }}</p>
      <button type="button" class="ui-btn-outline ui-press px-3 py-1.5 text-xs" @click="fetchBoard">
        {{ t('common.retry') }}
      </button>
    </div>
    <p v-else-if="!rows.length" class="text-sm text-slate-400">{{ t('adminDrivers.cashBoardEmpty') }}</p>

    <ul v-else class="divide-y divide-slate-700/40">
      <li v-for="row in rows" :key="row.driverId" class="space-y-2 py-3">
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0">
            <p class="truncate text-sm font-medium text-slate-200">
              {{ row.driverName || t('adminDrivers.unnamed') }}
              <span v-if="row.phone" class="text-xs font-normal text-slate-500">· {{ row.phone }}</span>
            </p>
            <p class="mt-0.5 text-[11px] tabular-nums text-slate-500">
              {{ t('adminDrivers.cashCapLabel', { cap: fmtMoney(row.cap) }) }}
              <span v-if="row.agedHours !== null"> · {{ t('adminDrivers.cashAged', { hours: row.agedHours }) }}</span>
              <span v-if="row.deadline"> · {{ t('adminDrivers.cashDeadline', { when: fmtDateTime(row.deadline) }) }}</span>
            </p>
          </div>
          <p
            class="shrink-0 text-base font-bold tabular-nums"
            :class="row.cashHeld > 0 ? 'text-red-300' : 'text-slate-500'"
          >
            {{ fmtMoney(row.cashHeld) }}
          </p>
        </div>

        <div v-if="row.pendingHandIn" class="flex flex-wrap items-center gap-2">
          <span class="rounded-full bg-amber-500/15 px-2.5 py-1 text-xs font-semibold text-amber-300">
            {{ t('adminDrivers.cashHandInPending', { amount: fmtMoney(row.pendingHandIn.amount) }) }}
            <span v-if="row.pendingHandIn.code" class="tabular-nums">· {{ row.pendingHandIn.code }}</span>
          </span>
          <template v-if="confirmingId === row.pendingHandIn.id">
            <button
              type="button"
              class="ui-btn-primary ui-press min-h-[44px] px-4 py-2 text-sm disabled:opacity-50"
              :disabled="confirmingBusy"
              @click="confirmHandIn(row)"
            >
              {{ confirmingBusy ? t('common.loading') : t('adminDrivers.cashConfirmCta') }}
            </button>
            <button
              type="button"
              class="ui-btn-outline ui-press min-h-[44px] px-3 py-2 text-sm"
              :disabled="confirmingBusy"
              @click="confirmingId = null"
            >
              {{ t('common.cancel') }}
            </button>
          </template>
          <button
            v-else
            type="button"
            class="ui-btn-outline ui-press min-h-[44px] px-4 py-2 text-sm"
            @click="confirmingId = row.pendingHandIn.id"
          >
            {{ t('adminDrivers.cashConfirmStartCta') }}
          </button>
        </div>
        <p v-else-if="row.cashHeld > 0" class="text-[11px] text-slate-500">
          {{ t('adminDrivers.cashAwaitingHandIn') }}
        </p>
      </li>
    </ul>
    <p v-if="actionError" class="text-sm text-red-300" role="alert">{{ actionError }}</p>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useI18n } from '../composables/useI18n';
import api from '../lib/api';
import { newIdempotencyKey } from '../lib/idempotency';
import { useToastStore } from '../stores/toast';

defineProps({
  fmtMoney: { type: Function, required: true },
});

const { t, currentLocale } = useI18n();
const toast = useToastStore();

const loading = ref(true);
const loadError = ref(false);
const unavailable = ref(false);
const rows = ref([]);
const serverTotal = ref(null);
const confirmingId = ref(null);
const confirmingBusy = ref(false);
const actionError = ref('');
// One idempotency key per hand-in confirm intent, stable across retries so
// a lost response cannot credit the same hand-in twice.
const confirmKeys = new Map();

const totalOutstanding = computed(() =>
  serverTotal.value !== null
    ? serverTotal.value
    : rows.value.reduce((sum, r) => sum + (r.cashHeld || 0), 0),
);

const _num = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
};

const normalizeRow = (raw) => {
  const agedSince = raw.aged_since ?? raw.oldest_collected_at ?? null;
  const agedMs = agedSince ? Date.now() - Date.parse(agedSince) : NaN;
  return {
    driverId: raw.driver_id ?? raw.id,
    driverName: raw.driver_name ?? raw.name ?? '',
    phone: raw.phone || '',
    cashHeld: _num(raw.cash_held ?? raw.cashHeld ?? raw.amount_held),
    cap: _num(raw.cap ?? raw.cash_cap) || 1000,
    deadline: raw.deadline ?? raw.hand_in_deadline ?? null,
    agedHours: Number.isNaN(agedMs) ? null : Math.max(0, Math.floor(agedMs / 3600000)),
    pendingHandIn: raw.pending_hand_in ?? raw.pendingHandIn ?? null,
  };
};

const fetchBoard = async () => {
  loading.value = true;
  loadError.value = false;
  try {
    const { data } = await api.get('/admin/driver-cash/');
    const list = Array.isArray(data) ? data : data?.results || data?.drivers || [];
    rows.value = list.map(normalizeRow).sort((a, b) => b.cashHeld - a.cashHeld);
    serverTotal.value =
      data && !Array.isArray(data) && data.total_outstanding !== undefined
        ? _num(data.total_outstanding)
        : null;
    unavailable.value = false;
  } catch (err) {
    if (err?.response?.status === 404) unavailable.value = true;
    else loadError.value = true;
  } finally {
    loading.value = false;
  }
};

const confirmHandIn = async (row) => {
  const handIn = row.pendingHandIn;
  if (!handIn || confirmingBusy.value) return;
  if (!confirmKeys.has(handIn.id)) confirmKeys.set(handIn.id, newIdempotencyKey());
  confirmingBusy.value = true;
  actionError.value = '';
  try {
    await api.post(`/admin/driver-cash/hand-ins/${handIn.id}/confirm/`, {
      amount: _num(handIn.amount).toFixed(2),
      idempotency_key: confirmKeys.get(handIn.id),
    });
    confirmKeys.delete(handIn.id);
    confirmingId.value = null;
    toast.show(t('adminDrivers.cashConfirmDone'), 'success');
    await fetchBoard();
  } catch (err) {
    if (err?.response?.status === 404) unavailable.value = true;
    actionError.value = t('adminDrivers.cashConfirmFailed');
  } finally {
    confirmingBusy.value = false;
  }
};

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

onMounted(fetchBoard);
</script>
