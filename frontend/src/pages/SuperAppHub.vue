<template>
  <div class="space-y-10 px-4 py-10 md:space-y-14 md:py-14">

    <!-- ── IDENTITY HERO ─────────────────────────────────────────────────── -->
    <div class="ui-hero-stage ui-reveal">
      <div class="pointer-events-none absolute -right-16 -top-16 h-72 w-72 rounded-full bg-amber-400/12 blur-3xl" aria-hidden="true"></div>
      <div class="pointer-events-none absolute -left-16 bottom-0 h-72 w-72 rounded-full bg-teal-400/14 blur-3xl" aria-hidden="true"></div>
      <div class="relative p-6 sm:p-8 md:p-12">
        <div class="max-w-2xl space-y-5">
          <div class="ui-chip-strong w-fit">
            <span class="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true"></span>
            {{ t('superAppHub.heroKicker') }}
          </div>
          <h1 class="ui-display text-4xl font-bold leading-[1.1] tracking-tight text-white md:text-5xl lg:text-6xl">
            {{ t('superAppHub.heroTitle', { platform: platformName }) }}
          </h1>
          <p class="text-base leading-relaxed text-slate-300 md:text-lg">
            {{ t('superAppHub.heroSubtitle') }}
          </p>

          <!-- Contextual greeting — only when signed in. -->
          <p v-if="customerStore.isAuthenticated" class="text-base font-semibold text-white md:text-lg">
            {{ greeting }}
          </p>

          <!-- Role switcher — Order / Drive / Manage for identities that hold them. -->
          <RoleSwitcher v-if="customerStore.isAuthenticated" current="order" class="w-fit" />

          <!-- AUTH state -->
          <div class="flex flex-wrap items-center gap-3 pt-1">
            <template v-if="customerStore.isAuthenticated">
              <RouterLink
                :to="{ name: 'customer-account' }"
                class="ui-btn-primary ui-touch-target inline-flex items-center gap-2"
              >
                <AppIcon name="user" class="h-4 w-4" aria-hidden="true" />
                {{ t('superAppHub.signInGreeting', { name: customerStore.displayName }) }}
              </RouterLink>
            </template>
            <template v-else>
              <button
                type="button"
                class="ui-btn-primary ui-touch-target inline-flex items-center gap-2"
                @click="showAuthModal = true"
              >
                <AppIcon name="key" class="h-4 w-4" aria-hidden="true" />
                {{ t('superAppHub.signInCta') }}
              </button>
            </template>
          </div>

          <!-- Low-key partner link -->
          <p class="text-sm text-slate-500">
            <RouterLink
              :to="{ name: 'business' }"
              class="ui-top-link inline-flex items-center gap-1.5"
            >
              <AppIcon name="settings" class="h-3.5 w-3.5" aria-hidden="true" />
              {{ t('superAppHub.partnerLink') }}
            </RouterLink>
          </p>
        </div>
      </div>
    </div>

    <!-- ── Push notification soft-prompt (authenticated, not yet subscribed) ── -->
    <div
      v-if="customerStore.isAuthenticated && pushSupported && pushPermission !== 'denied' && !pushSubscribed && !pushBannerDismissed"
      class="flex items-center gap-3 rounded-2xl border border-sky-500/20 bg-sky-500/6 px-4 py-3"
      role="status"
    >
      <AppIcon name="bell" class="h-5 w-5 shrink-0 text-sky-300" aria-hidden="true" />
      <p class="flex-1 text-xs text-sky-200">{{ t('superAppHub.pushPrompt') }}</p>
      <div class="flex shrink-0 items-center gap-2">
        <button
          type="button"
          class="rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-200 transition-colors hover:border-sky-400 focus-visible:outline-none"
          :disabled="pushLoading"
          @click="subscribePush"
        >{{ t('superAppHub.pushEnable') }}</button>
        <button
          type="button"
          class="rounded-lg px-2 py-1.5 text-xs text-slate-500 hover:text-slate-300 focus-visible:outline-none"
          :aria-label="t('common.dismiss')"
          @click="dismissPushBanner"
        ><AppIcon name="close" class="h-3.5 w-3.5" aria-hidden="true" /></button>
      </div>
    </div>

    <!-- ── LOADING SKELETONS — while the activity sources load (A-28) ─────── -->
    <div v-if="customerStore.isAuthenticated && activityLoading" class="space-y-3" aria-hidden="true">
      <div class="h-24 animate-pulse rounded-2xl bg-slate-800/50" />
      <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <div v-for="i in 6" :key="i" class="h-32 animate-pulse rounded-2xl bg-slate-800/50" />
      </div>
    </div>

    <!-- ── RESUME RAIL — "Continue where you left off" ──────────────────── -->
    <section
      v-if="customerStore.isAuthenticated && hasResumable"
      aria-labelledby="resume-heading"
      class="ui-reveal space-y-3"
    >
      <div class="flex items-baseline justify-between gap-3">
        <h2 id="resume-heading" class="ui-kicker">{{ t('superAppHub.resumeTitle') }}</h2>
        <RouterLink
          v-if="hasMoreResumeCards"
          :to="{ name: 'customer-account' }"
          class="ui-top-link shrink-0 text-xs font-semibold"
        >{{ t('superAppHub.resumeViewAll') }}</RouterLink>
      </div>
      <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <RouterLink
          v-for="card in resumeCards"
          :key="card.key"
          :to="card.to"
          class="ui-glass ui-press flex items-center gap-3.5 p-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
        >
          <div
            class="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl"
            :class="ACCENT_CLASSES[card.accent]?.tile ?? 'border border-slate-600/40 bg-slate-700/20'"
            aria-hidden="true"
          ><AppIcon :name="card.icon" class="h-5 w-5" aria-hidden="true" /></div>
          <div class="min-w-0 flex-1">
            <p class="truncate text-sm font-semibold text-white">{{ card.title }}</p>
            <p class="truncate text-xs text-slate-400">{{ card.subtitle }}</p>
          </div>
          <AppIcon name="arrowRight" class="h-4 w-4 shrink-0 text-slate-500 rtl:scale-x-[-1]" aria-hidden="true" />
        </RouterLink>
      </div>
    </section>

    <!-- ── RESUME LOAD ERROR — per-rail error + retry (A-28) ─────────────── -->
    <section
      v-if="customerStore.isAuthenticated && activityErrors.active && !activityLoading"
      aria-labelledby="resume-error-heading"
      class="ui-reveal"
    >
      <h2 id="resume-error-heading" class="sr-only">{{ t('superAppHub.resumeTitle') }}</h2>
      <div class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <p class="flex-1 text-sm text-red-300">{{ t('superAppHub.resumeLoadFailed') }}</p>
        <button
          type="button"
          class="shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 hover:bg-red-500/10 ui-press disabled:opacity-50"
          :disabled="activityLoading"
          @click="retryActivity"
        >{{ t('common.retry') }}</button>
      </div>
    </section>

    <!-- ── ORDER AGAIN RAIL — recent restaurants from completed orders ──── -->
    <section
      v-if="customerStore.isAuthenticated && recentRestaurants.length"
      aria-labelledby="reorder-heading"
      class="ui-reveal space-y-3"
    >
      <h2 id="reorder-heading" class="ui-kicker">{{ t('superAppHub.orderAgainTitle') }}</h2>
      <div class="flex gap-2.5 overflow-x-auto pb-1">
        <RouterLink
          v-for="r in recentRestaurants"
          :key="r.restaurant_slug"
          :to="{ name: 'marketplace-menu', params: { slug: r.restaurant_slug } }"
          class="ui-press flex shrink-0 flex-col items-start gap-1 rounded-2xl border border-slate-700/40 bg-slate-800/50 p-3.5 transition hover:bg-slate-700/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
          style="min-width: 140px; max-width: 180px"
        >
          <span class="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-700/60" aria-hidden="true"><AppIcon name="food" class="h-5 w-5 text-slate-300" aria-hidden="true" /></span>
          <p class="mt-0.5 line-clamp-2 text-sm font-semibold leading-snug text-white">{{ r.restaurant_name }}</p>
          <p class="text-[10px] text-slate-500">{{ t('superAppHub.orderAgainCta') }}</p>
        </RouterLink>
      </div>
    </section>

    <!-- ── ORDER AGAIN LOAD ERROR — per-rail error + retry (A-28) ────────── -->
    <section
      v-if="customerStore.isAuthenticated && recentRestaurantsError && !recentRestaurants.length"
      aria-labelledby="reorder-error-heading"
      class="ui-reveal"
    >
      <h2 id="reorder-error-heading" class="sr-only">{{ t('superAppHub.orderAgainTitle') }}</h2>
      <div class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <p class="flex-1 text-sm text-red-300">{{ t('superAppHub.orderAgainLoadFailed') }}</p>
        <button
          type="button"
          class="shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 hover:bg-red-500/10 ui-press disabled:opacity-50"
          :disabled="recentRestaurantsLoading"
          :aria-busy="recentRestaurantsLoading"
          @click="fetchRecentRestaurants"
        >{{ t('common.retry') }}</button>
      </div>
    </section>

    <!-- ── MY BUSINESSES — ordered-from + followed, with a follow toggle ──── -->
    <section
      v-if="customerStore.isAuthenticated && myBusinesses.length"
      aria-labelledby="my-businesses-heading"
      class="ui-reveal space-y-3"
    >
      <h2 id="my-businesses-heading" class="ui-kicker">{{ t('superAppHub.myBusinessesTitle') }}</h2>
      <div class="flex gap-2.5 overflow-x-auto pb-1">
        <div
          v-for="b in myBusinesses"
          :key="b.tenant_id"
          class="relative flex shrink-0 flex-col items-start gap-1 rounded-2xl border border-slate-700/40 bg-slate-800/50 p-3.5"
          style="min-width: 150px; max-width: 190px"
        >
          <RouterLink
            :to="{ name: 'marketplace-menu', params: { slug: b.restaurant_slug } }"
            class="ui-press flex flex-col items-start gap-1 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
          >
            <span class="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-700/60" aria-hidden="true"><AppIcon name="food" class="h-5 w-5 text-slate-300" aria-hidden="true" /></span>
            <p class="mt-0.5 line-clamp-2 pe-6 text-sm font-semibold leading-snug text-white">{{ b.restaurant_name }}</p>
            <p class="text-[10px] text-slate-500">
              {{ b.order_count ? t('superAppHub.myBusinessesOrders', { count: b.order_count }) : t('superAppHub.myBusinessesFollowing') }}
            </p>
          </RouterLink>
          <button
            type="button"
            class="absolute end-2 top-2 rounded-full p-1.5 transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 disabled:opacity-50"
            :class="b.is_favorite ? 'text-rose-400 hover:text-rose-300' : 'text-slate-500 hover:text-slate-300'"
            :aria-pressed="b.is_favorite"
            :aria-label="b.is_favorite ? t('superAppHub.unfollowAria', { name: b.restaurant_name }) : t('superAppHub.followAria', { name: b.restaurant_name })"
            :disabled="followBusy.has(b.tenant_id)"
            @click="toggleFollow(b)"
          >
            <svg viewBox="0 0 20 20" :fill="b.is_favorite ? 'currentColor' : 'none'" stroke="currentColor" stroke-width="1.6" class="h-4 w-4" aria-hidden="true">
              <path d="M10 16.6l-1.1-1C4.98 12.03 3 10.2 3 8a3 3 0 015.5-1.65L10 8l1.5-1.65A3 3 0 0117 8c0 2.2-1.98 4.03-5.9 7.6l-1.1 1z"/>
            </svg>
          </button>
        </div>
      </div>
    </section>

    <!-- ── MY BUSINESSES LOAD ERROR — per-rail error + retry (A-28) ──────── -->
    <section
      v-if="customerStore.isAuthenticated && myBusinessesError && !myBusinesses.length"
      aria-labelledby="my-businesses-error-heading"
      class="ui-reveal"
    >
      <h2 id="my-businesses-error-heading" class="sr-only">{{ t('superAppHub.myBusinessesTitle') }}</h2>
      <div class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <p class="flex-1 text-sm text-red-300">{{ t('superAppHub.businessesLoadFailed') }}</p>
        <button
          type="button"
          class="shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 hover:bg-red-500/10 ui-press disabled:opacity-50"
          :disabled="myBusinessesLoading"
          :aria-busy="myBusinessesLoading"
          @click="fetchMyBusinesses"
        >{{ t('common.retry') }}</button>
      </div>
    </section>

    <!-- ── SERVICE LAUNCHER GRID ─────────────────────────────────────────── -->
    <section aria-labelledby="services-heading">
      <h2 id="services-heading" class="sr-only">{{ t('home.verticalsTitle') }}</h2>
      <div
        v-if="activityErrors.services && !activityLoading"
        class="mb-3 flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5"
        role="alert"
      >
        <p class="flex-1 text-sm text-red-300">{{ t('superAppHub.servicesLoadFailed') }}</p>
        <button
          type="button"
          class="shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 hover:bg-red-500/10 ui-press disabled:opacity-50"
          :disabled="activityLoading"
          @click="retryActivity"
        >{{ t('common.retry') }}</button>
      </div>
      <div v-if="!activityLoading" class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <template v-for="(svc, idx) in services" :key="svc.id">
          <component
            :is="svc.status === 'live' ? 'RouterLink' : 'div'"
            v-bind="svc.status === 'live' ? { to: serviceRoute(svc) } : {}"
            class="ui-glass ui-reveal flex flex-col gap-4 p-5 md:p-6 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
            :class="svc.status === 'coming_soon' ? 'cursor-default opacity-60' : 'ui-press cursor-pointer'"
            :style="{ '--ui-delay': (idx * 56) + 'ms' }"
            :aria-disabled="svc.status === 'coming_soon' ? 'true' : undefined"
          >
            <!-- Icon tile -->
            <div
              class="flex h-12 w-12 items-center justify-center rounded-2xl"
              :class="ACCENT_CLASSES[svc.accent]?.tile ?? 'border border-slate-600/40 bg-slate-700/20'"
              aria-hidden="true"
            ><AppIcon :name="svc.icon" class="h-6 w-6" aria-hidden="true" /></div>

            <!-- Text -->
            <div class="flex-1 space-y-1.5">
              <div class="flex items-center gap-2">
                <p class="text-sm font-semibold text-white">{{ t('services.' + svc.id + 'Title') }}</p>
                <span
                  v-if="svc.status === 'coming_soon'"
                  class="rounded-full border border-slate-600/60 bg-slate-800/60 px-2 py-0.5 text-[10px] font-medium text-slate-400"
                >{{ t('services.comingSoon') }}</span>
                <span
                  v-else-if="(serviceActivity[svc.id]?.count || 0) > 0"
                  class="rounded-full border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 px-2 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--color-secondary)]"
                >
                  <span aria-hidden="true">{{ serviceActivity[svc.id].count }}</span>
                  <span class="sr-only">{{ t('superAppHub.serviceActiveCount', { count: serviceActivity[svc.id].count }) }}</span>
                </span>
              </div>
              <p class="text-sm leading-relaxed text-slate-400">{{ t('services.' + svc.id + 'Desc') }}</p>
            </div>

            <!-- CTA pill — live only -->
            <span
              v-if="svc.status === 'live'"
              class="inline-flex w-fit items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-xs font-semibold transition-colors"
              :class="ACCENT_CLASSES[svc.accent]?.pill ?? 'border-slate-500/40 bg-slate-500/8 text-slate-300'"
              aria-hidden="true"
            >
              {{ t('home.verticalCta') }}
              <AppIcon name="arrowRight" class="h-3 w-3 rtl:scale-x-[-1]" aria-hidden="true" />
            </span>
          </component>
        </template>
      </div>
    </section>

    <!-- ── PARTNER / OPEN YOUR BUSINESS CTA ────────────────────────────── -->
    <!-- Distinct B2B invite — not a service tile, styled as an editorial strip
         so it reads separately from the consumer grid above. -->
    <section aria-labelledby="partner-strip-heading" class="ui-reveal">
      <div class="ui-glass relative overflow-hidden rounded-3xl p-6 sm:p-8">
        <!-- Subtle background accent -->
        <div class="pointer-events-none absolute -right-12 -top-12 h-48 w-48 rounded-full bg-violet-400/10 blur-3xl" aria-hidden="true"></div>
        <div class="pointer-events-none absolute -bottom-8 -left-8 h-36 w-36 rounded-full bg-sky-400/8 blur-2xl" aria-hidden="true"></div>

        <div class="relative flex flex-col gap-4 sm:flex-row sm:items-center sm:gap-6">
          <!-- Icon -->
          <div class="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl border border-violet-500/30 bg-violet-500/10" aria-hidden="true">
            <AppIcon name="shop" class="h-7 w-7 text-violet-300" aria-hidden="true" />
          </div>

          <!-- Text -->
          <div class="min-w-0 flex-1 space-y-1">
            <p id="partner-strip-heading" class="ui-kicker text-violet-400">{{ t('superAppHub.partnerKicker') }}</p>
            <h2 class="text-base font-semibold text-white sm:text-lg">{{ t('superAppHub.partnerTitle') }}</h2>
            <p class="text-sm leading-relaxed text-slate-400">{{ t('superAppHub.partnerBody') }}</p>
          </div>

          <!-- CTA -->
          <RouterLink
            :to="{ name: 'lead' }"
            class="ui-touch-target inline-flex shrink-0 items-center gap-2 rounded-full border border-violet-500/40 bg-violet-500/10 px-5 py-2.5 text-sm font-semibold text-violet-200 transition-colors hover:border-violet-400/70 hover:bg-violet-500/18 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-400/60 focus-visible:ring-offset-1 focus-visible:ring-offset-slate-950 ui-press"
          >
            {{ t('superAppHub.partnerCta') }}
            <AppIcon name="arrowRight" class="h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
          </RouterLink>
        </div>
      </div>
    </section>

    <!-- ── AUTH MODAL ────────────────────────────────────────────────────── -->
    <CustomerAuthModal
      v-if="showAuthModal"
      @close="showAuthModal = false"
      @authenticated="showAuthModal = false"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import { RouterLink } from 'vue-router';
