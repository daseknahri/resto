<template>
  <div class="ui-page-shell space-y-4 ui-safe-bottom">
    <!-- Header -->
    <header class="ui-hero-ribbon ui-reveal space-y-3 px-4 py-4 sm:px-5">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="min-w-0 space-y-1">
          <p class="ui-kicker">{{ t("zReport.kicker") }}</p>
          <h1 class="ui-display text-2xl font-bold tracking-tight text-white sm:text-3xl">{{ t("zReport.title") }}</h1>
          <p class="ui-subtle">{{ t("zReport.description") }}</p>
        </div>
        <div class="flex flex-wrap items-center gap-2 print:hidden">
          <!-- Date picker -->
          <label class="flex items-center gap-1.5 text-xs text-slate-400">
            <span>{{ t("zReport.date") }}</span>
            <input
              v-model="selectedDate"
              type="date"
              :max="todayIso"
              class="ui-input py-1 text-xs"
              :aria-label="t('zReport.date')"
              :disabled="closingDrawer"
              @change="fetchReport"
            />
          </label>
          <button
            type="button"
            class="ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3 py-1.5 text-sm"
            :disabled="loading"
            :aria-label="t('common.refresh')"
            @click="fetchReport"
          >
            <AppIcon name="refresh" class="h-3.5 w-3.5" aria-hidden="true" />
            {{ loading ? t("common.loading") : t("common.refresh") }}
          </button>
          <!-- CSV export -->
          <button
            type="button"
            class="ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3 py-1.5 text-sm"
            :disabled="exporting || !report"
            :aria-label="t('zReport.downloadCsv')"
            @click="downloadCsv"
          >
            <AppIcon name="download" class="h-3.5 w-3.5" aria-hidden="true" />
            {{ exporting ? t("common.loading") : t("zReport.downloadCsv") }}
          </button>
          <!-- Print -->
          <button
            type="button"
            class="ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3 py-1.5 text-sm"
            :disabled="!report"
            :aria-label="t('zReport.print')"
            @click="printReport"
          >
            <AppIcon name="print" class="h-3.5 w-3.5" aria-hidden="true" />
            {{ t("zReport.print") }}
          </button>
        </div>
      </div>
    </header>

    <!-- Close shift card (shown when an open drawer session exists) -->
    <section
      v-if="openDrawerSession"
      class="mx-4 ui-workspace-stage ui-reveal rounded-xl border border-amber-500/30 bg-amber-500/5 p-4 space-y-3 print:hidden"
    >
      <div class="space-y-1">
        <p class="text-sm font-semibold text-amber-200">{{ t("zReport.closeDrawerTitle") }}</p>
        <p class="text-xs text-slate-400">{{ t("zReport.closeDrawerDescription") }}</p>
      </div>
      <div v-if="openDrawerSession.expected_total != null" class="flex flex-wrap items-center gap-3 rounded-lg border border-slate-700/50 bg-slate-950/40 px-3 py-2">
        <p class="text-xs text-slate-400">{{ t("zReport.closeDrawerExpected") }}: <span class="font-semibold tabular-nums text-slate-100">{{ fmtMoney(openDrawerSession.expected_total) }}</span></p>
        <!-- R7-05: cash held by drivers is excluded from the expected total. -->
        <p v-if="openDrawerSession.cash_with_drivers && Number(openDrawerSession.cash_with_drivers) > 0" class="text-xs text-slate-400">{{ t("cashDrawer.cashWithDrivers") }}: <span class="font-semibold tabular-nums text-slate-100">{{ fmtMoney(openDrawerSession.cash_with_drivers) }}</span></p>
        <button type="button" class="ui-btn-outline ui-press px-2.5 py-1 text-xs" :disabled="closingDrawer" @click="closeDrawerCounted = openDrawerSession.expected_total; closeDrawerCountedError = ''">{{ t("zReport.closeDrawerUseExpected") }}</button>
      </div>
      <div class="flex items-end gap-3 flex-wrap">
        <div class="flex-1 min-w-36 space-y-1">
          <label class="block text-xs text-slate-400">{{ t("zReport.closeDrawerCountLabel") }}</label>
          <input
            v-model="closeDrawerCounted"
            type="number"
            min="0"
            step="0.01"
            class="ui-input w-full text-sm"
            :aria-label="t('zReport.closeDrawerCountLabel')"
            placeholder="0.00"
            :disabled="closingDrawer"
            @input="closeDrawerCountedError = ''"
          />
        </div>
        <button
          type="button"
          class="ui-btn-primary shrink-0 inline-flex items-center gap-1.5 px-4 py-2 text-sm"
          :disabled="closingDrawer || !closeDrawerCounted"
          @click="closeShiftAndPrint"
        >
          <svg v-if="closingDrawer" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
          <AppIcon v-else name="print" class="h-3.5 w-3.5" aria-hidden="true" />
          {{ closingDrawer ? t("zReport.closeDrawerBusy") : t("zReport.closeDrawerBtn") }}
        </button>
      </div>
      <!-- B-44: invalid counted total explains itself inline instead of the
           close button silently doing nothing. -->
      <p v-if="closeDrawerCountedError" role="alert" class="text-xs text-red-400">{{ closeDrawerCountedError }}</p>
      <p v-else-if="!closeDrawerCounted" class="text-xs text-slate-500">{{ t('zReport.countedEmptyHint') }}</p>
    </section>

    <!-- Drawer fetch failed — surfaced distinctly so a failed fetch is never
         mistaken for "no open shift" (which would silently hide close-shift). -->
    <div
      v-if="drawerError"
      role="alert"
      class="mx-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300 print:hidden"
    >
      <span>{{ t("zReport.drawerLoadFailed") }}</span>
      <button
        type="button"
        class="ui-btn-outline ui-press inline-flex shrink-0 items-center gap-1.5 px-3 py-1.5 text-xs"
        :aria-label="t('zReport.retry')"
        @click="fetchDrawerSessions"
      >
        <AppIcon name="refresh" class="h-3.5 w-3.5" aria-hidden="true" />
        {{ t("zReport.retry") }}
      </button>
    </div>

    <!-- Error -->
    <div v-if="error" role="alert" class="mx-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300 print:hidden">
      <span>{{ error }}</span>
      <button
        type="button"
        class="ui-btn-outline ui-press inline-flex shrink-0 items-center gap-1.5 px-3 py-1.5 text-xs"
        :disabled="loading"
        @click="fetchReport"
      >
        <AppIcon name="refresh" class="h-3.5 w-3.5" aria-hidden="true" />
        {{ t("zReport.retry") }}
      </button>
    </div>

    <!-- Loading skeleton -->
    <div v-if="loading && !report" class="space-y-3 px-4" aria-busy="true" :aria-label="t('common.loading')">
      <div class="ui-skeleton h-24 rounded-xl" />
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <div v-for="i in 6" :key="i" class="ui-skeleton h-20 rounded-xl" />
      </div>
    </div>

    <!-- Report -->
    <div v-if="report" id="z-report-print-target" class="space-y-4 px-4">

      <!-- Service-day window banner -->
      <div class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 px-4 py-3 space-y-1 print:border-slate-300 print:bg-white">
        <div class="flex flex-wrap items-center gap-3">
          <span class="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-amber-300 print:border-amber-300 print:bg-amber-50 print:text-amber-700">
            {{ t("zReport.serviceDay") }}
          </span>
          <span class="font-semibold text-white text-sm print:text-black">{{ report.window.service_day }}</span>
          <span v-if="report.window.cutover_hour > 0" class="text-xs text-slate-400 print:text-slate-600">
            {{ t("zReport.cutoverHour", { h: report.window.cutover_hour }) }}
          </span>
        </div>
        <p class="text-[11px] text-slate-500 print:text-slate-600">
          {{ formatWindowTime(report.window.start) }} &ndash; {{ formatWindowTime(report.window.end) }}
        </p>
      </div>

      <!-- Money KPI grid -->
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-3 print:grid-cols-3">
        <!-- Collected cash -->
        <div class="ui-admin-subcard ui-reveal space-y-1.5 p-3 print:border print:border-slate-300 print:bg-white print:shadow-none">
          <p class="ui-stat-label print:text-slate-500">{{ t("zReport.collectedCash") }}</p>
          <p class="text-xl font-bold tabular-nums text-emerald-300 print:text-emerald-700">{{ fmtMoney(report.collected.cash) }}</p>
        </div>
        <!-- Collected wallet -->
        <div class="ui-admin-subcard ui-reveal space-y-1.5 p-3 print:border print:border-slate-300 print:bg-white print:shadow-none">
          <p class="ui-stat-label print:text-slate-500">{{ t("zReport.collectedWallet") }}</p>
          <p class="text-xl font-bold tabular-nums text-sky-300 print:text-sky-700">{{ fmtMoney(report.collected.wallet) }}</p>
        </div>
        <!-- Collected card (TPE) — separate from cash, never in drawer -->
        <div v-if="extras && extras.card !== null" class="ui-admin-subcard ui-reveal space-y-1.5 p-3 print:border print:border-slate-300 print:bg-white print:shadow-none">
          <p class="ui-stat-label print:text-slate-500">{{ t("dailyReady.zCard") }}</p>
          <p class="text-xl font-bold tabular-nums text-indigo-300 print:text-indigo-700">{{ fmtMoney(extras.card) }}</p>
        </div>
        <!-- Collected total -->
        <div class="ui-admin-subcard ui-reveal space-y-1.5 p-3 border-[var(--color-secondary)]/30 print:border print:border-slate-300 print:bg-white print:shadow-none">
          <p class="ui-stat-label print:text-slate-500">{{ t("zReport.collectedTotal") }}</p>
          <p class="text-xl font-bold tabular-nums text-[var(--color-secondary)] print:text-slate-800">{{ fmtMoney(report.collected.total) }}</p>
        </div>
        <!-- Tips -->
        <div class="ui-admin-subcard ui-reveal space-y-1.5 p-3 print:border print:border-slate-300 print:bg-white print:shadow-none">
          <p class="ui-stat-label print:text-slate-500">{{ t("zReport.tips") }}</p>
          <p class="text-xl font-bold tabular-nums text-amber-300 print:text-amber-700">{{ fmtMoney(report.tips.total) }}</p>
        </div>
        <!-- Refunds -->
        <div class="ui-admin-subcard ui-reveal space-y-1.5 p-3 print:border print:border-slate-300 print:bg-white print:shadow-none">
          <p class="ui-stat-label print:text-slate-500">{{ t("zReport.refunds") }}</p>
          <p class="text-xl font-bold tabular-nums text-red-400 print:text-red-700">
            -{{ fmtMoney(report.refunds.total) }}
            <span class="text-[11px] font-normal text-slate-500 print:text-slate-600">({{ report.refunds.count }})</span>
          </p>
          <p class="text-[10px] text-slate-600 print:text-slate-400">{{ t("zReport.refundsBasis") }}</p>
        </div>
        <!-- Discounts -->
        <div v-if="report.discounts?.total && parseFloat(report.discounts.total) > 0" class="ui-admin-subcard ui-reveal space-y-1.5 p-3 print:border print:border-slate-300 print:bg-white print:shadow-none">
          <p class="ui-stat-label print:text-slate-500">{{ t("zReport.discountsTotal") }}</p>
          <p class="text-xl font-bold tabular-nums text-rose-400 print:text-rose-700">-{{ fmtMoney(report.discounts.total) }}</p>
          <p class="text-[10px] text-slate-600 print:text-slate-400">
            {{ t("zReport.discountsBreakdown", { promo: fmtMoney(report.discounts.promo), loyalty: fmtMoney(report.discounts.loyalty) }) }}
          </p>
        </div>
        <!-- Net cash position -->
        <div class="ui-admin-subcard ui-reveal space-y-1.5 p-3 print:border print:border-slate-300 print:bg-white print:shadow-none">
          <p class="ui-stat-label print:text-slate-500">{{ t("zReport.netCash") }}</p>
          <p class="text-xl font-bold tabular-nums text-white print:text-black">{{ fmtMoney(report.net_cash_position) }}</p>
          <p class="text-[10px] text-slate-600 print:text-slate-400">{{ t("zReport.netCashHint") }}</p>
        </div>
      </div>

      <!-- Reconciliation line -->
      <div class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 px-4 py-3 flex flex-wrap items-center justify-between gap-3 print:border-slate-300 print:bg-white">
        <div class="space-y-0.5">
          <p class="text-sm font-semibold text-slate-200 print:text-black">{{ t("zReport.netLabel") }}</p>
          <p class="text-[11px] text-slate-500 print:text-slate-600">{{ t("zReport.netLabelHint") }}</p>
        </div>
        <p class="text-2xl font-bold tabular-nums text-[var(--color-secondary)] print:text-slate-800">{{ fmtMoney(report.net) }}</p>
      </div>

      <!-- Driver cash + commission + unresolved (daily readiness) -->
      <div
        v-if="extras && (extras.hasDriverCash || extras.hasCommission || extras.unresolvedReturned || extras.unresolvedFrozen || extras.unresolvedFailed)"
        class="ui-workspace-stage ui-reveal space-y-2 rounded-xl border border-amber-500/30 px-4 py-3 print:border-slate-300 print:bg-white"
      >
        <div v-if="extras.tillCash !== null" class="flex flex-wrap items-baseline justify-between gap-2">
          <span class="text-sm font-semibold text-slate-200 print:text-black">{{ t("dailyReady.zTillCash") }}</span>
          <span class="text-lg font-bold tabular-nums text-emerald-300 print:text-emerald-700">{{ fmtMoney(extras.tillCash) }}</span>
        </div>
        <p v-if="extras.tillCash !== null" class="text-[11px] text-slate-500 print:text-slate-600">{{ t("dailyReady.zTillCashHint") }}</p>
        <div v-if="extras.heldTotal !== null" class="flex flex-wrap items-baseline justify-between gap-2">
          <span class="text-sm font-semibold text-slate-200 print:text-black">{{ t("dailyReady.zDriverHeld") }}</span>
          <span class="text-lg font-bold tabular-nums text-amber-300 print:text-amber-700">{{ fmtMoney(extras.heldTotal) }}</span>
        </div>
        <p v-if="extras.heldTotal !== null" class="text-[11px] text-slate-500 print:text-slate-600">{{ t("dailyReady.zDriverHeldHint") }}</p>
        <ul v-if="extras.heldByDriver.length" class="space-y-1">
          <li v-for="row in extras.heldByDriver" :key="row.driverId ?? row.driverName" class="flex justify-between gap-3 text-xs">
            <span class="min-w-0 truncate text-slate-300 print:text-black">{{ row.driverName || ('#' + row.driverId) }}</span>
            <span class="tabular-nums font-semibold text-amber-200 print:text-amber-700">{{ fmtMoney(row.amount) }}</span>
          </li>
        </ul>
        <dl class="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs sm:grid-cols-3">
          <div v-if="extras.handinsTodayTotal !== null">
            <dt class="text-slate-500 print:text-slate-600">{{ t("dailyReady.zHandinsToday") }}<template v-if="extras.handinsTodayCount !== null"> ({{ extras.handinsTodayCount }})</template></dt>
            <dd class="font-bold tabular-nums text-slate-100 print:text-black">{{ fmtMoney(extras.handinsTodayTotal) }}</dd>
          </div>
          <div v-if="extras.pendingHandinsTotal !== null">
            <dt class="text-slate-500 print:text-slate-600">{{ t("dailyReady.zPendingHandins") }}<template v-if="extras.pendingHandinsCount !== null"> ({{ extras.pendingHandinsCount }})</template></dt>
            <dd class="font-bold tabular-nums text-amber-200 print:text-amber-700">{{ fmtMoney(extras.pendingHandinsTotal) }}</dd>
          </div>
          <div v-if="extras.cashoutsTodayTotal !== null">
            <dt class="text-slate-500 print:text-slate-600">{{ t("dailyReady.zCashoutsToday") }}<template v-if="extras.cashoutsTodayCount !== null"> ({{ extras.cashoutsTodayCount }})</template></dt>
            <dd class="font-bold tabular-nums text-slate-100 print:text-black">{{ fmtMoney(extras.cashoutsTodayTotal) }}</dd>
          </div>
          <div v-if="extras.commissionOwed !== null">
            <dt class="text-slate-500 print:text-slate-600">{{ t("dailyReady.zCommissionOwed") }}</dt>
            <dd class="font-bold tabular-nums text-amber-200 print:text-amber-700">{{ fmtMoney(extras.commissionOwed) }}</dd>
          </div>
          <div v-if="extras.commissionAccruedToday !== null">
            <dt class="text-slate-500 print:text-slate-600">{{ t("dailyReady.zCommissionAccrued") }}</dt>
            <dd class="font-bold tabular-nums text-slate-100 print:text-black">{{ fmtMoney(extras.commissionAccruedToday) }}</dd>
          </div>
        </dl>
        <p v-if="extras.commissionOwed !== null" class="text-[11px] text-slate-500 print:text-slate-600">{{ t("dailyReady.zSettleHint") }}</p>
        <p
          v-if="extras.unresolvedReturned || extras.unresolvedFrozen || extras.unresolvedFailed"
          class="rounded-lg border border-red-500/30 bg-red-500/8 px-3 py-2 text-xs font-semibold text-red-200 print:border-slate-300 print:bg-white print:text-red-700"
          role="alert"
        >
          {{ t("dailyReady.zUnresolved") }}:
          {{ t("dailyReady.zUnresolvedLine", { returned: extras.unresolvedReturned, frozen: extras.unresolvedFrozen, failed: extras.unresolvedFailed }) }}
        </p>
      </div>

      <!-- Voids -->
      <div class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 print:border-slate-300 print:bg-white">
        <button
          type="button"
          class="flex w-full items-center justify-between px-4 py-3 text-start text-sm font-semibold text-slate-200 print:pointer-events-none print:text-black"
          :aria-expanded="voidsExpanded"
          @click="voidsExpanded = !voidsExpanded"
        >
          <span>{{ t("zReport.voidsTitle") }} <span class="ms-1.5 text-xs font-normal text-slate-500">({{ report.voids.count }})</span></span>
          <span class="text-xs text-slate-500 print:hidden">{{ fmtMoney(report.voids.total) }}</span>
          <AppIcon v-if="report.voids.count > 0" :name="voidsExpanded ? 'chevronUp' : 'chevronDown'" class="h-4 w-4 shrink-0 text-slate-500 ms-2 print:hidden" aria-hidden="true" />
        </button>
        <Transition name="ui-fade">
          <div v-if="voidsExpanded && report.voids.items.length" class="border-t border-slate-800 px-4 pb-3 print:border-slate-300">
            <div class="ui-table-wrap mt-2">
              <table class="w-full min-w-[560px] text-xs">
                <thead>
                  <tr class="text-slate-500 text-start border-b border-slate-800 print:border-slate-300">
                    <th scope="col" class="py-1.5 pe-2 font-medium">{{ t("zReport.colOrder") }}</th>
                    <th scope="col" class="py-1.5 pe-2 font-medium">{{ t("zReport.colItem") }}</th>
                    <th scope="col" class="py-1.5 pe-2 font-medium text-center">{{ t("zReport.colQty") }}</th>
                    <th scope="col" class="py-1.5 pe-2 font-medium text-end">{{ t("zReport.colTotal") }}</th>
                    <th scope="col" class="py-1.5 font-medium">{{ t("zReport.colReason") }}</th>
                    <th scope="col" class="py-1.5 font-medium">{{ t("zReport.colVoidedBy") }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="(item, idx) in report.voids.items"
                    :key="idx"
                    class="border-b border-slate-800/50 last:border-0 print:border-slate-200"
                  >
                    <td class="py-1.5 pe-2 text-slate-400 print:text-slate-600">{{ item.order_number }}</td>
                    <td class="py-1.5 pe-2 text-slate-200 print:text-black">{{ item.dish_name }}</td>
                    <td class="py-1.5 pe-2 text-center text-slate-400 print:text-slate-600">{{ item.qty }}</td>
                    <td class="py-1.5 pe-2 text-end font-semibold tabular-nums text-red-400 print:text-red-700">{{ fmtMoney(item.line_total) }}</td>
                    <td class="py-1.5 pe-2 text-slate-400 italic print:text-slate-600">{{ item.reason || t("zReport.noReason") }}</td>
                    <td class="py-1.5 text-slate-400 print:text-slate-600">{{ item.voided_by || t("zReport.unknown") }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="mt-1.5 text-[11px] text-slate-500 print:text-slate-400">{{ t("zReport.voidsTotal") }}: <span class="font-semibold">{{ fmtMoney(report.voids.total) }}</span></p>
          </div>
          <p v-else-if="voidsExpanded && !report.voids.items.length" class="border-t border-slate-800 px-4 py-2 text-xs text-slate-500 print:border-slate-300 print:text-slate-400">
            {{ t("zReport.noVoids") }}
          </p>
        </Transition>
      </div>

      <!-- Comps (additive — hidden entirely when the backend omits it) -->
      <div v-if="report.comps" class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 print:border-slate-300 print:bg-white">
        <button
          type="button"
          class="flex w-full items-center justify-between px-4 py-3 text-start text-sm font-semibold text-slate-200 print:pointer-events-none print:text-black"
          :aria-expanded="compsExpanded"
          @click="compsExpanded = !compsExpanded"
        >
          <span>{{ t("zReport.compsTitle") }} <span class="ms-1.5 text-xs font-normal text-slate-500">({{ report.comps.count }})</span></span>
          <span class="text-xs text-slate-500 print:hidden">{{ fmtMoney(report.comps.total) }}</span>
          <AppIcon v-if="report.comps.count > 0" :name="compsExpanded ? 'chevronUp' : 'chevronDown'" class="h-4 w-4 shrink-0 text-slate-500 ms-2 print:hidden" aria-hidden="true" />
        </button>
        <Transition name="ui-fade">
          <div v-if="compsExpanded && report.comps.items.length" class="border-t border-slate-800 px-4 pb-3 print:border-slate-300">
            <div class="ui-table-wrap mt-2">
              <table class="w-full min-w-[560px] text-xs">
                <thead>
                  <tr class="text-slate-500 text-start border-b border-slate-800 print:border-slate-300">
                    <th scope="col" class="py-1.5 pe-2 font-medium">{{ t("zReport.colOrder") }}</th>
                    <th scope="col" class="py-1.5 pe-2 font-medium">{{ t("zReport.colItem") }}</th>
                    <th scope="col" class="py-1.5 pe-2 font-medium text-center">{{ t("zReport.colQty") }}</th>
                    <th scope="col" class="py-1.5 pe-2 font-medium text-end">{{ t("zReport.colTotal") }}</th>
                    <th scope="col" class="py-1.5 font-medium">{{ t("zReport.colReason") }}</th>
                    <th scope="col" class="py-1.5 font-medium">{{ t("zReport.colCompedBy") }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="(item, idx) in report.comps.items"
                    :key="idx"
                    class="border-b border-slate-800/50 last:border-0 print:border-slate-200"
                  >
                    <td class="py-1.5 pe-2 text-slate-400 print:text-slate-600">{{ item.order_number }}</td>
                    <td class="py-1.5 pe-2 text-slate-200 print:text-black">{{ item.dish_name }}</td>
                    <td class="py-1.5 pe-2 text-center text-slate-400 print:text-slate-600">{{ item.qty }}</td>
                    <td class="py-1.5 pe-2 text-end font-semibold tabular-nums text-red-400 print:text-red-700">{{ fmtMoney(item.line_total) }}</td>
                    <td class="py-1.5 pe-2 text-slate-400 italic print:text-slate-600">{{ item.reason || t("zReport.noReason") }}</td>
                    <td class="py-1.5 text-slate-400 print:text-slate-600">{{ item.comped_by || t("zReport.unknown") }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="mt-1.5 text-[11px] text-slate-500 print:text-slate-400">{{ t("zReport.compsTotal") }}: <span class="font-semibold">{{ fmtMoney(report.comps.total) }}</span></p>
          </div>
          <p v-else-if="compsExpanded && !report.comps.items.length" class="border-t border-slate-800 px-4 py-2 text-xs text-slate-500 print:border-slate-300 print:text-slate-400">
            {{ t("zReport.noComps") }}
          </p>
        </Transition>
      </div>

      <!-- By-staff table -->
      <div v-if="report.by_staff.length" class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 px-4 py-3 print:border-slate-300 print:bg-white">
        <p class="mb-2 text-sm font-semibold text-slate-200 print:text-black">{{ t("zReport.byStaff") }}</p>
        <div class="ui-table-wrap">
          <table class="w-full min-w-[420px] text-xs">
            <thead>
              <tr class="text-slate-500 text-start border-b border-slate-800 print:border-slate-300">
                <th scope="col" class="py-1.5 pe-2 font-medium">{{ t("zReport.staffName") }}</th>
                <th scope="col" class="py-1.5 pe-2 font-medium text-center">{{ t("zReport.staffOrders") }}</th>
                <th scope="col" class="py-1.5 pe-2 font-medium text-end">{{ t("zReport.staffCash") }}</th>
                <th scope="col" class="py-1.5 pe-2 font-medium text-end">{{ t("zReport.staffWallet") }}</th>
                <th scope="col" class="py-1.5 font-medium text-end">{{ t("dailyReady.zCard") }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in report.by_staff"
                :key="row.name"
                class="border-b border-slate-800/50 last:border-0 print:border-slate-200"
              >
                <td class="py-1.5 pe-2 font-medium text-slate-200 print:text-black">{{ row.name }}</td>
                <td class="py-1.5 pe-2 text-center text-slate-400 print:text-slate-600">{{ row.orders }}</td>
                <td class="py-1.5 pe-2 text-end tabular-nums text-emerald-300 print:text-emerald-700">{{ fmtMoney(row.collected_cash) }}</td>
                <td class="py-1.5 pe-2 text-end tabular-nums text-sky-300 print:text-sky-700">{{ fmtMoney(row.collected_wallet) }}</td>
                <td class="py-1.5 text-end tabular-nums text-indigo-300 print:text-indigo-700">{{ fmtMoney(row.collected_card ?? 0) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="mt-1.5 text-[10px] text-slate-600 print:text-slate-400">{{ t("zReport.byStaffNote") }}</p>
      </div>
      <p v-else-if="report" class="px-4 text-xs text-slate-500">{{ t("zReport.noStaffData") }}</p>

      <!-- Food-cost card -->
      <div v-if="report?.food_cost?.total" class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 px-4 py-3 print:border-slate-300 print:bg-white">
        <p class="mb-2 text-sm font-semibold text-slate-200 print:text-black">{{ t("zReport.foodCostTitle") }}</p>
        <div class="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <div>
            <p class="text-[10px] uppercase tracking-wider text-slate-500 print:text-slate-400">{{ t("zReport.foodCostTotal") }}</p>
            <p class="text-lg font-bold tabular-nums text-orange-300 print:text-orange-700">{{ fmtMoney(report.food_cost.total) }}</p>
          </div>
          <div v-if="report.food_cost.food_cost_pct">
            <p class="text-[10px] uppercase tracking-wider text-slate-500 print:text-slate-400">{{ t("zReport.foodCostPct") }}</p>
            <p class="text-lg font-bold tabular-nums text-orange-300 print:text-orange-700">{{ report.food_cost.food_cost_pct }}%</p>
          </div>
        </div>
        <p class="mt-1.5 text-[10px] text-slate-600 print:text-slate-400">{{ t("zReport.foodCostNote") }}</p>
      </div>

      <!-- Labor section -->
      <div v-if="report?.labor" class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 print:border-slate-300 print:bg-white">
        <button
          type="button"
          class="flex w-full items-center justify-between px-4 py-3 text-start text-sm font-semibold text-slate-200 print:pointer-events-none print:text-black"
          :aria-expanded="laborExpanded"
          @click="laborExpanded = !laborExpanded"
        >
          <span>{{ t("zReport.laborTitle") }} <span class="ms-1.5 text-xs font-normal text-slate-500">({{ report.labor.shifts?.length ?? 0 }})</span></span>
          <span class="text-xs text-slate-500 print:hidden">{{ report.labor.total_labor_cost ? fmtMoney(report.labor.total_labor_cost) : (report.labor.total_hours + 'h') }}</span>
          <AppIcon :name="laborExpanded ? 'chevronUp' : 'chevronDown'" class="h-4 w-4 shrink-0 text-slate-500 ms-2 print:hidden" aria-hidden="true" />
        </button>
        <Transition name="ui-fade">
          <div v-if="laborExpanded" class="border-t border-slate-800 px-4 pb-3 print:border-slate-300">
            <!-- Labor KPIs -->
            <div class="mt-2 grid grid-cols-3 gap-3 pb-2">
              <div>
                <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("zReport.laborTotalHours") }}</p>
                <p class="text-base font-bold tabular-nums text-slate-200">{{ report.labor.total_hours }}h</p>
              </div>
              <div v-if="report.labor.total_labor_cost">
                <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("zReport.laborTotalCost") }}</p>
                <p class="text-base font-bold tabular-nums text-slate-200">{{ fmtMoney(report.labor.total_labor_cost) }}</p>
              </div>
              <div v-if="report.labor.labor_pct">
                <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("zReport.laborPct") }}</p>
                <p class="text-base font-bold tabular-nums text-slate-200">{{ report.labor.labor_pct }}%</p>
              </div>
            </div>
            <!-- Shift list -->
            <p v-if="!report.labor.shifts?.length" class="text-xs text-slate-500">{{ t("zReport.laborNoShifts") }}</p>
            <div v-else class="ui-table-wrap mt-1">
              <table class="w-full min-w-[380px] text-xs">
                <thead>
                  <tr class="border-b border-slate-800 text-start text-slate-500 print:border-slate-300">
                    <th scope="col" class="py-1.5 pe-2 font-medium">{{ t("zReport.staffName") }}</th>
                    <th scope="col" class="py-1.5 pe-2 font-medium text-center">{{ t("zReport.laborTotalHours") }}</th>
                    <th scope="col" class="py-1.5 font-medium text-end">{{ t("zReport.laborTotalCost") }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="(sh, idx) in report.labor.shifts"
                    :key="idx"
                    class="border-b border-slate-800/50 last:border-0 print:border-slate-200"
                  >
                    <td class="py-1.5 pe-2 font-medium text-slate-200 print:text-black">{{ sh.user_name }}</td>
                    <td class="py-1.5 pe-2 text-center tabular-nums text-slate-400">
                      {{ sh.hours != null ? sh.hours + 'h' : t("zReport.laborStillOpen") }}
                    </td>
                    <td class="py-1.5 text-end tabular-nums text-slate-400">
                      {{ sh.labor_cost ? fmtMoney(sh.labor_cost) : '—' }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </Transition>
      </div>


      <!-- Cash drawer reconciliation card (additive — hidden when no sessions exist) -->
      <div
        v-if="drawerSessions.length"
        class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 px-4 py-3 space-y-3 print:border-slate-300 print:bg-white"
      >
        <p class="text-sm font-semibold text-slate-200 print:text-black">{{ t("shiftClose.cashSection") }}</p>
        <div
          v-for="sess in drawerSessions"
          :key="sess.id"
          class="rounded-xl border px-3.5 py-3 space-y-2"
          :class="sess.status === 'open' ? 'border-amber-500/30 bg-amber-500/5' : 'border-slate-700/60 bg-slate-950/30'"
        >
          <div class="flex items-center justify-between gap-2 flex-wrap">
            <p class="text-xs font-semibold text-slate-200 print:text-black">
              {{ sess.status === 'open' ? t('cashDrawer.statusOpen') : t('cashDrawer.statusClosed') }}
              <span class="ms-1.5 text-[10px] font-normal text-slate-500">{{ fmtWindowTime(sess.opened_at) }}</span>
            </p>
            <span
              v-if="sess.status === 'closed' && sess.over_short !== null"
              class="rounded-full px-2 py-0.5 text-[10px] font-bold"
              :class="Number(sess.over_short) > 0
                ? 'bg-emerald-500/20 text-emerald-300 print:bg-emerald-50 print:text-emerald-700'
                : Number(sess.over_short) < 0
                  ? 'bg-red-500/20 text-red-300 print:bg-red-50 print:text-red-700'
                  : 'bg-sky-500/15 text-sky-300 print:bg-sky-50 print:text-sky-700'"
            >
              {{ Number(sess.over_short) > 0 ? '+' : '' }}{{ fmtMoney(sess.over_short) }} {{ t('cashDrawer.overShort') }}
            </span>
          </div>
          <div class="grid grid-cols-3 gap-2 text-xs">
            <div>
              <p class="text-[10px] text-slate-500 print:text-slate-400">{{ t('cashDrawer.openingFloat') }}</p>
              <p class="font-semibold tabular-nums text-slate-200 print:text-black">{{ fmtMoney(sess.opening_float) }}</p>
            </div>
            <div v-if="sess.status === 'closed'">
              <p class="text-[10px] text-slate-500 print:text-slate-400">{{ t('cashDrawer.expectedTotal') }}</p>
              <p class="font-semibold tabular-nums text-slate-200 print:text-black">{{ fmtMoney(sess.expected_total) }}</p>
            </div>
            <div v-if="sess.status === 'closed'">
              <p class="text-[10px] text-slate-500 print:text-slate-400">{{ t('cashDrawer.countedTotal') }}</p>
              <p class="font-semibold tabular-nums text-slate-200 print:text-black">{{ fmtMoney(sess.counted_total) }}</p>
            </div>
          </div>
        </div>
      </div>

    </div>

    <!-- Empty state when no report yet and not loading -->
    <div v-if="!report && !loading && !error" class="ui-empty-state mx-4 rounded-xl py-12 text-center print:hidden">
      <p class="text-slate-500">{{ t("zReport.noData") }}</p>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, computed, nextTick } from "vue";
import AppIcon from "../components/AppIcon.vue";
import { useI18n } from "../composables/useI18n";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useToastStore } from "../stores/toast";
import { useTenantStore } from "../stores/tenant";
import api from "../lib/api";
import { boundIdempotencyKey } from "../lib/idempotency";
import { formatCurrencyString } from "../lib/intlFormatters";
import { zReportExtras } from "../lib/dailyReadiness";

defineOptions({ name: "OwnerZReport" });

const { t, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const toast = useToastStore();
const tenant = useTenantStore();

const report = ref(null);
const extras = computed(() => zReportExtras(report.value));
const loading = ref(false);
const exporting = ref(false);
const error = ref("");
const voidsExpanded = ref(true);
const compsExpanded = ref(true);
const laborExpanded = ref(true);

// Drawer sessions for the selected service day (additive — empty = no card shown)
const drawerSessions = ref([]);
// True only when the drawer fetch itself failed (distinct from a legitimately
// empty result), so a failed fetch never silently hides the close-shift prompt.
const drawerError = ref(false);

// Close-shift inline state
const closingDrawer = ref(false);
// Heavy31 B: close key bound to session + counted total, retained
// across a failed attempt so a lost-response retry replays the
// closed session instead of closing a newer one; cleared on success.
let drawerCloseKey = null;
const closeDrawerCounted = ref("");
// B-44: inline validation error for the counted total — a typed negative enables
// the close button (it is only disabled while the field is empty), so an invalid
// value must explain itself instead of the handler returning silently.
const closeDrawerCountedError = ref("");
// Heavy54-A: sequence guards — a date change during a load used to be
// dropped by fetchReport's loading early-return (old day's report under
// the new date), and slow drawer-session retries overwrote newer lists.
let reportSeq = 0;
let drawerSeq = 0;

// The open drawer session, if any, for this service day
const openDrawerSession = computed(() =>
  drawerSessions.value.find((s) => s.status === "open") ?? null
);

const closeShiftAndPrint = async () => {
  if (closingDrawer.value) return;
  const countedRaw = closeDrawerCounted.value;
  const counted = parseFloat(countedRaw);
  if (isNaN(counted) || counted < 0) {
    // B-44: show the error inline (same key family as cashDrawer.openFloatInvalid).
    closeDrawerCountedError.value = t("cashDrawer.countedInvalid");
    return;
  }
  closeDrawerCountedError.value = "";
  // Heavy54-A: arm before the confirm (double click opened two dialogs
  // and both POSTed/printed); capture the session the confirm names.
  const sessionId = openDrawerSession.value?.id ?? null;
  closingDrawer.value = true;
  try {
    const ok = await confirm({
      title: t("cashDrawer.closeConfirmTitle"),
      body: t("cashDrawer.closeConfirmBody", { total: fmtMoney(counted) }),
      confirmLabel: t("zReport.closeDrawerBtn"),
      danger: true,
    });
    if (!ok) return;
    drawerCloseKey = boundIdempotencyKey(drawerCloseKey, [
      sessionId, counted.toFixed(2),
    ]);
    await api.post("/owner/drawer/close/", {
      counted_total: counted.toFixed(2),
      idempotency_key: drawerCloseKey.key,
    });
    drawerCloseKey = null;
    toast.show(t("zReport.closeDrawerSuccess"), "success");
    if (closeDrawerCounted.value === countedRaw) closeDrawerCounted.value = "";
    // Refresh the full report + drawer state after close
    await fetchReport();
    window.print();
  } catch (err) {
    toast.show(err?.response?.data?.detail || t("cashDrawer.closeError"), "error");
  } finally {
    closingDrawer.value = false;
  }
};

// Default date = today in the TENANT's timezone (Contract E), not UTC —
// new Date().toISOString() was off by one near midnight local time (B-31).
// Falls back to the UTC date when no tenant timezone is configured.
const todayIso = computed(() => {
  const tz = tenant.resolvedMeta?.profile?.timezone;
  if (tz) {
    try {
      return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
    } catch { /* fall through to the UTC date */ }
  }
  return new Date().toISOString().slice(0, 10);
});
const selectedDate = ref(todayIso.value); // default = today's service day (the picker used to start blank)

// B-16: Profile has no currency field server-side (ProfileSerializer never sends
// one), so the profile?.currency read was dead and always fell back to MAD —
// drawer / Z-report aggregates use the MAD tenant default explicitly.
const currency = computed(() => "MAD");

const fmtMoney = (val) =>
  formatCurrencyString(currentLocale.value, val, currency.value, { minimumFractionDigits: 2 });

const formatWindowTime = (iso) => {
  if (!iso) return "";
  try {
    return new Intl.DateTimeFormat(currentLocale.value, {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
};

// Short time formatter for drawer transaction timestamps
const fmtWindowTime = (iso) => {
  if (!iso) return "";
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { timeStyle: "short" }).format(new Date(iso));
  } catch {
    return iso;
  }
};

// Fetch drawer sessions for the selected service day. A network/API failure must
// be tracked separately from a genuinely empty result: defaulting silently to []
// would make `openDrawerSession` null and hide the amber close-shift prompt, so a
// live shift could never be closed. On failure we surface a distinct inline error
// + Retry instead (drawerError) rather than pretending there are no sessions.
const fetchDrawerSessions = async () => {
  const seq = ++drawerSeq;
  const date = selectedDate.value;
  drawerError.value = false;
  try {
    const params = {};
    if (date) params.date = date;
    const { data } = await api.get("/owner/drawer/history/", { params, timeout: 5000 });
    if (seq !== drawerSeq) return;
    drawerSessions.value = data?.sessions ?? [];
  } catch {
    if (seq !== drawerSeq) return;
    drawerSessions.value = [];
    drawerError.value = true;
  }
};

const fetchReport = async () => {
  // Heavy54-A: no loading early-return — it silently dropped a date
  // change made during a load. Latest-started fetch wins instead.
  const seq = ++reportSeq;
  const date = selectedDate.value;
  loading.value = true;
  error.value = "";
  try {
    const params = {};
    if (date) params.date = date;
    const [reportResp] = await Promise.all([
      api.get("/owner/z-report/", { params }),
      fetchDrawerSessions(),
    ]);
    if (seq !== reportSeq) return;
    report.value = reportResp.data;
    voidsExpanded.value = true;
    compsExpanded.value = true;
    laborExpanded.value = true;
  } catch (err) {
    if (seq === reportSeq) error.value = err?.response?.data?.detail || t("zReport.loadFailed");
  } finally {
    if (seq === reportSeq) loading.value = false;
  }
};

const downloadCsv = async () => {
  if (exporting.value || !report.value) return;
  exporting.value = true;
  // Heavy54-A: capture date + service day up front — the filename was
  // re-read at completion, so a date change mid-export misnamed the CSV.
  const date = selectedDate.value;
  const serviceDay = report.value.window.service_day;
  try {
    const params = { format: "csv" };
    if (date) params.date = date;
    const resp = await api.get("/owner/z-report.csv", {
      params,
      responseType: "blob",
      headers: { Accept: "text/csv" },
    });
    const url = URL.createObjectURL(resp.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = `z-report-${serviceDay}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  } catch {
    toast.show(t("zReport.exportFailed"), "error");
  } finally {
    exporting.value = false;
  }
};

const printReport = async () => {
  // Uiux23C: a collapsed section must not print as a missing section
  // of the Z -- expand everything, let it render, then print.
  voidsExpanded.value = true;
  compsExpanded.value = true;
  laborExpanded.value = true;
  await nextTick();
  window.print();
};

onMounted(fetchReport);
</script>

<style>
@media print {
  /* Hide the entire owner layout chrome — only show the z-report */
  .ui-header,
  .ui-shell > *:not(main),
  .ui-hero-ribbon .flex.flex-wrap.items-center.gap-2,
  button[aria-label*="Refresh"],
  button[aria-label*="Download"],
  button[aria-label*="Print"],
  .print\:hidden {
    display: none !important;
  }
  body {
    background: white !important;
    color: black !important;
    font-size: 11pt;
  }
  #z-report-print-target {
    padding: 0 !important;
  }
  .ui-page-shell {
    padding: 0 !important;
  }
  /* A4 dimensions */
  @page {
    size: A4 portrait;
    margin: 18mm 15mm;
  }
}
</style>
