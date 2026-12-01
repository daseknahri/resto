<template>
  <section class="space-y-4 ui-safe-bottom pb-24 sm:space-y-5 sm:pb-6">
    <header class="ui-hero-ribbon ui-reveal px-4 py-4 md:px-5 md:py-5">
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0 space-y-2">
          <p class="ui-kicker">{{ t("ownerReservations.kicker") }}</p>
          <h1 class="ui-display text-xl font-bold leading-tight tracking-tight text-white sm:text-2xl">{{ t("ownerReservations.title") }}</h1>
          <div class="ui-scroll-row min-w-0 gap-1.5">
            <span class="ui-data-strip tabular-nums font-medium">{{ t("ownerReservations.total") }}: <strong class="text-white">{{ statusCounts.total }}</strong></span>
            <span class="ui-data-strip tabular-nums">{{ t("ownerReservations.new") }}: <strong class="text-amber-200">{{ statusCounts.new }}</strong></span>
            <span class="ui-data-strip tabular-nums">{{ t("ownerReservations.contacted") }}: <strong class="text-sky-200">{{ statusCounts.contacted }}</strong></span>
            <span class="ui-data-strip tabular-nums">{{ t("ownerReservations.confirmed") }}: <strong class="text-emerald-200">{{ statusCounts.won }}</strong></span>
            <span class="ui-data-strip tabular-nums">{{ t("ownerReservations.overdue") }}: <strong class="text-rose-200">{{ statusCounts.overdue }}</strong></span>
          </div>
        </div>
        <div class="flex shrink-0 flex-wrap items-center gap-2">
          <!-- View toggle -->
          <div class="ui-segmented col-span-2 sm:col-span-1" role="group" :aria-label="t('ownerReservations.viewToggleLabel')">
            <button
              class="ui-segmented-button"
              :data-active="viewMode === 'list' ? 'true' : 'false'"
              :aria-pressed="viewMode === 'list'"
              @click="viewMode = 'list'"
            >{{ t("ownerReservations.viewList") }}</button>
            <button
              class="ui-segmented-button"
              :data-active="viewMode === 'calendar' ? 'true' : 'false'"
              :aria-pressed="viewMode === 'calendar'"
              @click="viewMode = 'calendar'"
            >{{ t("ownerReservations.viewCalendar") }}</button>
          </div>
          <button class="ui-btn-outline ui-press justify-center px-4 py-2 text-sm" :disabled="loading" @click="fetchReservations">
            <AppIcon name="refresh" class="owner-res-icon" />
            {{ loading ? t("common.loading") : t("common.refresh") }}
          </button>
          <button class="ui-btn-outline ui-press justify-center px-4 py-2 text-sm" :disabled="exporting" @click="exportCsv">
            <AppIcon name="download" class="owner-res-icon" />
            {{ exporting ? t("ownerReservations.exporting") : t("ownerReservations.exportCsv") }}
          </button>
        </div>
      </div>
    </header>

    <section class="ui-command-deck space-y-3 sm:space-y-4">
      <div class="ui-toolbar-band grid gap-3 p-3 sm:p-4 md:grid-cols-[minmax(0,1fr)_220px_96px_auto]">
        <input
          v-model.trim="searchQuery"
          type="search"
          class="ui-input"
          enterkeyhint="search"
          :aria-label="t('ownerReservations.searchPlaceholder')"
          :placeholder="t('ownerReservations.searchPlaceholder')"
          @input="onSearchInput"
        />
        <label class="text-xs text-slate-400">
          {{ t("ownerReservations.statusFilter") }}
          <select v-model="statusFilter" class="ui-input mt-1" @change="applyFilters">
            <option v-for="option in statusOptions" :key="option.value || 'all'" :value="option.value">{{ option.label }}</option>
          </select>
        </label>
        <label class="hidden text-xs text-slate-400 md:block">
          {{ t("adminConsole.pageSize") }}
          <select v-model.number="pageSize" class="ui-input mt-1 w-24" @change="onPageSizeChange">
            <option :value="10">10</option>
            <option :value="20">20</option>
            <option :value="50">50</option>
          </select>
        </label>
        <div class="hidden flex-wrap items-end gap-2 md:flex md:justify-end">
          <button class="ui-btn-outline px-4 py-2 text-sm" :disabled="loading" @click="clearFilters">
            <AppIcon name="close" class="owner-res-icon" />
            {{ t("common.clear") }}
          </button>
        </div>
        <div class="flex items-center gap-2 md:hidden">
          <button class="ui-btn-outline flex-1 justify-center px-4 py-2 text-sm" :disabled="loading" @click="clearFilters">
            <AppIcon name="close" class="owner-res-icon" />
            {{ t("common.clear") }}
          </button>
        </div>
      </div>

      <details class="rounded-xl border border-slate-700/60 bg-slate-950/50 p-3">
        <summary class="cursor-pointer select-none text-xs font-semibold uppercase tracking-[0.16em] text-slate-300 hover:text-slate-100 transition-colors">
          {{ t("ownerReservations.reminderDateFilter") }}
        </summary>
        <div class="mt-3 grid gap-3 md:grid-cols-[220px_150px_150px_auto]">
          <label class="text-xs text-slate-400">
            {{ t("ownerReservations.reminders") }}
            <select v-model="reminderFilter" class="ui-input mt-1" @change="applyFilters">
              <option v-for="option in reminderOptions" :key="option.value || 'all-reminders'" :value="option.value">{{ option.label }}</option>
            </select>
          </label>
          <label class="text-xs text-slate-400">
            {{ t("ownerHome.from") }}
            <input v-model="dateFrom" type="date" class="ui-input mt-1" />
          </label>
          <label class="text-xs text-slate-400">
            {{ t("ownerHome.to") }}
            <input v-model="dateTo" type="date" class="ui-input mt-1" :min="dateFrom || undefined" />
          </label>
          <div class="flex flex-wrap items-end gap-2 md:justify-end">
            <button
              class="ui-btn-outline px-3 py-1.5 text-xs"
              :class="reminderFilter === 'failed' ? 'border-rose-400 text-rose-200' : ''"
              @click="toggleFailedRetryQueue"
            >
              <AppIcon name="refresh" class="owner-res-icon" />
              {{ reminderFilter === "failed" ? t("ownerReservations.exitRetryQueue") : t("ownerReservations.retryQueue") }}
            </button>
            <button class="ui-btn-primary px-4 py-2 text-sm" :disabled="loading" @click="applyFilters">
              <AppIcon name="filter" class="owner-res-icon" />
              {{ t("common.apply") }}
            </button>
          </div>
        </div>
      </details>

      <div class="ui-toolbar-band hidden md:block">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap items-center gap-3">
            <label class="inline-flex items-center gap-2 text-xs text-slate-300">
              <input type="checkbox" :checked="allSelectedOnPage" @change="toggleSelectAllOnPage" />
              {{ t("ownerReservations.selectPage") }}
            </label>
            <p class="text-xs text-slate-400">{{ t("ownerReservations.selectedCount", { count: selectedCount }) }}</p>
            <span class="ui-data-strip">{{ activeFilterSummary }}</span>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <select v-model="bulkAction" :aria-label="t('ownerReservations.bulkActionSelect')" class="ui-input w-[160px] text-xs">
              <option value="contacted">{{ t("ownerReservations.markContacted") }}</option>
              <option value="won">{{ t("ownerReservations.markConfirmed") }}</option>
              <option value="lost">{{ t("ownerReservations.markUnavailable") }}</option>
              <option value="no_show">{{ t("ownerReservations.markNoShow") }}</option>
              <option value="new">{{ t("ownerReservations.resetNew") }}</option>
            </select>
            <button class="ui-btn-outline owner-action-btn px-3 py-1.5 text-xs" :disabled="!selectedCount || bulkUpdating" @click="runBulkAction">
              <AppIcon name="filter" class="owner-res-icon" />
              {{ t("common.apply") }}
            </button>
            <button
              class="ui-btn-outline owner-action-btn px-3 py-1.5 text-xs"
              :class="reminderFilter === 'failed' ? 'border-rose-400 text-rose-200' : ''"
              :disabled="!selectedCount || bulkReminderLoading"
              @click="bulkRetryReminders"
            >
              <AppIcon name="refresh" class="owner-res-icon" />
              {{ bulkReminderLoading ? t("ownerReservations.preparing") : t("ownerReservations.bulkRetryReminders") }}
            </button>
          </div>
        </div>
      </div>

      <div v-if="pendingReminderReconciliation.length" class="mt-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3.5 text-xs space-y-2.5">
        <p class="font-semibold text-amber-200">
          {{ t("ownerReservations.pendingReminderCount", { count: pendingReminderReconciliation.length }) }}
        </p>
        <p class="text-amber-100/80 leading-relaxed">{{ t("ownerReservations.pendingReminderHelp") }}</p>
        <div class="flex flex-wrap gap-2">
          <button
            class="owner-action-btn rounded-full border border-emerald-500/70 px-3 py-1.5 text-xs font-semibold text-emerald-200 disabled:opacity-60"
            :disabled="bulkReconcileLoading"
            @click="reconcilePendingReminders('opened')"
          >
            {{ bulkReconcileLoading ? t("ownerReservations.saving") : t("ownerReservations.markOpened") }}
          </button>
          <button
            class="owner-action-btn rounded-full border border-rose-500/70 px-3 py-1.5 text-xs font-semibold text-rose-200 disabled:opacity-60"
            :disabled="bulkReconcileLoading"
            @click="reconcilePendingReminders('failed')"
          >
            {{ bulkReconcileLoading ? t("ownerReservations.saving") : t("ownerReservations.markFailed") }}
          </button>
          <button
            class="owner-action-btn rounded-full border border-slate-600 px-3 py-1.5 text-xs font-semibold text-slate-300 disabled:opacity-60"
            :disabled="bulkReconcileLoading"
            @click="clearPendingReminderReconciliation"
          >
            {{ t("ownerReservations.clearPending") }}
          </button>
        </div>
      </div>

      <details class="ui-toolbar-band md:hidden">
        <summary class="cursor-pointer text-xs font-semibold uppercase tracking-[0.16em] text-slate-300">
          {{ t("ownerReservations.selectedCount", { count: selectedCount }) }}
        </summary>
        <div class="mt-3 space-y-3">
          <div class="flex flex-wrap items-center gap-3">
            <label class="inline-flex items-center gap-2 text-xs text-slate-300">
              <input type="checkbox" :checked="allSelectedOnPage" @change="toggleSelectAllOnPage" />
              {{ t("ownerReservations.selectPage") }}
            </label>
            <span class="ui-data-strip">{{ activeFilterSummary }}</span>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <select v-model="bulkAction" :aria-label="t('ownerReservations.bulkActionSelect')" class="ui-input col-span-2 text-xs">
              <option value="contacted">{{ t("ownerReservations.markContacted") }}</option>
              <option value="won">{{ t("ownerReservations.markConfirmed") }}</option>
              <option value="lost">{{ t("ownerReservations.markUnavailable") }}</option>
              <option value="no_show">{{ t("ownerReservations.markNoShow") }}</option>
              <option value="new">{{ t("ownerReservations.resetNew") }}</option>
            </select>
            <button class="ui-btn-outline owner-action-btn px-3 py-1.5 text-xs" :disabled="!selectedCount || bulkUpdating" @click="runBulkAction">
              <AppIcon name="filter" class="owner-res-icon" />
              {{ t("common.apply") }}
            </button>
            <button
              class="ui-btn-outline owner-action-btn px-3 py-1.5 text-xs"
              :class="reminderFilter === 'failed' ? 'border-rose-400 text-rose-200' : ''"
              :disabled="!selectedCount || bulkReminderLoading"
              @click="bulkRetryReminders"
            >
              <AppIcon name="refresh" class="owner-res-icon" />
              {{ bulkReminderLoading ? t("ownerReservations.preparing") : t("ownerReservations.bulkRetryReminders") }}
            </button>
          </div>
        </div>
      </details>

      <!-- Calendar view -->
      <ReservationCalendar
        v-if="viewMode === 'calendar'"
        @select="selectedCalendarRes = $event"
        @rescheduled="toast.show(t('ownerReservations.rescheduled'), 'success')"
      />

      <!-- Selected calendar reservation detail (quick panel) -->
      <OwnerReservationsCalendarDetail
        v-if="viewMode === 'calendar' && selectedCalendarRes"
        :reservation="selectedCalendarRes"
        :format-date-time="formatDateTime"
        @close="selectedCalendarRes = null"
      />

      <template v-if="viewMode === 'list'">
      <div v-if="error" role="alert" class="ui-reveal flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3.5">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
          <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
        </svg>
        <p id="res-list-error-msg" class="flex-1 text-sm text-red-300">{{ error }}</p>
        <button
          class="ui-press shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
          aria-describedby="res-list-error-msg"
          @click="fetchReservations"
        >{{ t('common.retry') }}</button>
      </div>
      <div v-else-if="loading" class="grid gap-3 lg:grid-cols-2" role="status" aria-live="polite" :aria-label="t('ownerReservations.loadingList')">
        <div v-for="n in 4" :key="`reservation-skeleton-${n}`" class="ui-skeleton h-64 rounded-[1.5rem]" aria-hidden="true"></div>
      </div>
      <article v-else-if="!reservations.length" class="ui-empty-state ui-reveal space-y-4 text-center text-sm py-4">
        <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl border border-slate-700/80 bg-slate-950/70 text-slate-300">
          <AppIcon name="calendar" class="h-6 w-6" />
        </div>
        <div class="space-y-1.5">
          <p class="ui-kicker">{{ activeFilterSummary }}</p>
          <h3 class="text-lg font-semibold text-white">{{ t("ownerReservations.noReservations") }}</h3>
          <p class="text-slate-400">{{ t("ownerReservations.pageSummary", { page: pagination.page, pages: pagination.pages, total: pagination.total }) }}</p>
        </div>
        <div class="flex flex-wrap justify-center gap-2">
          <button class="ui-btn-outline ui-press px-4 py-2 text-sm" @click="clearFilters">
            <AppIcon name="close" class="owner-res-icon" aria-hidden="true" />
            {{ t("common.clear") }}
          </button>
          <button class="ui-btn-outline ui-press px-4 py-2 text-sm" @click="fetchReservations">
            <AppIcon name="refresh" class="owner-res-icon" aria-hidden="true" />
            {{ t("common.refresh") }}
          </button>
        </div>
      </article>

      <div class="grid gap-3 lg:grid-cols-2">
        <article
          v-for="(reservation, index) in reservations"
          :key="reservation.id"
          class="ui-reservation-card ui-surface-lift ui-reveal space-y-3 sm:space-y-3.5"
          :class="reservationCardClass(reservation)"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms`, 'content-visibility': 'auto', 'contain-intrinsic-size': 'auto 240px' }"
        >
          <div class="flex items-start justify-between gap-3">
            <label class="inline-flex items-center gap-2.5 min-w-0">
              <input
                type="checkbox"
                :checked="isSelected(reservation.id)"
                :aria-label="reservation.name || t('ownerReservations.fallbackReservationName', { id: reservation.id })"
                @change="toggleSelection(reservation.id)"
              />
              <span class="truncate text-base font-semibold text-slate-100 leading-snug">{{ reservation.name || t("ownerReservations.fallbackReservationName", { id: reservation.id }) }}</span>
            </label>
            <span class="shrink-0 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold leading-5" :class="statusClass(reservation.status)">
              {{ statusLabel(reservation.status) }}
            </span>
          </div>
          <ul role="list" class="flex flex-wrap gap-1.5">
            <!-- Booked-for date + party size — most critical scheduling info -->
            <li v-if="reservation.booked_for">
              <span class="ui-state-chip tabular-nums" data-active="true">
                {{ t("ownerReservations.bookedFor") }}: {{ formatDateTime(reservation.booked_for) }}<template v-if="reservation.party_size"> · {{ reservation.party_size }} {{ t("ownerReservations.guests") }}</template>
              </span>
            </li>
            <!-- R10-06: the assigned table, when the reservation holds one -->
            <li v-if="reservation.table_label">
              <span class="ui-state-chip tabular-nums" data-active="true">{{ t("ownerReservations.table") }}: {{ reservation.table_label }}</span>
            </li>
            <li><span class="ui-state-chip tabular-nums" data-active="true">{{ formatDate(reservation.created_at) }}</span></li>
            <li v-if="reservation.sla_state && reservation.sla_state !== 'not_applicable'">
              <span
                class="rounded-full border px-2.5 py-0.5 text-[11px] font-semibold leading-5"
                :class="slaClass(reservation.sla_state)"
              >{{ slaLabel(reservation) }}</span>
            </li>
            <li v-if="reservation.follow_up_due_at">
              <span class="ui-state-chip tabular-nums" :data-active="reservation.sla_state === 'warning' || reservation.sla_state === 'overdue'">
                {{ t("ownerReservations.dueLabel", { date: formatDate(reservation.follow_up_due_at) }) }}
              </span>
            </li>
          </ul>

          <div class="grid gap-1.5 text-sm text-start sm:grid-cols-2">
            <p class="rounded-lg border border-slate-800/70 bg-slate-950/40 px-3 py-2 text-slate-200 break-all font-medium">
              {{ reservation.phone || "-" }}
            </p>
            <p class="rounded-lg border border-slate-800/70 bg-slate-950/40 px-3 py-2 text-slate-400 break-all">
              {{ reservation.email || "-" }}
            </p>
          </div>

          <p class="rounded-xl border border-slate-800/80 bg-slate-950/50 px-3 py-2.5 text-xs text-slate-300 whitespace-pre-line leading-relaxed">
            {{ reservation.notes || t("ownerReservations.noCustomerNote") }}
          </p>

          <div class="flex flex-wrap items-center gap-1.5 pt-0.5">
            <span class="ui-data-strip tabular-nums">
              {{ t("ownerReservations.reminders") }}: <strong class="text-slate-200">{{ reservation.reminder_count || 0 }}</strong>
            </span>
            <span class="ui-data-strip tabular-nums">
              {{ t("ownerReservations.opened") }}: <strong class="text-emerald-300">{{ reservation.reminder_opened_count || 0 }}</strong>
            </span>
            <span class="ui-data-strip tabular-nums">
              {{ t("ownerReservations.failed") }}: <strong class="text-rose-300">{{ reservation.reminder_failed_count || 0 }}</strong>
            </span>
            <span
              v-if="reservation.last_reminder_status"
              class="inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold leading-5"
              :class="reminderStatusClass(reservation.last_reminder_status)"
            >
              {{ t("ownerReservations.last") }} {{ reminderStatusLabel(reservation.last_reminder_status) }}
            </span>
            <span v-if="reservation.last_reminder_at" class="text-[11px] text-slate-500 tabular-nums">
              {{ formatDate(reservation.last_reminder_at) }}
            </span>
          </div>
          <p
            v-if="reservation.last_reminder_status === 'failed' && reservation.last_reminder_failure_reason"
            class="text-[11px] text-rose-400/80 leading-snug"
          >{{ t("ownerReservations.reminderFailReason") }}: {{ reservation.last_reminder_failure_reason }}</p>

          <div class="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
            <a
              v-if="telHref(reservation)"
              :href="telHref(reservation)"
              class="ui-btn-outline justify-center px-3 py-1.5 text-xs"
            >
              <AppIcon name="phone" class="owner-res-icon" />
              {{ t("common.call") }}
            </a>
            <a
              v-if="whatsappHref(reservation)"
              :href="whatsappHref(reservation)"
              target="_blank"
              rel="noopener noreferrer"
              class="ui-btn-outline justify-center px-3 py-1.5 text-xs"
            >
              <AppIcon name="chat" class="owner-res-icon" />
              {{ t("ownerReservations.quickChat") }}
            </a>
          </div>

          <div class="grid grid-cols-2 gap-2 sm:hidden">
            <button
              class="owner-action-btn rounded-full border border-emerald-500/70 px-3 py-1.5 text-xs font-semibold text-emerald-200 disabled:opacity-60"
              :disabled="isReminderSending(reservation.id) || !canSendReminder(reservation)"
              @click="sendReminder(reservation)"
            >
              {{ isReminderSending(reservation.id) ? t("ownerReservations.preparing") : t("ownerReservations.reminder") }}
            </button>
            <button
              class="owner-action-btn rounded-full bg-sky-500/90 px-3 py-1.5 text-xs font-semibold text-slate-950 disabled:opacity-60"
              :disabled="isUpdating(reservation.id)"
              @click="updateStatus(reservation, 'contacted')"
            >
              {{ t("ownerReservations.contacted") }}
            </button>
            <button
              class="owner-action-btn rounded-full bg-emerald-500/90 px-3 py-1.5 text-xs font-semibold text-slate-950 disabled:opacity-60"
              :disabled="isUpdating(reservation.id)"
              @click="updateStatus(reservation, 'won')"
            >
              {{ t("ownerReservations.confirmed") }}
            </button>
          </div>

          <details class="rounded-xl border border-slate-800/60 bg-slate-950/40 p-2.5 sm:hidden">
            <summary class="cursor-pointer select-none text-xs font-semibold uppercase tracking-[0.14em] text-slate-300 hover:text-slate-100 transition-colors">
              {{ t("common.more") }}
            </summary>
            <div class="mt-2 grid grid-cols-2 gap-2">
              <button
                class="owner-action-btn rounded-full border border-rose-500/70 px-3 py-1.5 text-xs font-semibold text-rose-200 disabled:opacity-60"
                :disabled="isUpdating(reservation.id)"
                @click="updateStatus(reservation, 'lost')"
              >
                {{ t("ownerReservations.unavailable") }}
              </button>
              <button
                class="owner-action-btn rounded-full border border-slate-700 px-3 py-1.5 text-xs font-semibold text-slate-200 disabled:opacity-60"
                :disabled="isUpdating(reservation.id)"
                @click="updateStatus(reservation, 'new')"
              >
                {{ t("ownerReservations.resetNew") }}
              </button>
              <button
                class="owner-action-btn col-span-2 rounded-full border border-slate-700 px-3 py-1.5 text-xs font-semibold text-slate-200 disabled:opacity-60"
                :disabled="isTimelineLoading(reservation.id)"
                :aria-expanded="isTimelineOpen(reservation.id)"
                @click="toggleTimeline(reservation.id)"
              >
                <AppIcon name="calendar" class="owner-res-icon" />
                {{ isTimelineOpen(reservation.id) ? t("ownerReservations.hideTimeline") : t("ownerReservations.timeline") }}
              </button>
            </div>
          </details>

          <div class="hidden gap-2 sm:grid sm:grid-cols-3">
            <button
              class="owner-action-btn rounded-full border border-emerald-500/70 px-3 py-1.5 text-xs font-semibold text-emerald-200 disabled:opacity-60"
              :disabled="isReminderSending(reservation.id) || !canSendReminder(reservation)"
              @click="sendReminder(reservation)"
            >
              {{ isReminderSending(reservation.id) ? t("ownerReservations.preparing") : t("ownerReservations.reminder") }}
            </button>
            <button
              class="owner-action-btn rounded-full bg-sky-500/90 px-3 py-1.5 text-xs font-semibold text-slate-950 disabled:opacity-60"
              :disabled="isUpdating(reservation.id)"
              @click="updateStatus(reservation, 'contacted')"
            >
              {{ t("ownerReservations.contacted") }}
            </button>
            <button
              class="owner-action-btn rounded-full bg-emerald-500/90 px-3 py-1.5 text-xs font-semibold text-slate-950 disabled:opacity-60"
              :disabled="isUpdating(reservation.id)"
              @click="updateStatus(reservation, 'won')"
            >
              {{ t("ownerReservations.confirmed") }}
            </button>
            <button
              class="owner-action-btn rounded-full border border-rose-500/70 px-3 py-1.5 text-xs font-semibold text-rose-200 disabled:opacity-60"
              :disabled="isUpdating(reservation.id)"
              @click="updateStatus(reservation, 'lost')"
            >
              {{ t("ownerReservations.unavailable") }}
            </button>
            <button
              class="owner-action-btn rounded-full border border-violet-500/70 px-3 py-1.5 text-xs font-semibold text-violet-200 disabled:opacity-60"
              :disabled="isUpdating(reservation.id)"
              @click="updateStatus(reservation, 'no_show')"
            >
              {{ t("ownerReservations.markNoShow") }}
            </button>
            <button
              class="owner-action-btn rounded-full border border-slate-700 px-3 py-1.5 text-xs font-semibold text-slate-200 disabled:opacity-60"
              :disabled="isUpdating(reservation.id)"
              @click="updateStatus(reservation, 'new')"
            >
              {{ t("ownerReservations.resetNew") }}
            </button>
            <button
              class="owner-action-btn rounded-full border border-slate-700 px-3 py-1.5 text-xs font-semibold text-slate-200 disabled:opacity-60"
              :disabled="isTimelineLoading(reservation.id)"
              :aria-expanded="isTimelineOpen(reservation.id)"
              @click="toggleTimeline(reservation.id)"
            >
              <AppIcon name="calendar" class="owner-res-icon" />
              {{ isTimelineOpen(reservation.id) ? t("ownerReservations.hideTimeline") : t("ownerReservations.timeline") }}
            </button>
          </div>

          <div v-if="isTimelineOpen(reservation.id)" class="rounded-xl border border-slate-800/80 bg-slate-950/50 p-3.5 space-y-3">
            <p class="text-[10px] font-semibold uppercase tracking-[0.18em] text-slate-500">{{ t("ownerReservations.timelineTitle") }}</p>
            <div v-if="isTimelineLoading(reservation.id)" class="space-y-2" role="status" :aria-label="t('ownerReservations.loadingTimeline')">
              <div v-for="s in 2" :key="s" class="h-11 animate-pulse rounded-lg bg-slate-800/50" />
            </div>
            <ul v-else class="space-y-2 text-xs">
              <li
                v-for="entry in timelineFor(reservation.id)"
                :key="entry.id"
                class="rounded-lg border border-slate-800/80 bg-slate-900/60 p-2.5"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="font-semibold text-slate-100">{{ timelineActionLabel(entry.action) }}</span>
                  <span class="tabular-nums text-slate-500">{{ formatDate(entry.created_at) }}</span>
                </div>
                <p v-if="entry.note" class="mt-1.5 whitespace-pre-line text-slate-300 leading-relaxed">{{ entry.note }}</p>
                <p v-if="entry.previous_status || entry.new_status" class="mt-1.5 text-slate-400">
                  {{ statusLabel(entry.previous_status) || "-" }}<span aria-hidden="true"> → </span><span class="sr-only"> {{ t("ownerReservations.statusTransitionTo") }} </span>{{ statusLabel(entry.new_status) || "-" }}
                </p>
                <p v-if="entry.actor_username" class="mt-1 text-slate-500 text-[11px]">{{ t("ownerReservations.byActor", { actor: entry.actor_username }) }}</p>
              </li>
              <li v-if="!timelineFor(reservation.id).length" class="text-slate-500 py-1">{{ t("ownerReservations.noTimelineEntries") }}</li>
            </ul>
            <div v-if="!isTimelineLoading(reservation.id) && timelineFor(reservation.id).length" class="flex flex-wrap items-center gap-2 pt-1">
              <button
                v-if="hasMoreTimeline(reservation.id)"
                class="ui-btn-outline px-3 py-1.5 text-xs"
                :disabled="isTimelineLoading(reservation.id)"
                @click="loadMoreTimeline(reservation.id)"
              >
                {{ t("ownerReservations.loadMoreTimeline") }}
              </button>
              <p v-else-if="isTimelineAtMax(reservation.id)" class="text-[11px] text-slate-500">{{ t("ownerReservations.timelineMaxReached") }}</p>
            </div>

            <div class="space-y-1.5 pt-0.5 border-t border-slate-800/60">
              <div class="flex flex-wrap items-start gap-2 pt-2">
                <div class="min-w-[220px] flex-1 space-y-1">
                  <textarea
                    v-model.trim="timelineNote[reservation.id]"
                    rows="2"
                    maxlength="500"
                    class="ui-textarea w-full"
                    :class="timelineNoteError[reservation.id] ? 'border-red-400' : ''"
                    :aria-label="t('ownerReservations.addFollowUpNote')"
                    :aria-invalid="timelineNoteError[reservation.id] ? 'true' : undefined"
                    :aria-describedby="`res-timeline-note-error-${reservation.id}`"
                    :placeholder="t('ownerReservations.addFollowUpNote')"
                    @input="timelineNoteError[reservation.id] = ''"
                  ></textarea>
                  <p class="text-end text-[11px] tabular-nums" :class="(timelineNote[reservation.id] || '').length >= 480 ? 'text-amber-400' : 'text-slate-600'" aria-live="polite">{{ (timelineNote[reservation.id] || '').length }}/500</p>
                </div>
                <button
                  class="ui-btn-outline inline-flex items-center gap-1.5 self-start px-3 py-2 text-xs disabled:opacity-60"
                  :disabled="isTimelineSubmitting(reservation.id)"
                  :aria-busy="isTimelineSubmitting(reservation.id)"
                  @click="addTimelineNote(reservation.id)"
                >
                  <svg v-if="isTimelineSubmitting(reservation.id)" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                  {{ isTimelineSubmitting(reservation.id) ? t("ownerReservations.saving") : t("ownerReservations.addNote") }}
                </button>
              </div>
              <p v-if="timelineNoteError[reservation.id]" :id="`res-timeline-note-error-${reservation.id}`" class="text-xs text-red-300">{{ timelineNoteError[reservation.id] }}</p>
            </div>
          </div>
        </article>
      </div>

      <div class="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-3.5">
        <p class="tabular-nums text-xs text-slate-400">
          {{ t("ownerReservations.pageSummary", { page: pagination.page, pages: pagination.pages, total: pagination.total }) }}
        </p>
        <div class="flex items-center gap-2">
          <button class="ui-btn-outline px-3.5 py-1.5 text-xs" :disabled="!pagination.has_prev || loading" @click="goPrevPage">
            {{ t("common.previous") }}
          </button>
          <button class="ui-btn-outline px-3.5 py-1.5 text-xs" :disabled="!pagination.has_next || loading" @click="goNextPage">
            {{ t("common.next") }}
          </button>
        </div>
      </div>
      </template>
    </section>

    <OwnerReservationsWaitlist
      :date="waitlistDate"
      :loading="waitlistLoading"
      :error="waitlistError"
      :entries="waitlistEntries"
      :format-date="formatDate"
      @update:date="waitlistDate = $event"
      @refresh="fetchWaitlist"
    />
  </section>
</template>

<script setup>
import { computed, onActivated, onMounted, ref } from "vue";
import AppIcon from "../components/AppIcon.vue";
import OwnerReservationsCalendarDetail from "../components/OwnerReservationsCalendarDetail.vue";
import OwnerReservationsWaitlist from "../components/OwnerReservationsWaitlist.vue";
import ReservationCalendar from "../components/ReservationCalendar.vue";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useI18n } from "../composables/useI18n";
import api, { extractApiErrorMessage } from "../lib/api";
import { safeExternalUrl } from "../lib/escape";
import { toWaPhone } from "../lib/phone";
import { readCache, writeCache } from "../lib/staleCache";
import { useToastStore } from "../stores/toast";

// SWR cache for the default (unfiltered, page 1) list — read only on initial
// mount for an instant first paint, then revalidated silently. fetchReservations
// itself always hits the network, so the many post-mutation refetches never serve
// a stale status; they just refresh this cache when the default view is active.
const RES_CACHE = "owner.reservations";
// B-07 (Run 8 S1-D): prepared reminders waiting for the owner to confirm the
// outcome (sent / failed). Persisted so leaving the page or reloading does
// not drop them — the server only knows them as status "sent" (prepared).
const PENDING_REMINDERS_CACHE = "owner.reservations.pendingReminders";

const toast = useToastStore();
const { confirm } = useConfirmModal();
const { t, formatDateTime } = useI18n();
const viewMode = ref("list"); // "list" | "calendar"
const selectedCalendarRes = ref(null);
const reservations = ref([]);
const loading = ref(false);
const error = ref("");
const statusFilter = ref("");
const reminderFilter = ref("");
const searchQuery = ref("");
const dateFrom = ref("");
const dateTo = ref("");
const exporting = ref(false);
const bulkUpdating = ref(false);
const bulkReminderLoading = ref(false);
const bulkReconcileLoading = ref(false);
const updating = ref({});
const reminderLoading = ref({});
const pendingReminderReconciliation = ref([]);

// B-07: the pending set survives navigation/reload via localStorage. A corrupt
// or blocked store degrades to the in-memory list only — never a crash.
const persistPendingReminders = () => {
  try {
    if (!pendingReminderReconciliation.value.length) {
      localStorage.removeItem(PENDING_REMINDERS_CACHE);
      return;
    }
    localStorage.setItem(PENDING_REMINDERS_CACHE, JSON.stringify(pendingReminderReconciliation.value));
  } catch {
    // Storage may be blocked (private mode); the in-memory list still works.
  }
};

const loadPendingReminders = () => {
  try {
    const raw = localStorage.getItem(PENDING_REMINDERS_CACHE);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return;
    const valid = parsed
      .filter((item) => item && Number(item.lead_id) > 0 && Number(item.reminder_id) > 0)
      .map((item) => ({
        lead_id: Number(item.lead_id),
        reminder_id: Number(item.reminder_id),
        whatsapp_link: typeof item.whatsapp_link === "string" ? item.whatsapp_link : "",
      }));
    if (valid.length) pendingReminderReconciliation.value = valid;
  } catch {
    // Corrupt cache: start with an empty pending list.
  }
};
const selectedIds = ref([]);
const timelineOpen = ref({});
const timelineLoading = ref({});
const timelineItems = ref({});
// B-19: the timeline endpoint accepts `limit` only (default 50, max 200 —
// sales/views.py OwnerReservationTimelineView) — no offset/page. Load-more
// therefore raises the limit in steps of 80 up to the 200 cap; entries older
// than the newest 200 stay unreachable until the endpoint gains offset.
const TIMELINE_PAGE_SIZE = 80;
const TIMELINE_MAX_LIMIT = 200;
const timelineLimit = ref({});
const timelineNote = ref({});
const timelineNoteError = ref({});
const timelineSubmitting = ref({});
const page = ref(1);
const pageSize = ref(20);
const bulkAction = ref("contacted");
const pagination = ref({
  page: 1,
  page_size: 20,
  total: 0,
  pages: 1,
  has_next: false,
  has_prev: false,
});

// Server-reported counts across all pages — populated by fetchReservations.
const serverCounts = ref({ total: 0, new: 0, overdue_new: 0, contacted: 0, won: 0, lost: 0 });

const statusOptions = computed(() => [
  { value: "", label: t("ownerReservations.allStatuses") },
  { value: "new", label: t("ownerReservations.new") },
  { value: "contacted", label: t("ownerReservations.contacted") },
  { value: "won", label: t("ownerReservations.confirmed") },
  { value: "lost", label: t("ownerReservations.unavailable") },
  { value: "no_show", label: t("ownerReservations.noShow") },
]);

const reminderOptions = computed(() => [
  { value: "", label: t("ownerReservations.allReminders") },
  { value: "failed", label: t("ownerReservations.failed") },
  { value: "sent", label: t("ownerReservations.sent") },
  { value: "opened", label: t("ownerReservations.opened") },
  { value: "none", label: t("ownerReservations.noReminders") },
]);
const statusCounts = computed(() => ({
  // All figures come from the server-side counts dict so they reflect the full
  // dataset, not just the current page.  Falls back to pagination.total before
  // the first successful API response.
  total: serverCounts.value.total || pagination.value.total,
  new: serverCounts.value.new,
  contacted: serverCounts.value.contacted,
  won: serverCounts.value.won,
  overdue: serverCounts.value.overdue_new,
}));
const activeStatusLabel = computed(() => statusOptions.value.find((option) => option.value === statusFilter.value)?.label || t("ownerReservations.allStatuses"));
const activeReminderLabel = computed(() => reminderOptions.value.find((option) => option.value === reminderFilter.value)?.label || t("ownerReservations.allReminders"));
const activeFilterSummary = computed(() => `${activeStatusLabel.value} / ${activeReminderLabel.value}`);

const selectedCount = computed(() => selectedIds.value.length);
const allSelectedOnPage = computed(() => {
  if (!reservations.value.length) return false;
  const pageIds = reservations.value.map((row) => row.id);
  return pageIds.every((id) => selectedIds.value.includes(id));
});

const parseApiError = extractApiErrorMessage;  // shared canonical extractor (lib/api)

const formatDate = (value) => formatDateTime(value) || "-";

const sanitizeTel = (value) =>
  String(value || "")
    .replace(/[^\d+]/g, "")
    .replace(/(?!^)\+/g, "");

const telHref = (reservation) => {
  const tel = sanitizeTel(reservation?.phone || "");
  return tel ? `tel:${tel}` : "";
};

const whatsappHref = (reservation) => {
  // B-15: national-format numbers ("06…") must get the 212 country code — a raw
  // wa.me/06… link is dead. toWaPhone() (lib/phone.js, mirrors
  // backend/accounts/phone.py normalize_e164) refuses bare digits it cannot
  // resolve, so those return "" and the link stays hidden.
  const phone = toWaPhone(reservation?.phone || "");
  if (!phone) return "";
  const name = String(reservation?.name || t("ownerReservations.guestFallback")).trim();
  const text = encodeURIComponent(t("ownerReservations.whatsappTemplate", { name }));
  return `https://wa.me/${phone}?text=${text}`;
};

