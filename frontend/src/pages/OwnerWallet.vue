<template>
  <div class="ui-page-shell space-y-4">
    <!-- Page header -->
    <header class="ui-hero-ribbon ui-reveal px-4 py-4 md:px-5 md:py-5">
      <div class="flex items-start justify-between gap-3">
        <div class="min-w-0">
          <p class="ui-kicker">{{ t('ownerWallet.kicker') }}</p>
          <h1 class="ui-display text-2xl font-bold leading-tight tracking-tight text-white md:text-3xl">
            {{ t('ownerWallet.title') }}
          </h1>
          <p class="ui-subtle mt-1">{{ t('ownerWallet.subtitle') }}</p>
        </div>
      </div>
    </header>

    <!-- Wallet licence OFF: no dead top-up/scan/search money surfaces.
         Cash operations below (driver hand-in, commission) stay live. -->
    <section
      v-if="sharedLoaded && !walletRealMoneyEnabled && !sharedError"
      class="ui-panel ui-reveal space-y-1 p-4 md:p-5"
      role="status"
      data-testid="wallet-unavailable"
    >
      <p class="text-sm font-semibold text-sky-200">{{ t('customerAccount.walletUnavailableTitle') }}</p>
      <p class="text-xs text-sky-200/70">{{ t('customerAccount.walletUnavailableBody') }}</p>
    </section>

    <!-- Restaurant float card — how much the owner can still hand out -->
    <div v-if="walletRealMoneyEnabled" class="ui-glass ui-reveal flex items-center justify-between gap-4 p-4 md:p-5" style="--ui-delay:40ms">
      <div class="min-w-0">
        <p class="ui-kicker mb-0.5">{{ t('ownerWallet.floatTitle') }}</p>
        <p class="mt-1 text-3xl font-bold tabular-nums tracking-tight text-emerald-400">
          <span v-if="loadingFloat" class="inline-block h-8 w-28 animate-pulse rounded-lg bg-slate-700/60 align-middle" />
          <button
            v-else-if="floatError"
            type="button"
            class="ui-press inline-flex items-center gap-1.5 rounded-lg border border-red-500/40 px-3 py-1 align-middle text-sm font-semibold text-red-300 transition hover:bg-red-500/10"
            @click="fetchFloat"
          >{{ t('ownerWallet.floatError') }}</button>
          <span v-else>{{ fmtBalance(floatBalance) }}</span>
        </p>
        <p class="mt-1 text-xs text-slate-400">{{ t('ownerWallet.floatSubtitle') }}</p>
        <RouterLink v-if="!tenant.isOnlineOrdering" :to="{ name: 'owner-z-report' }" class="ui-touch-target mt-1.5 inline-flex items-center text-xs font-semibold text-slate-300 underline hover:text-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-slate-400/40 rounded">{{ t('ownerWallet.takingsLink') }}</RouterLink>
      </div>
      <div class="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-emerald-500/10">
        <AppIcon name="wallet" class="h-6 w-6 text-emerald-400" aria-hidden="true" />
      </div>
    </div>

    <section v-if="sharedError" class="ui-panel ui-reveal space-y-2 p-4 md:p-5" role="alert">
      <p class="text-sm text-red-300">{{ t('ownerWallet.sharedLoadError') }}</p>
      <button type="button" class="ui-press rounded-lg border border-red-500/40 px-3 py-1.5 text-xs font-semibold text-red-300 transition hover:bg-red-500/10" @click="fetchShared">{{ t('common.retry') }}</button>
    </section>
    <section v-else-if="sharedEnabled" class="ui-panel ui-reveal space-y-1 p-4 md:p-5">
      <p class="ui-kicker">{{ t('ownerWallet.sharedTitle') }}</p>
      <p class="text-2xl font-bold tabular-nums" :class="Number(sharedSettlement) < 0 ? 'text-amber-300' : 'text-emerald-400'">{{ fmtBalance(sharedSettlement) }}</p>
      <p class="text-xs text-slate-500">{{ t('ownerWallet.sharedHint') }}</p>
    </section>

    <!-- Driver COD hand-in (cash IN) + commission owed — daily readiness -->
    <OwnerDriverCashHandIn :held-by-driver="heldByDriver" @confirmed="fetchCommission" />
    <section v-if="commission" class="ui-panel ui-reveal space-y-1 p-4 md:p-5" style="--ui-delay:70ms">
      <p class="ui-kicker">{{ t('dailyReady.commissionOwedTitle') }}</p>
      <p class="text-2xl font-bold tabular-nums text-amber-300">{{ fmtBalance(commission.owed ?? 0) }}</p>
      <p v-if="commission.accruedToday !== null" class="text-xs text-slate-400">
        {{ t('dailyReady.commissionAccruedToday', { amount: fmtBalance(commission.accruedToday) }) }}
      </p>
      <p class="text-xs text-slate-500">{{ t('dailyReady.commissionOwedHint') }}</p>
    </section>

    <!-- Driver cash-out — confirm you handed a driver cash; it credits your float -->
    <section v-if="walletRealMoneyEnabled" class="ui-panel ui-reveal space-y-3 p-4 md:p-5" style="--ui-delay:80ms">
      <div class="space-y-0.5">
        <p class="ui-kicker">{{ t('ownerWallet.driverCashoutTitle') }}</p>
        <p class="ui-subtle text-xs">{{ t('ownerWallet.driverCashoutHint') }}</p>
      </div>
      <div v-if="!cashoutPreview" class="flex gap-2">
        <input
          v-model.trim="cashoutCode"
          inputmode="numeric"
          maxlength="12"
          class="ui-input flex-1 py-2 text-sm"
          :placeholder="t('ownerWallet.driverCashoutCodePlaceholder')"
          :aria-label="t('ownerWallet.driverCashoutCodePlaceholder')"
        />
        <button
          class="ui-btn-outline ui-press ui-touch-target shrink-0 px-4 text-sm disabled:opacity-50"
          :disabled="!cashoutCode || cashoutBusy"
          @click="lookupCashout"
        >
          {{ t('ownerWallet.driverCashoutLookup') }}
        </button>
      </div>
      <div v-else class="space-y-3 rounded-xl border border-emerald-500/30 bg-emerald-500/8 p-4">
        <p class="text-sm font-medium text-slate-200">
          {{ t('ownerWallet.driverCashoutConfirmLine', { name: cashoutPreview.driver_name, amount: fmtBalance(cashoutPreview.amount) }) }}
        </p>
        <p v-if="cashoutHeldAmount > 0" class="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs font-semibold text-amber-200" role="alert">
          {{ t('dailyReady.cashoutHeldWarning', { amount: fmtBalance(cashoutHeldAmount) }) }}
        </p>
        <div class="flex gap-2">
          <button class="ui-btn-primary ui-press flex-1 py-2 text-sm disabled:opacity-50" :disabled="cashoutBusy" @click="confirmCashout">
            {{ t('ownerWallet.driverCashoutConfirm') }}
          </button>
          <button class="ui-btn-outline ui-press px-3 py-2 text-sm disabled:opacity-50" :disabled="cashoutBusy" @click="cashoutPreview = null">
            {{ t('common.cancel') }}
          </button>
        </div>
      </div>
      <div v-if="cashoutError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
        <p class="flex-1 text-xs text-red-300">{{ cashoutError }}</p>
      </div>
    </section>

    <!-- Scan pay code card -->
    <section v-if="walletRealMoneyEnabled" class="ui-panel ui-reveal space-y-3 p-4 md:p-5" style="--ui-delay:120ms">
      <div class="flex items-center justify-between gap-2">
        <div class="space-y-0.5">
          <p class="ui-kicker">{{ t('ownerWallet.scanTitle') }}</p>
        </div>
        <button
          v-if="!scanning"
          class="ui-chip ui-press inline-flex items-center gap-1.5 border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/8 font-semibold text-[var(--color-secondary)]"
          @click="startScan"
        >
          <AppIcon name="qr" class="h-3.5 w-3.5" aria-hidden="true" />{{ t('ownerWallet.scanBtn') }}
        </button>
        <button v-else class="ui-btn-outline ui-press ui-touch-target px-3 text-xs" @click="stopScan">{{ t('common.cancel') }}</button>
      </div>

      <!-- Camera viewfinder -->
      <div v-if="scanning" class="overflow-hidden rounded-2xl border border-slate-700 bg-black">
        <p class="sr-only">{{ t('ownerWallet.scanTitle') }}</p>
        <video ref="videoEl" class="h-56 w-full object-cover" muted playsinline :aria-label="t('ownerWallet.scanTitle')" />
      </div>

      <!-- Manual entry fallback -->
      <div class="flex gap-2">
        <input
          v-model="manualToken"
          type="text"
          class="ui-input flex-1 text-sm"
          :placeholder="t('ownerWallet.scanManualPlaceholder')"
          :aria-label="t('ownerWallet.scanManualPlaceholder')"
          @keyup.enter="resolveToken(manualToken)"
        />
        <button
          class="ui-btn-outline ui-press ui-touch-target shrink-0 px-4 text-sm disabled:opacity-50"
          :disabled="!manualToken.trim() || resolving"
          :aria-busy="resolving"
          @click="resolveToken(manualToken)"
        >
          {{ t('ownerWallet.scanFind') }}
        </button>
      </div>
      <div v-if="resolveError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
        <p class="flex-1 text-xs text-red-300">{{ resolveError }}</p>
      </div>
    </section>

    <!-- The two methods below are alternatives — scan the customer's code OR search by name -->
    <div v-if="walletRealMoneyEnabled" class="flex items-center gap-3 px-2" aria-hidden="true">
      <div class="ui-divider flex-1" />
      <span class="text-[11px] font-semibold uppercase tracking-widest text-slate-500">{{ t('ownerWallet.orSearch') }}</span>
      <div class="ui-divider flex-1" />
    </div>

    <!-- Customer search card -->
    <section v-if="walletRealMoneyEnabled" class="ui-panel ui-reveal space-y-4 p-4 md:p-5" style="--ui-delay:160ms">
      <div class="space-y-0.5">
        <p class="ui-kicker">{{ t('ownerWallet.searchTitle') }}</p>
      </div>

      <!-- Search input -->
      <div class="relative">
        <AppIcon name="search" class="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" aria-hidden="true" />
        <input
          v-model="searchQuery"
          type="text"
          :aria-label="t('ownerWallet.searchTitle')"
          class="ui-input w-full ps-10 pe-4 text-sm"
          :placeholder="t('ownerWallet.searchPlaceholder')"
          @input="onSearchInput"
        />
      </div>

      <!-- Search results: live region so screen readers announce arrivals -->
      <div aria-live="polite" aria-atomic="false">
        <!-- Loading: skeleton rows -->
        <div v-if="searching" class="space-y-2" aria-busy="true">
          <div v-for="i in 3" :key="i" class="flex animate-pulse items-center justify-between rounded-xl border border-slate-700/40 bg-slate-800/30 px-4 py-3.5">
            <div class="space-y-2">
              <div class="h-3.5 w-32 rounded bg-slate-700/60" />
              <div class="h-2.5 w-20 rounded bg-slate-800/50" />
            </div>
            <div class="h-4 w-16 rounded bg-slate-700/50" />
          </div>
        </div>
        <template v-else-if="searchResults.length">
        <ul class="space-y-1.5">
          <li
            v-for="(c, index) in visibleSearchResults"
            :key="c.id"
          >
            <button
              class="ui-surface-lift ui-reveal flex w-full items-center justify-between gap-3 rounded-xl border border-slate-700/50 bg-slate-800/40 px-4 py-3.5 text-start transition-colors hover:border-[var(--color-secondary)]/40 hover:bg-[var(--color-secondary)]/8"
              :class="selected?.id === c.id ? 'border-[var(--color-secondary)]/50 bg-[var(--color-secondary)]/10' : ''"
              :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
              :aria-pressed="selected?.id === c.id"
              @click="selectCustomer(c)"
            >
              <div class="min-w-0">
                <p class="truncate text-sm font-semibold text-slate-100" :title="c.name">{{ c.name }}</p>
                <p class="mt-0.5 truncate text-xs text-slate-400" :title="c.phone || c.email || undefined">{{ c.phone || c.email || '' }}</p>
              </div>
              <span class="shrink-0 rounded-lg bg-emerald-500/10 px-2 py-0.5 text-xs font-semibold tabular-nums text-emerald-400">
                {{ fmtBalance(c.wallet_balance) }}
              </span>
            </button>
          </li>
        </ul>
        <p v-if="searchResults.length > visibleSearchResults.length" class="flex flex-wrap items-center gap-2 pt-2 text-xs text-slate-400">
          <span>{{ t('ownerWallet.searchMoreResults', { shown: visibleSearchResults.length, total: searchResults.length }) }}</span>
          <button
            type="button"
            class="ui-press rounded-full border border-slate-700 px-2.5 py-1 font-semibold text-slate-300 transition-colors hover:text-slate-100"
            @click="searchLimit += SEARCH_PAGE_SIZE"
          >{{ t('ownerWallet.searchShowMore') }}</button>
        </p>
        </template>
        <div v-else-if="searchError" role="alert" class="flex items-start gap-3 rounded-xl border border-red-500/30 bg-red-500/8 px-4 py-3">
          <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
          <p id="wallet-search-error" class="flex-1 text-sm text-red-300">{{ t('ownerWallet.floatError') }}</p>
          <button
            type="button"
            class="ui-press shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
            aria-describedby="wallet-search-error"
            @click="runSearch(searchQuery)"
          >{{ t('common.retry') }}</button>
        </div>
        <div v-else-if="searchQuery.length >= 2 && !searching" class="ui-empty-state space-y-1 p-6 text-center">
          <AppIcon name="search" class="mx-auto mb-2 h-8 w-8 text-slate-600" aria-hidden="true" />
          <p class="text-sm font-semibold text-slate-200">{{ t('ownerWallet.noResults') }}</p>
          <p class="text-xs text-slate-500">{{ t('ownerWallet.noResultsHint') }}</p>
        </div>
      </div>
    </section>

    <!-- Top-up form (shown when a customer is selected) -->
    <Transition
      enter-active-class="transition-all duration-200"
      enter-from-class="opacity-0 translate-y-2"
      leave-active-class="transition-all duration-150"
      leave-to-class="opacity-0 translate-y-2"
    >
      <section v-if="selected && walletRealMoneyEnabled" class="ui-panel space-y-4 p-4 md:p-5">
        <!-- Selected customer summary -->
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 space-y-0.5">
            <p class="truncate text-base font-semibold text-slate-100" :title="selected.name">{{ selected.name }}</p>
            <p class="text-xs text-slate-400">
              {{ t('ownerWallet.currentBalance') }}:
              <span class="font-semibold tabular-nums text-emerald-400">{{ fmtBalance(selected.wallet_balance) }}</span>
            </p>
          </div>
          <button
            class="ui-press rounded-full p-1.5 text-slate-500 transition-colors hover:bg-slate-800/60 hover:text-slate-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
            :aria-label="t('common.close')"
            @click="selected = null"
          >
            <AppIcon name="close" class="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div class="ui-divider" />

        <!-- Amount -->
        <div class="space-y-1.5">
          <label class="block text-xs font-semibold uppercase tracking-wide text-slate-400" for="topup-amount">
            {{ t('ownerWallet.amountLabel') }}
          </label>
          <div class="relative">
            <span class="pointer-events-none absolute start-3 top-1/2 -translate-y-1/2 text-xs font-semibold text-slate-500" aria-hidden="true">{{ currency() }}</span>
            <input
              id="topup-amount"
              ref="topupAmountRef"
              v-model="topupAmount"
              type="number"
              inputmode="decimal"
              step="0.01"
              min="0.01"
              :aria-invalid="topupError ? 'true' : undefined"
              class="ui-input w-full ps-12 pe-4 text-sm"
              :placeholder="t('ownerWallet.amountPlaceholder')"
            />
          </div>
        </div>

        <!-- Note -->
        <div class="space-y-1.5">
          <label class="block text-xs font-semibold uppercase tracking-wide text-slate-400" for="topup-note">
            {{ t('ownerWallet.noteLabel') }}
          </label>
          <input
            id="topup-note"
            v-model="topupNote"
            type="text"
            maxlength="200"
            class="ui-input w-full px-4 text-sm"
            :placeholder="t('ownerWallet.notePlaceholder')"
          />
          <p class="mt-1 text-end text-xs tabular-nums" :class="topupNote.length >= 160 ? 'text-amber-400' : 'text-slate-600'" aria-live="polite">{{ topupNote.length }}/200</p>
        </div>

        <div v-if="topupError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
          <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
          <p class="flex-1 text-sm text-red-300">{{ topupError }}</p>
        </div>

        <button
          class="ui-btn-primary ui-press inline-flex w-full items-center justify-center gap-2 py-3 text-sm font-semibold disabled:opacity-50"
          :disabled="saving || !topupAmount"
          :aria-busy="saving"
          @click="doTopup"
        >
          <svg v-if="saving" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
          {{ saving ? t('ownerWallet.saving') : t('ownerWallet.topupBtn') }}
        </button>
        <button
          v-if="sharedEnabled"
          class="ui-btn-outline ui-press inline-flex w-full items-center justify-center gap-2 py-3 text-sm font-semibold disabled:opacity-50"
          :disabled="saving || !topupAmount"
          :aria-busy="saving"
          @click="doCounterTopup"
        >
          {{ t('ownerWallet.sharedCounterBtn') }}
        </button>

        <!-- Transaction history -->
        <div class="space-y-3 border-t border-slate-700/40 pt-4">
          <p class="ui-kicker">{{ t('ownerWallet.historyTitle') }}</p>
          <div v-if="loadingHistory" class="space-y-2" aria-busy="true">
            <div v-for="i in 3" :key="i" class="flex animate-pulse items-center justify-between rounded-xl bg-slate-800/50 px-3 py-2.5">
              <div class="space-y-1.5">
                <div class="h-3 w-32 rounded bg-slate-700/60" />
                <div class="h-2.5 w-20 rounded bg-slate-700/40" />
              </div>
              <div class="h-3.5 w-16 rounded bg-slate-700/50" />
            </div>
          </div>
          <div v-else-if="historyError" role="alert" class="flex items-start gap-3 rounded-xl border border-red-500/30 bg-red-500/8 p-4">
            <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
            <p id="wallet-history-error" class="flex-1 text-sm text-red-300">{{ t('ownerWallet.floatError') }}</p>
            <button
              type="button"
              class="ui-press shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
              aria-describedby="wallet-history-error"
              @click="selected && fetchHistory(selected.id)"
            >{{ t('common.retry') }}</button>
          </div>
          <div v-else-if="!walletHistory.length" class="ui-empty-state rounded-xl border border-slate-700/30 p-5 text-center">
            <AppIcon name="wallet" class="mx-auto mb-2 h-7 w-7 text-slate-600" aria-hidden="true" />
            <p class="text-sm text-slate-400">{{ t('ownerWallet.historyEmpty') }}</p>
          </div>
          <ul v-else class="space-y-1.5">
            <li
              v-for="tx in walletHistory"
              :key="tx.id"
              class="flex items-center justify-between gap-3 rounded-xl border border-slate-700/30 bg-slate-800/30 px-3 py-2.5 text-xs"
            >
              <div class="min-w-0">
                <p class="truncate font-medium" :class="isDebitTx(tx) ? 'text-red-300' : 'text-slate-200'" :title="tx.note || tx.type || undefined">
                  {{ tx.note || txTypeLabel(tx.type) }}
                </p>
                <p class="mt-0.5 text-[10px] text-slate-500">{{ fmtDate(tx.created_at) }}</p>
              </div>
              <span
                class="shrink-0 rounded-lg px-2 py-0.5 font-semibold tabular-nums"
                :class="isDebitTx(tx) ? 'bg-red-500/10 text-red-400' : 'bg-emerald-500/10 text-emerald-400'"
              >{{ isDebitTx(tx) ? '−' : '+' }}{{ fmtBalance(tx.amount) }}</span>
            </li>
          </ul>
        </div>
      </section>
    </Transition>
  </div>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, nextTick, ref } from 'vue';
