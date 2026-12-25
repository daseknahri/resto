<template>
  <!-- Cash outstanding board (Wave D-A D5, admin half): COD cash held per
       driver, aged, with the hand-in confirm action. The driver starts the
       hand-in and shows a code; the admin confirms only when the physical
       cash is in hand — confirming credits/tops up per the settlement model.
       Contract (backend authority): GET /admin/driver-cash/ ->
         { drivers: [{ driver_id, driver_name, cash_held, cash_cap, at_cap,
                       overdue, oldest_outstanding_at, oldest_age_hours,
                       pending_handin_total, by_tenant }],
           pending_handins: [{ id, driver_id, amount, code, status, ... }],
           topup_attention: [...], cash_cap, deadline: "end_of_day" }
       POST /admin/driver-cash/handins/{id}/action/ { action: confirm|reject }
         (confirm is idempotent server-side)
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
              <span v-if="row.deadline === 'end_of_day'"> · {{ t('adminDrivers.cashDeadlineEndOfDay') }}</span>
              <span v-else-if="row.deadline"> · {{ t('adminDrivers.cashDeadline', { when: fmtDateTime(row.deadline) }) }}</span>
              <span v-if="row.overdue" class="font-semibold text-amber-300"> · {{ t('adminDrivers.cashOverdueBadge') }}</span>
            </p>
          </div>
          <p
            class="shrink-0 text-base font-bold tabular-nums"
            :class="row.cashHeld > 0 ? 'text-red-300' : 'text-slate-500'"
          >
            {{ fmtMoney(row.cashHeld) }}
          </p>
        </div>

        <div v-for="handIn in row.pendingHandIns" :key="handIn.id" class="flex flex-wrap items-center gap-2">
          <span class="rounded-full bg-amber-500/15 px-2.5 py-1 text-xs font-semibold text-amber-300">
            {{ t('adminDrivers.cashHandInPending', { amount: fmtMoney(handIn.amount) }) }}
            <span v-if="handIn.code" class="tabular-nums">· {{ handIn.code }}</span>
          </span>
          <template v-if="confirming && confirming.id === handIn.id">
            <button
              type="button"
              class="ui-btn-primary ui-press min-h-[44px] px-4 py-2 text-sm disabled:opacity-50"
              :disabled="confirmingBusy"
              @click="actOnHandIn(handIn, confirming.action)"
            >
              {{ confirmingBusy ? t('common.loading') : t(confirming.action === 'confirm' ? 'adminDrivers.cashConfirmCta' : 'adminDrivers.cashRejectCta') }}
            </button>
            <button
              type="button"
              class="ui-btn-outline ui-press min-h-[44px] px-3 py-2 text-sm"
              :disabled="confirmingBusy"
              @click="confirming = null"
            >
              {{ t('common.cancel') }}
            </button>
          </template>
          <template v-else>
            <button
              type="button"
              class="ui-btn-outline ui-press min-h-[44px] px-4 py-2 text-sm"
              :disabled="confirmingBusy"
              @click="openConfirm(handIn, 'confirm')"
            >
              {{ t('adminDrivers.cashConfirmStartCta') }}
            </button>
            <button
              type="button"
              class="ui-btn-outline ui-press min-h-[44px] px-3 py-2 text-sm"
              :disabled="confirmingBusy"
              @click="openConfirm(handIn, 'reject')"
            >
              {{ t('adminDrivers.cashRejectStartCta') }}
            </button>
          </template>
        </div>
        <p v-if="!row.pendingHandIns.length && row.cashHeld > 0" class="text-[11px] text-slate-500">
          {{ t('adminDrivers.cashAwaitingHandIn') }}
        </p>
      </li>
    </ul>
    <p v-if="topupAttentionCount" class="text-xs text-amber-300" role="status">
      {{ t('adminDrivers.cashTopupAttention', { count: topupAttentionCount }) }}
    </p>
    <p v-if="actionError" class="text-sm text-red-300" role="alert">{{ actionError }}</p>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useI18n } from '../composables/useI18n';
