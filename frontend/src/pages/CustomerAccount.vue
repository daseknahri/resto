<template>
  <div class="ui-safe-bottom min-h-dvh bg-slate-950">

    <!-- ══════════════════════════ LOADING ══════════════════════════ -->
    <div v-if="!customerStore.loaded" class="flex min-h-[65dvh] flex-col items-center justify-center gap-5 px-4" aria-busy="true" :aria-label="t('common.loading')">
      <div class="h-16 w-16 animate-pulse rounded-3xl border border-slate-700/60 bg-slate-900/60" />
      <div class="space-y-2 text-center">
        <div class="mx-auto h-4 w-32 animate-pulse rounded-lg bg-slate-800" />
        <div class="mx-auto h-3 w-48 animate-pulse rounded-lg bg-slate-800/60" />
      </div>
      <div class="h-9 w-36 animate-pulse rounded-full bg-slate-800" />
    </div>

    <!-- ══════════════════════════ NOT SIGNED IN ══════════════════════════ -->
    <template v-else-if="!customerStore.isAuthenticated">

      <!-- Sign-in hero -->
      <div class="relative overflow-hidden bg-slate-950 ui-reveal">
        <div class="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_50%_-10%,rgba(245,158,11,0.13),transparent_65%)]" />
        <div class="relative px-4 pb-8 pt-10 text-center space-y-5">
          <div class="mx-auto flex h-20 w-20 items-center justify-center rounded-[22px] border border-slate-700/60 bg-gradient-to-br from-slate-800/80 to-slate-900/80 shadow-xl">
            <AppIcon name="user" class="h-9 w-9 text-slate-400" aria-hidden="true" />
          </div>
          <div class="space-y-2">
            <h1 class="ui-page-title">{{ t('customerAccount.title') }}</h1>
            <p class="ui-subtle mx-auto max-w-xs leading-relaxed">{{ t('customerAccount.crossRestaurantNote') }}</p>
          </div>
          <button class="ui-btn-primary ui-touch-target mx-auto gap-2 px-6" @click="showAuthModal = true">
            <AppIcon name="user" class="h-3.5 w-3.5" aria-hidden="true" />
            {{ t('customerAccount.signIn') }}
          </button>
        </div>
      </div>

      <!-- Benefits grid -->
      <div class="px-3 pb-28 space-y-3">
        <div class="grid grid-cols-2 gap-2">
          <div
            v-for="(b, idx) in benefits"
            :key="b.key"
            class="ui-panel ui-reveal flex items-start gap-2.5 p-3"
            :style="{ '--ui-delay': `${idx * 40}ms` }"
          >
            <div class="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-xl border border-[var(--color-secondary)]/25 bg-[var(--color-secondary)]/8">
              <AppIcon :name="b.icon" class="h-3.5 w-3.5 text-[var(--color-secondary)]" aria-hidden="true" />
            </div>
            <p class="mt-0.5 text-[11px] leading-snug text-slate-400">{{ b.label }}</p>
          </div>
        </div>

        <!-- Local orders this device -->
        <section v-if="cart.recentOrders?.length" class="ui-panel p-4 space-y-3">
          <p class="ui-kicker">{{ t('customerAccount.localOrdersTitle') }}</p>
          <ul class="space-y-2">
            <li
              v-for="order in cart.recentOrders"
              :key="order.order_number"
              class="flex items-center justify-between gap-2 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2.5 text-xs"
            >
              <RouterLink
                :to="{ name: 'order-status', params: { orderNumber: order.order_number } }"
                class="font-semibold text-[var(--color-secondary)] hover:opacity-80"
              >{{ t('customerAccount.orderNumber', { number: order.order_number }) }}</RouterLink>
              <span v-if="order.total" class="tabular-nums text-slate-400">{{ formatCurrency(order.total, order.currency || 'MAD') }}</span>
            </li>
          </ul>
        </section>

        <!-- Find order by phone (guest lookup) -->
        <RouterLink
          :to="{ name: 'find-my-order' }"
          class="flex items-center justify-between rounded-2xl border border-slate-700/60 bg-slate-900/40 px-4 py-3 text-sm text-slate-300 hover:border-slate-600 hover:text-white transition-colors"
        >
          <span class="flex items-center gap-2.5">
            <AppIcon name="search" class="h-4 w-4 text-slate-400" aria-hidden="true" />
            {{ t('customerLayout.findMyOrder') }}
          </span>
          <AppIcon name="arrowRight" class="h-3.5 w-3.5 text-slate-500 rtl:scale-x-[-1]" aria-hidden="true" />
        </RouterLink>
      </div>
    </template>

    <!-- ══════════════════════════ SIGNED IN ══════════════════════════ -->
    <template v-else>

      <!-- ──────────────── Account hero header ──────────────── -->
      <header class="relative overflow-hidden bg-slate-950 pb-4 pt-5 ui-reveal">
        <!-- Ambient glow -->
        <div class="pointer-events-none absolute inset-0 bg-gradient-to-b from-[var(--color-secondary)]/7 via-transparent to-transparent" />
        <div class="pointer-events-none absolute -top-10 start-[-2.5rem] h-48 w-48 rounded-full bg-[var(--color-secondary)]/5 blur-3xl" />

        <div class="relative px-4">
          <!-- Avatar + name row -->
          <div class="flex items-start gap-3.5">
            <!-- Avatar -->
            <div class="relative shrink-0">
              <div
                class="flex h-[58px] w-[58px] items-center justify-center rounded-[18px] border-2 shadow-lg shadow-black/30"
                style="border-color:rgba(var(--color-secondary-rgb,245,158,11),0.35);background:linear-gradient(135deg,rgba(var(--color-secondary-rgb,245,158,11),0.18),rgba(var(--color-secondary-rgb,245,158,11),0.04))"
              >
                <span class="text-lg font-black tracking-tight text-[var(--color-secondary)] select-none">{{ initials }}</span>
              </div>
              <!-- Online dot -->
              <span class="absolute -bottom-0.5 end-[-2px] h-3 w-3 rounded-full border-2 border-slate-950 bg-emerald-400" aria-hidden="true" />
            </div>

            <!-- Name + contact + badges -->
            <div class="min-w-0 flex-1 pt-1">
              <h1 class="truncate text-[17px] font-bold leading-tight text-white">
                {{ customerStore.customer?.name || t('customerAccount.title') }}
              </h1>
              <p class="mt-0.5 truncate text-xs text-slate-400">
                {{ customerStore.customer?.phone || customerStore.customer?.email || '—' }}
              </p>
              <div class="mt-1.5 flex flex-wrap gap-1">
                <span
                  v-if="customerStore.customer?.phone_verified"
                  class="inline-flex items-center gap-0.5 rounded-full bg-emerald-500/12 px-1.5 py-0.5 text-[10px] font-medium text-emerald-400"
                >
                  <AppIcon name="check" class="h-2.5 w-2.5" />{{ t('customerAccount.verifiedPhone') }}
                </span>
                <span
                  v-if="customerStore.customer?.email_verified"
                  class="inline-flex items-center gap-0.5 rounded-full bg-sky-500/12 px-1.5 py-0.5 text-[10px] font-medium text-sky-400"
                >
                  <AppIcon name="check" class="h-2.5 w-2.5" />{{ t('customerAccount.verifiedEmail') }}
                </span>
              </div>
            </div>

            <!-- Sign out -->
            <button
              class="shrink-0 rounded-xl border border-slate-700/50 bg-slate-900/50 px-2.5 py-1.5 text-[11px] font-medium text-slate-400 transition-colors hover:border-red-500/40 hover:bg-red-500/8 hover:text-red-300"
              :aria-label="t('common.signOut')"
              @click="handleLogout"
            >
              <AppIcon name="logout" class="inline h-3.5 w-3.5 -mt-0.5" aria-hidden="true" />
            </button>
          </div>

          <!-- Stats row — 2×2 tappable tiles -->
          <div class="mt-4 grid grid-cols-2 gap-2">
            <!-- Wallet -->
            <button
              class="group flex flex-col items-center gap-0.5 rounded-2xl border border-slate-800/70 bg-slate-900/50 px-2 py-3 transition-colors active:scale-[0.97] hover:border-[var(--color-secondary)]/30 hover:bg-[var(--color-secondary)]/5 ui-touch-target"
              :aria-label="t('customerAccount.walletTitle')"
              @click="activeTab = 'wallet'"
            >
              <p class="text-sm font-bold tabular-nums leading-tight" :class="walletBalance > 0 ? 'text-[var(--color-secondary)]' : 'text-slate-500'">
                {{ formatPrice(walletBalance) }}
              </p>
              <p class="text-[10px] uppercase tracking-wider text-slate-500" aria-hidden="true">{{ t('customerAccount.walletTitle') }}</p>
              <p v-if="walletBalance <= 0 && !walletUnavailable" class="mt-0.5 text-[9px] font-semibold text-[var(--color-secondary)]/70">{{ t('customerAccount.topUpHint') }}</p>
            </button>

            <!-- Loyalty -->
            <button
              class="group flex flex-col items-center gap-0.5 rounded-2xl border border-slate-800/70 bg-slate-900/50 px-2 py-3 transition-colors active:scale-[0.97] hover:border-indigo-500/30 hover:bg-indigo-500/5 ui-touch-target"
              :aria-label="t('customerAccount.loyaltyTitle')"
              @click="activeTab = 'wallet'"
            >
              <p
                class="text-sm font-bold tabular-nums leading-tight"
                :class="loyaltyConfig?.enabled && loyaltyConfig.redeem_threshold > 0 && loyaltyPoints >= loyaltyConfig.redeem_threshold
                  ? 'text-emerald-300'
                  : loyaltyPoints > 0 ? 'text-indigo-300' : 'text-slate-500'"
              >
                {{ loyaltyPoints }}
              </p>
              <p class="text-[10px] uppercase tracking-wider text-slate-500" aria-hidden="true">{{ t('customerAccount.loyaltyPts') }}</p>
            </button>

            <!-- Orders -->
            <button
              class="group flex flex-col items-center gap-0.5 rounded-2xl border border-slate-800/70 bg-slate-900/50 px-2 py-3 transition-colors active:scale-[0.97] hover:border-sky-500/30 hover:bg-sky-500/5 ui-touch-target"
              :aria-label="t('customerAccount.ordersTitle')"
              @click="activeTab = 'orders'"
            >
              <p class="text-sm font-bold tabular-nums leading-tight" :class="loadingOrders ? '' : (apiOrders.length > 0 ? 'text-sky-300' : 'text-slate-500')">
                <span v-if="loadingOrders" class="inline-block h-3.5 w-5 animate-pulse rounded bg-slate-700/70" aria-hidden="true" />
                <template v-else>{{ apiOrders.length }}</template>
              </p>
              <p class="text-[10px] uppercase tracking-wider text-slate-500" aria-hidden="true">{{ t('customerAccount.ordersTitle') }}</p>
            </button>

            <!-- Reviews -->
            <button
              class="group relative flex flex-col items-center gap-0.5 rounded-2xl border border-slate-800/70 bg-slate-900/50 px-2 py-3 transition-colors active:scale-[0.97] hover:border-amber-500/30 hover:bg-amber-500/5 ui-touch-target"
              :aria-label="t('customerAccount.reviewsTabLabel')"
              @click="activeTab = 'reviews'"
            >
              <!-- Pending dot -->
              <span
                v-if="!loadingOrders && pendingReviewsCount"
                class="absolute end-2 top-2 h-1.5 w-1.5 rounded-full bg-amber-400"
                aria-hidden="true"
              />
              <p
                class="text-sm font-bold leading-tight"
                :class="submittedReviewsCount ? 'text-amber-400' : pendingReviewsCount ? 'text-amber-400/60' : 'text-slate-500'"
              >
                <template v-if="loadingOrders">…</template>
                <template v-else-if="submittedReviewsCount">{{ reviewsAvgScore.toFixed(1) }}<span class="text-xs">★</span></template>
                <template v-else-if="pendingReviewsCount">{{ pendingReviewsCount }}</template>
                <template v-else>—</template>
              </p>
              <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t('customerAccount.reviewsTabLabel') }}</p>
            </button>
          </div>
        </div>
      </header>

      <!-- ──────────────── Live order banner (always visible) ──────────────── -->
      <div v-if="!loadingOrders && activeOrders.length" class="px-3 pb-2 space-y-2 bg-slate-950" aria-live="polite" aria-atomic="false">
        <div
          v-for="order in activeOrders"
          :key="order.order_number"
          class="ui-reveal relative overflow-hidden rounded-2xl border border-[var(--color-secondary)]/35 bg-[var(--color-secondary)]/7 p-3"
        >
          <div class="pointer-events-none absolute inset-0 rounded-2xl ring-1 ring-inset ring-[var(--color-secondary)]/12 motion-safe:animate-pulse" aria-hidden="true" />
          <div class="relative flex items-center gap-3">
            <span class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/12" aria-hidden="true">
              <span class="block h-2 w-2 motion-safe:animate-ping rounded-full bg-[var(--color-secondary)]" />
            </span>
            <div class="min-w-0 flex-1">
              <p class="truncate text-sm font-semibold text-[var(--color-secondary)]">
                {{ t('customerAccount.orderNumber', { number: order.order_number }) }}
              </p>
              <p class="text-[11px] text-slate-400">{{ statusLabel(order.status, order.business_type) }}</p>
              <p v-if="scheduledDueLabel(order)" class="mt-0.5 text-[10px] font-semibold text-violet-300/90">
                {{ scheduledDueLabel(order) }}
              </p>
              <p v-if="order.estimated_ready_minutes && ['confirmed','preparing'].includes(order.status)" class="mt-0.5 flex items-center gap-1 text-[10px] font-semibold text-emerald-300/80">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 shrink-0" aria-hidden="true"><circle cx="8" cy="8" r="6.25"/><path d="M8 4.75V8l2.25 2"/></svg>
                {{ t('customerAccount.etaMin', { min: order.estimated_ready_minutes }) }}
              </p>
            </div>
            <RouterLink
              :to="{ name: 'order-status', params: { orderNumber: order.order_number } }"
              class="shrink-0 inline-flex items-center gap-1 rounded-xl border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 px-3 py-1.5 text-xs font-semibold text-[var(--color-secondary)] transition hover:bg-[var(--color-secondary)]/20 ui-touch-target"
            >
              {{ t('customerAccount.trackOrder') }}
              <AppIcon name="arrowRight" class="h-3 w-3 rtl:scale-x-[-1]" aria-hidden="true" />
            </RouterLink>
          </div>
        </div>
      </div>

      <!-- ──────────────── Tab navigation bar ──────────────── -->
      <div class="sticky top-0 z-20 border-b border-slate-800/70 bg-slate-950/96 backdrop-blur-md">
        <nav class="flex" role="tablist" :aria-label="t('customerAccount.tabNav')">
          <button
            v-for="tab in TABS"
            :id="'tab-' + tab.id"
            :key="tab.id"
            role="tab"
            :aria-selected="activeTab === tab.id"
            aria-controls="customer-account-tabpanel"
            class="relative flex flex-1 flex-col items-center gap-0.5 py-2.5 transition-colors"
            :class="activeTab === tab.id ? 'text-[var(--color-secondary)]' : 'text-slate-500 hover:text-slate-300'"
            @click="activeTab = tab.id"
          >
            <AppIcon :name="tab.icon" class="h-4 w-4" />
            <span class="text-[10px] font-semibold leading-none tracking-wide">{{ tab.label }}</span>
            <!-- Active underline -->
            <span
              v-if="activeTab === tab.id"
              class="absolute bottom-0 start-3 end-3 h-[2px] rounded-full bg-[var(--color-secondary)]"
              aria-hidden="true"
            />
            <!-- Live order dot on Orders tab -->
            <span
              v-if="tab.id === 'orders' && activeOrders.length && activeTab !== 'orders'"
              class="absolute end-[calc(50%-10px)] top-1.5 h-1.5 w-1.5 rounded-full bg-[var(--color-secondary)]"
              aria-hidden="true"
            />
            <!-- Pending reviews dot on Reviews tab -->
            <span
              v-if="tab.id === 'reviews' && pendingReviews.length && activeTab !== 'reviews'"
              class="absolute end-[calc(50%-10px)] top-1.5 h-1.5 w-1.5 rounded-full bg-amber-400"
              aria-hidden="true"
            />
          </button>
        </nav>
      </div>

      <!-- ──────────────── Tab content ──────────────── -->
      <div id="customer-account-tabpanel" class="px-3 py-3 pb-28 space-y-3" role="tabpanel" :aria-labelledby="'tab-' + activeTab">

        <!-- ════════════ OVERVIEW TAB ════════════ -->
        <template v-if="activeTab === 'overview'">

          <!-- Quick-nav tiles 2×2 -->
          <div class="grid grid-cols-2 gap-2">
            <!-- Orders tile -->
            <button
              class="group ui-panel ui-surface-lift ui-reveal flex items-center gap-3 p-3.5 text-start hover:border-sky-500/30"
              style="--ui-delay: 0ms"
              @click="activeTab = 'orders'"
            >
              <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-2xl border border-sky-500/25 bg-sky-500/8 transition group-hover:bg-sky-500/15">
                <AppIcon name="calendar" class="h-4 w-4 text-sky-400" aria-hidden="true" />
              </div>
              <div class="min-w-0 flex-1">
                <p class="text-xs font-semibold leading-tight text-slate-200">{{ t('customerAccount.ordersTitle') }}</p>
                <p class="mt-0.5 text-[10px] text-slate-500">{{ t('customerAccount.ordersCount', { count: apiOrders.length }) }}</p>
              </div>
              <AppIcon name="arrowRight" class="h-3.5 w-3.5 shrink-0 text-slate-600 transition group-hover:translate-x-0.5 group-hover:text-sky-400 rtl:scale-x-[-1]" aria-hidden="true" />
            </button>

            <!-- Wallet tile -->
            <button
              class="group ui-panel ui-surface-lift ui-reveal flex items-center gap-3 p-3.5 text-start hover:border-[var(--color-secondary)]/30"
              style="--ui-delay: 40ms"
              @click="activeTab = 'wallet'"
            >
              <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-2xl border border-[var(--color-secondary)]/25 bg-[var(--color-secondary)]/8 transition group-hover:bg-[var(--color-secondary)]/15">
                <AppIcon name="tag" class="h-4 w-4 text-[var(--color-secondary)]" aria-hidden="true" />
              </div>
              <div class="min-w-0 flex-1">
                <p class="text-xs font-semibold leading-tight text-slate-200">{{ t('customerAccount.walletTitle') }}</p>
                <p class="mt-0.5 text-[10px] tabular-nums" :class="walletBalance > 0 ? 'text-[var(--color-secondary)]' : 'text-slate-500'">
                  {{ formatPrice(walletBalance) }}
                </p>
              </div>
              <AppIcon name="arrowRight" class="h-3.5 w-3.5 shrink-0 text-slate-600 transition group-hover:translate-x-0.5 group-hover:text-[var(--color-secondary)] rtl:scale-x-[-1]" aria-hidden="true" />
            </button>

            <!-- Rewards tile -->
            <button
              class="group ui-panel ui-surface-lift ui-reveal flex items-center gap-3 p-3.5 text-start hover:border-indigo-500/30"
              style="--ui-delay: 80ms"
              @click="activeTab = 'wallet'"
            >
              <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-2xl border border-indigo-500/25 bg-indigo-500/8 transition group-hover:bg-indigo-500/15">
                <AppIcon name="star" class="h-4 w-4 text-indigo-400" aria-hidden="true" />
              </div>
              <div class="min-w-0 flex-1">
                <p class="text-xs font-semibold leading-tight text-slate-200">{{ t('customerAccount.loyaltyTitle') }}</p>
                <p v-if="loyaltyConfig?.enabled && loyaltyConfig.redeem_threshold > 0 && loyaltyPoints >= loyaltyConfig.redeem_threshold" class="mt-0.5 text-[10px] font-semibold text-emerald-400">
                  {{ t('customerAccount.loyaltyTileReady') }}
                </p>
                <p v-else-if="loyaltyConfig?.enabled && loyaltyConfig.redeem_threshold > 0" class="mt-0.5 text-[10px] text-indigo-400">
                  {{ loyaltyPoints }} / {{ loyaltyConfig.redeem_threshold }} {{ t('customerAccount.loyaltyPts') }}
                </p>
                <p v-else class="mt-0.5 text-[10px]" :class="loyaltyPoints > 0 ? 'text-indigo-400' : 'text-slate-500'">
                  {{ loyaltyPoints }} {{ t('customerAccount.loyaltyPts') }}
                </p>
              </div>
              <AppIcon name="arrowRight" class="h-3.5 w-3.5 shrink-0 text-slate-600 transition group-hover:translate-x-0.5 group-hover:text-indigo-400 rtl:scale-x-[-1]" aria-hidden="true" />
            </button>

            <!-- Profile tile -->
            <button
              class="group ui-panel ui-surface-lift ui-reveal flex items-center gap-3 p-3.5 text-start hover:border-slate-600/60"
              style="--ui-delay: 120ms"
              @click="activeTab = 'profile'"
            >
              <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-2xl border border-slate-700/50 bg-slate-800/50 transition group-hover:bg-slate-700/60">
                <AppIcon name="settings" class="h-4 w-4 text-slate-400 transition group-hover:text-slate-200" aria-hidden="true" />
              </div>
              <div class="min-w-0 flex-1">
                <p class="text-xs font-semibold leading-tight text-slate-200">{{ t('customerAccount.profileTitle') }}</p>
                <p class="mt-0.5 text-[10px] text-slate-500">{{ t('customerAccount.overviewProfileSubtitle') }}</p>
              </div>
              <AppIcon name="arrowRight" class="h-3.5 w-3.5 shrink-0 text-slate-600 transition group-hover:translate-x-0.5 group-hover:text-slate-300 rtl:scale-x-[-1]" aria-hidden="true" />
            </button>
          </div>

          <!-- Reviews tile (full-width) -->
          <button
            class="group ui-panel ui-surface-lift ui-reveal flex items-center gap-3 p-3.5 text-start hover:border-amber-500/30"
            style="--ui-delay: 160ms"
            @click="activeTab = 'reviews'"
          >
            <div class="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-2xl border border-amber-500/25 bg-amber-500/8 transition group-hover:bg-amber-500/15">
              <AppIcon name="chat" class="h-4 w-4 text-amber-400" aria-hidden="true" />
              <span v-if="pendingReviewsCount" class="absolute -end-1 -top-1 flex h-4 w-4 items-center justify-center rounded-full bg-amber-500 text-[9px] font-bold text-white" aria-hidden="true">{{ pendingReviewsCount }}</span>
            </div>
            <div class="min-w-0 flex-1">
              <p class="text-xs font-semibold leading-tight text-slate-200">{{ t('customerAccount.reviewsTabLabel') }}</p>
              <p class="mt-0.5 text-[10px]" :class="pendingReviewsCount ? 'text-amber-400' : 'text-slate-500'">
                <span v-if="loadingOrders">{{ t('customerAccount.loading') }}</span>
                <template v-else>
                  <span>{{ t('customerAccount.reviewsSubmittedCount', { count: submittedReviewsCount }) }}</span>
                  <span v-if="pendingReviewsCount" class="ms-1.5 font-semibold">{{ t('customerAccount.reviewsPending', { count: pendingReviewsCount }) }}</span>
                </template>
              </p>
            </div>
            <AppIcon name="arrowRight" class="h-3.5 w-3.5 shrink-0 text-slate-600 transition group-hover:translate-x-0.5 group-hover:text-amber-400 rtl:scale-x-[-1]" aria-hidden="true" />
          </button>

          <!-- Book a ride CTA (full-width) -->
          <RouterLink
            :to="{ name: 'ride' }"
            class="group ui-panel ui-surface-lift ui-reveal flex items-center gap-3 p-3.5 text-start hover:border-indigo-500/30"
            style="--ui-delay: 200ms"
          >
            <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-2xl border border-indigo-500/25 bg-indigo-500/8 transition group-hover:bg-indigo-500/15">
              <AppIcon name="truck" class="h-4 w-4 text-indigo-400" aria-hidden="true" />
            </div>
            <div class="min-w-0 flex-1">
              <p class="text-xs font-semibold leading-tight text-slate-200">{{ t('ridePage.title') }}</p>
              <p class="mt-0.5 text-[10px] text-slate-500">{{ t('ridePage.kicker') }}</p>
            </div>
            <AppIcon name="arrowRight" class="h-3.5 w-3.5 shrink-0 text-slate-600 transition group-hover:translate-x-0.5 group-hover:text-indigo-400 rtl:scale-x-[-1]" aria-hidden="true" />
          </RouterLink>

          <!-- Most recent ride -->
          <RouterLink
            v-if="lastRide"
            :to="{ name: 'ride' }"
            class="group ui-panel ui-reveal block p-4 space-y-3 hover:border-teal-500/30"
            style="--ui-delay: 260ms"
          >
            <div class="flex items-center justify-between gap-2">
              <p class="ui-kicker">{{ t('customerAccount.overviewLastRide') }}</p>
              <AppIcon name="arrowRight" class="h-3 w-3 shrink-0 text-slate-600 transition group-hover:translate-x-0.5 group-hover:text-teal-400 rtl:scale-x-[-1]" aria-hidden="true" />
            </div>
            <div class="flex items-start gap-2.5 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2.5 text-xs">
              <span
                class="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full"
                :class="{
                  'bg-emerald-400': lastRide.status === 'completed',
                  'bg-red-400': lastRide.status === 'cancelled',
                  'bg-slate-500': lastRide.status !== 'completed' && lastRide.status !== 'cancelled',
                }"
                aria-hidden="true"
              />
              <div class="min-w-0 flex-1 space-y-1">
                <p class="truncate font-semibold text-slate-200" :title="lastRide.dropoff_address">{{ lastRide.dropoff_address }}</p>
                <div class="flex flex-wrap items-center gap-2 text-slate-500">
                  <span v-if="lastRide.fare" class="tabular-nums text-slate-400">{{ formatPrice(lastRide.fare) }}</span>
                  <span v-if="lastRide.created_at">{{ formatDate(lastRide.created_at) }}</span>
                  <span class="rounded-full border border-slate-700/60 bg-slate-900/50 px-1.5 py-0.5 text-[10px] text-slate-400">{{ rideStatusLabel(lastRide.status) }}</span>
                </div>
              </div>
            </div>
          </RouterLink>

          <div v-else-if="lastRideChecked" class="ui-panel ui-reveal p-4 space-y-2" style="--ui-delay: 260ms">
            <p class="ui-kicker">{{ t('customerAccount.overviewLastRide') }}</p>
            <p class="text-xs text-slate-400">{{ t('customerAccount.overviewNoRides') }}</p>
            <RouterLink
              :to="{ name: 'ride' }"
              class="ui-press inline-flex items-center gap-1.5 rounded-full border border-teal-500/40 bg-teal-500/8 px-3 py-1.5 text-[11px] font-semibold text-teal-300 transition hover:border-teal-500/70 hover:bg-teal-500/15"
            >{{ t('customerAccount.overviewBookRide') }}<AppIcon name="arrowRight" class="h-3 w-3 rtl:scale-x-[-1]" aria-hidden="true" /></RouterLink>
          </div>

          <!-- Re-order rail (last 3 orders) -->
          <div v-if="apiOrders.length" class="ui-panel ui-reveal p-4 space-y-2.5" style="--ui-delay: 240ms">
            <div class="flex items-center justify-between gap-2">
              <p class="ui-kicker">{{ t('customerAccount.overviewRecentOrders') }}</p>
              <button class="ui-press inline-flex items-center gap-1 text-[11px] font-medium text-[var(--color-secondary)] transition hover:opacity-75" @click="activeTab = 'orders'">
                {{ t('customerAccount.overviewViewAll') }}
                <AppIcon name="arrowRight" class="h-3 w-3 rtl:scale-x-[-1]" aria-hidden="true" />
              </button>
            </div>
            <div
              v-for="ord in apiOrders.slice(0, 3)"
              :key="ord.order_number"
              class="flex items-center gap-2.5 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2.5 text-xs"
            >
              <span
                class="mt-0.5 h-1.5 w-1.5 shrink-0 rounded-full"
                :class="{
                  'animate-pulse bg-amber-400': ACTIVE_STATUSES.has(ord.status),
                  'bg-emerald-400': ord.status === 'completed',
                  'bg-red-400': ord.status === 'cancelled',
                  'bg-slate-500': !ACTIVE_STATUSES.has(ord.status) && ord.status !== 'completed' && ord.status !== 'cancelled',
                }"
              />
              <div class="min-w-0 flex-1 space-y-0.5">
                <div class="flex flex-wrap items-center gap-1.5">
                  <RouterLink
                    :to="{ name: 'order-status', params: { orderNumber: ord.order_number } }"
                    class="font-semibold text-[var(--color-secondary)] hover:opacity-80"
                  >{{ t('customerAccount.orderNumber', { number: ord.order_number }) }}</RouterLink>
                  <span class="rounded-full border border-slate-700/60 bg-slate-900/50 px-1.5 py-0.5 text-[10px] text-slate-400">{{ statusLabel(ord.status, ord.business_type) }}</span>
                </div>
                <div class="flex flex-wrap items-center gap-2 text-slate-500">
                  <span v-if="ord.total" class="tabular-nums text-slate-400">{{ formatCurrency(ord.total, ord.currency || 'MAD') }}</span>
                  <span v-if="ord.created_at">{{ formatDate(ord.created_at) }}</span>
                </div>
              </div>
              <button
                v-if="ord.items?.length"
                class="ui-press shrink-0 inline-flex items-center gap-1 rounded-lg border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/8 px-2.5 py-1.5 text-[11px] font-semibold text-[var(--color-secondary)] transition hover:bg-[var(--color-secondary)]/18"
                @click="reorder(ord)"
              >
                <AppIcon name="refresh" class="h-3 w-3" aria-hidden="true" />
                {{ t('customerAccount.reorder') }}
              </button>
            </div>
          </div>

          <!-- Referral programme card (only when the tenant has it enabled) -->
          <div
            v-if="referralEnabled && customerStore.customer?.referral_code"
            class="ui-panel ui-reveal p-4 space-y-3"
            style="--ui-delay: 280ms"
          >
            <div class="flex items-center justify-between gap-2">
              <p class="ui-kicker">{{ t('customerAccount.referralTitle') }}</p>
              <span v-if="customerStore.customer?.referral_reward_given" class="rounded-full border border-emerald-500/40 bg-emerald-500/8 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                {{ t('customerAccount.referralRewarded') }}
              </span>
            </div>
            <p class="text-xs text-slate-400">{{ t('customerAccount.referralHint', { points: referralRewardPoints }) }}</p>
            <div class="flex items-center gap-2 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2.5">
              <code class="flex-1 font-mono text-sm font-bold tracking-widest text-[var(--color-secondary)]">{{ customerStore.customer.referral_code }}</code>
              <button
                v-if="typeof navigator !== 'undefined' && 'share' in navigator"
                class="ui-press shrink-0 rounded-lg border border-slate-700/60 bg-slate-800/60 px-2.5 py-1.5 text-[11px] font-semibold text-slate-300 transition hover:border-slate-600 hover:text-white"
                :aria-label="t('customerAccount.referralShare')"
                @click="shareReferralLink"
              >
                {{ t('customerAccount.referralShare') }}
              </button>
              <button
                class="ui-press shrink-0 rounded-lg border border-slate-700/60 bg-slate-800/60 px-2.5 py-1.5 text-[11px] font-semibold text-slate-300 transition hover:border-slate-600 hover:text-white"
                :class="referralCopied ? 'border-emerald-500/50 bg-emerald-500/10 !text-emerald-300' : ''"
                @click="copyReferralLink"
              >
                {{ referralCopied ? t('customerAccount.referralCopied') : t('customerAccount.referralCopy') }}
              </button>
            </div>

            <!-- Manual referral-code entry (for already-registered customers who
                 didn't land via a ?ref= link, so the signup auto-apply never fired) -->
            <div v-if="!customerStore.customer?.referral_reward_given" class="space-y-1.5 border-t border-slate-800/70 pt-3">
              <p class="text-[11px] font-medium text-slate-400">{{ t('customerAccount.referralEnterTitle') }}</p>
              <div class="flex items-center gap-2">
                <input
                  v-model="linkReferralCode"
                  type="text"
                  maxlength="20"
                  class="ui-input flex-1 text-xs uppercase tracking-widest"
                  :placeholder="t('customerAccount.referralEnterPlaceholder')"
                  :aria-label="t('customerAccount.referralEnterTitle')"
                  :aria-invalid="linkReferralError ? 'true' : undefined"
                  :aria-describedby="linkReferralError ? 'customer-account-referral-error' : undefined"
                  :disabled="linkingReferral"
                  @keyup.enter="linkReferralCodeSubmit"
                />
                <button
                  type="button"
                  class="ui-press shrink-0 rounded-lg border border-slate-700/60 bg-slate-800/60 px-3 py-1.5 text-[11px] font-semibold text-slate-300 transition hover:border-slate-600 hover:text-white disabled:opacity-50"
                  :disabled="linkingReferral || !linkReferralCode.trim()"
                  @click="linkReferralCodeSubmit"
                >{{ linkingReferral ? t('common.loading') : t('customerAccount.referralEnterSubmit') }}</button>
              </div>
              <p v-if="linkReferralError" id="customer-account-referral-error" class="text-[11px] text-red-300" role="alert">{{ linkReferralError }}</p>
              <p v-if="linkReferralSuccess" class="text-[11px] text-emerald-300">{{ linkReferralSuccess }}</p>
            </div>
          </div>

          <!-- Profile completeness nudge -->
          <div
            v-if="!customerStore.customer?.phone && !customerStore.customer?.email"
            class="flex items-center gap-3 rounded-2xl border border-amber-500/25 bg-amber-500/6 px-3.5 py-3"
          >
            <div class="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-amber-500/30 bg-amber-500/10">
              <AppIcon name="info" class="h-4 w-4 text-amber-400" />
            </div>
            <div class="min-w-0 flex-1">
              <p class="text-xs font-semibold text-amber-200">{{ t('customerAccount.completeProfile') }}</p>
              <p class="mt-0.5 text-[11px] text-slate-400">{{ t('customerAccount.completeProfileHint') }}</p>
            </div>
            <button
              class="shrink-0 rounded-xl bg-amber-500/18 px-2.5 py-1.5 text-[11px] font-semibold text-amber-300 transition hover:bg-amber-500/28"
              @click="activeTab = 'profile'"
            >{{ t('customerAccount.completeProfileAdd') }}</button>
          </div>
        </template>


        <!-- ════════════ ORDERS TAB ════════════ -->
        <template v-else-if="activeTab === 'orders'">
          <CustomerAccountOrders
            :vertical-filter-options="VERTICAL_FILTER_OPTIONS"
            :selected-vertical="selectedVertical"
            :order-search="orderSearch"
            :marketplace-orders="marketplaceOrders"
            :filtered-marketplace-orders="filteredMarketplaceOrders"
            :loading-marketplace-orders="loadingMarketplaceOrders"
            :loading-more-marketplace-orders="loadingMoreMarketplaceOrders"
            :marketplace-orders-has-more="marketplaceOrdersHasMore"
            :marketplace-orders-error="marketplaceOrdersError"
            :is-authenticated="customerStore.isAuthenticated"
            :tenant-name="tenantName"
            :api-orders="apiOrders"
            :loading-orders="loadingOrders"
            :orders-error="ordersError"
            :orders-has-more="ordersHasMore"
            :loading-more-orders="loadingMoreOrders"
            :recent-orders="cart.recentOrders"
            :active-statuses="ACTIVE_STATUSES"
            :expanded-orders="expandedOrders"
            :cancelling-order-number="cancellingOrderNumber"
            :vertical-svc-labels="VERTICAL_SVC_LABELS"
            @update-order-search="orderSearch = $event"
            @select-vertical="selectVertical"
            @reorder-marketplace="reorderMarketplace"
            @cancel-marketplace-order="cancelMarketplaceOrder"
            @load-more-marketplace-orders="loadMoreMarketplaceOrders"
            @retry-marketplace="retryMarketplaceOrders"
            @retry="fetchOrders"
            @switch-tab="activeTab = $event"
            @cancel-order="cancelOrder"
            @toggle-order="toggleOrder"
            @view-receipt="receiptOrder = $event"
            @reorder="reorder"
            @load-more-orders="loadMoreOrders"
          />
        </template>


        <!-- ════════════ RESERVATIONS TAB ════════════ -->
        <template v-else-if="activeTab === 'reservations'">
          <CustomerAccountReservations
            :reservations="apiReservations"
            :loading="loadingReservations"
            :error="reservationsError"
            @retry="fetchReservations"
          />
        </template>


        <!-- ════════════ WALLET TAB ════════════ -->
        <template v-else-if="activeTab === 'wallet'">
          <!-- Wave K F-06: the return banner lives at Wallet-tab level, gated
          only on the return itself — NOT inside the PSP-gated panel below, so
          it is visible even when the flag is off or the phone is unverified. -->
          <p
            v-if="topUpQueryMsg"
            class="rounded-lg px-3 py-2 text-xs font-medium"
            :class="topUpFailed ? 'bg-red-500/10 text-red-400' : (route.query.topup === 'success' ? 'bg-emerald-500/10 text-emerald-400' : 'bg-amber-500/10 text-amber-400')"
            role="status"
          >{{ topUpQueryMsg }}</p>
          <button
            v-if="route.query.topup === 'success' && !topUpConfirmed"
            type="button"
            class="inline-flex items-center gap-1 rounded-lg border border-emerald-500/30 px-2.5 py-1 text-[11px] font-semibold text-emerald-400 transition hover:bg-emerald-500/10 disabled:opacity-50"
            :disabled="loadingWallet"
            @click="checkTopUpNow"
          >{{ t('customerAccount.topUpCheckNow') }}</button>

          <!-- Licence gate: honest unavailable state, no dead-end actions -->
          <div v-if="walletUnavailable" class="ui-panel flex items-start gap-3 border-sky-500/30 bg-sky-500/8 p-4" role="status">
            <div class="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-sky-500/30 bg-sky-500/10">
              <AppIcon name="wallet" class="h-4 w-4 text-sky-300" />
            </div>
            <div class="min-w-0 space-y-0.5">
              <p class="text-sm font-semibold text-sky-200">{{ t('customerAccount.walletUnavailableTitle') }}</p>
              <p class="text-xs text-sky-200/70">{{ t('customerAccount.walletUnavailableBody') }}</p>
            </div>
          </div>

          <!-- Verify-phone gate: no verified phone → no usable wallet -->
          <div v-if="!walletVerified" class="ui-panel flex items-start gap-3 border-amber-500/30 bg-amber-500/8 p-4" role="status">
            <div class="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-amber-500/30 bg-amber-500/10">
              <AppIcon name="wallet" class="h-4 w-4 text-amber-300" />
            </div>
            <div class="min-w-0 space-y-0.5">
              <p class="text-sm font-semibold text-amber-200">{{ t('customerAccount.walletVerifyTitle') }}</p>
              <p class="text-xs text-amber-200/70">{{ t('customerAccount.walletVerifySubtitle') }}</p>
            </div>
          </div>

          <!-- Balance hero card -->
          <div class="relative overflow-hidden rounded-3xl border border-[var(--color-secondary)]/20 bg-gradient-to-br from-[var(--color-secondary)]/10 via-slate-900/95 to-slate-950 p-5">
            <div class="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top_right,rgba(245,158,11,0.08),transparent_65%)]" />
            <div class="relative flex items-center justify-between gap-4">
              <div>
                <p class="text-[11px] font-semibold uppercase tracking-widest text-slate-400">{{ t('customerAccount.walletTitle') }}</p>
                <p class="mt-1.5 text-3xl font-black tabular-nums leading-none" :class="walletBalance > 0 ? 'text-[var(--color-secondary)]' : 'text-slate-500'">
                  {{ formatPrice(walletBalance) }}
                </p>
                <p class="mt-1 text-[11px] text-slate-500">{{ walletBalance > 0 ? t('customerAccount.walletBalance') : t('customerAccount.walletNoBalance') }}</p>
              </div>
              <div class="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl border border-[var(--color-secondary)]/20 bg-[var(--color-secondary)]/8">
                <AppIcon name="wallet" class="h-6 w-6 text-[var(--color-secondary)]/70" />
              </div>
            </div>
            <button
              v-if="walletVerified && !walletUnavailable"
              class="relative mt-4 inline-flex w-full items-center justify-center gap-2 rounded-xl border border-[var(--color-secondary)]/30 bg-[var(--color-secondary)]/8 py-2.5 text-sm font-semibold text-[var(--color-secondary)] transition-colors hover:bg-[var(--color-secondary)]/15"
              @click="togglePayCode"
            >
              <AppIcon name="qr" class="h-4 w-4" />
              {{ showPayCode ? t('customerAccount.payCodeHide') : t('customerAccount.payCodeShow') }}
            </button>
          </div>

          <!-- Wave K F-08: recent top-ups (intent-time attempt rows) — Wallet-tab
          level, NOT inside the PSP panel: history must show even when the flag
          is off or the phone is unverified. -->
          <div v-if="topUpAttempts.length" class="ui-panel space-y-2 p-4">
            <p class="text-sm font-semibold text-slate-200">{{ t('customerAccount.topUpRecentTitle') }}</p>
            <ul class="space-y-1.5">
              <li v-for="attempt in topUpAttempts" :key="attempt.session_id" class="flex items-center justify-between gap-3 text-xs">
                <span class="font-semibold text-slate-200">{{ formatPrice(attempt.amount) }}</span>
                <span class="text-slate-500">{{ formatDateTime(attempt.created_at) }}</span>
                <span class="font-semibold" :class="attempt.status === 'failed' ? 'text-red-400' : (attempt.status === 'credited' ? 'text-emerald-400' : 'text-amber-400')">{{ topUpAttemptStatusLabel(attempt.status) }}</span>
              </li>
            </ul>
          </div>

          <!-- PSP top-up (Stripe Checkout, visible only when platform flag is on) -->
          <div
            v-if="walletVerified && !walletUnavailable && customerStore.platform?.psp_topup_enabled"
            class="ui-panel space-y-3 p-4"
          >
            <p class="text-sm font-semibold text-slate-200">{{ t('customerAccount.topUpTitle') }}</p>
            <!-- Quick preset amounts -->
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="preset in [50, 100, 200, 500]"
                :key="preset"
                type="button"
                class="ui-press rounded-full border px-3 py-1 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
                :class="topUpAmount === preset
                  ? 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/20 text-[var(--color-secondary)]'
                  : 'border-slate-700/60 bg-slate-800/40 text-slate-400 hover:border-slate-600 hover:text-slate-200'"
                :disabled="topUpLoading"
                @click="topUpAmount = preset"
              >{{ preset }}</button>
            </div>
            <label class="flex flex-col gap-1 text-xs text-slate-400">
              <span>{{ t('customerAccount.topUpAmountLabel') }}</span>
              <input
                v-model.number="topUpAmount"
                type="number"
                min="10"
                max="2000"
                step="10"
                class="ui-input w-full"
                :placeholder="t('customerAccount.topUpAmountHint')"
                :disabled="topUpLoading"
              />
            </label>
            <p v-if="topUpError" class="text-xs text-red-400" role="alert">{{ topUpError }}</p>
            <button
              class="w-full rounded-xl border border-[var(--color-secondary)]/30 bg-[var(--color-secondary)]/8 py-2.5 text-sm font-semibold text-[var(--color-secondary)] transition-colors hover:bg-[var(--color-secondary)]/15 disabled:opacity-50"
              :disabled="topUpLoading || !topUpAmount || topUpCoolingDown"
              @click="initTopUp"
            >
              <span v-if="topUpLoading">{{ t('customerAccount.topUpLoading') }}</span>
              <span v-else>{{ t('customerAccount.topUpBtn') }}</span>
            </button>
          </div>

          <!-- Empty-wallet onboarding guide — shown only until first top-up -->
          <div
            v-if="walletVerified && !walletUnavailable && walletBalance <= 0 && !loadingWallet"
            class="ui-panel space-y-4 p-4"
          >
            <div class="flex items-center gap-2">
              <div class="flex h-7 w-7 shrink-0 items-center justify-center rounded-xl border border-[var(--color-secondary)]/20 bg-[var(--color-secondary)]/8">
                <svg viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4 text-[var(--color-secondary)]/70" aria-hidden="true">
                  <path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a.75.75 0 000 1.5h.253a.25.25 0 01.244.304l-.459 2.066A1.75 1.75 0 0010.747 15H11a.75.75 0 000-1.5h-.253a.25.25 0 01-.244-.304l.459-2.066A1.75 1.75 0 009.253 9H9z" clip-rule="evenodd" />
                </svg>
              </div>
              <p class="text-sm font-semibold text-slate-200">{{ t('customerAccount.walletHowTitle') }}</p>
            </div>
            <ol class="space-y-3">
              <li class="flex items-start gap-3">
                <span class="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-secondary)]/15 text-[10px] font-bold text-[var(--color-secondary)]" aria-hidden="true">1</span>
                <p class="text-xs leading-relaxed text-slate-400">{{ t('customerAccount.walletHowStep1') }}</p>
              </li>
              <li class="flex items-start gap-3">
                <span class="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-secondary)]/15 text-[10px] font-bold text-[var(--color-secondary)]" aria-hidden="true">2</span>
                <p class="text-xs leading-relaxed text-slate-400">{{ t('customerAccount.walletHowStep2') }}</p>
              </li>
              <li class="flex items-start gap-3">
                <span class="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-secondary)]/15 text-[10px] font-bold text-[var(--color-secondary)]" aria-hidden="true">3</span>
                <p class="text-xs leading-relaxed text-slate-400">{{ t('customerAccount.walletHowStep3') }}</p>
              </li>
            </ol>
            <button
              class="w-full rounded-xl border border-[var(--color-secondary)]/25 bg-[var(--color-secondary)]/8 py-2.5 text-xs font-semibold text-[var(--color-secondary)] transition-colors hover:bg-[var(--color-secondary)]/15"
              @click="togglePayCode"
            >{{ t('customerAccount.walletShowQr') }}</button>
          </div>

          <!-- Pay code (QR) — restaurant scans this to top up the wallet -->
          <div v-if="showPayCode" class="ui-panel flex flex-col items-center gap-3 p-5">
            <p class="text-sm font-semibold text-slate-200">{{ t('customerAccount.payCodeTitle') }}</p>
            <div class="rounded-2xl bg-white p-3">
              <img v-if="payCodeImg" :src="payCodeImg" :alt="t('customerAccount.payCodeTitle')" class="h-44 w-44" />
              <div v-else-if="payCodeError" class="flex h-44 w-44 flex-col items-center justify-center gap-2 px-3 text-center" role="alert">
                <p class="text-xs font-medium text-red-600">{{ t('customerAccount.payCodeError') }}</p>
                <button class="text-xs font-semibold text-[var(--color-secondary)] hover:underline" @click="refreshPayCode">{{ t('customerAccount.payCodeRefresh') }}</button>
              </div>
              <div v-else class="flex h-44 w-44 items-center justify-center" role="status" :aria-label="t('common.loading')">
                <div class="h-8 w-8 animate-spin rounded-full border-2 border-slate-300 border-t-slate-600" aria-hidden="true" />
              </div>
            </div>
            <p class="text-center text-[11px] text-slate-500">{{ t('customerAccount.payCodeHint') }}</p>
            <button class="text-xs text-[var(--color-secondary)] hover:underline" @click="refreshPayCode">{{ t('customerAccount.payCodeRefresh') }}</button>
            <div v-if="pushSupported && pushEnabled" class="w-full border-t border-slate-700/50 pt-3 text-center">
              <button
                v-if="!pushSubscribed"
                class="ui-press text-xs font-semibold text-[var(--color-secondary)] hover:underline disabled:opacity-50"
                :disabled="pushLoading"
                @click="pushSubscribe"
              >{{ t('customerAccount.notifyEnable') }}</button>
              <p v-else class="text-[11px] text-emerald-400">{{ t('customerAccount.notifyOn') }}</p>
            </div>
          </div>

          <!-- Voucher redemption -->
          <div v-if="walletVerified && !walletUnavailable" class="ui-panel p-4 space-y-3">
            <div class="flex items-center gap-2">
              <div class="flex h-7 w-7 shrink-0 items-center justify-center rounded-xl border border-[var(--color-secondary)]/20 bg-[var(--color-secondary)]/8">
                <AppIcon name="tag" class="h-3.5 w-3.5 text-[var(--color-secondary)]/70" />
              </div>
              <p class="text-sm font-semibold text-slate-200">{{ t('customerAccount.voucherTitle') }}</p>
            </div>
            <div class="flex gap-2">
              <input
                v-model="voucherCode"
                type="text"
                maxlength="32"
                autocomplete="off"
                class="ui-input flex-1 text-sm uppercase tracking-wider"
                :placeholder="t('customerAccount.voucherPlaceholder')"
                :aria-label="t('customerAccount.voucherTitle')"
                :aria-invalid="voucherError ? 'true' : undefined"
                :aria-describedby="voucherError ? 'customer-account-voucher-error' : undefined"
                :disabled="voucherLoading"
                @keyup.enter="redeemVoucher"
              />
              <button
                class="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-[var(--color-secondary)] px-4 py-2 text-sm font-semibold text-slate-950 disabled:opacity-50 transition-opacity"
                :disabled="!voucherCode.trim() || voucherLoading"
                :aria-busy="voucherLoading"
                @click="redeemVoucher"
              >
                <svg v-if="voucherLoading" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-4 w-4 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                {{ voucherLoading ? t('common.loading') : t('customerAccount.voucherRedeem') }}
              </button>
            </div>
            <div v-if="voucherError" id="customer-account-voucher-error" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
              <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
              <p class="flex-1 text-sm text-red-300">{{ voucherError }}</p>
            </div>
            <p v-if="voucherSuccess" role="status" class="text-xs text-emerald-300">{{ voucherSuccess }}</p>
          </div>

          <!-- Send credit (P2P gifting) — only when enabled AND the sender is verified -->
          <div v-if="p2pEnabled && walletVerified && !walletUnavailable" class="ui-panel p-4 space-y-3">
            <div class="flex items-center gap-2">
              <div class="flex h-7 w-7 shrink-0 items-center justify-center rounded-xl border border-[var(--color-secondary)]/20 bg-[var(--color-secondary)]/8">
                <AppIcon name="wallet" class="h-3.5 w-3.5 text-[var(--color-secondary)]/70" />
              </div>
              <p class="text-sm font-semibold text-slate-200">{{ t('customerAccount.sendTitle') }}</p>
            </div>
            <p class="text-[11px] text-slate-500">{{ t('customerAccount.sendSubtitle') }}</p>
            <input
              v-model="sendPhone"
              type="tel"
              autocomplete="off"
              class="ui-input w-full text-sm"
              :placeholder="t('customerAccount.sendPhonePlaceholder')"
              :aria-label="t('customerAccount.sendPhonePlaceholder')"
              :disabled="sending"
            />
            <div class="flex gap-2">
              <input
                v-model="sendAmount"
                type="number"
                step="0.01"
                min="0.01"
                class="ui-input flex-1 text-sm"
                :placeholder="t('customerAccount.sendAmountPlaceholder')"
                :aria-label="t('customerAccount.sendAmountPlaceholder')"
                :disabled="sending"
              />
              <button
                class="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-[var(--color-secondary)] px-4 py-2 text-sm font-semibold text-slate-950 transition-opacity disabled:opacity-50"
                :disabled="!sendPhone.trim() || !sendAmount || sending"
                :aria-busy="sending"
                @click="sendCredit"
              >
                <svg v-if="sending" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                {{ sending ? t('common.loading') : t('customerAccount.sendBtn') }}
              </button>
            </div>
            <input
              v-model="sendNote"
              type="text"
              maxlength="200"
              class="ui-input w-full text-sm"
              :placeholder="t('customerAccount.sendNotePlaceholder')"
              :aria-label="t('customerAccount.sendNotePlaceholder')"
              :disabled="sending"
            />
            <div v-if="sendError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
              <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
              <p class="flex-1 text-sm text-red-300">{{ sendError }}</p>
            </div>
            <p v-if="sendSuccess" role="status" class="text-xs text-emerald-300">{{ sendSuccess }}</p>
          </div>

          <!-- Transactions -->
          <div class="ui-panel overflow-hidden p-0">
            <div class="border-b border-slate-800/70 px-4 py-3">
              <p class="ui-kicker">{{ t('customerAccount.walletTransactions') }}</p>
            </div>
            <!-- Per-vertical filter chips (server-side ?vertical= filter) -->
            <div
              v-if="WALLET_FILTER_OPTIONS.length > 1"
              class="flex gap-2 overflow-x-auto border-b border-slate-800/70 px-4 py-2.5 scrollbar-none"
            >
              <button
                v-for="opt in WALLET_FILTER_OPTIONS"
                :key="opt.id"
                type="button"
                class="shrink-0 rounded-full border px-3 py-1 text-xs font-medium transition-colors"
                :class="walletVertical === opt.id
                  ? 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/15 text-[var(--color-secondary)]'
                  : 'border-slate-700 text-slate-400 hover:border-slate-500 hover:text-slate-200'"
                :aria-pressed="walletVertical === opt.id"
                @click="selectWalletVertical(opt.id)"
              >{{ opt.label }}</button>
            </div>
            <div class="p-4 space-y-2">
              <div v-if="loadingWallet" class="space-y-2">
                <div v-for="i in 3" :key="i" class="h-10 animate-pulse rounded-xl bg-slate-800/50" />
              </div>
              <div
                v-else-if="walletError"
                class="flex items-center justify-between gap-2 rounded-xl border border-red-500/25 bg-red-500/8 px-4 py-3 text-xs text-red-300"
                role="alert"
              >
                <span>{{ t('customerAccount.walletLoadFailed') }}</span>
                <button
                  type="button"
                  class="shrink-0 rounded-lg border border-red-500/35 px-2.5 py-1 text-[11px] font-semibold text-red-300 transition hover:bg-red-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400/50"
                  @click="fetchWallet"
                >{{ t('common.retry') }}</button>
              </div>
              <div v-else-if="!walletTransactions.length" class="ui-empty-state text-center p-5 space-y-2">
                <AppIcon name="tag" class="mx-auto h-7 w-7 text-slate-600" aria-hidden="true" />
                <p class="text-sm font-semibold text-slate-300">{{ walletVertical ? t('customerAccount.walletNoTransactionsFiltered') : t('customerAccount.walletNoTransactions') }}</p>
              </div>
              <ul v-else class="space-y-1.5">
                <template v-for="(group, gi) in walletTransactionGroups" :key="group.key">
                  <!-- Date group header -->
                  <li
                    :class="gi > 0 ? 'pt-2' : ''"
                    class="px-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500"
                  >{{ group.label }}</li>
                  <li
                    v-for="tx in group.items"
                    :key="tx.id"
                    role="button"
                    tabindex="0"
                    :aria-label="t('customerAccount.walletViewReceipt')"
                    class="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2.5 text-xs transition-colors hover:border-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
                    @click="openWalletReceipt(tx)"
                    @keyup.enter="openWalletReceipt(tx)"
                    @keyup.space.prevent="openWalletReceipt(tx)"
                  >
                    <div class="flex items-center gap-2.5">
                      <div
                        class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full"
                        :class="tx.type === 'loyalty' ? 'bg-indigo-500/12' : tx.type === 'bonus' ? 'bg-violet-500/12' : isOutflow(tx) ? 'bg-red-500/12' : 'bg-emerald-500/12'"
                      >
                        <!-- Loyalty / bonus: star icon -->
                        <svg v-if="tx.type === 'loyalty' || tx.type === 'bonus'" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" class="h-3.5 w-3.5" :class="tx.type === 'loyalty' ? 'text-indigo-400' : 'text-violet-400'"><path d="M8 1.25 9.618 4.528l3.617.526-2.617 2.551.618 3.602L8 9.47l-3.236 1.737.618-3.602-2.617-2.551 3.617-.526z"/></svg>
                        <!-- Outflow: arrow up -->
                        <svg v-else-if="isOutflow(tx)" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" class="h-3.5 w-3.5 text-red-400"><path d="M8 13V3M5 6l3-3 3 3"/></svg>
                        <!-- Inflow: arrow down -->
                        <svg v-else viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" class="h-3.5 w-3.5 text-emerald-400"><path d="M8 3v10M5 10l3 3 3-3"/></svg>
                      </div>
                      <div class="min-w-0 space-y-0.5">
                        <p class="font-medium text-slate-200">{{ txLabel(tx) }}</p>
                        <p class="text-[11px] text-slate-500">
                          <span v-if="tx.vertical" class="me-1 text-slate-400">{{ VERTICAL_SVC_LABELS[tx.vertical] || tx.vertical }} ·</span><span v-if="tx.note" class="me-1 text-slate-400">{{ tx.note }} ·</span>{{ formatDate(tx.created_at) }}
                        </p>
                      </div>
                    </div>
                    <span
                      class="shrink-0 font-semibold tabular-nums"
                      :class="isOutflow(tx) ? 'text-red-300' : 'text-emerald-300'"
                    >{{ formatPrice(tx.amount) }}</span>
                  </li>
                </template>
              </ul>

              <!-- Load more button -->
              <div v-if="walletHasMore || loadingMoreWallet" class="pt-1 text-center">
                <button
                  type="button"
                  class="inline-flex items-center gap-1.5 rounded-xl border border-slate-700/60 bg-slate-900/40 px-4 py-2 text-xs font-medium text-slate-400 transition hover:border-slate-600 hover:text-slate-200 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-slate-500"
                  :disabled="loadingMoreWallet"
                  @click="loadMoreWallet"
                >
                  <svg v-if="loadingMoreWallet" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                  <AppIcon v-else name="chevronDown" class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  {{ loadingMoreWallet ? t('common.loading') : t('customerAccount.loadMoreTransactions') }}
                </button>
              </div>
            </div>
          </div>

          <!-- Transaction receipt / detail sheet -->
          <Teleport to="body">
            <div
              v-if="walletReceipt"
              ref="walletReceiptDialogRef"
              class="fixed inset-0 z-[60] flex items-end justify-center bg-black/60 p-0 sm:items-center sm:p-4"
              role="dialog"
              aria-modal="true"
              :aria-label="t('customerAccount.walletReceiptTitle')"
              @click.self="walletReceipt = null"
            >
              <div class="ui-panel w-full max-w-sm space-y-4 rounded-b-none rounded-t-2xl p-5 sm:rounded-2xl">
                <div class="flex items-center justify-between gap-2">
                  <p class="text-sm font-semibold text-slate-200">{{ t('customerAccount.walletReceiptTitle') }}</p>
                  <button
                    type="button"
                    class="rounded-lg p-1 text-slate-400 transition-colors hover:text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
                    :aria-label="t('common.close')"
                    @click="walletReceipt = null"
                  >
                    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true" class="h-4 w-4"><path d="M4 4l8 8M12 4l-8 8"/></svg>
                  </button>
                </div>
                <div class="flex flex-col items-center gap-1 py-1">
                  <span
                    class="text-2xl font-black tabular-nums"
                    :class="isOutflow(walletReceipt) ? 'text-red-300' : 'text-emerald-300'"
                  >{{ isOutflow(walletReceipt) ? '−' : '+' }}{{ formatPrice(walletReceipt.amount) }}</span>
                  <span class="text-xs font-medium text-slate-400">{{ txLabel(walletReceipt) }}</span>
                </div>
                <dl class="space-y-2 border-t border-slate-800/70 pt-3 text-xs">
                  <div class="flex items-center justify-between gap-3">
                    <dt class="text-slate-500">{{ t('customerAccount.walletReceiptType') }}</dt>
                    <dd class="font-medium text-slate-300">{{ t(TX_LABEL_MAP[walletReceipt.type] || 'customerAccount.walletTxFallback') }}</dd>
                  </div>
                  <div v-if="walletReceipt.vertical" class="flex items-center justify-between gap-3">
                    <dt class="text-slate-500">{{ t('customerAccount.walletReceiptService') }}</dt>
                    <dd class="font-medium text-slate-300">{{ VERTICAL_SVC_LABELS[walletReceipt.vertical] || walletReceipt.vertical }}</dd>
                  </div>
                  <div v-if="walletReceipt.reference" class="flex items-center justify-between gap-3">
                    <dt class="text-slate-500">{{ t('customerAccount.walletReceiptReference') }}</dt>
                    <dd class="font-mono text-slate-300">{{ walletReceipt.reference }}</dd>
                  </div>
                  <div v-if="walletReceipt.note" class="flex items-start justify-between gap-3">
                    <dt class="shrink-0 text-slate-500">{{ t('customerAccount.walletReceiptNote') }}</dt>
                    <dd class="text-end text-slate-300">{{ walletReceipt.note }}</dd>
                  </div>
                  <div class="flex items-center justify-between gap-3">
                    <dt class="text-slate-500">{{ t('customerAccount.walletReceiptDate') }}</dt>
                    <dd class="text-slate-300">{{ formatDateTime(walletReceipt.created_at) }}</dd>
                  </div>
                </dl>
                <button
                  type="button"
                  class="w-full rounded-xl border border-slate-700 py-2.5 text-sm font-semibold text-slate-300 transition-colors hover:border-slate-500 hover:text-slate-100"
                  @click="walletReceipt = null"
                >{{ t('common.close') }}</button>
              </div>
            </div>
          </Teleport>

          <!-- Spend by vertical breakdown -->
          <div
            v-if="!loadingWallet && Object.keys(walletSpendByVertical).filter(v => parseFloat(walletSpendByVertical[v]) > 0).length"
            class="ui-panel overflow-hidden p-0"
          >
            <div class="border-b border-slate-800/70 px-4 py-3">
              <p class="ui-kicker">{{ t('customerAccount.spendByService') }}</p>
            </div>
            <ul class="divide-y divide-slate-800/60">
              <li
                v-for="(amount, vertical) in walletSpendByVertical"
                v-show="parseFloat(amount) > 0"
                :key="vertical"
                class="flex items-center justify-between gap-3 px-4 py-2.5 text-sm"
              >
                <span class="text-slate-300">{{ VERTICAL_SVC_LABELS[vertical] || vertical }}</span>
                <span class="tabular-nums font-semibold text-slate-200">{{ formatPrice(parseFloat(amount)) }}</span>
              </li>
            </ul>
          </div>

          <!-- Loyalty / Rewards -->
          <div v-if="loyaltyPoints > 0 || loyaltyConfig" class="ui-panel overflow-hidden p-0">
            <div class="flex items-center justify-between gap-2 border-b border-slate-800/70 px-4 py-3">
              <p class="ui-kicker">{{ t('customerAccount.loyaltyTitle') }}</p>
              <div class="flex items-center gap-1.5">
                <AppIcon name="star" class="h-3.5 w-3.5 text-indigo-400" />
                <p class="text-lg font-bold tabular-nums text-indigo-300">{{ loyaltyPoints }}</p>
                <span class="text-xs text-slate-500">{{ t('customerAccount.loyaltyPts') }}</span>
                <span
                  v-if="loyaltyEquivCredit"
                  class="ms-0.5 rounded-full border border-indigo-500/20 bg-indigo-500/10 px-2 py-0.5 text-[10px] font-medium tabular-nums text-indigo-400"
                  :title="t('customerAccount.loyaltyEquivHint')"
                >≈ {{ loyaltyEquivCredit }}</span>
                <span
                  v-if="tierName"
                  class="ms-0.5 rounded-full px-2 py-0.5 text-[10px] font-semibold"
                  :class="{
                    'border border-amber-700/40 bg-amber-900/20 text-amber-600': tierName === t('customerAccount.tierBronze'),
                    'border border-slate-400/30 bg-slate-500/10 text-slate-300': tierName === t('customerAccount.tierSilver'),
                    'border border-yellow-500/40 bg-yellow-500/10 text-yellow-300': tierName === t('customerAccount.tierGold'),
                  }"
                >{{ tierName }}</span>
              </div>
            </div>
            <div class="p-4 space-y-3">
              <template v-if="loyaltyConfig?.enabled">
                <!-- Tier progress bar (shown when tiers enabled and not yet at max) -->
                <div v-if="tierProgress" class="space-y-1">
                  <div class="flex items-center justify-between text-[11px]">
                    <span class="text-slate-400">{{ t('customerAccount.tierProgressLabel') }}</span>
                    <span class="tabular-nums text-slate-500">{{ t('customerAccount.tierProgressPts', { current: tierProgress.current, next: tierProgress.next, tier: tierProgress.tier }) }}</span>
                  </div>
                  <div class="h-1.5 overflow-hidden rounded-full bg-slate-800/80">
                    <div
                      class="h-full rounded-full bg-gradient-to-r from-amber-500 to-yellow-400 transition-all duration-700"
                      :style="{ width: Math.min((tierProgress.current / tierProgress.next) * 100, 100) + '%' }"
                    />
                  </div>
                </div>
                <div v-if="loyaltyConfig.redeem_threshold > 0" class="space-y-1.5">
                  <div class="flex items-center justify-between text-[11px]">
                    <span class="text-slate-400">{{ t('customerAccount.loyaltyEarnRate', { pts: loyaltyConfig.points_per_unit }) }}</span>
                    <span class="tabular-nums text-slate-500">{{ Math.min(loyaltyPoints, loyaltyConfig.redeem_threshold) }} / {{ loyaltyConfig.redeem_threshold }}</span>
                  </div>
                  <div class="h-1.5 overflow-hidden rounded-full bg-slate-800/80">
                    <div
                      class="h-full rounded-full bg-gradient-to-r from-indigo-500 to-violet-400 transition-all duration-700"
                      :style="{ width: Math.min((loyaltyPoints / loyaltyConfig.redeem_threshold) * 100, 100) + '%' }"
                    />
                  </div>
                </div>

                <p v-if="loyaltyPoints >= loyaltyConfig.redeem_threshold" class="text-xs text-emerald-300">
                  {{ t('customerAccount.loyaltyCanRedeem', { threshold: loyaltyConfig.redeem_threshold, credit: redeemableCredit }) }}
                </p>
                <p v-else class="text-xs text-slate-500">
                  {{ t('customerAccount.loyaltyNeedMore', { need: loyaltyConfig.redeem_threshold - loyaltyPoints, credit: loyaltyUnlockCredit ?? '?' }) }}
                  <RouterLink :to="{ name: 'marketplace' }" class="ms-1 font-semibold text-[var(--color-secondary)]/80 underline hover:no-underline">{{ t('customerAccount.loyaltyShopNow') }}</RouterLink>
                </p>

                <div v-if="loyaltyPoints >= loyaltyConfig.redeem_threshold && walletVerified && !walletUnavailable" class="flex flex-wrap items-center gap-3 pt-1">
                  <div class="flex items-center gap-2">
                    <label class="text-xs text-slate-400">{{ t('customerAccount.loyaltyRedeemLabel') }}</label>
                    <input
                      v-model.number="redeemAmount"
                      type="number"
                      :min="loyaltyConfig.redeem_threshold"
                      :max="loyaltyPoints"
                      :step="loyaltyConfig.redeem_threshold"
                      :aria-label="t('customerAccount.loyaltyRedeemLabel')"
                      :aria-invalid="redeemError ? 'true' : undefined"
                      :aria-describedby="redeemError ? 'customer-account-redeem-error' : undefined"
                      :disabled="redeeming"
                      class="ui-input w-24 text-sm"
                    />
                  </div>
                  <button
                    class="ui-btn-primary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
                    :disabled="redeeming || redeemAmount < loyaltyConfig.redeem_threshold"
                    :aria-busy="redeeming"
                    @click="redeemPoints"
                  >
                    <svg v-if="redeeming" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                    {{ redeeming ? t('customerAccount.loyaltyRedeeming') : t('customerAccount.loyaltyRedeem') }}
                  </button>
                </div>
                <div v-if="redeemError" id="customer-account-redeem-error" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
                  <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
                  <p class="flex-1 text-sm text-red-300">{{ redeemError }}</p>
                </div>
                <p v-if="redeemSuccess" role="status" class="text-xs text-emerald-300">{{ redeemSuccess }}</p>
              </template>
              <p v-else class="text-xs text-slate-500">{{ t('customerAccount.loyaltyNotActive') }}</p>
            </div>
          </div>

          <!-- Loyalty history -->
          <div v-if="loyaltyHistory && loyaltyHistory.events && loyaltyHistory.events.length" class="ui-panel overflow-hidden p-0">
            <div class="border-b border-slate-800/70 px-4 py-3">
              <p class="ui-kicker">{{ t('customerAccount.loyaltyHistoryTitle') }}</p>
            </div>
            <ul class="divide-y divide-slate-800/50">
              <li
                v-for="(ev, idx) in loyaltyHistory.events"
                :key="idx"
                class="flex items-center justify-between gap-3 px-4 py-2.5 text-sm"
              >
                <div class="min-w-0">
                  <p class="truncate text-sm text-slate-300">
                    <span v-if="ev.type === 'earn'">{{ t('customerAccount.loyaltyHistoryEarn', { ref: ev.ref }) }}</span>
                    <span v-else>{{ t('customerAccount.loyaltyHistoryRedeem', { credit: ev.credit }) }}</span>
                  </p>
                  <p class="text-[11px] text-slate-500 tabular-nums">{{ formatDate(ev.date) }}</p>
                </div>
                <span
                  class="shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold tabular-nums"
                  :class="ev.type === 'earn' ? 'bg-indigo-500/12 text-indigo-300 border border-indigo-500/20' : 'bg-amber-500/12 text-amber-300 border border-amber-500/20'"
                >
                  {{ ev.type === 'earn' ? '+' : '-' }}{{ ev.points }} {{ t('customerAccount.loyaltyPts') }}
                </span>
              </li>
            </ul>
          </div>
        </template>


        <!-- ════════════ REVIEWS TAB ════════════ -->
        <template v-else-if="activeTab === 'reviews'">
          <CustomerAccountReviews
            :loading="loadingOrders"
            :completed-orders="completedOrders"
            :pending-reviews="pendingReviews"
            :submitted-reviews="submittedReviews"
            :submitted-count="submittedReviewsCount"
            :pending-count="pendingReviewsCount"
            :reviews-avg-score="reviewsAvgScore"
            :review-hover="reviewHover"
            :review-drafts="reviewDrafts"
            :submitting-review="submittingReview"
            :review-score-labels="reviewScoreLabels"
            @hover="setHover"
            @draft-score="setDraftScore"
            @draft-comment="setDraftComment"
            @submit="submitReview"
          />
        </template>


        <!-- ════════════ PROFILE TAB ════════════ -->
        <template v-else-if="activeTab === 'profile'">
          <CustomerAccountProfile
            :customer="customerStore.customer"
            :editable-name="editableName"
            :saving-name="savingName"
            :show-email-input="showEmailInput"
            :editable-email="editableEmail"
            :saving-email="savingEmail"
            :email-error="emailError"
            :editable-birthday="editableBirthday"
            :saving-birthday="savingBirthday"
            :saved-addresses="savedAddresses"
            :loading-addresses="loadingAddresses"
            :adding-address="addingAddress"
            :addr-form="addrForm"
            :addr-error="addrError"
            :saving-address="savingAddress"
            :editing-address-id="editingAddressId"
            :edit-form="editForm"
            :edit-error="editError"
            :saving-edit="savingEdit"
            :deleting-address-id="deletingAddressId"
            :addr-delete-error="addrDeleteError"
            :locale-configured="localeConfigured"
            :selected-locale="selectedLocale"
            :saving-locale="savingLocale"
            :locale-label-current="localeLabelCurrent"
            :currency-options="currencyStore.available"
            :selected-currency="currencyStore.selected"
            :saving-prefs="savingPrefs"
            :push-supported="pushSupported"
            :push-enabled="pushEnabled"
            :push-subscribed="pushSubscribed"
            :push-loading="pushLoading"
            :service-profiles-open="serviceProfilesOpen"
            :service-profiles="serviceProfiles"
            :loading-service-profiles="loadingServiceProfiles"
            :service-profiles-error="serviceProfilesError"
            :saving-service-profile="savingServiceProfile"
            :enabled-verticals="customerStore.enabledVerticals"
            :vertical-svc-labels="VERTICAL_SVC_LABELS"
            :exporting-data="exportingData"
            :requesting-erasure="requestingErasure"
            :erasure-confirm-visible="erasureConfirmVisible"
            :erasure-blocked-msg="erasureBlockedMsg"
            @update-editable-name="editableName = $event"
            @save-name="saveName"
            @update-editable-email="editableEmail = $event"
            @open-email-input="openEmailInput"
            @save-email="saveEmail"
            @cancel-email-input="cancelEmailInput"
            @update-editable-birthday="editableBirthday = $event"
            @save-birthday="saveBirthday"
            @add-phone="showAddPhone = true"
            @start-adding-address="addingAddress = true"
            @cancel-adding-address="addingAddress = false; addrForm.label = ''; addrForm.address = ''; addrError = ''"
            @add-address="addAddress"
            @addr-label-input="addrForm.label = $event"
            @addr-address-input="addrForm.address = $event"
            @toggle-edit-address="(addr) => (editingAddressId === addr.id ? (editingAddressId = null) : startEdit(addr))"
            @save-edit-address="saveEdit"
            @cancel-edit-address="editingAddressId = null"
            @edit-label-input="editForm.label = $event"
            @edit-address-input="editForm.address = $event"
            @start-delete-address="(id) => { deletingAddressId = id; editingAddressId = null; addrDeleteError = ''; }"
            @cancel-delete-address="deletingAddressId = null; addrDeleteError = ''"
            @delete-address="deleteAddress"
            @set-locale="setLocale"
            @edit-locale="localeConfigured = false"
            @set-currency="currencyStore.setCode"
            @save-pref="savePref"
            @push-subscribe="pushSubscribe"
            @toggle-service-profiles="serviceProfilesOpen = !serviceProfilesOpen; !serviceProfiles || Object.keys(serviceProfiles).length === 0 ? fetchServiceProfiles() : null"
            @save-service-pref="saveServicePref"
            @download-my-data="downloadMyData"
            @start-erasure="erasureConfirmVisible = true"
            @request-erasure="requestErasure"
            @cancel-erasure="erasureConfirmVisible = false; erasureBlockedMsg = ''"
          />
        </template>

      </div>
    </template>

    <CustomerAuthModal v-if="showAuthModal" :initial-tab="route.query.auth === 'phone' ? 'phone' : undefined" @close="showAuthModal = false" @authenticated="onAuthenticated" />
    <CustomerAuthModal v-if="showAddPhone" :initial-tab="'phone'" @close="showAddPhone = false" @authenticated="onPhoneAdded" />

    <!-- Receipt modal -->
    <Teleport to="body">
      <Transition name="ui-fade">
        <div
          v-if="receiptOrder"
          ref="receiptDialogRef"
          class="fixed inset-0 z-[200] flex items-end justify-center bg-slate-950/80 backdrop-blur-sm sm:items-center print:bg-white print:backdrop-blur-none"
          role="dialog"
          aria-modal="true"
          :aria-label="t('customerAccount.viewReceipt')"
          @click.self="receiptOrder = null"
        >
          <div class="receipt-modal w-full max-w-sm rounded-t-2xl border border-slate-700/60 bg-slate-900 p-5 shadow-2xl sm:rounded-2xl print:border-none print:shadow-none print:bg-white print:text-slate-900">
            <div class="mb-4 flex items-start justify-between gap-3 print:hidden">
              <p class="text-sm font-semibold text-slate-100">{{ t('customerAccount.viewReceipt') }}</p>
              <button class="text-slate-500 hover:text-slate-300" :aria-label="t('common.close')" @click="receiptOrder = null">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" class="h-4 w-4" aria-hidden="true"><path d="M3 3l10 10M13 3 3 13"/></svg>
              </button>
            </div>
            <div class="space-y-3 text-[12px]">
              <div class="text-center print:block">
                <p class="font-bold text-slate-100 print:text-slate-900">{{ tenantName }}</p>
                <p class="text-[10px] text-slate-500 print:text-slate-600">{{ t('customerAccount.orderNumber', { number: receiptOrder.order_number }) }}</p>
                <p class="text-[10px] text-slate-500 print:text-slate-600">{{ formatDate(receiptOrder.created_at) }}</p>
              </div>
              <div class="border-t border-dashed border-slate-700/60 pt-3 print:border-slate-300">
                <ul class="space-y-1">
                  <li v-for="(item, idx) in receiptOrder.items" :key="idx" class="flex items-start gap-1.5">
                    <span class="shrink-0 text-slate-500 tabular-nums">{{ item.qty }}×</span>
                    <span class="min-w-0 flex-1 text-slate-200 print:text-slate-800">{{ item.dish_name }}</span>
                    <span class="shrink-0 tabular-nums text-slate-300 print:text-slate-800">{{ formatCurrency(item.subtotal, receiptOrder.currency || 'MAD') }}</span>
                  </li>
                </ul>
              </div>
              <div class="border-t border-dashed border-slate-700/60 pt-2 space-y-1 print:border-slate-300">
                <div v-if="receiptOrder.promotion_discount > 0" class="flex items-center justify-between gap-2 text-emerald-400">
                  <span>{{ t('customerAccount.receiptPromoDiscount') }}</span>
                  <span class="tabular-nums">-{{ formatCurrency(receiptOrder.promotion_discount, receiptOrder.currency || 'MAD') }}</span>
                </div>
                <div v-if="receiptOrder.loyalty_discount > 0" class="flex items-center justify-between gap-2 text-emerald-400">
                  <span>{{ t('customerAccount.receiptLoyaltyDiscount') }}</span>
                  <span class="tabular-nums">-{{ formatCurrency(receiptOrder.loyalty_discount, receiptOrder.currency || 'MAD') }}</span>
                </div>
                <div v-if="receiptOrder.delivery_fee > 0" class="flex items-center justify-between gap-2 text-slate-400">
                  <span>{{ t('customerAccount.receiptDeliveryFee') }}</span>
                  <span class="tabular-nums">{{ formatCurrency(receiptOrder.delivery_fee, receiptOrder.currency || 'MAD') }}</span>
                </div>
                <div v-if="receiptOrder.tip_amount > 0" class="flex items-center justify-between gap-2 text-slate-400">
                  <span>{{ t('customerAccount.receiptTip') }}</span>
                  <span class="tabular-nums">{{ formatCurrency(receiptOrder.tip_amount, receiptOrder.currency || 'MAD') }}</span>
                </div>
                <div v-if="receiptOrder.wallet_amount_paid > 0" class="flex items-center justify-between gap-2 text-indigo-300">
                  <span>{{ t('customerAccount.receiptWallet') }}</span>
                  <span class="tabular-nums">-{{ formatCurrency(receiptOrder.wallet_amount_paid, receiptOrder.currency || 'MAD') }}</span>
                </div>
                <div class="flex items-center justify-between gap-2 border-t border-slate-700/60 pt-1.5 font-bold text-slate-100 print:border-slate-300 print:text-slate-900">
                  <span>{{ t('customerAccount.receiptTotal') }}</span>
                  <span class="tabular-nums">{{ formatCurrency(receiptOrder.total, receiptOrder.currency || 'MAD') }}</span>
                </div>
              </div>
            </div>
            <button
              class="mt-4 w-full rounded-xl border border-slate-700/60 bg-slate-800/60 py-2.5 text-xs font-medium text-slate-300 transition hover:bg-slate-800 print:hidden"
              @click="printReceipt()"
            >{{ t('customerAccount.printReceipt') }}</button>
          </div>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import { RouterLink, useRouter, useRoute } from 'vue-router';
