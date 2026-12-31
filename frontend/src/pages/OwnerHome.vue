<template>
  <section class="space-y-3 pb-24 sm:pb-6">
    <!-- Simple home (29 Dec 2026): greeting/status + ONE next action,
         setup checklist only until settled, today + live orders for
         the daily owner, 4 primary cards, everything else grouped
         secondary below. P1 lands here too (menu-only guard lifted
         for owner-home; POS-only fetches/sections stay off-plan). -->
    <article class="ui-workspace-stage ui-reveal space-y-4 p-4 sm:p-5">
      <!-- Header row -->
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="space-y-1.5">
          <p class="ui-kicker">{{ t("ownerHome.kicker") }}</p>
          <h1 class="ui-page-title ui-display text-[1.5rem] leading-tight tracking-tight sm:text-[2.1rem]">{{ t("ownerHome.simpleTitle") }}</h1>
        </div>
        <div class="ui-scroll-row mt-0.5">
          <span class="ui-chip-strong">{{ published ? t("ownerHome.published") : t("ownerHome.draft") }}</span>
          <span class="ui-chip">{{ planModeLabel }}</span>
        </div>
      </div>


      <!-- ONE next action: the setup checklist step while setup is
           unsettled (first time, guided), otherwise the operational
           next action (daily: pending order / sold-out / all clear).
           Never both, never a toggle to find it. -->
      <article
        v-if="setupNext"
        class="rounded-2xl border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 p-4"
        data-testid="owner-home-next-setup"
      >
        <p class="ui-kicker">{{ t("ownerHome.setupNextStep") }}</p>
        <p class="mt-1 text-base font-semibold text-white">{{ setupNext.label }}</p>
        <p v-if="setupNext.body" class="mt-0.5 text-sm text-slate-400">{{ setupNext.body }}</p>
        <RouterLink
          :to="setupNext.to"
          class="ui-btn-primary ui-press mt-3 inline-flex min-h-[44px] items-center gap-1.5 px-4 py-2 text-sm"
        >
          {{ setupNext.actionLabel }}
          <AppIcon name="arrowRight" class="h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
        </RouterLink>
      </article>
      <OwnerNextAction
        v-else
        :orders="focusOrders"
        :sold-out-count="soldOutCount"
        :menu-published="profile.is_menu_published"
        :busy="focusBusy"
        @act="handleNextAction"
        @skip="skipNextAction"
      />
    </article>

    <!-- Setup checklist: guided first time, disappears when settled
         (the component hides itself; it stays mounted only to feed
         dish data upward). Daily owners never see setup again. -->
    <div class="ui-reveal" style="--ui-delay: 40ms">
      <OwnerDashboardReadiness ref="readinessRef" @loaded="onReadinessLoaded" @checklist="onChecklist" />
    </div>

    <article class="ui-workspace-stage ui-reveal space-y-4 p-4 sm:p-5">
      <!-- Open / Closed — the first thing an owner checks: are we taking orders? -->
      <div
        class="flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 transition-colors"
        :class="isOpen ? 'border-emerald-500/30 bg-emerald-500/5' : 'border-amber-500/25 bg-amber-500/5'"
        role="status"
      >
        <div class="flex min-w-0 items-center gap-3">
          <span class="relative flex h-3 w-3 shrink-0">
            <span v-if="isOpen" class="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-60" />
            <span class="relative inline-flex h-3 w-3 rounded-full" :class="isOpen ? 'bg-emerald-400' : 'bg-red-400'" />
          </span>
          <div class="min-w-0 leading-snug">
            <p class="text-sm font-semibold" :class="isOpen ? 'text-emerald-200' : 'text-amber-300'" aria-live="polite">
              {{ isOpen ? t("ownerHome.restaurantOpen") : t("ownerHome.restaurantClosed") }}
            </p>
            <p class="text-[11px] text-slate-500">{{ openReasonLine }}</p>
          </div>
        </div>
        <button
          class="ui-touch-target inline-flex shrink-0 items-center gap-1.5 rounded-full border px-4 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
          :class="manualOpen
            ? 'border-red-500/50 text-red-300 hover:bg-red-500/10'
            : 'border-emerald-500/50 text-emerald-300 hover:bg-emerald-500/10'"
          :disabled="togglingOpen"
          :aria-busy="togglingOpen"
          :aria-label="togglingOpen ? t('common.loading') : (manualOpen ? t('ownerHome.closeNow') : t('ownerHome.openNow'))"
          :aria-pressed="manualOpen"
          @click="toggleOpen"
        >
          <svg v-if="togglingOpen" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
          {{ togglingOpen ? t("common.loading") : (manualOpen ? t("ownerHome.closeNow") : t("ownerHome.openNow")) }}
        </button>
      </div>


      <template v-if="!isMenuOnly">
      <!-- Today's snapshot — realized figures from the /owner/dashboard/ aggregate ─ -->
      <!-- Skeleton until the aggregate loads, so we never flash a stale/zero figure -->
      <div v-if="revenueSummaryLoading" class="grid grid-cols-2 gap-px overflow-hidden rounded-2xl border border-slate-800 bg-slate-800/70 sm:grid-cols-4" aria-hidden="true">
        <div v-for="i in 4" :key="i" class="animate-pulse space-y-2.5 bg-slate-950/60 px-4 py-3.5">
          <div class="h-2.5 w-16 rounded bg-slate-700/60" />
          <div class="h-7 w-20 rounded-lg bg-slate-700/40" />
        </div>
      </div>

      <!-- B-03: a failed /owner/dashboard/ shows Retry instead of a false
           0 / MAD 0 day (same tileError button as the ratings/reservations
           tiles). The v-else strip below is unchanged, so a genuinely empty
           day still renders exactly as before. -->
      <button
        v-else-if="revenueSummaryError"
        type="button"
        class="flex w-full items-center gap-2.5 rounded-2xl border border-red-500/25 bg-red-500/5 px-4 py-3 text-start transition hover:bg-red-500/10"
        @click="fetchDashboardSummary"
      >
        <AppIcon name="info" class="h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
        <span class="text-xs font-semibold text-red-300">{{ t('ownerHome.tileError') }}</span>
      </button>

      <!-- Today's snapshot — unified stat strip with hairline dividers -->
      <div v-else class="grid grid-cols-2 gap-px overflow-hidden rounded-2xl border border-slate-800 bg-slate-800/70 sm:grid-cols-4" role="region" :aria-label="t('ownerHome.todayOrders')">
        <!-- Today's orders -->
        <div class="space-y-1.5 bg-slate-950/60 px-4 py-3.5">
          <p class="ui-stat-label">{{ t("ownerHome.todayOrders") }}</p>
          <div class="flex items-end gap-1.5">
            <p class="ui-stat-value text-slate-100">{{ todayStats.count }}</p>
            <span
              v-if="yesterdayStats.count > 0"
              class="mb-1.5 text-[10px] tabular-nums"
              :class="todayStats.count >= yesterdayStats.count ? 'text-emerald-500' : 'text-slate-500'"
            >{{ todayStats.count >= yesterdayStats.count ? '+' : '' }}{{ todayStats.count - yesterdayStats.count }}</span>
          </div>
        </div>

        <!-- Today's revenue -->
        <div class="space-y-1.5 bg-slate-950/60 px-4 py-3.5">
          <p class="ui-stat-label">{{ t("ownerHome.todayRevenue") }}</p>
          <div class="flex items-end gap-1.5">
            <p class="ui-stat-value text-[var(--color-secondary)]">{{ todayStats.revenue }}</p>
            <span
              v-if="yesterdayStats.revenue > 0"
              class="mb-1.5 text-[10px] tabular-nums"
              :class="todayStats.revenueRaw >= yesterdayStats.revenue ? 'text-emerald-500' : 'text-slate-500'"
            >{{ todayStats.revenueRaw >= yesterdayStats.revenue ? '+' : '' }}{{ Math.round((todayStats.revenueRaw - yesterdayStats.revenue) / yesterdayStats.revenue * 100) }}%</span>
          </div>
          <p v-if="todayStats.cashLabel !== null" class="text-[10px] tabular-nums text-slate-400">{{ t("ownerHome.todayCashCollected") }} {{ todayStats.cashLabel }}<span v-if="todayStats.walletLabel !== null"> · {{ t("ownerHome.todayWalletCollected") }} {{ todayStats.walletLabel }}</span></p>
        </div>

        <!-- Avg ticket today -->
        <div class="space-y-1.5 bg-slate-950/60 px-4 py-3.5">
          <p class="ui-stat-label">{{ t("ownerHome.kpiAvgTicket") }}</p>
          <p class="ui-stat-value text-slate-100">{{ avgTicketLabel }}</p>
        </div>

        <!-- Pending orders — tinted + clickable when there's a queue -->
        <RouterLink
          v-if="todayStats.pending > 0"
          :to="{ name: 'owner-orders' }"
          class="group space-y-1.5 bg-amber-500/10 px-4 py-3.5 transition-colors hover:bg-amber-500/18 focus-visible:outline-none focus-visible:ring-inset focus-visible:ring-2 focus-visible:ring-amber-400/50"
          :aria-label="`${t('ownerOrders.todayPending')}: ${todayStats.pending}`"
        >
          <p class="ui-stat-label flex items-center gap-1">
            {{ t("ownerOrders.todayPending") }}
            <AppIcon name="chevronRight" class="h-3 w-3 shrink-0 opacity-0 transition-opacity group-hover:opacity-60 rtl:scale-x-[-1]" aria-hidden="true" />
          </p>
          <p class="ui-stat-value text-amber-400">{{ todayStats.pending }}</p>
          <p v-if="oldestPendingMinutes !== null" class="mt-0.5 text-[10px] tabular-nums text-amber-300/60">
            {{ t('ownerHome.oldestPending', { min: oldestPendingMinutes }) }}
          </p>
        </RouterLink>
        <div v-else class="space-y-1 bg-slate-950/60 px-4 py-3.5">
          <p class="ui-stat-label">{{ t("ownerOrders.todayPending") }}</p>
          <p class="ui-stat-value text-slate-100">0</p>
          <p class="text-[10px] text-emerald-400/70">{{ t("ownerHome.allClear") }}</p>
        </div>
      </div>

      </template>

      <!-- 4 primary cards max (deriveOwnerHome): the daily doors.
           Everything else is grouped below, collapsed unless it
           needs the owner today. -->
      <nav class="grid grid-cols-2 gap-2" :aria-label="t('ownerHome.simplePrimaryLabel')" data-testid="owner-home-primary">
        <RouterLink
          v-for="card in primaryCards"
          :key="card.key"
          :to="card.to"
          class="ui-press relative flex min-h-[64px] items-center gap-2.5 rounded-2xl border border-slate-800 bg-slate-950/40 px-3.5 py-3 text-sm font-semibold text-slate-100 transition hover:border-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50"
          :data-testid="`owner-home-card-${card.key}`"
        >
          <AppIcon :name="card.icon" class="h-5 w-5 shrink-0 text-[var(--color-secondary)]" aria-hidden="true" />
          <span class="min-w-0">{{ card.label }}</span>
          <span
            v-if="card.badge > 0"
            class="absolute end-2 top-2 rounded-full bg-amber-500 px-1.5 py-0.5 text-[10px] font-bold text-black tabular-nums"
            aria-hidden="true"
          >{{ card.badge }}</span>
        </RouterLink>
      </nav>
    </article>

    <!-- ── LIVE ORDERS: from order store ───────────────────────────────────── -->
    <article v-if="!isMenuOnly" class="ui-command-deck ui-reveal space-y-4 p-4 sm:p-5" style="--ui-delay: 80ms">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="space-y-0.5">
          <p class="ui-kicker">{{ t("ownerHome.kicker") }}</p>
          <h2 class="inline-flex items-center gap-2 text-base font-semibold tracking-tight text-white">
            <AppIcon name="cart" class="owner-home-section-icon" aria-hidden="true" />
            <span>{{ t("ownerHome.liveOrders") }}</span>
            <span v-if="order.ordersLoading" class="ui-live-dot ms-0.5 bg-slate-500" aria-hidden="true" />
          </h2>
        </div>
        <RouterLink :to="{ name: 'owner-orders' }" class="ui-btn-outline px-3 py-1.5 text-xs">
          {{ t("ownerHome.viewAllOrders") }}
        </RouterLink>
      </div>

      <!-- New-order flash banner -->
      <Transition name="ui-fade">
        <div
          v-if="newOrderFlash"
          class="flex items-center gap-2.5 rounded-xl border border-amber-500/50 bg-amber-500/12 px-4 py-2.5"
          role="alert"
          aria-live="assertive"
        >
          <span class="relative inline-flex shrink-0" aria-hidden="true">
            <span class="animate-ping absolute inline-flex h-2 w-2 rounded-full bg-amber-400 opacity-70" />
            <span class="relative inline-flex h-2 w-2 rounded-full bg-amber-400" />
          </span>
          <p class="flex-1 text-sm font-semibold text-amber-200">{{ t('ownerHome.newOrderArrived') }}</p>
          <RouterLink :to="{ name: 'owner-orders' }" class="text-xs font-semibold text-amber-300 underline hover:no-underline">{{ t('ownerHome.viewAllOrders') }}</RouterLink>
          <button type="button" class="shrink-0 rounded-full px-2 py-0.5 text-sm font-semibold text-amber-300/80 hover:bg-amber-500/20 hover:text-amber-200" :aria-label="t('common.dismiss')" @click="newOrderFlash = false">✕</button>
        </div>
      </Transition>

      <!-- Status summary chips -->
      <div class="flex flex-wrap gap-2" aria-live="polite" aria-atomic="true">
        <div
          class="flex items-center gap-2.5 rounded-2xl border px-3.5 py-2.5 transition-colors"
          :class="pendingOrders.length ? 'border-amber-500/60 bg-amber-500/10' : 'border-slate-700 bg-slate-900/40'"
        >
          <span class="text-xl font-bold tabular-nums" :class="pendingOrders.length ? 'text-amber-300' : 'text-slate-400'">{{ pendingOrders.length }}</span>
          <span class="text-xs font-medium" :class="pendingOrders.length ? 'text-amber-200' : 'text-slate-500'">{{ t("ownerOrders.statusPending") }}</span>
          <span v-if="pendingOrders.length" class="ui-live-dot bg-amber-400" aria-hidden="true" />
        </div>
        <div class="flex items-center gap-2.5 rounded-2xl border border-slate-700 bg-slate-900/40 px-3.5 py-2.5">
          <span class="text-xl font-bold tabular-nums text-slate-300">{{ activeOrders.length }}</span>
          <span class="text-xs font-medium text-slate-500">{{ t("ownerHome.inProgress") }}</span>
        </div>
        <div
          v-if="!pendingOrders.length && !activeOrders.length && recentOrders.length"
          class="flex items-center gap-2 rounded-2xl border border-emerald-500/30 bg-emerald-500/8 px-3.5 py-2.5"
        >
          <AppIcon name="check" class="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
          <span class="text-xs font-medium text-emerald-300/70">{{ t("ownerHome.allClear") }}</span>
        </div>
      </div>

      <!-- Upcoming / advance orders strip — scheduled or near-due pre-orders so a
           pre-ordered lunch isn't invisible until it's late. -->
      <div v-if="upcoming.length" class="space-y-2">
        <p class="ui-kicker inline-flex items-center gap-1.5">
          <span aria-hidden="true">🗓️</span>{{ t("ownerHome.upcomingTitle") }}
        </p>
        <div
          v-for="o in upcoming"
          :key="o.id"
          class="flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5 text-xs transition-colors"
          :class="upcomingMinutes(o) <= 0
            ? 'border-violet-500/50 bg-violet-500/10'
            : 'border-slate-700 bg-slate-950/40'"
        >
          <div class="flex min-w-0 items-center gap-2.5">
            <span class="font-mono font-bold tabular-nums text-slate-100">{{ o.order_number }}</span>
            <span v-if="o.fulfillment_type" class="hidden text-slate-400 sm:inline">{{ fulfillmentLabel(o) }}</span>
            <span
              class="rounded-full px-2 py-0.5 text-[10px] font-bold"
              :class="upcomingMinutes(o) <= 0
                ? 'bg-violet-500/25 text-violet-200'
                : upcomingMinutes(o) <= 30
                  ? 'bg-amber-500/20 text-amber-300'
                  : 'bg-slate-700/70 text-slate-300'"
            >
              <span aria-hidden="true">⏱</span>
              {{ upcomingMinutes(o) <= 0
                ? t('ownerHome.upcomingDueNow')
                : t('ownerHome.upcomingFiresIn', { min: upcomingMinutes(o) }) }}
            </span>
          </div>
          <button
            v-if="o.status === 'scheduled'"
            type="button"
            class="ui-press shrink-0 rounded-full border border-[var(--color-secondary)]/50 bg-[var(--color-secondary)]/10 px-3 py-1 text-[11px] font-semibold text-[var(--color-secondary)] transition-colors hover:bg-[var(--color-secondary)]/20 disabled:opacity-50"
            :disabled="releasingId === o.id"
            @click="releaseUpcoming(o)"
          >
            {{ releasingId === o.id ? t('common.loading') : t('ownerHome.upcomingStartNow') }}
          </button>
        </div>
      </div>

      <!-- Recent orders list -->
      <div v-if="recentOrders.length" class="space-y-2">
        <p class="ui-kicker">{{ t("ownerHome.recentOrdersList") }}</p>
        <RouterLink
          v-for="(o, index) in recentOrders"
          :key="o.id"
          :to="{ name: 'owner-orders', query: { q: o.order_number } }"
          class="ui-reveal flex items-center justify-between gap-3 rounded-xl border bg-slate-950/40 px-3.5 py-2.5 text-xs transition-colors hover:bg-slate-900/60"
          :class="isUrgentOrder(o)
            ? 'border-red-500/50 bg-red-500/5 hover:border-red-500/70'
            : ['pending','confirmed','preparing','ready'].includes(o.status)
              ? 'border-slate-700 hover:border-slate-600'
              : 'border-slate-800 hover:border-slate-700'"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
          :title="isUrgentOrder(o) ? t('ownerHome.orderUrgentTitle', { min: Math.round((Date.now() - new Date(o.created_at).getTime()) / 60000) }) : undefined"
        >
          <div class="flex min-w-0 items-center gap-2.5">
            <span class="font-mono font-bold tabular-nums" :class="isUrgentOrder(o) ? 'text-red-300' : 'text-slate-100'">{{ o.order_number }}</span>
            <span class="rounded-full px-2 py-0.5 font-semibold" :class="orderStatusClass(o.status)">{{ orderStatusLabel(o.status) }}</span>
            <span v-if="o.fulfillment_type" class="hidden text-slate-400 sm:inline">{{ fulfillmentLabel(o) }}</span>
            <!-- Urgency dot — shown when order is overdue -->
            <span v-if="isUrgentOrder(o)" class="ui-live-dot bg-red-400" aria-hidden="true" />
          </div>
          <div class="flex shrink-0 items-center gap-3 tabular-nums">
            <span class="font-semibold text-[var(--color-secondary)]">{{ formatOrderTotal(o) }}</span>
            <span :class="isUrgentOrder(o) ? 'font-semibold text-red-400' : 'text-slate-500'">{{ formatTimeAgo(o.created_at) }}</span>
          </div>
        </RouterLink>
      </div>
      <div v-else-if="!order.ordersLoading" class="ui-empty-state text-center space-y-2.5">
        <p class="text-sm font-semibold text-slate-100">{{ t("ownerHome.noOrdersYet") }}</p>
        <p class="text-xs text-slate-500">{{ t("ownerHome.openToggleHint") }}</p>
        <!-- Heavy24 D: sharing before publish sends the first client
             to a dead menu; until published the next step is setup. -->
        <button
          v-if="published"
          class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/60 bg-slate-800/50 px-3 py-1.5 text-xs font-medium text-slate-300 transition hover:border-slate-600 hover:text-slate-100"
          @click="copyMenuUrl"
        >
          <AppIcon name="link" class="h-3 w-3 shrink-0" aria-hidden="true" />
          {{ copied ? t("ownerHome.menuUrlCopied") : t("ownerHome.noOrdersShareHint") }}
        </button>
        <RouterLink
          v-else
          :to="{ name: 'onboarding' }"
          class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/60 bg-slate-800/50 px-3 py-1.5 text-xs font-medium text-slate-300 transition hover:border-slate-600 hover:text-slate-100"
        >
          {{ t("ownerHome.setupContinue") }}
        </RouterLink>
      </div>
    </article>


    <!-- Grouped secondary: operations. Collapsed unless auto-surfaced
         (something inside needs the owner today). Routes preserved. -->
    <details
      v-if="!isMenuOnly"
      class="ui-command-deck ui-reveal p-4 sm:p-5"
      :open="homeGroup('operations').autoOpen || undefined"
      data-testid="owner-home-group-operations"
    >
      <summary class="flex min-h-[44px] cursor-pointer list-none items-center justify-between gap-3 text-base font-semibold text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50">
        <span>{{ t('ownerLayout.groupOperations') }}</span>
          <span v-if="soldOutCount > 0" class="rounded-full bg-amber-500 px-1.5 py-0.5 text-[10px] font-bold text-black tabular-nums" aria-hidden="true">{{ soldOutCount }}</span>
      </summary>
      <div class="mt-3 space-y-3">
      <!-- Quick operational toggles — accepting delivery + menu availability ──── -->
      <div class="grid gap-2 sm:grid-cols-2">
        <!-- Accepting delivery orders -->
        <div class="flex items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-950/40 px-3.5 py-2.5">
          <div class="min-w-0 leading-snug">
            <p class="text-xs font-semibold" :class="acceptingDelivery ? 'text-emerald-200' : 'text-amber-300'" aria-live="polite">
              {{ acceptingDelivery ? t("ownerHome.acceptingDelivery") : t("ownerHome.deliveryPaused") }}
            </p>
            <p class="text-[11px] text-slate-500">{{ t("ownerHome.deliveryToggleHint") }}</p>
          </div>
          <button
            class="ui-touch-target inline-flex shrink-0 items-center gap-1 rounded-full border px-3 py-1 text-[11px] font-semibold transition-colors disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
            :class="acceptingDelivery ? 'border-amber-500/50 text-amber-300 hover:bg-amber-500/10' : 'border-emerald-500/50 text-emerald-300 hover:bg-emerald-500/10'"
            :disabled="togglingDelivery"
            :aria-busy="togglingDelivery"
            :aria-pressed="acceptingDelivery"
            @click="toggleDelivery"
          >
            <svg v-if="togglingDelivery" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ togglingDelivery ? t('common.loading') : (acceptingDelivery ? t("ownerHome.pauseDelivery") : t("ownerHome.resumeDelivery")) }}
          </button>
        </div>
        <!-- Menu availability -->
        <div class="flex items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-950/40 px-3.5 py-2.5">
          <div class="min-w-0 leading-snug">
            <p class="text-xs font-semibold" :class="menuActive ? 'text-emerald-200' : 'text-amber-300'" aria-live="polite">
              {{ menuActive ? t("ownerHome.menuActive") : t("ownerHome.menuDisabled") }}
            </p>
            <p class="text-[11px] text-slate-500">{{ t("ownerHome.menuToggleHint") }}</p>
          </div>
          <button
            class="ui-touch-target inline-flex shrink-0 items-center gap-1 rounded-full border px-3 py-1 text-[11px] font-semibold transition-colors disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
            :class="menuActive ? 'border-amber-500/50 text-amber-300 hover:bg-amber-500/10' : 'border-emerald-500/50 text-emerald-300 hover:bg-emerald-500/10'"
            :disabled="togglingMenu"
            :aria-busy="togglingMenu"
            :aria-pressed="menuActive"
            @click="toggleMenu"
          >
            <svg v-if="togglingMenu" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ togglingMenu ? t('common.loading') : (menuActive ? t("ownerHome.disableMenu") : t("ownerHome.enableMenu")) }}
          </button>
        </div>
      </div>

      <!-- Busy mode: snooze new orders (timed auto-resume) + slow-the-kitchen quote bump -->
      <BusyModeControl />

      <!-- Cash drawer card (P0 truth 31 Dec: rendered for every full_pos
           tenant once /current/ returns, including a fresh tenant with no
           session yet; hidden only off-plan or when the fetch fails). -->
      <div
        v-if="drawerLoaded && !tenant.isOnlineOrdering"
        class="space-y-3 rounded-2xl border px-4 py-3 transition-colors"
        :class="drawerOpen
          ? 'border-emerald-500/30 bg-emerald-500/5'
          : 'border-slate-700/50 bg-slate-950/30'"
        role="region"
        :aria-label="t('cashDrawer.cardTitle')"
      >
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 space-y-0.5">
          <p class="text-xs font-semibold" :class="drawerOpen ? 'text-emerald-200' : 'text-slate-400'">
            {{ drawerOpen ? t('cashDrawer.statusOpen') : t('cashDrawer.statusClosed') }}
          </p>
          <p v-if="drawerOpen && drawerSession" class="text-[11px] text-slate-500 tabular-nums">
            {{ t('cashDrawer.openingFloat') }}: {{ fmtDrawerMoney(drawerSession.opening_float) }}
          </p>
          <p v-else-if="!drawerOpen" class="text-[11px] text-slate-600">
            {{ t('cashDrawer.noSession') }}
          </p>
        </div>
        <div class="flex shrink-0 items-center gap-2">
          <RouterLink
            :to="{ name: 'owner-z-report' }"
            class="ui-btn-outline ui-press inline-flex items-center gap-1 px-3 py-1 text-[11px] font-semibold transition-colors"
          >
            {{ t('zReport.navLabel') }}
          </RouterLink>
          <button
            v-if="!drawerOpen"
            type="button"
            class="ui-touch-target inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-500/50 px-3 py-1 text-[11px] font-semibold text-emerald-300 transition-colors hover:bg-emerald-500/10 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
            :disabled="openingDrawer"
            @click="handleOpenDrawer"
          >
            <svg v-if="openingDrawer" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ openingDrawer ? t('common.loading') : t('cashDrawer.openDrawer') }}
          </button>
        </div>
        </div>
        <!-- B-02: opening float is entered here (was hardcoded "0.00" in the
             POST). Prefilled with the last session's float; the hint shows the
             recommended float (same source — see recommendedFloat). -->
        <div v-if="!drawerOpen" class="space-y-1 border-t border-slate-800/70 pt-3">
          <label for="drawer-opening-float" class="block text-xs font-semibold text-slate-400">{{ t('cashDrawer.openingFloat') }}</label>
          <input
            id="drawer-opening-float"
            v-model="openingFloatInput"
            type="number"
            min="0"
            step="0.01"
            inputmode="decimal"
            :aria-label="t('cashDrawer.openingFloat')"
            :disabled="openingDrawer"
            class="ui-input w-40 text-sm tabular-nums"
            @keyup.enter="handleOpenDrawer"
          />
          <p v-if="recommendedFloat !== null" class="text-[11px] text-slate-500 tabular-nums">{{ t('cashDrawer.recommendedFloatHint', { amount: fmtDrawerMoney(recommendedFloat) }) }}</p>
        </div>
        <!-- Heavy26 B: pay-in / pay-out against the open session (was
             API-only). Bound idempotency key: an exact retry replays
             server-side, editing the movement mints a fresh key. -->
        <div v-if="drawerOpen" class="space-y-2 border-t border-slate-800/70 pt-3">
          <div class="flex flex-wrap items-end gap-2">
            <div class="flex overflow-hidden rounded-full border border-slate-700" role="group" :aria-label="t('cashDrawer.transactions')">
              <button
                type="button"
                class="ui-touch-target px-3 py-1 text-[11px] font-semibold transition-colors"
                :class="movementKind === 'pay_in' ? 'bg-emerald-500/20 text-emerald-200' : 'text-slate-400'"
                :aria-pressed="movementKind === 'pay_in'"
                :disabled="recordingMovement"
                @click="movementKind = 'pay_in'"
              >{{ t('cashDrawer.payIn') }}</button>
              <button
                type="button"
                class="ui-touch-target px-3 py-1 text-[11px] font-semibold transition-colors"
                :class="movementKind === 'pay_out' ? 'bg-rose-500/20 text-rose-200' : 'text-slate-400'"
                :aria-pressed="movementKind === 'pay_out'"
                :disabled="recordingMovement"
                @click="movementKind = 'pay_out'"
              >{{ t('cashDrawer.payOut') }}</button>
            </div>
            <div class="space-y-1">
              <label for="drawer-movement-amount" class="block text-xs font-semibold text-slate-400">{{ t('cashDrawer.amount') }}</label>
              <input
                id="drawer-movement-amount"
                v-model="movementAmount"
                type="number"
                min="0"
                step="0.01"
                inputmode="decimal"
                :aria-label="t('cashDrawer.amount')"
                :disabled="recordingMovement"
                class="ui-input w-28 text-sm tabular-nums"
                @keyup.enter="handleRecordMovement"
              />
            </div>
            <div class="min-w-40 flex-1 space-y-1">
              <label for="drawer-movement-reason" class="block text-xs font-semibold text-slate-400">{{ t('cashDrawer.reason') }}</label>
              <input
                id="drawer-movement-reason"
                v-model="movementReason"
                type="text"
                maxlength="200"
                :placeholder="t('cashDrawer.reasonPlaceholder')"
                :aria-label="t('cashDrawer.reason')"
                :disabled="recordingMovement"
                class="ui-input w-full text-sm"
                @keyup.enter="handleRecordMovement"
              />
            </div>
            <button
              type="button"
              class="ui-touch-target inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-500/50 px-3 py-1 text-[11px] font-semibold text-emerald-300 transition-colors hover:bg-emerald-500/10 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
              :disabled="recordingMovement"
              @click="handleRecordMovement"
            >
              <svg v-if="recordingMovement" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
              {{ recordingMovement ? t('common.loading') : t('cashDrawer.recordMovement') }}
            </button>
          </div>
          <ul v-if="drawerTransactions.length" class="space-y-1" :aria-label="t('cashDrawer.transactions')">
            <li
              v-for="tx in drawerTransactions.slice(-5).reverse()"
              :key="tx.id"
              class="flex items-center justify-between gap-3 text-[11px] text-slate-500"
            >
              <span class="min-w-0 truncate">
                {{ tx.kind === 'pay_in' ? t('cashDrawer.payIn') : t('cashDrawer.payOut') }}
                <span v-if="tx.reason">- {{ tx.reason }}</span>
              </span>
              <span class="shrink-0 tabular-nums" :class="tx.kind === 'pay_in' ? 'text-emerald-300' : 'text-rose-300'">
                {{ tx.kind === 'pay_in' ? '+' : '-' }}{{ fmtDrawerMoney(tx.amount) }}
              </span>
            </li>
          </ul>
        </div>
      </div>

      <!-- Alerts strip — shown below KPIs, above ratings -->
      <OwnerDashboardAlerts
        :sold-out-count="soldOutCount"
        :ratings-summary="ratingsSummary"
        @reset-complete="soldOutCount = 0"
      />

      <!-- Dish availability — pre-seeded with data from readiness to skip double-fetch -->
      <OwnerDashboardDishPanel
        ref="dishPanelRef"
        :initial-sold-out-count="soldOutCount"
        :preloaded-dishes="preloadedDishesData"
      />

      </div>
    </details>

    <!-- Grouped secondary: insights. Collapsed unless auto-surfaced
         (something inside needs the owner today). Routes preserved. -->
    <details
      v-if="!isMenuOnly"
      class="ui-command-deck ui-reveal p-4 sm:p-5"
      :open="homeGroup('insights').autoOpen || undefined"
      data-testid="owner-home-group-insights"
    >
      <summary class="flex min-h-[44px] cursor-pointer list-none items-center justify-between gap-3 text-base font-semibold text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50">
        <span>{{ t('ownerLayout.groupReports') }}</span>
          <span v-if="todayReservationsNew > 0" class="rounded-full bg-amber-500 px-1.5 py-0.5 text-[10px] font-bold text-black tabular-nums" aria-hidden="true">{{ todayReservationsNew }}</span>
      </summary>
      <div class="mt-3 space-y-3">
      <!-- Marketplace commission (D-10) — the dashboard aggregate already
           ships revenue_summary.marketplace / .statement on every load; render
           them instead of throwing them away. 7-day window (days=7 fetch). -->
      <!-- P0 truth: no marketplace orders in window = no block of zeros. -->
      <div v-if="marketplaceStats && marketplaceStats.order_count > 0" class="rounded-2xl border border-slate-800 bg-slate-950/40 px-4 py-3 space-y-2">
        <div class="flex items-center justify-between gap-2">
          <p class="ui-stat-label">{{ t('ownerHome.marketplaceTitle') }}</p>
          <span class="text-[11px] text-slate-500">{{ t('ownerHome.marketplacePeriod') }}</span>
        </div>
        <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div>
            <p class="text-[11px] text-slate-500">{{ t('ownerHome.marketplaceOrders') }}</p>
            <p class="text-base font-semibold tabular-nums text-slate-100">{{ marketplaceStats.order_count }}</p>
          </div>
          <div>
            <p class="text-[11px] text-slate-500">{{ t('ownerHome.marketplaceRevenue') }}</p>
            <p class="text-base font-semibold tabular-nums text-slate-100">{{ fmtMarketplaceMoney(marketplaceStats.revenue) }}</p>
          </div>
          <div>
            <p class="text-[11px] text-slate-500">{{ t('ownerHome.marketplaceCommission') }}</p>
            <p class="text-base font-semibold tabular-nums text-slate-100">{{ fmtMarketplaceMoney(marketplaceStats.commission_total) }}</p>
            <p class="text-xs text-slate-500">{{ t('ownerHome.marketplaceCaptured') }}: {{ fmtMarketplaceMoney(marketplaceStats.commission_captured) }}</p>
            <p class="text-xs text-slate-500">{{ t('ownerHome.marketplaceSettled') }}: {{ fmtMarketplaceMoney(marketplaceStats.commission_settled) }}</p>
          </div>
          <div>
            <p class="text-[11px] text-slate-500">{{ t('ownerHome.marketplaceNet') }}</p>
            <p class="text-base font-semibold tabular-nums text-slate-100">{{ fmtMarketplaceMoney(marketplaceNet) }}</p>
          </div>
        </div>
      </div>

      <!-- Daily revenue goal -->
      <div v-if="goalValue > 0 || editingGoal" class="rounded-2xl border border-slate-800 bg-slate-950/40 px-4 py-3 space-y-2">
        <div class="flex items-center justify-between gap-2">
          <p class="ui-stat-label">{{ t('ownerHome.goalTitle') }}</p>
          <button
            class="text-[11px] font-medium text-slate-500 hover:text-slate-300 transition-colors disabled:opacity-50"
            :disabled="savingGoal" @click="editingGoal ? cancelGoalEdit() : startGoalEdit()"
          >{{ editingGoal ? t('common.cancel') : t('ownerHome.goalEdit') }}</button>
        </div>
        <template v-if="!editingGoal">
          <div class="relative h-2 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              class="h-full rounded-full transition-all duration-700"
              :class="goalProgress >= 100 ? 'bg-emerald-500' : 'bg-[var(--color-secondary)]'"
              :style="{ width: Math.min(100, goalProgress) + '%' }"
            />
          </div>
          <div class="flex items-center justify-between text-[11px]">
            <span class="text-slate-400 tabular-nums">{{ todayStats.revenue }}</span>
            <span class="font-bold tabular-nums" :class="goalProgress >= 100 ? 'text-emerald-400' : 'text-slate-400'">
              {{ goalProgress >= 100 ? t('ownerHome.goalReached') : `${Math.round(goalProgress)}%` }}
            </span>
            <span class="text-slate-500 tabular-nums">{{ goalFormattedTarget }}</span>
          </div>
        </template>
        <div v-else class="flex items-center gap-2">
          <input
            v-model.number="goalInput"
            type="number"
            min="0"
            :aria-label="t('ownerHome.goalTitle')"
            step="100"
            :placeholder="t('ownerHome.goalPlaceholder')"
            class="ui-input flex-1 min-w-0 text-sm"
            :disabled="savingGoal"
            :aria-invalid="goalError ? 'true' : undefined"
            :aria-describedby="goalError ? 'owner-home-goal-error' : undefined"
            @input="goalError = ''"
            @keyup.enter="saveGoal"
          />
          <button class="ui-btn-primary shrink-0 px-3 py-2 text-xs" :disabled="savingGoal" @click="saveGoal">
            <svg v-if="savingGoal" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            <span v-else>{{ t('common.save') }}</span>
          </button>
          <button v-if="goalValue > 0" class="shrink-0 text-[11px] text-red-400/80 hover:text-red-400 transition-colors disabled:opacity-50" :disabled="savingGoal" @click="clearGoal">{{ t('ownerHome.goalClear') }}</button>
        </div>
        <p v-if="editingGoal && goalError" id="owner-home-goal-error" class="text-xs text-red-300" role="alert">{{ goalError }}</p>
      </div>
      <button
        v-else
        class="flex w-full items-center justify-between gap-3 rounded-2xl border border-dashed border-slate-800 bg-transparent px-4 py-2.5 text-start transition hover:border-slate-700 ui-press"
        @click="startGoalEdit"
      >
        <span class="text-xs text-slate-600">{{ t('ownerHome.goalNone') }}</span>
        <span class="shrink-0 text-xs font-semibold text-[var(--color-secondary)]/70 hover:text-[var(--color-secondary)]">{{ t('ownerHome.goalSet') }}</span>
      </button>

      <!-- Ratings strip — a passive metric, kept below the operational controls -->
      <template v-if="ratingsSummary">
        <RouterLink
          v-if="ratingsSummary.count > 0"
          :to="{ name: 'owner-ratings' }"
          class="ui-surface-lift flex items-center justify-between gap-3 rounded-2xl border border-amber-500/20 bg-amber-500/5 px-4 py-3 transition hover:border-amber-500/35 hover:bg-amber-500/8 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50"
          :aria-label="t('ownerHome.viewAllRatings')"
        >
          <div class="flex items-center gap-3">
            <span class="text-amber-400 text-xl leading-none" aria-hidden="true">★</span>
            <div class="flex items-baseline gap-1.5">
              <span class="text-sm font-bold text-white tabular-nums">{{ ratingsSummary.average !== null ? ratingsSummary.average.toFixed(1) : "—" }}</span>
              <span class="text-xs text-slate-500">/ 5 · {{ ratingsSummary.count }} {{ t("ownerHome.avgRating").toLowerCase() }}</span>
            </div>
          </div>
          <span class="flex items-center gap-1 text-xs font-semibold text-amber-400/80">
            {{ t("ownerHome.viewAllRatings") }}
            <AppIcon name="chevronRight" class="h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
          </span>
        </RouterLink>
        <div v-else class="flex items-center gap-2.5 rounded-2xl border border-slate-800 bg-slate-950/30 px-4 py-3">
          <span class="text-sm text-slate-700" aria-hidden="true">★</span>
          <span class="text-xs text-slate-600">{{ t("ownerHome.noRatingsYet") }}</span>
        </div>
      </template>
      <button
        v-else-if="ratingsError"
        type="button"
        class="flex w-full items-center gap-2.5 rounded-2xl border border-red-500/25 bg-red-500/5 px-4 py-3 text-start transition hover:bg-red-500/10"
        @click="fetchRatings"
      >
        <AppIcon name="info" class="h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
        <span class="text-xs font-semibold text-red-300">{{ t('ownerHome.tileError') }}</span>
      </button>
      <div v-else class="h-11 animate-pulse rounded-2xl bg-slate-800/30" aria-hidden="true" />

      <!-- Today's reservations — lazy-fetched after ratings ───────────────── -->
      <RouterLink
        v-if="todayReservations !== null"
        :to="{ name: 'owner-reservations' }"
        class="ui-surface-lift flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50"
        :class="todayReservations > 0 ? 'border-sky-500/25 bg-sky-500/5 hover:border-sky-500/40 hover:bg-sky-500/8' : 'border-slate-700/60 bg-slate-950/30 hover:border-slate-600'"
        :aria-label="`${t('ownerHome.todayReservations')}: ${todayReservations}`"
      >
        <div class="flex items-center gap-3">
          <svg
            viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"
            class="h-4 w-4 shrink-0 flex-none"
            :class="todayReservations > 0 ? 'text-sky-400' : 'text-slate-600'"
            aria-hidden="true"
          >
            <rect x="3" y="4" width="14" height="14" rx="2" />
            <path d="M3 9h14M7 2v4M13 2v4" />
          </svg>
          <div class="flex items-baseline gap-1.5">
            <span class="text-sm font-bold tabular-nums" :class="todayReservations > 0 ? 'text-white' : 'text-slate-400'">{{ todayReservations }}</span>
            <span class="text-xs text-slate-500">{{ t("ownerHome.todayReservations").toLowerCase() }}</span>
          </div>
          <span v-if="todayReservationsNew > 0" class="rounded-full bg-sky-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300">{{ todayReservationsNew }} {{ t("ownerOrders.statusPending").toLowerCase() }}</span>
        </div>
        <span class="flex items-center gap-0.5 text-[11px] font-semibold" :class="todayReservations > 0 ? 'text-sky-400/80' : 'text-slate-600'">
          {{ t("ownerHome.viewReservations") }}
          <AppIcon name="chevronRight" class="h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
        </span>
      </RouterLink>
      <button
        v-else-if="reservationsError"
        type="button"
        class="flex w-full items-center gap-2.5 rounded-2xl border border-red-500/25 bg-red-500/5 px-4 py-3 text-start transition hover:bg-red-500/10"
        @click="fetchTodayReservations"
      >
        <AppIcon name="info" class="h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
        <span class="text-xs font-semibold text-red-300">{{ t('ownerHome.tileError') }}</span>
      </button>
      <div v-else-if="todayReservations === null" class="h-11 animate-pulse rounded-2xl bg-slate-800/30" aria-hidden="true" />

      </div>
    </details>

    <!-- Grouped secondary: more. Collapsed unless auto-surfaced
         (something inside needs the owner today). Routes preserved. -->
    <details
      v-if="!isMenuOnly"
      class="ui-command-deck ui-reveal p-4 sm:p-5"
      :open="homeGroup('more').autoOpen || undefined"
      data-testid="owner-home-group-more"
    >
      <summary class="flex min-h-[44px] cursor-pointer list-none items-center justify-between gap-3 text-base font-semibold text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50">
        <span>{{ t('ownerHome.quickActions') }}</span>
      </summary>
      <div class="mt-3 space-y-3">
      <!-- Quick actions (Analytics lives in the top nav now, so it's not duplicated here) -->
      <div class="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:gap-2.5">
        <RouterLink :to="{ name: 'owner-menu-builder' }" class="ui-btn-primary ui-press col-span-2 w-full gap-2 px-5 py-2.5 text-sm sm:w-auto">
          <AppIcon name="menu" class="owner-home-btn-icon" aria-hidden="true" />
          {{ t("ownerHome.openMenuBuilder") }}
        </RouterLink>
        <RouterLink to="/browse" class="ui-btn-outline ui-press w-full gap-2 px-4 py-2 text-xs sm:w-auto">
          <AppIcon name="eye" class="owner-home-btn-icon" aria-hidden="true" />
          {{ t("ownerLayout.publicPreview") }}
        </RouterLink>
        <button
          class="ui-btn-outline ui-press w-full gap-2 px-4 py-2 text-xs transition-colors sm:w-auto"
          :class="copied ? 'border-emerald-500/50 text-emerald-300' : ''"
          @click="copyMenuUrl"
        >
          <AppIcon :name="copied ? 'check' : 'copy'" class="owner-home-btn-icon" aria-hidden="true" />
          {{ copied ? t("ownerHome.menuUrlCopied") : t("ownerHome.copyPublicUrl") }}
        </button>
        <button class="ui-btn-outline ui-press col-span-2 w-full gap-2 px-4 py-2 text-xs sm:w-auto" @click="manualRefresh">
          <AppIcon name="refresh" class="owner-home-btn-icon" aria-hidden="true" />
          {{ t("common.refresh") }}
        </button>
        <!-- High-frequency daily destinations kept here: Availability, Kitchen,
             Tables & QR, and Z-Report — the three taps an owner reaches for
             every shift. -->
        <button
          class="ui-btn-outline ui-press col-span-2 w-full gap-2 px-4 py-2 text-xs sm:w-auto"
          @click="openAvailabilityPanel"
        >
          <AppIcon name="eye" class="owner-home-btn-icon" aria-hidden="true" />
          {{ t("ownerHome.dishAvailability") }}
        </button>
        <RouterLink v-if="!tenant.isOnlineOrdering" :to="{ name: 'owner-kitchen' }" class="ui-btn-outline ui-press ui-touch-target w-full gap-2 px-4 py-2 text-xs sm:w-auto">
          <AppIcon name="food" class="owner-home-btn-icon" aria-hidden="true" />
          {{ t("ownerLayout.kitchen") }}
        </RouterLink>
        <RouterLink v-if="!tenant.isOnlineOrdering" :to="{ name: 'owner-tables' }" class="ui-btn-outline ui-press ui-touch-target w-full gap-2 px-4 py-2 text-xs sm:w-auto">
          <AppIcon name="table" class="owner-home-btn-icon" aria-hidden="true" />
          {{ t("ownerLayout.tablesQr") }}
        </RouterLink>
        <RouterLink v-if="!tenant.isOnlineOrdering" :to="{ name: 'owner-z-report' }" class="ui-btn-outline ui-press ui-touch-target w-full gap-2 px-4 py-2 text-xs sm:w-auto">
          <AppIcon name="chart" class="owner-home-btn-icon" aria-hidden="true" />
          {{ t("zReport.navLabel") }}
        </RouterLink>
      </div>
    <!-- ── PLAN CARD ────────────────────────────────────────────────────────── -->
    <article class="ui-command-deck ui-reveal p-4 sm:p-5" style="--ui-delay: 160ms">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="space-y-1">
          <p class="ui-kicker">{{ t("ownerHome.planSection") }}</p>
          <h2 class="inline-flex items-center gap-2 text-base font-semibold tracking-tight">
            <AppIcon name="card" class="owner-home-section-icon" aria-hidden="true" />
            <span class="text-white">{{ tenant.entitlements?.tier_name || tenant.meta?.plan?.name || "Basic" }}</span>
          </h2>
        </div>
        <RouterLink :to="{ name: 'owner-profile', query: { tab: 'billing' } }" class="ui-btn-outline px-3 py-1.5 text-xs">
          {{ t("ownerBilling.manageBilling") }}
          <AppIcon name="arrowRight" class="ms-1 inline h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
        </RouterLink>
      </div>
    </article>
      </div>
    </details>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { RouterLink, useRouter } from "vue-router";
import AppIcon from "../components/AppIcon.vue";
import OwnerDashboardAlerts from "../components/OwnerDashboardAlerts.vue";
import OwnerDashboardReadiness from "../components/OwnerDashboardReadiness.vue";
import OwnerDashboardDishPanel from "../components/OwnerDashboardDishPanel.vue";
import OwnerNextAction from "../components/OwnerNextAction.vue";
import BusyModeControl from "../components/BusyModeControl.vue";
import { useI18n } from "../composables/useI18n";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useEscapeDismiss } from "../composables/useFocusTrap";
import { useNowTicker } from "../composables/useNowTicker";
import { upcomingOrders, minutesUntilScheduled } from "../lib/ownerLiveFocus";
import { deriveOwnerHome } from "../lib/ownerHomeSimple";
import { openState } from '../lib/dailyReadiness';
import api from "../lib/api";
import { boundIdempotencyKey } from "../lib/idempotency";
import { formatCurrencyString } from "../lib/intlFormatters";
import { bustCache } from "../lib/staleCache";
import { useOrderStore } from "../stores/order";
import { useTenantStore } from "../stores/tenant";
import { ownerOrderLabelKey } from "../lib/deliveryVocab";
import { useToastStore } from "../stores/toast";

