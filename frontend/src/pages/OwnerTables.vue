<template>
  <section class="space-y-4 ui-safe-bottom pb-24 sm:space-y-6 sm:pb-6">
    <header class="no-print ui-hero-ribbon ui-reveal px-4 py-4 md:px-6 md:py-5">
      <div class="flex flex-wrap items-center justify-between gap-4">
        <div class="min-w-0 flex-1 space-y-2">
          <p class="ui-kicker">{{ t("ownerTables.kicker") }}</p>
          <h1 class="ui-display text-2xl font-bold text-white sm:text-3xl leading-tight tracking-tight">{{ t("ownerTables.title") }}</h1>
          <div class="ui-scroll-row min-w-0 gap-1.5">
            <span class="ui-data-strip tabular-nums">{{ t("ownerTables.tableLinksCount", { count: tables.length }) }}</span>
            <span class="ui-data-strip tabular-nums">
              <span class="inline-block h-2 w-2 rounded-full bg-emerald-400/80" aria-hidden="true"></span>
              {{ t("ownerTables.activeTables") }}: {{ activeTablesCount }}
            </span>
            <span class="ui-data-strip tabular-nums">{{ t("ownerTables.disabledTables") }}: {{ Math.max(tables.length - activeTablesCount, 0) }}</span>
            <span v-if="totalOpenOrders > 0" class="ui-data-strip tabular-nums">
              <span class="inline-block h-2 w-2 rounded-full bg-amber-400/80" aria-hidden="true"></span>
              {{ t("ownerTables.openOrdersTotal", { count: totalOpenOrders }) }}
            </span>
            <svg v-if="updating" class="h-3.5 w-3.5 shrink-0 animate-spin text-slate-400" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
              <path d="M13.5 8a5.5 5.5 0 1 1-1.1-3.3M13.5 2v3.5H10"/>
            </svg>
            <span aria-live="polite" class="sr-only">{{ updating ? t("ownerTables.refreshing") : "" }}</span>
          </div>
        </div>
        <div class="grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto sm:flex-wrap sm:justify-end">
          <button class="ui-btn-primary w-full sm:w-auto" @click="openSetup('create')">
            <AppIcon name="plus" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.create") }}
          </button>
          <button class="ui-btn-outline w-full sm:w-auto" :disabled="loading" @click="fetchTables">
            <AppIcon name="refresh" class="owner-table-icon" aria-hidden="true" />
            {{ loading ? t("ownerTables.refreshing") : t("common.refresh") }}
          </button>
        </div>
      </div>
    </header>

    <div class="no-print ui-toolbar-band px-4 py-3 sm:px-5 sm:py-4">
      <div class="ui-toolbar-grid">
        <div class="grid gap-2.5 md:grid-cols-[minmax(0,1fr),220px] md:items-center">
          <label class="text-sm text-slate-300">
            <span class="sr-only">{{ t("common.search") }}</span>
            <input
              v-model.trim="searchQuery"
              type="search"
              class="ui-input"
              enterkeyhint="search"
              :placeholder="t('common.search')"
            />
          </label>
          <label class="text-sm text-slate-300">
            <span class="sr-only">{{ t("ownerTables.statusFilter") }}</span>
            <select v-model="statusFilter" class="ui-input">
              <option value="all">{{ t("ownerTables.statusAll") }}</option>
              <option value="active">{{ t("ownerTables.activeTables") }}</option>
              <option value="disabled">{{ t("ownerTables.disabledTables") }}</option>
              <option value="dirty">{{ t("ownerTables.dirtyTables") }}</option>
              <option value="occupied">{{ t("ownerTables.occupiedTables") }}</option>
              <option value="reserved">{{ t("ownerTables.reservedTables") }}</option>
            </select>
          </label>
        </div>
        <div class="hidden ui-scroll-row min-w-0 md:flex">
          <!-- POS-UX-45: the header already has a Refresh button — no duplicate here. -->
          <button class="ui-btn-outline px-3 py-1.5 text-xs" :disabled="!tables.length" @click="exportCsv">
            <AppIcon name="download" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.exportCsv") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs" :disabled="!tables.length" @click="downloadHtmlPack">
            <AppIcon name="menu" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.htmlPack") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs" :disabled="!tables.length" @click="printCards">
            <AppIcon name="print" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.printCards") }}
          </button>
        </div>
      </div>
      <div class="mt-2.5 ui-scroll-row min-w-0 gap-1.5 text-xs text-slate-400">
        <span class="ui-data-strip tabular-nums">{{ t("ownerTables.tableLinksCount", { count: filteredTables.length }) }}</span>
        <span v-if="searchQuery" class="ui-data-strip">{{ t("common.search") }}: {{ searchQuery }}</span>
        <span v-if="statusFilter !== 'all'" class="ui-data-strip">
          {{ statusFilterLabel() }}
        </span>
      </div>
      <details class="mt-3 rounded-xl border border-slate-800/80 bg-slate-950/35 p-2.5 md:hidden">
        <summary class="cursor-pointer select-none text-xs font-semibold uppercase tracking-[0.16em] text-slate-300">
          {{ t("ownerTables.moreActions") }}
        </summary>
        <div class="mt-2.5 grid grid-cols-2 gap-2">
          <button class="ui-btn-outline px-3 py-1.5 text-xs" :disabled="!tables.length" @click="exportCsv">
            <AppIcon name="download" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.exportCsv") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs" :disabled="!tables.length" @click="downloadHtmlPack">
            <AppIcon name="menu" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.htmlPack") }}
          </button>
          <button class="ui-btn-outline col-span-2 px-3 py-1.5 text-xs" :disabled="!tables.length" @click="printCards">
            <AppIcon name="print" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.printCards") }}
          </button>
        </div>
      </details>
    </div>

    <!-- Floor sections — assign tables to waiters so table orders route to them -->
    <OwnerFloorSections v-if="tables.length" :tables="tables" class="no-print" />

    <div class="print-only rounded-xl border border-slate-300 bg-white p-4 text-slate-900">
      <p class="text-xs uppercase tracking-[0.2em] text-slate-500">{{ t("ownerTables.cardsTitle") }}</p>
      <h3 class="mt-1 text-2xl font-semibold">{{ tenantName }}</h3>
      <p class="mt-1 text-xs text-slate-500">{{ t("ownerTables.generatedAt", { date: generatedAt }) }}</p>
    </div>

    <!-- Load error (only when there's no cached data to fall back on — fetchTables
         sets `error` only when the cache is empty). Without this, a failed fetch fell
         through to the "create your first link" empty state below, making a network
         failure indistinguishable from a genuinely empty account. Mirrors
         OwnerReservations' list error state. -->
    <article v-if="error && !tables.length && !loading" role="alert" class="ui-reveal flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3.5">
      <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
        <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
      </svg>
      <p id="owner-tables-list-error" class="flex-1 text-sm text-red-300">{{ error }}</p>
      <button
        class="ui-press shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
        aria-describedby="owner-tables-list-error"
        @click="fetchTables"
      >{{ t('common.retry') }}</button>
    </article>

    <article v-else-if="!tables.length && !loading" class="ui-empty-state space-y-4 text-center">
      <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl border border-slate-700/60 bg-slate-900/80 text-slate-200 shadow-sm">
        <AppIcon name="qr" class="h-6 w-6" aria-hidden="true" />
      </div>
      <div class="space-y-1.5">
        <p class="ui-kicker">{{ t("ownerTables.cardsTitle") }}</p>
        <p class="text-base font-semibold text-slate-100">{{ t("ownerTables.noLinks") }}</p>
        <p class="ui-subtle mx-auto max-w-xs text-xs leading-relaxed">{{ t("ownerTables.description") }}</p>
      </div>
      <button class="ui-btn-primary mx-auto justify-center px-5 py-2.5 text-sm" @click="openSetup('create')">
        <AppIcon name="plus" class="owner-table-icon" aria-hidden="true" />
        {{ t("ownerTables.create") }}
      </button>
    </article>

    <article v-else-if="!filteredTables.length && !loading" class="ui-empty-state space-y-4 text-center">
      <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl border border-slate-700/60 bg-slate-900/80 text-slate-200 shadow-sm">
        <AppIcon name="search" class="h-6 w-6" aria-hidden="true" />
      </div>
      <div class="space-y-1.5">
        <p class="ui-kicker">{{ t("common.search") }}</p>
        <p class="text-base font-semibold text-slate-100">
          <span class="tabular-nums">0 / {{ tables.length }}</span>
        </p>
        <p class="ui-subtle mx-auto max-w-xs text-xs leading-relaxed">{{ t("ownerTables.noFilterResults") }}</p>
      </div>
      <button class="ui-btn-outline mx-auto justify-center px-5 py-2.5 text-sm" @click="searchQuery = ''; statusFilter = 'all'">
        <AppIcon name="close" class="owner-table-icon" aria-hidden="true" />
        {{ t("common.clear") }}
      </button>
    </article>

    <!-- Loading skeleton grid -->
    <div v-if="loading" class="grid gap-3 sm:grid-cols-2 sm:gap-4 2xl:grid-cols-3" aria-busy="true" role="status" :aria-label="t('ownerTables.refreshing')">
      <div v-for="i in 3" :key="i" class="animate-pulse space-y-4 rounded-2xl border border-slate-800/80 bg-slate-950/70 p-4">
        <div class="rounded-xl border border-slate-800 bg-slate-950/55 p-3.5 space-y-2.5">
          <div class="flex items-center gap-2">
            <div class="h-6 w-6 rounded-full bg-slate-800/60" />
            <div class="h-2.5 w-24 rounded bg-slate-700/50" />
          </div>
          <div class="h-5 w-36 rounded bg-slate-800/60" />
          <div class="h-2.5 w-28 rounded bg-slate-800/40" />
        </div>
        <div class="mx-auto h-40 w-40 rounded-xl bg-slate-800/50" />
        <div class="space-y-1.5 px-0.5">
          <div class="h-2.5 w-3/4 rounded bg-slate-800/50" />
          <div class="h-2.5 w-full rounded bg-slate-800/40" />
        </div>
        <div class="flex items-center justify-between gap-2">
          <div class="h-6 w-20 rounded-full bg-slate-800/50" />
          <div class="h-7 w-16 rounded-lg bg-slate-800/40" />
        </div>
      </div>
    </div>

    <div v-else class="grid min-w-0 gap-3 sm:grid-cols-2 sm:gap-4 2xl:grid-cols-3">
      <article
        v-for="(table, index) in filteredTables"
        :key="table.id"
        class="table-card ui-spotlight-card ui-reveal min-w-0 space-y-4 p-4"
        :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
      >
        <!-- Card header — tenant brand + table name -->
        <div class="rounded-xl border border-slate-800/80 bg-slate-950/55 p-3.5">
          <div class="flex items-center gap-2">
            <img
              v-if="logoUrl"
              :src="logoUrl"
              :alt="t('ownerTables.logoAlt')"
              class="h-7 w-7 shrink-0 rounded-full border border-slate-700 object-cover"
              loading="lazy"
              decoding="async"
              @error="$event.target.style.display='none'"
            />
            <p class="min-w-0 truncate text-[10px] font-bold uppercase tracking-[0.2em] text-slate-400">{{ tenantName }}</p>
          </div>
          <p class="mt-2 truncate text-xl font-semibold leading-snug text-slate-100">{{ table.label }}</p>
          <p class="mt-0.5 text-xs text-slate-500"><span class="text-slate-500">{{ t("ownerTables.slug") }}</span> <span class="font-mono text-slate-400">{{ table.slug }}</span></p>
        </div>

        <!-- QR code block -->
        <div class="mx-auto w-fit rounded-2xl border border-slate-700/80 bg-white p-2.5 shadow-sm">
          <img
            v-if="tableQrSrc(table)"
            :src="tableQrSrc(table)"
            :alt="t('ownerTables.qrAlt', { label: table.label })"
            class="h-36 w-36 rounded-sm sm:h-40 sm:w-40"
            loading="lazy"
            decoding="async"
          />
          <div
            v-else
            class="flex h-36 w-36 items-center justify-center rounded-sm bg-slate-100 text-center text-[11px] font-medium text-slate-500 sm:h-40 sm:w-40"
          >
            {{ t("ownerTables.generating") }}
          </div>
        </div>

        <!-- Links -->
        <div class="space-y-1.5 text-xs">
          <p class="text-slate-400">{{ t("ownerTables.scanHint", { table: table.label }) }}</p>
          <a :href="tableShortUrl(table)" target="_blank" rel="noopener noreferrer" class="block break-all font-medium text-[var(--color-secondary)] hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]">
            {{ tableShortUrl(table) }}
          </a>
        </div>

        <!-- Status + print credit -->
        <div class="flex items-center justify-between gap-2">
          <span
            class="ui-status-pill text-[11px]"
            :class="table.is_active ? 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300' : 'border-slate-700/70 bg-slate-800/40 text-slate-500'"
          >
            <span class="inline-block h-1.5 w-1.5 rounded-full" :class="table.is_active ? 'bg-emerald-400' : 'bg-slate-600'" aria-hidden="true"></span>
            {{ table.is_active ? t("ownerTables.active") : t("ownerTables.disabledState") }}
          </span>
          <!-- U6 / R10-04: operational floor status from the stored TableLink.status
               (open/occupied/dirty/reserved) — the server source of truth, set at
               Confirm and on settle; never re-derived here from open_orders, so a
               dirty table stays visible with zero live orders. Hidden when the
               payload predates the field (stale 5-min cache) rather than guessed.
               Labels reuse waiterPage.tableStatus_* (all locales, same words as
               the waiter floor tiles). -->
          <span
            v-if="table.status"
            class="ui-status-pill text-[11px]"
            :class="tableStatusPillClass(table.status)"
          >
            <span class="inline-block h-1.5 w-1.5 rounded-full" :class="tableStatusDotClass(table.status)" aria-hidden="true"></span>
            {{ t(`waiterPage.tableStatus_${table.status}`) }}
          </span>
          <span
            v-if="Number(table.open_orders) > 0"
            class="ui-status-pill border-amber-500/30 bg-amber-500/15 text-[11px] text-amber-300"
          >
            {{ t("ownerTables.openOrders", { count: table.open_orders }) }}
          </span>
          <p class="print-only text-[10px] uppercase tracking-[0.15em] text-slate-600">{{ t("ownerTables.poweredBy", { name: tenantName }) }}</p>
        </div>

        <!-- Mobile quick actions -->
        <div class="no-print grid grid-cols-2 gap-2 sm:hidden">
          <button class="ui-btn-outline owner-table-btn px-3 py-1.5 text-xs" @click.stop="copyShortUrl(table)">
            <AppIcon name="link" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.copyShort") }}
          </button>
          <button v-if="table.is_active" class="ui-btn-outline owner-table-btn px-3 py-1.5 text-xs" @click.stop="downloadQrPng(table)">
            <AppIcon name="download" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.downloadQr") }}
          </button>
        </div>

        <!-- Mobile more actions -->
        <details class="no-print rounded-xl border border-slate-800/80 bg-slate-950/45 p-2.5 sm:hidden">
          <summary class="cursor-pointer select-none text-xs font-semibold text-slate-300">{{ t("common.more") }}<span class="sr-only"> – {{ table.label }}</span></summary>
          <div class="mt-2.5 grid grid-cols-2 gap-2">
            <button class="ui-btn-outline owner-table-btn px-3 py-1.5 text-xs" @click.stop="copyQrUrl(table)">
              <AppIcon name="copy" class="owner-table-icon" aria-hidden="true" />
              {{ t("ownerTables.copyQr") }}
            </button>
            <button class="ui-btn-outline owner-table-btn px-3 py-1.5 text-xs disabled:opacity-60" :disabled="togglingId !== null || deletingId !== null" @click.stop="toggleTable(table)">
              {{ togglingId === table.id ? t("ownerTables.loading") : table.is_active ? t("ownerTables.disable") : t("ownerTables.enable") }}
            </button>
            <button class="ui-btn-outline owner-table-btn px-3 py-1.5 text-xs" @click.stop="printSingleTable(table)">
              <AppIcon name="print" class="owner-table-icon" aria-hidden="true" />
              {{ t("ownerTables.printSingle") }}
            </button>
            <button class="ui-btn-outline owner-table-btn px-3 py-1.5 text-xs" :disabled="setupBusy" @click.stop="openRename(table)">
              {{ t("ownerTables.rename") }}
            </button>
          </div>
          <!-- POS-UX-44: destructive action lives apart from the copy buttons. -->
          <div class="mt-2.5 border-t border-slate-800/60 pt-2.5">
            <button class="ui-btn-outline owner-table-btn w-full px-3 py-1.5 text-xs text-red-300 hover:border-red-400/60 disabled:opacity-60" :disabled="deletingId !== null || togglingId !== null" @click.stop="removeTable(table)">
              {{ t("ownerTables.delete") }}
            </button>
          </div>
        </details>

        <!-- Desktop action grid -->
        <div class="no-print hidden gap-2 sm:grid sm:grid-cols-2 lg:grid-cols-3">
          <button class="ui-btn-outline px-3 py-1.5 text-xs" @click.stop="copyShortUrl(table)">
            <AppIcon name="link" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.copyShort") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs" @click.stop="copyQrUrl(table)">
            <AppIcon name="copy" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.copyQr") }}
          </button>
          <button v-if="table.is_active" class="ui-btn-outline px-3 py-1.5 text-xs" @click.stop="downloadQrPng(table)">
            <AppIcon name="download" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.downloadQr") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs" @click.stop="printSingleTable(table)">
            <AppIcon name="print" class="owner-table-icon" aria-hidden="true" />
            {{ t("ownerTables.printSingle") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs" :disabled="setupBusy" @click.stop="openRename(table)">
            {{ t("ownerTables.rename") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-60" :disabled="togglingId !== null || deletingId !== null" @click.stop="toggleTable(table)">
            {{ togglingId === table.id ? t("ownerTables.loading") : table.is_active ? t("ownerTables.disable") : t("ownerTables.enable") }}
          </button>
        </div>
        <!-- POS-UX-44: destructive action lives apart from the copy buttons. -->
        <div class="no-print mt-2 flex justify-end border-t border-slate-800/60 pt-2">
          <button class="ui-btn-outline px-3 py-1.5 text-xs text-red-300 hover:border-red-400/60 disabled:opacity-60" :disabled="deletingId !== null || togglingId !== null" @click.stop="removeTable(table)">
            {{ t("ownerTables.delete") }}
          </button>
        </div>
      </article>
    </div>

    <Teleport to="body">
      <div
        v-if="setupOpen"
        class="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 p-4 backdrop-blur-sm"
        @click.self="closeSetup"
      >
        <div ref="setupDialogRef" role="dialog" aria-modal="true" :aria-busy="setupBusy" aria-labelledby="owner-tables-setup-dialog-title" class="w-full max-w-5xl max-h-[92dvh] overflow-y-auto rounded-2xl border border-slate-700/80 bg-slate-950 p-4 shadow-2xl sm:p-5">
          <!-- Dialog header -->
          <div class="mb-5 flex flex-wrap items-start justify-between gap-3 border-b border-slate-800/80 pb-4">
            <div class="min-w-0 space-y-0.5">
              <p class="ui-kicker">{{ t("ownerTables.kicker") }}</p>
              <h2 id="owner-tables-setup-dialog-title" class="text-lg font-semibold leading-snug text-white">
                {{ formMode === "create" ? t("ownerTables.createTable") : formMode === "bulk" ? t("ownerTables.bulkGenerate") : t("ownerTables.renameTable") }}
              </h2>
            </div>
            <button class="ui-btn-outline shrink-0 px-3 py-1.5 text-xs" :disabled="setupBusy" @click="closeSetup">
              <AppIcon name="close" class="owner-table-icon" aria-hidden="true" />
              {{ t("common.close") }}
            </button>
          </div>

          <div class="grid gap-4 lg:grid-cols-[220px_minmax(0,1fr)]">
            <!-- Mode sidebar -->
            <aside class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-3">
              <p class="ui-kicker mb-3">{{ t("common.apply") }}</p>
              <ul class="space-y-1.5" role="tablist" :aria-label="t('ownerTables.kicker')">
                <li>
                  <button
                    role="tab"
                    class="w-full rounded-lg border px-3 py-2.5 text-start text-sm font-semibold transition"
                    :class="formMode === 'create' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700/60 text-slate-300 hover:border-brand-secondary/60 hover:text-slate-100'"
                    :aria-selected="formMode === 'create'"
                    :disabled="setupBusy"
                    @click="formMode = 'create'"
                  >
                    {{ t("ownerTables.createTable") }}
                  </button>
                </li>
                <li>
                  <button
                    role="tab"
                    class="w-full rounded-lg border px-3 py-2.5 text-start text-sm font-semibold transition"
                    :class="formMode === 'bulk' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700/60 text-slate-300 hover:border-brand-secondary/60 hover:text-slate-100'"
                    :aria-selected="formMode === 'bulk'"
                    :disabled="setupBusy"
                    @click="formMode = 'bulk'"
                  >
                    {{ t("ownerTables.bulkGenerate") }}
                  </button>
                </li>
              </ul>
            </aside>

            <!-- Form panel -->
            <article class="rounded-xl border border-slate-800/80 bg-slate-900/40 p-4 sm:p-5">
              <template v-if="formMode === 'create'">
                <div class="space-y-1 pb-4 border-b border-slate-800/60">
                  <p class="ui-kicker">{{ t("ownerTables.create") }}</p>
                  <h3 class="text-base font-semibold text-slate-100">{{ t("ownerTables.createTable") }}</h3>
                </div>
                <div class="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-[1.5fr,120px,120px,auto] lg:items-end">
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.tableLabel") }}</span>
                    <input
                      ref="labelInputRef"
                      v-model.trim="newTable.label"
                      type="text"
                      maxlength="40"
                      class="ui-input"
                      :class="error ? 'border-red-400 focus:border-red-400 focus:ring-red-400/30' : ''"
                      :aria-invalid="error ? 'true' : 'false'"
                      :aria-describedby="error ? 'ownerTables-label-error' : undefined"
                      :placeholder="t('ownerTables.tableLabelPlaceholder')"
                      @input="error = ''"
                    />
                  </label>
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.position") }}</span>
                    <input
                      v-model.number="newTable.position"
                      type="number"
                      min="0"
                      class="ui-input"
                    />
                  </label>
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.active") }}</span>
                    <select v-model="newTable.is_active" class="ui-input">
                      <option :value="true">{{ t("ownerTables.yes") }}</option>
                      <option :value="false">{{ t("ownerTables.no") }}</option>
                    </select>
                  </label>
                  <button class="ui-btn-primary px-4 py-2 text-sm disabled:opacity-60" :disabled="creating" @click="createTable">
                    {{ creating ? t("ownerTables.adding") : t("ownerTables.addTable") }}
                  </button>
                </div>
              </template>

              <template v-else-if="formMode === 'bulk'">
                <div class="space-y-1 pb-4 border-b border-slate-800/60">
                  <p class="ui-kicker">{{ t("ownerTables.bulk") }}</p>
                  <h3 class="text-base font-semibold text-slate-100">{{ t("ownerTables.bulkGenerate") }}</h3>
                  <p class="text-sm text-slate-400 leading-relaxed">{{ t("ownerTables.bulkHint") }}</p>
                </div>
                <div class="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-[1fr,90px,90px,120px,120px,auto] xl:items-end">
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.prefix") }}</span>
                    <input
                      ref="bulkPrefixRef"
                      v-model.trim="bulk.prefix"
                      type="text"
                      maxlength="20"
                      class="ui-input"
                      :placeholder="t('ownerTables.prefixPlaceholder')"
                      :aria-invalid="errorField === 'prefix' ? 'true' : undefined"
                      :aria-describedby="errorField === 'prefix' ? 'ownerTables-label-error' : undefined"
                      @input="error = ''; errorField = ''"
                    />
                  </label>
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.startNumber") }}</span>
                    <input v-model.number="bulk.start" type="number" min="1" class="ui-input" />
                  </label>
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.count") }} <span class="font-normal text-slate-500">{{ t("ownerTables.countMax", { max: 120 }) }}</span></span>
                    <input ref="bulkCountRef" v-model.number="bulk.count" type="number" min="1" max="120" class="ui-input" :aria-invalid="errorField === 'count' ? 'true' : undefined" :aria-describedby="errorField === 'count' ? 'ownerTables-label-error' : undefined" @input="error = ''; errorField = ''" />
                  </label>
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.positionFrom") }}</span>
                    <input v-model.number="bulk.position_start" type="number" min="0" class="ui-input" />
                  </label>
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.active") }}</span>
                    <select v-model="bulk.is_active" class="ui-input">
                      <option :value="true">{{ t("ownerTables.yes") }}</option>
                      <option :value="false">{{ t("ownerTables.no") }}</option>
                    </select>
                  </label>
                  <button class="ui-btn-primary px-4 py-2 text-sm disabled:opacity-60" :disabled="generating" @click="generateTables">
                    {{ generating ? t("ownerTables.generating") : t("ownerTables.generate") }}
                  </button>
                </div>
              </template>
              <template v-else-if="formMode === 'rename'">
                <div class="space-y-1 pb-4 border-b border-slate-800/60">
                  <p class="ui-kicker">{{ t("ownerTables.rename") }}</p>
                  <h3 class="text-base font-semibold text-slate-100">{{ t("ownerTables.renameTable") }}</h3>
                  <p class="text-sm text-slate-400 leading-relaxed">{{ t("ownerTables.renameHint") }}</p>
                </div>
                <div class="mt-4 grid gap-3 sm:grid-cols-[1.5fr,auto] sm:items-end">
                  <label class="space-y-1.5 text-sm font-medium text-slate-300">
                    <span>{{ t("ownerTables.tableLabel") }}</span>
                    <input
                      ref="renameInputRef"
                      v-model.trim="renameLabel"
                      type="text"
                      maxlength="40"
                      class="ui-input"
                      :class="error ? 'border-red-400 focus:border-red-400 focus:ring-red-400/30' : ''"
                      :aria-invalid="error ? 'true' : 'false'"
                      :aria-describedby="error ? 'ownerTables-label-error' : undefined"
                      :placeholder="t('ownerTables.tableLabelPlaceholder')"
                      @input="error = ''; errorField = ''"
                      @keydown.enter="renameTable"
                    />
                  </label>
                  <button class="ui-btn-primary px-4 py-2 text-sm disabled:opacity-60" :disabled="renaming" @click="renameTable">
                    {{ renaming ? t("ownerTables.loading") : t("common.save") }}
                  </button>
                </div>
              </template>
              <div v-if="error" id="ownerTables-label-error" role="alert" class="mt-4 flex items-start gap-2.5 rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-3">
                <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
                <p class="flex-1 text-sm leading-relaxed text-red-200">{{ error }}</p>
              </div>
            </article>
          </div>
        </div>
      </div>
    </Teleport>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useFocusTrap } from "../composables/useFocusTrap";
import AppIcon from "../components/AppIcon.vue";
import OwnerFloorSections from "../components/OwnerFloorSections.vue";
import api, { extractApiErrorMessage } from "../lib/api";
import { useI18n } from "../composables/useI18n";
import { useToastStore } from "../stores/toast";
import { useTenantStore } from "../stores/tenant";
import { bustCache, isFresh, readCache, writeCache } from "../lib/staleCache";
import { csvSafeCell, escapeHtml } from "../lib/escape";

// Explicit name so <KeepAlive :exclude> in OwnerLayout reliably skips this page
// (has listener cleanup that must run on unmount).
defineOptions({ name: "OwnerTables" });

const toast = useToastStore();
const tenant = useTenantStore();
const { t, currentLocale } = useI18n();

const TABLES_CACHE_KEY = "owner.tables";
const TABLES_TTL_MS = 5 * 60 * 1000; // 5 min

const loading = ref(false);
const updating = ref(false);
const creating = ref(false);
const generating = ref(false);
const tables = ref([]);
const qrDataUrls = ref({});
const error = ref("");
const setupOpen = ref(false);
const setupDialogRef = ref(null);
useFocusTrap(setupDialogRef, setupOpen, { onEscape: () => closeSetup() });
const formMode = ref("create");
const labelInputRef = ref(null);
const searchQuery = ref("");
const statusFilter = ref("all");
const { confirm } = useConfirmModal();
const togglingId = ref(null);
const deletingId = ref(null);
const renameTarget = ref(null);
const renameLabel = ref("");
const renaming = ref(false);
const renameInputRef = ref(null);
// Heavy35-A: setup dialog busy across create/bulk/rename; errorField names
// the client-validated field (label/prefix/count), server errors stay
// banner-only.
const setupBusy = computed(() => creating.value || generating.value || renaming.value);
const errorField = ref("");
const bulkPrefixRef = ref(null);
const bulkCountRef = ref(null);
const newTable = reactive({
  label: "",
  position: 0,
  is_active: true,
});
const bulk = reactive({
  prefix: t("ownerTables.defaultPrefix"),
  start: 1,
  count: 12,
  position_start: 0,
  is_active: true,
});

const tenantName = computed(() => {
  const profileName = String(tenant.meta?.profile?.restaurant_name || "").trim();
  if (profileName) return profileName;
  const brandName = String(tenant.meta?.name || "").trim();
  if (brandName) return brandName;
  return t("ownerTables.defaultRestaurantName");
});
const logoUrl = computed(() => String(tenant.meta?.profile?.logo_url || "").trim());
const generatedAt = computed(() =>
  new Intl.DateTimeFormat(currentLocale.value, { dateStyle: "medium", timeStyle: "short" }).format(new Date())
);
const activeTablesCount = computed(() => tables.value.filter((table) => table.is_active).length);
// POS-UX-42: live open-order total across tables (per-table counts come from
// the /tables/ list payload as open_orders).
const totalOpenOrders = computed(() => tables.value.reduce((sum, table) => sum + (Number(table.open_orders) || 0), 0));
const filteredTables = computed(() => {
  const query = searchQuery.value.trim().toLowerCase();
  return tables.value.filter((table) => {
    if (statusFilter.value === "active" && !table.is_active) return false;
    if (statusFilter.value === "disabled" && table.is_active) return false;
    if (statusFilter.value === "dirty" && table.status !== "dirty") return false;
    if (statusFilter.value === "occupied" && table.status !== "occupied") return false;
    if (statusFilter.value === "reserved" && table.status !== "reserved") return false;
    if (!query) return true;
    return [table.label, table.slug]
      .filter(Boolean)
      .some((value) => String(value).toLowerCase().includes(query));
  });
});

// R11-04: label for the active filter strip under the filter — covers the
// operational-status filters too, not just active/disabled. A plain function
// (not a computed) so the label re-evaluates on every render.
const statusFilterLabel = () => {
  if (statusFilter.value === "active") return t("ownerTables.activeTables");
  if (statusFilter.value === "disabled") return t("ownerTables.disabledTables");
  if (statusFilter.value === "dirty") return t("ownerTables.dirtyTables");
  if (statusFilter.value === "occupied") return t("ownerTables.occupiedTables");
  if (statusFilter.value === "reserved") return t("ownerTables.reservedTables");
  return "";
};

// Thin wrapper preserving OwnerTables' default fallback; delegates to the shared extractor.
const parseError = (err, fallback = t("ownerTables.requestFailed")) => extractApiErrorMessage(err, fallback);

// R6-30: there is only one URL per table now (the short /t/<slug> link). The
// old "full" URL (/browse?table=<label>) set no table context anywhere —
// nothing reads a ?table= query param, and the label is unvalidated human text,
// not the slug the backend resolves — so it was dropped from the card, the copy
// buttons, the CSV export, the printable pack and the backend manifest.
// U6 / R10-04: operational-status pill colours for the stored TableLink.status.
// open = free (neutral), occupied = in service (amber), dirty = needs cleaning
// (red — the U6 case: a dirty table must be impossible to miss), reserved =
// booked (violet). Unknown values fall back to neutral, never crash.
const TABLE_STATUS_PILL_CLASSES = {
  open: "border-slate-600/70 bg-slate-800/50 text-slate-300",
  occupied: "border-amber-500/30 bg-amber-500/15 text-amber-300",
  dirty: "border-red-500/40 bg-red-500/15 text-red-300",
  reserved: "border-violet-500/30 bg-violet-500/15 text-violet-300",
};
const TABLE_STATUS_DOT_CLASSES = {
  open: "bg-slate-400",
  occupied: "bg-amber-400",
  dirty: "bg-red-400",
  reserved: "bg-violet-400",
};
const tableStatusPillClass = (status) => TABLE_STATUS_PILL_CLASSES[status] || TABLE_STATUS_PILL_CLASSES.open;
const tableStatusDotClass = (status) => TABLE_STATUS_DOT_CLASSES[status] || TABLE_STATUS_DOT_CLASSES.open;

const tableShortUrl = (table) => `${typeof window === "undefined" ? "" : window.location.origin}/t/${encodeURIComponent(table.slug)}`;
const tableQrSrc = (table) => qrDataUrls.value[table.id] || "";

// Heavy50-A: fetch + QR-batch sequence guards — a slow refresh
// landing after a toggle/delete/rename overwrote the mutated list
// (deleted table resurrected), and a slow QR batch overwrote the
// newer batch's codes. Only the latest may apply; a successful
// local mutation invalidates fetches in flight.
let _fetchSeq = 0;
let _qrSeq = 0;
const _invalidateFetch = () => { _fetchSeq += 1; loading.value = false; updating.value = false; };

const generateQrForTable = async (table) => {
  if (!table?.id) return false;
  // R9-17: an inactive table's code is dead (the table page 404s it) — never
  // re-create it client-side, whatever called for it (download fallback,
  // copy-QR, print).
  if (!table.is_active) return false;
  const url = tableShortUrl(table);
  try {
    const QRCode = (await import("qrcode")).default;  // lazy — load the QR lib on demand
    const dataUrl = await QRCode.toDataURL(url, {
      width: 240,
      margin: 1,
      errorCorrectionLevel: "M",
      color: {
        dark: "#0f172a",
        light: "#ffffff",
      },
    });
    qrDataUrls.value = {
      ...qrDataUrls.value,
      [table.id]: dataUrl,
    };
    return true;
  } catch {
    return false;
  }
};

const generateQrBatch = async () => {
  const seq = ++_qrSeq;
  const rows = Array.isArray(tables.value) ? tables.value : [];
  const nextQrs = {};
  const QRCode = (await import("qrcode")).default;  // lazy — load the QR lib once per batch
  for (const table of rows) {
    try {
      const dataUrl = await QRCode.toDataURL(tableShortUrl(table), {
        width: 240,
        margin: 1,
        errorCorrectionLevel: "M",
        color: {
          dark: "#0f172a",
          light: "#ffffff",
        },
      });
      nextQrs[table.id] = dataUrl;
    } catch {
      // Keep card usable even if one QR render fails.
    }
  }
  if (seq === _qrSeq) qrDataUrls.value = nextQrs;
};

const applyTables = async (list) => {
  tables.value = list;
  await generateQrBatch();
};

const fetchTables = async () => {
  const seq = ++_fetchSeq;
  const cached = readCache(TABLES_CACHE_KEY);
  if (cached) {
    await applyTables(cached);
    if (seq !== _fetchSeq) return;
    if (isFresh(TABLES_CACHE_KEY, TABLES_TTL_MS)) return;
    updating.value = true;
  } else {
    loading.value = true;
  }
  error.value = "";
  try {
    const { data } = await api.get("/tables/");
    if (seq !== _fetchSeq) return;
    const list = Array.isArray(data) ? data : [];
    await applyTables(list);
    if (seq !== _fetchSeq) return;
    writeCache(TABLES_CACHE_KEY, list);
  } catch (err) {
    if (seq !== _fetchSeq) return;
    if (!cached) error.value = parseError(err, t("ownerTables.loadFailed"));
  } finally {
    if (seq === _fetchSeq) {
      loading.value = false;
      updating.value = false;
    }
  }
};

const createTable = async () => {
  if (setupBusy.value) return;
  if (!newTable.label.trim()) {
    error.value = t("ownerTables.labelRequired");
    errorField.value = "label";
    nextTick(() => labelInputRef.value?.focus());
    return;
  }
  creating.value = true;
  error.value = "";
  errorField.value = "";
  try {
    const payload = {
      label: newTable.label.trim(),
      position: Number(newTable.position) || 0,
      is_active: newTable.is_active === true,
    };
    await api.post("/tables/", payload);
    newTable.label = "";
    newTable.position = 0;
    newTable.is_active = true;
    toast.show(t("ownerTables.created"), "success");
    bustCache(TABLES_CACHE_KEY);
    await fetchTables();
    closeSetup(true);
  } catch (err) {
    error.value = parseError(err, t("ownerTables.createFailed"));
    toast.show(error.value, "error");
  } finally {
    creating.value = false;
  }
};

const generateTables = async () => {
  if (setupBusy.value) return;
  if (!bulk.prefix.trim()) {
    error.value = t("ownerTables.prefixRequired");
    errorField.value = "prefix";
    nextTick(() => bulkPrefixRef.value?.focus());
    return;
  }
  const count = Number(bulk.count) || 1;
  // B-29: the backend caps bulk generation at 120 (TableBulkGenerateInputSerializer
  // max_value=120 in menu/views.py); reject larger counts here with the cap named
  // instead of letting the request fail with a generic 400.
  if (count > 120) {
    error.value = t("ownerTables.bulkCountMaxExceeded", { max: 120 });
    errorField.value = "count";
    nextTick(() => bulkCountRef.value?.focus());
    toast.show(error.value, "error");
    return;
  }
  // Heavy50-A: arm generating BEFORE the confirm — it was set only
  // after, so a double click opened two confirms and both fired a
  // bulk POST. Payload is captured up front for the same reason.
  const payload = {
    prefix: bulk.prefix.trim(),
    start: Number(bulk.start) || 1,
    count: Number(bulk.count) || 1,
    position_start: Number(bulk.position_start) || 0,
    is_active: bulk.is_active === true,
  };
  generating.value = true;
  const ok = await confirm({
    title: t("ownerTables.generateConfirm", { count, prefix: payload.prefix }),
    confirmLabel: t("ownerTables.generate"),
  });
  if (!ok) { generating.value = false; return; }
  error.value = "";
  errorField.value = "";
  try {
    const { data } = await api.post("/tables/bulk-generate/", payload);
    toast.show(data?.detail || t("ownerTables.generated"), "success");
    bustCache(TABLES_CACHE_KEY);
    await fetchTables();
    bulk.prefix = t("ownerTables.defaultPrefix");
    bulk.start = 1;
    bulk.count = 12;
    bulk.position_start = 0;
    bulk.is_active = true;
    closeSetup(true);
  } catch (err) {
    error.value = parseError(err, t("ownerTables.generateFailed"));
    toast.show(error.value, "error");
  } finally {
    generating.value = false;
  }
};

const toggleTable = async (table) => {
  // Heavy50-A: serialize across rows/actions — the single togglingId
  // was overwritten by a second row (two PUTs racing, first finally
  // re-enabled the second mid-PUT) and toggle/delete/rename raced
  // each other with stale spreads.
  if (togglingId.value !== null || deletingId.value !== null || setupBusy.value) return;
  togglingId.value = table.id;
  try {
    await api.put(`/tables/${table.id}/`, {
      ...table,
      is_active: !table.is_active,
    });
    _invalidateFetch();
    table.is_active = !table.is_active;
    writeCache(TABLES_CACHE_KEY, tables.value);
    toast.show(table.is_active ? t("ownerTables.enabledToast") : t("ownerTables.disabledToast"), "success");
  } catch (err) {
    toast.show(parseError(err, t("ownerTables.updateFailed")), "error");
  } finally {
    if (togglingId.value === table.id) togglingId.value = null;
  }
};

const removeTable = async (table) => {
  // Heavy50-A: arm deletingId BEFORE the confirm and serialize
  // against toggle/setup — the confirm was unarmed, so a second
  // delete/toggle raced it from stale state.
  if (deletingId.value !== null || togglingId.value !== null || setupBusy.value) return;
  deletingId.value = table.id;
  const ok = await confirm({
    title: t("ownerTables.deleteConfirm", { label: table.label }),
    // POS-UX-47: the /tables/ list now carries open_orders per table, so the
    // confirm names the live count instead of warning generically. Deleting
    // the table does not cancel its orders — they stay on the Orders board.
    body: Number(table.open_orders) > 0
      ? t("ownerTables.deleteLiveOrdersWarningWithCount", { count: table.open_orders })
      : `${t("confirmModal.defaultBody")} ${t("ownerTables.deleteLiveOrdersWarning")}`,
    confirmLabel: t("ownerTables.delete"),
    danger: true,
  });
  if (!ok) { if (deletingId.value === table.id) deletingId.value = null; return; }
  try {
    await api.delete(`/tables/${table.id}/`);
    _invalidateFetch();
    tables.value = tables.value.filter((item) => item.id !== table.id);
    writeCache(TABLES_CACHE_KEY, tables.value);
    toast.show(t("ownerTables.deleted"), "success");
  } catch (err) {
    toast.show(parseError(err, t("ownerTables.deleteFailed")), "error");
  } finally {
    if (deletingId.value === table.id) deletingId.value = null;
  }
};

// POS-UX-41 (Wave D): rename a table in place. The backend keeps the slug
// immutable (TableLinkSerializer.update pops it), so the printed QR code and
// short link keep working — only the label changes.
const openRename = (table) => {
  // Heavy50-A: no form switch while create/bulk/rename is in flight
  // (the completion force-closed the newly opened form).
  if (setupBusy.value) return;
  _setupTriggerEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  error.value = "";
  errorField.value = "";
  formMode.value = "rename";
  renameTarget.value = table;
  renameLabel.value = table?.label || "";
  setupOpen.value = true;
  nextTick(() => renameInputRef.value?.focus());
};

const renameTable = async () => {
  if (!renameTarget.value || setupBusy.value) return;
  if (togglingId.value !== null || deletingId.value !== null) return;
  const label = renameLabel.value.trim();
  if (!label) {
    error.value = t("ownerTables.labelRequired");
    errorField.value = "label";
    nextTick(() => renameInputRef.value?.focus());
    return;
  }
  if (label === renameTarget.value.label) {
    closeSetup();
    return;
  }
  const target = renameTarget.value;
  renaming.value = true;
  error.value = "";
  errorField.value = "";
  try {
    await api.put(`/tables/${target.id}/`, {
      ...target,
      label,
    });
    _invalidateFetch();
    target.label = label;
    writeCache(TABLES_CACHE_KEY, tables.value);
    toast.show(t("ownerTables.renamed"), "success");
    closeSetup(true);
  } catch (err) {
    error.value = parseError(err, t("ownerTables.renameFailed"));
    toast.show(error.value, "error");
  } finally {
    renaming.value = false;
  }
};

const copyText = async (value, successText) => {
  try {
    await navigator.clipboard.writeText(value);
    toast.show(successText, "success");
  } catch {
    toast.show(t("ownerTables.copyFailed"), "error");
  }
};

const copyShortUrl = (table) => copyText(tableShortUrl(table), t("ownerTables.shortCopied"));
const copyQrUrl = async (table) => {
  if (!tableQrSrc(table)) {
    const ok = await generateQrForTable(table);
    if (!ok) {
      toast.show(t("ownerTables.qrGenerateFailed"), "error");
      return;
    }
  }
  const src = tableQrSrc(table);
  if (!src) {
    toast.show(t("ownerTables.qrNotReady"), "error");
    return;
  }
  // POS-UX-43: copy the QR as an image (pastes as a picture in WhatsApp),
  // not the base64 data URL as text. Fall back to the text copy when the
  // image write is unavailable (older browsers / non-secure contexts).
  try {
    if (typeof ClipboardItem === "undefined") throw new Error("no ClipboardItem");
    const blob = await (await fetch(src)).blob();
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    toast.show(t("ownerTables.qrCopied"), "success");
  } catch {
    copyText(src, t("ownerTables.qrCopied"));
  }
};

const safeFileBase = (value) =>
  String(value || "")
    .toLowerCase()
    .replace(/[^a-z0-9-_]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 60) || "table";

const downloadDataUrl = (filename, dataUrl) => {
  if (typeof window === "undefined" || !dataUrl) return;
  const link = document.createElement("a");
  link.href = dataUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
};

const parseFilenameFromDisposition = (value, fallback) => {
  const raw = String(value || "");
  const utf8Match = raw.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1].trim());
    } catch {
      return utf8Match[1].trim();
    }
  }
  const basicMatch = raw.match(/filename="?([^";]+)"?/i);
  if (basicMatch?.[1]) return basicMatch[1].trim();
  return fallback;
};

