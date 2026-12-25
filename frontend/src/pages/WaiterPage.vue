<template>
  <div class="space-y-4">
    <!-- First-run welcome (one-time, dismissible) (RISK FE-2) -->
    <WaiterFirstRunBanner v-if="!waiterFirstRunSeen" @dismiss="dismissWaiterFirstRun" />
    <!-- Install-the-app banner — waiters work from the installed app (RISK FE-2).
         POS-UX-8: waits until the first-run welcome is gone, so the two
         banners never stack above the work area on first use. -->
    <WaiterInstallBanner
      v-if="!isStandalone && !installDismissed && waiterFirstRunSeen"
      :can-install="canInstall"
      @install="install"
      @dismiss="installDismissed = true"
    />

    <!-- Status tabs + action buttons (RISK FE-2) -->
    <WaiterStatusTabBar
      v-model:active-tab="activeTab"
      v-model:sound-on="waiterSoundOn"
      v-model:floor-view="floorView"
      :tabs="tabs"
      :can-manage="canManageOrders"
      :current-shift="currentShift"
      :clock-busy="clockBusy"
      :shift-elapsed="shiftElapsed"
      :format-date-time="formatDateTime"
      @select-shift="openShiftSummary"
      @clock="doClock"
      @charge="openCharge"
      @new-order="onNewOrderClick"
    />

    <!-- Quick search (shown on non-shift tabs, fades in when there's something to search) -->
    <Transition name="fade">
      <label v-if="activeTab !== 'shift'" class="relative block">
        <span class="sr-only">{{ t('waiterPage.searchPlaceholder') }}</span>
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="currentColor" class="pointer-events-none absolute start-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" aria-hidden="true">
          <path fill-rule="evenodd" d="M9.965 11.026a5 5 0 1 1 1.06-1.06l2.755 2.754a.75.75 0 1 1-1.06 1.06l-2.755-2.754ZM10.5 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Z" clip-rule="evenodd"/>
        </svg>
        <input
          v-model="searchQuery"
          type="search"
          autocomplete="off"
          :placeholder="t('waiterPage.searchPlaceholder')"
          class="ui-input ps-8 text-sm placeholder:text-slate-600"
        />
      </label>
    </Transition>

    <!-- ══════════════════════════════════════════════════════════
         FLOOR MAP VIEW — responsive tile grid (Toast/TouchBistro parity)
         Shown when floorView=true, not on shift/recent tabs.
    ════════════════════════════════════════════════════════════ -->
    <Transition name="fade">
      <div
        v-if="floorView && activeTab !== 'shift' && activeTab !== 'recent'"
        class="space-y-3"
        role="region"
        :aria-label="t('waiterPage.tabFloor')"
      >
        <!-- Section filter -->
        <div v-if="floorSections.length > 1" class="flex items-center gap-2 overflow-x-auto pb-0.5" style="scrollbar-width:none">
          <button
            class="ui-state-chip ui-press ui-touch-target shrink-0 text-xs"
            :data-active="!floorSectionFilter"
            @click="floorSectionFilter = ''"
          >{{ t('waiterPage.floorAllSections') }}</button>
          <button
            v-for="sec in floorSections"
            :key="sec"
            class="ui-state-chip ui-press ui-touch-target shrink-0 text-xs"
            :data-active="floorSectionFilter === sec"
            @click="floorSectionFilter = sec"
          >{{ sec }}</button>
        </div>

        <!-- Auto-dirty on settle toggle (B-34) — the waiter can turn off the
             automatic table → dirty flip when a table's last order settles. -->
        <div class="flex items-center justify-between gap-3 rounded-xl border border-slate-700/60 bg-slate-900/60 px-3 py-2">
          <div class="min-w-0">
            <p class="text-xs font-semibold text-slate-200">{{ t('waiterPage.autoDirtyLabel') }}</p>
            <p class="text-[11px] leading-snug text-slate-500">{{ t('waiterPage.autoDirtyHint') }}</p>
          </div>
          <button
            type="button"
            role="switch"
            :aria-checked="autoDirtyOnSettle"
            :aria-label="t('waiterPage.autoDirtyLabel')"
            class="ui-press ui-touch-target shrink-0 rounded-full border px-2 py-1 text-[11px] font-semibold transition-colors focus-visible:outline-none"
            :class="autoDirtyOnSettle ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-300' : 'border-slate-600/70 bg-slate-800/60 text-slate-400'"
            @click="autoDirtyOnSettle = !autoDirtyOnSettle"
          >{{ autoDirtyOnSettle ? t('waiterPage.autoDirtyOn') : t('waiterPage.autoDirtyOff') }}</button>
        </div>

        <!-- Idle table alert banner — tables waiting >= 20 min (RISK FE-2) -->
        <Transition name="fade">
          <WaiterIdleTableAlert
            v-if="urgentFloorTiles.length > 0 && !idleAlertDismissed"
            :tiles="urgentFloorTiles"
            @dismiss="idleAlertDismissed = true"
          />
        </Transition>

        <!-- Stale table statuses warning — last /staff/tables/ poll failed; next poll retries automatically (RISK FE-2) -->
        <WaiterStaleTablesWarning v-if="tableStatusesStale" />

        <!-- Floor status legend (collapsed by default) (RISK FE-2) -->
        <WaiterFloorLegend />

        <!-- Empty state: no tables at all -->
        <div v-if="filteredFloorTiles.length === 0" class="ui-empty-state py-10 text-center">
          <p class="text-3xl" aria-hidden="true">🪑</p>
          <p class="mt-3 text-sm font-semibold text-slate-100">{{ t('waiterPage.floorEmpty') }}</p>
        </div>

        <!-- Table tile grid -->
        <WaiterFloorTileGrid
          v-else
          :tiles="filteredFloorTiles"
          :expanded-key="expandedFloorTable"
          :floor-tile-class="floorTileClass"
          :floor-dot-class="floorDotClass"
          :table-status-badge-class="tableStatusBadgeClass"
          :fmt-order-price="fmtOrderPrice"
          @toggle="toggleFloorTile"
        />

        <!-- Expanded floor tile — shows the table's order group inline -->
        <Transition name="fade">
          <section
            v-if="expandedFloorTable && expandedFloorTileData"
            :key="expandedFloorTable"
            class="space-y-2 rounded-2xl border border-slate-700/60 bg-slate-900/60 p-3"
          >
            <TableSessionPanel
              v-if="tableSessionStore.session && expandedFloorTileData.orders.some((o) => o.session_id === tableSessionStore.session.id)"
              :session="tableSessionStore.session"
              @changed="waiter.fetchOrders({ silent: true })"
            />
            <!-- Expanded header with same table-group action buttons as the list view -->
            <div class="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 px-1">
              <div class="flex items-center gap-2 min-w-0">
                <span class="text-sm font-bold text-slate-200 truncate">{{ expandedFloorTileData.tableLabel }}</span>
                <span class="text-[11px] text-slate-500">{{ expandedFloorTileData.orders.length === 1 ? t('waiterPage.tableOrders_one', { n: expandedFloorTileData.orders.length }) : t('waiterPage.tableOrders_other', { n: expandedFloorTileData.orders.length }) }}</span>
                <span
                  class="shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold"
                  :class="tableStatusBadgeClass(expandedFloorTileData.tableStatus)"
                >{{ t(`waiterPage.tableStatus_${expandedFloorTileData.tableStatus}`) }}</span>
              </div>
              <!-- U3 (R10-J): every header action carries ui-touch-target
                   (min-height 44px) — these were px-2 py-1 text-[10px]
                   (~24px) tap targets on mobile. Same buttons also render
                   in the list-view group header below; fixed there too. -->
              <div class="flex flex-wrap items-center gap-1.5">
                <button
                  v-if="expandedFloorTileData.tableId && expandedFloorTileData.tableStatus !== 'dirty' && canManageOrders"
                  :disabled="markingTableId === expandedFloorTileData.tableId"
                  class="ui-touch-target shrink-0 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[10px] font-semibold text-rose-300 transition-colors hover:border-rose-400 disabled:opacity-50"
                  @click="markTableStatus(expandedFloorTileData, 'dirty')"
                >{{ t('waiterPage.markDirty') }}</button>
                <button
                  v-if="expandedFloorTileData.tableId && expandedFloorTileData.tableStatus === 'dirty' && expandedFloorTileData.orders.length === 0 && canManageOrders"
                  :disabled="markingTableId === expandedFloorTileData.tableId"
                  class="ui-touch-target shrink-0 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 text-[10px] font-semibold text-emerald-300 transition-colors hover:border-emerald-400 disabled:opacity-50"
                  @click="markTableStatus(expandedFloorTileData, 'open')"
                >{{ t('waiterPage.markOpen') }}</button>
                <button
                  v-if="expandedFloorTileData.tableId && expandedFloorTileData.tableStatus === 'open' && canManageOrders"
                  :disabled="markingTableId === expandedFloorTileData.tableId"
                  class="ui-touch-target shrink-0 rounded-lg border border-violet-500/30 bg-violet-500/10 px-2 py-1 text-[10px] font-semibold text-violet-300 transition-colors hover:border-violet-400 disabled:opacity-50"
                  @click="markTableStatus(expandedFloorTileData, 'reserved')"
                >{{ t('waiterPage.markReserved') }}</button>
                <a
                  v-if="expandedFloorTileData.orders[0]?.table_slug"
                  :href="`/t/${encodeURIComponent(expandedFloorTileData.orders[0].table_slug)}`"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="ui-touch-target shrink-0 inline-flex items-center gap-1 rounded-lg border border-slate-600/40 bg-slate-800/60 px-2 py-1 text-[10px] font-medium text-slate-400 transition-colors hover:border-slate-500 hover:text-slate-200 focus-visible:outline-none"
                  :aria-label="t('waiterPage.openMenuLink')"
                >
                  <svg viewBox="0 0 14 14" class="h-3 w-3 shrink-0" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true"><path d="M6 2H2a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1V8"/><path d="M8 1h5m0 0v5m0-5L6 8"/></svg>
                  {{ t('waiterPage.openMenuLink') }}
                </a>
                <!-- QR code button — show for any table with a known slug -->
                <button
                  v-if="expandedFloorTileData.orders[0]?.table_slug || expandedFloorTileData.tableKey"
                  type="button"
                  class="ui-touch-target shrink-0 inline-flex items-center gap-1 rounded-lg border border-slate-600/40 bg-slate-800/60 px-2 py-1 text-[10px] font-medium text-slate-400 transition-colors hover:border-slate-500 hover:text-slate-200 focus-visible:outline-none"
                  :aria-label="t('waiterPage.showQR')"
                  @click="showTableQR(expandedFloorTileData.orders[0]?.table_slug || expandedFloorTileData.tableKey, expandedFloorTileData.tableLabel)"
                >
                  <svg viewBox="0 0 14 14" class="h-3 w-3 shrink-0" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><rect x="1" y="1" width="5" height="5" rx="0.5"/><rect x="8" y="1" width="5" height="5" rx="0.5"/><rect x="1" y="8" width="5" height="5" rx="0.5"/><path d="M8 8h2m3 0v0m0 2v1m0 2h-1m-2-1v2m0-3h0"/></svg>
                  {{ t('waiterPage.showQR') }}
                </button>
                <span v-if="expandedFloorTileData.orders.length > 0" class="shrink-0 tabular-nums text-xs font-semibold text-[var(--color-secondary)]">
                  {{ t('waiterPage.tableTotal') }}: {{ fmtOrderPrice(expandedFloorTileData.totalOutstanding, expandedFloorTileData.orders[0]?.currency) }}
                </span>
              </div>
            </div>

            <!-- Order cards for this table (same markup as list view) -->
            <div class="space-y-3 ps-2 border-s-2 border-slate-700/50">
              <!-- Empty-table quick-start: "New order for this table" -->
              <div v-if="expandedFloorTileData.orders.length === 0 && canManageOrders" class="py-4 text-center">
                <button
                  class="ui-btn-primary ui-press inline-flex items-center gap-1.5 px-4 py-2 text-sm"
                  @click="openNewOrderForTable(expandedFloorTileData)"
                >+ {{ t('waiterPage.newOrderForTable', { label: expandedFloorTileData.tableLabel }) }}</button>
              </div>
              <WaiterOrderCard
                v-for="(order, index) in expandedFloorTileData.orders"
                :key="order.id"
                :order="order"
                :index="index"
                :can-manage="canManageOrders"
                :waiter="waiter"
                :firing-course-order-id="firingCourseOrderId"
                :all-ready-busy-ids="allReadyBusyIds"
                :comping-item-id="compingItemId"
                :voiding-item-id="voidingItemId"
                :item-ready-statuses="ITEM_READY_STATUSES"
                :terminal-statuses="TERMINAL_STATUSES"
                :appendable-table-statuses="APPENDABLE_TABLE_STATUSES"
                :show-elapsed="false"
                :show-combos="true"
                :status-card-class="statusCardClass"
                :order-headline="orderHeadline"
                :time-urgency-class="timeUrgencyClass"
                :time-ago="timeAgo"
                :format-scheduled-for="formatScheduledFor"
                :waiter-dj-chip-class="waiterDjChipClass"
                :waiter-dj-chip-label="waiterDjChipLabel"
                :status-chip-class="statusChipClass"
                :status-border-class="statusBorderClass"
                :is-item-held="isItemHeld"
                :can-comp-paid-order="canCompPaidOrder"
                :can-void-paid-order="canVoidPaidOrder"
                :fmt-order-price="fmtOrderPrice"
                :action-btn-class="actionBtnClass"
                :action-label="actionLabel"
                :lowest-held-course="lowestHeldCourse"
                :order-elapsed-label="orderElapsedLabel"
                :order-elapsed-class="orderElapsedClass"
                @advance="advance(order.id)"
                @settle="settleChooser = order"
                @append="openAppend(order)"
                @fire-course="fireCourse(order)"
                @all-ready="doAllReady(order)"
                @overflow="overflowOrder = order"
                @toggle-item-ready="doToggleItemReady(order, $event)"
                @comp-item="compItem(order, $event)"
                @void-item="voidItem(order, $event)"
                @refund-handed-back="markRefundHandedBack(order)"
              />
            </div>
          </section>
        </Transition>
      </div>
    </Transition>

    <!-- New Order modal (normal mode) -->
    <WaiterNewOrder
      v-if="showNewOrder"
      :default-table-slug="newOrderDefaultTableSlug"
      :default-table-label="newOrderDefaultTableLabel"
      @close="closeNewOrder"
      @placed="onOrderPlaced"
    />

    <!-- Append items modal -->
    <WaiterNewOrder
      v-if="appendOrder"
      :append-to-order-id="appendOrder.id"
      :append-order-number="appendOrder.order_number"
      @close="appendOrder = null"
      @appended="onAppended"
    />

    <!-- Charge wallet sheet -->
    <WalletChargeSheet
      v-if="showCharge"
      :prefill-amount="chargeContext.amount"
      :order-number="chargeContext.orderNumber"
      :locked="chargeContext.locked"
      @close="showCharge = false"
      @charged="onWalletCharged"
    />

    <!-- Offline / queue indicator (RISK FE-2) -->
    <WaiterOfflineIndicator :online="waiter.isOnline" :queue-length="waiter.offlineQueue.length" />

    <!-- Loading skeleton (orders only) -->
    <div
      v-if="!floorView && activeTab !== 'shift' && (activeTab === 'recent' ? waiter.recentLoading : waiter.loading)"
      :id="`waiter-panel-${activeTab}`"
      class="space-y-3"
      role="tabpanel"
      :aria-labelledby="`waiter-tab-${activeTab}`"
      aria-live="polite"
      aria-busy="true"
      :aria-label="t('common.loading')"
    >
      <div
        v-for="i in 3"
        :key="i"
        class="ui-skeleton h-36"
      />
    </div>

    <!-- Error (orders only) -->
    <div
      v-else-if="!floorView && activeTab !== 'shift' && waiter.error"
      :id="`waiter-panel-${activeTab}`"
      role="tabpanel"
      :aria-labelledby="`waiter-tab-${activeTab}`"
    >
      <div role="alert" class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3.5">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-sm text-red-300">{{ waiter.error }}</p>
        <button class="ui-press shrink-0 rounded-lg px-2 py-0.5 text-xs font-medium text-slate-300 underline hover:text-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500/60" @click="reload">{{ t('waiterPage.retry') }}</button>
      </div>
    </div>

    <!-- Recent-tab fetch error — must win over the empty state so a failed load doesn't read as "no recent orders" -->
    <div
      v-else-if="!floorView && activeTab === 'recent' && waiter.recentError"
      :id="`waiter-panel-${activeTab}`"
      role="tabpanel"
      :aria-labelledby="`waiter-tab-${activeTab}`"
    >
      <div role="alert" class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3.5">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-sm text-red-300">{{ t('waiterPage.recentFetchError') }}</p>
        <button class="ui-press shrink-0 rounded-lg px-2 py-0.5 text-xs font-medium text-slate-300 underline hover:text-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500/60" @click="waiter.fetchRecent()">{{ t('waiterPage.retry') }}</button>
      </div>
    </div>

    <!-- Empty state (orders only) -->
    <div
      v-else-if="!floorView && activeTab !== 'shift' && visibleOrders.length === 0"
      :id="`waiter-panel-${activeTab}`"
      role="tabpanel"
      :aria-labelledby="`waiter-tab-${activeTab}`"
      class="ui-empty-state py-10 text-center"
    >
      <p class="text-3xl" aria-hidden="true">{{ activeTab === 'recent' ? '🗒️' : '✓' }}</p>
      <p class="mt-3 text-sm font-semibold text-slate-100">{{ activeTab === 'recent' ? t('waiterPage.noRecentOrders') : t('waiterPage.noActiveOrders') }}</p>
      <p class="mt-1.5 text-xs text-slate-400">{{ activeTab === 'recent' ? t('waiterPage.noRecentOrdersBody') : t('waiterPage.noActiveOrdersBody') }}</p>
    </div>

    <!-- Shift summary panel -->
    <WaiterShiftPanel
      v-else-if="activeTab === 'shift'"
      v-model:since="shiftSinceInput"
      v-model:pw-form="pwForm"
      :waiter="waiter"
      :show-shift-revenue="showShiftRevenue"
      :shift-revenue="shiftRevenue"
      :shift-load-error="shiftLoadError"
      :shift-loading="shiftLoading"
      @refresh="loadShiftSummary"
      @retry-shift="loadMyShift"
      @submit-password="submitPasswordChange"
    />

    <!-- Order cards (with optional table grouping) -->
    <div
      v-else-if="!floorView && activeTab !== 'shift'"
      :id="`waiter-panel-${activeTab}`"
      role="tabpanel"
      :aria-labelledby="`waiter-tab-${activeTab}`"
      class="space-y-4"
    >
      <!-- Table groups -->
      <template v-if="showGrouped">
        <section
          v-for="group in tableGrouping.tableGroups"
          :key="group.tableKey"
          class="space-y-2"
        >
          <!-- Table section header -->
          <div class="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 px-1">
            <div class="flex items-center gap-2 min-w-0">
              <span class="text-sm font-bold text-slate-200 truncate">{{ group.tableLabel }}</span>
              <span class="text-[11px] text-slate-500">{{ group.orders.length === 1 ? t('waiterPage.tableOrders_one', { n: group.orders.length }) : t('waiterPage.tableOrders_other', { n: group.orders.length }) }}</span>
              <!-- Table-state badge -->
              <span
                class="shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold"
                :class="tableStatusBadgeClass(group.tableStatus)"
              >{{ t(`waiterPage.tableStatus_${group.tableStatus}`) }}</span>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <!-- Mark-dirty / mark-clean quick actions -->
              <button
                v-if="group.tableId && group.tableStatus !== 'dirty' && canManageOrders"
                :disabled="markingTableId === group.tableId"
                class="ui-touch-target shrink-0 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[10px] font-semibold text-rose-300 transition-colors hover:border-rose-400 disabled:opacity-50"
                @click="markTableStatus(group, 'dirty')"
              >{{ t('waiterPage.markDirty') }}</button>
              <button
                v-if="group.tableId && group.tableStatus === 'dirty' && group.orders.length === 0 && canManageOrders"
                :disabled="markingTableId === group.tableId"
                class="ui-touch-target shrink-0 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 text-[10px] font-semibold text-emerald-300 transition-colors hover:border-emerald-400 disabled:opacity-50"
                @click="markTableStatus(group, 'open')"
              >{{ t('waiterPage.markOpen') }}</button>
              <button
                v-if="group.tableId && group.tableStatus === 'open' && canManageOrders"
                :disabled="markingTableId === group.tableId"
                class="ui-touch-target shrink-0 rounded-lg border border-violet-500/30 bg-violet-500/10 px-2 py-1 text-[10px] font-semibold text-violet-300 transition-colors hover:border-violet-400 disabled:opacity-50"
                @click="markTableStatus(group, 'reserved')"
              >{{ t('waiterPage.markReserved') }}</button>
              <span class="shrink-0 tabular-nums text-xs font-semibold text-[var(--color-secondary)]">
                {{ t('waiterPage.tableTotal') }}: {{ fmtOrderPrice(group.totalOutstanding, group.orders[0]?.currency) }}
              </span>
              <!-- Table menu link — opens customer-facing menu for this table in a new tab -->
              <a
                v-if="group.orders[0]?.table_slug"
                :href="`/t/${encodeURIComponent(group.orders[0].table_slug)}`"
                target="_blank"
                rel="noopener noreferrer"
                class="ui-touch-target shrink-0 inline-flex items-center gap-1 rounded-lg border border-slate-600/40 bg-slate-800/60 px-2 py-1 text-[10px] font-medium text-slate-400 transition-colors hover:border-slate-500 hover:text-slate-200 focus-visible:outline-none"
                :aria-label="t('waiterPage.openMenuLink')"
              >
                <svg viewBox="0 0 14 14" class="h-3 w-3 shrink-0" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true"><path d="M6 2H2a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1V8"/><path d="M8 1h5m0 0v5m0-5L6 8"/></svg>
                {{ t('waiterPage.openMenuLink') }}
              </a>
              <!-- New order for this table (shown on the group header for quick re-ordering) -->
              <button
                v-if="canManageOrders"
                class="ui-touch-target shrink-0 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 text-[10px] font-semibold text-emerald-300 transition-colors hover:border-emerald-400"
                @click="openNewOrderForTable(group)"
              >+ {{ t('waiterPage.floorNewOrder') }}</button>
            </div>
          </div>
          <!-- Orders within this table -->
          <div class="space-y-3 ps-2 border-s-2 border-slate-700/50">
            <WaiterOrderCard
              v-for="(order, index) in group.orders"
              :key="order.id"
              :order="order"
              :index="index"
              :can-manage="canManageOrders"
              :waiter="waiter"
              :firing-course-order-id="firingCourseOrderId"
              :all-ready-busy-ids="allReadyBusyIds"
              :comping-item-id="compingItemId"
              :voiding-item-id="voidingItemId"
              :item-ready-statuses="ITEM_READY_STATUSES"
              :terminal-statuses="TERMINAL_STATUSES"
              :appendable-table-statuses="APPENDABLE_TABLE_STATUSES"
              :show-elapsed="false"
              :show-combos="true"
              :status-card-class="statusCardClass"
              :order-headline="orderHeadline"
              :time-urgency-class="timeUrgencyClass"
              :time-ago="timeAgo"
              :format-scheduled-for="formatScheduledFor"
              :waiter-dj-chip-class="waiterDjChipClass"
              :waiter-dj-chip-label="waiterDjChipLabel"
              :status-chip-class="statusChipClass"
              :status-border-class="statusBorderClass"
              :is-item-held="isItemHeld"
              :can-comp-paid-order="canCompPaidOrder"
              :can-void-paid-order="canVoidPaidOrder"
              :fmt-order-price="fmtOrderPrice"
              :action-btn-class="actionBtnClass"
              :action-label="actionLabel"
              :lowest-held-course="lowestHeldCourse"
              :order-elapsed-label="orderElapsedLabel"
              :order-elapsed-class="orderElapsedClass"
              @advance="advance(order.id)"
              @settle="settleChooser = order"
              @append="openAppend(order)"
              @fire-course="fireCourse(order)"
              @all-ready="doAllReady(order)"
              @overflow="overflowOrder = order"
              @toggle-item-ready="doToggleItemReady(order, $event)"
              @comp-item="compItem(order, $event)"
              @void-item="voidItem(order, $event)"
                @refund-handed-back="markRefundHandedBack(order)"
            />
          </div>
        </section>

        <!-- Non-table orders below groups (if any) -->
        <div v-if="tableGrouping.nonTableOrders.length" class="space-y-3">
          <WaiterOrderCard
            v-for="(order, index) in tableGrouping.nonTableOrders"
            :key="order.id"
            :order="order"
            :index="index"
            :can-manage="canManageOrders"
            :waiter="waiter"
            :firing-course-order-id="firingCourseOrderId"
            :all-ready-busy-ids="allReadyBusyIds"
            :comping-item-id="compingItemId"
            :voiding-item-id="voidingItemId"
            :item-ready-statuses="ITEM_READY_STATUSES"
            :terminal-statuses="TERMINAL_STATUSES"
            :appendable-table-statuses="APPENDABLE_TABLE_STATUSES"
            :show-elapsed="true"
            :show-combos="true"
            :status-card-class="statusCardClass"
            :order-headline="orderHeadline"
            :time-urgency-class="timeUrgencyClass"
            :time-ago="timeAgo"
            :format-scheduled-for="formatScheduledFor"
            :waiter-dj-chip-class="waiterDjChipClass"
            :waiter-dj-chip-label="waiterDjChipLabel"
            :status-chip-class="statusChipClass"
            :status-border-class="statusBorderClass"
            :is-item-held="isItemHeld"
            :can-comp-paid-order="canCompPaidOrder"
            :can-void-paid-order="canVoidPaidOrder"
            :fmt-order-price="fmtOrderPrice"
            :action-btn-class="actionBtnClass"
            :action-label="actionLabel"
            :lowest-held-course="lowestHeldCourse"
            :order-elapsed-label="orderElapsedLabel"
            :order-elapsed-class="orderElapsedClass"
            @advance="advance(order.id)"
            @settle="settleChooser = order"
            @append="openAppend(order)"
            @fire-course="fireCourse(order)"
            @all-ready="doAllReady(order)"
            @overflow="overflowOrder = order"
            @toggle-item-ready="doToggleItemReady(order, $event)"
            @comp-item="compItem(order, $event)"
            @void-item="voidItem(order, $event)"
                @refund-handed-back="markRefundHandedBack(order)"
          />
        </div>
      </template>

      <!-- Flat list when no grouping applies -->
      <template v-else>
      <WaiterOrderCard
        v-for="(order, index) in visibleOrders"
        :key="order.id"
        :order="order"
        :index="index"
        :can-manage="canManageOrders"
        :waiter="waiter"
        :firing-course-order-id="firingCourseOrderId"
        :all-ready-busy-ids="allReadyBusyIds"
        :comping-item-id="compingItemId"
        :voiding-item-id="voidingItemId"
        :item-ready-statuses="ITEM_READY_STATUSES"
        :terminal-statuses="TERMINAL_STATUSES"
        :appendable-table-statuses="APPENDABLE_TABLE_STATUSES"
        :show-elapsed="false"
        :show-combos="false"
        :status-card-class="statusCardClass"
        :order-headline="orderHeadline"
        :time-urgency-class="timeUrgencyClass"
        :time-ago="timeAgo"
        :format-scheduled-for="formatScheduledFor"
        :waiter-dj-chip-class="waiterDjChipClass"
        :waiter-dj-chip-label="waiterDjChipLabel"
        :status-chip-class="statusChipClass"
        :status-border-class="statusBorderClass"
        :is-item-held="isItemHeld"
        :can-comp-paid-order="canCompPaidOrder"
        :can-void-paid-order="canVoidPaidOrder"
        :fmt-order-price="fmtOrderPrice"
        :action-btn-class="actionBtnClass"
        :action-label="actionLabel"
        :lowest-held-course="lowestHeldCourse"
        :order-elapsed-label="orderElapsedLabel"
        :order-elapsed-class="orderElapsedClass"
        @advance="advance(order.id)"
        @settle="settleChooser = order"
        @append="openAppend(order)"
        @fire-course="fireCourse(order)"
        @all-ready="doAllReady(order)"
        @overflow="overflowOrder = order"
        @toggle-item-ready="doToggleItemReady(order, $event)"
        @comp-item="compItem(order, $event)"
        @void-item="voidItem(order, $event)"
                @refund-handed-back="markRefundHandedBack(order)"
      />
      </template>
    </div>
  </div>

  <!-- Customer trust rating modal (server-only) — also prompted right after a
       dine-in order is settled & closed, the moment service ends. -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0"
    >
      <div
        v-if="ratingOrder"
        class="fixed inset-0 z-[2000] flex items-end justify-center bg-black/60 p-3 backdrop-blur-sm sm:items-center"
        @click.self="requestCloseCustomerRating"
      >
        <div
          ref="ratingDialogRef"
          class="ui-panel max-h-[92dvh] w-full max-w-sm space-y-3 overflow-y-auto p-4"
          role="dialog"
          aria-modal="true"
          :aria-busy="submittingCustRating"
          :aria-label="t('ownerOrders.customerRatingTitle')"
        >
          <!-- Inner form body extracted (RISK FE-2); the shell + focus trap stay here. -->
          <WaiterCustomerRatingForm
            v-model:score="custRatingScore"
            v-model:note="custRatingNote"
            :order="ratingOrder"
            :busy="submittingCustRating"
            @close="requestCloseCustomerRating"
            @submit="submitCustomerRating"
          />
        </div>
      </div>
    </Transition>
  </Teleport>

  <!-- Settle: choose how the order was paid (cash or wallet) -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0"
    >
      <div
        v-if="settleChooser"
        class="fixed inset-0 z-[2500] flex items-end justify-center bg-black/60 p-3 backdrop-blur-sm sm:items-center"
        @click.self="!settleBusy && (settleChooser = null)"
      >
        <div
          ref="settleDialogRef"
          class="ui-panel max-h-[92dvh] w-full max-w-sm space-y-3 overflow-y-auto p-4"
          role="dialog"
          aria-modal="true"
          :aria-label="t('waiterPage.settleTitle')"
        >
          <!-- Inner body extracted (RISK FE-2); the shell + focus trap + all settle handlers stay here. -->
          <WaiterSettleSheet
            v-model:split-by-seat-mode="splitBySeatMode"
            v-model:cash-received="cashReceived"
            v-model:split-section-open="splitSectionOpen"
            v-model:split-amount="splitAmount"
            :order="settleChooser"
            :seat-groups="seatGroups"
            :seat-groups-loading="seatGroupsLoading"
            :seat-groups-error="seatGroupsError"
            :cash-change="cashChange"
            :settle-outstanding="settleOutstanding"
            :fmt-order-price="fmtOrderPrice"
            :seat-group-label="seatGroupLabel"
            :busy="settleBusy"
            @close="!settleBusy && (settleChooser = null)"
            @load-seat-groups="loadSeatGroups(settleChooser)"
            @pay-cash="payCash(settleChooser, $event)"
            @pay-card="payCard(settleChooser, $event)"
            @pay-wallet="payWallet(settleChooser)"
            @pay-cash-for-seat="payCashForSeat(settleChooser, $event)"
            @pay-wallet-for-seat="payWalletForSeat(settleChooser, $event)"
            @pay-card-for-seat="payCardForSeat(settleChooser, $event)"
          />
        </div>
      </div>
    </Transition>
  </Teleport>

  <!-- Bill / receipt modal -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0 scale-95"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0 scale-95"
    >
      <div
        v-if="billOrder"
        class="fixed inset-0 z-[4000] flex items-center justify-center p-4 bg-black/70 no-print"
        @click.self="billOrder = null"
      >
        <div ref="billDialogRef" role="dialog" aria-modal="true" aria-labelledby="waiter-bill-dialog-title" class="bill-sheet w-full max-w-sm rounded-2xl bg-white text-slate-900 shadow-2xl overflow-hidden">
          <!-- Header -->
          <div class="bill-header bg-slate-900 px-5 py-4 text-center">
            <p class="text-xs font-semibold uppercase tracking-widest text-slate-400">{{ tenantName }}</p>
            <h2 id="waiter-bill-dialog-title" class="mt-0.5 text-base font-bold text-white">{{ t('waiterPage.billTitle') }}</h2>
          </div>

          <!-- Meta -->
          <div class="px-5 pt-4 pb-2 border-b border-slate-200 space-y-1">
            <div class="flex justify-between text-sm">
              <span class="text-slate-500">{{ t('waiterPage.billOrderNum') }}</span>
              <span class="font-semibold">#{{ billOrder.order_number }}</span>
            </div>
            <div class="flex justify-between text-sm">
              <span class="text-slate-500">{{ t('waiterPage.billTable') }}</span>
              <span class="font-semibold">{{ orderHeadline(billOrder) }}</span>
            </div>
            <div v-if="billOrder.customer_name" class="flex justify-between text-sm">
              <span class="text-slate-500">{{ t('waiterPage.billCustomer') }}</span>
              <span class="font-semibold">{{ billOrder.customer_name }}</span>
            </div>
            <div class="flex justify-between text-xs text-slate-400">
              <span>{{ billDateTime(billOrder.created_at) }}</span>
            </div>
          </div>

          <!-- Items -->
          <ul class="px-5 py-3 space-y-1.5 border-b border-slate-200">
            <li
              v-for="(item, idx) in billOrder.items"
              :key="idx"
              class="flex items-baseline justify-between gap-2 text-sm"
              :class="(item.is_voided || item.is_comped) ? 'opacity-50' : ''"
            >
              <span class="min-w-0" :class="(item.is_voided || item.is_comped) ? 'line-through text-slate-400' : 'text-slate-700'">
                <span class="font-semibold" :class="(item.is_voided || item.is_comped) ? 'text-slate-400' : 'text-slate-900'">{{ item.qty }}×</span>
                {{ item.dish_name }}
                <span v-if="item.note" class="text-[11px] italic text-slate-400"> ({{ item.note }})</span>
                <span v-if="item.is_voided" class="ms-1 rounded-full bg-red-100 px-1.5 py-0.5 text-[9px] font-semibold text-red-500 not-italic no-underline" style="text-decoration:none">{{ t('waiterPage.voidedBadge') }}</span>
                <span v-else-if="item.is_comped" class="ms-1 rounded-full bg-amber-100 px-1.5 py-0.5 text-[9px] font-semibold text-amber-600 not-italic no-underline" style="text-decoration:none">{{ t('waiterPage.compedBadge') }}</span>
              </span>
              <span class="shrink-0 tabular-nums" :class="(item.is_voided || item.is_comped) ? 'line-through text-slate-300' : 'text-slate-600'">
                {{ fmtOrderPrice(item.subtotal ?? (item.unit_price * item.qty), billOrder.currency) }}
              </span>
            </li>
          </ul>

          <!-- Total + wallet deduction -->
          <div class="px-5 py-3 space-y-1">
            <div class="flex items-center justify-between">
              <span class="text-sm font-semibold text-slate-600">{{ t('waiterPage.billTotal') }}</span>
              <span class="text-lg font-bold text-slate-900">{{ fmtOrderPrice(billOrder.total, billOrder.currency) }}</span>
            </div>
            <div v-if="Number(billOrder.wallet_amount_paid) > 0" class="flex items-center justify-between text-xs">
              <span class="text-emerald-600">💰 {{ t('waiterPage.billWallet') }}</span>
              <span class="text-emerald-600 font-semibold">−{{ fmtOrderPrice(billOrder.wallet_amount_paid, billOrder.currency) }}</span>
            </div>
          </div>

          <!-- Paid-in-full confirmation banner -->
          <div v-if="billOrder.payment_status === 'paid'" class="mx-5 mb-2 flex items-center gap-2 rounded-xl bg-emerald-50 px-4 py-2.5">
            <svg viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4 shrink-0 text-emerald-600" aria-hidden="true"><path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.857-9.809a.75.75 0 00-1.214-.882l-3.483 4.79-1.88-1.88a.75.75 0 10-1.06 1.061l2.5 2.5a.75.75 0 001.137-.089l4-5.5z" clip-rule="evenodd"/></svg>
            <span class="text-sm font-semibold text-emerald-700">{{ t('waiterPage.billPaidFull') }}</span>
          </div>

          <!-- Pay with wallet (when there's still an outstanding amount) -->
          <div v-if="billOutstanding > 0 && canManageOrders" class="px-5 pb-1 no-print">
            <button
              class="w-full rounded-xl border border-emerald-500/60 bg-emerald-500/10 py-2.5 text-sm font-semibold text-emerald-700 transition-colors hover:bg-emerald-500/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
              @click="chargeFromBill"
            ><span aria-hidden="true">💰</span> {{ t('waiterPage.billPayWallet', { amount: fmtOrderPrice(billOutstanding, billOrder.currency) }) }}</button>
          </div>

          <!-- Actions -->
          <div class="flex gap-2 px-5 pb-5 no-print">
            <button
              class="flex-1 rounded-xl bg-slate-900 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
              @click="printBill"
            ><span aria-hidden="true">🖨</span> {{ t('waiterPage.billPrint') }}</button>
            <button
              class="rounded-xl border border-slate-300 px-4 py-2.5 text-sm text-slate-600 transition-colors hover:border-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
              @click="billOrder = null"
            >{{ t('waiterPage.billClose') }}</button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>

  <!-- Transfer-items modal (B5) -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0 scale-95"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0 scale-95"
    >
      <div
        v-if="transferModal"
        class="fixed inset-0 z-[4100] flex items-end justify-center p-4 bg-black/70 sm:items-center"
        @click.self="closeTransfer"
      >
        <div
          ref="transferDialogRef"
          role="dialog"
          aria-modal="true"
          :aria-busy="transferBusy"
          :aria-label="t('waiterPage.transferTitle')"
          class="w-full max-w-md rounded-2xl bg-slate-900 shadow-2xl overflow-hidden"
        >
          <div class="flex items-center justify-between gap-2 px-4 pt-4 pb-3 border-b border-slate-800">
            <h2 class="text-sm font-bold text-white">{{ t('waiterPage.transferTitle') }}</h2>
            <button class="text-slate-400 hover:text-slate-200 transition-colors focus-visible:outline-none disabled:opacity-50" :aria-label="t('common.close')" :disabled="transferBusy" @click="closeTransfer">✕</button>
          </div>
          <div class="px-4 py-3 space-y-3 max-h-[60dvh] overflow-y-auto">
            <p class="text-[11px] text-slate-400 uppercase tracking-wide font-semibold">{{ t('waiterPage.transferSelectItems') }}</p>
            <div class="space-y-1">
              <label
                v-for="item in (transferSrcOrder?.items || []).filter(i => !i.is_voided)"
                :key="item.id"
                class="flex items-center gap-3 cursor-pointer rounded-xl px-3 py-2 transition-colors hover:bg-slate-800"
              >
                <input
                  type="checkbox"
                  class="h-4 w-4 rounded border-slate-600 bg-slate-800 accent-indigo-500"
                  :checked="transferSelectedIds.has(item.id)"
                  @change="toggleTransferItem(item.id)"
                />
                <span class="flex-1 text-sm text-slate-200">{{ item.dish_name }}</span>
                <span class="text-xs text-slate-400 tabular-nums">×{{ item.qty }}</span>
              </label>
            </div>
            <div class="space-y-1">
              <p class="text-[11px] text-slate-400 uppercase tracking-wide font-semibold">{{ t('waiterPage.transferDestLabel') }}</p>
              <select
                v-model="transferDestId"
                :aria-label="t('waiterPage.transferDestLabel')"
                class="w-full rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                <option value="">{{ t('waiterPage.transferSelectDest') }}</option>
                <option v-for="opt in transferDestOptions" :key="opt.id" :value="opt.id">{{ opt.label }}</option>
              </select>
            </div>
            <p v-if="transferError" class="text-xs text-rose-400" role="alert">{{ transferError }}</p>
          </div>
          <div class="flex gap-2 px-4 pt-2 pb-4">
            <button
              class="flex-1 rounded-xl border border-slate-700 py-2.5 text-sm text-slate-300 transition-colors hover:border-slate-500 focus-visible:outline-none disabled:opacity-50"
              :disabled="transferBusy"
              @click="closeTransfer"
            >{{ t('waiterPage.billClose') }}</button>
            <button
              :disabled="transferBusy"
              class="flex-1 rounded-xl bg-indigo-600 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-indigo-500 disabled:opacity-50 focus-visible:outline-none"
              @click="submitTransfer"
            >{{ transferBusy ? t('waiterPage.transferring') : t('waiterPage.transferConfirm') }}</button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>

  <!-- Merge-orders modal (B5) -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0 scale-95"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0 scale-95"
    >
      <div
        v-if="mergeModal"
        class="fixed inset-0 z-[4100] flex items-end justify-center p-4 bg-black/70 sm:items-center"
        @click.self="closeMerge"
      >
        <div
          ref="mergeDialogRef"
          role="dialog"
          aria-modal="true"
          :aria-busy="mergeBusy"
          :aria-label="t('waiterPage.mergeTitle')"
          class="w-full max-w-sm rounded-2xl bg-slate-900 shadow-2xl overflow-hidden"
        >
          <div class="flex items-center justify-between gap-2 px-4 pt-4 pb-3 border-b border-slate-800">
            <h2 class="text-sm font-bold text-white">{{ t('waiterPage.mergeTitle') }}</h2>
            <button class="text-slate-400 hover:text-slate-200 transition-colors focus-visible:outline-none disabled:opacity-50" :aria-label="t('common.close')" :disabled="mergeBusy" @click="closeMerge">✕</button>
          </div>
          <div class="px-4 py-4 space-y-3">
            <div class="rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-400">
              {{ t('waiterPage.mergeDestLabel') }}: <span class="font-semibold text-slate-200">#{{ mergeDestOrder?.order_number }} · {{ mergeDestOrder?.table_label }}</span>
            </div>
            <div class="space-y-1">
              <p class="text-[11px] text-slate-400 uppercase tracking-wide font-semibold">{{ t('waiterPage.mergeSrcLabel') }}</p>
              <select
                v-model="mergeSrcId"
                :aria-label="t('waiterPage.mergeSrcLabel')"
                class="w-full rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-slate-200 focus:outline-none focus:ring-2 focus:ring-teal-500"
              >
                <option value="">{{ t('waiterPage.transferSelectDest') }}</option>
                <option v-for="opt in mergeSrcOptions" :key="opt.id" :value="opt.id">{{ opt.label }}</option>
              </select>
            </div>
            <p v-if="mergeError" class="text-xs text-rose-400" role="alert">{{ mergeError }}</p>
          </div>
          <div class="flex gap-2 px-4 pt-0 pb-4">
            <button
              class="flex-1 rounded-xl border border-slate-700 py-2.5 text-sm text-slate-300 transition-colors hover:border-slate-500 focus-visible:outline-none disabled:opacity-50"
              :disabled="mergeBusy"
              @click="closeMerge"
            >{{ t('waiterPage.billClose') }}</button>
            <button
              :disabled="mergeBusy"
              class="flex-1 rounded-xl bg-teal-600 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-teal-500 disabled:opacity-50 focus-visible:outline-none"
              @click="submitMerge"
            >{{ mergeBusy ? t('waiterPage.merging') : t('waiterPage.mergeConfirm') }}</button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>

  <!-- Overflow action sheet (transfer / merge / bill — thumb-reach) -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0"
    >
      <div
        v-if="overflowOrder"
        class="fixed inset-0 z-[4150] flex items-end justify-center bg-black/60 p-3 backdrop-blur-sm"
        @click.self="overflowOrder = null"
      >
        <div
          ref="overflowDialogRef"
          class="ui-panel max-h-[92dvh] w-full max-w-sm space-y-2 overflow-y-auto p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="waiter-overflow-title"
        >
          <p id="waiter-overflow-title" class="text-xs font-semibold uppercase tracking-wider text-slate-400 px-1">
            #{{ overflowOrder.order_number }} · {{ orderHeadline(overflowOrder) }}
          </p>
          <!-- Transfer items -->
          <button
            v-if="canManageOrders && overflowOrder.fulfillment_type === 'table' && ACTIVE_TABLE_STATUSES.has(overflowOrder.status) && overflowOrder.payment_status !== 'paid' && !Number(overflowOrder.wallet_amount_paid) && !Number(overflowOrder.amount_paid) && overflowOrder.items?.length"
            class="ui-press ui-touch-target flex w-full items-center gap-3 rounded-xl border border-indigo-500/40 bg-indigo-500/10 px-4 py-3 text-sm font-semibold text-indigo-300 transition-colors hover:border-indigo-400 focus-visible:outline-none"
            @click="openTransfer(overflowOrder); overflowOrder = null"
          >{{ t('waiterPage.transferBtn') }}</button>
          <!-- Merge into… -->
          <button
            v-if="canManageOrders && overflowOrder.fulfillment_type === 'table' && ACTIVE_TABLE_STATUSES.has(overflowOrder.status) && overflowOrder.payment_status !== 'paid' && !Number(overflowOrder.wallet_amount_paid) && !Number(overflowOrder.amount_paid)"
            class="ui-press ui-touch-target flex w-full items-center gap-3 rounded-xl border border-teal-500/40 bg-teal-500/10 px-4 py-3 text-sm font-semibold text-teal-300 transition-colors hover:border-teal-400 focus-visible:outline-none"
            @click="openMerge(overflowOrder); overflowOrder = null"
          >{{ t('waiterPage.mergeBtn') }}</button>
          <!-- Bill / receipt -->
          <button
            class="ui-press ui-touch-target flex w-full items-center gap-3 rounded-xl border border-slate-600/70 bg-slate-800/50 px-4 py-3 text-sm font-semibold text-slate-300 transition-colors hover:border-slate-500 focus-visible:outline-none"
            @click="openBill(overflowOrder); overflowOrder = null"
          ><span aria-hidden="true">🧾</span> {{ t('waiterPage.billBtn') }}</button>
          <button
            class="ui-press ui-touch-target w-full px-3 py-2 text-xs font-medium text-slate-400 hover:text-slate-200 focus-visible:outline-none"
            @click="overflowOrder = null"
          >{{ t('common.cancel') }}</button>
        </div>
      </div>
    </Transition>
  </Teleport>

  <!-- Void-reason bottom sheet -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0"
    >
      <div
        v-if="voidSheet"
        class="fixed inset-0 z-[4200] flex items-end justify-center bg-black/60 p-3 backdrop-blur-sm sm:items-center"
        @click.self="voidSheet = null"
      >
        <div
          ref="voidDialogRef"
          class="ui-panel max-h-[92dvh] w-full max-w-sm space-y-3 overflow-y-auto p-4"
          role="dialog"
          aria-modal="true"
          :aria-label="t('waiterPage.voidItem')"
        >
          <div>
            <p class="ui-kicker">{{ t('waiterPage.voidItem') }}</p>
            <p class="mt-0.5 text-xs font-semibold text-slate-200 truncate">{{ voidSheet.item.dish_name }}</p>
            <p class="mt-0.5 text-[11px] font-medium tabular-nums text-slate-400">{{ fmtOrderPrice(voidSheet.item.subtotal ?? (voidSheet.item.unit_price * voidSheet.item.qty), voidSheet.order.currency) }}</p>
            <p class="mt-1 text-[11px] text-slate-400">{{ t('waiterPage.voidReasonSheet') }}</p>
          </div>
          <!-- Preset chips -->
          <div class="flex flex-wrap gap-2">
            <button
              v-for="key in VOID_PRESETS"
              :key="key"
              class="ui-press ui-tap-expand rounded-full border px-3 py-1 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-red-500/60"
              :class="voidPickedPreset === key
                ? 'border-red-500/60 bg-red-500/15 text-red-300'
                : 'border-slate-600/70 bg-slate-800/60 text-slate-300 hover:border-slate-500 hover:text-slate-100'"
              @click="voidPickedPreset = key"
            >{{ t(`waiterPage.${key}`) }}</button>
          </div>
          <!-- Free-text for "Other" -->
          <input
            v-if="voidPickedPreset === 'voidReasonOther'"
            v-model="voidCustomReason"
            :aria-label="t('waiterPage.voidReasonOtherPlaceholder')"
            type="text"
            maxlength="120"
            class="ui-input w-full text-sm"
            :placeholder="t('waiterPage.voidReasonOtherPlaceholder')"
            autofocus
          />
          <p v-if="!voidReasonValid" class="text-[11px] text-amber-400">{{ t('waiterPage.voidReasonRequired') }}</p>
          <div class="flex items-center justify-end gap-2 pt-1">
            <button
              class="ui-press ui-touch-target px-3 py-2 text-xs font-medium text-slate-400 hover:text-slate-200 focus-visible:outline-none"
              @click="voidSheet = null"
            >{{ t('common.cancel') }}</button>
            <button
              class="ui-press ui-touch-target rounded-xl border border-red-500/50 bg-red-500/15 px-4 py-2 text-xs font-semibold text-red-300 transition-colors hover:border-red-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-500/40 disabled:opacity-50"
              :disabled="!!voidingItemId || !voidReasonValid"
              @click="submitVoid"
            >{{ t('waiterPage.voidItem') }}</button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>

  <!-- Comp-reason bottom sheet (V3) — mirrors the void-reason sheet above -->
  <Teleport to="body">
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0"
    >
      <div
        v-if="compSheet"
        class="fixed inset-0 z-[4200] flex items-end justify-center bg-black/60 p-3 backdrop-blur-sm sm:items-center"
        @click.self="compSheet = null"
      >
        <div
          ref="compDialogRef"
          class="ui-panel max-h-[92dvh] w-full max-w-sm space-y-3 overflow-y-auto p-4"
          role="dialog"
          aria-modal="true"
          :aria-label="t('waiterPage.compItem')"
        >
          <div>
            <p class="ui-kicker">{{ t('waiterPage.compItem') }}</p>
            <p class="mt-0.5 text-xs font-semibold text-slate-200 truncate">{{ compSheet.item.dish_name }}</p>
            <p class="mt-0.5 text-[11px] font-medium tabular-nums text-slate-400">{{ fmtOrderPrice(compSheet.item.subtotal ?? (compSheet.item.unit_price * compSheet.item.qty), compSheet.order.currency) }}</p>
            <p class="mt-1 text-[11px] text-slate-400">{{ t('waiterPage.compReasonSheet') }}</p>
          </div>
          <!-- Preset chips -->
          <div class="flex flex-wrap gap-2">
            <button
              v-for="key in COMP_PRESETS"
              :key="key"
              class="ui-press ui-tap-expand rounded-full border px-3 py-1 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500/60"
              :class="compPickedPreset === key
                ? 'border-amber-500/60 bg-amber-500/15 text-amber-300'
                : 'border-slate-600/70 bg-slate-800/60 text-slate-300 hover:border-slate-500 hover:text-slate-100'"
              @click="compPickedPreset = key"
            >{{ t(`waiterPage.${key}`) }}</button>
          </div>
          <!-- Free-text for "Other" -->
          <input
            v-if="compPickedPreset === 'compReasonOther'"
            v-model="compCustomReason"
            :aria-label="t('waiterPage.compReasonOtherPlaceholder')"
            type="text"
            maxlength="120"
            class="ui-input w-full text-sm"
            :placeholder="t('waiterPage.compReasonOtherPlaceholder')"
            autofocus
          />
          <p v-if="!compReasonValid" class="text-[11px] text-amber-400">{{ t('waiterPage.compReasonRequired') }}</p>
          <div class="flex items-center justify-end gap-2 pt-1">
            <button
              class="ui-press ui-touch-target px-3 py-2 text-xs font-medium text-slate-400 hover:text-slate-200 focus-visible:outline-none"
              @click="compSheet = null"
            >{{ t('common.cancel') }}</button>
            <button
              class="ui-press ui-touch-target rounded-xl border border-amber-500/50 bg-amber-500/15 px-4 py-2 text-xs font-semibold text-amber-300 transition-colors hover:border-amber-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-500/40 disabled:opacity-50"
              :disabled="!!compingItemId || !compReasonValid"
              @click="submitComp"
            >{{ t('waiterPage.compItem') }}</button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>

  <!-- Table QR code modal -->
  <WaiterTableQRModal
    :qr-data-url="qrDataUrl"
    :qr-table-label="qrTableLabel"
    @close="qrDataUrl = ''"
  />
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from "vue";
import { useI18n } from "../composables/useI18n";
import { useInstallPrompt } from "../composables/useInstallPrompt";
import { useWaiterStore } from "../stores/waiter";
import { useMenuStore } from "../stores/menu";
import { useToastStore } from "../stores/toast";
import { useTenantStore } from "../stores/tenant";
import { useSessionStore } from "../stores/session";
import WaiterNewOrder from "../components/WaiterNewOrder.vue";
import WalletChargeSheet from "../components/WalletChargeSheet.vue";
import WaiterTableQRModal from "../components/WaiterTableQRModal.vue";
import WaiterShiftPanel from "../components/WaiterShiftPanel.vue";
import WaiterOfflineIndicator from "../components/WaiterOfflineIndicator.vue";
import WaiterStatusTabBar from "../components/WaiterStatusTabBar.vue";
import WaiterFloorTileGrid from "../components/WaiterFloorTileGrid.vue";
import WaiterOrderCard from "../components/WaiterOrderCard.vue";
import WaiterFirstRunBanner from "../components/WaiterFirstRunBanner.vue";
import WaiterInstallBanner from "../components/WaiterInstallBanner.vue";
import WaiterFloorLegend from "../components/WaiterFloorLegend.vue";
import WaiterIdleTableAlert from "../components/WaiterIdleTableAlert.vue";
import WaiterStaleTablesWarning from "../components/WaiterStaleTablesWarning.vue";
import WaiterCustomerRatingForm from "../components/WaiterCustomerRatingForm.vue";
import WaiterSettleSheet from "../components/WaiterSettleSheet.vue";
import TableSessionPanel from "../components/TableSessionPanel.vue";
import { useTableSessionStore } from "../stores/tableSession";
import api from "../lib/api";
import { chipClass as _statusChipClass } from "../lib/orderStatusMeta";
import { loadQRCode } from "../lib/qr";
import { useNowTicker } from "../composables/useNowTicker";
import { useWakeLock } from "../composables/useWakeLock";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useFocusTrap } from "../composables/useFocusTrap";

const { t, formatDateTime, currentLocale } = useI18n();
const { canInstall, isStandalone, install } = useInstallPrompt();
const installDismissed = ref(false);

// First-run welcome (one-time, dismissible).
const WAITER_FIRSTRUN_KEY = "kepoli.waiter.firstRun";
const waiterFirstRunSeen = ref(false);
try { waiterFirstRunSeen.value = localStorage.getItem(WAITER_FIRSTRUN_KEY) === "1"; } catch (e) { void e; waiterFirstRunSeen.value = true; }
const dismissWaiterFirstRun = () => {
  waiterFirstRunSeen.value = true;
  try { localStorage.setItem(WAITER_FIRSTRUN_KEY, "1"); } catch (e) { void e; }
};
const waiter = useWaiterStore();
const menu = useMenuStore();
// Screen Wake Lock — prevents the waiter tablet from sleeping during service
useWakeLock();
// 30-s ticker for elapsed-time badges on active cards (task 3)
const { now: tickerNow } = useNowTicker();

const shiftElapsed = computed(() => {
  const clockIn = waiter.currentShift?.clock_in;
  if (!clockIn) return null;
  const ms = tickerNow.value - new Date(clockIn).getTime();
  if (ms < 0) return null;
  const totalMin = Math.floor(ms / 60000);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return h > 0 ? t("waiterPage.shiftElapsedHours", { h, m }) : t("waiterPage.shiftElapsedMinutes", { m });
});

const toast = useToastStore();
const tenant = useTenantStore();
const session = useSessionStore();
// Staff need the 'manage orders' permission to mutate orders or take payment;
// owners always have it. Read-only staff still see the board.
const canManageOrders = computed(() => session.canManageOrders);
const tenantName = computed(() => tenant.resolvedMeta?.name || '');

// ── New-order audio alert ────────────────────────────────────────────────────
const WAITER_SOUND_KEY = typeof window === 'undefined' ? 'waiter:sound' : `waiter:sound:${window.location.hostname}`;
const waiterSoundOn = ref((() => { try { return localStorage.getItem(WAITER_SOUND_KEY) !== 'off'; } catch { return true; } })());
watch(waiterSoundOn, (v) => { try { localStorage.setItem(WAITER_SOUND_KEY, v ? 'on' : 'off'); } catch { /* ignore */ } });
// ── Table QR code modal ───────────────────────────────────────────────────────
const qrTableLabel = ref('');
const qrDataUrl = ref('');
const showTableQR = async (slug, label) => {
  if (!slug) return;
  qrTableLabel.value = label || slug;
  qrDataUrl.value = '';
  const url = window.location.origin + '/t/' + encodeURIComponent(slug);
  try {
    const QRCode = await loadQRCode();
    qrDataUrl.value = await QRCode.toDataURL(url, { width: 220, margin: 2, color: { dark: '#1e293b', light: '#f8fafc' } });
  } catch {
    qrDataUrl.value = '';
    // B-10: a failed generation used to be a silent no-op (the modal only
    // renders when qrDataUrl is set) — surface it like OwnerTables does.
    toast.show(t('ownerTables.qrGenerateFailed'), 'error', 3000);
  }
};

// The new-order sound + haptic alert lives in the polling loop (playAlert, gated on
// waiterSoundOn). A second watch-driven beeper used to live here — it double-fired with
// playAlert on every new order and, because it was the ONLY mute-aware path, made the 🔕
// toggle look broken (the poll alert kept beeping through it). Consolidated onto the
// single poll-driven, mute-guarded playAlert.

const showNewOrder = ref(false);
// When opening new-order from a floor tile, pre-seed these so the waiter
// doesn't have to re-pick the table. Both reset to '' on close.
const newOrderDefaultTableSlug = ref('');
const newOrderDefaultTableLabel = ref('');
// Append mode: { id, order_number } of the order to append items to, or null.
const appendOrder = ref(null);
// Overflow action sheet — opens when waiter taps "…" on a card footer.
const overflowOrder = ref(null); // order object whose overflow sheet is open

// Open "New order" pre-seeded for the given floor tile.
// If the table already has active orders, confirm first — nudges the waiter
// toward the existing running tab instead of silently starting a second, independent order.
const openNewOrderForTable = async (tile) => {
  // Same clock-in guard as the toolbar "+ New order" (onNewOrderClick): a
  // not-clocked-in staff member is blocked from every new-order entry point
  // with the identical toast, not just the toolbar one.
  // B-08: re-fetch shift state before refusing (see ensureShiftForAction).
  if (!(await ensureShiftForAction())) return;
  if (tile.orders?.length > 0) {
    const ok = await confirm({
      title: t('waiterPage.dupOrderConfirmTitle'),
      body: t('waiterPage.dupOrderConfirmBody'),
      confirmLabel: t('waiterPage.dupOrderConfirmBtn'),
      danger: false,
    });
    if (!ok) return;
  }
  newOrderDefaultTableSlug.value = tile.tableKey || '';
  newOrderDefaultTableLabel.value = tile.tableLabel || '';
  showNewOrder.value = true;
};

const closeNewOrder = () => {
  showNewOrder.value = false;
  newOrderDefaultTableSlug.value = '';
  newOrderDefaultTableLabel.value = '';
};

// Void item
// An already-PAID order can still be voided automatically only when it was
// settled via wallet (wallet_amount_paid > 0) — the backend auto-refunds that
// case via credit_wallet. A PAID order settled in cash (or any other non-wallet
// tender) has no automatic way to hand back the difference, so the backend
// rejects the void (cannot_void_paid) and the button must not be offered.
// Mirrors the exact rule in menu/views.py StaffVoidOrderItemView.
const canVoidPaidOrder = (order) => {
  if (order.payment_status !== 'paid') return true;
  return Number(order.wallet_amount_paid) > 0;
};
const voidingItemId = ref(null);
// Void-reason bottom sheet state
const voidSheet = ref(null);  // { order, item } when the sheet is open, else null
const voidCustomReason = ref('');
const VOID_PRESETS = ['voidReasonWrongItem', 'voidReasonChangedMind', 'voidReasonKitchenError', 'voidReasonComp', 'voidReasonOther'];
const voidPickedPreset = ref('');  // key of selected preset, or '' for none

// A reason is required before a void can be submitted: either a non-"Other" preset,
// or "Other" with non-empty free text.
const voidReasonValid = computed(() => {
  if (!voidPickedPreset.value) return false;
  if (voidPickedPreset.value === 'voidReasonOther') return voidCustomReason.value.trim().length > 0;
  return true;
});

// Comp item (V3) — make a line item free with a required reason, distinct from
// Void. Reuses the exact void-flow UI shape (bottom sheet, preset chips +
// "Other" free text) per the backend StaffCompOrderItemView contract.
// A PAID-in-cash order (wallet_amount_paid<=0) cannot be auto-comped — same
// automatic-refund constraint as void — so the button must not be offered then.
// Mirrors the exact rule in menu/views.py StaffCompOrderItemView.
const canCompPaidOrder = (order) => {
  if (order.payment_status !== 'paid') return true;
  return Number(order.wallet_amount_paid) > 0;
};
const compingItemId = ref(null);
// Comp-reason bottom sheet state
const compSheet = ref(null);  // { order, item } when the sheet is open, else null
const compCustomReason = ref('');
const COMP_PRESETS = ['compReasonGoodwill', 'compReasonComplaint', 'compReasonLoyalty', 'compReasonManager', 'compReasonOther'];
const compPickedPreset = ref('');  // key of selected preset, or '' for none

// A reason is required before a comp can be submitted: either a non-"Other" preset,
// or "Other" with non-empty free text.
const compReasonValid = computed(() => {
  if (!compPickedPreset.value) return false;
  if (compPickedPreset.value === 'compReasonOther') return compCustomReason.value.trim().length > 0;
  return true;
});

// Fire course
const firingCourseOrderId = ref(null);
const refundingOrderId = ref(null); // heavy52-a: refund-handed-back double-tap lock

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

const isItemHeld = (item, order) => {
  const c = item.course ?? 0;
  if (c === 0) return false;
  return c > (order.fired_course ?? 1);
};

// Next23 B carried: the waiter holding the cash records the cancel
// refund handed back (next22 owner button, waiter parity); the
// drawer line clears from the response payload.
const markRefundHandedBack = async (order) => {
  if (refundingOrderId.value) return;
  refundingOrderId.value = order.id;
  try {
    const { data } = await api.post(
      `/staff/orders/${order.id}/refund-handed-back/`, {});
    const o = waiter.orders.find((x) => x.id === order.id) || order;
    o.refund_due = data.refund_due;
    o.refund_due_by_method = data.refund_due_by_method;
    toast.show(t('ownerOrders.refundHandedBack'), 'success');
  } catch {
    toast.show(t('ownerOrders.markPaidFailed'), 'error');
  } finally {
    if (refundingOrderId.value === order.id) refundingOrderId.value = null;
  }
};

const fireCourse = async (order) => {
  const course = lowestHeldCourse(order);
  // heavy52-a: serialize across orders — a second order overwrote the
  // single lock and the first finally cleared it mid-POST.
  if (!course || firingCourseOrderId.value) return;
  firingCourseOrderId.value = order.id;
  try {
    const { data } = await api.post(`/staff/orders/${order.id}/fire-course/`, { course });
    // Optimistically patch the order in the store list so cards update instantly.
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
    if (firingCourseOrderId.value === order.id) firingCourseOrderId.value = null;
  }
};

const openAppend = (order) => {
  appendOrder.value = { id: order.id, order_number: order.order_number };
};

const onAppended = () => {
  appendOrder.value = null;
  waiter.fetchOrders({ silent: true });
};

const voidItem = (order, item) => {
  // heavy52-a: void/comp cross-lock — comp in flight (or its sheet open)
  // must not let a void start on the same item, and vice versa.
  if (voidingItemId.value || compingItemId.value || compSheet.value) return;
  voidPickedPreset.value = '';
  voidCustomReason.value = '';
  voidSheet.value = { order, item };
};

const submitVoid = async () => {
  if (!voidSheet.value || voidingItemId.value || compingItemId.value) return;
  if (!voidReasonValid.value) return;
  const { order, item } = voidSheet.value;
  // B-13: send the preset KEY, not the localized label. The backend stores
  // the posted string verbatim (menu/views.py StaffVoidOrderItemView:5585),
  // so a localized label would record the same reason in FR/EN/AR depending
  // on the waiter's locale. Labels apply only at display time (cf.
  // OwnerOrders CANCEL_REASON_CODES / cancelReasonLabel). "Other" stays
  // free text.
  const reason = voidPickedPreset.value === 'voidReasonOther'
    ? voidCustomReason.value.trim()
    : voidPickedPreset.value || '';
  voidSheet.value = null;
  voidingItemId.value = item.id;
  try {
    const voidRes = await api.post(`/staff/orders/${order.id}/items/${item.id}/void/`, { reason });
    // R7-02: the void response surfaces overpay_cash — show it so staff see the
    // cash excess instead of discovering it at settle time.
    if (voidRes?.data?.overpay_cash) {
      toast.show(t('waiterPage.overpayCash', { amount: fmtOrderPrice(voidRes.data.overpay_cash, order.currency) }), 'warning');
    } else {
      toast.show(t('waiterPage.itemVoided'), 'success');
    }
    await waiter.fetchOrders({ silent: true });
  } catch (err) {
    // Backstop for the already-paid-in-cash case: the void button is normally
    // hidden by canVoidPaidOrder(), but this covers a stale-order-state race
    // (e.g. another device settled the order in cash just before this tap).
    if (err?.response?.data?.code === 'cannot_void_paid') {
      toast.show(t('waiterPage.cannotVoidPaid'), 'error');
      await waiter.fetchOrders({ silent: true });
    } else {
      toast.show(t('waiterPage.voidFailed'), 'error');
    }
  } finally {
    if (voidingItemId.value === item.id) voidingItemId.value = null;
  }
};

// Comp item (V3) — mirrors submitVoid, posting to the comp endpoint instead.
const compItem = (order, item) => {
  if (compingItemId.value || voidingItemId.value || voidSheet.value) return;
  compPickedPreset.value = '';
  compCustomReason.value = '';
  compSheet.value = { order, item };
};

const submitComp = async () => {
  if (!compSheet.value || compingItemId.value || voidingItemId.value) return;
  if (!compReasonValid.value) return;
  const { order, item } = compSheet.value;
  // B-13: send the preset KEY, not the localized label. The backend stores
  // the posted string verbatim (menu/views.py StaffCompOrderItemView:5944),
  // so a localized label would record the same reason in FR/EN/AR depending
  // on the waiter's locale. Labels apply only at display time (cf.
  // OwnerOrders CANCEL_REASON_CODES / cancelReasonLabel). "Other" stays
  // free text.
  const reason = compPickedPreset.value === 'compReasonOther'
    ? compCustomReason.value.trim()
    : compPickedPreset.value || '';
  compSheet.value = null;
  compingItemId.value = item.id;
  try {
    const compRes = await api.post(`/staff/orders/${order.id}/items/${item.id}/comp/`, { reason });
    // R7-02: same overpay_cash surfacing as the void path.
    if (compRes?.data?.overpay_cash) {
      toast.show(t('waiterPage.overpayCash', { amount: fmtOrderPrice(compRes.data.overpay_cash, order.currency) }), 'warning');
    } else {
      toast.show(t('waiterPage.itemComped'), 'success');
    }
    await waiter.fetchOrders({ silent: true });
  } catch (err) {
    // Backstop for the already-paid-in-cash case: the comp button is normally
    // hidden by canCompPaidOrder(), but this covers a stale-order-state race
    // (e.g. another device settled the order in cash just before this tap).
    if (err?.response?.data?.code === 'cannot_comp_paid') {
      toast.show(t('waiterPage.cannotCompPaid'), 'error');
      await waiter.fetchOrders({ silent: true });
    } else {
      toast.show(t('waiterPage.compFailed'), 'error');
    }
  } finally {
    if (compingItemId.value === item.id) compingItemId.value = null;
  }
};

// ── Item readiness ─────────────────────────────────────────────────────────────
// Statuses where it makes sense for a waiter to tick items ready (at the pass).
const ITEM_READY_STATUSES = new Set(['confirmed', 'preparing', 'ready']);

const allReadyBusyIds = ref(new Set());

const doToggleItemReady = async (order, item) => {
  if (!canManageOrders.value) return;
  const ok = await waiter.toggleItemReady(order.id, item.id, !item.is_ready);
  // Surface a silent failure: the store reverts the optimistic tick, so without this the
  // item snaps back with no message and the pass/kitchen state is wrong unknowingly.
  if (!ok) toast.show(t('waiterPage.itemReadyFailed'), 'error');
};

const doAllReady = async (order) => {
  if (allReadyBusyIds.value.has(order.id)) return;
  allReadyBusyIds.value = new Set([...allReadyBusyIds.value, order.id]);
  try {
    const ok = await waiter.bulkItemsReady(order.id);
    if (!ok) toast.show(t('waiterPage.allReadyFailed'), 'error');
  } finally {
    allReadyBusyIds.value = new Set([...allReadyBusyIds.value].filter((id) => id !== order.id));
  }
};

// ── Table grouping (waiter) ────────────────────────────────────────────────────
const TERMINAL_STATUSES = new Set(['cancelled', 'completed', 'delivered']);
const ACTIVE_TABLE_STATUSES = new Set(['pending', 'confirmed', 'preparing', 'ready']);
// Subset of ACTIVE_TABLE_STATUSES that the backend append-items endpoint accepts.
// Excludes 'ready' — the backend rejects appends to a 'ready' order with 409 bad_status,
// so the "+ Add items" button must not be offered in that state.
const APPENDABLE_TABLE_STATUSES = new Set(['pending', 'confirmed', 'preparing']);

// tableStatusMap: slug → { id, status, capacity } from GET /api/staff/tables/
const tableStatusMap = ref(new Map());
// Set when the last /staff/tables/ poll failed — table statuses shown may be stale.
// Cleared automatically as soon as a subsequent poll succeeds.
const tableStatusesStale = ref(false);

const loadTableStatuses = async () => {
  try {
    const { data } = await api.get('/staff/tables/');
    const m = new Map();
    for (const t of Array.isArray(data) ? data : []) {
      // R10-06: today's reservations ride along so the floor tiles show them.
      m.set(t.slug, { id: t.id, status: t.status, capacity: t.capacity, reservations: Array.isArray(t.reservations) ? t.reservations : [] });
    }
    tableStatusMap.value = m;
    tableStatusesStale.value = false;
  } catch (e) {
    void e;
    tableStatusesStale.value = true;
  }
};

// ── Floor map view ────────────────────────────────────────────────────────────
// View-mode toggle: false = list (default), true = floor grid
const floorView = ref(false);
// Which tile is currently expanded (shows its orders inline) — tableKey string or null
const expandedFloorTable = ref(null);
// Section filter for the floor tiles
const floorSectionFilter = ref('');

// Active list/tab selection. Declared HERE (not with the other tab state ~800 lines
// below) because the reset watch on the next line reads it eagerly at setup — a
// later `const` would be in the temporal dead zone and throw
// "Cannot access 'activeTab' before initialization", white-screening the page.
// Regression guard: __tests__/WaiterPage.mount.test.js.
const activeTab = ref("needs_action");

// Reset expanded tile and section filter when leaving floor view or changing tabs
watch([floorView, activeTab], () => {
  expandedFloorTable.value = null;
  floorSectionFilter.value = '';
});

// All floor tiles: tables from tableStatusMap augmented with order data.
// Also includes tables that have active orders even if not yet in tableStatusMap
// (e.g. first load before /staff/tables/ resolves).
const allFloorTiles = computed(() => {
  // Build from tableStatusMap (explicit table records)
  const tilesMap = new Map();
  for (const [key, info] of tableStatusMap.value.entries()) {
    tilesMap.set(key, {
      tableKey: key,
      tableLabel: key, // will be overridden by orderGroup label if available
      tableId: info.id,
      tableStatus: info.status || 'open',
      tableCapacity: info.capacity || 0,
      tableSection: info.section || '',
      orders: [],
      totalOutstanding: 0,
      longestElapsedLabel: null,
      longestElapsedClass: '',
      reservations: info.reservations || [], // R10-06: today's bookings for this table
    });
  }

  // Merge in order groups from tableGrouping computed
  for (const group of tableGrouping.value.tableGroups) {
    const key = group.tableKey;
    if (!tilesMap.has(key)) {
      // Table has active orders but wasn't in tableStatusMap — include it
      tilesMap.set(key, {
        tableKey: key,
        tableLabel: group.tableLabel,
        tableId: group.tableId,
        tableStatus: group.tableStatus,
        tableCapacity: group.tableCapacity || 0,
        tableSection: '',
        orders: group.orders,
        totalOutstanding: group.totalOutstanding,
        longestElapsedLabel: null,
        longestElapsedClass: '',
        reservations: [], // no table record loaded, so no reservations known
      });
    } else {
      const tile = tilesMap.get(key);
      tile.tableLabel = group.tableLabel || key;
      tile.tableId = group.tableId || tile.tableId;
      // Effective status: override with group status (occupied/dirty/reserved)
      tile.tableStatus = group.tableStatus;
      tile.tableCapacity = group.tableCapacity || tile.tableCapacity;
      tile.orders = group.orders;
      tile.totalOutstanding = group.totalOutstanding;
    }
  }

  // Compute longest elapsed for each tile
  const tiles = [...tilesMap.values()];
  for (const tile of tiles) {
    // Fallback: if tableLabel is just the key (slug), title-case it
    if (tile.tableLabel === tile.tableKey) {
      tile.tableLabel = tile.tableKey.replace(/-/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
    }
    if (tile.orders.length > 0) {
      let maxMinutes = 0;
      let worstOrder = null;
      for (const order of tile.orders) {
        const m = orderElapsedMinutes(order);
        if (m !== null && m > maxMinutes) {
          maxMinutes = m;
          worstOrder = order;
        }
      }
      if (worstOrder) {
        tile.longestElapsedLabel = orderElapsedLabel(worstOrder);
        tile.longestElapsedClass = orderElapsedClass(worstOrder);
      }
    }
  }

  // Sort: occupied first, then reserved, then open, then dirty; within each by label
  const ORDER = { occupied: 0, reserved: 1, open: 2, dirty: 3 };
  tiles.sort((a, b) => {
    const diff = (ORDER[a.tableStatus] ?? 4) - (ORDER[b.tableStatus] ?? 4);
    if (diff !== 0) return diff;
    return a.tableLabel.localeCompare(b.tableLabel);
  });

  return tiles;
});

// Unique sections from all floor tiles (for the section filter row)
const floorSections = computed(() => {
  const secs = new Set();
  for (const tile of allFloorTiles.value) {
    if (tile.tableSection) secs.add(tile.tableSection);
  }
  return [...secs].sort();
});

// Filtered tiles by selected section
const filteredFloorTiles = computed(() => {
  if (!floorSectionFilter.value) return allFloorTiles.value;
  return allFloorTiles.value.filter((t) => t.tableSection === floorSectionFilter.value);
});

// Tables with at least one order waiting >= 20 minutes (red threshold)
const urgentFloorTiles = computed(() =>
  allFloorTiles.value.filter((tile) =>
    tile.orders.some((o) => {
      const m = orderElapsedMinutes(o);
      return m !== null && m >= 20;
    })
  )
);
const idleAlertDismissed = ref(false);

// Data for the currently-expanded floor tile (used by the expanded panel)
const expandedFloorTileData = computed(() =>
  expandedFloorTable.value
    ? allFloorTiles.value.find((t) => t.tableKey === expandedFloorTable.value) ?? null
    : null
);

// Tap on a floor tile: toggle expansion. If it has no orders, open "New Order"
const tableSessionStore = useTableSessionStore();
const toggleFloorTile = (tile) => {
  if (expandedFloorTable.value === tile.tableKey) {
    expandedFloorTable.value = null;
  } else {
    expandedFloorTable.value = tile.tableKey;
    // P3: load the live session bill for the panel (best-effort).
    const sessionId = (tile.orders || []).find((o) => o.session_id)?.session_id;
    if (sessionId) tableSessionStore.fetchSession(sessionId).catch(() => {});
  }
};

// ── Floor tile style helpers ───────────────────────────────────────────────────
const floorTileClass = (status) => {
  if (status === 'occupied') return 'border-amber-500/40 bg-amber-500/8 hover:border-amber-400/60';
  if (status === 'dirty')    return 'border-rose-500/40 bg-rose-500/8 hover:border-rose-400/60';
  if (status === 'reserved') return 'border-violet-500/40 bg-violet-500/8 hover:border-violet-400/60';
  return 'border-emerald-500/30 bg-emerald-500/5 hover:border-emerald-400/50'; // open
};

const floorDotClass = (status) => {
  if (status === 'occupied') return 'bg-amber-400';
  if (status === 'dirty')    return 'bg-rose-400';
  if (status === 'reserved') return 'bg-violet-400';
  return 'bg-emerald-400'; // open
};

// ── Clock-in / clock-out (B4) ─────────────────────────────────────────────────
const currentShift = ref(null);
const clockBusy = ref(false);
const { confirm } = useConfirmModal();

// B-08: shift-load state. A transient /staff/my-shift/ failure must not read
// as "not clocked in": shiftLoadError holds the failure (cleared on success)
// and the clock-in guards re-fetch once before refusing an action.
const shiftLoadError = ref('');
const shiftLoading = ref(false);

const loadMyShift = async () => {
  shiftLoading.value = true;
  try {
    const { data } = await api.get('/staff/my-shift/');
    currentShift.value = data || null;
    shiftLoadError.value = '';
  } catch (e) {
    // Surfaced with Retry in the shift panel; a stale null would otherwise
    // block every new-order/payment entry point with "must clock in first".
    shiftLoadError.value = t('waiterPage.shiftLoadError');
    void e;
  } finally {
    shiftLoading.value = false;
  }
};

// B-08: re-check shift state before refusing an action with "must clock in
// first". When the last shift fetch failed, currentShift is a stale null and
// the waiter may in fact be clocked in — one re-fetch first; refuse only
// when the state is known (fetch succeeded) or the re-fetch still shows
// no shift.
const ensureShiftForAction = async () => {
  if (currentShift.value) return true;
  if (shiftLoadError.value) await loadMyShift();
  if (currentShift.value) return true;
  toast.show(t('waiterPage.mustClockInFirst'), 'warning');
  // Point at the control: scroll the tab bar to the Clock in button and
  // focus it so the waiter lands on the action, not just the message.
  const clockInBtn = document.getElementById('waiter-clock-in-btn');
  clockInBtn?.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' });
  clockInBtn?.focus({ preventScroll: true });
  return false;
};

const doClock = async (direction) => {
  // B-08: if the shift state is unknown (last load failed), re-check before
  // clocking in — the waiter may already be clocked in and a second
  // clock-in would 409. After a successful re-fetch the tab bar already
  // shows the true state, so there is nothing left to do.
  if (direction === 'in' && shiftLoadError.value) {
    await loadMyShift();
    if (currentShift.value) return;
  }
  if (direction === 'out') {
    const ok = await confirm({
      title: t('waiterPage.clockOutConfirmTitle'),
      body: t('waiterPage.clockOutConfirmBody'),
      confirmLabel: t('waiterPage.clockOut'),
    });
    if (!ok) return;
  }
  clockBusy.value = true;
  try {
    if (direction === 'in') {
      const { data } = await api.post('/staff/clock-in/', {});
      currentShift.value = data;
      // R10-07: ops kept by flushQueue on a clock-in 409 retry now -- the
      // waiter is clocked in again, so the kept advances can land.
      if (waiter.offlineQueue.length) {
        const cbs = waiter._flushCallbacks || {};
        await waiter.flushQueue({
          onPermError: cbs.onPermError,
          onConflict: cbs.onConflict,
          onClockInRequired: cbs.onClockInRequired,
        });
      }
    } else {
      const { data } = await api.post('/staff/clock-out/', {});
      currentShift.value = null;
      void data;
    }
  } catch (e) {
    void e;
    toast.show(
      direction === 'in' ? t('waiterPage.clockInFailed') : t('waiterPage.clockOutFailed'),
      'error',
      3000,
    );
  } finally {
    clockBusy.value = false;
  }
};

// Grouping key for a table order: the table slug when the payload carries one
// (tableStatusMap is keyed by slug), falling back to the normalised label for
// payloads without a slug. Two sections with a table "T1" must not merge into
// one group (B-33) — their slugs differ even when their labels match.
const tableGroupKey = (order) => (order.table_slug || '').trim() || order.table_label.trim().toLowerCase();

// Groups active table orders by table slug (label fallback). Returns:
//   { tableGroups: [{ tableKey, tableLabel, tableId, tableStatus, orders, totalOutstanding }], nonTableOrders }
const tableGrouping = computed(() => {
  // Only group when activeTab is 'all' or one of the active status tabs and not 'recent'/'shift'.
  const src = visibleOrders.value;
  const tableMap = new Map(); // tableKey -> { tableLabel, orders }
  const nonTableOrders = [];

  for (const order of src) {
    const isActiveTable =
      order.fulfillment_type === 'table' &&
      order.table_label &&
      ACTIVE_TABLE_STATUSES.has(order.status);

    if (isActiveTable) {
      const key = tableGroupKey(order);
      if (!tableMap.has(key)) {
        tableMap.set(key, { tableKey: key, tableLabel: order.table_label, orders: [] });
      }
      tableMap.get(key).orders.push(order);
    } else {
      nonTableOrders.push(order);
    }
  }

  const tableGroups = [...tableMap.values()].map((g) => {
    const tInfo = tableStatusMap.value.get(g.tableKey) || {};
    const dbStatus = tInfo.status || 'open';
    // When DB says open but there are active orders, derive "occupied" for display.
    const effectiveStatus = (dbStatus === 'open' && g.orders.length > 0) ? 'occupied' : dbStatus;
    return {
      ...g,
      tableId: tInfo.id || null,
      tableStatus: effectiveStatus,
      tableCapacity: tInfo.capacity || 4,
      totalOutstanding: g.orders.reduce((sum, o) => sum + settleOutstanding(o), 0),
    };
  });

  return { tableGroups, nonTableOrders };
});

const showGrouped = computed(() =>
  activeTab.value !== 'recent' && activeTab.value !== 'shift' && tableGrouping.value.tableGroups.length > 0
);

// ── Table state badge helpers ──────────────────────────────────────────────────
const tableStatusBadgeClass = (s) => {
  if (s === 'occupied') return 'text-amber-300 border-amber-500/30 bg-amber-500/10';
  if (s === 'dirty')    return 'text-rose-300  border-rose-500/30  bg-rose-500/10';
  if (s === 'reserved') return 'text-violet-300 border-violet-500/30 bg-violet-500/10';
  return 'text-emerald-300 border-emerald-500/30 bg-emerald-500/10'; // open
};

// ── Mark-table-status action ──────────────────────────────────────────────────
const markingTableId = ref(null);

const markTableStatus = async (group, newStatus) => {
  // heavy52-a: serialize across tables on the single markingTableId.
  if (!group.tableId || markingTableId.value) return;
  markingTableId.value = group.tableId;
  try {
    await api.patch(`/staff/tables/${group.tableId}/status/`, { status: newStatus });
    // Update local map immediately
    const cur = tableStatusMap.value.get(group.tableKey) || { id: group.tableId, capacity: group.tableCapacity };
    const updated = new Map(tableStatusMap.value);
    updated.set(group.tableKey, { ...cur, status: newStatus });
    tableStatusMap.value = updated;
  } catch (e) {
    void e;
    toast.show(t('waiterPage.markStatusFailed'), 'error', 3000);
  } finally {
    if (markingTableId.value === group.tableId) markingTableId.value = null;
  }
};

// ── Auto-dirty on settle-and-close (Wave 4 — table-turn parity) ────────────────
// Sensible default: when a dine-in order settles & closes and no other active
// order remains for its table, auto-mark the table 'dirty' so the floor turn is
// tracked with zero extra taps. The waiter overrides via the existing
// mark-clean (→ open) button. No-op (today's behavior) unless the table is
// tracked in the table-state feature (has a tableId) — see store guard.
// B-34: persisted like waiterSoundOn (localStorage, per-host) so the waiter's
// choice survives reloads; default ON preserves the previous behaviour.
const AUTO_DIRTY_KEY = typeof window === 'undefined' ? 'waiter:auto-dirty' : `waiter:auto-dirty:${window.location.hostname}`;
const autoDirtyOnSettle = ref((() => { try { return localStorage.getItem(AUTO_DIRTY_KEY) !== 'off'; } catch { return true; } })());
watch(autoDirtyOnSettle, (v) => { try { localStorage.setItem(AUTO_DIRTY_KEY, v ? 'on' : 'off'); } catch { /* ignore */ } });

const maybeAutoDirtyTable = async (order) => {
  if (!autoDirtyOnSettle.value) return;
  if (order?.fulfillment_type !== 'table' || !order?.table_label) return;
  const key = tableGroupKey(order);
  const tInfo = tableStatusMap.value.get(key);
  const tableId = tInfo?.id || null;
  if (!tableId) return; // table-state feature not in use for this table → no change
  const dirtied = await waiter.autoDirtyTableIfEmpty(order, {
    tableId,
    enabled: autoDirtyOnSettle.value,
    tableSlug: order.table_slug || null,
  });
  if (dirtied) {
    // Reflect the new state locally so the floor badge flips to 'dirty' at once.
    const updated = new Map(tableStatusMap.value);
    updated.set(key, { ...tInfo, status: 'dirty' });
    tableStatusMap.value = updated;
  }
};

// ── Transfer-items modal ──────────────────────────────────────────────────────
const transferModal = ref(false);
const transferSrcOrder = ref(null);
const transferSelectedIds = ref(new Set());
const transferDestId = ref('');
const transferBusy = ref(false);
const transferError = ref('');

const openTransfer = (order) => {
  if (transferBusy.value) return;
  transferSrcOrder.value = order;
  transferSelectedIds.value = new Set();
  transferDestId.value = '';
  transferError.value = '';
  transferModal.value = true;
};

// Heavy31-A: close-while-busy guard on EVERY path (Escape/backdrop/X/
// cancel all land here; settle sheet is the precedent). Closing during
// the POST nulled the source, hid the error in a closed sheet, and a
// reopened sheet inherited busy/error then got closed by the first
// POST. Submit success forces its own close.
const closeTransfer = (force = false) => { if (transferBusy.value && !force) return; transferModal.value = false; transferSrcOrder.value = null; };

const toggleTransferItem = (itemId) => {
  const s = new Set(transferSelectedIds.value);
  if (s.has(itemId)) s.delete(itemId); else s.add(itemId);
  transferSelectedIds.value = s;
};

// All active table orders except the source — candidates for item transfer destination.
// Paid orders are excluded: transferring items onto an already-paid order would
// understate what the customer owes (backend rejects this with 400/dest_already_paid).
const transferDestOptions = computed(() => {
  const srcId = transferSrcOrder.value?.id;
  const allGroups = tableGrouping.value.tableGroups;
  const opts = [];
  for (const g of allGroups) {
    for (const o of g.orders) {
      if (o.id !== srcId && o.payment_status !== 'paid') opts.push({ id: o.id, label: `#${o.order_number} · ${o.table_label}` });
    }
  }
  return opts;
});

const submitTransfer = async () => {
  if (transferBusy.value) return;
  if (!transferSelectedIds.value.size) { transferError.value = t('waiterPage.transferNoItems'); return; }
  if (!transferDestId.value) { transferError.value = t('waiterPage.transferNoDest'); return; }
  transferBusy.value = true;
  transferError.value = '';
  try {
    await api.post(`/staff/orders/${transferSrcOrder.value.id}/transfer-items/`, {
      item_ids: [...transferSelectedIds.value],
      dest_order_id: Number(transferDestId.value),
    });
    closeTransfer(true);
    toast.show(t('waiterPage.transferSuccess'), 'success', 2500);
    waiter.fetchOrders({ silent: true });
  } catch (e) {
    const code = e?.response?.data?.code;
    if (code === 'dest_already_paid') {
      toast.show(t('waiterPage.transferDestAlreadyPaid'), 'error');
    }
    transferError.value = t('waiterPage.transferFailed');
  } finally {
    transferBusy.value = false;
  }
};

// ── Merge-orders modal ────────────────────────────────────────────────────────
const mergeModal = ref(false);
const mergeDestOrder = ref(null);
const mergeSrcId = ref('');
const mergeBusy = ref(false);
const mergeError = ref('');

const openMerge = (order) => {
  if (mergeBusy.value) return;
  mergeDestOrder.value = order;
  mergeSrcId.value = '';
  mergeError.value = '';
  mergeModal.value = true;
};

// Heavy31-A: same close-while-busy guard as transfer (all paths).
const closeMerge = (force = false) => { if (mergeBusy.value && !force) return; mergeModal.value = false; mergeDestOrder.value = null; };

// All active table orders except the destination — candidates to merge IN.
// Paid or partially-paid sources are ineligible: the backend rejects a paid
// merge with 409 already_paid and any collected source payment with 409
// source_has_payment (menu/views.py StaffMergeOrdersView) — the same exclusion
// the transfer flow applies to paid destinations (B-32).
const mergeSrcOptions = computed(() => {
  const dstId = mergeDestOrder.value?.id;
  const allGroups = tableGrouping.value.tableGroups;
  const opts = [];
  for (const g of allGroups) {
    for (const o of g.orders) {
      if (o.id !== dstId && o.payment_status !== 'paid' && !Number(o.amount_paid) && !Number(o.wallet_amount_paid)) opts.push({ id: o.id, label: `#${o.order_number} · ${o.table_label}` });
    }
  }
  return opts;
});

const submitMerge = async () => {
  if (mergeBusy.value) return;
  if (!mergeSrcId.value) { mergeError.value = t('waiterPage.transferNoDest'); return; }
  if (Number(mergeSrcId.value) === mergeDestOrder.value?.id) { mergeError.value = t('waiterPage.mergeSameOrder'); return; }
  mergeBusy.value = true;
  mergeError.value = '';
  try {
    await api.post(`/staff/orders/${mergeDestOrder.value.id}/merge/`, {
      src_order_id: Number(mergeSrcId.value),
    });
    closeMerge(true);
    toast.show(t('waiterPage.mergeSuccess'), 'success', 2500);
    waiter.fetchOrders({ silent: true });
  } catch (e) {
    // B-32: map the backend's merge rejections like the transfer flow maps
    // dest_already_paid, instead of the generic mergeFailed for every failure.
    const code = e?.response?.data?.code;
    const key =
      code === 'already_paid' ? 'waiterPage.mergeSrcAlreadyPaid'
      : code === 'source_has_payment' ? 'waiterPage.mergeSrcHasPayment'
      : code === 'bad_status' ? 'waiterPage.mergeBadStatus'
      : code === 'not_table' ? 'waiterPage.mergeNotTable'
      : code === 'same_order' ? 'waiterPage.mergeSameOrder'
      : 'waiterPage.mergeFailed';
    mergeError.value = t(key);
    if (key !== 'waiterPage.mergeFailed') toast.show(t(key), 'error');
  } finally {
    mergeBusy.value = false;
  }
};

const showCharge = ref(false);
const chargeContext = ref({ amount: '', orderNumber: '' });
const settleChooser = ref(null);        // order awaiting a cash/wallet choice
const settleBusy = ref(false);          // payment POST in flight: sheet stays open, controls disabled
const settleIntentKey = ref(null);      // idempotency key minted when the chooser opens
const pendingWalletSettle = ref(null);  // order being settled via the wallet charge sheet

// ── Split-by-seat state ────────────────────────────────────────────────────────
// splitBySeatMode: when true the settle chooser shows per-seat groupings instead
// of the standard amount input. Switches back to false on close or full settle.
const splitBySeatMode = ref(false);
const splitSectionOpen = ref(false); // collapsed "Split amount" accordion in the settle sheet
const seatGroups = ref([]);      // [{seat, items, subtotal, payable}] from GET seat-split
const seatGroupsLoading = ref(false);
const seatGroupsError = ref('');

const loadSeatGroups = async (order) => {
  if (!order) return;
  seatGroupsLoading.value = true;
  seatGroupsError.value = '';
  try {
    const { data } = await api.get(`/staff/orders/${order.id}/seat-split/`);
    seatGroups.value = data.seats || [];
  } catch {
    seatGroupsError.value = t('waiterPage.splitHint'); // fallback to hint text
    seatGroups.value = [];
  } finally {
    seatGroupsLoading.value = false;
  }
};

// Human-readable label for a seat group in the settle chooser
const seatGroupLabel = (seat) => {
  if (!settleChooser.value) return '';
  const currency = settleChooser.value.currency;
  const amount = fmtOrderPrice(seat.payable ?? seat.subtotal, currency);
  return seat.seat === 0
    ? t('waiterPage.seatUnassignedSubtotal', { amount })
    : t('waiterPage.seatSubtotal', { n: seat.seat, amount });
};

// R9-09: "fully paid" is decoupled from "completed" (R8-11 redefined
// `completed` as status == COMPLETED). A READY tab can be fully paid while
// guests are still eating — the settle feedback must say so, but the order
// stays on the board, no rating prompt opens, and no table is dirtied:
// those stay keyed on `data.completed`.
const isFullyPaid = (data) =>
  data?.payment_status === "paid" || Number(data?.outstanding) === 0;

// Shared settle feedback for the four postPayment paths (seat/full,
// cash/wallet): completed → close out (dirty + rating or settledFull toast);
// fully paid but not completed → settledFull toast only; otherwise →
// partialPaid with the remaining balance.
const showSettleFeedback = async (data, order) => {
  if (data.completed) {
    await maybeAutoDirtyTable(order);
    const eligibleToRate = order.customer_id && order.handled_by_me && !order.my_customer_rating;
    if (eligibleToRate) { openCustomerRating(order); } else { toast.show(t('waiterPage.settledFull'), 'success'); }
  } else if (isFullyPaid(data)) {
    toast.show(t('waiterPage.settledFull'), 'success');
  } else {
    toast.show(t('waiterPage.partialPaid', { left: fmtOrderPrice(data.outstanding, order.currency) }), 'success');
  }
};

// Pay cash for a specific seat's payable (uses the existing split-bill path).
const payCashForSeat = async (order, seat) => {
  if (settleBusy.value) return;
  // Same clock-in guard as payCash/payWallet: a not-clocked-in waiter must not
  // take payments (owner decision #11). This is an independent payment path, so
  // it needs the guard too. Stop before the confirm() dialog.
  // B-08: re-fetch shift state before refusing (see ensureShiftForAction).
  if (!(await ensureShiftForAction())) return;
  const amount = parseFloat(seat.payable ?? seat.subtotal);
  if (!amount || amount <= 0) return;
  const ok = await confirm({
    title: t('waiterPage.splitCashConfirmTitle'),
    body: t('waiterPage.splitCashConfirmBody', { amount: fmtOrderPrice(amount, order.currency) }),
    confirmLabel: t('waiterPage.payCash'),
    danger: false,
  });
  if (!ok) return;
  const intentKey = settleIntentKey.value;
  settleBusy.value = true;
  let result;
  try {
    result = await waiter.postPayment(order.id, 'cash', amount, intentKey);
  } finally {
    settleBusy.value = false;
  }
  const { data, errorCode, errorData } = result;
  if (!data) {
    // Sheet stays open with the typed state intact so the waiter can retry.
    if (errorCode === 'overpay_cash') { toast.show(t('waiterPage.overpayCash', { amount: fmtOrderPrice(errorData?.overpay_cash, order.currency) }), 'error'); return; }
    if (errorCode === 'overpay') { toast.show(t('waiterPage.overpay'), 'error'); return; }
    toast.show(t('waiterPage.markPaidFailed'), 'error');
    return;
  }
  settleChooser.value = null;
  splitBySeatMode.value = false;
  settleIntentKey.value = null;
  settleIntentOrderId.value = null;
  await showSettleFeedback(data, order);
};

// Pay via wallet for a specific seat's payable — mirrors payCashForSeat.
// Fixes split-by-seat under the wallet-only model where cash is not accepted.
const payWalletForSeat = async (order, seat) => {
  if (settleBusy.value) return;
  // Same clock-in guard as payCash/payWallet: a not-clocked-in waiter must not
  // take payments (owner decision #11). This is an independent payment path, so
  // it needs the guard too. Stop before the confirm() dialog.
  // B-08: re-fetch shift state before refusing (see ensureShiftForAction).
  if (!(await ensureShiftForAction())) return;
  const amount = parseFloat(seat.payable ?? seat.subtotal);
  if (!amount || amount <= 0) return;
  const ok = await confirm({
    title: t('waiterPage.splitWalletConfirmTitle'),
    body: t('waiterPage.splitWalletConfirmBody', { amount: fmtOrderPrice(amount, order.currency) }),
    confirmLabel: t('waiterPage.payWalletForSeat'),
    danger: false,
  });
  if (!ok) return;
  const intentKey = settleIntentKey.value;
  settleBusy.value = true;
  let result;
  try {
    result = await waiter.postPayment(order.id, 'wallet', amount, intentKey);
  } finally {
    settleBusy.value = false;
  }
  const { data, errorCode, errorData } = result;
  if (!data) {
    if (errorCode === 'overpay_cash') { toast.show(t('waiterPage.overpayCash', { amount: fmtOrderPrice(errorData?.overpay_cash, order.currency) }), 'error'); return; }
    if (errorCode === 'overpay') { toast.show(t('waiterPage.overpay'), 'error'); return; }
    if (errorCode === 'insufficient_wallet') { toast.show(t('waiterPage.insufficientWallet'), 'error'); return; }
    toast.show(t('waiterPage.markPaidFailed'), 'error');
    return;
  }
  settleChooser.value = null;
  splitBySeatMode.value = false;
  settleIntentKey.value = null;
  settleIntentOrderId.value = null;
  await showSettleFeedback(data, order);
};

// Outstanding balance for an order — the single source of truth for both the
// bill view (billOutstanding) and the settle flow (settleOutstanding), so the
// two can no longer disagree on partial payments (B-48).
//
// Backend-verified semantics (menu/views.py _staff_order_payload, ~4975-5035):
// `amount_paid` is the OrderPayment ledger total ONLY — it misses legacy
// one-shot wallet settles (which bump wallet_amount_paid with no ledger row),
// while split-bill wallet payments write BOTH a WALLET ledger row AND
// wallet_amount_paid (adding amount_paid + wallet_amount_paid would
// double-count those). The server `outstanding` field already reconciles both
// signals (and is 0 once paid), so it wins whenever present. Fallback, for
// list payloads that carry neither `outstanding` nor `payments`: total −
// ledger − wallet-not-already-in-the-ledger; with no payments array that
// reduces to total − the larger of the two signals, so what is owed is never
// understated by double-crediting a wallet payment.
const orderOutstanding = (order) => {
  if (!order) return 0;
  // Next21 B fresh: drifted outstanding ("NaN"/"Infinity") made
  // Math.max(0, NaN) = NaN -- settle sheet showed NaN and the
  // bill wallet button hid. Only finite money counts.
  const finite = (v) => {
    const n = Number(v);
    return Number.isFinite(n) ? n : 0;
  };
  if (order.outstanding !== undefined && order.outstanding !== null
      && Number.isFinite(Number(order.outstanding)))
    return Math.max(0, +Number(order.outstanding).toFixed(2));
  const total = finite(order.total);
  const ledger = finite(order.amount_paid);
  const wallet = finite(order.wallet_amount_paid);
  if (Array.isArray(order.payments)) {
    const walletInLedger = order.payments.reduce(
      (sum, p) => sum + (p.method === 'wallet' ? finite(p.amount) : 0), 0);
    return Math.max(0, +(total - ledger - Math.max(0, wallet - walletInLedger)).toFixed(2));
  }
  return Math.max(0, +(total - Math.max(ledger, wallet)).toFixed(2));
};

// Settle path reads the same helper as the bill view (B-48).
const settleOutstanding = (order) => orderOutstanding(order);
// Tracks the amount the user typed in the settle-chooser input (empty string = full amount).
const splitAmount = ref('');

const cashReceived = ref('');
// Clear cash input whenever settle sheet opens/closes
watch(settleChooser, () => { cashReceived.value = ''; });
const cashChange = computed(() => {
  if (!settleChooser.value || !cashReceived.value) return null;
  const due = settleOutstanding(settleChooser.value);
  const received = parseFloat(cashReceived.value);
  if (!Number.isFinite(received) || received <= 0) return null;
  return (received - due).toFixed(2);
});

// Outstanding amount on the open bill — same helper as the settle flow (B-48).
// The old formula (total − (amount_paid OR wallet_amount_paid)) overstated what
// was owed whenever a cash partial and a legacy wallet settle coexisted.
const billOutstanding = computed(() => {
  if (!billOrder.value) return 0;
  if (billOrder.value.payment_status === 'paid') return 0;
  return orderOutstanding(billOrder.value);
});

const openCharge = (ctx = { amount: '', orderNumber: '' }) => {
  chargeContext.value = ctx;
  showCharge.value = true;
};

const chargeFromBill = () => {
  if (!billOrder.value) return;
  openCharge({ amount: billOutstanding.value.toFixed(2), orderNumber: billOrder.value.order_number });
  billOrder.value = null;
};

const onWalletCharged = async () => {
  const num = chargeContext.value.orderNumber;
  showCharge.value = false;
  await waiter.fetchOrders({ silent: true }); // refresh silently so the board doesn't flash skeletons mid-settle
  // If this charge came from the Settle chooser, close the order out (completes a
  // ready dine-in order) and prompt the rating — same as the cash path.
  const settling = pendingWalletSettle.value;
  pendingWalletSettle.value = null;
  if (settling) {
    await _finishSettle(settling);
    return;
  }
  // Otherwise (charged from the bill), reopen the bill so the waiter sees confirmation.
  if (num) {
    const updated = waiter.orders.find((o) => o.order_number === num);
    if (updated) billOrder.value = updated;
  }
};
const onOrderPlaced = () => {
  waiter.fetchOrders({ silent: true });
  toast.show(t('waiterPage.orderSentToKitchen'), 'success');
};

// ── Bill / receipt ─────────────────────────────────────────────────────────────
const billOrder = ref(null);
const billDialogRef = ref(null);
const openBill = (order) => { billOrder.value = order; };


// Heavy29-A: shared stack-aware traps for bill/rating/settle; Escape
// closes only the topmost sheet (settle stays while a payment POST
// is in flight, as the old backdrop handler required).
useFocusTrap(billDialogRef, billOrder, { onEscape: () => { billOrder.value = null; } });

// ── Customer rating dialog focus trap ──────────────────────────────────────────
// Held as the full order object (not just an id) so it survives the order being
// removed from the active list after a "settle & close". Declared here, above its
// watcher below, to avoid a temporal-dead-zone crash during setup().
const ratingOrder = ref(null);
const ratingDialogRef = ref(null);

useFocusTrap(ratingDialogRef, ratingOrder, { onEscape: () => requestCloseCustomerRating() });

// ── Settle chooser dialog focus trap ───────────────────────────────────────────
const settleDialogRef = ref(null);


// Track which order the current intent key belongs to, so switching orders gets a fresh key.
const settleIntentOrderId = ref(null);

watch(settleChooser, async (val) => {
  if (val) {
    // Pre-fill with the full outstanding amount; the user can edit it down.
    splitAmount.value = settleOutstanding(val).toFixed(2);
    // Reset seat-split mode and groups when a (new) order opens the chooser.
    splitBySeatMode.value = false;
    splitSectionOpen.value = false;
    seatGroups.value = [];
    seatGroupsError.value = '';
    // Mint a fresh idempotency key when the chooser opens for a NEW order.
    // Reuse the existing key when reopening for the SAME order after a failed/
    // timed-out attempt — so the backend can deduplicate and never double-record.
    if (!settleIntentKey.value || settleIntentOrderId.value !== val.id) {
      settleIntentKey.value = (crypto.randomUUID && crypto.randomUUID())
        || `settle-${val.id}-${Date.now()}`;
      settleIntentOrderId.value = val.id;
    }
  } else {
    splitBySeatMode.value = false;
    splitSectionOpen.value = false;
    seatGroups.value = [];
  }
});
useFocusTrap(settleDialogRef, settleChooser, {
  onEscape: () => { if (!settleBusy.value) settleChooser.value = null; },
});

// Heavy30-A: transfer/merge/overflow/void/comp sheets were backdrop-
// Escape only (no Tab trap, no focus return, Escape dead with focus
// outside). Same stack-aware trap; close semantics unchanged.
const transferDialogRef = ref(null);
const mergeDialogRef = ref(null);
const overflowDialogRef = ref(null);
const voidDialogRef = ref(null);
const compDialogRef = ref(null);
useFocusTrap(transferDialogRef, transferModal, { onEscape: () => closeTransfer() });
useFocusTrap(mergeDialogRef, mergeModal, { onEscape: () => closeMerge() });
useFocusTrap(overflowDialogRef, overflowOrder, { onEscape: () => { overflowOrder.value = null; } });
useFocusTrap(voidDialogRef, voidSheet, { onEscape: () => { voidSheet.value = null; } });
useFocusTrap(compDialogRef, compSheet, { onEscape: () => { compSheet.value = null; } });

const printBill = () => { window.print(); };
const billDateTime = (iso) => {
  try {
    return new Intl.DateTimeFormat(currentLocale.value, {
      year: 'numeric', month: 'short', day: 'numeric',
      hour: '2-digit', minute: '2-digit',
    }).format(new Date(iso));
  } catch {
    return iso;
  }
};

// ── Shift summary ──────────────────────────────────────────────────────────────
// Default shift start: 8 hours ago, formatted for datetime-local input
const _defaultSince = () => {
  const d = new Date(Date.now() - 8 * 60 * 60 * 1000);
  // Format as YYYY-MM-DDTHH:MM (local time, no seconds/tz for input compatibility)
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
const shiftSinceInput = ref(_defaultSince());

// Revenue is gated by the 'view revenue' permission (backend sends show_revenue).
const showShiftRevenue = computed(() => waiter.shiftSummary?.show_revenue !== false);

const shiftRevenue = computed(() => {
  const s = waiter.shiftSummary;
  if (!s) return "—";
  const num = parseFloat(s.total_revenue || "0");
  if (!s.currency) return num.toFixed(2);
  try {
    return new Intl.NumberFormat(currentLocale.value, {
      style: "currency",
      currency: s.currency,
      maximumFractionDigits: 2,
    }).format(num);
  } catch {
    return `${num.toFixed(2)} ${s.currency}`;
  }
});

const formatScheduledFor = (iso) => {
  if (!iso) return "";
  try {
    return formatDateTime(iso, { weekday: "short", dateStyle: undefined, timeStyle: undefined, day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  } catch {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? "" : d.toLocaleString();
  }
};

const fmtOrderPrice = (amount, currency) => {
  if (!currency) return Number(amount || 0).toFixed(2);
  try {
    return new Intl.NumberFormat(currentLocale.value, {
      style: 'currency',
      currency,
      maximumFractionDigits: 2,
    }).format(amount || 0);
  } catch {
    return `${Number(amount || 0).toFixed(2)} ${currency}`;
  }
};

const openShiftSummary = () => {
  activeTab.value = "shift";
  if (!waiter.shiftSummary) loadShiftSummary();
};

const loadShiftSummary = () => {
  // Convert local datetime-local value to ISO string
  const raw = shiftSinceInput.value;
  let sinceIso = null;
  if (raw) {
    try {
      sinceIso = new Date(raw).toISOString();
    } catch {
      sinceIso = null;
    }
  }
  waiter.fetchShiftSummary(sinceIso);
};

// ── Password change ────────────────────────────────────────────────────────────
// B-09: confirm mirrors WaiterJoin's forced-change form (current/next/confirm).
const pwForm = ref({ current: "", next: "", confirm: "", loading: false, error: "" });

const submitPasswordChange = async () => {
  pwForm.value.error = "";
  if (!pwForm.value.current || !pwForm.value.next || !pwForm.value.confirm) return;
  // B-09: mirror WaiterJoin's forced-change form — a typo in the new
  // password must not lock the waiter out.
  if (pwForm.value.next !== pwForm.value.confirm) {
    pwForm.value.error = t("staffPassword.confirmMismatch");
    return;
  }
  pwForm.value.loading = true;
  try {
    await api.post("/staff/change-password/", {
      current_password: pwForm.value.current,
      new_password: pwForm.value.next,
    });
    pwForm.value.current = "";
    pwForm.value.next = "";
    pwForm.value.confirm = "";
    toast.show(t("staffPassword.successMsg"), "success");
  } catch (err) {
    const data = err?.response?.data;
    const msg = (typeof data?.detail === "string" && data.detail)
      || (Array.isArray(data?.detail) && data.detail[0])
      || t("staffPassword.errorGeneric");
    pwForm.value.error = msg;
  } finally {
    pwForm.value.loading = false;
  }
};

// ── Tabs ───────────────────────────────────────────────────────────────────────
// `activeTab` is declared earlier (with the floor-view reset watch that reads it
// eagerly at setup); declaring it here would put it in the temporal dead zone.
const searchQuery = ref("");

const needsActionOrders = computed(() =>
  waiter.orders.filter((o) => o.status === "pending" || o.status === "ready")
);

const tabs = computed(() => [
  { key: "needs_action", label: t("waiterPage.tabNeedsAction"), count: needsActionOrders.value.length },
  { key: "all", label: t("waiterPage.tabAll"), count: waiter.orders.length },
  { key: "pending", label: t("waiterPage.tabPending"), count: waiter.byStatus.pending.length },
  { key: "confirmed", label: t("waiterPage.tabConfirmed"), count: waiter.byStatus.confirmed.length },
  { key: "preparing", label: t("waiterPage.tabPreparing"), count: waiter.byStatus.preparing.length },
  { key: "ready", label: t("waiterPage.tabReady"), count: waiter.byStatus.ready.length },
  { key: "unpaid", label: t("waiterPage.tabUnpaid"), count: waiter.unpaidOrders.length, accent: "amber" },
]);

const visibleOrders = computed(() => {
  let orders;
  if (activeTab.value === "recent") orders = waiter.recentOrders;
  else if (activeTab.value === "needs_action") orders = needsActionOrders.value;
  else if (activeTab.value === "all") orders = waiter.orders;
  else if (activeTab.value === "unpaid") orders = waiter.unpaidOrders;
  else orders = waiter.byStatus[activeTab.value] ?? [];

  const q = searchQuery.value.trim().toLowerCase();
  if (!q) return orders;
  return orders.filter((o) => {
    const haystack = [o.order_number, o.customer_name, o.table_label, o.section_name, o.customer_note, o.owner_note]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });
});

// Load history on demand when the waiter opens the Recent tab.
watch(activeTab, (tab) => {
  if (tab === "recent") waiter.fetchRecent();
});

// Arrow-key navigation within the tablist (ARIA APG tab pattern).
// Only moves focus — activation stays on click/Enter to match existing behavior.
// New-order button (in WaiterStatusTabBar) — guard on an open shift before opening.
// B-08: async so the guard can re-fetch shift state before refusing.
const onNewOrderClick = async () => {
  if (await ensureShiftForAction()) showNewOrder.value = true;
};

// ── Polling ────────────────────────────────────────────────────────────────────
let pollTimer = null;
let prevPendingIds = new Set();

// B-35: ONE shared AudioContext for every alert — constructing a new one per
// alert leaked contexts and hit the browser's per-page limit on long shifts.
let _alertAudioCtx = null;

const playAlert = () => {
  if (!waiterSoundOn.value) return; // respect the 🔕 mute toggle (was unguarded → mute did nothing)
  try {
    if (!_alertAudioCtx) _alertAudioCtx = new (window.AudioContext || window.webkitAudioContext)();
    const ctx = _alertAudioCtx;
    if (ctx.state === "suspended") {
      // A context created outside a user gesture starts suspended; resume it
      // so later alerts are heard (a rejected resume stays silent, as before).
      try { const r = ctx.resume(); if (r && typeof r.catch === "function") r.catch(() => {}); } catch { /* ignore */ }
    }
    [0, 0.18].forEach((delay) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.frequency.value = 880;
      gain.gain.setValueAtTime(0.3, ctx.currentTime + delay);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + delay + 0.25);
      osc.start(ctx.currentTime + delay);
      osc.stop(ctx.currentTime + delay + 0.25);
    });
  } catch {
    // AudioContext unavailable — silent fail
  }
  try { navigator.vibrate?.([200, 100, 200]); } catch { /* unsupported */ }
};

const checkNewOrders = (orders) => {
  const currentPendingIds = new Set(orders.filter((o) => o.status === "pending").map((o) => o.id));
  const isNew = [...currentPendingIds].some((id) => !prevPendingIds.has(id));
  if (isNew && prevPendingIds.size > 0) playAlert();
  prevPendingIds = currentPendingIds;
};

const doPoll = async () => {
  const results = await waiter.fetchOrders({ silent: true });
  if (Array.isArray(results)) checkNewOrders(results);
};

const onVisible = () => {
  if (document.visibilityState === "visible") doPoll();
};

onMounted(async () => {
  // Register toast callbacks so the store surfaces permanent flush errors.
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
    // R10-07: a queued op hit a clock-in 409 -- the op is KEPT for retry
    // after clock-in, so this is a "clock in first" warning, NOT a conflict
    // toast (the order was never advanced by anyone).
    onClockInRequired: () => {
      toast.show(t('waiterPage.mustClockInFirst'), 'warning', 4000);
    },
  });

  // Prefetch menu categories so WaiterNewOrder opens instantly on first use.
  menu.fetchCategories();
  const [initial] = await Promise.all([waiter.fetchOrders(), loadTableStatuses(), loadMyShift()]);
  if (Array.isArray(initial)) prevPendingIds = new Set(initial.filter((o) => o.status === "pending").map((o) => o.id));
  document.addEventListener("visibilitychange", onVisible);
  pollTimer = setInterval(() => {
    // Do NOT skip when hidden — browser throttles hidden timers which is
    // acceptable; an explicit skip would mean ZERO updates and no beep.
    doPoll();
  }, 15000);
});

onUnmounted(() => {
  clearInterval(pollTimer);
  document.removeEventListener("visibilitychange", onVisible);
});

const reload = () => waiter.fetchOrders();

// ── Actions ────────────────────────────────────────────────────────────────────
const advance = async (orderId) => {
  const order = waiter.orders.find((o) => o.id === orderId);
  if (order?.confirmation_state === 'awaiting_call') {
    toast.show(t('ownerOrders.awaitingCallTitle'), 'warning');
    return;
  }
  const ok = await waiter.advanceStatus(orderId);
  if (!ok) {
    // R10-07: advanceStatus does not enqueue a 409 not_clocked_in -- the
    // waiter is off-shift, so say so instead of a generic "update failed".
    if (waiter.lastAdvanceError?.code === 'not_clocked_in') {
      toast.show(t('waiterPage.mustClockInFirst'), 'warning');
    } else {
      toast.show(t('waiterPage.updateFailed'), 'error');
    }
  }
};

// Customer trust rating — only the server who handled the order may submit it.
// (ratingOrder is declared above, next to its focus-trap watcher.)
const custRatingScore = ref(0);
const custRatingNote = ref("");
const submittingCustRating = ref(false);

// Heavy37 A: backdrop/Escape/cancel while the rating POST is in
// flight closed the modal; failure then landed with no retry surface.
const requestCloseCustomerRating = () => { if (!submittingCustRating.value) ratingOrder.value = null; };
const openCustomerRating = (order) => {
  if (submittingCustRating.value) return;
  ratingOrder.value = order;
  custRatingScore.value = order.my_customer_rating?.score ?? 0;
  custRatingNote.value = order.my_customer_rating?.note ?? "";
};

const submitCustomerRating = async () => {
  const order = ratingOrder.value;
  if (!order || !custRatingScore.value || submittingCustRating.value) return;
  submittingCustRating.value = true;
  try {
    await waiter.rateCustomer(order.id, custRatingScore.value, custRatingNote.value);
    ratingOrder.value = null;
    toast.show(t("waiterPage.ratingSubmitted"), "success");
  } catch {
    // Leave the dialog open so the waiter can retry.
    toast.show(t("waiterPage.ratingFailed"), "error");
  } finally {
    submittingCustRating.value = false;
  }
};

// Settle / mark paid — records cash/card collected; closes a ready dine-in order.
// Mark the order paid and close it out. The moment a dine-in order closes is
// exactly when service ends, so prompt the server to rate the customer right then.
const _finishSettle = async (order) => {
  const eligibleToRate = order.customer_id && order.handled_by_me && !order.my_customer_rating;
  // Pass the settle-intent key so the backend can deduplicate a lost-response retry
  const res = await waiter.markPaid(order.id, settleIntentKey.value);
  if (!res) {
    if (waiter.lastMarkPaidError?.code === 'payment_short') {
      toast.show(t('waiterPage.paymentShort', {
        collected: fmtOrderPrice(waiter.lastMarkPaidError.collected, order.currency),
        total: fmtOrderPrice(waiter.lastMarkPaidError.total, order.currency),
      }), 'error');
    } else {
      toast.show(t("waiterPage.markPaidFailed"), "error");
    }
    return;
  }
  // The full-wallet charge-sheet path settles via markPaid (not postPayment),
  // so the settle-intent key must be cleared here too on success.
  settleIntentKey.value = null;
  settleIntentOrderId.value = null;
  if (res.completed && !res.table_dirtied) {
    // Settle & close → auto-mark the table dirty when no checks remain.
    // R7-21: the server already dirtied the table for this settle
    // (table_dirtied) — the FE hook would PATCH the same value twice.
    await maybeAutoDirtyTable(order);
  }
  if (res.completed && eligibleToRate) {
    openCustomerRating(order);
  } else if (res.completed) {
    toast.show(t("waiterPage.orderSettled"), "success");
  } else if (isFullyPaid(res)) {
    // R9-09: paid in full but not closed (e.g. the first mark-paid call on a
    // stale PREPARING store status) — say so. The order stays on the board
    // and no rating prompt opens until it actually completes.
    toast.show(t("waiterPage.settledFull"), "success");
  }
};

// Resolve the numeric amount to POST — null means "full outstanding" (omit from body).
const _resolvedSplitAmount = (order) => {
  const outstanding = settleOutstanding(order);
  const typed = parseFloat(splitAmount.value);
  if (isNaN(typed) || typed <= 0) return null;
  // If the user left the default (full amount), omit to let the backend decide.
  if (Math.abs(typed - outstanding) < 0.005) return null;
  return typed;
};

// Cash: POST to payments endpoint; partial stays open, full settles.
const payCash = async (order, mode) => {
  if (settleBusy.value) return;
  // Same clock-in guard as the new-order entry points (onNewOrderClick /
  // openNewOrderForTable): a not-clocked-in waiter must not take payments
  // either (owner decision). A clocked-in waiter is unaffected.
  // B-08: re-fetch shift state before refusing (see ensureShiftForAction).
  if (!(await ensureShiftForAction())) return;
  const intentKey = settleIntentKey.value;
  // Wave M M-21: mode 'full' (big Cash-full button) posts a FULL settle
  // (amount null) even if a stale splitAmount is still typed from an earlier
  // split attempt. No mode (split-section Cash) keeps the typed partial.
  // _resolvedSplitAmount (incl. its rounding) is untouched.
  const amount = mode === 'full' ? null : _resolvedSplitAmount(order);
  settleBusy.value = true;
  let result;
  try {
    result = await waiter.postPayment(order.id, 'cash', amount, intentKey);
  } finally {
    settleBusy.value = false;
  }
  const { data, errorCode, errorData } = result;
  if (!data) {
    if (errorCode === 'overpay_cash') { toast.show(t('waiterPage.overpayCash', { amount: fmtOrderPrice(errorData?.overpay_cash, order.currency) }), 'error'); return; }
    if (errorCode === 'overpay') { toast.show(t('waiterPage.overpay'), 'error'); return; }
    toast.show(t('waiterPage.markPaidFailed'), 'error');
    return;
  }
  settleChooser.value = null;
  // Clear the intent key on success so the next settle gets a fresh key.
  settleIntentKey.value = null;
  settleIntentOrderId.value = null;
  await showSettleFeedback(data, order);
};

// Card (TPE): recording only — same postPayment path with method 'card'
// (BE contract 5); the amount never enters the cash drawer / Z cash line.
const payCard = async (order, mode) => {
  if (settleBusy.value) return;
  if (!(await ensureShiftForAction())) return;
  const intentKey = settleIntentKey.value;
  const amount = mode === 'full' ? null : _resolvedSplitAmount(order);
  settleBusy.value = true;
  let result;
  try {
    result = await waiter.postPayment(order.id, 'card', amount, intentKey);
  } finally {
    settleBusy.value = false;
  }
  const { data, errorCode } = result;
  if (!data) {
    if (errorCode === 'overpay' || errorCode === 'overpay_cash') { toast.show(t('waiterPage.overpay'), 'error'); return; }
    toast.show(t('waiterPage.markPaidFailed'), 'error');
    return;
  }
  settleChooser.value = null;
  settleIntentKey.value = null;
  settleIntentOrderId.value = null;
  await showSettleFeedback(data, order);
};

const payCardForSeat = async (order, seat) => {
  if (settleBusy.value) return;
  if (!(await ensureShiftForAction())) return;
  const amount = parseFloat(seat.payable ?? seat.subtotal);
  if (!amount || amount <= 0) return;
  const intentKey = settleIntentKey.value;
  settleBusy.value = true;
  let result;
  try {
    result = await waiter.postPayment(order.id, 'card', amount, intentKey);
  } finally {
    settleBusy.value = false;
  }
  const { data, errorCode } = result;
  if (!data) {
    if (errorCode === 'overpay' || errorCode === 'overpay_cash') { toast.show(t('waiterPage.overpay'), 'error'); return; }
    toast.show(t('waiterPage.markPaidFailed'), 'error');
    return;
  }
  settleChooser.value = null;
  splitBySeatMode.value = false;
  settleIntentKey.value = null;
  settleIntentOrderId.value = null;
  await showSettleFeedback(data, order);
};

// Wallet: charge the customer's wallet via their pay-code, then close out.
const payWallet = async (order) => {
  if (settleBusy.value) return;
  // Same clock-in guard as the new-order entry points (onNewOrderClick /
  // openNewOrderForTable): a not-clocked-in waiter must not take payments
  // either (owner decision). A clocked-in waiter is unaffected.
  // B-08: re-fetch shift state before refusing (see ensureShiftForAction).
  if (!(await ensureShiftForAction())) return;
  const intentKey = settleIntentKey.value;
  const amount = _resolvedSplitAmount(order);
  // If a specific partial amount is requested, try to post directly.
  if (amount !== null) {
    settleBusy.value = true;
    let result;
    try {
      result = await waiter.postPayment(order.id, 'wallet', amount, intentKey);
    } finally {
      settleBusy.value = false;
    }
    const { data, errorCode, errorData } = result;
    if (!data) {
      if (errorCode === 'overpay_cash') { toast.show(t('waiterPage.overpayCash', { amount: fmtOrderPrice(errorData?.overpay_cash, order.currency) }), 'error'); return; }
      if (errorCode === 'overpay') { toast.show(t('waiterPage.overpay'), 'error'); return; }
      if (errorCode === 'insufficient_wallet') { toast.show(t('waiterPage.insufficientWallet'), 'error'); return; }
      toast.show(t('waiterPage.markPaidFailed'), 'error');
      return;
    }
    // Clear on success.
    settleChooser.value = null;
    settleIntentKey.value = null;
    settleIntentOrderId.value = null;
    await showSettleFeedback(data, order);
    return;
  }
  // Full amount: use the existing wallet charge-sheet flow (pay-code entry).
  // The intent key will be cleared when onWalletCharged → _finishSettle succeeds.
  // locked: true — this is a full-order settle, so the waiter must not be able
  // to change the amount away from the order's outstanding balance (owner decision).
  settleChooser.value = null;
  pendingWalletSettle.value = order;
  openCharge({ amount: settleOutstanding(order).toFixed(2), orderNumber: order.order_number, locked: true });
};

// ── Display helpers ────────────────────────────────────────────────────────────
const orderHeadline = (order) => {
  if (order.fulfillment_type === "table" && order.table_label) return order.table_label;
  if (order.fulfillment_type === "pickup") return t("waiterPage.pickup");
  if (order.fulfillment_type === "delivery") return t("waiterPage.delivery");
  return order.table_label || `#${order.order_number}`;
};

const timeAgo = (iso) => {
  const diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (diff < 60) return t("waiterPage.justNow");
  if (diff < 3600) return t("waiterPage.minutesAgo", { n: Math.floor(diff / 60) });
  return t("waiterPage.hoursAgo", { n: Math.floor(diff / 3600) });
};

// Returns the time-ago urgency class — amber > 10 min pending, red > 20 min
const timeUrgencyClass = (iso, status) => {
  if (!['pending', 'confirmed', 'preparing'].includes(status)) return 'text-slate-400';
  const mins = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins >= 20) return 'font-semibold text-red-400';
  if (mins >= 10) return 'font-semibold text-amber-400';
  return 'text-slate-400';
};

