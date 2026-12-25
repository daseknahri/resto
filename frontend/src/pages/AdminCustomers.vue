<template>
  <div class="ui-page-shell space-y-5">
    <!-- Header -->
    <header class="ui-hero-ribbon ui-reveal px-4 py-3.5 md:px-5 md:py-4">
      <div class="flex items-start justify-between gap-3">
        <div>
          <p class="ui-kicker">{{ t('adminCustomers.kicker') }}</p>
          <h1 class="ui-display text-xl font-semibold tracking-tight text-white md:text-2xl leading-tight">{{ t('adminCustomers.title') }}</h1>
          <p class="mt-0.5 ui-subtle text-xs hidden sm:block">{{ t('adminCustomers.subtitle') }}</p>
        </div>
        <span v-if="!loading" class="ui-chip shrink-0 tabular-nums">
          {{ t('adminCustomers.totalLabel', { count: total }) }}
        </span>
      </div>
    </header>

    <!-- Search + filters -->
    <div class="ui-toolbar-band">
      <div class="flex flex-wrap items-center gap-3">
        <div class="relative flex-1 min-w-0" style="min-width: 180px">
          <AppIcon name="search" class="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" aria-hidden="true" />
          <input
            v-model="search"
            type="text"
            class="ui-input ps-10 pe-4 py-2.5 ui-touch-target"
            :aria-label="t('adminCustomers.searchPlaceholder')"
            :placeholder="t('adminCustomers.searchPlaceholder')"
            @input="onSearch"
          />
        </div>
        <label class="flex cursor-pointer items-center gap-2 text-sm text-slate-400 ui-touch-target">
          <input v-model="verifiedOnly" type="checkbox" class="accent-[var(--color-secondary,#f59e0b)]" @change="reload" />
          {{ t('adminCustomers.filterVerified') }}
        </label>
        <label class="flex cursor-pointer items-center gap-2 text-sm text-slate-400 ui-touch-target">
          <input v-model="driversOnly" type="checkbox" class="accent-[var(--color-secondary,#f59e0b)]" @change="reload" />
          {{ t('adminCustomers.filterDrivers') }}
        </label>
        <button
          class="ui-btn-outline ui-press ui-touch-target inline-flex items-center gap-1.5 px-4 py-2 text-sm disabled:opacity-50"
          :disabled="loading"
          :aria-busy="loading"
          @click="reload"
        >
          <svg v-if="loading" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-4 w-4 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
          {{ loading ? t('common.loading') : t('adminCustomers.refresh') }}
        </button>
      </div>
    </div>

    <!-- Loading -->
    <div v-if="loading" class="ui-skeleton overflow-hidden">
      <div v-for="i in 6" :key="i" class="flex items-center gap-4 border-b border-slate-800/60 px-4 py-3">
        <div class="h-3 w-32 animate-pulse rounded bg-slate-700/60" />
        <div class="h-3 w-24 animate-pulse rounded bg-slate-700/40 hidden sm:block" />
        <div class="ms-auto h-3 w-16 animate-pulse rounded bg-slate-800/50" />
      </div>
    </div>

    <!-- Error -->
    <div v-else-if="fetchError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
      <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
      <p class="flex-1 text-sm text-red-300">{{ t('adminCustomers.fetchError') }}</p>
      <button class="shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 hover:bg-red-500/10 ui-press ui-touch-target" @click="reload">
        {{ t('common.retry') }}
      </button>
    </div>

    <!-- Empty -->
    <div v-else-if="!customers.length" class="ui-empty-state text-center p-8 space-y-1">
      <p class="text-sm font-semibold text-slate-100">{{ t('adminCustomers.empty') }}</p>
      <p class="text-xs text-slate-400">{{ t('adminCustomers.emptyHint') }}</p>
    </div>

    <!-- Data views: table (md+) + card list (mobile) -->
    <template v-else>
      <!-- Desktop table (hidden on mobile) -->
      <div class="ui-table-wrap hidden md:block">
        <table class="w-full min-w-[640px] text-sm">
          <thead class="bg-slate-800/60 text-xs text-slate-400">
            <tr>
              <th scope="col" class="px-4 py-3 text-start">{{ t('adminCustomers.colCustomer') }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t('adminCustomers.colContact') }}</th>
              <th scope="col" class="px-4 py-3 text-end">{{ t('adminCustomers.colWallet') }}</th>
              <th scope="col" class="px-4 py-3 text-end">{{ t('adminCustomers.colLoyalty') }}</th>
              <th scope="col" class="px-4 py-3 text-end">{{ t('adminCustomers.colJoined') }}</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-700/40">
            <tr
              v-for="(c, index) in customers"
              :key="c.id"
              class="ui-reveal cursor-pointer transition-colors hover:bg-slate-800/30"
              :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
              tabindex="0"
              role="button"
              @click="openDetail(c)"
              @keydown.enter="openDetail(c)"
              @keydown.space.prevent="openDetail(c)"
            >
              <td class="px-4 py-3">
                <div class="flex items-center gap-2">
                  <span class="font-medium text-slate-200 truncate">{{ c.name || t('adminCustomers.unnamed') }}</span>
                  <span v-if="c.is_driver" class="ui-chip text-[10px] shrink-0 border-emerald-500/40 text-emerald-300">{{ t('adminCustomers.driver') }}</span>
                  <span v-if="c.is_suspended" class="ui-chip text-[10px] shrink-0 border-red-500/40 text-red-300">{{ t('adminCustomers.suspended') }}</span>
                </div>
              </td>
              <td class="px-4 py-3">
                <div class="flex flex-col gap-0.5">
                  <span class="flex items-center gap-1.5 text-slate-300">
                    {{ c.phone || '—' }}
                    <span v-if="c.phone && c.phone_verified" class="text-[10px] text-emerald-400" aria-hidden="true">✓</span>
                    <span v-if="c.phone && c.phone_verified" class="sr-only">{{ t('adminCustomers.verified') }}</span>
                  </span>
                  <span v-if="c.email" class="text-xs text-slate-500 truncate">{{ c.email }}</span>
                </div>
              </td>
              <td class="px-4 py-3 text-end">
                <span class="font-semibold tabular-nums" :class="parseFloat(c.wallet_balance) > 0 ? 'text-emerald-400' : 'text-slate-500'">
                  {{ fmtMoney(c.wallet_balance) }}
                </span>
              </td>
              <td class="px-4 py-3 text-end tabular-nums text-slate-300">{{ c.loyalty_points }}</td>
              <td class="px-4 py-3 text-end text-xs text-slate-500">{{ fmtDate(c.created_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Mobile card list (hidden on md+) -->
      <ul class="md:hidden space-y-2">
        <li
          v-for="(c, index) in customers"
          :key="c.id"
          class="ui-admin-card ui-reveal ui-surface-lift cursor-pointer"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
          tabindex="0"
          role="button"
          @click="openDetail(c)"
          @keydown.enter="openDetail(c)"
          @keydown.space.prevent="openDetail(c)"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <div class="flex items-center gap-1.5 flex-wrap">
                <span class="font-medium text-slate-200 truncate">{{ c.name || t('adminCustomers.unnamed') }}</span>
                <span v-if="c.is_driver" class="ui-chip text-[10px] shrink-0 border-emerald-500/40 text-emerald-300">{{ t('adminCustomers.driver') }}</span>
                <span v-if="c.is_suspended" class="ui-chip text-[10px] shrink-0 border-red-500/40 text-red-300">{{ t('adminCustomers.suspended') }}</span>
              </div>
              <p class="mt-0.5 text-xs text-slate-500 truncate">{{ c.phone || c.email || '' }}</p>
            </div>
            <div class="shrink-0 text-end">
              <p class="font-semibold tabular-nums text-sm" :class="parseFloat(c.wallet_balance) > 0 ? 'text-emerald-400' : 'text-slate-500'">{{ fmtMoney(c.wallet_balance) }}</p>
              <p class="text-[10px] text-slate-500 tabular-nums">{{ c.loyalty_points }} {{ t('adminCustomers.pointsUnit') }}</p>
            </div>
          </div>
          <p class="mt-1.5 text-[10px] text-slate-600">{{ fmtDate(c.created_at) }}</p>
        </li>
      </ul>
    </template>

    <!-- Pagination -->
    <div v-if="!loading && total > pageSize" class="flex items-center justify-between text-xs text-slate-400">
      <span class="tabular-nums">{{ t('adminCustomers.showing', { from: (page - 1) * pageSize + 1, to: Math.min(page * pageSize, total), total }) }}</span>
      <div class="flex gap-2">
        <button
          class="ui-btn-outline ui-press px-3 py-1.5 text-xs disabled:opacity-40"
          :disabled="page <= 1"
          :aria-label="t('adminCustomers.prev')"
          @click="changePage(page - 1)"
        >
          <AppIcon name="chevron-left" class="h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
          <span class="ms-1 hidden sm:inline">{{ t('adminCustomers.prev') }}</span>
        </button>
        <button
          class="ui-btn-outline ui-press px-3 py-1.5 text-xs disabled:opacity-40"
          :disabled="page * pageSize >= total"
          :aria-label="t('adminCustomers.next')"
          @click="changePage(page + 1)"
        >
          <span class="me-1 hidden sm:inline">{{ t('adminCustomers.next') }}</span>
          <AppIcon name="chevron-right" class="h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
        </button>
      </div>
    </div>

    <!-- Customer detail slide-over -->
    <Teleport to="body">
      <Transition enter-active-class="transition-opacity duration-200" enter-from-class="opacity-0" leave-active-class="transition-opacity duration-150" leave-to-class="opacity-0">
        <div v-if="selected" class="fixed inset-0 z-50 bg-black/60" @click.self="selected = null">
          <Transition
            enter-active-class="transition-transform duration-200"
            enter-from-class="ltr:translate-x-full rtl:-translate-x-full"
            leave-active-class="transition-transform duration-150"
            leave-to-class="ltr:translate-x-full rtl:-translate-x-full"
          >
            <aside
              v-if="selected"
              ref="slideOverRef"
              class="absolute end-0 top-0 h-full w-full max-w-md overflow-y-auto border-s border-slate-700 bg-slate-900 p-5 space-y-5"
              role="dialog"
              aria-modal="true"
              aria-labelledby="customer-detail-title"
            >
              <!-- Header -->
              <div class="flex items-start justify-between gap-3">
                <div class="min-w-0">
                  <p class="ui-kicker">{{ t('adminCustomers.detailKicker') }}</p>
                  <h2 id="customer-detail-title" class="text-lg font-semibold text-white truncate">{{ selected.name || t('adminCustomers.unnamed') }}</h2>
                  <p class="text-xs text-slate-500 truncate">{{ selected.phone || selected.email || ('#' + selected.id) }}</p>
                </div>
                <button class="ui-press shrink-0 rounded-full p-1.5 text-slate-500 hover:text-slate-300 ui-touch-target" :aria-label="t('common.close')" @click="selected = null">
                  <AppIcon name="close" class="h-4 w-4" aria-hidden="true" />
                </button>
              </div>

              <div v-if="loadingDetail" class="space-y-3">
                <div v-for="i in 4" :key="i" class="ui-skeleton h-12" />
              </div>

              <!-- Fetch error: don't leave the panel blank (no wallet balance / credit controls) -->
              <div v-else-if="detailError" class="space-y-3 py-8 text-center" role="alert">
                <p class="text-sm text-red-300">{{ detailError }}</p>
                <button class="ui-btn-outline px-4 py-1.5 text-xs" @click="openDetail(selected)">{{ t('common.retry') }}</button>
              </div>

              <template v-else-if="detail">
                <!-- Summary tiles -->
                <div class="grid grid-cols-2 gap-3">
                  <div class="ui-stat-tile p-3">
                    <p class="ui-stat-label">{{ t('adminCustomers.colWallet') }}</p>
                    <p class="ui-stat-value text-lg tabular-nums text-emerald-400">{{ fmtMoney(detail.wallet_balance) }}</p>
                  </div>
                  <div class="ui-stat-tile p-3">
                    <p class="ui-stat-label">{{ t('adminCustomers.trust') }}</p>
                    <p class="ui-stat-value text-lg tabular-nums">
                      <span v-if="detail.trust.avg_score != null" class="inline-flex items-center gap-1 text-amber-300"><AppIcon name="star" class="h-4 w-4 shrink-0" aria-hidden="true" />{{ formatRating(detail.trust.avg_score) }}</span><span v-else>{{ t('adminCustomers.trustNone') }}</span>
                      <span v-if="detail.trust.count" class="text-xs font-normal text-slate-500">({{ detail.trust.count }})</span>
                    </p>
                  </div>
                </div>
                <div class="flex flex-wrap gap-2">
                  <span
                    class="ui-chip text-[11px]"
                    :class="detail.phone_verified ? 'border-emerald-500/40 text-emerald-300' : ''"
                  >{{ detail.phone_verified ? t('adminCustomers.verified') : t('adminCustomers.unverified') }}</span>
                  <span class="ui-chip text-[11px]">{{ t('adminCustomers.colLoyalty') }}: <span class="tabular-nums">{{ detail.loyalty_points }}</span></span>
                  <span v-if="detail.is_driver" class="ui-chip text-[11px] border-sky-500/40 text-sky-300">{{ t('adminCustomers.driver') }} · <span class="tabular-nums">{{ detail.delivery_jobs }}</span></span>
                  <span v-if="detail.is_suspended" class="ui-chip text-[11px] border-red-500/40 text-red-300">{{ t('adminCustomers.suspended') }}</span>
                </div>

                <!-- Driver toggle -->
                <button
                  class="ui-btn-outline ui-press w-full py-2 text-sm disabled:opacity-50"
                  :class="detail.is_driver ? '' : 'border-sky-500/40 text-sky-300 hover:border-sky-400/70'"
                  :disabled="togglingDriver || togglingSuspend || savingProfile || crediting"
                  @click="toggleDriver"
                >{{ detail.is_driver ? t('adminCustomers.removeDriver') : t('adminCustomers.makeDriver') }}</button>

                <!-- A2-31: suspend / reactivate (admin flag; see backend note — no login/order enforcement yet) -->
                <button
                  class="ui-btn-outline ui-press w-full py-2 text-sm disabled:opacity-50"
                  :class="detail.is_suspended ? 'border-emerald-500/40 text-emerald-300 hover:border-emerald-400/70' : 'border-red-500/40 text-red-300 hover:border-red-400/70'"
                  :disabled="togglingSuspend || togglingDriver || savingProfile || crediting"
                  @click="toggleSuspend"
                >{{ detail.is_suspended ? t('adminCustomers.reactivate') : t('adminCustomers.suspend') }}</button>

                <!-- A2-31: profile edit (name / phone / email) -->
                <div class="ui-admin-card space-y-2.5">
                  <div class="flex items-center justify-between gap-2">
                    <p class="ui-kicker">{{ t('adminCustomers.editProfile') }}</p>
                    <button
                      v-if="!editingProfile"
                      class="ui-btn-outline ui-press px-3 py-1.5 text-xs"
                      @click="startEdit"
                    >{{ t('common.edit') }}</button>
                  </div>
                  <div v-if="editingProfile" class="space-y-2">
                    <input v-model="editName" type="text" maxlength="80" class="ui-input w-full text-sm" :placeholder="t('adminCustomers.editName')" :aria-label="t('adminCustomers.editName')" :aria-invalid="editErrorField === 'name' ? 'true' : undefined" :aria-describedby="editErrorField === 'name' ? 'admin-customers-edit-error' : undefined" />
                    <input v-model="editPhone" type="tel" maxlength="30" class="ui-input w-full text-sm" :placeholder="t('adminCustomers.editPhone')" :aria-label="t('adminCustomers.editPhone')" :aria-invalid="editErrorField === 'phone' ? 'true' : undefined" :aria-describedby="editErrorField === 'phone' ? 'admin-customers-edit-error' : undefined" />
                    <input v-model="editEmail" type="email" maxlength="254" class="ui-input w-full text-sm" :placeholder="t('adminCustomers.editEmail')" :aria-label="t('adminCustomers.editEmail')" :aria-invalid="editErrorField === 'email' ? 'true' : undefined" :aria-describedby="editErrorField === 'email' ? 'admin-customers-edit-error' : undefined" />
                    <p v-if="editError" id="admin-customers-edit-error" class="text-xs text-red-300" role="alert">{{ editError }}</p>
                    <div class="flex gap-2">
                      <button
                        class="ui-btn-primary ui-press flex-1 py-2 text-sm disabled:opacity-50"
                        :disabled="savingProfile || togglingDriver || togglingSuspend || crediting"
                        @click="saveProfile"
                      >{{ savingProfile ? t('common.loading') : t('common.save') }}</button>
                      <button
                        class="ui-btn-outline ui-press px-4 py-2 text-sm disabled:opacity-50"
                        :disabled="savingProfile || togglingDriver || togglingSuspend || crediting"
                        @click="editingProfile = false"
                      >{{ t('common.cancel') }}</button>
                    </div>
                  </div>
                </div>

                <!-- Credit wallet -->
                <div class="ui-admin-card space-y-2.5">
                  <p class="ui-kicker">{{ t('adminCustomers.creditTitle') }}</p>
                  <div class="flex gap-2">
                    <input v-model="creditAmount" type="number" step="0.01" min="0.01" max="100000" class="ui-input flex-1 text-sm" :placeholder="t('adminCustomers.creditAmount')" :aria-label="t('adminCustomers.creditAmount')" :aria-invalid="creditErrorField === 'amount' ? 'true' : undefined" :aria-describedby="creditErrorField === 'amount' ? 'admin-customers-credit-error' : undefined" />
                    <button
                      class="ui-btn-primary ui-press inline-flex shrink-0 items-center gap-1.5 px-4 py-2 text-sm disabled:opacity-50"
                      :disabled="crediting || togglingDriver || togglingSuspend || savingProfile || !creditAmount"
                      :aria-busy="crediting"
                      @click="creditWallet"
                    >
                      <svg v-if="crediting" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-4 w-4 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                      {{ crediting ? t('common.loading') : t('adminCustomers.creditBtn') }}
                    </button>
                  </div>
                  <input v-model="creditNote" type="text" maxlength="200" class="ui-input w-full text-sm" :placeholder="t('adminCustomers.creditNote')" :aria-label="t('adminCustomers.creditNote')" />
                  <p v-if="creditError" id="admin-customers-credit-error" class="text-xs text-red-300" role="alert">{{ creditError }}</p>
                </div>

                <!-- Orders across all restaurants -->
                <div class="space-y-2">
                  <p class="ui-kicker">{{ t('adminCustomers.ordersTitle') }}</p>
                  <p v-if="ordersTotal > 50" class="text-[11px] text-slate-500">{{ t('adminCustomers.ordersCapped', { shown: orders.length, total: ordersTotal }) }}</p>
                  <div v-if="loadingOrders" class="space-y-1.5">
                    <div v-for="i in 3" :key="i" class="ui-skeleton h-9" />
                  </div>
                  <div v-else-if="ordersError" class="ui-empty-state py-3 text-center space-y-2" role="alert">
                    <p class="text-xs text-red-300">{{ ordersError }}</p>
                    <button class="ui-btn-outline ui-press px-4 py-1.5 text-xs" @click="fetchOrders(selected.id)">{{ t('common.retry') }}</button>
                  </div>
                  <div v-else-if="!orders.length" class="ui-empty-state py-3 text-center">
                    <p class="text-xs text-slate-400">{{ t('adminCustomers.ordersEmpty') }}</p>
                  </div>
                  <ul v-else class="space-y-1.5">
                    <li v-for="o in orders" :key="o.restaurant + o.order_number" class="ui-admin-subcard flex items-center justify-between gap-2 px-3 py-2 text-xs">
                      <div class="min-w-0">
                        <p class="font-medium text-slate-200 truncate">{{ o.restaurant }} <span class="font-mono text-slate-500">#{{ o.order_number }}</span></p>
                        <p class="text-[10px] text-slate-500">{{ orderStatusLabel(o.status) }} · {{ fmtDate(o.created_at) }}</p>
                      </div>
                      <span class="shrink-0 font-semibold tabular-nums text-slate-300">{{ fmtMoney(o.total, o.currency) }}</span>
                    </li>
                  </ul>
                </div>

                <!-- Cross-restaurant ledger -->
                <div class="space-y-2">
                  <div class="flex items-center justify-between gap-2">
                    <p class="ui-kicker">{{ t('adminCustomers.ledgerTitle') }}</p>
                    <p v-if="detail.transactions_total > 50" class="text-[11px] text-slate-500">{{ t('adminCustomers.ledgerCapped', { shown: detail.transactions.length, total: detail.transactions_total }) }}</p>
                    <button
                      v-if="ledgerStale"
                      type="button"
                      class="ui-touch-target inline-flex items-center gap-1 rounded px-2 text-[11px] font-medium text-amber-300 hover:text-amber-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-400"
                      @click="refreshLedger"
                    >
                      <AppIcon name="refresh" class="h-3 w-3" />
                      {{ t('adminCustomers.ledgerStale') }}
                    </button>
                  </div>
                  <div v-if="!detail.transactions.length" class="ui-empty-state py-3 text-center">
                    <p class="text-xs text-slate-400">{{ t('adminCustomers.ledgerEmpty') }}</p>
                  </div>
                  <ul v-else class="space-y-1.5">
                    <li v-for="tx in detail.transactions" :key="tx.id" class="ui-admin-subcard flex items-center justify-between gap-2 px-3 py-2 text-xs">
                      <div class="min-w-0">
                        <p class="font-medium truncate" :class="isOutflow(tx.type) ? 'text-red-300' : 'text-slate-200'">
                          {{ txLabel(tx.type) }}<span v-if="tx.tenant_name" class="text-slate-500"> · {{ tx.tenant_name }}</span>
                        </p>
                        <p class="text-[10px] text-slate-500">{{ tx.reference || '' }} {{ fmtDate(tx.created_at) }}<span v-if="tx.balance_after != null"> · {{ t('adminCustomers.balanceAfter') }}: {{ fmtMoney(tx.balance_after) }}</span></p>
                      </div>
                      <span class="shrink-0 font-semibold tabular-nums" :class="isOutflow(tx.type) ? 'text-red-400' : 'text-emerald-400'">
                        {{ isOutflow(tx.type) ? '−' : '+' }}{{ fmtMoney(tx.amount) }}
                      </span>
                    </li>
                  </ul>
                </div>
              </template>
            </aside>
          </Transition>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import { useRoute } from 'vue-router';
import { useI18n } from '../composables/useI18n';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useFocusTrap } from '../composables/useFocusTrap';
import api from '../lib/api';
import { extractApiErrorMessage } from '../lib/api';
import { formatCurrencyString } from '../lib/intlFormatters';
import { boundIdempotencyKey } from '../lib/idempotency';
import { useToastStore } from '../stores/toast';

const { t, currentLocale } = useI18n();
const route = useRoute(); // A-22: ?customer=<id> deep-link auto-opens the detail slide-over
const { confirm } = useConfirmModal();
const toast = useToastStore();

const loading = ref(true);
const fetchError = ref(false);
const customers = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = 25;
const search = ref('');
const verifiedOnly = ref(false);
const driversOnly = ref(false);
let searchTimer = null;

// A2-25 (coordinator): trust rating, 1 decimal via the shared Intl path (same as
// fmtMoney/formatDate in this file and formatRating in AdminDrivers.vue).
const formatRating = (v) => {
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  try {
    return new Intl.NumberFormat(currentLocale.value, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(n);
  } catch {
    return n.toFixed(1);
  }
};

const fmtMoney = (v, currency = 'MAD') =>
  formatCurrencyString(currentLocale.value, v, currency, { maximumFractionDigits: 2 });

const fmtDate = (iso) => {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { dateStyle: 'medium' }).format(new Date(iso));
  } catch {
    return iso.slice(0, 10);
  }
};

// Heavy48-A: list sequence guard — search/filter/page fetches raced
// with no ordering, so a slow earlier response overwrote the newer
// filter's customers. Only the latest fetch may apply.
let _listSeq = 0;
const fetchCustomers = async () => {
  const seq = ++_listSeq;
  loading.value = true;
  fetchError.value = false;
  try {
    const params = { page: page.value, page_size: pageSize };
    if (search.value.trim()) params.search = search.value.trim();
    if (verifiedOnly.value) params.verified_only = 1;
    if (driversOnly.value) params.drivers_only = 1;
    const res = await api.get('/admin/customers/', { params });
    if (seq !== _listSeq) return;
    customers.value = res.data?.results || [];
    total.value = res.data?.total || 0;
  } catch {
    if (seq === _listSeq) fetchError.value = true;
  } finally {
    if (seq === _listSeq) loading.value = false;
  }
};

const reload = () => {
  page.value = 1;
  fetchCustomers();
};

const onSearch = () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(reload, 400);
};