import AppIcon from '../components/AppIcon.vue';
import CustomerAuthModal from '../components/CustomerAuthModal.vue';
import RoleSwitcher from '../components/RoleSwitcher.vue';
import { useI18n } from '../composables/useI18n';
import { useCustomerPush } from '../composables/useCustomerPush';
import { useCustomerActivity } from '../composables/useCustomerActivity';
import { useCustomerStore } from '../stores/customer';
import { useToastStore } from '../stores/toast';
import api from '../lib/api';
import { getServices } from '../lib/services';
import { PLATFORM_NAME } from '../lib/brand';

const { t } = useI18n();
const customerStore = useCustomerStore();
const toast = useToastStore();
const showAuthModal = ref(false);
const platformName = PLATFORM_NAME;

// Shared activity aggregator — powers the per-service grid state, the usage-sorted
// ordering, and the "Continue where you left off" resume rail.
const {
  serviceActivity,
  activeItems,
  topVerticals,
  hasResumable,
  loading: activityLoading,
  errors: activityErrors,
  load: loadActivity,
  reset: resetActivity,
} = useCustomerActivity();

// A-28: retry the activity sources (force reload — a total failure never marks
// loaded, so this is also the recovery path for a fully failed first load).
const retryActivity = () => loadActivity({ force: true });