import AppIcon from '../components/AppIcon.vue';
import CustomerAccountOrders from '../components/CustomerAccountOrders.vue';
import CustomerAccountProfile from '../components/CustomerAccountProfile.vue';
import CustomerAccountReservations from '../components/CustomerAccountReservations.vue';
import CustomerAccountReviews from '../components/CustomerAccountReviews.vue';
import CustomerAuthModal from '../components/CustomerAuthModal.vue';
import { useI18n } from '../composables/useI18n';
import { useCartStore } from '../stores/cart';
import { useCustomerStore } from '../stores/customer';
import { useCurrencyStore } from '../stores/currency';
import { useTenantStore } from '../stores/tenant';
import { useToastStore } from '../stores/toast';
import api, { extractApiErrorMessage } from '../lib/api';
import { safeExternalUrl } from '../lib/escape';
import { boundIdempotencyKey } from '../lib/idempotency';
import { useCustomerPush } from '../composables/useCustomerPush';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useFocusTrap } from '../composables/useFocusTrap';
import { useReorder } from '../composables/useReorder';
import { FOOD, SHOPS, PHARMACY, RIDES, COURIER } from '../lib/verticals';
import { groupWalletTransactionsByDate } from '../lib/walletHistory';
import { CUSTOMER_ACTIVE_STATUSES, customerStatusKey, formatScheduledDue } from '../lib/orderStatusMeta';