import { RouterLink, useRoute } from 'vue-router';
import AppIcon from '../components/AppIcon.vue';
import OwnerDriverCashHandIn from '../components/OwnerDriverCashHandIn.vue';
import { zReportExtras } from '../lib/dailyReadiness';
import { useI18n } from '../composables/useI18n';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useToastStore } from '../stores/toast';
import { useTenantStore } from '../stores/tenant';
import api from '../lib/api';
import { formatCurrencyString } from '../lib/intlFormatters';
import { boundIdempotencyKey } from '../lib/idempotency';

const { t, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const toast = useToastStore();
const tenant = useTenantStore();
const route = useRoute();

const searchQuery = ref('');
const searchResults = ref([]);
const searching = ref(false);
// B-41: the search used to slice(0, 10) silently — older matches were
// unreachable with no note. Keep the full list; the template shows the first
// page and a "showing X of N" note with a show-more button.
const SEARCH_PAGE_SIZE = 10;
const searchLimit = ref(SEARCH_PAGE_SIZE);
const visibleSearchResults = computed(() => searchResults.value.slice(0, searchLimit.value));
// Distinguish a failed lookup from a genuine no-match: without this, a network/server
// error rendered the "No customers found" empty state, telling the owner the customer
// doesn't exist when the search actually errored.
const searchError = ref(false);
const selected = ref(null);
const topupAmount = ref('');
const topupNote = ref('');
const topupError = ref('');
const saving = ref(false);
// Stable across retries of the same top-up; cleared on success so the next one is fresh.
let topupKey = null;

// ── Restaurant float ────────────────────────────────────────────────────────────
const floatBalance = ref('0.00');
const loadingFloat = ref(true);
// Without this, a failed float fetch left floatBalance at its '0.00' init and the
// headline rendered a fake "MAD 0.00" — indistinguishable from a genuinely empty float,
// which could make an owner think they can't hand out any cash.
const floatError = ref(false);
const sharedEnabled = ref(false);
const sharedLoaded = ref(false);
// Fail-closed: legacy wallet money sections render only when the licence
// flag is positively on; until the probe lands they stay hidden.
const walletRealMoneyEnabled = ref(false);
const sharedSettlement = ref('0.00');
// A failed shared-settlement load used to hide the settlement AND the
// counter top-up button with no trace — a transient error read as
// "shared wallet off". Surface it with a retry instead.
const sharedError = ref(false);
const fetchShared = async () => {
  sharedError.value = false;
  try {
    const res = await api.get('/owner/wallet/shared/');
    sharedEnabled.value = res.data?.enabled === true;
    walletRealMoneyEnabled.value = res.data?.wallet_real_money_enabled === true;
    sharedLoaded.value = true;
    sharedSettlement.value = res.data?.settlement_balance_owed_to_owner ?? '0.00';
  } catch {
    sharedEnabled.value = false;
    walletRealMoneyEnabled.value = false;
    sharedLoaded.value = true;
    sharedError.value = true;
  }
};
// Stable across retries of the same counter top-up; cleared on success
// and on customer change. (Previously a fresh key per tap: a retry after
// a lost response credited the customer twice.)
let counterTopupKey = null;
const doCounterTopup = async () => {
  if (!selected.value || saving.value) return;
  topupError.value = '';
  // Same strict money validation + confirm as the float top-up below:
  // the counter path sent the raw input (negative / 3dp / junk) with no
  // amount echo, and success left the amount in place with no toast, so
  // a second tap silently repeated the credit.
  const amount = parseStrictAmount(topupAmount.value);
  if (amount === null) {
    topupError.value = t('ownerWallet.amountInvalid');
    return;
  }
  const projected = parseFloat(selected.value.wallet_balance || 0) + amount;
  const okCounter = await confirm({
    title: t('ownerWallet.topupConfirmTitle'),
    body: t('ownerWallet.topupConfirmBody', { amount: fmtBalance(amount), name: selected.value.name, balance: fmtBalance(projected) }),
    confirmLabel: t('ownerWallet.topupConfirmCta'),
    danger: false,
  });
  if (!okCounter) return;
  saving.value = true;
  // Payload-bound: editing customer/amount/note after a failure mints
  // a fresh key instead of replaying the old counter top-up.
  counterTopupKey = boundIdempotencyKey(counterTopupKey, [
    selected.value.id, amount.toFixed(2), topupNote.value.trim(),
  ]);
  try {
    const res = await api.post('/owner/wallet/shared/', {
      customer_id: selected.value.id, amount: amount.toFixed(2),
      note: topupNote.value.trim(), idempotency_key: counterTopupKey.key,
    });
    selected.value = { ...selected.value, wallet_balance: res.data.new_balance };
    const idx = searchResults.value.findIndex((c) => c.id === selected.value.id);
    if (idx >= 0) searchResults.value[idx] = { ...searchResults.value[idx], wallet_balance: res.data.new_balance };
    sharedSettlement.value = res.data.settlement_balance_owed_to_owner;
    counterTopupKey = null; // confirmed — next counter top-up gets a fresh key
    topupAmount.value = '';
    topupNote.value = '';
    toast.show(t('ownerWallet.topupSuccess'));
    fetchHistory(selected.value.id);
  } catch (e) {
    topupError.value = e?.response?.data?.detail || t('ownerWallet.topupFailed');
  } finally { saving.value = false; }
};

const fetchFloat = async () => {
  loadingFloat.value = true;
  floatError.value = false;
  try {
    const res = await api.get('/owner/wallet/float/');
    floatBalance.value = res.data?.float_balance ?? '0.00';
  } catch {
    floatError.value = true;
  } finally {
    loadingFloat.value = false;
  }
};

// ── Driver cash-out (confirm handing a driver cash for their wallet balance) ─────
const cashoutCode = ref('');
const cashoutPreview = ref(null);
const cashoutBusy = ref(false);
const cashoutError = ref('');
// Snapshot of the exact code that was looked up — confirm sends THIS, not the
// live cashoutCode binding, so a later autofill/paste/script mutation of the
// (hidden-but-still-bound) input can't redirect the payout to a different code.
let confirmedLookupCode = null;

const lookupCashout = async () => {
  cashoutError.value = '';
  cashoutBusy.value = true;
  const codeAtLookup = cashoutCode.value;
  try {
    const { data } = await api.get('/owner/driver-cashout/', { params: { code: codeAtLookup } });
    cashoutPreview.value = data;
    confirmedLookupCode = codeAtLookup; // snapshot only on a successful lookup
  } catch (err) {
    cashoutError.value = err?.response?.data?.detail || t('ownerWallet.driverCashoutNotFound');
  } finally {
    cashoutBusy.value = false;
  }
};

const confirmCashout = async () => {
  cashoutError.value = '';
  // Defense in depth: if the visible code field changed since lookup, the
  // preview is stale — force a fresh lookup rather than confirm a mismatched code.
  if (cashoutCode.value !== confirmedLookupCode) {
    cashoutPreview.value = null;
    confirmedLookupCode = null;
    cashoutError.value = t('ownerWallet.driverCashoutNotFound');
    return;
  }
  cashoutBusy.value = true;
  try {
    const { data } = await api.post('/owner/driver-cashout/confirm/', { code: confirmedLookupCode });
    toast.show(t('ownerWallet.driverCashoutPaid', { amount: fmtBalance(data.amount) }), 'success');
    cashoutPreview.value = null;
    cashoutCode.value = '';
    confirmedLookupCode = null;
    fetchFloat(); // float just went up by the cash-out
  } catch (err) {
    cashoutError.value = err?.response?.data?.detail || t('ownerWallet.driverCashoutFailed');
    cashoutPreview.value = null;
    confirmedLookupCode = null;
  } finally {
    cashoutBusy.value = false;
  }
};

// ── Wallet history ────────────────────────────────────────────────────────────
const walletHistory = ref([]);
const loadingHistory = ref(false);
// A failed history fetch previously showed the "no transactions" empty state instead of
// signalling the error.
const historyError = ref(false);

let searchTimer = null;

// B-16: plan.currency is the SUBSCRIPTION-plan price currency, not the
// restaurant's operating currency, and no tenant-level currency setting exists —
// tenant-aggregate money (float / wallet) uses the MAD tenant default.
const currency = () => 'MAD';

const fmtBalance = (bal) =>
  formatCurrencyString(currentLocale.value, bal, currency(), { maximumFractionDigits: 2 });

// WalletTransaction.amount is a positive magnitude; the TYPE carries the direction.
// Debits (money out): payment, cash-out, P2P transfer sent. Everything else (topup,
// refund, bonus, earning, transfer_in) is a credit. Previously only `payment` was
// signed as a debit, so a cashout / transfer_out rendered as a green "+credit" — money
// out shown as money in.
const DEBIT_TYPES = new Set(['payment', 'cashout', 'transfer_out']);
const isDebitTx = (tx) => DEBIT_TYPES.has(tx?.type);
// History rows with no note printed the raw type code (transfer_out)
// untranslated on FR/AR tablets; reuse the customer wallet labels.
const TX_TYPE_LABELS = {
  topup: 'customerAccount.walletTxTopup',
  payment: 'customerAccount.walletTxPayment',
  refund: 'customerAccount.walletTxRefund',
  bonus: 'customerAccount.walletTxBonus',
  loyalty: 'customerAccount.walletTxLoyalty',
  transfer_out: 'customerAccount.walletTxTransferOut',
  transfer_in: 'customerAccount.walletTxTransferIn',
  earning: 'customerAccount.walletTxEarning',
  cashout: 'customerAccount.walletTxCashout',
};
const txTypeLabel = (type) => t(TX_TYPE_LABELS[type] || 'customerAccount.walletTxFallback');

const fmtDate = (iso) => {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat(currentLocale.value, {
      month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
    }).format(new Date(iso));
  } catch {
    return iso.slice(0, 16);
  }
};