// ── Push notification soft prompt ────────────────────────────────────────────
const {
  supported: pushSupported,
  permission: pushPermission,
  subscribed: pushSubscribed,
  loading: pushLoading,
  subscribe: subscribePush,
  autoRestore: pushAutoRestore,
} = useCustomerPush();
// A-30: the push-banner dismissal persists across visits (localStorage +
// 7-day expiry) instead of living only for the current page session.
const PUSH_BANNER_DISMISS_KEY = 'rostoy:push-banner-dismissed';
const PUSH_BANNER_DISMISS_TTL_MS = 7 * 24 * 60 * 60 * 1000; // 7 days
const readPushBannerDismissed = () => {
  try {
    const raw = localStorage.getItem(PUSH_BANNER_DISMISS_KEY);
    if (!raw) return false;
    const dismissedAt = Number(raw);
    if (!Number.isFinite(dismissedAt)) return false;
    return Date.now() - dismissedAt < PUSH_BANNER_DISMISS_TTL_MS;
  } catch {
    return false; // storage unavailable (private mode) — show the banner
  }
};
const pushBannerDismissed = ref(readPushBannerDismissed());
const dismissPushBanner = () => {
  pushBannerDismissed.value = true;
  try {
    localStorage.setItem(PUSH_BANNER_DISMISS_KEY, String(Date.now()));
  } catch {
    /* storage unavailable — the dismissal stays session-only */
  }
};

