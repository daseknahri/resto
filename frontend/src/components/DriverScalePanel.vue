<template>
  <!-- Wave D-D scale panel: heading-home destination filter, weekly
       shifts, support contacts + SOS. The backend owns every gate;
       this panel only edits the driver's own settings. -->
  <section class="ui-panel space-y-4 p-4 ui-reveal" :aria-label="t('driver.scaleTitle')">
    <div class="flex items-center justify-between gap-2">
      <p class="text-sm font-semibold text-slate-100">{{ t('driver.scaleTitle') }}</p>
      <span
        v-if="capacity.isStacked"
        class="rounded-full bg-sky-500/15 px-2.5 py-0.5 text-xs font-semibold text-sky-300"
      >{{ t('driver.stackedCount', { count: capacity.activeCount, max: capacity.maxActiveJobs }) }}</span>
    </div>

    <!-- Destination filter -->
    <div class="space-y-2.5">
      <p class="text-xs font-medium text-slate-400">{{ t('driver.destinationTitle') }}</p>
      <p class="text-[11px] text-slate-500">{{ t('driver.destinationHint') }}</p>
      <div class="flex flex-wrap gap-2">
        <input
          v-model="destLabel"
          type="text"
          class="min-h-[48px] flex-1 rounded-xl border border-slate-700 bg-slate-900/60 px-3 text-sm text-slate-100"
          :placeholder="t('driver.destinationLabelPlaceholder')"
          :aria-label="t('driver.destinationTitle')"
        >
        <label class="flex items-center gap-1.5 text-xs text-slate-400">
          {{ t('driver.destinationRadius') }}
          <input
            v-model.number="destRadius"
            type="number" min="0.1" max="50" step="0.5"
            class="min-h-[48px] w-20 rounded-xl border border-slate-700 bg-slate-900/60 px-2 text-sm text-slate-100"
          >
        </label>
      </div>
      <p v-if="destLat != null" class="text-xs tabular-nums text-slate-400">
        {{ destLat.toFixed(5) }}, {{ destLng.toFixed(5) }}
        <span v-if="scale.destination_filter_enabled" class="font-semibold text-emerald-300">
          · {{ t('driver.destinationFilterOn') }}
        </span>
      </p>
      <div class="flex flex-wrap gap-2">
        <button
          type="button"
          class="ui-btn-outline ui-press min-h-[48px] flex-1 px-3 text-sm font-semibold"
          :disabled="busy"
          @click="pinHere"
        >{{ t('driver.destinationPinHere') }}</button>
        <button
          type="button"
          class="ui-press min-h-[48px] flex-1 rounded-xl border px-3 text-sm font-bold"
          :class="destFilter ? 'border-emerald-500/50 bg-emerald-600/25 text-emerald-200' : 'border-slate-600 text-slate-300'"
          role="switch"
          :aria-checked="destFilter"
          :disabled="busy || destLat == null"
          @click="toggleFilter"
        >{{ destFilter ? t('driver.destinationFilterOn') : t('driver.destinationFilterOff') }}</button>
        <button
          v-if="destLat != null"
          type="button"
          class="ui-btn-outline ui-press min-h-[48px] px-3 text-sm"
          :disabled="busy"
          @click="clearDestination"
        >{{ t('driver.destinationClear') }}</button>
      </div>
    </div>

    <!-- Shifts -->
    <div class="space-y-2.5 border-t border-slate-700/30 pt-3">
      <p class="text-xs font-medium text-slate-400">{{ t('driver.shiftsTitle') }}</p>
      <p v-if="scale.shift_has_schedule" class="text-xs" :class="scale.shift_in_shift ? 'text-emerald-300' : 'text-amber-300'">
        {{ scale.shift_in_shift ? t('driver.shiftInShift') : t('driver.shiftOutside') }}
        <span v-if="!scale.shift_in_shift && scale.shift_next_start">
          · {{ t('driver.shiftNext', { when: fmtDateTime(scale.shift_next_start) }) }}
        </span>
      </p>
      <ul v-if="shifts.length" class="space-y-1.5">
        <li
          v-for="shift in shifts"
          :key="shift.id"
          class="flex items-center justify-between gap-2 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2 text-sm text-slate-200"
        >
          <span>{{ shiftLabel(shift, t) }}</span>
          <button
            type="button"
            class="ui-press min-h-[48px] px-2 text-xs font-semibold text-red-300"
            :disabled="busy"
            @click="deleteShift(shift.id)"
          >{{ t('driver.shiftDelete') }}</button>
        </li>
      </ul>
      <p v-else class="text-xs text-slate-500">{{ t('driver.shiftsEmpty') }}</p>
      <div class="flex flex-wrap items-end gap-2">
        <label class="space-y-1 text-[11px] text-slate-400">
          {{ t('driver.shiftDay') }}
          <select
            v-model.number="shiftWeekday"
            class="block min-h-[48px] rounded-xl border border-slate-700 bg-slate-900/60 px-2 text-sm text-slate-100"
          >
            <option v-for="(key, i) in WEEKDAY_KEYS" :key="key" :value="i">
              {{ t(`driver.${key}`) }}
            </option>
          </select>
        </label>
        <label class="space-y-1 text-[11px] text-slate-400">
          {{ t('driver.shiftStart') }}
          <input
            v-model="shiftStart" type="time"
            class="block min-h-[48px] rounded-xl border border-slate-700 bg-slate-900/60 px-2 text-sm text-slate-100"
          >
        </label>
        <label class="space-y-1 text-[11px] text-slate-400">
          {{ t('driver.shiftEnd') }}
          <input
            v-model="shiftEnd" type="time"
            class="block min-h-[48px] rounded-xl border border-slate-700 bg-slate-900/60 px-2 text-sm text-slate-100"
          >
        </label>
        <button
          type="button"
          class="ui-btn-primary ui-press min-h-[48px] flex-1 px-3 text-sm font-bold"
          :disabled="busy"
          @click="addShift"
        >{{ t('driver.shiftAdd') }}</button>
      </div>
    </div>

    <!-- Support / SOS -->
    <div class="space-y-2.5 border-t border-slate-700/30 pt-3">
      <p class="text-xs font-medium text-slate-400">{{ t('driver.supportTitle') }}</p>
      <div class="flex flex-wrap gap-2">
        <a
          v-if="scale.support_phone"
          :href="`tel:${scale.support_phone}`"
          class="ui-btn-outline ui-press flex min-h-[48px] flex-1 items-center justify-center px-3 text-sm font-semibold"
        >{{ t('driver.supportCall') }}</a>
        <a
          v-if="scale.support_whatsapp_url"
          :href="scale.support_whatsapp_url"
          target="_blank" rel="noopener"
          class="ui-btn-outline ui-press flex min-h-[48px] flex-1 items-center justify-center px-3 text-sm font-semibold"
        >{{ t('driver.supportWhatsApp') }}</a>
        <button
          type="button"
          class="ui-press min-h-[56px] flex-1 rounded-2xl bg-red-600 px-4 text-base font-bold text-white hover:bg-red-500"
          :disabled="busy"
          data-testid="driver-sos"
          @click="onSos"
        >{{ sosArmed ? t('driver.sosConfirm') : t('driver.sosButton') }}</button>
      </div>
      <input
        v-model="sosMessage"
        type="text"
        class="min-h-[48px] w-full rounded-xl border border-slate-700 bg-slate-900/60 px-3 text-sm text-slate-100"
        :placeholder="t('driver.sosMessagePlaceholder')"
        :aria-label="t('driver.sosMessagePlaceholder')"
      >
      <p v-if="sosSent" class="text-xs font-semibold text-emerald-300" role="status">
        {{ t('driver.sosSent') }}
      </p>
      <p v-if="error" class="text-xs font-semibold text-red-300" role="alert">{{ error }}</p>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import api, { extractApiErrorMessage } from '../lib/api';