const statusClass = (status) => {
  if (status === "new") return "bg-amber-500/15 border-amber-500/40 text-amber-200";
  if (status === "contacted") return "bg-sky-500/15 border-sky-500/40 text-sky-200";
  if (status === "won") return "bg-emerald-500/15 border-emerald-500/40 text-emerald-200";
  if (status === "lost") return "bg-rose-500/15 border-rose-500/40 text-rose-200";
  if (status === "no_show") return "bg-violet-500/15 border-violet-500/40 text-violet-200";
  return "bg-slate-700/60 border-slate-600 text-slate-200";
};

const statusLabel = (status) => {
  if (status === "new") return t("ownerReservations.new");
  if (status === "contacted") return t("ownerReservations.contacted");
  if (status === "won") return t("ownerReservations.confirmed");
  if (status === "lost") return t("ownerReservations.unavailable");
  if (status === "no_show") return t("ownerReservations.noShow");
  return status ? String(status) : "";
};

const slaClass = (slaState) => {
  if (slaState === "overdue") return "bg-rose-500/15 border-rose-500/40 text-rose-200";
  if (slaState === "due_soon") return "bg-amber-500/15 border-amber-500/40 text-amber-200";
  if (slaState === "on_track") return "bg-emerald-500/15 border-emerald-500/40 text-emerald-200";
  if (slaState === "resolved") return "bg-slate-700/60 border-slate-600 text-slate-300";
  return "bg-slate-800/80 border-slate-700 text-slate-400";
};