const actionLabel = (order) => {
  if (order.confirmation_state === 'awaiting_call') return t("ownerOrders.awaitingCallTitle");
  const isDelivery = order.fulfillment_type === "delivery";
  switch (order.status) {
    case "pending": return t("waiterPage.actionAccept");
    case "confirmed": return t("waiterPage.actionPreparing");
    case "preparing": return t("waiterPage.actionReady");
    case "ready": return isDelivery ? t("waiterPage.actionOutForDelivery") : t("waiterPage.actionDone");
    case "out_for_delivery": return t("waiterPage.actionDelivered");
    default: return "";
  }
};

// ── Styling ────────────────────────────────────────────────────────────────────
const statusCardClass = (s) => ({
  pending:   "border-amber-500/30 bg-amber-500/5",
  confirmed: "border-sky-500/30 bg-sky-500/5",
  preparing: "border-orange-500/30 bg-orange-500/5",
  ready:     "border-emerald-500/30 bg-emerald-500/5",
  out_for_delivery: "border-indigo-500/30 bg-indigo-500/5",
}[s] ?? "border-slate-700/40 bg-slate-800/30");

// statusChipClass now delegates to STATUS_META single source of truth (task 1).
const statusChipClass = (s) => _statusChipClass(s);

const statusBorderClass = (s) => ({
  pending:   "border-amber-500/20",
  confirmed: "border-sky-500/20",
  preparing: "border-orange-500/20",
  ready:     "border-emerald-500/20",
  out_for_delivery: "border-indigo-500/20",
}[s] ?? "border-slate-700/30");