import { useI18n } from '../composables/useI18n';
import {
  WEEKDAY_KEYS,
  destinationPayload,
  shiftLabel,
  shiftPayload,
  sosPayload,
  stackCapacity,
} from '../lib/deliveryWaveDd';

const props = defineProps({
  scale: { type: Object, default: () => ({}) },
  activeJobs: { type: Array, default: () => [] },
  activeJobId: { type: [Number, String], default: null },
});
const emit = defineEmits(['updated']);
const { t } = useI18n();

const busy = ref(false);
const error = ref('');
const shifts = ref([]);
const destLabel = ref('');
const destRadius = ref(3);
const destLat = ref(null);
const destLng = ref(null);
const destFilter = ref(false);
const shiftWeekday = ref(0);
const shiftStart = ref('08:00');
const shiftEnd = ref('16:00');
const sosMessage = ref('');
const sosArmed = ref(false);
const sosSent = ref(false);
let sosKey = null;

const capacity = computed(() => stackCapacity(props.activeJobs, props.scale));

const fmtDateTime = (iso) => {
  try {
    return new Date(iso).toLocaleString(undefined, {
      weekday: 'short', hour: '2-digit', minute: '2-digit',
    });
  } catch {
    return iso;
  }
};

const syncFromScale = () => {
  destLat.value = props.scale.destination_lat ?? null;
  destLng.value = props.scale.destination_lng ?? null;
  destLabel.value = props.scale.destination_label || '';
  destRadius.value = props.scale.destination_radius_km || 3;
  destFilter.value = Boolean(props.scale.destination_filter_enabled);
};
watch(() => props.scale, syncFromScale, { immediate: true, deep: true });

