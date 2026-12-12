<template>
  <!-- Offline queue visibility (Wave D-A P0 #4): queued driver actions are
       never invisible. Queued = will sync on reconnect; failed = kept with
       its code/cash/photo summary until the driver retries or dismisses. -->
  <section
    v-if="queue.hasPending"
    class="space-y-2 rounded-2xl border p-4 ui-reveal"
    :class="queue.failedEntries.length ? 'border-red-500/40 bg-red-900/10' : 'border-amber-500/30 bg-amber-500/8'"
    :aria-label="t('driver.queueTitle')"
    role="status"
  >
    <div class="flex items-center justify-between gap-3">
      <p class="text-sm font-semibold" :class="queue.failedEntries.length ? 'text-red-200' : 'text-amber-200'">
        {{ t('driver.queueTitle') }}
      </p>
      <span class="text-xs tabular-nums text-slate-400">
        {{ t('driver.queueCount', { count: queue.queueLength }) }}
      </span>
    </div>
    <p class="text-xs text-slate-400">
      {{ queue.isOnline ? t('driver.queueSyncingHint') : t('driver.queueOfflineHint') }}
    </p>
    <ul class="space-y-1.5">
      <li
        v-for="entry in queue.entries"
        :key="entry.id"
        class="flex items-center justify-between gap-2 rounded-xl border border-slate-700/50 bg-slate-900/40 px-3 py-2 text-xs"
      >
        <span class="min-w-0 text-slate-300">
          {{ entryLabel(entry) }}
          <span v-if="entry.payload?.cash_collected" class="tabular-nums text-amber-300">
            · {{ fmtMoney(entry.payload.cash_collected) }}
          </span>
          <span v-if="entry.photo" class="text-slate-500">· {{ t('driver.queuePhotoSaved') }}</span>
        </span>
        <span
          class="shrink-0 rounded-full px-2 py-0.5 font-semibold"
          :class="entry.state === 'failed' ? 'bg-red-500/15 text-red-300' : 'bg-amber-500/15 text-amber-300'"
        >
          {{ entry.state === 'failed' ? t('driver.queueFailed') : t('driver.queueQueued') }}
        </span>
      </li>
    </ul>
    <div class="flex gap-2">
      <button
        type="button"
        class="ui-btn-primary ui-press min-h-[48px] flex-1 px-4 py-2 text-sm disabled:opacity-50"
        :disabled="queue.isSyncing || !queue.isOnline"
        @click="retry"
      >
        {{ queue.isSyncing ? t('common.loading') : t('driver.queueRetry') }}
      </button>
      <button
        v-for="entry in queue.failedEntries"
        :key="`dismiss-${entry.id}`"
        type="button"
        class="ui-btn-outline ui-press min-h-[48px] px-3 py-2 text-xs"
        @click="queue.dismissFailed(entry.id)"
      >
        {{ t('driver.queueDismiss') }}
      </button>
    </div>
    <p v-if="queue.persistFailed" class="text-xs font-semibold text-red-300" role="alert">
      {{ t('driver.queuePersistFailed') }}
    </p>
  </section>
</template>

<script setup>
import { useI18n } from '../composables/useI18n';
import { useDriverQueueStore } from '../stores/driverQueue';

defineProps({
  fmtMoney: { type: Function, required: true },
});

const { t } = useI18n();
const queue = useDriverQueueStore();

const LABEL_KEYS = {
  accept: 'driver.queueKindAccept',
  decline: 'driver.queueKindDecline',
  delivered: 'driver.queueKindDelivered',
  release: 'driver.queueKindRelease',
  arrived: 'driver.queueKindArrived',
  return: 'driver.queueKindReturn',
  contact: 'driver.queueKindContact',
};
const STATUS_KEYS = {
  at_restaurant: 'driver.statusAtRestaurant',
  picked_up: 'driver.statusPickedUp',
  delivered: 'driver.statusDelivered',
  failed: 'driver.statusFailed',
};
const entryLabel = (entry) => {
  if (entry.kind === 'status') {
    return t(STATUS_KEYS[entry.payload?.status] || 'driver.queueTitle');
  }
  return t(LABEL_KEYS[entry.kind] || 'driver.queueTitle');
};

const retry = async () => {
  if (queue.failedEntries.length) await queue.retryFailed();
  else await queue.flushQueue();
};
</script>