const downloadBlob = (filename, blob) => {
  if (typeof window === "undefined" || !blob) return;
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
};

const downloadQrPng = async (table) => {
  if (!table?.id) return;
  // R9-17: the button is hidden for inactive rows; this is the backstop so a
  // stale call can never download the dead code, server-side or client-side
  // (the server 404s it too, and the fallback below would re-create it).
  if (!table.is_active) return;
  try {
    const response = await api.get(`/tables/${table.id}/qr-image/`, {
      responseType: "blob",
    });
    const fallback = `${safeFileBase(tenantName.value)}-${safeFileBase(table.label)}-qr.png`;
    const filename = parseFilenameFromDisposition(response?.headers?.["content-disposition"], fallback);
    downloadBlob(filename, response?.data);
    toast.show(t("ownerTables.downloadSuccess", { label: table.label }), "success");
    return;
  } catch {
    // Fallback to in-browser QR generation if server export fails.
  }

  if (!tableQrSrc(table)) {
    const ok = await generateQrForTable(table);
    if (!ok) {
      toast.show(t("ownerTables.qrGenerateFailed"), "error");
      return;
    }
  }
  const src = tableQrSrc(table);
  if (!src) {
    toast.show(t("ownerTables.qrNotReady"), "error");
    return;
  }
  const fallbackName = `${safeFileBase(tenantName.value)}-${safeFileBase(table.label)}-qr.png`;
  downloadDataUrl(fallbackName, src);
  toast.show(t("ownerTables.downloadSuccess", { label: table.label }), "success");
};

