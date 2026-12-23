<template>
  <div
    class="grid gap-3"
    style="grid-template-columns: repeat(auto-fill, minmax(140px, 1fr))"
  >
    <button
      v-for="tile in tiles"
      :key="tile.tableKey"
      class="ui-press ui-touch-target relative flex min-h-[120px] flex-col items-start gap-1 overflow-hidden rounded-2xl border p-3 text-start transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/30"
      :class="floorTileClass(tile.tableStatus)"
      :aria-label="t('waiterPage.floorTileAriaLabel', { label: tile.tableLabel, status: t(`waiterPage.tableStatus_${tile.tableStatus}`) })"
      :aria-expanded="expandedKey === tile.tableKey"
      @click="emit('toggle', tile)"
    >
      <!-- "Ready to serve" pulse ring — overlays the status dot when food is ready -->
      <span
        v-if="tile.orders.some(o => o.status === 'ready')"
        class="absolute end-2 top-2 flex h-4 w-4 items-center justify-center"
        :title="t('waiterPage.floorReadyToServe')"
        aria-hidden="true"
      >
        <span class="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
        <span class="relative inline-flex h-2.5 w-2.5 rounded-full bg-emerald-400" />
      </span>
      <!-- Status dot (hidden when ready pulse is shown) -->
      <span
        v-else
        class="absolute end-2.5 top-2.5 h-2.5 w-2.5 rounded-full"
        :class="floorDotClass(tile.tableStatus)"
        aria-hidden="true"
      />

      <!-- Table label + active order count -->
      <span class="min-w-0 pe-4 text-base font-bold leading-tight text-white break-words">{{ tile.tableLabel }}</span>
      <span
        v-if="tile.orders.length > 0"
        class="ms-auto me-6 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-amber-500/20 px-1 text-[10px] font-bold tabular-nums text-amber-300"
        :title="tile.orders.length === 1 ? t('waiterPage.floorOrderCount_one', { n: tile.orders.length }) : t('waiterPage.floorOrderCount_other', { n: tile.orders.length })"
      >{{ tile.orders.length }}</span>

      <!-- Capacity badge -->
      <span v-if="tile.tableCapacity" class="text-[10px] text-slate-400 tabular-nums">{{ tile.tableCapacity === 1 ? t('waiterPage.floorCapacity_one', { n: tile.tableCapacity }) : t('waiterPage.floorCapacity_other', { n: tile.tableCapacity }) }}</span>

      <!-- R10-06: today's reservation for this table (first one), so the floor
           shows the booking instead of seating someone else there. -->
      <span
        v-if="tile.reservations && tile.reservations.length > 0"
        class="rounded-full border border-violet-400/40 bg-violet-500/10 px-2 py-0.5 text-[10px] font-semibold text-violet-300 tabular-nums"
      >{{ t('waiterPage.floorReservedAt', { time: reservedTime(tile.reservations[0]) }) }}<template v-if="tile.reservations[0].party_size"> · {{ t('waiterPage.floorReservedParty', { count: tile.reservations[0].party_size }) }}</template></span>

      <!-- Status label -->
      <span
        class="mt-auto rounded-full border px-2 py-0.5 text-[10px] font-semibold"
        :class="tableStatusBadgeClass(tile.tableStatus)"
      >{{ t(`waiterPage.tableStatus_${tile.tableStatus}`) }}</span>

      <!-- Outstanding + elapsed (when occupied) -->
      <template v-if="tile.orders.length > 0">
        <span class="tabular-nums text-xs font-bold text-white">
          {{ fmtOrderPrice(tile.totalOutstanding, tile.orders[0]?.currency) }}
        </span>
        <span
          v-if="tile.longestElapsedLabel"
          class="rounded-full border px-1.5 py-0.5 text-[10px] font-semibold tabular-nums"
          :class="tile.longestElapsedClass"
        >{{ tile.longestElapsedLabel }}</span>
      </template>
      <span v-else class="text-[10px] text-slate-500">{{ t('waiterPage.floorNoOrders') }}</span>

      <!-- Expand indicator -->
      <span
        v-if="tile.orders.length > 0"
        class="absolute bottom-2 end-2 text-[10px] text-slate-400 transition-transform"
        :class="expandedKey === tile.tableKey ? 'rotate-180' : ''"
        aria-hidden="true"
      >▾</span>
    </button>
  </div>
</template>

<script setup>
// Floor table-tile grid of WaiterPage.vue's floor view, extracted as a standalone
// child (RISK FE-2). It renders the tappable table tiles (status dot / ready pulse,
// table label + active-order count, capacity, status label, outstanding + longest-
// elapsed badge, expand indicator) and asks the parent to expand/collapse a tile via
// the `toggle` emit. The floor data (filteredFloorTiles), the expanded-tile state
// (expandedFloorTable) and the toggle/mark actions stay in the parent; the tile list,
// the expanded key, and the display helpers (floorTileClass / floorDotClass /
// tableStatusBadgeClass / fmtOrderPrice) are passed in as props.
import { useI18n } from '../composables/useI18n';

const { t } = useI18n();

// R10-06: HH:MM in the device's local time (the waiter is on-site, so the
// device clock is the restaurant clock -- same convention as the other
// device-local time displays on this page).
const reservedTime = (reservation) => {
  if (!reservation?.booked_for) return "";
  try {
    return new Date(reservation.booked_for).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
};

defineProps({
  /** The floor tiles to render (parent's filteredFloorTiles). */
  tiles: { type: Array, default: () => [] },
  /** The tableKey of the currently expanded tile, or '' / null. */
  expandedKey: { type: [String, Number], default: null },
  /** tableStatus => tile background class. */
  floorTileClass: { type: Function, required: true },
  /** tableStatus => status-dot class. */
  floorDotClass: { type: Function, required: true },
  /** tableStatus => status-badge class. */
  tableStatusBadgeClass: { type: Function, required: true },
  /** (amount, currency) => formatted price string. */
  fmtOrderPrice: { type: Function, required: true },
});

const emit = defineEmits(['toggle']);
</script>