const actionBtnClass = (s) => ({
  pending:   "bg-amber-500 hover:bg-amber-400 text-white",
  confirmed: "bg-sky-500 hover:bg-sky-400 text-white",
  preparing: "bg-orange-500 hover:bg-orange-400 text-white",
  ready:     "bg-emerald-500 hover:bg-emerald-400 text-white",
  out_for_delivery: "bg-indigo-500 hover:bg-indigo-400 text-white",
}[s] ?? "bg-slate-600 hover:bg-slate-500 text-white");

// ── Delivery job chip helpers ─────────────────────────────────────────────────
const waiterDjChipClass = (djStatus) => ({
  searching:     "border-amber-500/40 bg-amber-500/10 text-amber-300",
  assigned:      "border-sky-500/40 bg-sky-500/10 text-sky-300",
  at_restaurant: "border-sky-500/40 bg-sky-500/10 text-sky-300",
  picked_up:     "border-violet-500/40 bg-violet-500/10 text-violet-300",
  delivered:     "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  failed:        "border-red-500/40 bg-red-500/10 text-red-300",
  cancelled:     "border-slate-600/40 bg-slate-800/40 text-slate-400",
}[djStatus] ?? "border-slate-600/40 bg-slate-800/40 text-slate-400");

const waiterDjChipLabel = (dj) => {
  const { status, driver_name } = dj;
  if (status === "searching")     return t("kitchen.driverSearching");
  if (status === "assigned")      return driver_name ? `${t("kitchen.driverAssigned")} · ${driver_name}` : t("kitchen.driverAssigned");
  if (status === "at_restaurant") return driver_name ? `${t("kitchen.driverAtDoor")} · ${driver_name}` : t("kitchen.driverAtDoor");
  if (status === "picked_up")     return t("kitchen.driverPickedUp");
  if (status === "failed")        return t("kitchen.driverFailed");
  if (status === "delivered")     return t("kitchen.driverDelivered");
  if (status === "cancelled")     return t("kitchen.driverCancelled");
  return status;
};