const slaLabel = (reservation) => {
  const state = String(reservation?.sla_state || "");
  if (state === "overdue") {
    const minutes = Number(reservation?.sla_minutes_overdue || 0);
    return minutes > 0 ? `${t("ownerReservations.statusOverdue")} ${minutes}m` : t("ownerReservations.statusOverdue");
  }
  if (state === "due_soon") return t("ownerReservations.statusDueSoon");
  if (state === "on_track") return t("ownerReservations.statusOnTrack");
  if (state === "resolved") return t("ownerReservations.statusResolved");
  return t("ownerReservations.noSla");
};

const reminderStatusClass = (status) => {
  if (status === "opened") return "bg-emerald-500/15 border-emerald-500/40 text-emerald-200";
  if (status === "failed") return "bg-rose-500/15 border-rose-500/40 text-rose-200";
  if (status === "sent") return "bg-amber-500/15 border-amber-500/40 text-amber-200";
  return "bg-slate-700/60 border-slate-600 text-slate-300";
};

const reminderStatusLabel = (status) => {
  if (status === "opened") return t("ownerReservations.opened");
  if (status === "failed") return t("ownerReservations.failed");
  if (status === "sent") return t("ownerReservations.sent");
  return t("ownerReservations.unknown");
};

const timelineActionLabel = (action) => {
  const normalized = String(action || "").toLowerCase();
  if (normalized.includes("status")) return t("ownerReservations.timelineActionStatusChange");
  if (normalized.includes("note")) return t("ownerReservations.timelineActionNote");
  if (normalized.includes("reminder")) return t("ownerReservations.timelineActionReminder");
  return action ? String(action) : t("ownerReservations.timelineActionUnknown");
};