// Explicit name so <KeepAlive :exclude> in OwnerLayout reliably skips this page
// (it polls / has lifecycle cleanup and must mount & unmount normally).
defineOptions({ name: "OwnerHome" });

const tenant = useTenantStore();
const order = useOrderStore();
const toast = useToastStore();
const router = useRouter();
const { t, formatNumber, currentLocale } = useI18n();
const { confirm } = useConfirmModal();

// ── Quick-action: open and scroll to the dish availability panel ──────────────
const dishPanelRef = ref(null);
const openAvailabilityPanel = () => {
  dishPanelRef.value?.openAndScroll();
  nextTick(() => {
    dishPanelRef.value?.$el?.scrollIntoView({ behavior: "smooth", block: "start" });
  });
};

// ── Ref to the deferred readiness component (for manual refresh) ──────────────
const readinessRef = ref(null);

// ── Data from OwnerDashboardReadiness (emitted after its dishes/categories fetch) ─
const soldOutCount = ref(0);
const preloadedDishesData = ref([]); // passed to dish panel to skip a second fetch

const onReadinessLoaded = ({ soldOutCount: n, dishesData }) => {
  soldOutCount.value = n ?? 0;
  if (dishesData) preloadedDishesData.value = dishesData;
};

// ── Simple home: ONE next action + 4 primary cards + grouped rest ──────────
// The readiness card owns the checklist derivation and emits its summary;
// while setup is unsettled its next step IS the one next action, and once
// settled setup disappears and OwnerNextAction (operational) takes over.
const isMenuOnly = computed(() => tenant.isMenuOnlyMode);
const setupNext = ref(null);
const setupSettled = ref(false);
const onChecklist = ({ settled, next }) => {
  setupSettled.value = settled === true;
  setupNext.value = settled ? null : next || null;
};
// todayReservationsNew / drawerOpen / acceptingDelivery / menuActive are
// declared below; this computed only reads them after setup completes.
const simpleHome = computed(() =>
  deriveOwnerHome({
    isMenuOnly: isMenuOnly.value,
    setupSettled: setupSettled.value,
    pendingOrders: order.orders.filter((o) => o.status === "pending").length,
    soldOutCount: soldOutCount.value,
    newReservations: todayReservationsNew.value,
    deliveryPaused: !acceptingDelivery.value,
    menuDisabled: !menuActive.value,
    drawerOpen: drawerOpen.value,
  })
);
const homeGroup = (key) =>
  simpleHome.value.groups.find((g) => g.key === key) || { autoOpen: false, badge: 0 };
