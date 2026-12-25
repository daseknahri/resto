<template>
  <div
    class="kitchen-shell"
    :class="{ 'kitchen-fullscreen': isFullscreen }"
  >
    <!-- Top bar -->
    <div class="kitchen-topbar flex-wrap gap-2" role="region" :aria-label="t('kitchen.displayHeader')">
      <div class="flex items-center gap-3 min-w-0">
        <span class="ui-kicker">{{ t("kitchen.title") }}</span>
        <!-- Offline / syncing indicator -->
        <span
          v-if="!waiter.isOnline"
          class="rounded-full border border-red-500/40 bg-red-500/10 px-2.5 py-1 text-[11px] font-semibold tracking-wide text-red-400"
          role="status"
          aria-live="polite"
        >{{ t("kitchen.offline") }}</span>
        <span
          v-else-if="waiter.isSyncing || waiter.queueLength > 0"
          class="rounded-full border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-semibold tracking-wide text-amber-400"
          role="status"
          aria-live="polite"
        >{{ t("kitchen.syncing") }}</span>
        <!-- Board-not-updating alarm: the browser is ONLINE but the board hasn't
             synced in a while (server hiccup / swallowed silent-poll failures).
             Complements — never duplicates — the offline chip above, which owns
             the browser-offline case: boardStale requires waiter.isOnline, so the
             two are mutually exclusive. -->
        <span
          v-if="boardStale"
          class="kitchen-stale-chip inline-flex items-center gap-1.5 rounded-full border border-red-500/60 bg-red-500/15 px-3 py-1 text-xs font-bold tracking-wide text-red-300"
          role="alert"
        >
          <svg aria-hidden="true" viewBox="0 0 20 20" fill="currentColor" class="h-3.5 w-3.5 shrink-0">
            <path fill-rule="evenodd" d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.515 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 5a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 5zm0 9a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
          </svg>
          {{ t('kitchen.boardStale', { time: lastSyncedDisplay }) }}
        </span>
      </div>

      <div class="flex items-center flex-wrap gap-2 sm:gap-4 min-w-0">
        <!-- WS live / polling indicator (contract 6c) -->
        <span
          v-if="wsState === 'live'"
          class="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-semibold tracking-wide text-emerald-400"
          role="status"
          aria-live="polite"
        >{{ t("kitchen.live") }}</span>
        <span
          v-else-if="wsState === 'polling'"
          class="rounded-full border border-slate-600/40 bg-slate-700/30 px-2.5 py-1 text-[11px] font-semibold tracking-wide text-slate-400"
          role="status"
          aria-live="polite"
        >{{ t("kitchen.pollingMode") }}</span>
        <!-- All-day prep-counts toggle (aggregate item view) -->
        <button
          class="kitchen-fs-btn ui-press px-2.5 text-[11px] font-bold uppercase tracking-wide focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
          :class="allDay ? 'kitchen-filter-btn--active' : ''"
          :aria-pressed="allDay"
          :aria-label="allDay ? t('kitchen.allDayHide') : t('kitchen.allDay')"
          :title="t('kitchen.allDayHint')"
          @click="allDay = !allDay"
        >
          {{ allDay ? t('kitchen.allDayHide') : t('kitchen.allDay') }}
        </button>
        <!-- Busy mode: snooze new orders / slow-the-kitchen quote bump (shared sheet) -->
        <StaffPinSwitch />
        <BusyModeControl compact />
        <!-- 86 board button (contract 7) -->
        <button
          class="kitchen-fs-btn ui-press focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
          :aria-label="t('kitchen.eightySixOpen')"
          @click="open86Board"
        >
          <span class="text-[11px] font-bold leading-none">{{ t('kitchen.eightySixTitle') }}</span>
        </button>
        <!-- Active order count -->
        <span class="rounded-full border border-slate-600/60 bg-slate-700/50 px-3 py-1 text-sm font-bold tabular-nums text-slate-100" aria-live="polite" aria-atomic="true">
          {{ t("kitchen.activeCount", { n: activeOrders.length }) }}
        </span>
        <!-- Clock -->
        <span class="font-mono text-base tabular-nums text-slate-300" aria-hidden="true">{{ clockDisplay }}</span>
        <!-- Sound toggle (task 4) -->
        <button
          class="kitchen-fs-btn ui-press flex-col gap-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
          :class="kitchenSoundOn ? '' : 'opacity-50'"
          :aria-label="kitchenSoundOn ? t('orderFlow.soundOff') : t('orderFlow.soundOn')"
          :aria-pressed="kitchenSoundOn"
          @click="toggleKitchenSound"
        >
          <span aria-hidden="true" class="text-sm">{{ kitchenSoundOn ? '🔔' : '🔕' }}</span>
          <span class="text-[9px] font-semibold leading-none">{{ t('kitchen.soundLabel') }}</span>
        </button>
        <!-- Auto-print toggle -->
        <button
          class="kitchen-fs-btn ui-press flex-col gap-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
          :class="autoPrint ? '' : 'opacity-50'"
          :aria-label="autoPrint ? t('kitchen.autoPrintOn') : t('kitchen.autoPrintOff')"
          :aria-pressed="autoPrint"
          @click="toggleAutoPrint"
        >
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4" aria-hidden="true">
            <path fill-rule="evenodd" d="M5 4v3H4a2 2 0 00-2 2v3a2 2 0 002 2h1v2a1 1 0 001 1h8a1 1 0 001-1v-2h1a2 2 0 002-2V9a2 2 0 00-2-2h-1V4a1 1 0 00-1-1H6a1 1 0 00-1 1zm2 0h6v3H7V4zm-1 9v-1h8v1H6zm0 2v-1h8v1H6zM4 9h12v3H4V9z" clip-rule="evenodd"/>
          </svg>
          <span class="text-[9px] font-semibold leading-none">{{ t('kitchen.autoPrintLabel') }}</span>
        </button>
        <!-- Fullscreen toggle -->
        <button
          class="kitchen-fs-btn ui-press flex-col gap-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
          :aria-label="isFullscreen ? t('kitchen.exitFullscreen') : t('kitchen.enterFullscreen')"
          :aria-pressed="isFullscreen"
          @click="toggleFullscreen"
        >
          <svg v-if="isFullscreen" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4" aria-hidden="true">
            <path fill-rule="evenodd" d="M5 10a.75.75 0 01.75-.75h8.5a.75.75 0 010 1.5h-8.5A.75.75 0 015 10z" clip-rule="evenodd"/>
            <path d="M3 3.75A.75.75 0 013.75 3h3.5a.75.75 0 010 1.5h-2v2a.75.75 0 01-1.5 0v-2.75zm10 0a.75.75 0 01.75-.75h3.5a.75.75 0 01.75.75v2.75a.75.75 0 01-1.5 0v-2h-2a.75.75 0 01-.75-.75zM3 16.25A.75.75 0 013.75 17h3.5a.75.75 0 000-1.5h-2v-2a.75.75 0 00-1.5 0v2.75zm10.75.75a.75.75 0 01-.75-.75v-2.75a.75.75 0 011.5 0v2h2a.75.75 0 010 1.5h-2.75z"/>
          </svg>
          <svg v-else xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4" aria-hidden="true">
            <path d="M13.28 7.78l3.22-3.22v2.69a.75.75 0 001.5 0v-4.5a.75.75 0 00-.75-.75h-4.5a.75.75 0 000 1.5h2.69l-3.22 3.22a.75.75 0 001.06 1.06zM2 17.25v-4.5a.75.75 0 011.5 0v2.69l3.22-3.22a.75.75 0 011.06 1.06L4.56 16.5h2.69a.75.75 0 010 1.5h-4.5a.75.75 0 01-.75-.75zM12.22 13.28l3.22 3.22h-2.69a.75.75 0 000 1.5h4.5a.75.75 0 00.75-.75v-4.5a.75.75 0 00-1.5 0v2.69l-3.22-3.22a.75.75 0 10-1.06 1.06zM3.5 4.56l3.22 3.22a.75.75 0 001.06-1.06L4.56 3.5h2.69a.75.75 0 000-1.5h-4.5a.75.75 0 00-.75.75v4.5a.75.75 0 001.5 0V4.56z"/>
          </svg>
          <span class="text-[9px] font-semibold leading-none">{{ t('kitchen.fullscreenLabel') }}</span>
        </button>
      </div>
    </div>

    <!-- POS-KITCHEN 15 Dec: staff (incl. kitchen-only, who land here via
         PIN switch) must clock in before any KDS mutation -- the backend
         409s not_clocked_in. The KDS had no clock-in control, so a cook
         who had not visited the waiter page first hit silent failures.
         Owners are exempt and never see this. -->
    <div
      v-if="showClockInBanner"
      class="mx-3 mt-2 flex items-center justify-between gap-3 rounded-2xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 sm:mx-4"
      role="alert"
      data-testid="kitchen-clock-in-banner"
    >
      <p class="text-sm text-amber-200">{{ t('waiterPage.mustClockInFirst') }}</p>
      <button
        type="button"
        class="ui-press ui-touch-target shrink-0 rounded-xl border border-amber-400/60 bg-amber-500/20 px-4 text-sm font-bold text-amber-100 disabled:opacity-50"
        data-testid="kitchen-clock-in-btn"
        :disabled="clockInBusy"
        @click="doKitchenClockIn"
      >{{ clockInBusy ? t('common.loading') : t('waiterPage.clockIn') }}</button>
    </div>

    <!-- New-order flash banner (supplements audio alert in noisy kitchens) -->
    <OwnerKitchenNewOrderBanner :show="newOrderFlash" />
    <button
      v-if="kitchenSoundOn && !kitchenSoundPrimed"
      type="button"
      class="mx-3 mt-2 rounded-full border border-amber-500/50 bg-amber-500/15 px-3 py-1.5 text-xs font-semibold text-amber-200"
      @click="primeKitchenSound"
    >{{ t('dailyReady.kitchenSoundTap') }}</button>

    <!-- Station / prep-station filter bars -->
    <OwnerKitchenFilterBars
      :station-filters="stationFilters"
      :active-station-filter="stationFilter"
      :prep-station-filters="prepStationFilters"
      :active-prep-station="prepStation"
      @set-station-filter="stationFilter = $event"
      @set-prep-station="prepStation = $event"
    />

    <!-- Search -->
    <div class="px-3 pb-1 pt-0.5 sm:px-4">
      <div class="relative">
        <input
          v-model="kitchenSearch"
          type="search"
          class="w-full rounded-xl border border-slate-700 bg-slate-800/70 py-2 ps-9 pe-4 text-sm text-slate-200 placeholder-slate-500 transition focus:border-slate-500 focus:outline-none focus:ring-1 focus:ring-slate-500"
          :placeholder="t('kitchen.search')"
          :aria-label="t('kitchen.search')"
        />
        <svg class="absolute start-3 top-2.5 h-4 w-4 text-slate-500 pointer-events-none" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
          <path fill-rule="evenodd" d="M9 3.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11ZM2 9a7 7 0 1 1 12.452 4.391l3.328 3.329a.75.75 0 1 1-1.06 1.06l-3.329-3.328A7 7 0 0 1 2 9Z" clip-rule="evenodd"/>
        </svg>
      </div>
    </div>

    <!-- Loading: skeleton cards matching the kitchen-grid layout -->
    <div v-if="waiter.loading" class="kitchen-grid" aria-busy="true" :aria-label="t('kitchen.activeCount', { n: 0 })">
      <div v-for="i in 3" :key="i" class="kitchen-card animate-pulse border-slate-700/40 bg-slate-800/20">
        <div class="h-1.5 w-full rounded-t-xl bg-slate-700/60" />
        <div class="flex items-start justify-between gap-2 px-4 pt-5">
          <div class="flex-1 space-y-2.5">
            <div class="h-8 w-28 rounded-lg bg-slate-700/60" />
            <div class="h-3 w-40 rounded bg-slate-800/60" />
          </div>
          <div class="flex flex-col items-end gap-2 shrink-0">
            <div class="h-6 w-14 rounded-full bg-slate-700/60" />
            <div class="h-5 w-16 rounded-full bg-slate-800/50" />
          </div>
        </div>
        <div class="mt-5 flex-1 space-y-3 px-4">
          <div v-for="j in 3" :key="j" class="flex items-center gap-3">
            <div class="h-5 w-7 rounded bg-slate-700/50" />
            <div class="h-4 rounded-md bg-slate-800/50" :style="`width: ${60 + j * 20}px`" />
          </div>
        </div>
        <div class="m-4 mt-auto h-10 rounded-xl bg-slate-700/40" />
      </div>
    </div>

    <!-- Error: order fetch failed — never show the all-clear state in this case -->
    <div v-else-if="waiter.error" class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3 mx-3 sm:mx-4" role="alert">
      <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
        <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
      </svg>
      <p class="flex-1 text-sm text-red-300">{{ waiter.error }}</p>
      <button
        class="ui-touch-target shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
        @click="doPoll"
      >{{ t('common.retry') }}</button>
    </div>

    <!-- All-day aggregate prep counts (toggle) -->
    <section
      v-else-if="allDay"
      class="kitchen-allday"
      :aria-label="t('kitchen.allDayTitle')"
    >
      <div class="kitchen-allday-head">
        <h2 class="kitchen-allday-title">{{ t('kitchen.allDayTitle') }}</h2>
        <!-- Include-held toggle -->
        <button
          type="button"
          class="kitchen-filter-btn ui-press ui-touch-target focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
          :class="includeHeld ? 'kitchen-filter-btn--active' : ''"
          :aria-pressed="includeHeld"
          :title="t('kitchen.includeHeldHint')"
          @click="includeHeld = !includeHeld"
        >{{ t('kitchen.includeHeld') }}</button>
      </div>
      <div v-if="!allDayItems.length" class="kitchen-empty" role="status" aria-live="polite">
        <p class="text-xl font-bold tracking-tight text-slate-200">{{ t('kitchen.allDayEmpty') }}</p>
      </div>
      <ul v-else role="list" class="kitchen-allday-list">
        <li
          v-for="row in allDayItems"
          :key="row.key"
          class="kitchen-allday-row"
        >
          <span class="kitchen-allday-qty tabular-nums" :aria-label="t('kitchen.allDayCount', { n: row.qty })">×{{ row.qty }}</span>
          <span class="kitchen-allday-name">{{ row.name }}</span>
          <span
            v-if="row.station"
            class="ms-auto shrink-0 rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-[11px] font-bold text-sky-400"
          >{{ row.station }}</span>
        </li>
      </ul>
    </section>

    <!-- All-clear -->
    <div v-else-if="!activeOrders.length" class="kitchen-empty" role="status" aria-live="polite">
      <!-- Checkmark icon -->
      <div class="flex h-24 w-24 items-center justify-center rounded-full border border-emerald-500/20 bg-emerald-500/10">
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" class="h-12 w-12 text-emerald-400" aria-hidden="true">
          <path d="M9 12.75 11.25 15 15 9.75M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z"/>
        </svg>
      </div>
      <p class="mt-5 text-2xl font-bold tracking-tight text-slate-100">{{ t("kitchen.allClear") }}</p>
      <p class="mt-1.5 text-sm text-slate-500">{{ t("kitchen.allClearBody") }}</p>
    </div>

    <!-- Order grid -->
    <div v-else class="kitchen-grid" role="list" :aria-label="t('kitchen.activeCount', { n: activeOrders.length })">
      <OwnerKitchenOrderCard
        v-for="(order, index) in activeOrders"
        :key="order.id"
        :order="order"
        :index="index"
        :prep-station="prepStation"
        :firing-course-order-id="firingCourseOrderId"
        :marking-all-order-ids="markingAllOrderIds"
        :waiter="waiter"
        :card-class="cardClass"
        :strip-class="stripClass"
        :headline-color-class="headlineColorClass"
        :order-headline="orderHeadline"
        :chip-class="chipClass"
        :elapsed-badge-class="elapsedBadgeClass"
        :elapsed-minutes="elapsedMinutes"
        :elapsed-label="elapsedLabel"
        :time-ago="timeAgo"
        :format-scheduled-for="formatScheduledFor"
        :kitchen-due-soon="kitchenDueSoon"
        :dj-chip-class="djChipClass"
        :dj-chip-label="djChipLabel"
        :order-ready-count="orderReadyCount"
        :is-item-held="isItemHeld"
        :lowest-held-course="lowestHeldCourse"
        :has-unready-items="hasUnreadyItems"
        :all-items-ready="allItemsReady"
        :action-btn-class="actionBtnClass"
        :action-label="actionLabel"
        @toggle-item="toggleItem"
        @fire-course="fireCourse"
        @mark-all-ready="markAllReady"
        @advance="advance"
        @print-ticket="printKitchenTicket"
      />
    </div>
  <!-- 86 Board modal (contract 7) — inside the shell so the page has a
       single root (Vue Transition warning otherwise). -->
  <OwnerKitchen86Board
    v-model:search="eightySixSearch"
    :open="eightySixOpen"
    :dishes="eightySixFiltered"
    :fetching="eightySixFetching"
    :toggling-id="eightySixTogglingId"
    @close="eightySixOpen = false"
    @toggle="toggle86Dish"
  />
  </div>