const changePage = (p) => {
  page.value = p;
  fetchCustomers();
};

// ── Detail slide-over + admin actions ───────────────────────────────────────
const selected = ref(null);
const slideOverRef = ref(null);
useFocusTrap(slideOverRef, computed(() => !!selected.value));
const detail = ref(null);
const loadingDetail = ref(false);
const creditAmount = ref('');
const creditNote = ref('');
const crediting = ref(false);
const creditError = ref('');
const creditErrorField = ref(''); // heavy32-A: field the error belongs to
const detailError = ref(''); // panel-level fetch error (distinct from creditError = the credit-form error inside the panel)
let creditKey = null;
const togglingDriver = ref(false);
const togglingSuspend = ref(false);
const editingProfile = ref(false);
const editName = ref('');
const editPhone = ref('');
const editEmail = ref('');
const savingProfile = ref(false);
const editError = ref('');
const editErrorField = ref(''); // heavy32-A: field the error belongs to
const orders = ref([]);
const ordersTotal = ref(0);
const loadingOrders = ref(false);
const ordersError = ref(''); // cross-restaurant orders fetch failed (vs genuinely empty)
const ordersScanned = ref(0);
const ledgerStale = ref(false);
// Heavy48-A: detail identity guards. openDetail/fetchOrders/
// refreshLedger had no ordering: a slow detail for customer A landed
// under selected B (balance/ledger of A, actions posting to B), and
// the credit/suspend/driver/profile actions read selected/detail
// AFTER their confirm await, so switching customers during the
// confirm retargeted the action. Loads are sequence+identity
// guarded, actions capture the customer id at entry and re-check it
// after the confirm, and detail actions serialize on any busy lock.
let _detailSeq = 0;
let _ordersSeq = 0;
let _ledgerSeq = 0;
const _detailBusy = () =>
  crediting.value || togglingDriver.value || togglingSuspend.value ||
  savingProfile.value;