const primaryCards = computed(() =>
  simpleHome.value.primaryCards.map((card) => {
    const doors = {
      menu: {
        label: t("ownerHome.openMenuBuilder"),
        icon: "menu",
        to: { name: "owner-menu-builder" },
      },
      orders: {
        label: t("ownerLayout.orders"),
        icon: "receipt",
        to: { name: "owner-orders" },
      },
      whatsapp: {
        label: t("ownerLayout.whatsapp"),
        icon: "chat",
        to: { name: "owner-profile" },
      },
      qr: {
        label: isMenuOnly.value
          ? t("ownerMenuBuilder.qrTitle")
          : t("ownerLayout.tablesQr"),
        icon: "qr",
        to: isMenuOnly.value
          ? { name: "owner-menu-pro", hash: "#menu-pro-qr" }
          : { name: "owner-tables" },
      },
      design: {
        label: t("common.profile"),
        icon: "settings",
        to: { name: "owner-profile", query: { tab: "theme" } },
      },
    };
    return { ...card, ...doors[card.key] };
  })
);

// ── Ratings — fetched independently after first paint ────────────────────────
const ratingsSummary = ref(null); // null = loading, {} = loaded
// Flag a failed fetch instead of faking { count: 0 } (which rendered the "no ratings
// yet" empty tile — indistinguishable from a genuinely rating-less restaurant).
const ratingsError = ref(false);