</template>

<script setup>
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "../composables/useI18n";
import BusyModeControl from "../components/BusyModeControl.vue";
import StaffPinSwitch from "../components/StaffPinSwitch.vue";
import OwnerKitchenFilterBars from "../components/OwnerKitchenFilterBars.vue";
import OwnerKitchenNewOrderBanner from "../components/OwnerKitchenNewOrderBanner.vue";
import OwnerKitchen86Board from "../components/OwnerKitchen86Board.vue";
import OwnerKitchenOrderCard from "../components/OwnerKitchenOrderCard.vue";
import { useWaiterStore } from "../stores/waiter";
import { useSessionStore } from "../stores/session";
import { useToastStore } from "../stores/toast";
import { usePrintTicket } from "../composables/usePrintTicket";
import { useNowTicker } from "../composables/useNowTicker";
import { isDueSoon } from "../lib/ownerLiveFocus";
import { chipClass as statusChipClass } from "../lib/orderStatusMeta";
import { useWakeLock } from "../composables/useWakeLock";
import { useOwnerRealtime } from "../composables/useOwnerRealtime";
import { useConfirmModal } from "../composables/useConfirmModal";
import api from "../lib/api";
import { bustCache } from "../lib/staleCache";
import { getDateTimeFormat } from "../lib/intlFormatters";