const reservationCardClass = (reservation) => {
  if (reservation?.last_reminder_status === "failed") return "border-rose-500/70";
  if (reservation?.last_reminder_status === "opened") return "border-emerald-500/60";
  if (reservation?.last_reminder_status === "sent") return "border-amber-500/60";
  return "border-slate-800";
};

const isUpdating = (id) => Boolean(updating.value[id]);
const isReminderSending = (id) => Boolean(reminderLoading.value[id]);
const isSelected = (id) => selectedIds.value.includes(id);
const isTimelineOpen = (id) => Boolean(timelineOpen.value[id]);
const isTimelineLoading = (id) => Boolean(timelineLoading.value[id]);
const isTimelineSubmitting = (id) => Boolean(timelineSubmitting.value[id]);
const timelineFor = (id) => (Array.isArray(timelineItems.value[id]) ? timelineItems.value[id] : []);
const canSendReminder = (reservation) => Boolean(whatsappHref(reservation)) && reservation?.status !== "lost";

const buildFilterParams = () => {
  const params = {};
  if (statusFilter.value) params.status = statusFilter.value;
  if (reminderFilter.value) params.reminder_status = reminderFilter.value;
  if (searchQuery.value) params.q = searchQuery.value;
  if (dateFrom.value) params.from = dateFrom.value;
  if (dateTo.value) params.to = dateTo.value;
  return params;
};