const CREDIT_MAX = 100000; // mirrors the server cap (AdminCustomerCreditView: amount > 100000 -> 400)
const ORDER_STATUS_KEY = {
  pending: 'orderStatus.statusPending',
  confirmed: 'orderStatus.statusConfirmed',
  preparing: 'orderStatus.statusPreparing',
  ready: 'orderStatus.statusReady',
  completed: 'orderStatus.statusCompleted',
  cancelled: 'orderStatus.statusCancelled',
  scheduled: 'orderStatus.statusScheduled',
};
// A2-15: an unknown/future status is labelled "Unknown", never mislabelled "Pending".
const orderStatusLabel = (s) => t(ORDER_STATUS_KEY[s] || 'orderStatus.statusUnknown');

const fetchOrders = async (id) => {
  const seq = ++_ordersSeq;
  orders.value = [];
  ordersTotal.value = 0;
  ordersError.value = '';
  loadingOrders.value = true;
  try {
    const res = await api.get(`/admin/customers/${id}/orders/`);
    if (seq !== _ordersSeq || selected.value?.id !== id) return;
    orders.value = res.data?.results || [];
    // A2-04: the backend returns the total count — surface it (latest 50 of N).
    ordersTotal.value = res.data?.count || 0;
    ordersScanned.value = res.data?.scanned_restaurants || 0;
  } catch {
    if (seq !== _ordersSeq || selected.value?.id !== id) return;
    orders.value = [];
    ordersTotal.value = 0;
    ordersError.value = t('adminCustomers.ordersError');
  } finally {
    if (seq === _ordersSeq) loadingOrders.value = false;
  }
};