const fetchRatings = async () => {
  ratingsError.value = false;
  try {
    const { data } = await api.get("/owner/ratings/", { timeout: 5000 });
    ratingsSummary.value = { count: data?.count ?? 0, average: data?.average ?? null };
  } catch {
    ratingsError.value = true;
  }
};

// ── Today's reservations — fetched lazily after ratings ──────────────────────
const todayReservations = ref(null);   // null = loading skeleton
const todayReservationsNew = ref(0);
// Flag a failed fetch instead of showing a real-looking "0" reservations tile.
const reservationsError = ref(false);

const fetchTodayReservations = async () => {
  // B-31: bucket "today" in the TENANT timezone (Contract E), not UTC — the
  // UTC date was off by one near midnight local time. _tenantDayStr is defined
  // below; this runs after setup, so the reference is live. Its no-timezone
  // fallback is the UTC date (R6-26, YYYY-MM-DD) — the guard below stays as a
  // safety net for any non-YYYY-MM-DD value.
  let today = _tenantDayStr(new Date());
  if (!/^\d{4}-\d{2}-\d{2}$/.test(today)) today = new Date().toISOString().slice(0, 10);
  reservationsError.value = false;
  try {
    const { data } = await api.get("/owner/reservations/", {
      params: { booked_for_date: today, page_size: 1 },
      timeout: 5000,
    });
    todayReservations.value = data?.pagination?.total ?? 0;
    todayReservationsNew.value = data?.counts?.new ?? 0;
  } catch {
    reservationsError.value = true;
  }
};