// Under KeepAlive the kitchen page stays alive across navigation — poll timer,
// wake lock and WS handlers start on activated, stop on deactivated.
defineOptions({ name: "OwnerKitchen" });

const { t, formatDateTime, currentLocale } = useI18n();
const waiter = useWaiterStore();
const session = useSessionStore();

// Offline-queue identity binding (shared KDS tablet, PIN quick-switch):
// queued advances only flush under the staff member who queued them.
watch(
  () => session.user?.id,
  (id) => waiter.setStaffId(id ?? null),
  { immediate: true }
);
const toast = useToastStore();
const { printKitchenTicket, printKitchenTicketSilent } = usePrintTicket();
const { confirm } = useConfirmModal();

// ── Clock-in gate (POS-KITCHEN 15 Dec) ─────────────────────────────────────
// Staff KDS mutations 409 not_clocked_in; owners are exempt. Track the
// open shift so the banner shows exactly when taps would fail. A failed
// shift read leaves the banner hidden (unknown != not clocked in) -- the
// advance/item error toasts remain the fallback signal.
const kitchenShift = ref(undefined); // undefined = unknown, null = no open shift
const clockInBusy = ref(false);
const showClockInBanner = computed(
  () => session.isTenantStaff && kitchenShift.value === null,
);
const loadKitchenShift = async () => {
  if (!session.isTenantStaff) return;
  try {
    const { data } = await api.get("/staff/my-shift/");
    kitchenShift.value = data || null;
  } catch {
    kitchenShift.value = undefined;
  }
};
const doKitchenClockIn = async () => {
  if (clockInBusy.value) return;
  clockInBusy.value = true;
  try {
    const { data } = await api.post("/staff/clock-in/", {});
    kitchenShift.value = data || { clock_in: new Date().toISOString() };
    // Queued offline advances kept by the not_clocked_in 409 can land now.
    if (waiter.offlineQueue.length) {
      const cbs = waiter._flushCallbacks || {};
      await waiter.flushQueue({
        onPermError: cbs.onPermError,
        onConflict: cbs.onConflict,
        onClockInRequired: cbs.onClockInRequired,
      });
    }
  } catch (err) {
    if (err?.response?.data?.code === "already_clocked_in") {
      await loadKitchenShift();
    } else {
      toast.show(t("waiterPage.clockInFailed"), "error");
    }
  } finally {
    clockInBusy.value = false;
  }
};

// ── Auto-print toggle (localStorage-persisted across page reloads) ────────────
const _AP_KEY = "kepoli.kitchen.autoPrint";
// Heavy35-A: blocked storage must not break the kitchen page or the toggle.
const autoPrint = ref((() => { try { return localStorage.getItem(_AP_KEY) === "1"; } catch { return false; } })());
const toggleAutoPrint = () => {
  autoPrint.value = !autoPrint.value;
  try { localStorage.setItem(_AP_KEY, autoPrint.value ? "1" : ""); } catch { /* best-effort */ }
};

// ── Wake lock (contract 3) ────────────────────────────────────────────────────
// useWakeLock manages its own onMounted/onUnmounted — no return value needed.
useWakeLock();

// ── Realtime channel (contract 6c — kitchen-local WS for instant updates) ────
// The kitchen has its own WS subscription so it reacts to order events even
// when the OwnerLayout WS is also running. Connecting in onActivated.
const kitchenRealtime = useOwnerRealtime((event) => {
  if (typeof event === "string" && event.startsWith("order.")) {
    doPoll();
  }
});

// ── Connection state chip (contract 6c) ───────────────────────────────────────
const wsState = computed(() => kitchenRealtime.connectionState?.value ?? "connecting");

// ── 86 board state (contract 7) ───────────────────────────────────────────────
const eightySixOpen = ref(false);
const eightySixDishes = ref([]);
const eightySixFetching = ref(false);
const eightySixSearch = ref("");
const eightySixTogglingId = ref(null);

