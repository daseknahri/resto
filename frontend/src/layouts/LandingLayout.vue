<template>
  <div class="ui-shell">
    <a href="#main-content" class="sr-only focus:not-sr-only focus:absolute focus:start-2 focus:top-2 focus:z-[9999] focus:rounded-lg focus:bg-slate-900 focus:px-4 focus:py-2 focus:text-sm focus:text-white focus:outline-none focus:ring-2 focus:ring-[var(--color-secondary)]">{{ t('common.skipToMain') }}</a>
    <div class="pointer-events-none fixed inset-0 -z-10 overflow-hidden" aria-hidden="true">
      <div class="absolute ltr:-left-32 rtl:-right-32 -top-20 h-72 w-72 rounded-full bg-amber-400/10 blur-3xl"></div>
      <div class="absolute ltr:-right-20 rtl:-left-20 top-10 h-72 w-72 rounded-full bg-teal-400/10 blur-3xl"></div>
    </div>

    <header class="ui-header ui-fade-up relative z-[2000] overflow-visible">
      <div class="mx-auto flex w-full max-w-6xl items-center justify-between gap-2 px-3 py-3 sm:gap-4 sm:px-4">
        <RouterLink to="/" class="ui-touch-target flex min-w-0 items-center gap-3" :aria-label="t('landingLayout.title')">
          <div class="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl text-base font-bold text-slate-950 shadow-lg shadow-black/30" :style="logoStyle" aria-hidden="true">
            {{ brandMonogram }}
          </div>
          <div class="min-w-0" aria-hidden="true">
            <p class="truncate text-xs uppercase tracking-[0.24em] text-slate-400">{{ t("landingLayout.kicker") }}</p>
            <p class="ui-display truncate text-base font-semibold text-slate-100">{{ t("landingLayout.title") }}</p>
          </div>
        </RouterLink>

        <nav class="hidden items-center gap-2 rounded-full border border-slate-800/80 bg-slate-950/65 px-2 py-1.5 shadow-lg shadow-black/20 lg:flex" :aria-label="t('landingLayout.navDesktop')">
          <!-- Consumer-first nav: hub → order → account, then low-key business.
               Account mirrors the mobile bottom-dock's Account entry (#185) so a
               signed-in consumer has quick desktop account access; Contact drops
               from the top bar to keep it at 4 pills (it stays in the footer). -->
          <RouterLink class="ui-pill-nav whitespace-nowrap" to="/" :data-active="$route.path === '/' || $route.path === '/hub'" :aria-current="($route.path === '/' || $route.path === '/hub') ? 'page' : undefined" active-class="" exact-active-class="">{{ t("common.landing") }}</RouterLink>
          <RouterLink class="ui-pill-nav whitespace-nowrap" to="/order" :data-active="$route.path.startsWith('/order')" :aria-current="$route.path.startsWith('/order') ? 'page' : undefined" active-class="" exact-active-class="">{{ t("landingLayout.navOrder") }}</RouterLink>
          <RouterLink class="ui-pill-nav whitespace-nowrap" :to="{ name: 'customer-account' }" :data-active="$route.path === '/account'" :aria-current="$route.path === '/account' ? 'page' : undefined" active-class="" exact-active-class="">{{ t("common.myAccount") }}</RouterLink>
          <RouterLink class="ui-pill-nav whitespace-nowrap opacity-70 hover:opacity-100" to="/business" :data-active="$route.path === '/business'" :aria-current="$route.path === '/business' ? 'page' : undefined" active-class="" exact-active-class="">{{ t("landingLayout.navBusiness") }}</RouterLink>
        </nav>

        <div class="flex shrink-0 items-center gap-1.5 sm:gap-2">
          <div class="hidden items-center gap-2 rounded-full border border-emerald-400/20 bg-emerald-400/10 px-3 py-1.5 text-[11px] font-medium text-emerald-100 xl:inline-flex">
            <span class="ui-live-dot bg-emerald-400" aria-hidden="true"></span>
            {{ t("home.heroLive") }}
          </div>
          <LanguageSwitcher dropdown />
          <!-- Install the Kepoli app (PWA) — shown only when the browser offers it -->
          <button
            v-if="canInstall && !isStandalone"
            type="button"
            class="ui-btn-outline ui-touch-target hidden items-center gap-1.5 px-3 py-2 text-[11px] sm:inline-flex sm:px-4 sm:text-sm"
            :aria-label="t('common.getApp')"
            @click="installApp"
          >
            <span aria-hidden="true">⬇</span> {{ t("common.getApp") }}
          </button>
          <RouterLink v-if="session.isPlatformAdmin" to="/admin-console" class="ui-btn-outline ui-touch-target hidden text-sm lg:inline-flex">{{ t("common.admin") }}</RouterLink>
          <RouterLink
            v-if="session.canEditTenantMenu"
            to="/owner"
            class="ui-btn-outline ui-touch-target inline-flex px-3 py-2 text-[11px] sm:px-4 sm:text-sm"
          >
            <AppIcon name="settings" class="me-1.5 h-3.5 w-3.5" aria-hidden="true" />
            {{ t("common.workspace") }}
          </RouterLink>
          <!-- Persistent client⇄driver switch: shown once the customer has a
               driver dimension (applied or approved). Routes into the driver
               console, which itself offers "Switch to ordering" back here. -->
          <RouterLink
            v-if="customerStore.customer?.is_driver"
            to="/driver"
            :aria-label="t('roleSwitch.driverMode')"
            class="ui-btn-outline ui-touch-target inline-flex items-center gap-1.5 border-emerald-500/40 px-3 py-2 text-[11px] text-emerald-200 hover:border-emerald-400/70 sm:px-4 sm:text-sm"
          >
            <AppIcon name="truck" class="h-3.5 w-3.5" aria-hidden="true" />
            <span>{{ t('roleSwitch.driverMode') }}</span>
          </RouterLink>
          <RouterLink
            v-if="customerStore.isAuthenticated"
            :to="{ name: 'customer-account' }"
            class="ui-btn-outline ui-touch-target inline-flex px-3 py-2 text-[11px] sm:px-4 sm:text-sm"
          >
            <AppIcon name="user" class="me-1.5 h-3.5 w-3.5" aria-hidden="true" />
            {{ t("common.myAccount") }}
          </RouterLink>
          <!-- Audience-aware sign-in: a live business/staff session always shows
               sign-out; otherwise consumer pages offer CUSTOMER sign-in (modal)
               and B2B/neutral pages keep the partner/staff sign-in (/signin). -->
          <button
            v-if="session.isAuthenticated"
            class="ui-btn-outline ui-touch-target inline-flex px-3 py-2 text-[11px] sm:px-5 sm:text-sm"
            @click="signOut"
          >
            {{ t("common.signOut") }}
          </button>
          <button
            v-else-if="isConsumerContext && !customerStore.isAuthenticated"
            type="button"
            class="ui-btn-primary ui-touch-target inline-flex px-3 py-2 text-[11px] sm:px-5 sm:text-sm"
            @click="showAuthModal = true"
          >
            {{ t("common.signIn") }}
          </button>
          <RouterLink
            v-else-if="!isConsumerContext"
            to="/signin"
            class="ui-btn-primary ui-touch-target inline-flex px-3 py-2 text-[11px] sm:px-5 sm:text-sm"
          >{{ t("common.signIn") }}</RouterLink>
        </div>
      </div>
      <div class="ui-divider"></div>
    </header>

    <nav class="ui-bottom-dock lg:hidden" :aria-label="t('landingLayout.navMobile')">
      <div class="ui-bottom-dock-grid grid-cols-4">
        <RouterLink class="ui-pill-nav flex flex-col items-center justify-center gap-0.5 px-2 py-1 text-center text-[10px] leading-tight" to="/" :data-active="$route.path === '/' || $route.path === '/hub'" :aria-current="($route.path === '/' || $route.path === '/hub') ? 'page' : undefined" active-class="" exact-active-class="">
          <AppIcon name="home" class="h-4 w-4" aria-hidden="true" />
          <span>{{ t("common.landing") }}</span>
        </RouterLink>
        <RouterLink class="ui-pill-nav flex flex-col items-center justify-center gap-0.5 px-2 py-1 text-center text-[10px] leading-tight" to="/order" :data-active="$route.path.startsWith('/order')" :aria-current="$route.path.startsWith('/order') ? 'page' : undefined" active-class="" exact-active-class="">
          <AppIcon name="menu" class="h-4 w-4" aria-hidden="true" />
          <span>{{ t("landingLayout.navOrder") }}</span>
        </RouterLink>
        <!-- Returning-customer slots: their own order history + account. Both point at
             the customer-account page (interface:"landing", reachable on every host);
             it shows a sign-in prompt when signed-out, so these are safe unauthenticated.
             Orders deep-links the account "orders" tab (?tab=orders); the page reads
             route.query.tab and LandingLayout re-keys the view by fullPath, so the tab
             switches even when already on /account. Owners keep their own OwnerLayout nav. -->
        <RouterLink class="ui-pill-nav flex flex-col items-center justify-center gap-0.5 px-2 py-1 text-center text-[10px] leading-tight" :to="{ name: 'customer-account', query: { tab: 'orders' } }" :data-active="$route.path === '/account' && $route.query.tab === 'orders'" :aria-current="($route.path === '/account' && $route.query.tab === 'orders') ? 'page' : undefined" active-class="" exact-active-class="">
          <AppIcon name="receipt" class="h-4 w-4" aria-hidden="true" />
          <span>{{ t("customerAccount.tabOrders") }}</span>
        </RouterLink>
        <RouterLink class="ui-pill-nav flex flex-col items-center justify-center gap-0.5 px-2 py-1 text-center text-[10px] leading-tight" :to="{ name: 'customer-account' }" :data-active="$route.path === '/account' && $route.query.tab !== 'orders'" :aria-current="($route.path === '/account' && $route.query.tab !== 'orders') ? 'page' : undefined" active-class="" exact-active-class="">
          <AppIcon name="user" class="h-4 w-4" aria-hidden="true" />
          <span>{{ t("common.myAccount") }}</span>
        </RouterLink>
      </div>
    </nav>

    <main id="main-content" tabindex="-1" class="mx-auto w-full max-w-6xl px-4 ui-fade-up pb-[calc(var(--safe-bottom)+4rem)] lg:pb-0">
      <RouterView v-slot="{ Component, route: viewRoute }">
        <Transition name="ui-route" mode="out-in">
          <div :key="viewRoute.fullPath">
            <component :is="Component" />
          </div>
        </Transition>
      </RouterView>
    </main>

    <footer class="ui-footer pb-[calc(var(--safe-bottom)+4.5rem)] lg:pb-8">
      <div class="ui-reveal ui-panel-soft mx-auto grid w-full max-w-6xl gap-4 p-4 md:grid-cols-[minmax(0,1.15fr),minmax(0,0.45fr),minmax(0,0.45fr)] md:items-start">
        <div class="space-y-2">
          <div class="flex items-center gap-3">
            <div class="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl text-base font-bold text-slate-950 shadow-lg shadow-black/30" :style="logoStyle" aria-hidden="true">
              {{ brandMonogram }}
            </div>
            <div>
              <p class="ui-kicker">{{ t("landingLayout.kicker") }}</p>
              <p class="ui-display text-lg font-semibold text-white">{{ t("landingLayout.footerTitle") }}</p>
            </div>
          </div>
          <p class="max-w-xl text-sm text-slate-400">
            {{ t("home.heroSubtitle") }}
          </p>
          <div class="flex flex-wrap gap-2">
            <span class="ui-chip">{{ t("home.stats.launchTimeValue") }}</span>
            <span class="ui-chip">{{ t("home.stats.interfacesValue") }}</span>
            <span class="ui-chip">{{ supportEmail }}</span>
          </div>
        </div>

        <div class="space-y-3">
          <p id="footer-nav-getstarted" class="ui-kicker">{{ t("common.getStarted") }}</p>
          <nav aria-labelledby="footer-nav-getstarted">
            <ul class="flex flex-col gap-2 text-sm">
              <li>
                <RouterLink class="ui-top-link inline-flex items-center gap-2" to="/get-started">
                  <AppIcon name="plus" class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{{ t("common.getStarted") }}</span>
                </RouterLink>
              </li>
              <li>
                <RouterLink class="ui-top-link inline-flex items-center gap-2" to="/demo">
                  <AppIcon name="eye" class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{{ t("common.liveDemo") }}</span>
                </RouterLink>
              </li>
              <li>
                <RouterLink class="ui-top-link inline-flex items-center gap-2" to="/contact">
                  <AppIcon name="chat" class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{{ t("common.contact") }}</span>
                </RouterLink>
              </li>
              <li>
                <RouterLink class="ui-top-link inline-flex items-center gap-2" to="/blog">
                  <AppIcon name="info" class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{{ t("blog.nav") }}</span>
                </RouterLink>
              </li>
              <li>
                <RouterLink class="ui-top-link inline-flex items-center gap-2" to="/about">
                  <AppIcon name="info" class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{{ t("blog.aboutTitle") }}</span>
                </RouterLink>
              </li>
              <li>
                <RouterLink class="ui-top-link inline-flex items-center gap-2" to="/driver">
                  <AppIcon name="truck" class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{{ t("driver.landingCta") }}</span>
                </RouterLink>
              </li>
            </ul>
          </nav>
        </div>

        <div class="space-y-3">
          <p id="footer-nav-legal" class="ui-kicker">{{ t("common.legal") }}</p>
          <nav aria-labelledby="footer-nav-legal">
            <ul class="flex flex-col gap-2 text-sm">
              <li>
                <RouterLink class="ui-top-link inline-flex items-center gap-2" to="/privacy">
                  <AppIcon name="info" class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{{ t("common.privacy") }}</span>
                </RouterLink>
              </li>
              <li>
                <RouterLink class="ui-top-link inline-flex items-center gap-2" to="/terms">
                  <AppIcon name="check" class="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{{ t("common.terms") }}</span>
                </RouterLink>
              </li>
            </ul>
          </nav>
          <p class="text-slate-500 text-sm mt-1">&copy; {{ year }}</p>
        </div>
      </div>
    </footer>

    <!-- Customer sign-in, opened from the consumer-context header button. -->
    <CustomerAuthModal
      v-if="showAuthModal"
      @close="showAuthModal = false"
      @authenticated="showAuthModal = false"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { useRouter, useRoute } from "vue-router";