// ── Today's realized revenue — from the /owner/dashboard/ aggregate ───────────
// The active-order store (`order.orders`) only holds NON-terminal orders — a
// COMPLETED order (the normal end state) drops out within ~30s — and includes
// still-PENDING orders that may cancel, so today/yesterday figures derived from
// it decay toward zero through service and disagree with OwnerAnalytics. The
// authoritative source is revenue_summary.daily from GET /owner/dashboard/: a
// per-day, tenant-tz-bucketed series over the billable/committed statuses
// (incl. COMPLETED) — the exact same aggregate OwnerAnalytics reads.
const revenueSummary = ref(null);
const revenueSummaryLoading = ref(true);
// B-03: flag a failed /owner/dashboard/ instead of rendering a real-looking
// zero-revenue day — mirrors ratingsError / reservationsError above.
const revenueSummaryError = ref(false);

const fetchDashboardSummary = async () => {
  revenueSummaryError.value = false;
  revenueSummaryLoading.value = true;
  try {
    // days:7 comfortably spans today + yesterday in any tenant timezone and
    // matches OwnerAnalytics' default period window.
    const { data } = await api.get("/owner/dashboard/", { params: { days: 7 }, timeout: 8000 });
    if (data?.revenue_summary) revenueSummary.value = data.revenue_summary;
  } catch {
    // Leave revenueSummary as-is; the snapshot strip shows the Retry tile
    // instead of the stale/zero figures.
    revenueSummaryError.value = true;
  } finally {
    revenueSummaryLoading.value = false;
  }
};