// Stable sort order (86'd dishes pinned on top) is snapshotted once per
// board-open/refetch rather than recomputed on every toggle. Re-sorting live
// on each tap would make a row jump position mid tap-sequence (e.g. toggling
// a dish moves it to the top, so the next tap can land on a different dish).
const _eightySixOrderKey = ref(new Map());

const _rebuild86OrderKey = () => {
  const sorted = [...eightySixDishes.value].sort((a, b) => {
    if (!a.is_available && b.is_available) return -1;
    if (a.is_available && !b.is_available) return 1;
    return 0;
  });
  const map = new Map();
  sorted.forEach((d, i) => map.set(d.id, i));
  _eightySixOrderKey.value = map;
};

const eightySixFiltered = computed(() => {
  const q = eightySixSearch.value.toLowerCase();
  const orderKey = _eightySixOrderKey.value;
  const list = [...eightySixDishes.value]
    .filter((d) => d.is_published)
    .sort((a, b) => {
      const ai = orderKey.has(a.id) ? orderKey.get(a.id) : Number.MAX_SAFE_INTEGER;
      const bi = orderKey.has(b.id) ? orderKey.get(b.id) : Number.MAX_SAFE_INTEGER;
      return ai - bi;
    });
  if (!q) return list;
  return list.filter(
    (d) =>
      (d.name || "").toLowerCase().includes(q) ||
      (d.category_name || "").toLowerCase().includes(q)
  );
});

// Always refetch on open: another device (owner panel, second kitchen tablet)
// may have 86'd a dish since the board was last shown. The existing list stays
// visible while the refetch is in flight so the board never flashes empty.
const fetch86Dishes = async () => {
  // Heavy43-A: same refetch-vs-toggle stale board as OwnerOrders.
  if (eightySixFetching.value || eightySixTogglingId.value !== null) return;
  eightySixFetching.value = true;
  try {
    const { data } = await api.get("/dishes/", { timeout: 6000 });
    eightySixDishes.value = Array.isArray(data) ? data : [];
    _rebuild86OrderKey();
  } catch {
    toast.show(t("ownerHome.noDishesLoaded"), "error");
  } finally {
    eightySixFetching.value = false;
  }
};

const toggle86Dish = async (dish) => {
  // Heavy42-A: serialize (single lock was overwritten by a second
  // toggle, then cleared by the first finally — mid-PATCH re-toggle).
  if (eightySixTogglingId.value !== null) return;
  eightySixTogglingId.value = dish.id;
  const newVal = !dish.is_available;
  try {
    await api.patch(`/dishes/${dish.id}/`, { is_available: newVal });
    dish.is_available = newVal;
    const row = eightySixDishes.value.find((d) => d.id === dish.id);
    if (row && row !== dish) row.is_available = newVal;
    bustCache("menu.categories");
  } catch (err) {
    const status = err?.response?.status;
    if (status === 403) {
      toast.show(t("kitchen.eightySixToggleFailed403"), "error");
    } else {
      toast.show(t("kitchen.eightySixToggleFailed"), "error");
    }
  } finally {
    if (eightySixTogglingId.value === dish.id) eightySixTogglingId.value = null;
  }
};

const open86Board = () => {
  eightySixOpen.value = true;
  fetch86Dishes();
};

const isFullscreen = ref(false);
const stationFilter = ref("all");
const prepStation = ref("");

// ── All-day aggregate view (KDS prep counts) ──────────────────────────────────
// Toggle that swaps the per-ticket card grid for an aggregated "Burger ×14"
// rollup of how many of EACH item the kitchen still needs to make right now.
const allDay = ref(false);
// Include held (un-fired course) items in the totals (off by default — held
// items aren't being cooked yet, so the prep line usually excludes them).
const includeHeld = ref(false);

// ── Sound toggle (task 4) ─────────────────────────────────────────────────────
const KITCHEN_SOUND_KEY = "kitchen:sound";
const kitchenSoundOn = ref((() => {
  try { return localStorage.getItem(KITCHEN_SOUND_KEY) !== "off"; } catch { return true; }
})());
watch(kitchenSoundOn, (val) => {
  try { localStorage.setItem(KITCHEN_SOUND_KEY, val ? "on" : "off"); } catch { /* ignore */ }
});

// Lazy AudioContext — created only after the first user click on the sound toggle
// so Chrome's autoplay policy is satisfied.
let _kitchenAudioCtx = null;
const _ensureAudioCtx = () => {
  if (!_kitchenAudioCtx) {
    try { _kitchenAudioCtx = new (window.AudioContext || window.webkitAudioContext)(); } catch { /* unsupported */ }
  }
  return _kitchenAudioCtx;
};
const kitchenSoundPrimed = ref(false);
const primeKitchenSound = () => {
  // Prime/resume on the first user gesture anywhere (autoplay policy):
  // sound defaults ON, so without this the first beep after a reload is
  // swallowed until someone toggles sound off/on.
  const ctx = _ensureAudioCtx();
  if (ctx && ctx.state === 'suspended') {
    ctx.resume().then(() => { kitchenSoundPrimed.value = true; }).catch(() => {});
  } else if (ctx) {
    kitchenSoundPrimed.value = true;
  }
};
const toggleKitchenSound = () => {
  if (!kitchenSoundOn.value) primeKitchenSound();
  kitchenSoundOn.value = !kitchenSoundOn.value;
};

// ── Seen-IDs set for new-order detection (task 4) ────────────────────────────
// Populated after first load; any id not present on subsequent polls is "new".
let _seenOrderIds = null; // null = not yet initialized

// Elapsed badges use the shared 30-s ticker composable.
const { now: tickerNow } = useNowTicker();

// Visual flash when a new pending order arrives (supplements the audio alert)
const newOrderFlash = ref(false);
let flashTimer = null;

// Active orders — exclude completed/cancelled, apply station filter + search
const ACTIVE_STATUSES = new Set(["pending", "confirmed", "preparing", "ready"]);
const kitchenSearch = ref("");

const allActiveOrders = computed(() =>
  // P3: unsigned rounds awaiting waiter confirmation are not kitchen work.
  waiter.orders.filter(
    (o) => ACTIVE_STATUSES.has(o.status) && o.confirm_state !== "pending_confirm"
  )
);

const activeOrders = computed(() => {
  let orders = allActiveOrders.value;
  if (stationFilter.value !== "all") {
    orders = orders.filter((o) => o.fulfillment_type === stationFilter.value);
  }
  if (prepStation.value) {
    const ps = prepStation.value;
    orders = orders.filter((o) =>
      (o.items || []).some((i) => !i.is_voided && i.station === ps)
    );
  }
  const q = kitchenSearch.value.trim().toLowerCase();
  if (!q) return orders;
  return orders.filter((o) =>
    (o.order_number || "").toLowerCase().includes(q) ||
    (o.customer_name || "").toLowerCase().includes(q) ||
    (o.table_label || "").toLowerCase().includes(q)
  );
});

// All-day aggregate: sum qty of non-voided, not-yet-ready items across the
// currently filtered active orders, grouped by dish name (+ station so two
// stations cooking the same dish stay distinct). Held-course items are excluded
// unless includeHeld is on. Sorted by qty desc, then name. Pure derivation —
// reuses the same station / prep-station filtering as the card grid.
const allDayItems = computed(() => {
  const ps = prepStation.value;
  const groups = new Map();
  for (const order of activeOrders.value) {
    for (const item of order.items || []) {
      if (item.is_voided || item.is_ready) continue;
      if (ps && item.station && item.station !== ps) continue;
      if (!includeHeld.value && isItemHeld(item, order)) continue;
      const qty = Number(item.qty) || 0;
      if (qty <= 0) continue;
      const station = item.station || "";
      const key = item.dish_name + String.fromCharCode(124) + station;
      const existing = groups.get(key);
      if (existing) existing.qty += qty;
      else groups.set(key, { key, name: item.dish_name, station, qty });
    }
  }
  return [...groups.values()].sort(
    (a, b) => b.qty - a.qty || a.name.localeCompare(b.name)
  );
});