const buildListParams = () => ({
  ...buildFilterParams(),
  page: page.value,
  page_size: pageSize.value,
});

const isDefaultReservationView = () =>
  !statusFilter.value &&
  !reminderFilter.value &&
  !searchQuery.value &&
  !dateFrom.value &&
  !dateTo.value &&
  page.value === 1;

const fetchReservations = async ({ silent = false } = {}) => {
  if (!silent) loading.value = true;
  error.value = "";
  try {
    const res = await api.get("/owner/reservations/", { params: buildListParams() });
    const payload = res?.data || {};
    if (Array.isArray(payload)) {
      reservations.value = payload;
      pagination.value = {
        page: 1,
        page_size: payload.length,
        total: payload.length,
        pages: 1,
        has_next: false,
        has_prev: false,
      };
    } else {
      reservations.value = Array.isArray(payload.results) ? payload.results : [];
      pagination.value = payload.pagination || pagination.value;
      page.value = Number(pagination.value.page || page.value);
      if (payload.counts) serverCounts.value = { ...serverCounts.value, ...payload.counts };
    }
    selectedIds.value = [];
    // Keep the default-view cache warm with the freshest data.
    if (isDefaultReservationView()) {
      writeCache(RES_CACHE, {
        reservations: reservations.value,
        pagination: pagination.value,
        counts: serverCounts.value,
      });
    }
  } catch (err) {
    const message = parseApiError(err, t("ownerReservations.loadFailed"));
    error.value = message;
    if (!silent) toast.show(message, "error");
  } finally {
    if (!silent) loading.value = false;
  }
};