// ── Elapsed-time badge helpers (task 3) ────────────────────────────────────────
const ACTIVE_ELAPSED_STATUSES = new Set(["pending", "confirmed", "preparing", "ready"]);

const orderElapsedMinutes = (order) => {
  if (!ACTIVE_ELAPSED_STATUSES.has(order.status)) return null;
  const base = order.status_updated_at || order.created_at;
  if (!base) return null;
  return Math.floor((tickerNow.value - new Date(base).getTime()) / 60_000);
};

const orderElapsedLabel = (order) => {
  const m = orderElapsedMinutes(order);
  if (m === null) return null;
  if (order.status === "preparing" && m > 15) return t("orderFlow.overdue", { m });
  return t("orderFlow.elapsed", { m });
};

const orderElapsedClass = (order) => {
  const m = orderElapsedMinutes(order);
  if (m === null) return "";
  if (order.status === "preparing" && m > 15) return "border-amber-500/40 bg-amber-500/10 text-amber-300";
  if (m >= 20) return "border-red-500/40 bg-red-500/10 text-red-300";
  if (m >= 10) return "border-slate-600/50 bg-slate-700/30 text-slate-400";
  return "border-slate-700/40 bg-slate-800/30 text-slate-500";
};
</script>

<style>
@media print {
  /* Hide everything except the bill sheet */
  body > * { display: none !important; }
  .bill-sheet {
    display: block !important;
    position: fixed !important;
    inset: 0 !important;
    max-width: 100% !important;
    border-radius: 0 !important;
    box-shadow: none !important;
    z-index: 99999 !important;
  }
  .no-print { display: none !important; }
}
</style>