// Station filter options with live counts.
// Non-"all" options with 0 orders are hidden (no useful filter to offer).
const stationFilters = computed(() => {
  const all = allActiveOrders.value;
  const count = (type) => all.filter((o) => o.fulfillment_type === type).length;
  const counts = {
    table: count("table"),
    pickup: count("pickup"),
    delivery: count("delivery"),
  };
  return [
    { value: "all",      label: t("kitchen.filterAll"),      count: all.length },
    ...(counts.table    > 0 ? [{ value: "table",    label: t("kitchen.filterTables"),   count: counts.table }]    : []),
    ...(counts.pickup   > 0 ? [{ value: "pickup",   label: t("kitchen.pickup"),         count: counts.pickup }]   : []),
    ...(counts.delivery > 0 ? [{ value: "delivery", label: t("kitchen.delivery"),       count: counts.delivery }] : []),
  ];
});

// When the selected station filter has no more active orders, fall back to "all"
// so the kitchen never gets stuck showing an empty filtered view.
watch(stationFilters, (filters) => {
  if (stationFilter.value === "all") return;
  const still = filters.find((f) => f.value === stationFilter.value);
  if (!still || still.count === 0) stationFilter.value = "all";
});

// Prep station filter: derives distinct station names from non-voided items in the
// fulfillment-filtered pool. Only rendered when there are station-tagged items.
const prepStationFilters = computed(() => {
  let base = allActiveOrders.value;
  if (stationFilter.value !== "all") {
    base = base.filter((o) => o.fulfillment_type === stationFilter.value);
  }
  const stationSet = new Set();
  for (const order of base) {
    for (const item of order.items || []) {
      if (!item.is_voided && item.station) stationSet.add(item.station);
    }
  }
  if (!stationSet.size) return [];
  const stations = [...stationSet].sort();
  return [
    { value: "", label: t("kitchen.prepStationAll"), count: base.length },
    ...stations.map((s) => ({
      value: s,
      label: s,
      count: base.filter((o) => (o.items || []).some((i) => !i.is_voided && i.station === s)).length,
    })),
  ];
});

// When the selected prep station disappears (all its orders completed), reset.
watch(prepStationFilters, (filters) => {
  if (!prepStation.value) return;
  const still = filters.find((f) => f.value === prepStation.value);
  if (!still || still.count === 0) prepStation.value = "";
});

// Elapsed time helpers — always measure from order created_at so the badge
// shows total time the customer has been waiting, regardless of status transitions.
const elapsedMinutes = (order) => {
  return Math.floor((tickerNow.value - new Date(order.created_at).getTime()) / 60_000);
};

const elapsedBadgeClass = (minutes) => {
  if (minutes >= 20) return "border-red-500/50 bg-red-500/15 text-red-300";
  if (minutes >= 10) return "border-amber-500/50 bg-amber-500/15 text-amber-300";
  return "border-slate-600/60 bg-slate-700/40 text-slate-400";
};

// Elapsed badge label — shows minutes since order was placed.
const elapsedLabel = (order) => {
  const m = elapsedMinutes(order);
  return t("kitchen.elapsedFromOrder", { m });
};

// ── Clock ─────────────────────────────────────────────────────────────────────
const clockDisplay = ref("");
let clockTimer = null;
const updateClock = () => {
  const now = new Date();
  clockDisplay.value = getDateTimeFormat(currentLocale.value, { hour: "2-digit", minute: "2-digit" }).format(now);
};

// ── Fullscreen ────────────────────────────────────────────────────────────────
let _fsReturnFocus = null;

const toggleFullscreen = () => {
  // Save the element that has focus now so we can restore it when exiting.
  _fsReturnFocus = document.activeElement;
  if (!document.fullscreenEnabled) {
    isFullscreen.value = !isFullscreen.value;
    return;
  }
  if (!document.fullscreenElement) {
    document.documentElement.requestFullscreen().catch(() => {
      isFullscreen.value = !isFullscreen.value;
    });
    isFullscreen.value = true;
  } else {
    document.exitFullscreen();
    isFullscreen.value = false;
  }
};

const onFullscreenChange = () => {
  const wasFullscreen = isFullscreen.value;
  isFullscreen.value = Boolean(document.fullscreenElement);
  // When the user exits fullscreen (Esc or button), the browser moves focus to
  // <body>. Return it to whichever element launched the toggle.
  if (wasFullscreen && !isFullscreen.value && _fsReturnFocus) {
    _fsReturnFocus.focus?.();
    _fsReturnFocus = null;
  }
};

// ── Polling ───────────────────────────────────────────────────────────────────
let pollTimer = null;

// ── Board-staleness alarm ─────────────────────────────────────────────────────
// The kitchen polls every 10s (startKitchenPolling below). A *silent* poll
// failure is swallowed by the store (waiter.fetchOrders sets `error` only when
// NOT silent) and checkNewOrders only runs after a *successful* poll — so during
// a server hiccup while the browser is still "online" the board silently freezes
// (no beep, no flash, no warning). We surface that by watching waiter.lastSyncAt
// (stamped on every successful fetch, left untouched on failure): once its age
// exceeds the threshold we raise a prominent alarm.
//
// Threshold 45s ≈ 4.5× the 10s poll interval — comfortably past the normal
// 0-10s sync age AND the 30s tickerNow granularity, so a single dropped poll
// won't false-alarm, but a real ~1-minute freeze will. Reuses the shared 30s
// `tickerNow` (the elapsed-badge ticker) so no extra timer is added.
const STALE_THRESHOLD_MS = 45_000;
const isPolling = ref(false);

const boardStale = computed(() => {
  if (!isPolling.value) return false;   // only while mounted + actively polling
  if (!waiter.isOnline) return false;   // browser-offline → offline chip owns it (no double-signal)
  if (!waiter.lastSyncAt) return false; // never synced yet → loading/error states own it
  const last = new Date(waiter.lastSyncAt).getTime();
  if (Number.isNaN(last)) return false;
  return tickerNow.value - last > STALE_THRESHOLD_MS;
});

// Last successful sync as HH:MM — mirrors the top-bar clock formatter.
const lastSyncedDisplay = computed(() => {
  if (!waiter.lastSyncAt) return "";
  const d = new Date(waiter.lastSyncAt);
  if (Number.isNaN(d.getTime())) return "";
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { hour: "2-digit", minute: "2-digit" }).format(d);
  } catch {
    return d.toLocaleTimeString();
  }
});

const playAlert = () => {
  // Two-tone WebAudio beep — uses the lazy context so autoplay policy is satisfied.
  if (kitchenSoundOn.value) {
    try {
      const ctx = _ensureAudioCtx();
      if (ctx) {
        const play = () => {
          // Two tones: 620 Hz then 820 Hz, ~150 ms each
          [[620, 0], [820, 0.17]].forEach(([freq, delay]) => {
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.type = "sine";
            osc.frequency.value = freq;
            gain.gain.setValueAtTime(0.4, ctx.currentTime + delay);
            gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + delay + 0.3);
            osc.start(ctx.currentTime + delay);
            osc.stop(ctx.currentTime + delay + 0.32);
          });
        };
        if (ctx.state === "suspended") { ctx.resume().then(play).catch(() => {}); }
        else { play(); }
      }
    } catch { /* AudioContext unavailable */ }
  }
  // Visual flash for 4 s (supplements audio — noisy kitchen environments)
  newOrderFlash.value = true;
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { newOrderFlash.value = false; }, 4000);
};