// ── Profile-derived state ─────────────────────────────────────────────────────
const profile = computed(() => tenant.meta?.profile || {});
const published = computed(() => profile.value?.is_menu_published === true);
const openStateView = computed(() => openState(profile.value));
const isOpen = computed(() => openStateView.value.isOpenNow);
const manualOpen = computed(() => openStateView.value.manualOpen);
const openReasonLine = computed(() => {
  const st = openStateView.value;
  if (st.reason === 'paused' && st.pausedUntil) {
    let time = st.pausedUntil;
    try {
      time = new Intl.DateTimeFormat(currentLocale.value, { hour: '2-digit', minute: '2-digit' })
        .format(new Date(st.pausedUntil));
    } catch { /* keep raw */ }
    return t('dailyReady.openPausedUntil', { time });
  }
  if (st.reason === 'hours') return t('dailyReady.openClosedHours');
  if (st.reason === 'closure') return t('dailyReady.openClosedClosure');
  if (st.reason === 'manual') return t('dailyReady.openClosedManual');
  return t('ownerHome.openToggleHint');
});
const togglingOpen = ref(false);
// Quick operational toggles (owner controls; delivery PRICING is admin-only).
const acceptingDelivery = computed(() => profile.value?.delivery_enabled !== false);
const menuActive = computed(() => profile.value?.is_menu_temporarily_disabled !== true);
const togglingDelivery = ref(false);
const togglingMenu = ref(false);

// ── Daily revenue goal ─────────────────────────────────────────────────────────
const goalInput = ref(0);
const editingGoal = ref(false);
const savingGoal = ref(false);

const goalValue = computed(() => parseFloat(profile.value.daily_revenue_goal || 0) || 0);
const goalCurrency = computed(() => revenueSummary.value?.currency || "MAD");
const goalProgress = computed(() => {
  if (!goalValue.value) return 0;
  return (todayStats.value.revenueRaw / goalValue.value) * 100;
});
const goalFormattedTarget = computed(() => {
  if (!goalValue.value) return "—";
  try {
    return formatNumber(goalValue.value, { style: "currency", currency: goalCurrency.value, maximumFractionDigits: 0 });
  } catch {
    return goalValue.value.toFixed(0);
  }
});

const goalError = ref("");
const startGoalEdit = () => { if (!savingGoal.value) { goalInput.value = goalValue.value || 0; goalError.value = ""; editingGoal.value = true; } };
// Heavy37 A: cancel/clear/Escape while saving closed or raced a
// second POST; Escape was input-subtree only.
const cancelGoalEdit = () => { if (!savingGoal.value) editingGoal.value = false; };
useEscapeDismiss(() => editingGoal.value, () => cancelGoalEdit());
const saveGoal = async () => {
  if (savingGoal.value) return;
  const val = Number(goalInput.value) || null;
  // Heavy38 A: negative goal silently no-oped; name the field error
  // (existing generic amount copy, no new strings).
  if (val !== null && val < 0) { goalError.value = t("walletCharge.invalidAmount"); return; }
  goalError.value = "";
  savingGoal.value = true;
  try {
    await api.patch("/profile/", { daily_revenue_goal: val });
    tenant.mergeProfile({ daily_revenue_goal: val });
    editingGoal.value = false;
    toast.show(t("ownerHome.goalSaved"), "success");
  } catch {
    toast.show(t("ownerHome.goalSaveFailed"), "error");
  } finally {
    savingGoal.value = false;
  }
};
const clearGoal = async () => { if (savingGoal.value) return; goalInput.value = 0; await saveGoal(); };

const canCheckout = computed(() => tenant.entitlements?.can_checkout === true);
const canWhatsapp = computed(() => tenant.entitlements?.can_whatsapp_order === true);
const planModeLabel = computed(() => {
  if (canCheckout.value) return t("ownerHome.checkoutEnabled");
  if (canWhatsapp.value) return t("ownerHome.whatsappEnabled");
  return t("ownerHome.browseOnly");
});

// ── Open/Closed toggle ────────────────────────────────────────────────────────
const toggleOpen = async () => {
  if (togglingOpen.value) return;
  const newValue = !manualOpen.value;
  // Confirm only when taking the storefront offline; resuming needs no confirm.
  if (!newValue) {
    const ok = await confirm({
      title: t("ownerHome.closeStorefrontConfirmTitle"),
      body: t("ownerHome.closeStorefrontConfirmBody"),
      confirmLabel: t("ownerHome.closeNow"),
      danger: true,
    });
    if (!ok) return;
  }
  togglingOpen.value = true;
  try {
    await api.patch("/profile/", { is_open: newValue });
    tenant.mergeProfile({ is_open: newValue });
    bustCache("meta");
    toast.show(newValue ? t("ownerHome.openedToast") : t("ownerHome.closedToast"), newValue ? "success" : "info");
  } catch {
    toast.show(t("ownerHome.toggleFailed"), "error");
  } finally {
    togglingOpen.value = false;
  }
};

// ── Quick toggle: accepting delivery orders (operational; pricing is admin-only) ─
const toggleDelivery = async () => {
  if (togglingDelivery.value) return;
  togglingDelivery.value = true;
  const newValue = !acceptingDelivery.value;
  try {
    await api.patch("/profile/", { delivery_enabled: newValue });
    tenant.mergeProfile({ delivery_enabled: newValue });
    bustCache("meta");
    toast.show(newValue ? t("ownerHome.deliveryResumedToast") : t("ownerHome.deliveryPausedToast"), newValue ? "success" : "info");
  } catch {
    toast.show(t("ownerHome.toggleFailed"), "error");
  } finally {
    togglingDelivery.value = false;
  }
};

// ── Quick toggle: menu active / temporarily disabled ────────────────────────────
const toggleMenu = async () => {
  if (togglingMenu.value) return;
  togglingMenu.value = true;
  const nextActive = !menuActive.value; // store the inverse on is_menu_temporarily_disabled
  try {
    await api.patch("/profile/", { is_menu_temporarily_disabled: !nextActive });
    tenant.mergeProfile({ is_menu_temporarily_disabled: !nextActive });
    bustCache("meta");
    toast.show(nextActive ? t("ownerHome.menuEnabledToast") : t("ownerHome.menuDisabledToast"), nextActive ? "success" : "info");
  } catch {
    toast.show(t("ownerHome.toggleFailed"), "error");
  } finally {
    togglingMenu.value = false;
  }
};

// R6-26: UTC day key — toISOString() is UTC by definition. The NaN guard
// keeps the old toDateString() no-throw property for unparseable input.
const _utcDayStr = (d) => {
  const dt = new Date(d);
  return Number.isNaN(dt.getTime()) ? "" : dt.toISOString().slice(0, 10);
};

// Bucket "today"/"yesterday" by the TENANT's timezone (not the owner's device),
// so the dashboard headline numbers match the orders board — which already uses
// tenant tz (Contract E). Same shape as OwnerOrders._tenantDateStr.
const _tenantDayStr = (d) => {
  const tz = tenant.resolvedMeta?.profile?.timezone;
  // R6-26: a blank (or unparseable) tenant timezone buckets in UTC on the
  // backend, so the frontend must look up the UTC date — not the owner's
  // device-local date — or "today" disagrees near midnight.
  if (!tz) return _utcDayStr(d);
  try {
    return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(d));
  } catch {
    return _utcDayStr(d);
  }
};

// Look up a day's realized figures in the /owner/dashboard/ daily breakdown.
// `_tenantDayStr` yields the same YYYY-MM-DD the backend emits (both bucket in
// the tenant timezone — Contract E), so the date keys line up exactly. A day
// with no billable orders is simply absent → callers fall back to 0.
const _dailyEntry = (dateStr) => (revenueSummary.value?.daily || []).find((d) => d.date === dateStr);

