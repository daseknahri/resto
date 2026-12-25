<template>
  <!-- Wave D-D admin board: open driver incidents (SOS/support) with
       acknowledge/resolve, and the weekly shift schedule. -->
  <section class="ui-panel space-y-4 p-4" :aria-label="t('adminDrivers.scaleBoardTitle')">
    <div class="flex items-center justify-between gap-2">
      <p class="text-sm font-semibold text-slate-100">{{ t('adminDrivers.scaleBoardTitle') }}</p>
      <button
        type="button"
        class="ui-btn-outline ui-press px-3 py-1.5 text-xs font-semibold"
        :disabled="loading"
        @click="fetchAll"
      >{{ t('adminDrivers.refresh') }}</button>
    </div>

    <div class="space-y-2">
      <p class="text-xs font-medium text-slate-400">
        {{ t('adminDrivers.incidentsTitle') }}
        <span v-if="openIncidents.length" class="ms-1 rounded-full bg-red-500/15 px-2 py-0.5 font-bold text-red-300">
          {{ openIncidents.length }}
        </span>
      </p>
      <p v-if="!incidents.length" class="text-xs text-slate-500">{{ t('adminDrivers.incidentsEmpty') }}</p>
      <ul v-else class="space-y-1.5">
        <li
          v-for="incident in incidents"
          :key="incident.id"
          class="flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2 text-sm"
          :class="incident.status === 'open'
            ? 'border-red-500/40 bg-red-500/5 text-slate-100'
            : 'border-slate-700/60 bg-slate-900/40 text-slate-300'"
        >
          <span class="font-bold uppercase">{{ incident.kind }}</span>
          <span>{{ incident.driver_name || ('#' + incident.driver_id) }}</span>
          <span v-if="incident.message" class="text-slate-400">{{ incident.message }}</span>
          <a
            v-if="incident.lat != null && incident.lng != null"
            class="text-sky-300 underline"
            target="_blank" rel="noopener"
            :href="`https://www.google.com/maps/search/?api=1&query=${incident.lat},${incident.lng}`"
          >{{ t('adminDrivers.incidentLocation') }}</a>
          <span class="ms-auto flex gap-2">
            <button
              v-if="incident.status === 'open'"
              type="button"
              class="ui-press px-2 py-1 text-xs font-semibold text-amber-300"
              :disabled="busyId !== null"
              @click="act(incident.id, 'acknowledge')"
            >{{ t('adminDrivers.incidentAcknowledge') }}</button>
            <button
              v-if="incident.status !== 'resolved'"
              type="button"
              class="ui-press px-2 py-1 text-xs font-semibold text-emerald-300"
              :disabled="busyId !== null"
              @click="act(incident.id, 'resolve')"
            >{{ t('adminDrivers.incidentResolve') }}</button>
            <span v-else class="text-xs text-slate-500">{{ t('adminDrivers.incidentResolved') }}</span>
          </span>
        </li>
      </ul>
    </div>

    <div class="space-y-2 border-t border-slate-700/30 pt-3">
      <p class="text-xs font-medium text-slate-400">{{ t('adminDrivers.shiftsTitle') }}</p>
      <p v-if="!shifts.length" class="text-xs text-slate-500">{{ t('adminDrivers.shiftsEmpty') }}</p>
      <ul v-else class="space-y-1.5">
        <li
          v-for="shift in shifts"
          :key="shift.id"
          class="flex items-center justify-between gap-2 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2 text-sm text-slate-200"
        >
          <span>
            {{ shift.driver_name || ('#' + shift.driver_id) }} ·
            {{ t(`driver.${WEEKDAY_KEYS[shift.weekday]}`) }}
            {{ shift.start_time }}–{{ shift.end_time }}
          </span>
          <button
            type="button"
            class="ui-press px-2 py-1 text-xs font-semibold text-red-300"
            :disabled="busyId !== null"
            @click="deleteShift(shift.id)"
          >{{ t('adminDrivers.shiftDelete') }}</button>
        </li>
      </ul>
      <div class="flex flex-wrap items-end gap-2">
        <label class="space-y-1 text-[11px] text-slate-400">
          {{ t('adminDrivers.shiftDriverId') }}
          <input
            v-model.number="newShift.driver_id" type="number" min="1"
            class="ui-input block w-24 text-sm"
          >
        </label>
        <label class="space-y-1 text-[11px] text-slate-400">
          {{ t('adminDrivers.shiftDay') }}
          <select v-model.number="newShift.weekday" class="ui-input block text-sm">
            <option v-for="(key, i) in WEEKDAY_KEYS" :key="key" :value="i">
              {{ t(`driver.${key}`) }}
            </option>
          </select>
        </label>
        <label class="space-y-1 text-[11px] text-slate-400">
          {{ t('adminDrivers.shiftStart') }}
          <input v-model="newShift.start_time" type="time" class="ui-input block text-sm">
        </label>
        <label class="space-y-1 text-[11px] text-slate-400">
          {{ t('adminDrivers.shiftEnd') }}
          <input v-model="newShift.end_time" type="time" class="ui-input block text-sm">
        </label>
        <button
          type="button"
          class="ui-btn-primary ui-press px-4 py-2 text-sm font-bold"
          :disabled="busyId !== null || !newShift.driver_id"
          @click="addShift"
        >{{ t('adminDrivers.shiftAdd') }}</button>
      </div>
      <p v-if="error" class="text-xs font-semibold text-red-300" role="alert">{{ error }}</p>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import api, { extractApiErrorMessage } from '../lib/api';