// Status-adjust the service grid by the platform's enabled_verticals (P0), then
// float the verticals the customer actually uses to the top (usage order desc),
// keeping the definition order as a stable secondary sort for the rest.
const services = computed(() => {
  const list = getServices(customerStore.platform?.enabled_verticals);
  const order = topVerticals.value;
  if (!order.length) return list;
  const rank = new Map(order.map((id, i) => [id, i]));
  return [...list]
    .map((svc, i) => ({ svc, i }))
    .sort((a, b) => {
      const ra = rank.has(a.svc.id) ? rank.get(a.svc.id) : Number.MAX_SAFE_INTEGER;
      const rb = rank.has(b.svc.id) ? rank.get(b.svc.id) : Number.MAX_SAFE_INTEGER;
      return ra !== rb ? ra - rb : a.i - b.i;
    })
    .map((x) => x.svc);
});

// ── Contextual greeting ─────────────────────────────────────────────────────
// Time-of-day greeting using the signed-in customer's display name.
const greeting = computed(() => {
  const h = new Date().getHours();
  const slot = h < 12 ? 'greetingMorning' : h < 18 ? 'greetingAfternoon' : 'greetingEvening';
  return t('superAppHub.' + slot, { name: customerStore.displayName });
});

// ── Resume rail cards ───────────────────────────────────────────────────────
// Build a small ordered list of resumable cards (active order(s), ride, package).
const RIDE_ACTIVE_LABEL = {
  scheduled: 'tripSchedule.statusScheduled',
  searching: 'adminRides.statusSearching',
  accepted: 'adminRides.statusAccepted',
  arrived: 'adminRides.statusArrived',
  in_progress: 'adminRides.statusInProgress',
};
const rideStatusLabel = (s) => (RIDE_ACTIVE_LABEL[s] ? t(RIDE_ACTIVE_LABEL[s]) : s);