import AppIcon from "../components/AppIcon.vue";
import CustomerAuthModal from "../components/CustomerAuthModal.vue";
import LanguageSwitcher from "../components/LanguageSwitcher.vue";
import { useI18n } from "../composables/useI18n";
import { useSessionStore } from "../stores/session";
import { useCustomerStore } from "../stores/customer";
import { useInstallPrompt } from "../composables/useInstallPrompt";
import { PLATFORM_MONOGRAM, SUPPORT_EMAIL } from "../lib/brand";
import { isPlatformPublicHost } from "../lib/runtimeHost";

const router = useRouter();
const route = useRoute();
const brandMonogram = PLATFORM_MONOGRAM;
const { canInstall, isStandalone, install: installApp } = useInstallPrompt();
const session = useSessionStore();
const customerStore = useCustomerStore();
const { t } = useI18n();
const year = new Date().getFullYear();
const supportEmail = SUPPORT_EMAIL;
const showAuthModal = ref(false);

// Consumer-facing routes (hub, marketplace, account, ride, courier, driver,
// directory). On these the header offers CUSTOMER sign-in via the modal; on
// B2B/neutral pages (business, get-started, contact, legal) it keeps the
// partner/staff sign-in at /signin. B2B behaviour is therefore unchanged.
const CONSUMER_ROUTES = new Set([
  "super-app-hub", "marketplace", "marketplace-menu", "marketplace-order-status",
  "customer-account", "ride", "send-package", "driver",
]);
const isConsumerContext = computed(() => CONSUMER_ROUTES.has(String(route.name || "")));

const logoStyle = computed(() => ({
  background: "linear-gradient(135deg, var(--color-primary), var(--color-secondary))",
}));

const signOut = async () => {
  await session.signOut();
  // On the platform public host "home" redirects to the hub — push there
  // directly to avoid a redundant double navigation.
  router.push(isPlatformPublicHost() ? { name: "super-app-hub" } : { name: "home" });
};

// Resolve the customer session so the header can show "My account" on the marketplace.
onMounted(() => { customerStore.fetchCustomer(); });
</script>
