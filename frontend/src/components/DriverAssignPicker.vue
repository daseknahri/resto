<template>
  <div class="space-y-2">
    <button
      class="ui-touch-target inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-sky-500/40 px-3 py-2 text-xs font-semibold text-sky-300 hover:bg-sky-500/10 disabled:opacity-40"
      :disabled="busy || disabled"
      :aria-expanded="open"
      @click="toggle"
    >{{ currentDriverId ? t('driverAssign.reassignCta') : t('driverAssign.assignCta') }}</button>

    <div v-if="open" class="space-y-2 rounded-xl border border-slate-700/60 bg-slate-900/50 p-3">
      <p class="text-xs font-semibold text-slate-200">{{ t('driverAssign.title') }}</p>
      <p v-if="loading" class="text-xs text-slate-400" role="status">{{ t('common.loading') }}</p>
      <p v-else-if="unavailable" class="text-xs text-amber-300" role="alert">{{ t('driverAssign.unavailable') }}</p>
      <p v-else-if="!candidates.length" class="text-xs text-slate-400">{{ t('driverAssign.empty') }}</p>
      <ul v-else class="space-y-1.5">
        <li v-for="c in candidates" :key="c.id">
          <button
            class="flex min-h-[44px] w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-start text-xs disabled:opacity-40"
            :class="selectedId === c.id
              ? 'border-emerald-500/60 bg-emerald-900/20 text-emerald-100'
              : 'border-slate-700 bg-slate-800/50 text-slate-200 hover:border-slate-500'"
            :disabled="busy || disabled || c.hasActiveJob || String(c.id) === String(currentDriverId)"
            :aria-pressed="selectedId === c.id"
            @click="selectedId = c.id"
          >
            <span class="min-w-0">
              <span class="block truncate font-semibold">{{ c.name }}</span>
              <span class="block text-[11px] text-slate-400">
                {{ c.online ? t('driverAssign.online') : t('driverAssign.offline') }}
                <template v-if="c.hasActiveJob"> · {{ t('driverAssign.busy') }}</template>
                <template v-else-if="c.cashAtCap"> · {{ t('driverAssign.cashAtCap') }}</template>
                <template v-else-if="c.gpsFresh === false"> · {{ t('driverAssign.gpsStale') }}</template>
                <template v-if="c.distanceKm !== null"> · {{ t('driverAssign.distanceKm', { km: c.distanceKm }) }}</template>
                <template v-if="c.cashHeld !== null"> · {{ t('driverAssign.cashHeld', { amount: fmtMoney(c.cashHeld) }) }}</template>
                <template v-if="c.rating !== null"> · ★ {{ c.rating }}</template>
              </span>
            </span>
            <span v-if="String(c.id) === String(currentDriverId)" class="shrink-0 text-[11px] text-slate-400">{{ t('driverAssign.current') }}</span>
          </button>
        </li>
      </ul>
      <input
        v-if="noteBodyField"
        v-model="noteText"
        :disabled="busy || disabled"
        maxlength="300"
        class="ui-input"
        :placeholder="notePlaceholder"
        :aria-label="notePlaceholder"
      />
      <input
        v-if="needsOverride"
        v-model="overrideReason"
        :disabled="busy || disabled"
        maxlength="300"
        class="ui-input"
        :placeholder="t('driverAssign.overridePlaceholder')"
        :aria-label="t('driverAssign.overridePlaceholder')"
      />
      <p v-if="error" class="text-xs text-red-300" role="alert">{{ error }}</p>
      <div v-if="selected" class="flex gap-2">
        <button
          class="ui-touch-target min-h-[44px] flex-1 rounded-lg border border-emerald-500/50 bg-emerald-900/25 px-3 py-2 text-xs font-bold text-emerald-200 disabled:opacity-40"
          :disabled="busy || disabled || (needsOverride && !overrideReason.trim()) || Boolean(noteBodyField && !noteText.trim())"
          @click="confirmAssign"
        >{{ t('driverAssign.confirmCta', { name: selected.name }) }}</button>
        <button
          class="ui-touch-target min-h-[44px] rounded-lg border border-slate-700 px-3 py-2 text-xs text-slate-300"
          :disabled="busy || disabled"
          @click="selectedId = null"
        >{{ t('common.cancel') }}</button>
      </div>
    </div>
  </div>
</template>