const resumeAllCards = computed(() => {
  const cards = [];
  for (const o of activeItems.value.orders || []) {
    cards.push({
      key: 'order-' + o.order_number,
      kind: 'order',
      icon: 'food',
      accent: 'amber',
      title: t('superAppHub.resumeOrderTitle', { name: o.restaurant_name || '' }),
      subtitle: t('superAppHub.resumeOrderSub', { number: o.order_number }),
      to: o.restaurant_slug
        ? { name: 'marketplace-order-status', params: { slug: o.restaurant_slug, orderNumber: o.order_number } }
        : { name: 'order-status', params: { orderNumber: o.order_number } },
    });
  }
  const ride = activeItems.value.ride;
  if (ride) {
    cards.push({
      key: 'ride-' + ride.id,
      kind: 'ride',
      icon: 'taxi',
      accent: 'emerald',
      title: t('superAppHub.resumeRideTitle'),
      subtitle: ride.dropoff_address || rideStatusLabel(ride.status),
      to: { name: 'ride' },
    });
  }
  const pkg = activeItems.value.package;
  if (pkg) {
    cards.push({
      key: 'pkg-' + pkg.id,
      kind: 'package',
      icon: 'package',
      accent: 'sky',
      title: t('superAppHub.resumePackageTitle'),
      subtitle: pkg.dropoff_address || rideStatusLabel(pkg.status),
      to: { name: 'send-package' },
    });
  }
  return cards;
});