import api from '../lib/api';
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
const confirming = ref(null); // { id, action: 'confirm' | 'reject' }
const confirmingBusy = ref(false);
const actionError = ref('');
const topupAttentionCount = ref(0);
// Heavy54-A: sequence guard so a slow earlier board fetch (double-tapped
// retry, or one started before an action POST) cannot overwrite the
// newer board or hide it behind a stale error.
let boardSeq = 0;

const totalOutstanding = computed(() =>
  rows.value.reduce((sum, r) => sum + (r.cashHeld || 0), 0),
);

const _num = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
};

const normalizeRow = (raw, pendingByDriver, boardDeadline) => {
  const agedSince = raw.oldest_outstanding_at ?? raw.aged_since ?? raw.oldest_collected_at ?? null;
  const agedMs = agedSince ? Date.now() - Date.parse(agedSince) : NaN;
  const serverAge = Number(raw.oldest_age_hours);
  return {
    driverId: raw.driver_id ?? raw.id,
    driverName: raw.driver_name ?? raw.name ?? '',
    phone: raw.phone || '',
    cashHeld: _num(raw.cash_held ?? raw.cashHeld ?? raw.amount_held),
    cap: _num(raw.cash_cap ?? raw.cap) || 1000,
    atCap: Boolean(raw.at_cap),
    overdue: Boolean(raw.overdue),
    deadline: raw.deadline ?? raw.hand_in_deadline ?? boardDeadline ?? null,
    agedHours: Number.isFinite(serverAge)
      ? Math.floor(serverAge)
      : Number.isNaN(agedMs) ? null : Math.max(0, Math.floor(agedMs / 3600000)),
    pendingHandIns:
      pendingByDriver.get(String(raw.driver_id ?? raw.id)) ||
      (raw.pending_hand_in ? [raw.pending_hand_in] : []),
  };
};

const fetchBoard = async () => {
  const seq = ++boardSeq;
  loading.value = true;
  loadError.value = false;
  try {
    const { data } = await api.get('/admin/driver-cash/');
    if (seq !== boardSeq) return;
    const list = Array.isArray(data) ? data : data?.drivers || data?.results || [];
    const pendingByDriver = new Map();
    for (const h of data?.pending_handins || []) {
      const key = String(h.driver_id);
      if (!pendingByDriver.has(key)) pendingByDriver.set(key, []);
      pendingByDriver.get(key).push(h);
    }
    rows.value = list
      .map((raw) => normalizeRow(raw, pendingByDriver, data?.deadline))
      .sort((a, b) => b.cashHeld - a.cashHeld);
    topupAttentionCount.value = Array.isArray(data?.topup_attention)
      ? data.topup_attention.length
      : 0;
    unavailable.value = false;
  } catch (err) {
    if (seq !== boardSeq) return;
    if (err?.response?.status === 404) unavailable.value = true;
    else loadError.value = true;
  } finally {
    if (seq === boardSeq) loading.value = false;
  }
};

// Heavy54-A: the confirming panel must not switch rows while an action
// POST is in flight (its completion then cleared the new row's panel).
const openConfirm = (handIn, action) => {
  if (confirmingBusy.value) return;
  actionError.value = '';
  confirming.value = { id: handIn.id, action };
};

const actOnHandIn = async (handIn, action) => {
  if (!handIn || confirmingBusy.value) return;
  const handInId = handIn.id;
  confirmingBusy.value = true;
  actionError.value = '';
  try {
    await api.post(`/admin/driver-cash/handins/${handInId}/action/`, { action });
    if (confirming.value?.id === handInId && confirming.value?.action === action) {
      confirming.value = null;
    }
    toast.show(
      t(action === 'confirm' ? 'adminDrivers.cashConfirmDone' : 'adminDrivers.cashRejectDone'),
      'success',
    );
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