const updateStatus = async (reservation, status) => {
  const id = reservation?.id;
  if (!id) return;
  if (status === "no_show" || status === "lost") {
    const ok = await confirm({
      title: status === "no_show"
        ? t("ownerReservations.confirmNoShowTitle")
        : t("ownerReservations.confirmLostTitle"),
      body: t("ownerReservations.confirmSingleBody"),
      confirmLabel: status === "no_show"
        ? t("ownerReservations.markNoShow")
        : t("ownerReservations.markUnavailable"),
      danger: true,
    });
    if (!ok) return;
  }
  updating.value = { ...updating.value, [id]: true };
  try {
    await api.put(`/owner/reservations/${id}/`, { status });
    toast.show(t("ownerReservations.updatedReservation"), "success");
    await fetchReservations();
  } catch (err) {
    toast.show(parseApiError(err, t("ownerReservations.updateReservationFailed")), "error");
  } finally {
    const clone = { ...updating.value };
    delete clone[id];
    updating.value = clone;
  }
};

const sendReminder = async (reservation) => {
  const id = reservation?.id;
  if (!id || !canSendReminder(reservation)) return;
  reminderLoading.value = { ...reminderLoading.value, [id]: true };
  try {
    const res = await api.post(`/owner/reservations/${id}/reminder/`, {});
    const fallback = whatsappHref(reservation);
    const link = safeExternalUrl(res?.data?.whatsapp_link || fallback || "");
    const reminderId = Number(res?.data?.id || 0);
    let popup = null;
    if (link) {
      popup = window.open(link, "_blank", "noopener,noreferrer");
    }
    // B-06: the backend records the reminder as PREPARED only (status "sent":
    // the wa.me link was generated and handed to the owner). Whether the popup
    // opened says nothing about the guest receiving anything, and a blocked
    // popup says nothing about failure — the link may still be copied and sent.
    // So no reminder-result is posted here: the entry joins the pending list
    // and the owner confirms the real outcome from the banner (B-07).
    if (reminderId > 0) {
      const entry = { lead_id: id, reminder_id: reminderId, whatsapp_link: link };
      if (!pendingReminderReconciliation.value.some((item) => Number(item.reminder_id) === reminderId)) {
        pendingReminderReconciliation.value = [...pendingReminderReconciliation.value, entry];
        persistPendingReminders();
      }
    }
    if (popup) {
      toast.show(t("ownerReservations.reminderPrepared"), "success");
    } else {
      if (link && navigator?.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(link);
        } catch {
          // Ignore clipboard errors and still show fallback guidance.
        }
      }
      toast.show(t("ownerReservations.reminderPreparedCopied"), "info");
    }
    await fetchReservations();
    if (isTimelineOpen(id)) {
      await fetchTimeline(id);
    }
  } catch (err) {
    toast.show(parseApiError(err, t("ownerReservations.prepareReminderFailed")), "error");
  } finally {
    const clone = { ...reminderLoading.value };
    delete clone[id];
    reminderLoading.value = clone;
  }
};