// A-32: the rail shows the first 3 cards; the "view all" link in the section
// header covers the rest instead of silently hiding them.
const resumeCards = computed(() => resumeAllCards.value.slice(0, 3));
const hasMoreResumeCards = computed(() => resumeAllCards.value.length > resumeCards.value.length);

const recentRestaurants = ref([]);
const recentRestaurantsError = ref(false);
const recentRestaurantsLoading = ref(false);
// Heavy58-A: retry had no busy lock or sequence guard — the error (and
// its retry button) vanished at click, a queued second activation
// double-fired, and a stale response could overwrite the newer rail or
// land under the next customer after an identity switch. The error
// stays visible (retry disabled) while a retry flies.
let recentSeq = 0;

const fetchRecentRestaurants = async () => {
  if (recentRestaurantsLoading.value) return;
  const seq = ++recentSeq;
  recentRestaurantsLoading.value = true;
  try {
    // A-28: the "Order again" rail used to fail silently (empty rail, no retry).
    const { data } = await api.get('/customer/orders/all/?page=1');
    if (seq !== recentSeq) return;
    const seen = new Set();
    recentRestaurants.value = (data.orders || [])
      .filter((o) => o.restaurant_slug && o.status === 'completed' && !seen.has(o.restaurant_slug) && seen.add(o.restaurant_slug))
      .slice(0, 3);
    recentRestaurantsError.value = false;
  } catch {
    if (seq !== recentSeq) return;
    recentRestaurantsError.value = true;
  } finally {
    if (seq === recentSeq) recentRestaurantsLoading.value = false;
  }
};