let searchSeq = 0;
const onSearchInput = () => {
  clearTimeout(searchTimer);
  const q = searchQuery.value.trim();
  if (q.length < 2) {
    searchSeq += 1; // an in-flight search must not repopulate a cleared box
    searching.value = false;
    searchResults.value = [];
    return;
  }
  searchTimer = setTimeout(() => runSearch(q), 350);
};

const runSearch = async (q) => {
  const seq = ++searchSeq;
  searching.value = true;
  searchError.value = false;
  try {
    const res = await api.get('/owner/customers/', { params: { search: q } });
    if (seq !== searchSeq) return; // stale response for an older query
    // The owner/customers/ API returns { summary: {...}, customers: [...] }
    const raw = res.data?.customers || [];
    searchLimit.value = SEARCH_PAGE_SIZE; // a fresh search starts on page 1
    searchResults.value = raw
      .filter((c) => c.customer_id)
      .map((c) => ({
        id: c.customer_id,
        name: c.name || t('ownerWallet.customerFallbackName', { id: c.customer_id }),
        phone: c.phone || '',
        email: c.email || '',
        wallet_balance: c.wallet_balance || '0.00',
      }));
  } catch {
    if (seq !== searchSeq) return;
    searchResults.value = [];
    searchError.value = true;
  } finally {
    if (seq === searchSeq) searching.value = false;
  }
};