// Alert (sound + flash) on any newly-appearing ACTIONABLE order — not just ones
// arriving in 'pending'. An order that skips straight to confirmed/preparing
// (e.g. bulk-confirmed) still needs the kitchen's attention. De-duped against
// _seenOrderIds (the same never-seen-before set that drives the toast below),
// so an existing order simply changing status never re-triggers the alert.
const checkNewOrders = (orders) => {
  const actionableIds = orders.filter((o) => ACTIVE_STATUSES.has(o.status)).map((o) => o.id);
  if (_seenOrderIds && actionableIds.some((id) => !_seenOrderIds.has(id))) playAlert();
};

// Detect truly new order IDs (any status) after first load — drives the toast.
const checkNewOrderIds = (orders) => {
  if (_seenOrderIds === null) {
    // First load — seed, no toast.
    _seenOrderIds = new Set(orders.map((o) => o.id));
    return;
  }
  const newOnes = orders.filter((o) => !_seenOrderIds.has(o.id));
  orders.forEach((o) => _seenOrderIds.add(o.id));
  if (newOnes.length > 0) {
    toast.show(t("orderFlow.newOrder"), "info");
    if (autoPrint.value) {
      newOnes.forEach((o) => printKitchenTicketSilent(o));
    }
  }
};

const doPoll = async () => {
  const results = await waiter.fetchOrders({ silent: true });
  if (Array.isArray(results)) {
    checkNewOrders(results);
    checkNewOrderIds(results);
  }
};

const onKitchenPageVisible = () => {
  if (document.visibilityState === "visible") doPoll();
};

// ── Shared start/stop helpers (used by both mount and KeepAlive activate) ─────
const startKitchenPolling = () => {
  if (pollTimer) return;
  pollTimer = setInterval(() => {
    // Do NOT skip when hidden — browser throttles hidden timers which is
    // acceptable; an explicit skip means ZERO updates and no alert beep.
    doPoll();
  }, 10_000); // 10s for kitchen — faster than regular waiter view
  isPolling.value = true;
};

const stopKitchenPolling = () => {
  clearInterval(pollTimer);
  pollTimer = null;
  isPolling.value = false;
};

const startClock = () => {
  if (clockTimer) return; // guard against double-start across activations
  updateClock();
  clockTimer = setInterval(updateClock, 1_000);
};
const stopClock = () => {
  clearInterval(clockTimer);
  clockTimer = null;
};

// One-time setup that survives KeepAlive park/unpark. Live-loop concerns
// (clock, poll, WS, wake lock) are owned by onActivated/onDeactivated so they
// pause while the page is parked behind another. onActivated fires right after
// onMounted on first mount, so the live loop still starts on initial load.
onMounted(async () => {
  // Register toast callbacks so the (shared) waiter store surfaces permanently
  // dropped offline status updates here too — kitchen staff advance orders
  // offline via the same queue, and without this wiring a permanently-dropped
  // op (400/403/404/409/422) would vanish with no feedback. Mirrors WaiterPage.
  waiter.setFlushCallbacks({
    onPermError: (_entry, err) => {
      const status = err?.response?.status;
      if (status === 409) {
        // 409 = conflict (another device already advanced this order).
        // The store already refetches. Show the conflict notice, not a generic error.
        toast.show(t('waiterPage.queueConflictRefetched'), 'info', 3500);
      } else {
        toast.show(t('waiterPage.queueOpDropped'), 'error', 4000);
      }
    },
    onConflict: () => {
      // Already handled in onPermError for 409; no extra action needed here.
    },
  });

  waiter.setupConnectivityListeners();
  loadKitchenShift(); // POS-KITCHEN 15 Dec: clock-in banner state
  document.addEventListener("pointerdown", primeKitchenSound, { once: true });
  document.addEventListener("keydown", primeKitchenSound, { once: true });
  document.addEventListener("fullscreenchange", onFullscreenChange);
  document.addEventListener("visibilitychange", onKitchenPageVisible);

  const initial = await waiter.fetchOrders();
  if (Array.isArray(initial)) {
    checkNewOrderIds(initial); // seeds _seenOrderIds on first load
  }
});

// Under KeepAlive: start the live loop when the page becomes active. This also
// fires on the first mount (after onMounted), so connect()/poll start here only
// — never duplicated in onMounted.
onActivated(() => {
  startClock();
  loadKitchenShift(); // re-check after PIN switch / clock-out elsewhere
  doPoll(); // immediate fresh state on activation
  startKitchenPolling();
  kitchenRealtime.connect();
});

// Under KeepAlive: pause the whole live loop when navigating away (wake lock is
// released by the useWakeLock composable's own onDeactivated hook).
onDeactivated(() => {
  stopKitchenPolling();
  stopClock();
  kitchenRealtime.disconnect();
  eightySixOpen.value = false; // don't leave the 86 modal teleported over another page
});

onUnmounted(() => {
  stopKitchenPolling();
  stopClock();
  clearTimeout(flashTimer);
  document.removeEventListener("pointerdown", primeKitchenSound);
  document.removeEventListener("keydown", primeKitchenSound);
  document.removeEventListener("fullscreenchange", onFullscreenChange);
  document.removeEventListener("visibilitychange", onKitchenPageVisible);
  waiter.teardownConnectivityListeners();
  kitchenRealtime.disconnect();
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
});

// ── Course sequencing helpers ──────────────────────────────────────────────────
const firingCourseOrderId = ref(null);
const markingAllOrderIds = ref(new Set()); // order ids with a "mark all ready" request in flight

const isItemHeld = (item, order) => {
  const c = item.course ?? 0;
  if (c === 0) return false;
  return c > (order.fired_course ?? 1);
};

const lowestHeldCourse = (order) => {
  if (order.fulfillment_type !== 'table') return null;
  const firedCourse = order.fired_course ?? 1;
  let lowest = null;
  for (const item of (order.items || [])) {
    const c = item.course ?? 0;
    if (c > 0 && c > firedCourse) {
      if (lowest === null || c < lowest) lowest = c;
    }
  }
  return lowest;
};

const fireCourse = async (order) => {
  const course = lowestHeldCourse(order);
  if (!course || firingCourseOrderId.value === order.id) return;
  firingCourseOrderId.value = order.id;
  try {
    const { data } = await api.post(`/staff/orders/${order.id}/fire-course/`, { course });
    const o = waiter.orders.find((x) => x.id === order.id);
    if (o) o.fired_course = data.fired_course ?? course;
  } catch (err) {
    const code = err?.response?.data?.code;
    const keyMap = {
      already_fired: 'fireCourseError_already_fired',
      not_table: 'fireCourseError_not_table',
      bad_status: 'fireCourseError_bad_status',
      invalid_course: 'fireCourseError_invalid_course',
    };
    const msgKey = keyMap[code] || 'fireCourseError_default';
    toast.show(t(`waiterPage.${msgKey}`, { n: course }), 'error');
  } finally {
    firingCourseOrderId.value = null;
  }
};