const { t, formatPrice, formatCurrency, currentLocale } = useI18n();
const customerStore = useCustomerStore();
const currencyStore = useCurrencyStore();
const tenantStore = useTenantStore();
const cart = useCartStore();
const toast = useToastStore();
const { confirm } = useConfirmModal();
const { reorderFromOrder } = useReorder();
const router = useRouter();
const route = useRoute();

// Wave I (WALLET-2 follow-up): set when the status poll confirms the credit
// from the wallet ledger — the banner then shows the confirmed copy.
const topUpConfirmed = ref(false);
const topUpConfirmedAmount = ref('');
// Wave K: poll outcome state — failed payment (F-09), fast polls exhausted
// and still waiting (F-04), pending-but-unpaid (F-05).
const topUpFailed = ref(false);
const topUpStillConfirming = ref(false);
const topUpAwaitingPayment = ref(false);

// Show a one-time banner when Stripe redirects back with ?topup=success|cancelled.
// Wave K: the copy tracks the poll state — failed (F-09), exhausted/slow
// (F-04), awaiting-payment (F-05, paid-but-uncredited vs unpaid), confirmed.
const topUpQueryMsg = computed(() => {
  const q = route.query.topup;
  if (q === 'success') {
    if (topUpConfirmed.value) return t('customerAccount.topUpConfirmedMsg', { amount: topUpConfirmedAmount.value });
    if (topUpFailed.value) return t('customerAccount.topUpFailedMsg');
    if (topUpStillConfirming.value) return t('customerAccount.topUpStillConfirmingMsg');
    if (topUpAwaitingPayment.value) return t('customerAccount.topUpAwaitingPaymentMsg');
    return t('customerAccount.topUpSuccessMsg');
  }
  if (q === 'cancelled') return t('customerAccount.topUpCancelledMsg');
  return '';
});