// ── Today's order stats — realized figures from the server aggregate ──────────
// count / revenue / avg-ticket come from revenue_summary.daily (authoritative
// for every order today regardless of terminal status); only `pending` — which
// the billable aggregate excludes — is read from the live order store.
const todayStats = computed(() => {
  const entry = _dailyEntry(_tenantDayStr(new Date()));
  const revenue = Number(entry?.revenue) || 0;
  const count = Number(entry?.orders) || 0;
  const currency = revenueSummary.value?.currency || "MAD";
  let revenueLabel;
  try {
    // POS-UX-10 (Wave D): exact figure, not compact — "MAD 1.2K" hid the real
    // total from an owner counting the day's money. POS-UX-49 checked here too:
    // the cashier-modal total was already exact (no compact notation there),
    // so only this Home figure changes.
    revenueLabel = formatNumber(revenue, { style: "currency", currency, maximumFractionDigits: 2 });
  } catch {
    revenueLabel = `${currency} ${revenue.toFixed(2)}`;
  }
  // POS-UX-11 (Wave C): cash/wallet collected today, from the dashboard
  // aggregate's today_payment_split (PAID orders only, paid today). Exact
  // figures — like the revenue total above since POS-UX-10 (Wave D).
  const split = revenueSummary.value?.today_payment_split || null;
  const fmtSplit = (val) => {
    const n = Number(val) || 0;
    try { return formatNumber(n, { style: "currency", currency, maximumFractionDigits: 2 }); }
    catch { return `${currency} ${n.toFixed(2)}`; }
  };
  return {
    count,
    revenue: revenueLabel,
    revenueRaw: revenue,
    cashLabel: split ? fmtSplit(split.cash) : null,
    // P0 truth: wallet money is only shown while the licence rail is ON.
    // While OFF (or flag absent) historical/test wallet figures must not
    // read as today's collection; cash collected stays truthful alone.
    walletLabel: split && revenueSummary.value?.wallet_real_money_enabled === true
      ? fmtSplit(split.wallet) : null,
    pending: order.orders.filter((o) => o.status === "pending").length,
  };
});

// Average ticket for today
const avgTicketLabel = computed(() => {
  const { count, revenueRaw } = todayStats.value;
  if (!count) return "—";
  const avg = revenueRaw / count;
  const currency = revenueSummary.value?.currency || "MAD";
  try { return formatNumber(avg, { style: "currency", currency, maximumFractionDigits: 0 }); }
  catch { return `${currency} ${Math.round(avg)}`; }
});

// ── Marketplace commission (D-10) ───────────────────────────────────────────
// The dashboard aggregate already ships revenue_summary.marketplace
// (order_count / revenue / commission_total / commission_captured /
// commission_settled — marketplace-only, same billable statuses as the
// owner statement) and revenue_summary.statement (gross / tips /
// commission / net). Render the marketplace figures instead of fetching
// anything new; the net is marketplace revenue minus commission.
const marketplaceStats = computed(() => revenueSummary.value?.marketplace || null)
const marketplaceNet = computed(() => {
  const m = marketplaceStats.value
  if (!m) return 0
  return (Number(m.revenue) || 0) - (Number(m.commission_total) || 0)
})
const fmtMarketplaceMoney = (val) => {
  const curr = revenueSummary.value?.currency || 'MAD'
  const n = Number(val) || 0
  try {
    return formatNumber(n, { style: 'currency', currency: curr, maximumFractionDigits: 2 })
  } catch {
    return `${curr} ${n.toFixed(2)}`
  }
}

const yesterdayStats = computed(() => {
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  const entry = _dailyEntry(_tenantDayStr(yesterday));
  return {
    count: Number(entry?.orders) || 0,
    revenue: Number(entry?.revenue) || 0,
  };
});

// ── Live orders ───────────────────────────────────────────────────────────────
// New-order flash: track known IDs and show a brief banner when a new pending order arrives.
const homeKnownIds = new Set();
const newOrderFlash = ref(false);
let newOrderFlashTimer = null;
const watchHomeOrders = (orders) => {
  if (!Array.isArray(orders) || !homeKnownIds.size) {
    orders?.forEach((o) => homeKnownIds.add(o.id));
    return;
  }
  const hasNew = orders.some((o) => o.status === "pending" && !homeKnownIds.has(o.id));
  orders.forEach((o) => homeKnownIds.add(o.id));
  if (hasNew) {
    newOrderFlash.value = true;
    if (newOrderFlashTimer) clearTimeout(newOrderFlashTimer);
    newOrderFlashTimer = setTimeout(() => { newOrderFlash.value = false; }, 15000);
  }
};
watch(() => order.orders, watchHomeOrders, { deep: false });

const pendingOrders = computed(() => order.orders.filter((o) => o.status === "pending"));
const oldestPendingMinutes = computed(() => {
  if (!pendingOrders.value.length) return null;
  const oldest = pendingOrders.value.reduce((min, o) => {
    const ts = new Date(o.created_at).getTime();
    return ts < min ? ts : min;
  }, Infinity);
  return Math.max(0, Math.round((Date.now() - oldest) / 60000));
});
const activeOrders = computed(() => order.orders.filter((o) => ["confirmed", "preparing", "ready"].includes(o.status)));
const ORDER_STATUS_PRIORITY = { pending: 0, confirmed: 1, preparing: 2, ready: 3, completed: 4, cancelled: 5 };
const recentOrders = computed(() =>
  [...order.orders]
    .sort((a, b) => {
      const sp = (ORDER_STATUS_PRIORITY[a.status] ?? 9) - (ORDER_STATUS_PRIORITY[b.status] ?? 9);
      if (sp !== 0) return sp;
      return new Date(b.created_at) - new Date(a.created_at);
    })
    .slice(0, 6)
);

// ── Upcoming / advance (scheduled) orders ─────────────────────────────────────
// Surface scheduled or near-due pre-orders in the live flow with a fires-in
// countdown + a Start-now release. Recomputes off the shared ticker.
const { now: focusNow } = useNowTicker();
const upcoming = computed(() => upcomingOrders(order.orders, focusNow.value));
const upcomingMinutes = (o) => minutesUntilScheduled(o, focusNow.value);

const releasingId = ref(null);
const releaseUpcoming = async (o) => {
  if (releasingId.value) return;
  releasingId.value = o.id;
  try {
    // Release a scheduled advance order to the kitchen now (scheduled → pending).
    await order.updateOrderStatus(o.id, { status: "pending" });
    toast.show(t("ownerHome.upcomingReleased", { order: o.order_number }), "success");
  } catch {
    toast.show(t("ownerOrders.updateFailed"), "error");
  } finally {
    releasingId.value = null;
  }
};

// ── One next action: always on (setup step first, then operational).
// The old focus-mode toggle/opt-out is gone — a solo owner should not
// have to find a switch to see the single most important thing.

// Orders the owner has skipped this session — removed from the focus candidate
// pool so "Next" can cycle past one to the following action.
const skippedFocusIds = ref(new Set());
const focusOrders = computed(() =>
  order.orders.filter((o) => !skippedFocusIds.value.has(o.id)),
);
const skipNextAction = (action) => {
  if (action?.order?.id != null) {
    skippedFocusIds.value = new Set(skippedFocusIds.value).add(action.order.id);
  }
};

const focusBusy = ref(false);
const handleNextAction = async (action) => {
  if (focusBusy.value) return;
  const o = action?.order;
  if (action.kind === "soldOut") {
    const ok = await confirm({
      title: t("ownerHome.resetAvailabilityConfirm", { count: soldOutCount.value }),
      body: t("ownerHome.resetAvailabilityConfirmBody"),
      confirmLabel: t("ownerHome.alertResetAll"),
      danger: false,
    });
    if (!ok) return;
  }
  focusBusy.value = true;
  try {
    if (action.kind === "confirm") {
      await order.updateOrderStatus(o.id, { status: "confirmed" });
      toast.show(t("ownerOrders.updated"), "success");
    } else if (action.kind === "dueSoon") {
      await order.updateOrderStatus(o.id, { status: o.status === "scheduled" ? "pending" : "preparing" });
      toast.show(t("ownerOrders.updated"), "success");
    } else if (action.kind === "handoff") {
      const next = o.fulfillment_type === "delivery" ? "out_for_delivery" : "completed";
      await order.updateOrderStatus(o.id, { status: next });
      toast.show(t("ownerOrders.updated"), "success");
    } else if (action.kind === "overdue") {
      await order.updateOrderStatus(o.id, { status: "ready" });
      toast.show(t("ownerOrders.updated"), "success");
    } else if (action.kind === "fire") {
      // Coursing fires from the kitchen view; route the owner there to fire it.
      await router.push({ name: "owner-kitchen" });
    } else if (action.kind === "soldOut") {
      await api.post("/owner/dishes/reset-availability/");
      soldOutCount.value = 0;
      toast.show(t("ownerHome.allClear"), "success");
    } else if (action.kind === "finishSetup") {
      // Menu still in draft — send the owner back to the setup wizard to publish.
      await router.push({ name: "onboarding" });
    }
  } catch {
    toast.show(t("ownerOrders.updateFailed"), "error");
  } finally {
    focusBusy.value = false;
  }
};

// ── Order helpers ─────────────────────────────────────────────────────────────
// An order is "urgent" when it has been in a live status longer than expected:
//   pending   > 15 min — owner hasn't confirmed yet (customer is waiting)
//   confirmed > 30 min — kitchen may be stuck
const URGENT_THRESHOLDS_MIN = { pending: 15, confirmed: 30 };
const isUrgentOrder = (o) => {
  const threshold = URGENT_THRESHOLDS_MIN[o.status];
  if (!threshold || !o.created_at) return false;
  return (Date.now() - new Date(o.created_at).getTime()) / 60000 >= threshold;
};

const orderStatusClass = (s) => ({
  pending: "bg-amber-500/20 text-amber-200 border border-amber-500/30",
  confirmed: "bg-sky-500/20 text-sky-200 border border-sky-500/30",
  preparing: "bg-orange-500/20 text-orange-200 border border-orange-500/30",
  ready: "bg-emerald-500/20 text-emerald-200 border border-emerald-500/30",
  completed: "bg-slate-700 text-slate-300",
  cancelled: "bg-red-500/20 text-red-300 border border-red-500/30",
}[s] || "bg-slate-700 text-slate-300");

const orderStatusLabel = (s) => ({
  pending: t("ownerOrders.statusPending"),
  confirmed: t("ownerOrders.statusConfirmed"),
  preparing: t(ownerOrderLabelKey(tenant.businessType, "preparing")),
  ready: t("ownerOrders.statusReady"),
  completed: t("ownerOrders.statusCompleted"),
  cancelled: t("ownerOrders.statusCancelled"),
}[s] || s);