const advance = async (orderId) => {
  const order = waiter.orders.find((o) => o.id === orderId);
  if (order?.confirmation_state === 'awaiting_call') {
    toast.show(t('ownerOrders.awaitingCallTitle'), 'warning');
    return;
  }
  if (order && lowestHeldCourse(order) !== null) {
    const proceed = await confirm({
      title: t('kitchen.heldCourseWarningTitle'),
      body: t('kitchen.heldCourseWarningBody'),
      confirmLabel: t('kitchen.heldCourseWarningConfirm'),
    });
    if (!proceed) return;
  }
  const ok = await waiter.advanceStatus(orderId);
  if (!ok) toast.show(t('kitchen.updateFailed'), 'error');
};
const toggleItem = async (order, item) => {
  if (order?.confirmation_state === 'awaiting_call') {
    toast.show(t('ownerOrders.awaitingCallTitle'), 'warning');
    return;
  }
  if (item?.id == null) return; // older payloads without item ids → no-op
  const markingReady = !item.is_ready;
  const ok = await waiter.toggleItemReady(order.id, item.id, markingReady);
  if (!ok) {
    toast.show(t('kitchen.itemToggleFailed'), 'error');
  } else if (markingReady) {
    try { navigator.vibrate?.(40); } catch { /* not supported */ }
  }
};

// ── Bulk item-readiness helpers ────────────────────────────────────────────────
const orderReadyCount = (order) => {
  const trackable = order.items.filter((i) => i.id != null && !i.is_voided);
  return { done: trackable.filter((i) => i.is_ready).length, total: trackable.length };
};

const hasUnreadyItems = (order) =>
  order.items.some((i) => i.id != null && !i.is_voided && !i.is_ready);

const allItemsReady = (order) => {
  const rc = orderReadyCount(order);
  return rc.total > 0 && rc.done === rc.total;
};

const markAllReady = async (order) => {
  if (order?.confirmation_state === 'awaiting_call') {
    toast.show(t('ownerOrders.awaitingCallTitle'), 'warning');
    return;
  }
  if (markingAllOrderIds.value.has(order.id)) return;
  if (lowestHeldCourse(order) !== null) {
    const proceed = await confirm({
      title: t('kitchen.heldCourseWarningTitle'),
      body: t('kitchen.heldCourseWarningBody'),
      confirmLabel: t('kitchen.heldCourseWarningConfirm'),
    });
    if (!proceed) return;
  }
  // Use the bulk endpoint (POST /staff/orders/<id>/items/ready-all/) which
  // marks all non-voided, not-yet-ready items in a single request.
  markingAllOrderIds.value = new Set(markingAllOrderIds.value).add(order.id);
  try {
    const { data } = await api.post(`/staff/orders/${order.id}/items/ready-all/`);
    // Merge the updated order items back into the store
    const stored = waiter.orders.find((o) => o.id === order.id);
    if (stored && Array.isArray(data.items)) {
      stored.items = data.items;
    }
  } catch (err) {
    const code = err?.response?.data?.code;
    if (code === "awaiting_confirmation_call") {
      toast.show(t("ownerOrders.awaitingCallTitle"), "warning");
    } else if (code === "bad_status") {
      // B-45: the order is terminal (completed/cancelled) — say so distinctly
      // instead of the generic failure, so the kitchen knows why nothing moved.
      toast.show(t("kitchen.markAllFailedTerminal"), "error");
    } else {
      toast.show(t("kitchen.markAllFailed"), "error");
    }
  } finally {
    const next = new Set(markingAllOrderIds.value); next.delete(order.id); markingAllOrderIds.value = next;
  }
};

// ── Display helpers ────────────────────────────────────────────────────────────
const orderHeadline = (order) => {
  if (order.fulfillment_type === "table" && order.table_label) return order.table_label;
  if (order.fulfillment_type === "pickup") return t("kitchen.pickup");
  if (order.fulfillment_type === "delivery") return t("kitchen.delivery");
  return `#${order.order_number}`;
};

const timeAgo = (iso) => {
  const diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (diff < 60) return t("kitchen.justNow");
  if (diff < 3600) return t("kitchen.minsAgo", { n: Math.floor(diff / 60) });
  return t("kitchen.hrsAgo", { n: Math.floor(diff / 3600) });
};

const formatScheduledFor = (iso) => {
  if (!iso) return "";
  try {
    return formatDateTime(iso, { weekday: "short", dateStyle: undefined, timeStyle: undefined, day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  } catch {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? "" : d.toLocaleString();
  }
};

// A scheduled advance order is "due soon" once it enters its prep window (or its
// fire time has passed) — the line should start it now. Drives the DUE SOON badge.
const kitchenDueSoon = (order) => Boolean(order.scheduled_for) && isDueSoon(order, tickerNow.value);

const actionLabel = (order) => order.confirmation_state === 'awaiting_call'
  ? t("ownerOrders.awaitingCallTitle")
  : ({
  pending: t("kitchen.actionAccept"),
  confirmed: t("kitchen.actionPreparing"),
  preparing: t("kitchen.actionReady"),
  ready: order.fulfillment_type === "delivery" ? t("kitchen.actionOutForDelivery") : t("kitchen.actionDone"),
}[order.status] ?? "");

// ── Styling ────────────────────────────────────────────────────────────────────
const cardClass = (s) => ({
  pending:   "border-amber-500/30 bg-amber-500/5",
  confirmed: "border-sky-500/30 bg-sky-500/5",
  preparing: "border-orange-500/30 bg-orange-500/5",
  ready:     "border-emerald-500/30 bg-emerald-500/5",
}[s] ?? "border-slate-700/40 bg-slate-800/20");

const stripClass = (s) => ({
  pending:   "bg-amber-500",
  confirmed: "bg-sky-500",
  preparing: "bg-orange-500",
  ready:     "bg-emerald-500",
}[s] ?? "bg-slate-600");

const headlineColorClass = (s) => ({
  pending:   "text-amber-300",
  confirmed: "text-sky-300",
  preparing: "text-orange-300",
  ready:     "text-emerald-300",
}[s] ?? "text-slate-200");

// chipClass now delegates to STATUS_META (statusChipClass imported at top).
const chipClass = (s) => statusChipClass(s);

const actionBtnClass = (s) => ({
  pending:   "bg-amber-500 hover:bg-amber-400 text-white",
  confirmed: "bg-sky-500 hover:bg-sky-400 text-white",
  preparing: "bg-orange-500 hover:bg-orange-400 text-white",
  ready:     "bg-emerald-500 hover:bg-emerald-400 text-white",
}[s] ?? "bg-slate-600 hover:bg-slate-500 text-white");

// ── Delivery job chip helpers ─────────────────────────────────────────────────
const djChipClass = (djStatus) => ({
  searching:     "border-amber-500/40 bg-amber-500/10 text-amber-300",
  assigned:      "border-sky-500/40 bg-sky-500/10 text-sky-300",
  at_restaurant: "border-sky-500/40 bg-sky-500/10 text-sky-300",
  picked_up:     "border-violet-500/40 bg-violet-500/10 text-violet-300",
  delivered:     "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  failed:        "border-red-500/40 bg-red-500/10 text-red-300",
  cancelled:     "border-slate-600/40 bg-slate-800/40 text-slate-400",
}[djStatus] ?? "border-slate-600/40 bg-slate-800/40 text-slate-400");

const djChipLabel = (dj) => {
  const { status, driver_name } = dj;
  if (status === "searching")     return t("kitchen.driverSearching");
  if (status === "assigned")      return driver_name ? `${t("kitchen.driverAssigned")} · ${driver_name}` : t("kitchen.driverAssigned");
  if (status === "at_restaurant") return driver_name ? `${t("kitchen.driverAtDoor")} · ${driver_name}` : t("kitchen.driverAtDoor");
  if (status === "picked_up")     return t("kitchen.driverPickedUp");
  if (status === "delivered")     return t("kitchen.driverDelivered");
  if (status === "failed")        return t("kitchen.driverFailed");
  if (status === "cancelled")     return t("kitchen.driverCancelled");
  return status;
};
</script>

<style scoped>
/* Kitchen shell — overrides the owner layout's max-width container */
.kitchen-shell {
  position: relative;
  min-height: calc(100dvh - 8rem);
  display: flex;
  flex-direction: column;
  gap: 1rem;
  background: #0b0f1a;
  border-radius: 1rem;
  padding: 0.75rem;
}

.kitchen-shell.kitchen-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 9999;
  border-radius: 0;
  padding: 1rem;
  min-height: 100dvh;
}

.kitchen-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: rgba(15, 23, 42, 0.95);
  border: 1px solid rgba(51, 65, 85, 0.6);
  border-radius: 0.875rem;
  padding: 0.625rem 1rem;
  flex-shrink: 0;
}