const topupAmountRef = ref(null);

const selectCustomer = (c) => {
  selected.value = c;
  topupAmount.value = '';
  topupNote.value = '';
  topupError.value = '';
  topupKey = null; // fresh idempotency key for each new customer selection
  counterTopupKey = null;
  fetchHistory(c.id);
  // Move keyboard focus into the amount field once the top-up section renders (WCAG 2.4.3).
  nextTick(() => topupAmountRef.value?.focus());
};

// ── Scan pay code (QR) → resolve customer for a fast top-up ────────────────────
const scanning = ref(false);
const resolving = ref(false);
const manualToken = ref('');
const resolveError = ref('');
const videoEl = ref(null);
let scanStream = null;
let scanRaf = null;

const resolveToken = async (token) => {
  const value = String(token || '').trim();
  if (!value || resolving.value) return;
  resolving.value = true;
  resolveError.value = '';
  try {
    const { data } = await api.post('/owner/wallet/resolve-token/', { token: value });
    manualToken.value = '';
    selectCustomer({ id: data.customer_id, name: data.name, phone: data.phone, wallet_balance: data.wallet_balance });
    toast.show(t('ownerWallet.scanResolved', { name: data.name || data.phone }), 'success');
  } catch (err) {
    resolveError.value = err?.response?.data?.detail || t('ownerWallet.scanFailed');
  } finally {
    resolving.value = false;
  }
};