const TX_KEY = {
  topup: 'customerAccount.walletTxTopup',
  payment: 'customerAccount.walletTxPayment',
  refund: 'customerAccount.walletTxRefund',
  bonus: 'customerAccount.walletTxBonus',
  loyalty: 'customerAccount.walletTxLoyalty',
  transfer_in: 'customerAccount.walletTxTransferIn',
  transfer_out: 'customerAccount.walletTxTransferOut',
  adjustment: 'adminCustomers.txAdjustment',
  // A2-05: earning + cashout had no label (generic "Transaction") and cashout
  // rendered as an inflow (+, green). Earning is driver pay for a delivered job.
  earning: 'customerAccount.walletTxEarning',
  cashout: 'customerAccount.walletTxCashout',
};
const txLabel = (type) => t(TX_KEY[type] || 'customerAccount.walletTxFallback');
const isOutflow = (type) => type === 'payment' || type === 'transfer_out' || type === 'cashout';

const refreshLedger = () => {
  if (!selected.value) return;
  const id = selected.value.id;
  const seq = ++_ledgerSeq;
  ledgerStale.value = false;
  return api.get(`/admin/customers/${id}/`).then((r) => {
    if (seq === _ledgerSeq && selected.value?.id === id) detail.value = r.data;
  }).catch(() => {
    if (seq === _ledgerSeq && selected.value?.id === id) ledgerStale.value = true;
  });
};