const downloadFile = (filename, content, mimeType) => {
  if (typeof window === "undefined") return;
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
};


const exportCsv = () => {
  if (!tables.value.length) return;
  const rows = [
    ["label", "slug", "short_url", "is_active"],
    ...tables.value.map((table) => [
      table.label,
      table.slug,
      tableShortUrl(table),
      table.is_active ? "true" : "false",
    ]),
  ];
  const csv = rows.map((row) => row.map(csvSafeCell).join(",")).join("\n");
  const filename = `${safeFileBase(tenantName.value || t("ownerTables.defaultRestaurantName"))}-tables.csv`;
  downloadFile(filename, csv, "text/csv;charset=utf-8");
  toast.show(t("ownerTables.csvExported"), "success");
};

const buildHtmlPack = () => {
  const htmlTitle = `${tenantName.value} - ${t("ownerTables.cardsTitle")}`;
  const generatedLabel = t("ownerTables.generatedAt", { date: generatedAt.value });
  const tableCountLabel = t("ownerTables.tableLinksCount", { count: tables.value.length });
  const cards = tables.value
    .map((table) => {
      const short = tableShortUrl(table);
      const qrSrc = tableQrSrc(table);
      return `
        <article class="card">
          <div class="head">
            ${logoUrl.value ? `<img src="${escapeHtml(logoUrl.value)}" alt="${escapeHtml(t("ownerTables.logoAlt"))}" class="logo" />` : ""}
            <div>
              <p class="brand">${escapeHtml(tenantName.value)}</p>
              <h2>${escapeHtml(table.label)}</h2>
            </div>
          </div>
          <div class="qr-wrap">
            ${qrSrc ? `<img src="${escapeHtml(qrSrc)}" alt="${escapeHtml(t("ownerTables.qrAlt", { label: table.label }))}" class="qr" />` : `<div class="qr-missing">${escapeHtml(t("ownerTables.qrUnavailable"))}</div>`}
          </div>
          <p class="hint">${escapeHtml(t("ownerTables.scanHintPlain"))}</p>
          <p class="url">${escapeHtml(short)}</p>
          <p class="state">${escapeHtml(table.is_active ? t("ownerTables.active") : t("ownerTables.disabledState"))}</p>
        </article>
      `;
    })
    .join("\n");

  return `<!doctype html>
<html lang="${currentLocale.value}" dir="${currentLocale.value === 'ar' ? 'rtl' : 'ltr'}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>${escapeHtml(htmlTitle)}</title>
  <style>
    body { margin: 0; font-family: "Segoe UI", Arial, sans-serif; background: #f8fafc; color: #0f172a; }
    .wrap { max-width: 1200px; margin: 0 auto; padding: 20px; }
    .meta { margin-bottom: 16px; }
    .meta h1 { margin: 0; font-size: 24px; }
    .meta p { margin: 6px 0 0; color: #475569; font-size: 12px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 14px; }
    .card { border: 1px solid #cbd5e1; border-radius: 14px; background: #fff; padding: 12px; break-inside: avoid; page-break-inside: avoid; }
    .head { display: flex; align-items: center; gap: 10px; }
    .logo { width: 26px; height: 26px; border-radius: 999px; object-fit: cover; border: 1px solid #cbd5e1; }
    .brand { margin: 0; color: #475569; font-size: 10px; text-transform: uppercase; letter-spacing: .12em; font-weight: 700; }
    h2 { margin: 2px 0 0; font-size: 20px; }
    .qr-wrap { margin-top: 10px; display: flex; justify-content: center; }
    .qr { width: 200px; height: 200px; border: 1px solid #e2e8f0; border-radius: 8px; }
    .qr-missing { width: 200px; height: 200px; border: 1px dashed #94a3b8; display: flex; align-items: center; justify-content: center; color: #64748b; font-size: 12px; }
    .hint { margin: 8px 0 0; font-size: 12px; color: #334155; }
    .url { margin: 4px 0 0; font-size: 11px; color: #0f172a; word-break: break-all; }
    .state { margin: 8px 0 0; font-size: 10px; color: #334155; text-transform: uppercase; letter-spacing: .12em; }
    @media print {
      @page { size: A4; margin: 10mm; }
      body { background: #fff; }
      .wrap { padding: 0; }
    }
  </style>
</head>
<body>
  <main class="wrap">
    <header class="meta">
      <h1>${escapeHtml(htmlTitle)}</h1>
      <p>${escapeHtml(generatedLabel)} | ${escapeHtml(tableCountLabel)}</p>
    </header>
    <section class="grid">
      ${cards}
    </section>
  </main>
</body>
</html>`;
};