// ── Tab navigation ────────────────────────────────────────────────────────────
const VALID_TABS = ['overview', 'orders', 'reservations', 'wallet', 'reviews', 'profile'];
// 'loyalty' and 'referral' are legacy deep-link ids from before that content was
// merged into 'wallet' (loyalty) and 'overview' (referral card) — redirect them
// rather than 404-ing a bookmarked/shared link into a blank pane.
const LEGACY_TAB_REDIRECTS = { loyalty: 'wallet', referral: 'overview' };
const _requestedTab = LEGACY_TAB_REDIRECTS[route.query.tab] || route.query.tab;
// WALLET-1: Stripe returns to /account?topup=success|cancelled with no tab= —
// land on the Wallet tab so the return banner (which only renders inside the
// wallet panel) is actually seen. An explicit ?tab= still wins.
const _topupTab = (route.query.topup === 'success' || route.query.topup === 'cancelled') ? 'wallet' : null;
const activeTab = ref(VALID_TABS.includes(_requestedTab) ? _requestedTab : (_topupTab || 'overview'));
const TABS = computed(() => [
  { id: 'overview',      icon: 'home',     label: t('customerAccount.tabOverview')      },
  { id: 'orders',        icon: 'calendar', label: t('customerAccount.tabOrders')        },
  { id: 'reservations',  icon: 'booking',  label: t('customerAccount.tabReservations')  },
  { id: 'reviews',       icon: 'chat',     label: t('customerAccount.reviewsTabLabel')  },
  { id: 'wallet',        icon: 'star',     label: t('customerAccount.tabWallet')        },
  { id: 'profile',       icon: 'settings', label: t('customerAccount.tabProfile')       },
]);