// ── My businesses (flywheel) — ordered-from + explicitly followed ─────────────
const myBusinesses = ref([]);
const myBusinessesError = ref(false);
const myBusinessesLoading = ref(false);
let businessesSeq = 0;

const fetchMyBusinesses = async () => {
  if (myBusinessesLoading.value) return;
  const seq = ++businessesSeq;
  myBusinessesLoading.value = true;
  try {
    // A-28: same as the "Order again" rail — surface the failure with a retry.
    const { data } = await api.get('/customer/businesses/');
    if (seq !== businessesSeq) return;
    myBusinesses.value = data.businesses || [];
    myBusinessesError.value = false;
  } catch {
    if (seq !== businessesSeq) return;
    myBusinessesError.value = true;
  } finally {
    if (seq === businessesSeq) myBusinessesLoading.value = false;
  }
};
const followBusy = ref(new Set());
const toggleFollow = async (b) => {
  if (followBusy.value.has(b.tenant_id)) return;
  followBusy.value = new Set(followBusy.value).add(b.tenant_id);
  const next = !b.is_favorite;
  try {
    if (next) {
      await api.post('/customer/businesses/follow/', { restaurant: b.restaurant_slug });
    } else {
      await api.delete('/customer/businesses/follow/', { params: { restaurant: b.restaurant_slug } });
    }
    b.is_favorite = next;
  } catch (err) {
    // A-33: leave the toggle state unchanged on failure, but tell the user
    // the tap did nothing instead of failing silently.
    toast.show(err?.response?.data?.detail || t('superAppHub.followFailed'), 'error');
  }
  finally {
    const s = new Set(followBusy.value);
    s.delete(b.tenant_id);
    followBusy.value = s;
  }
};