const stopScan = () => {
  scanning.value = false;
  if (scanRaf) { cancelAnimationFrame(scanRaf); scanRaf = null; }
  if (scanStream) { scanStream.getTracks().forEach((tr) => tr.stop()); scanStream = null; }
};

const startScan = async () => {
  resolveError.value = '';
  if (!('BarcodeDetector' in window)) {
    resolveError.value = t('ownerWallet.scanUnsupported');
    return;
  }
  try {
    scanStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    scanning.value = true;
    await nextTick();
    if (!videoEl.value) { stopScan(); return; }
    videoEl.value.srcObject = scanStream;
    await videoEl.value.play();
    const detector = new window.BarcodeDetector({ formats: ['qr_code'] });
    const loop = async () => {
      if (!scanning.value || !videoEl.value) return;
      try {
        const codes = await detector.detect(videoEl.value);
        if (codes && codes.length) {
          const token = codes[0].rawValue;
          stopScan();
          resolveToken(token);
          return;
        }
      } catch { /* keep scanning */ }
      scanRaf = requestAnimationFrame(loop);
    };
    scanRaf = requestAnimationFrame(loop);
  } catch {
    resolveError.value = t('ownerWallet.scanCameraFailed');
    stopScan();
  }
};

onBeforeUnmount(stopScan);