const openDetail = async (c) => {
  const seq = ++_detailSeq;
  _ledgerSeq += 1;
  _ordersSeq += 1;
  selected.value = c;
  detail.value = null;
  creditAmount.value = '';
  creditNote.value = '';
  creditError.value = '';
  creditErrorField.value = '';
  detailError.value = '';
  creditKey = null;
  editingProfile.value = false;
  editError.value = '';
  editErrorField.value = '';
  ledgerStale.value = false;
  loadingDetail.value = true;
  try {
    const res = await api.get(`/admin/customers/${c.id}/`);
    if (seq !== _detailSeq || selected.value?.id !== c.id) return;
    detail.value = res.data;
  } catch {
    if (seq !== _detailSeq || selected.value?.id !== c.id) return;
    detailError.value = t('adminCustomers.fetchError');
  } finally {
    if (seq === _detailSeq) loadingDetail.value = false;
  }
  fetchOrders(c.id); // marketplace-wide order history (scans tenant schemas, on-demand)
};

const syncRow = (patch, id = selected.value?.id) => {
  const row = customers.value.find((c) => c.id === id);
  if (row) Object.assign(row, patch);
};

const creditWallet = async () => {
  if (_detailBusy() || !selected.value) return; // double-tap + serialize
  const customerId = selected.value.id;
  const note = creditNote.value.trim();
  creditError.value = '';
  creditErrorField.value = '';
  const amount = parseFloat(creditAmount.value);
  if (!amount || amount <= 0) { creditErrorField.value = 'amount'; creditError.value = t('adminCustomers.creditFailed'); return; }
  // A2-29: the server rejects amount > 100000 — fail here, before the confirm modal.
  if (amount > CREDIT_MAX) { creditErrorField.value = 'amount'; creditError.value = t('adminCustomers.creditMax'); return; }
  const projected = parseFloat(detail.value?.wallet_balance || 0) + amount;
  const okCredit = await confirm({
    title: t('adminCustomers.creditConfirmTitle'),
    body: t('adminCustomers.creditConfirmBody', { amount: fmtMoney(amount), name: selected.value?.name || t('adminCustomers.unnamed'), balance: fmtMoney(projected) }),
    confirmLabel: t('adminCustomers.creditConfirmCta'),
    danger: true,
  });
  // Heavy48-A: the confirm named customer A — if the panel moved to
  // B (or another detail action started) while it was open, abort
  // instead of crediting B with A's confirmed amount.
  if (!okCredit || selected.value?.id !== customerId || _detailBusy()) return;
  crediting.value = true;
  creditKey = boundIdempotencyKey(creditKey, [
    customerId, amount.toFixed(2), note,
  ]);
  try {
    const res = await api.post(`/admin/customers/${customerId}/credit/`, {
      amount: amount.toFixed(2),
      note,
      idempotency_key: creditKey.key,
    });
    creditKey = null;
    if (selected.value?.id === customerId && detail.value) {
      detail.value.wallet_balance = res.data.new_balance;
      creditAmount.value = '';
      creditNote.value = '';
    }
    syncRow({ wallet_balance: res.data.new_balance }, customerId);
    // refresh the ledger quietly (no skeleton flash); retry once on failure, else flag as stale
    const ledgerSeq = ++_ledgerSeq;
    api.get(`/admin/customers/${customerId}/`).then((r) => {
      if (ledgerSeq === _ledgerSeq && selected.value?.id === customerId) {
        detail.value = r.data;
      }
    }).catch(() => { if (selected.value?.id === customerId) refreshLedger(); });
  } catch (err) {
    // A2-29: shared extractor + translated fallback — the raw backend English
    // detail must not reach the admin (same class as C-06).
    creditError.value = extractApiErrorMessage(err, t('adminCustomers.creditFailed'));
  } finally {
    crediting.value = false;
  }
};