const bulkRetryReminders = async () => {
  if (!selectedIds.value.length) return;
  bulkReminderLoading.value = true;
  try {
    const res = await api.post("/owner/reservations/bulk-reminder/", {
      ids: selectedIds.value,
      require_failed_last_reminder: reminderFilter.value === "failed",
    });
    const payload = res?.data || {};
    const preparedCount = Number(payload.prepared_count || 0);
    const skippedNoPhone = Array.isArray(payload.skipped_no_phone_ids) ? payload.skipped_no_phone_ids.length : 0;
    const skippedUnavailable = Array.isArray(payload.skipped_unavailable_ids) ? payload.skipped_unavailable_ids.length : 0;
    const skippedNotFailed = Array.isArray(payload.skipped_not_failed_ids) ? payload.skipped_not_failed_ids.length : 0;
    const results = Array.isArray(payload.results) ? payload.results : [];
    const links = results.map((item) => safeExternalUrl(item?.whatsapp_link || "")).filter(Boolean);
    const missingCount = Array.isArray(payload.missing_ids) ? payload.missing_ids.length : 0;
    // B-07: every prepared reminder stays pending until the owner confirms its
    // real outcome from the banner — including the first one. The old code
    // auto-marked the first item opened/failed from the popup alone (B-06) and
    // dropped the rest from memory on navigation; the pending list is now
    // persisted (localStorage) and only shrinks via reconciliation.
    const seenReminderIds = new Set(pendingReminderReconciliation.value.map((item) => Number(item.reminder_id)));
    const fresh = results.filter((item) => !seenReminderIds.has(Number(item.reminder_id)));
    if (fresh.length) {
      pendingReminderReconciliation.value = [...pendingReminderReconciliation.value, ...fresh];
      persistPendingReminders();
    }

    let firstPopup = null;
    if (links.length) {
      firstPopup = window.open(links[0], "_blank", "noopener,noreferrer");
    }
    if (links.length && navigator?.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(links.join("\n"));
      } catch {
        // Ignore clipboard errors and keep summary toast.
      }
    }
    if (!preparedCount) {
      toast.show(t("ownerReservations.noRemindersPrepared"), "info");
    } else if (firstPopup && links.length > 1) {
      // Only the first link is auto-opened; the rest were copied to the clipboard
      // and still need to be sent manually, so say so explicitly.
      toast.show(t("ownerReservations.preparedFirstOpenedRestCopied", { count: preparedCount }), "success");
    } else if (firstPopup) {
      toast.show(t("ownerReservations.preparedAndOpened", { count: preparedCount }), "success");
    } else {
      toast.show(t("ownerReservations.preparedAndCopied", { count: preparedCount }), "info");
    }

    if (missingCount) {
      // Stale selection: some selected reservations no longer exist server-side.
      // They were NOT prepared — the owner refreshes the list and retries them.
      toast.show(
        t("ownerReservations.bulkPreparedWithMissing", { prepared: preparedCount, missing: missingCount }),
        "info"
      );
    }

    if (skippedNoPhone || skippedUnavailable || skippedNotFailed) {
      toast.show(
        t("ownerReservations.skippedSummary", {
          noPhone: skippedNoPhone,
          unavailable: skippedUnavailable,
          notFailed: skippedNotFailed,
        }),
        "info"
      );
    }

    await fetchReservations();
    for (const reservationId of Object.keys(timelineOpen.value)) {
      const parsed = Number(reservationId);
      if (Number.isFinite(parsed) && parsed > 0) {
        await fetchTimeline(parsed);
      }
    }
  } catch (err) {
    toast.show(parseApiError(err, t("ownerReservations.prepareBulkReminderFailed")), "error");
  } finally {
    bulkReminderLoading.value = false;
  }
};

const clearPendingReminderReconciliation = async () => {
  if (!pendingReminderReconciliation.value.length) return;
  const ok = await confirm({
    title: t("ownerReservations.clearPendingConfirmTitle", { count: pendingReminderReconciliation.value.length }),
    body: t("ownerReservations.clearPendingConfirmBody"),
    confirmLabel: t("ownerReservations.clearPending"),
    danger: true,
  });
  if (!ok) return;
  pendingReminderReconciliation.value = [];
  persistPendingReminders();
};

const reconcilePendingReminders = async (status) => {
  if (!pendingReminderReconciliation.value.length) return;
  bulkReconcileLoading.value = true;
  try {
    const items = pendingReminderReconciliation.value.map((item) => ({
      lead_id: item.lead_id,
      reminder_id: item.reminder_id,
      status,
      error: status === "failed" ? t("ownerReservations.markFailed") : "",
    }));
    const res = await api.post("/owner/reservations/bulk-reminder-result/", { items });
    // B-07: reconcile per item. Updated and already-reconciled rows leave the
    // pending list; rows the backend could not find STAY pending (persisted) so
    // they can be retried instead of being silently dropped as "reconciled".
    const updated = Array.isArray(res?.data?.updated) ? res.data.updated : [];
    const alreadyReconciled = Array.isArray(res?.data?.already_reconciled) ? res.data.already_reconciled : [];
    const resolved = new Set(
      [...updated, ...alreadyReconciled].map((item) => `${item.lead_id}:${item.reminder_id}`)
    );
    pendingReminderReconciliation.value = pendingReminderReconciliation.value.filter(
      (item) => !resolved.has(`${item.lead_id}:${item.reminder_id}`)
    );
    persistPendingReminders();
    const updatedCount = Number(res?.data?.updated_count || updated.length);
    const alreadyCount = Number(res?.data?.already_reconciled_count || alreadyReconciled.length);
    const remainingCount = pendingReminderReconciliation.value.length;
    if (remainingCount) {
      toast.show(
        t("ownerReservations.reconciledPartially", { updated: updatedCount, remaining: remainingCount }),
        "info"
      );
    } else if (alreadyCount) {
      toast.show(
        t("ownerReservations.reconciledAlreadyMarked", { updated: updatedCount, already: alreadyCount }),
        "success"
      );
    } else {
      toast.show(t("ownerReservations.reconciled", { updated: updatedCount }), "success");
    }
    await fetchReservations();
    for (const reservationId of Object.keys(timelineOpen.value)) {
      const parsed = Number(reservationId);
      if (Number.isFinite(parsed) && parsed > 0) {
        await fetchTimeline(parsed);
      }
    }
  } catch (err) {
    toast.show(parseApiError(err, t("ownerReservations.reconcileFailed")), "error");
  } finally {
    bulkReconcileLoading.value = false;
  }
};

const bulkUpdateStatus = async (status) => {
  if (!selectedIds.value.length) return;
  bulkUpdating.value = true;
  try {
    const res = await api.post("/owner/reservations/bulk-status/", {
      ids: selectedIds.value,
      status,
    });
    const updatedCount = Number(res?.data?.updated_count || 0);
    const missingCount = Array.isArray(res?.data?.missing_ids) ? res.data.missing_ids.length : 0;
    toast.show(
      missingCount
        ? t("ownerReservations.bulkUpdatedWithMissing", { updated: updatedCount, missing: missingCount })
        : t("ownerReservations.bulkUpdated", { updated: updatedCount }),
      "success"
    );
    await fetchReservations();
  } catch (err) {
    toast.show(parseApiError(err, t("ownerReservations.bulkUpdateFailed")), "error");
  } finally {
    bulkUpdating.value = false;
  }
};

const runBulkAction = async () => {
  if (!selectedIds.value.length) return;
  if (bulkAction.value === "no_show" || bulkAction.value === "lost") {
    const ok = await confirm({
      title: t("ownerReservations.bulkConfirmTitle", { count: selectedIds.value.length }),
      body: t("ownerReservations.bulkConfirmBody"),
      confirmLabel: t("common.apply"),
      danger: true,
    });
    if (!ok) return;
  }
  await bulkUpdateStatus(bulkAction.value);
};

const toggleSelection = (id) => {
  if (selectedIds.value.includes(id)) {
    selectedIds.value = selectedIds.value.filter((item) => item !== id);
    return;
  }
  selectedIds.value = [...selectedIds.value, id];
};

const toggleSelectAllOnPage = () => {
  const pageIds = reservations.value.map((row) => row.id);
  if (!pageIds.length) return;
  if (allSelectedOnPage.value) {
    selectedIds.value = selectedIds.value.filter((id) => !pageIds.includes(id));
    return;
  }
  const merged = new Set([...selectedIds.value, ...pageIds]);
  selectedIds.value = Array.from(merged);
};