let historySeq = 0;
const fetchHistory = async (customerId) => {
  const seq = ++historySeq;
  walletHistory.value = [];
  loadingHistory.value = true;
  historyError.value = false;
  try {
    const res = await api.get(`/owner/wallet/history/${customerId}/`);
    if (seq !== historySeq) return; // previous customer's history
    walletHistory.value = res.data.transactions || [];
  } catch {
    if (seq !== historySeq) return;
    walletHistory.value = [];
    historyError.value = true;
  } finally {
    if (seq === historySeq) loadingHistory.value = false;
  }
};

// B-41: bare parseFloat accepted "10abc" as 10 (same junk-input issue as
// B-23). Only a plain decimal with up to 2 places is a valid money amount.
const parseStrictAmount = (raw) => {
  const str = String(raw ?? '').trim();
  if (!/^\d+(\.\d{1,2})?$/.test(str)) return null;
  const n = Number(str);
  return Number.isFinite(n) && n > 0 ? n : null;
};

const doTopup = async () => {
  if (saving.value) return;
  topupError.value = '';
  if (!String(topupAmount.value ?? '').trim()) {
    topupError.value = t('ownerWallet.amountRequired');
    return;
  }
  const amount = parseStrictAmount(topupAmount.value);
  if (amount === null) {
    topupError.value = t('ownerWallet.amountInvalid');
    return;
  }
  const projected = parseFloat(selected.value.wallet_balance || 0) + amount;
  const okTopup = await confirm({
    title: t('ownerWallet.topupConfirmTitle'),
    body: t('ownerWallet.topupConfirmBody', { amount: fmtBalance(amount), name: selected.value.name, balance: fmtBalance(projected) }),
    confirmLabel: t('ownerWallet.topupConfirmCta'),
    // B-41: a money-IN top-up is not destructive — no red danger styling.
    danger: false,
  });
  if (!okTopup) return;
  saving.value = true;
  topupKey = boundIdempotencyKey(topupKey, [
    selected.value.id, amount.toFixed(2), topupNote.value.trim(),
  ]);
  try {
    const res = await api.post('/owner/wallet/topup/', {
      customer_id: selected.value.id,
      amount: amount.toFixed(2),
      note: topupNote.value.trim() || t('ownerWallet.defaultNote'),
      idempotency_key: topupKey.key,
    });
    // Update the displayed balance
    selected.value = { ...selected.value, wallet_balance: res.data.new_balance };
    // Also update in search results
    const idx = searchResults.value.findIndex((c) => c.id === selected.value.id);
    if (idx >= 0) searchResults.value[idx] = { ...searchResults.value[idx], wallet_balance: res.data.new_balance };
    // Reflect the float we just spent down (server returns the new float balance).
    if (res.data.float_balance != null) floatBalance.value = res.data.float_balance;
    topupKey = null; // confirmed — next top-up gets a fresh key
    topupAmount.value = '';
    topupNote.value = '';
    toast.show(t('ownerWallet.topupSuccess'));
    // Refresh transaction history
    fetchHistory(selected.value.id);
  } catch (err) {
    const data = err?.response?.data || {};
    // Insufficient float (402) returns the current float — sync the display to it.
    if (data.float_balance != null) floatBalance.value = data.float_balance;
    topupError.value = data.detail || t('ownerWallet.topupFailed');
  } finally {
    saving.value = false;
  }
};

// ── Commission owed + driver-held cash (Z-report driver_cash/commission) ──
const commission = ref(null);
const heldByDriver = ref([]);
const fetchCommission = async () => {
  try {
    const { data } = await api.get('/owner/z-report/');
    const extras = zReportExtras(data);
    heldByDriver.value = extras?.heldByDriver || [];
    commission.value = extras?.hasCommission
      ? { owed: extras.commissionOwed, accruedToday: extras.commissionAccruedToday }
      : null;
  } catch {
    // Graceful: commission/held lines simply stay hidden on old backends.
    commission.value = null;
    heldByDriver.value = [];
  }
};
// Cash-out preview may carry the driver's COD held (BE contract 7 net rule).
const cashoutHeldAmount = computed(() =>
  Number(cashoutPreview.value?.cash_held ?? cashoutPreview.value?.cod_held ?? cashoutPreview.value?.driver_cash_held ?? 0) || 0,
);

onMounted(() => {
  fetchFloat();
  fetchShared();
  fetchCommission();
  const q = (route.query.q || '').toString().trim();
  if (q.length >= 2) {
    searchQuery.value = q;
    runSearch(q);
  }
});
</script>