// ── Cross-restaurant context ──────────────────────────────────────────────────
const tenantName = computed(() => tenantStore.resolvedMeta?.name || '');

// ── Initials avatar ───────────────────────────────────────────────────────────
const initials = computed(() => {
  const name = (customerStore.customer?.name || '').trim();
  if (!name) return '?';
  const parts = name.split(/\s+/).filter(Boolean);
  if (parts.length === 1) return parts[0][0].toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
});

// ── Sign-in benefit tiles ─────────────────────────────────────────────────────
const benefits = computed(() => [
  { key: 'orders',    icon: 'calendar', label: t('customerAccount.benefitOrders') },
  { key: 'addresses', icon: 'location', label: t('customerAccount.benefitAddresses') },
  { key: 'loyalty',   icon: 'star',     label: t('customerAccount.benefitLoyalty') },
  { key: 'speed',     icon: 'check',    label: t('customerAccount.benefitSpeed') },
]);

const showAuthModal = ref(false);
const showAddPhone = ref(false);

// Surgical auth-expiry handling for customer-write calls: the global axios
// instance (src/lib/api.js) intentionally excludes /customer/ (and other
// customer-auth) endpoints from its automatic sign-out redirect, so a stale
// session on a write call would otherwise fail silently / show a generic error.
// Two shapes mean "your session lapsed, sign in again":
//   • a 401 from an authenticated (IsCustomer) endpoint, or
//   • a coded 403 from an AllowAny order endpoint — cancel/rate return
//     `not_owner` / `not_order_owner` when the backend can no longer identify the
//     caller (the session cookie expired server-side, so it now reads as
//     anonymous). We only treat that 403 as expiry while the SPA still believes
//     it is authenticated, so a genuine cross-account non-owner attempt keeps its
//     normal (sensible) error instead of a misleading sign-in prompt.
// Call this from a write site's catch block — it re-opens the sign-in modal and
// returns true when the error was an auth-expiry, so the caller can `return`
// early instead of also rendering its normal generic-failure message.
const handleAuthExpired = (err) => {
  const status = err?.response?.status;
  const code = err?.response?.data?.code;
  const ownershipExpired =
    status === 403 &&
    (code === 'not_owner' || code === 'not_order_owner') &&
    customerStore.isAuthenticated;
  if (status !== 401 && !ownershipExpired) return false;
  // Idempotent toast: the read fan-out (orders + wallet + marketplace) can all 401 at
  // once on a lapsed session — only surface the notice when the modal isn't already open
  // so a single expiry doesn't stack duplicate toasts.
  if (!showAuthModal.value) toast.show(t('customerAccount.sessionExpired'), 'error');
  showAuthModal.value = true;
  return true;
};

// ── Order expand / reorder ────────────────────────────────────────────────────
const expandedOrders = ref(new Set());
const receiptOrder = ref(null);
const printReceipt = () => { window.print(); };

const toggleOrder = (orderNumber) => {
  const s = new Set(expandedOrders.value);
  if (s.has(orderNumber)) s.delete(orderNumber);
  else s.add(orderNumber);
  expandedOrders.value = s;
};

// Availability-safe reorder (unified code path): re-resolves each line against
// the live menu via useReorder / POST /reorder-resolve/ (drops sold-out items,
// refreshes prices, drops stale options) — identical to Menu.vue / OrderStatus.vue.
const reorder = async (order) => {
  const items = order.items || [];
  if (!items.length) {
    toast.show(t('customerAccount.reorderEmpty'), 'info');
    return;
  }
  // Warn before overwriting an existing in-progress cart.
  if (cart.items.length > 0) {
    const ok = await confirm({
      title: t('customerAccount.reorderCartTitle'),
      body: t('customerAccount.reorderCartBody'),
      confirmLabel: t('customerAccount.reorderCartConfirm'),
      danger: false,
    });
    if (!ok) return;
    cart.clear();
  }
  const result = await reorderFromOrder(order);
  if (result.added <= 0) return;
  // Wallet pre-flight: warn if balance won't cover the cart total.
  const cartTotal = cart.items.reduce((s, i) => s + (i.unitPrice ?? i.price) * i.qty, 0);
  if (cartTotal > 0 && walletBalance.value < cartTotal) {
    toast.show(t('customerAccount.reorderWalletShort'), 'warning');
  }
  router.push({ name: 'cart' });
};

const editableName = ref('');
const savingName = ref(false);

// ── Email ─────────────────────────────────────────────────────────────────────
const showEmailInput = ref(false);
const editableEmail = ref('');
const savingEmail = ref(false);
const emailError = ref('');

// Autofocus-on-open now lives inside CustomerAccountProfile (the input itself
// moved there with the rest of the profile markup) — it watches
// showEmailInput and focuses its own local template ref.
const openEmailInput = () => {
  editableEmail.value = customerStore.customer?.email || '';
  emailError.value = '';
  showEmailInput.value = true;
};
const cancelEmailInput = () => {
  if (savingEmail.value) return;
  showEmailInput.value = false;
  emailError.value = '';
};
const saveEmail = async () => {
  emailError.value = '';
  if (!editableEmail.value) return;
  const emailRe = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  if (!emailRe.test(editableEmail.value.trim())) {
    emailError.value = t('customerAccount.emailInvalid');
    return;
  }
  savingEmail.value = true;
  try {
    const res = await api.patch('/customer/profile/', { email: editableEmail.value });
    customerStore.setCustomer(res.data.customer);
    showEmailInput.value = false;
  } catch (err) {
    if (handleAuthExpired(err)) return;
    emailError.value = extractApiErrorMessage(err, t('customerAccount.emailSaveFailed'));
  } finally {
    savingEmail.value = false;
  }
};

// ── Locale ────────────────────────────────────────────────────────────────────
const savingLocale = ref(false);
const selectedLocale = ref('en');
const localeConfigured = ref(false);

const LOCALE_LABELS = { en: 'English', fr: 'Français', ar: 'العربية' };
const localeLabelCurrent = computed(() => LOCALE_LABELS[selectedLocale.value] || selectedLocale.value);

// ── Last ride (overview) ──────────────────────────────────────────────────────
const lastRide = ref(null);
const lastRideChecked = ref(false);

// Reuses the adminRides.status* keys — already translated in all three locales.
const RIDE_STATUS_LABELS = {
  searching: 'adminRides.statusSearching',
  accepted: 'adminRides.statusAccepted',
  arrived: 'adminRides.statusArrived',
  in_progress: 'adminRides.statusInProgress',
  completed: 'adminRides.statusCompleted',
  cancelled: 'adminRides.statusCancelled',
  scheduled: 'tripSchedule.statusScheduled',
};
const rideStatusLabel = (s) => (RIDE_STATUS_LABELS[s] ? t(RIDE_STATUS_LABELS[s]) : s);

const fetchLastRide = async () => {
  if (!customerStore.isAuthenticated) return;
  try {
    const res = await api.get('/rides/history/');
    const rides = Array.isArray(res.data) ? res.data : [];
    lastRide.value = rides[0] || null;
  } catch {
    // silent-fail
  } finally {
    lastRideChecked.value = true;
  }
};

const loadingOrders = ref(false);
const loadingMoreOrders = ref(false);
const ordersError = ref(false);
const ordersHasMore = ref(false);
const ordersCurrentPage = ref(1);
const apiOrders = ref([]);

const loadingReservations = ref(false);
const reservationsError = ref(false);
const apiReservations = ref([]);

// Includes `scheduled` — a prepaid advance order gets the live-order banner too.
const ACTIVE_STATUSES = CUSTOMER_ACTIVE_STATUSES;
const activeOrders = computed(() => apiOrders.value.filter(o => ACTIVE_STATUSES.has(o.status)));
// "Scheduled for Tue 7 Oct, 19:30" for a scheduled order ('' otherwise / no time).
const scheduledDueLabel = (order) => {
  if (order?.status !== 'scheduled') return '';
  const time = formatScheduledDue(currentLocale.value, order.scheduled_for);
  return time ? t('customerAccount.scheduledDue', { time }) : '';
};