const toggleFailedRetryQueue = async () => {
  reminderFilter.value = reminderFilter.value === "failed" ? "" : "failed";
  page.value = 1;
  await fetchReservations();
};

let _searchDebounceTimer = null;
const onSearchInput = () => {
  clearTimeout(_searchDebounceTimer);
  _searchDebounceTimer = setTimeout(() => applyFilters(), 300);
};

const applyFilters = async () => {
  // Swap an inverted date range so the filter always makes sense, and say so
  // (B-18: matches OwnerOrders' dateRangeSwapped toast).
  if (dateFrom.value && dateTo.value && dateTo.value < dateFrom.value) {
    const tmp = dateFrom.value;
    dateFrom.value = dateTo.value;
    dateTo.value = tmp;
    toast.show(t("ownerReservations.dateRangeSwapped"), "info");
  }
  page.value = 1;
  await fetchReservations();
};

const clearFilters = async () => {
  statusFilter.value = "";
  reminderFilter.value = "";
  searchQuery.value = "";
  dateFrom.value = "";
  dateTo.value = "";
  page.value = 1;
  await fetchReservations();
};

const onPageSizeChange = async () => {
  page.value = 1;
  await fetchReservations();
};

const goPrevPage = async () => {
  if (!pagination.value.has_prev) return;
  page.value = Math.max(1, page.value - 1);
  await fetchReservations();
};

const goNextPage = async () => {
  if (!pagination.value.has_next) return;
  page.value += 1;
  await fetchReservations();
};

const fetchTimeline = async (reservationId, { more = false } = {}) => {
  const currentLimit = timelineLimit.value[reservationId] || TIMELINE_PAGE_SIZE;
  const limit = more
    ? Math.min(currentLimit + TIMELINE_PAGE_SIZE, TIMELINE_MAX_LIMIT)
    : currentLimit;
  timelineLimit.value = { ...timelineLimit.value, [reservationId]: limit };
  timelineLoading.value = { ...timelineLoading.value, [reservationId]: true };
  try {
    const res = await api.get(`/owner/reservations/${reservationId}/timeline/`, {
      params: { limit },
    });
    timelineItems.value = {
      ...timelineItems.value,
      [reservationId]: Array.isArray(res.data) ? res.data : [],
    };
  } catch (err) {
    toast.show(parseApiError(err, t("ownerReservations.loadTimelineFailed")), "error");
  } finally {
    const clone = { ...timelineLoading.value };
    delete clone[reservationId];
    timelineLoading.value = clone;
  }
};

const loadMoreTimeline = async (reservationId) => {
  await fetchTimeline(reservationId, { more: true });
};

// More entries may exist when the server filled the whole requested limit and
// the 200 cap has not been reached yet.
const hasMoreTimeline = (reservationId) => {
  const limit = timelineLimit.value[reservationId] || TIMELINE_PAGE_SIZE;
  return limit < TIMELINE_MAX_LIMIT && timelineFor(reservationId).length >= limit;
};

const isTimelineAtMax = (reservationId) => {
  const limit = timelineLimit.value[reservationId] || TIMELINE_PAGE_SIZE;
  return limit >= TIMELINE_MAX_LIMIT && timelineFor(reservationId).length >= TIMELINE_MAX_LIMIT;
};

const toggleTimeline = async (reservationId) => {
  const isOpen = isTimelineOpen(reservationId);
  if (isOpen) {
    const next = { ...timelineOpen.value };
    delete next[reservationId];
    timelineOpen.value = next;
    return;
  }
  timelineOpen.value = { ...timelineOpen.value, [reservationId]: true };
  if (!timelineItems.value[reservationId]) {
    await fetchTimeline(reservationId);
  }
};

const addTimelineNote = async (reservationId) => {
  const note = String(timelineNote.value[reservationId] || "").trim();
  if (!note) {
    timelineNoteError.value = { ...timelineNoteError.value, [reservationId]: t("ownerReservations.writeShortNote") };
    return;
  }
  timelineNoteError.value = { ...timelineNoteError.value, [reservationId]: "" };
  timelineSubmitting.value = { ...timelineSubmitting.value, [reservationId]: true };
  try {
    const res = await api.post(`/owner/reservations/${reservationId}/timeline/`, { note });
    const existing = timelineFor(reservationId);
    timelineItems.value = {
      ...timelineItems.value,
      [reservationId]: [res.data, ...existing],
    };
    timelineNote.value = { ...timelineNote.value, [reservationId]: "" };
    toast.show(t("ownerReservations.noteAdded"), "success");
  } catch (err) {
    toast.show(parseApiError(err, t("ownerReservations.addTimelineFailed")), "error");
  } finally {
    const clone = { ...timelineSubmitting.value };
    delete clone[reservationId];
    timelineSubmitting.value = clone;
  }
};

const parseFilename = (contentDisposition) => {
  const value = String(contentDisposition || "");
  const match = /filename\*?=(?:UTF-8''|")?([^";]+)/i.exec(value);
  if (!match?.[1]) return "reservations.csv";
  return decodeURIComponent(match[1]).replace(/"/g, "").trim() || "reservations.csv";
};

const exportCsv = async () => {
  exporting.value = true;
  try {
    const response = await api.get("/owner/reservations/export/", {
      params: buildFilterParams(),
      responseType: "blob",
    });
    const contentDisposition = response?.headers?.["content-disposition"];
    const filename = parseFilename(contentDisposition);
    const blob = response?.data instanceof Blob ? response.data : new Blob([response?.data || ""], { type: "text/csv" });
    const objectUrl = window.URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.URL.revokeObjectURL(objectUrl);
    toast.show(t("ownerReservations.exportReady"), "success");
  } catch {
    toast.show(t("ownerReservations.exportFailed"), "error");
  } finally {
    exporting.value = false;
  }
};

// ── Waitlist ──────────────────────────────────────────────────────────────────
const waitlistDate = ref("");
const waitlistLoading = ref(false);
const waitlistError = ref(false);
const waitlistEntries = ref([]);

const fetchWaitlist = async () => {
  waitlistLoading.value = true;
  waitlistError.value = false;
  try {
    const params = {};
    if (waitlistDate.value) params.date = waitlistDate.value;
    const res = await api.get("/owner/waitlist/", { params });
    waitlistEntries.value = res.data?.results ?? [];
  } catch {
    waitlistError.value = true;
  } finally {
    waitlistLoading.value = false;
  }
};

onMounted(() => {
  // B-07: resume prepared reminders left pending in a previous visit.
  loadPendingReminders();
  if (pendingReminderReconciliation.value.length) {
    toast.show(
      t("ownerReservations.pendingRemindersRestored", { count: pendingReminderReconciliation.value.length }),
      "info"
    );
  }
  // Instant first paint from cache (default view only), then revalidate silently.
  const cached = isDefaultReservationView() ? readCache(RES_CACHE) : null;
  if (cached) {
    reservations.value = Array.isArray(cached.reservations) ? cached.reservations : [];
    pagination.value = cached.pagination || pagination.value;
    if (cached.counts) serverCounts.value = { ...serverCounts.value, ...cached.counts };
    fetchReservations({ silent: true });
  } else {
    fetchReservations();
  }
  fetchWaitlist();
});

// Kept alive (see OwnerLayout) — onMounted won't re-run on revisit, so silently
// revalidate the list (and waitlist) when the user navigates back to this page.
let reservationsActivatedOnce = false;
onActivated(() => {
  if (!reservationsActivatedOnce) {
    reservationsActivatedOnce = true; // first activation pairs with onMounted
    return;
  }
  fetchReservations({ silent: true });
  fetchWaitlist();
});
</script>

<style scoped>
.owner-res-icon {
  width: 0.84rem;
  height: 0.84rem;
}

@media (max-width: 640px) {
  .owner-action-btn {
    min-height: 2.35rem;
    font-size: 0.74rem;
    letter-spacing: 0.01em;
  }
}
</style>