const toggleSuspend = async () => {
  if (_detailBusy() || !selected.value || !detail.value) return;
  const customerId = selected.value.id;
  const suspending = !detail.value.is_suspended;
  const ok = await confirm({
    title: t(suspending ? 'adminCustomers.suspendConfirmTitle' : 'adminCustomers.reactivateConfirmTitle', { name: detail.value.name || '' }),
    body: t(suspending ? 'adminCustomers.suspendConfirmBody' : 'adminCustomers.reactivateConfirmBody'),
    confirmLabel: t(suspending ? 'adminCustomers.suspend' : 'adminCustomers.reactivate'),
    danger: suspending,
  });
  if (!ok || selected.value?.id !== customerId || _detailBusy()) return;
  togglingSuspend.value = true;
  try {
    const res = await api.patch(`/admin/customers/${customerId}/`, { is_suspended: suspending });
    if (selected.value?.id === customerId && detail.value) {
      detail.value.is_suspended = res.data.is_suspended;
    }
    syncRow({ is_suspended: res.data.is_suspended }, customerId);
  } catch (err) {
    toast.show(extractApiErrorMessage(err, t('adminCustomers.suspendFailed')), 'error');
  } finally {
    togglingSuspend.value = false;
  }
};

const startEdit = () => {
  editName.value = detail.value.name || '';
  editPhone.value = detail.value.phone || '';
  editEmail.value = detail.value.email || '';
  editError.value = '';
  editErrorField.value = '';
  editingProfile.value = true;
};