<script setup>
// Wave D-B manual assign/reassign picker (owner + admin). Candidates and the
// assign POST are parent-supplied URLs; a 404/409 (backend not live yet, or
// the driver just took another job) degrades to an honest message, no crash.
import { computed, ref, watch } from 'vue';
import { useI18n } from '../composables/useI18n';
import api from '../lib/api';
import { isFeatureUnavailable, normalizeDriverCandidates } from '../lib/deliveryWaveDb';

const { t } = useI18n();

const props = defineProps({
  /** GET candidates endpoint. */
  loadUrl: { type: String, required: true },
  /** POST assign endpoint; body { ...assignBody, driver_id, override_reason? }. */
  assignUrl: { type: String, required: true },
  /** Extra assign body fields (owner: {action:'assign_driver'}, admin: {action:'assign'}). */
  assignBody: { type: Object, default: () => ({}) },
  currentDriverId: { type: [String, Number], default: null },
  /** Optional required note sent as body[noteBodyField] (frozen reassign:
   *  'food_transfer_note'). Empty = no note field (existing behaviour). */
  noteBodyField: { type: String, default: '' },
  notePlaceholder: { type: String, default: '' },
  fmtMoney: { type: Function, required: true },
  /** Parent action in flight: picker cannot start a second one. */
  disabled: { type: Boolean, default: false },
});

const emit = defineEmits(['assigned']);

const open = ref(false);
const loading = ref(false);
const busy = ref(false);
const unavailable = ref(false);
const error = ref('');
const candidates = ref([]);
const selectedId = ref(null);
const selected = computed(() => candidates.value.find((c) => c.id === selectedId.value) || null);
const overrideReason = ref('');
const noteText = ref('');
// BE: offline / stale-GPS assign needs a recorded override_reason.
const needsOverride = computed(() => Boolean(selected.value && !selected.value.assignable));

// Heavy48-A: load sequence + identity guard — close/reopen raced
// two candidate loads and the slow first one overwrote the reopened
// list; a parent switching jobs (new load/assign URLs) kept the
// previous job's candidates and selection, so a driver could be
// confirmed against the wrong job. Only the latest load for the
// current URL while open may apply, and a URL switch resets.
let _loadSeq = 0;
const load = async () => {
  const seq = ++_loadSeq;
  const url = props.loadUrl;
  loading.value = true;
  unavailable.value = false;
  error.value = '';
  try {
    const { data } = await api.get(url);
    if (seq !== _loadSeq || props.loadUrl !== url || !open.value) return;
    candidates.value = normalizeDriverCandidates(data);
  } catch (err) {
    if (seq !== _loadSeq || props.loadUrl !== url || !open.value) return;
    candidates.value = [];
    if (isFeatureUnavailable(err)) unavailable.value = true;
    else error.value = t('driverAssign.loadFailed');
  } finally {
    if (seq === _loadSeq) loading.value = false;
  }
};

watch(() => [props.loadUrl, props.assignUrl], () => {
  _loadSeq += 1;
  open.value = false;
  loading.value = false;
  unavailable.value = false;
  error.value = '';
  candidates.value = [];
  selectedId.value = null;
  overrideReason.value = '';
  noteText.value = '';
});

const toggle = () => {
  if (props.disabled) return;
  open.value = !open.value;
  if (open.value) load();
};

const confirmAssign = async () => {
  if (!selected.value || busy.value || props.disabled) return;
  const assignUrl = props.assignUrl;
  busy.value = true;
  error.value = '';
  try {
    const body = { ...props.assignBody, driver_id: selected.value.id };
    if (overrideReason.value.trim()) body.override_reason = overrideReason.value.trim();
    if (props.noteBodyField) body[props.noteBodyField] = noteText.value.trim();
    const { data } = await api.post(assignUrl, body);
    // Parent switched jobs mid-POST: the watch already reset the
    // picker for the new job — don't close/clear/emit into it.
    if (props.assignUrl !== assignUrl) return;
    open.value = false;
    selectedId.value = null;
    overrideReason.value = '';
    noteText.value = '';
    emit('assigned', data);
  } catch (err) {
    error.value = isFeatureUnavailable(err)
      ? t('driverAssign.unavailable')
      : err?.response?.data?.detail || t('driverAssign.failed');
  } finally {
    busy.value = false;
  }
};
</script>