// ── Reviews ───────────────────────────────────────────────────────────────────
const reviewDrafts     = reactive({});   // { [orderNumber]: { score: 0, comment: '' } }
const reviewHover      = reactive({});   // { [orderNumber]: 0–5 }
const submittingReview = ref(new Set());

const completedOrders  = computed(() => apiOrders.value.filter(o => o.status === 'completed'));
const pendingReviews   = computed(() => completedOrders.value.filter(o => !o.has_rating));
const submittedReviews = computed(() => completedOrders.value.filter(o => o.has_rating));
// Whole-history counts from the server (page 1 alone under-counted — QA P2).
const reviewsSummary = ref(null);
const submittedReviewsCount = computed(() =>
  reviewsSummary.value ? reviewsSummary.value.submitted : submittedReviews.value.length);
const pendingReviewsCount = computed(() =>
  reviewsSummary.value ? reviewsSummary.value.pending : pendingReviews.value.length);
const reviewsAvgScore  = computed(() => {
  if (reviewsSummary.value?.avg_score != null) return Number(reviewsSummary.value.avg_score) || 0;
  const rated = submittedReviews.value;
  if (!rated.length) return 0;
  return rated.reduce((sum, o) => sum + (o.rating_score || 0), 0) / rated.length;
});

/** Reactive score label array — re-evaluates when locale changes. */
const reviewScoreLabels = computed(() => [
  '',
  t('customerAccount.reviewsScorePoor'),
  t('customerAccount.reviewsScoreFair'),
  t('customerAccount.reviewsScoreGood'),
  t('customerAccount.reviewsScoreGreat'),
  t('customerAccount.reviewsScoreExcellent'),
]);

const setDraftScore = (num, score) => {
  if (!reviewDrafts[num]) reviewDrafts[num] = { score: 0, comment: '' };
  reviewDrafts[num].score = score;
};

const setDraftComment = (num, comment) => {
  if (!reviewDrafts[num]) reviewDrafts[num] = { score: 0, comment: '' };
  reviewDrafts[num].comment = comment;
};

const setHover = (num, score) => { reviewHover[num] = score; };

const submitReview = async (order) => {
  const draft = reviewDrafts[order.order_number];
  if (!draft?.score) return;
  const num = order.order_number;
  const s = new Set(submittingReview.value); s.add(num); submittingReview.value = s;
  try {
    await api.post(`/orders/${num}/rate/`, { score: draft.score, comment: draft.comment || '' });
    const idx = apiOrders.value.findIndex(o => o.order_number === num);
    if (idx !== -1) {
      const updated = [...apiOrders.value];
      updated[idx] = {
        ...updated[idx],
        has_rating: true,
        rating_score: draft.score,
        rating: { score: draft.score, comment: draft.comment || '', created_at: new Date().toISOString() },
      };
      apiOrders.value = updated;
    }
    toast.show(t('customerAccount.reviewsSuccess'), 'success');
  } catch (err) {
    if (handleAuthExpired(err)) return;
    toast.show(extractApiErrorMessage(err, t('customerAccount.reviewsError')), 'error');
  } finally {
    const s2 = new Set(submittingReview.value); s2.delete(num); submittingReview.value = s2;
  }
};

const loadingWallet = ref(false);
const loadingMoreWallet = ref(false);
const walletError = ref(false);
const walletHasMore = ref(false);
const walletCurrentPage = ref(1);
const walletTransactions = ref([]);
const walletBalance = computed(() => {
  const raw = customerStore.customer?.wallet_balance;
  const n = Number(raw);
  return Number.isFinite(n) ? n : 0;
});

// ── Loyalty ───────────────────────────────────────────────────────────────────
const loyaltyPoints = computed(() => customerStore.customer?.loyalty_points || 0);
const lifetimeLoyaltyPoints = computed(() => customerStore.customer?.lifetime_loyalty_points || 0);

const tierName = computed(() => {
  const cfg = loyaltyConfig.value;
  if (!cfg?.tier_enabled) return null;
  const lt = lifetimeLoyaltyPoints.value;
  if (lt >= (cfg.tier_gold_threshold || 2000)) return t('customerAccount.tierGold');
  if (lt >= (cfg.tier_silver_threshold || 500)) return t('customerAccount.tierSilver');
  return t('customerAccount.tierBronze');
});

const tierProgress = computed(() => {
  const cfg = loyaltyConfig.value;
  if (!cfg?.tier_enabled) return null;
  const lt = lifetimeLoyaltyPoints.value;
  const goldThr = cfg.tier_gold_threshold || 2000;
  const silverThr = cfg.tier_silver_threshold || 500;
  if (lt >= goldThr) return null; // already at max tier
  if (lt >= silverThr) {
    return { current: lt, next: goldThr, tier: t('customerAccount.tierGold') };
  }
  return { current: lt, next: silverThr, tier: t('customerAccount.tierSilver') };
});

// ── Birthday ──────────────────────────────────────────────────────────────────
const editableBirthday = ref(null);
const savingBirthday = ref(false);

const saveBirthday = async () => {
  savingBirthday.value = true;
  try {
    const res = await api.patch('/customer/profile/', { birthday: editableBirthday.value || '' });
    // PATCH /customer/profile/ returns { customer: {...} } (no top-level birthday),
    // so reading res.data.birthday wiped the field back to empty. Match the sibling
    // saves (saveEmail/saveName/savePref/setLocale) and take the full customer object.
    customerStore.setCustomer(res.data.customer);
    toast.show(t('customerAccount.birthdaySaved'), 'success');
  } catch (err) {
    if (handleAuthExpired(err)) return;
    toast.show(t('common.saveFailed'), 'error');
  } finally {
    savingBirthday.value = false;
  }
};

// ── Referral ──────────────────────────────────────────────────────────────────
const referralEnabled = computed(() => !!tenantStore.resolvedMeta?.profile?.referral_enabled);
const referralRewardPoints = computed(() => tenantStore.resolvedMeta?.profile?.referral_reward_points || 100);
const referralCopied = ref(false);
let _referralCopyTimer = null;
const copyReferralLink = async () => {
  const code = customerStore.customer?.referral_code;
  if (!code) return;
  const link = `${window.location.origin}?ref=${code}`;
  try {
    await navigator.clipboard.writeText(link);
  } catch {
    // Fallback for non-secure contexts
    const el = document.createElement("textarea");
    el.value = link;
    el.style.position = "fixed";
    el.style.opacity = "0";
    document.body.appendChild(el);
    el.select();
    document.execCommand("copy");
    document.body.removeChild(el);
  }
  referralCopied.value = true;
  clearTimeout(_referralCopyTimer);
  _referralCopyTimer = setTimeout(() => { referralCopied.value = false; }, 2000);
};
const shareReferralLink = async () => {
  const code = customerStore.customer?.referral_code;
  if (!code) return;
  const link = `${window.location.origin}?ref=${code}`;
  try {
    await navigator.share({ url: link, text: t('customerAccount.referralShareText') });
  } catch {
    /* user cancelled or share not supported */
  }
};

// Manual referral-code entry — for a customer who is already registered and
// didn't land via a ?ref= link (so CustomerAuthModal's signup auto-apply never
// ran). Same backend endpoint (CustomerLinkReferralView), called directly.
const linkReferralCode = ref('');
const linkingReferral = ref(false);
const linkReferralError = ref('');
const linkReferralSuccess = ref('');

const linkReferralCodeSubmit = async () => {
  const code = linkReferralCode.value.trim();
  if (!code || linkingReferral.value) return;
  linkReferralError.value = '';
  linkReferralSuccess.value = '';
  linkingReferral.value = true;
  try {
    await api.post('/customer/link-referral/', { code });
    linkReferralSuccess.value = t('customerAccount.referralEnterSuccess');
    linkReferralCode.value = '';
    await customerStore.fetchCustomer(true);
  } catch (err) {
    if (handleAuthExpired(err)) return;
    const errCode = err?.response?.data?.code;
    if (errCode === 'already_linked') {
      linkReferralError.value = t('customerAccount.referralEnterAlreadyLinked');
    } else if (errCode === 'self_referral') {
      linkReferralError.value = t('customerAccount.referralEnterSelfReferral');
    } else if (errCode === 'code_invalid') {
      linkReferralError.value = t('customerAccount.referralEnterInvalid');
    } else {
      linkReferralError.value = t('customerAccount.referralEnterFailed');
    }
  } finally {
    linkingReferral.value = false;
  }
};

const loyaltyConfig = ref(null);
const redeemAmount = ref(0);
const redeeming = ref(false);
const redeemError = ref('');
const redeemSuccess = ref('');

const redeemableCredit = computed(() => {
  if (!loyaltyConfig.value || !loyaltyPoints.value) return '0.00';
  const pts = Math.min(redeemAmount.value || loyaltyConfig.value.redeem_threshold, loyaltyPoints.value);
  return (pts * Number(loyaltyConfig.value.points_value)).toFixed(2);
});

// Total wallet-equivalent of all current points (shown in header badge)
const loyaltyEquivCredit = computed(() => {
  const pv = Number(loyaltyConfig.value?.points_value);
  const lp = Number(loyaltyPoints.value);
  if (!pv || !lp) return null;
  return (lp * pv).toFixed(2);
});

// Credit unlocked by ONE redemption (threshold × points_value) — shown in the "need more" hint
const loyaltyUnlockCredit = computed(() => {
  const pv = Number(loyaltyConfig.value?.points_value);
  const thr = Number(loyaltyConfig.value?.redeem_threshold);
  if (!pv || !thr) return null;
  return (thr * pv).toFixed(2);
});

// ── Saved addresses ───────────────────────────────────────────────────────────
const savedAddresses = ref([]);
const deletingAddressId = ref(null);
const addrDeleteError = ref(''); // inline error for the delete confirmation popover
const editingAddressId = ref(null);
const editForm = reactive({ label: '', address: '' });
const editError = ref('');
const savingEdit = ref(false);
const loadingAddresses = ref(false);

// Best-effort geolocation capture for saved addresses — mirrors the Cart.vue
// delivery-flow pattern (navigator.geolocation), but never blocks the save:
// resolves { lat, lng } on success, or null on any denial/error/unsupported.
const captureAddressCoords = () => new Promise((resolve) => {
  if (typeof navigator === 'undefined' || !navigator.geolocation) {
    resolve(null);
    return;
  }
  navigator.geolocation.getCurrentPosition(
    (position) => {
      const lat = position?.coords?.latitude;
      const lng = position?.coords?.longitude;
      resolve(Number.isFinite(lat) && Number.isFinite(lng) ? { lat, lng } : null);
    },
    () => resolve(null),
    { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 },
  );
});

const fetchAddresses = async () => {
  if (!customerStore.isAuthenticated) return;
  loadingAddresses.value = true;
  try {
    const res = await api.get('/customer/addresses/');
    savedAddresses.value = res.data || [];
  } catch {
    toast.show(t('customerAccount.addressLoadFailed'), 'error');
  } finally {
    loadingAddresses.value = false;
  }
};

const deleteAddress = async (id) => {
  addrDeleteError.value = '';
  try {
    await api.delete(`/customer/addresses/${id}/`);
    savedAddresses.value = savedAddresses.value.filter((a) => a.id !== id);
    deletingAddressId.value = null;
    toast.show(t('customerAccount.savedAddressDeleted'), 'success');
  } catch (err) {
    if (handleAuthExpired(err)) return;
    // Keep the confirm panel open so the user can see the error and retry.
    addrDeleteError.value = t('customerAccount.savedAddressDeleteFailed');
  }
};

const startEdit = (addr) => {
  editingAddressId.value = addr.id;
  editForm.label = addr.label || '';
  editForm.address = addr.address || '';
  editError.value = '';
  deletingAddressId.value = null; // close any pending delete confirm
};

const saveEdit = async () => {
  editError.value = '';
  if (!editForm.address.trim()) {
    editError.value = t('customerAccount.savedAddressRequired');
    return;
  }
  savingEdit.value = true;
  try {
    const coords = await captureAddressCoords();
    const res = await api.patch(`/customer/addresses/${editingAddressId.value}/`, {
      label: editForm.label.trim(),
      address: editForm.address.trim(),
      ...(coords ? { lat: coords.lat, lng: coords.lng } : {}),
    });
    const idx = savedAddresses.value.findIndex((a) => a.id === editingAddressId.value);
    if (idx >= 0) savedAddresses.value[idx] = res.data;
    editingAddressId.value = null;
    toast.show(t('customerAccount.savedAddressEdited'), 'success');
  } catch (err) {
    if (handleAuthExpired(err)) return;
    editError.value = t('customerAccount.savedAddressEditFailed');
  } finally {
    savingEdit.value = false;
  }
};

// Add address
const addingAddress = ref(false);
const addrForm = reactive({ label: '', address: '' });
const addrError = ref('');
const savingAddress = ref(false);

const addAddress = async () => {
  addrError.value = '';
  if (!addrForm.address.trim()) {
    addrError.value = t('customerAccount.savedAddressRequired');
    return;
  }
  savingAddress.value = true;
  try {
    const coords = await captureAddressCoords();
    const res = await api.post('/customer/addresses/', {
      label: addrForm.label.trim(),
      address: addrForm.address.trim(),
      ...(coords ? { lat: coords.lat, lng: coords.lng } : {}),
    });
    savedAddresses.value.unshift(res.data);
    addrForm.label = '';
    addrForm.address = '';
    addingAddress.value = false;
    toast.show(t('customerAccount.savedAddressSaved'), 'success');
  } catch (err) {
    if (handleAuthExpired(err)) return;
    const code = err?.response?.data?.code;
    addrError.value = code === 'address_limit'
      ? t('customerAccount.savedAddressLimit')
      : t('customerAccount.savedAddressSaveFailed');
  } finally {
    savingAddress.value = false;
  }
};

const fetchLoyaltyConfig = async () => {
  try {
    const res = await api.get('/customer/loyalty/config/');
    if (res.data?.enabled) {
      loyaltyConfig.value = res.data;
      redeemAmount.value = res.data.redeem_threshold;
    }
  } catch { /* silent */ }
  fetchLoyaltyHistory();
};

const loyaltyHistory = ref(null);

const fetchLoyaltyHistory = async () => {
  if (loyaltyHistory.value) return; // already loaded
  try {
    const res = await api.get('/customer/loyalty/history/');
    loyaltyHistory.value = res.data;
  } catch { loyaltyHistory.value = { events: [] }; }
};

let redeemKey = null; // stable across retries of the same redemption; cleared on success

const redeemPoints = async () => {
  if (redeeming.value) return;
  redeemError.value = '';
  redeemSuccess.value = '';
  // Strict whole points within [threshold, balance]: parseInt accepted
  // junk, the raw binding was sent, and an over-balance amount only
  // failed after a round-trip.
  const pts = Number(redeemAmount.value);
  const threshold = loyaltyConfig.value?.redeem_threshold || 0;
  if (!Number.isInteger(pts) || pts <= 0 || pts < threshold || pts > loyaltyPoints.value) {
    redeemError.value = t('customerAccount.loyaltyRedeemFailed');
    return;
  }
  redeeming.value = true;
  // Payload-bound: editing the points after a failure mints a fresh
  // key instead of replaying the old redemption.
  redeemKey = boundIdempotencyKey(redeemKey, [pts]);
  try {
    const res = await api.post('/customer/loyalty/redeem/', { points: pts, idempotency_key: redeemKey.key });
    if (customerStore.customer) {
      customerStore.setCustomer({
        ...customerStore.customer,
        loyalty_points: res.data.new_points_balance,
        wallet_balance: res.data.new_wallet_balance,
      });
    }
    redeemKey = null; // confirmed — next redemption gets a fresh key
    redeemSuccess.value = t('customerAccount.loyaltyRedeemSuccess', {
      pts: res.data.redeemed_points,
      credit: res.data.credit_amount,
    });
    redeemAmount.value = loyaltyConfig.value?.redeem_threshold || 100;
  } catch (err) {
    if (handleAuthExpired(err)) return;
    redeemError.value = extractApiErrorMessage(err, t('customerAccount.loyaltyRedeemFailed'));
  } finally {
    redeeming.value = false;
  }
};

// ── Wallet voucher ────────────────────────────────────────────────────────────
const voucherCode = ref('');
const voucherLoading = ref(false);
const voucherError = ref('');
const voucherSuccess = ref('');

const redeemVoucher = async () => {
  const code = voucherCode.value.trim().toUpperCase();
  if (!code) return;
  voucherError.value = '';
  voucherSuccess.value = '';
  voucherLoading.value = true;
  try {
    const res = await api.post('/customer/wallet/redeem-voucher/', { code });
    voucherCode.value = '';
    if (customerStore.customer) {
      customerStore.setCustomer({
        ...customerStore.customer,
        wallet_balance: res.data.new_balance,
      });
    }
    await fetchWallet();
    voucherSuccess.value = t('customerAccount.voucherSuccess', { amount: res.data.credited });
  } catch (err) {
    if (handleAuthExpired(err)) return;
    voucherError.value = extractApiErrorMessage(err, t('customerAccount.voucherError'));
  } finally {
    voucherLoading.value = false;
  }
};

const formatDate = (iso) => {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { month: 'short', day: 'numeric', year: 'numeric' }).format(new Date(iso));
  } catch { return iso; }
};

// Heavy41 C: shop orders read "Packing" in the account lists too.
const statusLabel = (s, businessType) =>
  s ? t(customerStatusKey(s, businessType)) : '';

const TX_LABEL_MAP = {
  topup:   'customerAccount.walletTxTopup',
  payment: 'customerAccount.walletTxPayment',
  refund:  'customerAccount.walletTxRefund',
  bonus:   'customerAccount.walletTxBonus',
  loyalty: 'customerAccount.walletTxLoyalty',
  transfer_out: 'customerAccount.walletTxTransferOut',
  transfer_in:  'customerAccount.walletTxTransferIn',
  earning: 'customerAccount.walletTxEarning',
  cashout: 'customerAccount.walletTxCashout',
};
// cashout is money OUT (OwnerWallet/AdminCustomers already sign it so);
// here it rendered as a green +credit with the fallback label.
const OUTFLOW_TYPES = new Set(['payment', 'transfer_out', 'cashout']);
const isOutflow = (tx) => OUTFLOW_TYPES.has(tx.type);
const txLabel = (tx) => {
  const base = t(TX_LABEL_MAP[tx.type] || 'customerAccount.walletTxFallback');
  return tx.reference ? `${base} ${tx.reference}` : base;
};