const downloadHtmlPack = async () => {
  if (!tables.value.length) return;
  if (Object.keys(qrDataUrls.value).length < tables.value.length) {
    await generateQrBatch();
  }
  const html = buildHtmlPack();
  const filename = `${safeFileBase(tenantName.value || t("ownerTables.defaultRestaurantName"))}-qr-pack.html`;
  downloadFile(filename, html, "text/html;charset=utf-8");
  toast.show(t("ownerTables.htmlDownloaded"), "success");
};

const printCards = () => {
  if (typeof window === "undefined") return;
  window.print();
};

const printSingleTable = async (table) => {
  if (typeof window === "undefined" || !table) return;
  if (!tableQrSrc(table)) await generateQrForTable(table);
  const qrSrc = tableQrSrc(table);
  const short = tableShortUrl(table);
  const scriptTag = "<script>window.onload=()=>{ window.print(); window.close(); };<" + "/script>";
  const qrTag = qrSrc ? `<img class="qr" src="${escapeHtml(qrSrc)}" alt="${escapeHtml(t("ownerTables.qrAlt", { label: table.label }))}" />` : "";
  const html = [
    "<!doctype html>",
    `<html lang="${currentLocale.value}" dir="${currentLocale.value === "ar" ? "rtl" : "ltr"}">`,
    "<head><meta charset=\"utf-8\" />",
    `<title>${escapeHtml(tenantName.value)} — ${escapeHtml(table.label)}</title>`,
    "<style>",
    "@page{size:148mm 210mm;margin:8mm}",
    "body{margin:0;font-family:\"Segoe UI\",Arial,sans-serif;text-align:center;color:#0f172a;background:#fff}",
    ".brand{font-size:11px;text-transform:uppercase;letter-spacing:.14em;font-weight:700;color:#475569;margin:0 0 4px}",
    "h1{font-size:28px;margin:0 0 10px}",
    "img.qr{width:180px;height:180px;border:1px solid #e2e8f0;border-radius:8px;display:block;margin:0 auto 10px}",
    ".hint{font-size:12px;color:#334155;margin:0 0 6px}",
    ".url{font-size:11px;color:#0f172a;word-break:break-all}",
    "</style></head>",
    "<body>",
    `<p class="brand">${escapeHtml(tenantName.value)}</p>`,
    `<h1>${escapeHtml(table.label)}</h1>`,
    qrTag,
    `<p class="hint">${escapeHtml(t("ownerTables.scanHintPlain"))}</p>`,
    `<p class="url">${escapeHtml(short)}</p>`,
    scriptTag,
    "</body></html>",
  ].join("\n");
  const w = window.open("", "_blank", "width=400,height=600");
  if (!w) {
    toast.show(t("ownerTables.printPopupBlocked"), "error");
    return;
  }
  w.document.open();
  w.document.write(html);
  w.document.close();
};