import { useI18n } from '../composables/useI18n';
import { WEEKDAY_KEYS } from '../lib/deliveryWaveDd';

const { t } = useI18n();
const loading = ref(false);
const busyId = ref(null);
const error = ref('');
const incidents = ref([]);
const shifts = ref([]);
const newShift = ref({ driver_id: null, weekday: 0, start_time: '08:00', end_time: '16:00' });

const openIncidents = computed(() => incidents.value.filter((i) => i.status === 'open'));

// Heavy49-A: fetch sequence guard — a refresh started before an
// incident resolve / shift delete landed after the action's own
// refetch and resurrected the resolved incident (or deleted shift);
// a stale refresh error cleared the newer board. Only the latest
// fetch may apply.
let _fetchSeq = 0;
const fetchAll = async () => {
  const seq = ++_fetchSeq;
  loading.value = true;
  try {
    const [inc, sh] = await Promise.all([
      api.get('/admin/driver-incidents/'),
      api.get('/admin/driver-shifts/'),
    ]);
    if (seq !== _fetchSeq) return;
    // API returns DRF pagination ({results}); older shape kept as fallback.
    incidents.value = inc.data.results || inc.data.incidents || [];
    shifts.value = sh.data.results || sh.data.shifts || [];
  } catch {
    if (seq !== _fetchSeq) return;
    // Board is auxiliary; the drivers list itself stays usable.
    incidents.value = [];
    shifts.value = [];
  } finally {
    if (seq === _fetchSeq) loading.value = false;
  }
};

const run = async (id, fn) => {
  // Heavy46-A: serialize board actions — the single busyId was
  // overwritten across incident/shift actions and cleared by the
  // first action's finally, re-enabling add-shift mid-POST
  // (duplicate shift) and letting delete race an incident action.
  if (busyId.value !== null) return;
  busyId.value = id;
  error.value = '';
  try {
    await fn();
    await fetchAll();
  } catch (err) {
    error.value = extractApiErrorMessage(err, t('adminDrivers.actionFailed'));
  } finally {
    if (busyId.value === id) busyId.value = null;
  }
};

const act = (id, action) => run(id, () => api.post(
  `/admin/driver-incidents/${id}/action/`, { action },
));
const deleteShift = (id) => run(`shift-${id}`, () => api.delete(`/admin/driver-shifts/${id}/`));
const addShift = () => run('new-shift', () => api.post('/admin/driver-shifts/', {
  ...newShift.value, is_active: true,
}));

onMounted(fetchAll);
</script>