const fulfillmentLabel = (o) => {
  if (o.fulfillment_type === "table") return t("ownerOrders.fulfillmentTable", { table: o.table_label || "?" });
  if (o.fulfillment_type === "delivery") return t("ownerOrders.fulfillmentDelivery");
  if (o.fulfillment_type === "pickup") return t("ownerOrders.fulfillmentPickup");
  return "";
};

const formatOrderTotal = (o) => {
  try { return formatNumber(Number(o.total) || 0, { style: "currency", currency: o.currency || "MAD" }); }
  catch { return `${o.currency} ${Number(o.total).toFixed(2)}`; }
};

const formatTimeAgo = (iso) => {
  if (!iso) return "";
  const diffMin = Math.floor((Date.now() - new Date(iso)) / 60000);
  if (diffMin < 1) return t("ownerOrders.justNow");
  if (diffMin < 60) return t("ownerOrders.minutesAgo", { n: diffMin });
  if (diffMin < 1440) return t("ownerOrders.hoursAgo", { n: Math.floor(diffMin / 60) });
  return new Intl.DateTimeFormat(currentLocale.value, { dateStyle: "short" }).format(new Date(iso));
};

// ── Cash drawer (default-preserving) ─────────────────────────────────────────
// drawerLoaded starts false; once the /current/ call returns we show the
// card to every full_pos tenant (P0 truth: a fresh tenant with no session
// must still get the open-caisse door).
// Fetch error / off-plan keeps it hidden (no false door).
const drawerLoaded = ref(false);
const drawerOpen = ref(false);
const drawerSession = ref(null);
const openingDrawer = ref(false);
// Heavy26 B: drawer pay-in/out form state.
const drawerTransactions = ref([]);
const movementKind = ref("pay_out");
const movementAmount = ref("");
const movementReason = ref("");
const recordingMovement = ref(false);
let movementKey = null;
// Heavy31 B: drawer open key, bound to the float. Retained across a
// failed attempt so a lost-response retry replays the same session
// server-side instead of 409 already_open; cleared on success.
let drawerOpenKey = null;
// B-02: the opening float the owner types (was hardcoded "0.00" in the POST).
const openingFloatInput = ref("0.00");
// Most recent session's opening float, from /owner/drawer/history/ (today's
// sessions, newest first). Null until that best-effort fetch returns one.
const lastFloat = ref(null);
// Recommended float for the hint: the drawer endpoints expose no separate
// `expected_float` field (_drawer_session_dict carries opening_float /
// expected_total / counted_total only), so the recommendation IS the last
// session's opening float — reuse what the drawer ran on before.
const recommendedFloat = computed(() => {
  const v = Number(lastFloat.value);
  return Number.isFinite(v) && v >= 0 ? v : null;
});

const fmtDrawerMoney = (val) => {
  const curr = order.orders.find((o) => o.currency)?.currency || "MAD";
  return formatCurrencyString(currentLocale.value, val, curr, { minimumFractionDigits: 2 });
};

const fetchDrawerState = async () => {
  // Cash drawer is a full-POS (P3) surface; P1/P2 tenants get a 403
  // from the drawer endpoints, so never call them off-plan.
  if (tenant.productCode !== "full_pos") return;
  try {
    const { data } = await api.get("/owner/drawer/current/", { timeout: 5000 });
    drawerOpen.value = data.open === true;
    drawerSession.value = data.session || null;
    drawerTransactions.value = Array.isArray(data.transactions)
      ? data.transactions : [];
    // P0 truth: show the card on any successful /current/ answer. The old
    // gate (open || session) hid it from a fresh tenant forever: no session
    // yet meant no door to ever open the first one.
    drawerLoaded.value = true;
  } catch {
    // Silently ignore — the drawer card simply won't appear (no regression).
  }
  // B-02 (best-effort, non-fatal): prefill the opening-float input with the
  // last session's float so a new day starts from what the drawer ran on.
  // History is today's sessions newest-first; a failure leaves the "0.00"
  // default untouched. A value the owner already typed is never overwritten.
  try {
    const { data } = await api.get("/owner/drawer/history/", { timeout: 5000 });
    const last = data?.sessions?.[0];
    const v = Number(last?.opening_float);
    if (Number.isFinite(v) && v >= 0) {
      lastFloat.value = v;
      if (openingFloatInput.value === "0.00") openingFloatInput.value = v.toFixed(2);
    }
  } catch {
    // Non-fatal: the input keeps its default and no hint is shown.
  }
};

const handleOpenDrawer = async () => {
  if (openingDrawer.value) return;
  // B-02: post the float the owner entered (was hardcoded "0.00"). A
  // non-numeric / negative value is refused client-side — the backend 400s
  // it too — instead of posting a wrong float. Everything else below is
  // unchanged.
  const floatVal = Number(openingFloatInput.value);
  if (!Number.isFinite(floatVal) || floatVal < 0) {
    toast.show(t("cashDrawer.openFloatInvalid"), "error");
    return;
  }
  drawerOpenKey = boundIdempotencyKey(drawerOpenKey, [
    floatVal.toFixed(2),
  ]);
  openingDrawer.value = true;
  try {
    const { data } = await api.post("/owner/drawer/open/", {
      opening_float: floatVal.toFixed(2),
      idempotency_key: drawerOpenKey.key,
    });
    drawerOpenKey = null;
    drawerOpen.value = true;
    drawerSession.value = data;
    drawerLoaded.value = true;
    toast.show(t("cashDrawer.openSuccess"), "success");
  } catch (err) {
    const code = err?.response?.data?.code;
    if (code === "already_open") {
      // Race condition: another tab opened it — just refresh the state.
      await fetchDrawerState();
    } else {
      toast.show(err?.response?.data?.detail || t("cashDrawer.openError"), "error");
    }
  } finally {
    openingDrawer.value = false;
  }
};

// Heavy26 B: record a pay-in/pay-out. The bound key makes a
// lost-response retry replay the same movement server-side instead
// of recording the cash twice; editing kind/amount/reason after a
// failure mints a fresh key (a new movement).
const handleRecordMovement = async () => {
  if (recordingMovement.value) return;
  const amountVal = Number(movementAmount.value);
  if (!Number.isFinite(amountVal) || amountVal <= 0) {
    toast.show(t("cashDrawer.movementError"), "error");
    return;
  }
  const reason = movementReason.value.trim();
  movementKey = boundIdempotencyKey(movementKey, [
    drawerSession.value?.id ?? null, movementKind.value,
    amountVal.toFixed(2), reason,
  ]);
  recordingMovement.value = true;
  try {
    const { data } = await api.post("/owner/drawer/transaction/", {
      kind: movementKind.value,
      amount: amountVal.toFixed(2),
      reason,
      idempotency_key: movementKey.key,
    });
    if (data && data.id != null
        && !drawerTransactions.value.some((tx) => tx.id === data.id)) {
      drawerTransactions.value = [...drawerTransactions.value, data];
    }
    movementKey = null;
    movementAmount.value = "";
    movementReason.value = "";
    toast.show(t("cashDrawer.movementSuccess"), "success");
  } catch (err) {
    toast.show(
      err?.response?.data?.detail || t("cashDrawer.movementError"),
      "error");
  } finally {
    recordingMovement.value = false;
  }
};

// ── Copy URL ──────────────────────────────────────────────────────────────────
const copied = ref(false);
// /browse = dishes; /menu is the Infos/lead page — copied/preview links
// must land scanners on food (same rule as QR/StepPublish).
const menuUrl = computed(() => (typeof window === "undefined" ? "/browse" : `${window.location.origin}/browse`));
let copyResetTimer = null;

const copyMenuUrl = async () => {
  try {
    await navigator.clipboard.writeText(menuUrl.value);
    copied.value = true;
    if (copyResetTimer !== null) clearTimeout(copyResetTimer);
    copyResetTimer = setTimeout(() => { copied.value = false; copyResetTimer = null; }, 1800);
  } catch {
    toast.show(t("ownerHome.copyFailed"), "error");
  }
};

// ── Manual refresh ────────────────────────────────────────────────────────────
const manualRefresh = () => {
  void tenant.fetchMeta();
  if (!isMenuOnly.value) {
    void order.fetchOrders("", { silent: false });
    void fetchRatings();
    void fetchTodayReservations();
    void fetchDrawerState();
    void fetchDashboardSummary();
  }
  // Re-fetch readiness data (counts, sold-out count) so the readiness card and
  // the alerts that depend on it stay in sync.
  readinessRef.value?.load();
};

// ── Background order poll ─────────────────────────────────────────────────────
const POLL_INTERVAL_S = 30;
let pollTimer = null;

const onVisibilityChange = () => {
  if (!isMenuOnly.value && typeof document !== "undefined" && document.visibilityState === "visible") {
    void order.fetchOrders("", { silent: true });
  }
};

// ── Mount: critical path first, deferred work via nextTick ────────────────────
onMounted(async () => {
  // 1. Critical path — both calls hit the store cache if data is fresh.
  //    No global loading flag: each section has its own skeleton.
  await tenant.fetchMeta();
  // P1 (menu + WhatsApp) has no in-system orders/ratings/reservations/
  // dashboard aggregate: never call POS endpoints off-plan (403 noise,
  // error tiles). Its home is setup + today status + primary cards.
  if (!isMenuOnly.value) await order.fetchOrders();

  // 2. Deferred — run after the first paint so the critical sections are visible
  //    before these additional calls hit the network.
  nextTick(() => {
    if (isMenuOnly.value) return;
    void fetchRatings();
    void fetchTodayReservations();
    void fetchDrawerState();
    void fetchDashboardSummary();
  });

  // 3. Background poll setup
  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", onVisibilityChange);
  }
  pollTimer = setInterval(() => {
    if (isMenuOnly.value) return;
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    void order.fetchOrders("", { silent: true });
  }, POLL_INTERVAL_S * 1000);
});

onUnmounted(() => {
  clearInterval(pollTimer);
  if (newOrderFlashTimer) clearTimeout(newOrderFlashTimer);
  if (copyResetTimer !== null) clearTimeout(copyResetTimer);
  if (typeof document !== "undefined") {
    document.removeEventListener("visibilitychange", onVisibilityChange);
  }
});
</script>

<style scoped>
.owner-home-btn-icon { width: 0.9rem; height: 0.9rem; }
.owner-home-section-icon { width: 1rem; height: 1rem; color: var(--color-secondary); }
</style>