.kitchen-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  flex: 1;
  min-height: 20rem;
  gap: 0;
  text-align: center;
  padding: 2rem 1rem;
}

/* Responsive grid: 1 col on phones, 2 on tablet, 3+ on wide kitchen displays */
.kitchen-grid {
  display: grid;
  gap: 1rem;
  grid-template-columns: 1fr;
  flex: 1;
  align-content: start;
}

@media (min-width: 640px) {
  .kitchen-grid {
    grid-template-columns: repeat(2, 1fr);
    gap: 1rem;
  }
}

@media (min-width: 1024px) {
  .kitchen-grid {
    grid-template-columns: repeat(3, 1fr);
    gap: 1.25rem;
  }
}

@media (min-width: 1400px) {
  .kitchen-grid {
    grid-template-columns: repeat(4, 1fr);
    gap: 1.25rem;
  }
}

.kitchen-card {
  display: flex;
  flex-direction: column;
  border-radius: 1rem;
  border-width: 1px;
  overflow: hidden;
  min-height: 20rem;
  background: rgba(15, 23, 42, 0.65);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.3), 0 1px 2px rgba(0, 0, 0, 0.2);
}

.kitchen-strip {
  height: 0.375rem;
  width: 100%;
  flex-shrink: 0;
}

/* Very large — readable at arm's length on a tablet mounted in a kitchen */
.kitchen-headline {
  font-size: clamp(1.75rem, 5vw, 2.5rem);
  font-weight: 800;
  line-height: 1.1;
  letter-spacing: -0.01em;
}

.kitchen-item {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  font-size: 1.05rem;
  line-height: 1.5;
  color: rgb(226, 232, 240);
}

.kitchen-qty {
  flex-shrink: 0;
  font-size: 1.1rem;
  font-weight: 800;
  letter-spacing: -0.01em;
}

.kitchen-name {
  min-width: 0;
  word-break: break-word;
  font-size: 1rem;
}

/* .kitchen-filter-btn/--active: still used here by the all-day toggle
   (topbar) and the includeHeld toggle (all-day section). Also duplicated in
   OwnerKitchenFilterBars.vue for its own station/prep-station nav buttons —
   see the comment in that file for why. */
.kitchen-filter-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  border-radius: 9999px;
  border: 1px solid rgba(51, 65, 85, 0.6);
  background: rgba(30, 41, 59, 0.5);
  padding: 0.375rem 1rem;
  font-size: 0.8rem;
  font-weight: 600;
  color: rgb(148, 163, 184);
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s, background 0.15s;
}

.kitchen-filter-btn:hover {
  border-color: rgba(100, 116, 139, 0.8);
  color: rgb(203, 213, 225);
  background: rgba(30, 41, 59, 0.7);
}

.kitchen-filter-btn--active {
  border-color: rgba(245, 158, 11, 0.5);
  background: rgba(245, 158, 11, 0.12);
  color: rgb(251, 191, 36);
  font-weight: 700;
}

.kitchen-fs-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 0.75rem;
  border: 1px solid rgba(51, 65, 85, 0.6);
  background: rgba(30, 41, 59, 0.55);
  padding: 0.4rem 0.5rem;
  min-height: 2.75rem;
  color: rgb(148, 163, 184);
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s, background 0.15s;
}

.kitchen-fs-btn:hover {
  border-color: rgba(100, 116, 139, 0.8);
  color: rgb(203, 213, 225);
  background: rgba(30, 41, 59, 0.8);
}

/* Staleness alarm chip — a soft pulse to catch the eye at arm's length without
   the obnoxiousness of a full-screen banner (this is a soft-failure signal). */
.kitchen-stale-chip {
  animation: kitchen-stale-pulse 2s ease-in-out infinite;
}
@keyframes kitchen-stale-pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(239, 68, 68, 0); }
  50% { box-shadow: 0 0 0 4px rgba(239, 68, 68, 0.18); }
}
@media (prefers-reduced-motion: reduce) {
  .kitchen-stale-chip { animation: none; }
}

/* New-order flash banner */
.kitchen-new-order-banner {
  position: fixed;
  top: 1.25rem;
  left: 50%;
  transform: translateX(-50%);
  z-index: 9500;
  display: inline-flex;
  align-items: center;
  gap: 0.625rem;
  background: rgba(245, 158, 11, 0.92);
  border: 1px solid rgba(251, 191, 36, 0.7);
  border-radius: 9999px;
  padding: 0.5rem 1.25rem;
  font-size: 0.9rem;
  font-weight: 800;
  color: #fff;
  letter-spacing: 0.01em;
  box-shadow: 0 4px 24px rgba(245, 158, 11, 0.55), 0 1px 4px rgba(0, 0, 0, 0.4);
  pointer-events: none;
  white-space: nowrap;
}

.kitchen-flash-enter-active,
.kitchen-flash-leave-active {
  transition: opacity 0.25s ease, transform 0.25s ease;
}
.kitchen-flash-enter-from,
.kitchen-flash-leave-to {
  opacity: 0;
  transform: translateX(-50%) translateY(-0.5rem);
}

/* All-day aggregate view */
.kitchen-allday {
  display: flex;
  flex-direction: column;
  flex: 1;
  gap: 0.75rem;
}

.kitchen-allday-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
}

.kitchen-allday-title {
  font-size: 1.05rem;
  font-weight: 800;
  letter-spacing: -0.01em;
  color: rgb(226, 232, 240);
}

.kitchen-allday-list {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  list-style: none;
  margin: 0;
  padding: 0;
}

.kitchen-allday-row {
  display: flex;
  align-items: center;
  gap: 1rem;
  border-radius: 0.875rem;
  border: 1px solid rgba(51, 65, 85, 0.5);
  background: rgba(15, 23, 42, 0.65);
  padding: 0.75rem 1.1rem;
}

.kitchen-allday-qty {
  flex-shrink: 0;
  min-width: 3.5rem;
  font-size: clamp(1.5rem, 4vw, 2.25rem);
  font-weight: 800;
  line-height: 1;
  letter-spacing: -0.02em;
  color: rgb(251, 191, 36);
}

.kitchen-allday-name {
  min-width: 0;
  word-break: break-word;
  font-size: clamp(1.1rem, 2.5vw, 1.5rem);
  font-weight: 700;
  color: rgb(226, 232, 240);
}
</style>