// Heavy58-A: rails were loaded once on mount for whoever was signed in
// then — signing in from the hub modal never loaded them, and a
// sign-out/identity switch left the previous customer's rails (and
// their in-flight responses) to land under the next customer. Sync on
// identity: clear + invalidate everything, then load for the new id.
let railsIdentity; // undefined = not synced yet
const loadRails = async () => {
  await loadActivity();
  pushAutoRestore();
  // Fetch recent cross-restaurant order history to surface "Order again" shortcuts.
  await fetchRecentRestaurants();
  // "My businesses" — the durable relationship rail (ordered-from + explicitly followed).
  await fetchMyBusinesses();
};
const syncRailsIdentity = () => {
  const id = customerStore.customer?.id ?? null;
  if (id === railsIdentity) return;
  railsIdentity = id;
  resetActivity();
  recentSeq += 1;
  recentRestaurants.value = [];
  recentRestaurantsError.value = false;
  recentRestaurantsLoading.value = false;
  businessesSeq += 1;
  myBusinesses.value = [];
  myBusinessesError.value = false;
  myBusinessesLoading.value = false;
  followBusy.value = new Set();
  if (id !== null) loadRails();
};
watch(() => customerStore.customer?.id ?? null, syncRailsIdentity);

onMounted(async () => {
  await customerStore.fetchCustomer();
  syncRailsIdentity();
});

// Full literal Tailwind class strings per accent — never computed by string concat
// so that the Tailwind scanner can reliably detect all classes.
const ACCENT_CLASSES = {
  amber:   { tile: 'border border-amber-500/30 bg-amber-500/10',     pill: 'border-amber-500/40 bg-amber-500/8 text-amber-300 hover:border-amber-500/70 hover:bg-amber-500/15'   },
  indigo:  { tile: 'border border-indigo-500/30 bg-indigo-500/10',   pill: 'border-indigo-500/40 bg-indigo-500/8 text-indigo-300 hover:border-indigo-500/70 hover:bg-indigo-500/15' },
  emerald: { tile: 'border border-emerald-500/30 bg-emerald-500/10', pill: 'border-emerald-500/40 bg-emerald-500/8 text-emerald-300 hover:border-emerald-500/70 hover:bg-emerald-500/15' },
  rose:    { tile: 'border border-rose-500/30 bg-rose-500/10',       pill: 'border-rose-500/40 bg-rose-500/8 text-rose-300 hover:border-rose-500/70 hover:bg-rose-500/15'     },
  sky:     { tile: 'border border-sky-500/30 bg-sky-500/10',         pill: 'border-sky-500/40 bg-sky-500/8 text-sky-300 hover:border-sky-500/70 hover:bg-sky-500/15'       },
  violet:  { tile: 'border border-violet-500/30 bg-violet-500/10',   pill: 'border-violet-500/40 bg-violet-500/8 text-violet-300 hover:border-violet-500/70 hover:bg-violet-500/15' },
};

/**
 * Resolve the router target for a service tile.
 * lens  → marketplace route with ?type= (and ?sub= for pharmacy)
 * route → named route directly
 */
function serviceRoute(svc) {
  if (svc.kind === 'lens') {
    const query = svc.subtype
      ? { type: svc.lens, sub: svc.subtype }
      : { type: svc.lens };
    return { name: 'marketplace', query };
  }
  return { name: svc.routeName };
}
</script>