let _setupTriggerEl = null;

const openSetup = (mode = "create") => {
  if (setupBusy.value) return;
  _setupTriggerEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  error.value = "";
  errorField.value = "";
  formMode.value = mode;
  newTable.label = "";
  newTable.position = 0;
  newTable.is_active = true;
  setupOpen.value = true;
  nextTick(() => labelInputRef.value?.focus());
};

// Heavy35-A: no close (backdrop/Escape/X) while create/bulk/rename is in
// flight -- the error landed in a closed dialog and reopening reset it.
// Success paths force the close (and restore focus).
const closeSetup = (force = false) => {
  if (setupBusy.value && !force) return;
  setupOpen.value = false;
  error.value = "";
  errorField.value = "";
  renameTarget.value = null;
  // Restore focus to the element that triggered the dialog (keyboard a11y)
  nextTick(() => _setupTriggerEl?.focus());
};

onMounted(fetchTables);
</script>

<style scoped>
.owner-table-icon {
  width: 0.84rem;
  height: 0.84rem;
}

.print-only {
  display: none;
}

@media print {
  @page {
    size: A4;
    margin: 10mm;
  }

  .print-only {
    display: block !important;
  }

  .no-print {
    display: none !important;
  }

  .grid {
    gap: 12px !important;
  }

  .table-card {
    break-inside: avoid;
    page-break-inside: avoid;
    border-width: 1px !important;
    border-color: #cbd5e1 !important;
    background: #ffffff !important;
    color: #0f172a !important;
  }
}

@media (max-width: 640px) {
  .owner-table-btn {
    min-height: 2.35rem;
    font-size: 0.74rem;
  }
}
</style>