// No verified phone → no usable wallet. Gates the credit actions in the wallet tab.
const walletVerified = computed(() => !!customerStore.customer?.phone_verified);
// Licence gate: until wallet real money opens, top-up / voucher /
// pay-code / transfer / loyalty-to-wallet are dead ends -- hide them
// and say so plainly. Balance + history stay visible. Explicit false
// only: an older payload without the flag keeps legacy behaviour.
const walletUnavailable = computed(
  () => customerStore.platform?.wallet_real_money_enabled === false,
);

// ── Pay code (QR) — a restaurant scans this to top up the wallet ───────────────
const showPayCode = ref(false);
const payCodeImg = ref('');
const payCodeError = ref(false);

// ── PSP top-up (Stripe Checkout, shown only when platform flag is on) ─────────
const topUpAmount = ref(100);
const topUpLoading = ref(false);
// Wave K F-07: 60s submit cooldown after a 429 on the intent.
const TOP_UP_COOLDOWN_MS = 60000;
const topUpCoolingDown = ref(false);
let topUpCooldownTimer = null;
// WALLET-2: delayed balance re-check after a Stripe success return.
const TOP_UP_RECHECK_MS = 6000;
let topUpRecheckTimer = null;

// Wave I (WALLET-2 follow-up) + Wave K: poll the server-side top-up-status
// endpoint while the return carries a session_id. The endpoint answers from
// the wallet ledger, so "confirmed" here means the money is really in the
// wallet — the banner can say so instead of the "confirming" copy.
// Wave K F-02: a transient poll failure no longer kills the loop — it backs
// off and retries, giving up only after TOP_UP_STATUS_MAX_ERRORS consecutive
// failures (429 gets the long backoff). F-03: a terminal "unknown"
// (retryable === false) stops the loop. F-04: after 12 fast polls the loop
// keeps a slow 30s background poll until the customer leaves.
const TOP_UP_STATUS_POLL_MS = 5000;
const TOP_UP_STATUS_MAX_POLLS = 12;
const TOP_UP_STATUS_MAX_ERRORS = 3;
const TOP_UP_STATUS_SLOW_POLL_MS = 30000;
const TOP_UP_STATUS_ERROR_BACKOFF_MS = 5000;
const TOP_UP_STATUS_429_BACKOFF_MS = 30000;
let topUpStatusTimer = null;
let topUpStatusPolls = 0;
let topUpStatusErrors = 0;
let topUpStatusAbort = null;

const clearTopUpStatusTimer = () => {
  if (topUpStatusTimer) { clearTimeout(topUpStatusTimer); topUpStatusTimer = null; }
};

const scheduleTopUpStatus = (ms) => {
  clearTopUpStatusTimer();
  topUpStatusTimer = setTimeout(() => checkTopUpStatus(), ms);
};

const checkTopUpStatus = async () => {
  const sessionId = route.query.session_id;
  if (!sessionId || topUpConfirmed.value) return;
  // N-01: cancel any in-flight poll before starting a new one (a manual
  // re-check while a poll is in flight, or a slow poll overlapping a fast
  // one) — the cancelled request never counts as a failure.
  if (topUpStatusAbort) topUpStatusAbort.abort();
  topUpStatusAbort = new AbortController();
  try {
    const { data } = await api.get(
      `/customer/topup/status/?session_id=${encodeURIComponent(sessionId)}`,
      { signal: topUpStatusAbort.signal },
    );
    topUpStatusErrors = 0;
    if (data.status === 'confirmed') {
      topUpConfirmed.value = true;
      topUpConfirmedAmount.value = data.amount || '';
      topUpStillConfirming.value = false;
      topUpAwaitingPayment.value = false;
      // N-01: the poll already re-fetches the wallet — cancel the redundant
      // 6s re-check timer.
      if (topUpRecheckTimer) { clearTimeout(topUpRecheckTimer); topUpRecheckTimer = null; }
      await fetchWallet();
      return;
    }
    if (data.status === 'failed') {
      topUpFailed.value = true;
      topUpStillConfirming.value = false;
      return;
    }
    if (data.status === 'unknown' && data.retryable === false) {
      // F-03: terminal unknown (no such session / foreign session / PSP off)
      // — the answer will never change, so stop polling and show the
      // manual-check (exhausted) state.
      topUpStillConfirming.value = true;
      return;
    }
    // Pending or retryable unknown: keep waiting. F-05: surface the
    // payment_status — unpaid means the money hasn't landed yet.
    topUpAwaitingPayment.value = data.status === 'pending' && data.payment_status === 'unpaid';
    topUpStatusPolls += 1;
    if (topUpStatusPolls < TOP_UP_STATUS_MAX_POLLS) {
      scheduleTopUpStatus(TOP_UP_STATUS_POLL_MS);
    } else {
      // F-04: fast polls exhausted — distinct banner state + a slow
      // background poll until the customer leaves, so a slow webhook that
      // lands at 90s still flips the banner.
      topUpStillConfirming.value = true;
      scheduleTopUpStatus(TOP_UP_STATUS_SLOW_POLL_MS);
    }
  } catch (err) {
    if (handleAuthExpired(err)) return;
    // N-01: a cancelled in-flight poll is not a failure — never reschedule.
    if (err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError') return;
    // F-02: transient failure — back off and retry; give up only after N
    // consecutive failures. A 429 gets the long backoff: after F-01 a
    // ledger-confirmed answer is never throttled, so a later retry can
    // still confirm if the webhook landed meanwhile.
    topUpStatusErrors += 1;
    if (topUpStatusErrors >= TOP_UP_STATUS_MAX_ERRORS) {
      topUpStillConfirming.value = true;
      return;
    }
    const backoff = err?.response?.status === 429
      ? TOP_UP_STATUS_429_BACKOFF_MS
      : TOP_UP_STATUS_ERROR_BACKOFF_MS;
    scheduleTopUpStatus(backoff);
  }
};

// Wave K F-10: the banner's manual re-check now asks the status endpoint
// (not just the wallet GET), so a slow webhook that landed after the poll
// stopped still flips the banner to confirmed. Without a session id it is
// just a balance re-fetch.
const checkTopUpNow = async () => {
  if (route.query.session_id && !topUpConfirmed.value) {
    await checkTopUpStatus();
  }
  await fetchWallet();
};
const topUpError = ref('');

// Server gate is 10-2000 (CustomerTopUpIntentView); mirror it here so an
// out-of-range amount fails inline instead of after a round-trip.
const TOP_UP_MIN = 10;
const TOP_UP_MAX = 2000;
const isValidTopUpAmount = (value) => {
  const amount = Number(value);
  return Number.isFinite(amount) && amount >= TOP_UP_MIN && amount <= TOP_UP_MAX;
};

const initTopUp = async () => {
  if (topUpLoading.value || topUpCoolingDown.value) return;
  if (!isValidTopUpAmount(topUpAmount.value)) {
    topUpError.value = t('customerAccount.topUpAmountError', { min: TOP_UP_MIN, max: TOP_UP_MAX });
    return;
  }
  topUpError.value = '';
  topUpLoading.value = true;
  try {
    const { data } = await api.post('/customer/topup/intent/', { amount: String(topUpAmount.value) });
    const url = safeExternalUrl(data.url);
    if (data.enabled && url) {
      window.location.href = url;
    } else {
      topUpError.value = t('customerAccount.topUpError');
    }
  } catch (err) {
    if (handleAuthExpired(err)) return;
    if (err?.response?.status === 429) {
      // F-07: the 20/hour intent cap — distinct copy + a 60s cooldown so
      // mashing the button just re-429s.
      topUpError.value = t('customerAccount.topUpTooManyAttemptsMsg');
      topUpCoolingDown.value = true;
      if (topUpCooldownTimer) clearTimeout(topUpCooldownTimer);
      topUpCooldownTimer = setTimeout(() => { topUpCoolingDown.value = false; }, TOP_UP_COOLDOWN_MS);
      return;
    }
    topUpError.value = t('customerAccount.topUpError');
  } finally {
    topUpLoading.value = false;
  }
};

const refreshPayCode = async () => {
  payCodeImg.value = '';
  payCodeError.value = false;
  try {
    const { data } = await api.get('/customer/wallet/pay-token/');
    const QRCode = (await import('qrcode')).default;  // lazy — keeps ~60KB out of the page chunk
    payCodeImg.value = await QRCode.toDataURL(data.token, { width: 320, margin: 1 });
  } catch {
    payCodeImg.value = '';
    payCodeError.value = true;
  }
};

const togglePayCode = () => {
  showPayCode.value = !showPayCode.value;
  if (showPayCode.value && !payCodeImg.value) refreshPayCode();
};

// Web Push opt-in so the customer is nudged to approve above-threshold charges.
const {
  supported: pushSupported,
  enabled: pushEnabled,
  subscribed: pushSubscribed,
  loading: pushLoading,
  subscribe: pushSubscribe,
  checkEnabled: pushCheckEnabled,
} = useCustomerPush();

// ── P2P gifting (only active when the platform enables it) ─────────────────────
const p2pEnabled = ref(false);
const sendPhone = ref('');
const sendAmount = ref('');
const sendNote = ref('');
const sending = ref(false);
const sendError = ref('');
const sendSuccess = ref('');
let sendKey = null; // stable across retries of the same transfer; cleared on success

const sendCredit = async () => {
  if (sending.value) return;
  sendError.value = '';
  sendSuccess.value = '';
  // Strict 2dp amount: parseFloat accepted junk and toFixed silently
  // rounded a 3dp entry to a different amount than typed.
  const amount = /^\d+(\.\d{1,2})?$/.test(String(sendAmount.value ?? '').trim())
    ? Number(sendAmount.value)
    : NaN;
  const recipientPhone = sendPhone.value.trim();
  if (!recipientPhone) { sendError.value = t('customerAccount.sendPhoneRequired'); return; }
  if (!amount || amount <= 0) { sendError.value = t('customerAccount.sendAmountRequired'); return; }
  // A wallet transfer is irreversible and the recipient is resolved by exact
  // verified-phone match, so a single mistyped digit pays a stranger. Confirm the
  // amount + the number the user typed BEFORE the money moves (same confirm() the
  // cancel-order / reorder flows use on this page).
  const ok = await confirm({
    title: t('customerAccount.sendConfirmTitle'),
    body: t('customerAccount.sendConfirmBody', { amount: formatPrice(amount), phone: recipientPhone }),
    confirmLabel: t('customerAccount.sendBtn'),
    danger: false,
  });
  if (!ok) return;
  sending.value = true;
  sendKey = boundIdempotencyKey(sendKey, [
    recipientPhone, amount.toFixed(2), sendNote.value.trim(),
  ]);
  try {
    const res = await api.post('/customer/wallet/transfer/', {
      recipient_phone: recipientPhone,
      amount: amount.toFixed(2),
      note: sendNote.value.trim(),
      idempotency_key: sendKey.key,
    });
    if (res.data.new_balance !== undefined && customerStore.customer) {
      customerStore.setCustomer({ ...customerStore.customer, wallet_balance: res.data.new_balance });
    }
    sendKey = null; // confirmed — next transfer gets a fresh key
    // Reassure the sender WHO received it, from the transfer response. The backend
    // resolves the recipient by exact verified-phone match and echoes back the
    // normalized number (prefer recipient_name if a future response adds one); fall
    // back to the typed phone so the toast always names a recipient.
    const recipient = res.data.recipient_name || res.data.recipient_phone || recipientPhone;
    sendSuccess.value = t('customerAccount.sendSuccess', { amount: res.data.amount, recipient });
    sendPhone.value = '';
    sendAmount.value = '';
    sendNote.value = '';
    await fetchWallet();
  } catch (err) {
    if (handleAuthExpired(err)) return;
    sendError.value = extractApiErrorMessage(err, t('customerAccount.sendFailed'));
  } finally {
    sending.value = false;
  }
};

const fetchWallet = async (page = 1) => {
  if (!customerStore.isAuthenticated) return;
  const isFirstPage = page === 1;
  if (isFirstPage) {
    loadingWallet.value = true;
    walletError.value = false;
    walletCurrentPage.value = 1;
  } else {
    loadingMoreWallet.value = true;
  }
  try {
    // ?vertical= scopes ONLY the transaction list; balance + spend-by-vertical
    // stay global (one wallet pool). Blank/all → unfiltered list.
    const params = new URLSearchParams();
    if (walletVertical.value) params.set('vertical', walletVertical.value);
    if (page > 1) params.set('page', String(page));
    const qs = params.toString();
    const res = await api.get(`/customer/wallet/${qs ? `?${qs}` : ''}`);
    const incoming = res.data.transactions || [];
    if (isFirstPage) {
      walletTransactions.value = incoming;
    } else {
      walletTransactions.value = [...walletTransactions.value, ...incoming];
    }
    walletHasMore.value = Boolean(res.data.has_more);
    walletCurrentPage.value = page;
    p2pEnabled.value = Boolean(res.data.p2p_enabled);
    walletSpendByVertical.value = res.data.spend_by_vertical || {};
    if (res.data.balance !== undefined && customerStore.customer) {
      customerStore.setCustomer({ ...customerStore.customer, wallet_balance: res.data.balance });
    }
  } catch (err) {
    // The wallet is an IsCustomer endpoint that 401s once the session lapses. Detect
    // that here (as the write handlers already do) and re-open sign-in — otherwise the
    // Retry button just re-fires and 401s forever while the header still shows signed-in.
    if (handleAuthExpired(err)) return;
    if (isFirstPage) walletError.value = true;
  } finally {
    loadingWallet.value = false;
    loadingMoreWallet.value = false;
  }
};

const loadMoreWallet = () => fetchWallet(walletCurrentPage.value + 1);

// Wave K F-08: recent top-ups — the intent-time attempt rows, so a customer
// who closed the tab mid-payment can still see the top-up on a later visit.
const topUpAttempts = ref([]);
const topUpAttemptStatusLabel = (status) => {
  if (status === 'credited') return t('customerAccount.topUpStatusCredited');
  if (status === 'failed') return t('customerAccount.topUpStatusFailed');
  return t('customerAccount.topUpStatusCreated');
};
const fetchTopUpAttempts = async () => {
  if (!customerStore.isAuthenticated) return;
  try {
    const { data } = await api.get('/customer/topup/attempts/');
    topUpAttempts.value = Array.isArray(data.attempts) ? data.attempts : [];
  } catch {
    // History is a nicety — a failed fetch must never break the wallet tab.
    topUpAttempts.value = [];
  }
};

const fetchOrders = async (page = 1) => {
  if (!customerStore.isAuthenticated) return;
  const isFirstPage = page === 1;
  if (isFirstPage) {
    loadingOrders.value = true;
    ordersError.value = false;
    ordersCurrentPage.value = 1;
  } else {
    loadingMoreOrders.value = true;
  }
  try {
    const res = await api.get(`/customer/orders/?page=${page}`);
    const incoming = res.data.orders || [];
    if (isFirstPage) {
      apiOrders.value = incoming;
    } else {
      apiOrders.value = [...apiOrders.value, ...incoming];
    }
    if (res.data.reviews_summary) reviewsSummary.value = res.data.reviews_summary;
    ordersHasMore.value = Boolean(res.data.has_more);
    ordersCurrentPage.value = page;
  } catch (err) {
    // IsCustomer endpoint — a 401 means the session lapsed; re-open sign-in rather than
    // showing a fetch error whose Retry would just 401 again (a non-401 falls through to
    // the normal retryable error state).
    if (handleAuthExpired(err)) return;
    if (isFirstPage) ordersError.value = true;
  } finally {
    loadingOrders.value = false;
    loadingMoreOrders.value = false;
  }
};

const loadMoreOrders = () => fetchOrders(ordersCurrentPage.value + 1);

// Cross-restaurant order history (public marketplace index — works on any domain).
const marketplaceOrders = ref([]);
const loadingMarketplaceOrders = ref(false);
const loadingMoreMarketplaceOrders = ref(false);
const marketplaceOrdersHasMore = ref(false);
const marketplaceOrdersCurrentPage = ref(1);
// Distinguishes a genuine "no orders" from a failed fetch, so a transient blip shows
// a retryable error (like the tenant list) instead of a false "no orders yet" empty.
const marketplaceOrdersError = ref(false);

// ── Order self-cancel ──────────────────────────────────────────────────────────
// The server's "past the self-cancel window" codes (409): the tenant cancel view sends
// not_cancellable, the marketplace one cancel_too_late. (The old check for a
// 'cannot_cancel' code matched neither, so customers got a generic "try again".)
const CANCEL_TOO_LATE_CODES = new Set(['not_cancellable', 'cancel_too_late']);

// After a too-late refusal: hide that row's Cancel button now (the server just said
// no), then re-read just that order so its status badge catches up — without
// reloading the paginated list. Best-effort; the next list load re-syncs anyway.
const refreshCancelledRow = async (list, orderNumber, url, config) => {
  const row = () => list.value.find((o) => o.order_number === orderNumber);
  if (row()) row().can_cancel = false;
  try {
    const { data } = await api.get(url, config);
    const target = row();
    if (target && data?.status) {
      target.status = data.status;
      target.can_cancel = Boolean(data.can_cancel);
    }
  } catch { /* keep the optimistic can_cancel=false */ }
};

const cancellingOrderNumber = ref(null);
const cancelOrder = async (order) => {
  if (cancellingOrderNumber.value) return;
  const ok = await confirm({
    title: t('customerAccount.cancelConfirm'),
    body: t('customerAccount.cancelConfirmBody'),
    confirmLabel: t('customerAccount.cancelConfirmYes'),
    danger: true,
  });
  if (!ok) return;
  cancellingOrderNumber.value = order.order_number;
  try {
    await api.post(`/order-status/${order.order_number}/cancel/`);
    toast.show(t('customerAccount.orderCancelled'), 'success');
    // The cancel auto-refunds the wallet (and returns redeemed loyalty points) server-side —
    // force-refresh so the balance/points shown on this page aren't the stale pre-cancel ones.
    customerStore.fetchCustomer(true);
    // Optimistically mark as cancelled in the list; full refetch will sync.
    const target = apiOrders.value.find((o) => o.order_number === order.order_number);
    if (target) { target.status = 'cancelled'; target.can_cancel = false; }
  } catch (err) {
    if (handleAuthExpired(err)) return;
    if (CANCEL_TOO_LATE_CODES.has(err?.response?.data?.code)) {
      toast.show(t('customerAccount.orderCannotCancel'), 'error');
      refreshCancelledRow(apiOrders, order.order_number, `/order-status/${order.order_number}/`);
    } else {
      toast.show(t('customerAccount.orderCancelFailed'), 'error');
    }
  } finally {
    cancellingOrderNumber.value = null;
  }
};

const cancelMarketplaceOrder = async (order) => {
  if (cancellingOrderNumber.value) return;
  const ok = await confirm({
    title: t('customerAccount.cancelConfirm'),
    body: t('customerAccount.cancelConfirmBody'),
    confirmLabel: t('customerAccount.cancelConfirmYes'),
    danger: true,
  });
  if (!ok) return;
  cancellingOrderNumber.value = order.order_number;
  try {
    await api.post(`/marketplace/order/${order.order_number}/cancel/`, { restaurant: order.restaurant_slug });
    toast.show(t('customerAccount.orderCancelled'), 'success');
    customerStore.fetchCustomer(true); // wallet refund — see cancelOrder above
    const target = marketplaceOrders.value.find((o) => o.order_number === order.order_number);
    if (target) { target.status = 'cancelled'; target.can_cancel = false; }
  } catch (err) {
    if (handleAuthExpired(err)) return;
    if (CANCEL_TOO_LATE_CODES.has(err?.response?.data?.code)) {
      toast.show(t('customerAccount.orderCannotCancel'), 'error');
      refreshCancelledRow(
        marketplaceOrders,
        order.order_number,
        `/marketplace/order/${order.order_number}/`,
        { params: { restaurant: order.restaurant_slug } },
      );
    } else {
      toast.show(t('customerAccount.orderCancelFailed'), 'error');
    }
  } finally {
    cancellingOrderNumber.value = null;
  }
};

// ── Vertical filter for marketplace orders ────────────────────────────────────
const selectedVertical = ref('');
const orderSearch = ref('');

const filteredMarketplaceOrders = computed(() => {
  const q = orderSearch.value.trim().toLowerCase();
  if (!q) return marketplaceOrders.value;
  return marketplaceOrders.value.filter(
    (o) =>
      (o.restaurant_name || '').toLowerCase().includes(q) ||
      (o.order_number || '').toLowerCase().includes(q)
  );
});

const VERTICAL_FILTER_OPTIONS = computed(() => {
  const opts = [{ id: '', label: t('customerAccount.svcAll') }];
  // Order history is CustomerOrderRef-backed, which only ever holds order verticals
  // (food/shops/pharmacy). Rides + courier live in RideRequest with their own history
  // screens, so a ?vertical=rides query here returns nothing — including them would
  // render phantom, always-empty filter tabs.
  const map = {
    [FOOD]:     t('customerAccount.svcFood'),
    [SHOPS]:    t('customerAccount.svcShops'),
    [PHARMACY]: t('customerAccount.svcPharmacy'),
  };
  for (const v of customerStore.enabledVerticals) {
    if (map[v]) opts.push({ id: v, label: map[v] });
  }
  return opts;
});

const fetchMarketplaceOrders = async (vertical = '', page = 1) => {
  if (!customerStore.isAuthenticated) return;
  const isFirstPage = page === 1;
  if (isFirstPage) {
    loadingMarketplaceOrders.value = true;
    marketplaceOrdersError.value = false;
    marketplaceOrdersCurrentPage.value = 1;
  } else {
    loadingMoreMarketplaceOrders.value = true;
  }
  try {
    const params = new URLSearchParams();
    if (vertical) params.set('vertical', vertical);
    if (page > 1) params.set('page', String(page));
    const qs = params.toString();
    const res = await api.get(`/customer/orders/all/${qs ? `?${qs}` : ''}`);
    const incoming = res.data.orders || [];
    if (isFirstPage) {
      marketplaceOrders.value = incoming;
    } else {
      marketplaceOrders.value = [...marketplaceOrders.value, ...incoming];
    }
    marketplaceOrdersHasMore.value = Boolean(res.data.has_more);
    marketplaceOrdersCurrentPage.value = page;
  } catch (err) {
    // A 401 (IsCustomer endpoint) means the session lapsed — re-open sign-in instead
    // of showing a fetch error whose Retry would just 401 again.
    if (handleAuthExpired(err)) return;
    // Otherwise a transient failure: flag it so the tab shows a retryable error rather
    // than a false "no orders yet" (an active customer being told they never ordered).
    if (isFirstPage) {
      marketplaceOrders.value = [];
      marketplaceOrdersError.value = true;
    }
  } finally {
    loadingMarketplaceOrders.value = false;
    loadingMoreMarketplaceOrders.value = false;
  }
};

const loadMoreMarketplaceOrders = () =>
  fetchMarketplaceOrders(selectedVertical.value, marketplaceOrdersCurrentPage.value + 1);

// Retry handler for the cross-restaurant list — re-fetches the currently selected
// vertical (page 1), mirroring the tenant list's @retry="fetchOrders".
const retryMarketplaceOrders = () => fetchMarketplaceOrders(selectedVertical.value);

const selectVertical = (v) => {
  selectedVertical.value = v;
  fetchMarketplaceOrders(v);
};

// ── Wallet spend-by-vertical ──────────────────────────────────────────────────
const walletSpendByVertical = ref({});

// ── Wallet transaction per-vertical filter + receipt sheet ────────────────────
// Selected vertical filter for the wallet tx list (''=all). Server-side ?vertical=.
const walletVertical = ref('');

// Filter chips: "All" + every enabled vertical that a WalletTransaction can carry
// (food/shops/pharmacy from orders, rides/courier from trips). Unlike the orders
// tab, wallet tx DO span rides/courier, so we include them here.
const WALLET_FILTER_OPTIONS = computed(() => {
  const opts = [{ id: '', label: t('customerAccount.svcAll') }];
  const map = {
    [FOOD]:     t('customerAccount.svcFood'),
    [SHOPS]:    t('customerAccount.svcShops'),
    [PHARMACY]: t('customerAccount.svcPharmacy'),
    [RIDES]:    t('customerAccount.svcRides'),
    [COURIER]:  t('customerAccount.svcCourier'),
  };
  for (const v of customerStore.enabledVerticals) {
    if (map[v]) opts.push({ id: v, label: map[v] });
  }
  return opts;
});

const selectWalletVertical = (v) => {
  if (walletVertical.value === v) return;
  walletVertical.value = v;
  fetchWallet();
};

// Group the (already date-sorted, newest-first) tx list into Today / Yesterday /
// month buckets so a long history reads as a dated ledger rather than a flat wall.
const walletTransactionGroups = computed(() =>
  groupWalletTransactionsByDate(walletTransactions.value, {
    t: (k) => t(k === 'today' ? 'customerAccount.walletGroupToday' : 'customerAccount.walletGroupYesterday'),
    formatMonth: (d) => {
      try {
        return new Intl.DateTimeFormat(currentLocale.value, { month: 'long', year: 'numeric' }).format(d);
      } catch { return `${d.getFullYear()}-${d.getMonth()}`; }
    },
  }),
);

// Receipt / detail sheet — the tapped transaction (or null when closed).
const walletReceipt = ref(null);

// Heavy30-A: both receipt sheets were aria-modal with no trap/Escape —
// Tab walked the account page behind them, focus never returned.
const walletReceiptDialogRef = ref(null);
const receiptDialogRef = ref(null);
useFocusTrap(walletReceiptDialogRef, walletReceipt, { onEscape: () => { walletReceipt.value = null; } });
useFocusTrap(receiptDialogRef, receiptOrder, { onEscape: () => { receiptOrder.value = null; } });
const openWalletReceipt = (tx) => { walletReceipt.value = tx; };

const formatDateTime = (iso) => {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat(currentLocale.value, {
      month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit',
    }).format(new Date(iso));
  } catch { return iso; }
};