const saveProfile = async () => {
  if (_detailBusy() || !selected.value) return;
  const customerId = selected.value.id;
  editError.value = '';
  editErrorField.value = '';
  const name = editName.value.trim();
  const phone = editPhone.value.trim();
  const email = editEmail.value.trim();
  if (name.length > 80 || phone.length > 30 || (email && (!email.includes('@') || email.length > 254))) {
    editErrorField.value = name.length > 80 ? 'name' : phone.length > 30 ? 'phone' : 'email';
    editError.value = t('adminCustomers.profileInvalid');
    return;
  }
  savingProfile.value = true;
  try {
    const res = await api.patch(`/admin/customers/${customerId}/`, { name, phone, email });
    if (selected.value?.id === customerId && detail.value) {
      detail.value.name = res.data.name;
      detail.value.phone = res.data.phone;
      detail.value.email = res.data.email;
      editingProfile.value = false;
    }
    syncRow({ name: res.data.name, phone: res.data.phone, email: res.data.email }, customerId);
    toast.show(t('adminCustomers.profileSaved'), 'success');
  } catch (err) {
    editError.value = extractApiErrorMessage(err, t('common.saveFailed'));
  } finally {
    savingProfile.value = false;
  }
};

const toggleDriver = async () => {
  if (_detailBusy() || !selected.value || !detail.value) return;
  const customerId = selected.value.id;
  const removing = detail.value.is_driver;
  if (removing) {
    // A2-01: removing a driver re-opens their in-flight delivery jobs to
    // dispatch — confirm first, like every other destructive admin action.
    const ok = await confirm({
      title: t('adminCustomers.removeDriverConfirmTitle', { name: detail.value.name || '' }),
      body: t('adminCustomers.removeDriverConfirmBody', { count: detail.value.delivery_jobs || 0 }),
      confirmLabel: t('adminCustomers.removeDriver'),
      danger: true,
    });
    if (!ok) return;
  }
  if (selected.value?.id !== customerId || _detailBusy()) return;
  togglingDriver.value = true;
  try {
    const res = await api.patch(`/admin/customers/${customerId}/`, { is_driver: !removing });
    if (selected.value?.id === customerId && detail.value) {
      detail.value.is_driver = res.data.is_driver;
    }
    syncRow({ is_driver: res.data.is_driver }, customerId);
    if (removing) {
      const reopened = res.data.reopened_deliveries || 0;
      toast.show(
        reopened
          ? t('adminCustomers.driverRemovedReopened', { count: reopened })
          : t('adminCustomers.driverRemoved'),
        'success',
      );
    }
  } catch {
    toast.show(t('common.saveFailed'), 'error');
  } finally {
    togglingDriver.value = false;
  }
};

// A-22: deep-link from AdminWallet (?customer=<id>) auto-opens that customer's
// detail slide-over. The id is validated; an unknown id still opens the panel
// (openDetail fetches by id, so a stale link shows the fetch error, not a crash).
const openFromQuery = () => {
  const raw = route.query?.customer;
  const id = Number(Array.isArray(raw) ? raw[0] : raw);
  if (!raw || !Number.isInteger(id) || id <= 0) return;
  const row = customers.value.find((c) => c.id === id);
  openDetail(row || { id });
};

onMounted(async () => {
  await fetchCustomers();
  openFromQuery();
});
</script>