const run = async (fn) => {
  busy.value = true;
  error.value = '';
  try {
    const data = await fn();
    emit('updated', data);
    return data;
  } catch (err) {
    error.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
    return null;
  } finally {
    busy.value = false;
  }
};

const saveDestination = (filterEnabled) => {
  const payload = destinationPayload({
    lat: destLat.value, lng: destLng.value, label: destLabel.value,
    radiusKm: destRadius.value, filterEnabled,
  });
  if (!payload) {
    error.value = t('driver.destinationInvalid');
    return null;
  }
  return run(async () => {
    const { data } = await api.patch('/driver/destination/', payload);
    return data;
  });
};

const pinHere = () => {
  if (!navigator.geolocation) {
    error.value = t('driver.destinationInvalid');
    return;
  }
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      destLat.value = pos.coords.latitude;
      destLng.value = pos.coords.longitude;
      saveDestination(destFilter.value);
    },
    () => { error.value = t('driver.destinationInvalid'); },
    { enableHighAccuracy: true, timeout: 10000 },
  );
};

const toggleFilter = async () => {
  const next = !destFilter.value;
  const data = await saveDestination(next);
  if (data) destFilter.value = next;
};

const clearDestination = () => run(async () => {
  const { data } = await api.patch('/driver/destination/', { clear: true });
  destLat.value = null;
  destLng.value = null;
  destFilter.value = false;
  return data;
});

const fetchShifts = async () => {
  try {
    const { data } = await api.get('/driver/shifts/');
    shifts.value = data.shifts || [];
  } catch {
    shifts.value = [];
  }
};

const addShift = async () => {
  const payload = shiftPayload({
    weekday: shiftWeekday.value, startTime: shiftStart.value, endTime: shiftEnd.value,
  });
  if (!payload) {
    error.value = t('driver.shiftInvalid');
    return;
  }
  const data = await run(async () => {
    const res = await api.post('/driver/shifts/', payload);
    return res.data;
  });
  if (data) fetchShifts();
};

const deleteShift = async (id) => {
  const data = await run(async () => {
    await api.delete(`/driver/shifts/${id}/`);
    return {};
  });
  if (data) fetchShifts();
};

const onSos = async () => {
  if (!sosArmed.value) {
    sosArmed.value = true;
    sosKey = null;
    return;
  }
  const payload = sosPayload({
    message: sosMessage.value,
    // No coords: backend stamps the driver's last GPS fix.
    jobId: props.activeJobId, key: sosKey || undefined,
  });
  sosKey = payload.idempotency_key;
  const data = await run(async () => {
    const res = await api.post('/driver/support/', payload);
    return res.data;
  });
  if (data) {
    sosSent.value = true;
    sosArmed.value = false;
    sosMessage.value = '';
  }
};

onMounted(fetchShifts);
</script>