// ── Per-service notification preferences ─────────────────────────────────────
const serviceProfiles = ref({});
const loadingServiceProfiles = ref(false);
const serviceProfilesError = ref(false);
const serviceProfilesOpen = ref(false);
const savingServiceProfile = ref(''); // vertical currently being saved

const VERTICAL_SVC_LABELS = computed(() => ({
  [FOOD]:     t('customerAccount.svcFood'),
  [SHOPS]:    t('customerAccount.svcShops'),
  [PHARMACY]: t('customerAccount.svcPharmacy'),
  [RIDES]:    t('customerAccount.svcRides'),
  [COURIER]:  t('customerAccount.svcCourier'),
}));

const fetchServiceProfiles = async () => {
  if (!customerStore.isAuthenticated) return;
  loadingServiceProfiles.value = true;
  serviceProfilesError.value = false;
  try {
    const res = await api.get('/customer/service-profiles/');
    serviceProfiles.value = res.data.service_profiles || {};
  } catch {
    serviceProfilesError.value = true;
  } finally {
    loadingServiceProfiles.value = false;
  }
};

const saveServicePref = async (vertical, field, value) => {
  if (savingServiceProfile.value) return;
  savingServiceProfile.value = vertical;
  // Optimistic update
  if (serviceProfiles.value[vertical]) {
    serviceProfiles.value[vertical][field] = value;
  }
  try {
    const res = await api.patch('/customer/service-profiles/', { vertical, [field]: value });
    if (serviceProfiles.value[vertical]) {
      serviceProfiles.value[vertical].notify_updates = res.data.notify_updates;
      serviceProfiles.value[vertical].notify_promotions = res.data.notify_promotions;
    }
  } catch (err) {
    // Revert optimistic update on failure
    if (serviceProfiles.value[vertical]) {
      serviceProfiles.value[vertical][field] = !value;
    }
    if (handleAuthExpired(err)) return;
    toast.show(t('customerAccount.prefSaveFailed'), 'error');
  } finally {
    savingServiceProfile.value = '';
  }
};

const fetchReservations = async () => {
  if (!customerStore.isAuthenticated) return;
  loadingReservations.value = true;
  reservationsError.value = false;
  try {
    const res = await api.get('/customer/reservations/');
    apiReservations.value = res.data.reservations || [];
  } catch {
    reservationsError.value = true;
  } finally {
    loadingReservations.value = false;
  }
};

// Re-order a marketplace order: pre-fill the restaurant's menu cart and navigate there.
// (Distinct from reorder() above, which uses the hostname-scoped cart for tenant orders.)
const reorderMarketplace = (order) => {
  router.push({
    name: 'marketplace-menu',
    params: { slug: order.restaurant_slug },
    state: { reorderItems: order.items_snapshot || [] },
  });
};

const saveName = async () => {
  const trimmed = editableName.value.trim();
  if (!trimmed) return;
  savingName.value = true;
  try {
    const res = await api.patch('/customer/profile/', { name: trimmed });
    customerStore.setCustomer(res.data.customer);
  } catch (err) {
    if (handleAuthExpired(err)) return;
    editableName.value = customerStore.customer?.name || '';
    toast.show(t('customerAccount.saveNameFailed'), 'error');
  } finally {
    savingName.value = false;
  }
};

const savingPrefs = ref(false);
const savePref = async (field, value) => {
  if (savingPrefs.value) return;
  savingPrefs.value = true;
  try {
    const res = await api.patch('/customer/profile/', { [field]: value });
    customerStore.setCustomer(res.data.customer);
  } catch (err) {
    if (handleAuthExpired(err)) return;
    toast.show(t('customerAccount.prefSaveFailed'), 'error');
  } finally {
    savingPrefs.value = false;
  }
};

const setLocale = async (code) => {
  if (savingLocale.value || code === selectedLocale.value) return;
  savingLocale.value = true;
  try {
    const res = await api.patch('/customer/profile/', { locale: code });
    customerStore.setCustomer(res.data.customer);
    selectedLocale.value = code;
    localeConfigured.value = true;
    if (customerStore.customer?.id) {
      // Heavy35-A: a storage throw here used to report the locale save as
      // failed after it had already succeeded server-side.
      try { localStorage.setItem(`locale_set_${customerStore.customer.id}`, '1'); } catch { /* best-effort */ }
    }
    toast.show(t('customerAccount.localeSaved'), 'success');
  } catch (err) {
    if (handleAuthExpired(err)) return;
    toast.show(t('customerAccount.localeSaveFailed'), 'error');
  } finally {
    savingLocale.value = false;
  }
};

const handleLogout = async () => {
  await customerStore.logout();
  apiOrders.value = [];
  apiReservations.value = [];
  for (const k in reviewDrafts) delete reviewDrafts[k];
  for (const k in reviewHover)  delete reviewHover[k];
  walletTransactions.value = [];
  // Reset every per-customer dataset so a logout→login on a shared device (family
  // phone / restaurant tablet) can't show the previous customer's data. These were
  // NOT cleared before, and fetchLoyaltyHistory's `if (loyaltyHistory.value) return`
  // guard made the history sticky, so customer B saw A's saved addresses + loyalty.
  savedAddresses.value = [];
  loyaltyHistory.value = null;
  loyaltyConfig.value = null;
  marketplaceOrders.value = [];
  serviceProfiles.value = {};
  walletSpendByVertical.value = {};
  p2pEnabled.value = false;
  editableName.value = '';
  selectedLocale.value = 'en';
  localeConfigured.value = false;
  showEmailInput.value = false;
  emailError.value = '';
  lastRide.value = null;
  lastRideChecked.value = false;
  activeTab.value = 'overview';
};

// ── Privacy & data export ─────────────────────────────────────────────────────
const exportingData = ref(false);
const requestingErasure = ref(false);
const erasureConfirmVisible = ref(false);
const erasureBlockedMsg = ref('');

const downloadMyData = async () => {
  if (exportingData.value) return;
  exportingData.value = true;
  try {
    const resp = await fetch('/api/customer/my-data/', { credentials: 'same-origin' });
    if (!resp.ok) throw new Error('export-failed');
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'kepoli-data-export.json';
    a.click();
    URL.revokeObjectURL(url);
  } catch {
    toast.show(t('customerAccount.privacyExportFailed'), 'error');
  } finally {
    exportingData.value = false;
  }
};

const requestErasure = async () => {
  if (requestingErasure.value) return;
  requestingErasure.value = true;
  erasureBlockedMsg.value = '';
  try {
    await api.post('/customer/request-erasure/');
    await customerStore.logout();
    toast.show(t('customerAccount.privacyDeleteDone'), 'success');
    router.push({ name: 'home' });
  } catch (err) {
    if (handleAuthExpired(err)) return;
    if (err?.response?.status === 409) {
      // C-06: the 409 guard-rail `errors` are raw backend English strings -- never
      // join them into the UI. The extractor maps a known backend `code` (none is
      // sent here yet) and otherwise shows the localized blocked message.
      erasureBlockedMsg.value = extractApiErrorMessage(err, t('customerAccount.privacyDeleteBlocked'));
      erasureConfirmVisible.value = false;
    } else {
      toast.show(t('customerAccount.privacyDeleteFailed'), 'error');
    }
  } finally {
    requestingErasure.value = false;
    erasureConfirmVisible.value = false;
  }
};

const onAuthenticated = (customer) => {
  customerStore.setCustomer(customer);
  // Wave D-B: session-expiry return (e.g. driver phone-OTP re-auth) — go
  // back to the preserved in-app path instead of stranding on /account.
  const _next = route.query.next;
  if (typeof _next === 'string' && _next.startsWith('/') && !_next.startsWith('//')) {
    showAuthModal.value = false;
    router.push(_next);
    return;
  }
  editableName.value = customer?.name || '';
  selectedLocale.value = customer?.locale || 'en';
  localeConfigured.value = !!(customer?.id && (() => { try { return localStorage.getItem(`locale_set_${customer.id}`); } catch { return null; } })());
  fetchOrders();
  fetchMarketplaceOrders();
  fetchReservations();
  fetchWallet();
  fetchLastRide();
  fetchServiceProfiles();
  // Also (re)load the freshly signed-in customer's addresses + loyalty config —
  // omitting these left them showing the previous session's data (or empty, so the
  // redeem card falsely read "loyalty not active" for the new customer).
  fetchAddresses();
  fetchLoyaltyConfig();
};

const onPhoneAdded = (customer) => {
  customerStore.setCustomer(customer);
  editableName.value = customer?.name || '';
  selectedLocale.value = customer?.locale || 'en';
  showAddPhone.value = false;
};

watch(
  () => customerStore.customer,
  (val) => {
    editableName.value = val?.name || '';
    selectedLocale.value = val?.locale || 'en';
    if (val?.id) localeConfigured.value = !!(() => { try { return localStorage.getItem(`locale_set_${val.id}`); } catch { return null; } })();
    editableBirthday.value = val?.birthday || '';
  },
  { immediate: true }
);

// Wave K F-08: load the recent-top-ups list when the Wallet tab becomes active.
watch(activeTab, (tab) => {
  if (tab === 'wallet') fetchTopUpAttempts();
});

onMounted(async () => {
  await customerStore.fetchCustomer();
  // Wave D-B: expired-session return (driver phone OTP) opens sign-in at once.
  if (!customerStore.isAuthenticated && (route.query.expired || route.query.auth === 'phone')) {
    showAuthModal.value = true;
  }
  if (customerStore.isAuthenticated) {
    fetchOrders();
    fetchMarketplaceOrders();
    fetchReservations();
    fetchWallet();
    if (activeTab.value === 'wallet') fetchTopUpAttempts();
    fetchLoyaltyConfig();
    fetchAddresses();
    pushCheckEnabled();
    fetchLastRide();
    fetchServiceProfiles();
  }
  // WALLET-2: Stripe's webhook can land after the first balance fetch — re-check
  // once a few seconds after a success return so a slow webhook still shows up
  // without the customer having to tap anything.
  if (route.query.topup === 'success') {
    topUpRecheckTimer = setTimeout(() => fetchWallet(), TOP_UP_RECHECK_MS);
    // Wave I: when Stripe carried the session id back, poll the status
    // endpoint so the banner can confirm the credit from the ledger.
    if (route.query.session_id) checkTopUpStatus();
  }
});

onUnmounted(() => {
  if (topUpRecheckTimer) clearTimeout(topUpRecheckTimer);
  if (topUpStatusTimer) clearTimeout(topUpStatusTimer);
  if (topUpCooldownTimer) clearTimeout(topUpCooldownTimer);
  // N-01: cancel an in-flight status poll so it cannot call fetchWallet()
  // on an unmounted component.
  if (topUpStatusAbort) topUpStatusAbort.abort();
});
</script>

<style scoped>
.ui-expand-enter-active,
.ui-expand-leave-active {
  transition: opacity 0.2s ease, max-height 0.25s ease;
  overflow: hidden;
  max-height: 600px;
}
.ui-expand-enter-from,
.ui-expand-leave-to {
  opacity: 0;
  max-height: 0;
}
@media (prefers-reduced-motion: reduce) {
  .ui-expand-enter-active,
  .ui-expand-leave-active {
    transition: none;
  }
}
</style>
