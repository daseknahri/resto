<template>
  <div :class="['relative', cart.count ? 'ui-menu-dock-clearance--with-cart' : 'ui-menu-dock-clearance']">
    <!-- W10-L (P3-A): bottom clearance for the fixed mobile dock — see
         .ui-menu-dock-clearance in styles/tailwind.css for the derivation
         (dock 64px + live-order pill ~50px + margin + safe-area). Empty cart:
         9rem; cart present: 11rem (sticky cart bar floats above the dock).
         A plain class, not an inline style: jsdom drops calc()+var() style
         declarations, and the old pb-28 + ui-safe-bottom pairing silently
         dropped the safe-area inset (utilities layer beats components layer).
         (Comment lives INSIDE the root div: a leading comment would make the
         template a fragment and break root-class assertions.) -->

    <!-- ══ Full-bleed hero ══ -->
    <header data-theme-dark class="relative overflow-hidden bg-slate-950" :style="heroImage ? 'min-height:240px; height:min(72vw,420px)' : ''">
      <img
        v-if="heroImage"
        :src="heroImage"
        :alt="`${tenantName} cover`"
        class="absolute inset-0 h-full w-full object-cover"
        loading="eager"
        fetchpriority="high"
        decoding="async"
        @error="handleHeroImageError"
      />
      <div class="absolute inset-0 bg-gradient-to-t from-slate-950 via-slate-950/60 to-slate-950/10" />
      <div class="absolute inset-0 bg-[radial-gradient(circle_at_top_right,rgba(20,184,166,0.10),transparent_32%),radial-gradient(circle_at_bottom_left,rgba(245,158,11,0.10),transparent_30%)]" />
      <div v-if="!heroImage" class="pointer-events-none absolute inset-0" style="background-image: radial-gradient(rgba(245,158,11,0.14) 1px, transparent 1px); background-size: 14px 14px; mask-image: linear-gradient(180deg, black, transparent 85%); -webkit-mask-image: linear-gradient(180deg, black, transparent 85%)" aria-hidden="true" />

      <div class="relative flex h-full flex-col justify-end p-4 pb-5 sm:p-6 sm:pb-6" :class="heroImage ? '' : 'pt-7 sm:pt-9'">
        <div class="flex items-start gap-3.5">
          <img
            v-if="logoImage"
            :src="logoImage"
            :alt="`${tenantName} logo`"
            class="h-16 w-16 shrink-0 rounded-2xl border-2 object-cover shadow-2xl shadow-black/60 sm:h-[4.5rem] sm:w-[4.5rem] transition-colors duration-500"
            :class="isRestaurantOpen ? 'border-[var(--color-secondary)]/60' : 'border-white/20'"
            loading="eager"
            decoding="async"
            @error="handleLogoImageError"
          />
          <div v-if="!logoImage" class="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 shadow-2xl shadow-black/60 sm:h-16 sm:w-16" aria-hidden="true">
            <span class="ui-display text-2xl font-bold" style="color:var(--color-secondary)">{{ tenantInitial }}</span>
          </div>
          <div class="min-w-0 space-y-1">
            <h1 class="ui-display text-2xl font-semibold tracking-tight text-white sm:text-3xl drop-shadow-lg">{{ tenantName }}</h1>
            <p v-if="tenantDescription" class="line-clamp-2 text-[13px] text-slate-300/85 leading-relaxed" :title="tenantDescription">{{ tenantDescription }}</p>
          </div>
        </div>
        <div class="mt-3 flex flex-wrap gap-2">
          <span
            class="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold backdrop-blur-sm"
            :style="isRestaurantOpen
              ? 'border-color:rgba(52,211,153,0.40);background:rgba(16,185,129,0.14);color:rgb(110,231,183)'
              : 'border-color:rgba(239,68,68,0.35);background:rgba(239,68,68,0.12);color:rgb(252,165,165)'"
            :aria-label="statusLabel || (isRestaurantOpen ? t('customerLeadPage.openNow') : t('customerLeadPage.closedNow'))"
          >
            <span class="relative inline-flex shrink-0" aria-hidden="true">
              <span v-if="isRestaurantOpen" class="animate-ping absolute inline-flex h-1.5 w-1.5 rounded-full bg-emerald-400 opacity-60" />
              <span class="relative inline-block h-1.5 w-1.5 rounded-full" :style="isRestaurantOpen ? 'background:rgb(52,211,153)' : 'background:rgb(239,68,68)'" />
            </span>
            {{ statusLabel }}
          </span>
          <RouterLink
            v-if="superCategories.length > 1"
            :to="{ name: 'menu' }"
            class="ui-touch-target inline-flex items-center gap-1 rounded-full border border-slate-700/60 bg-slate-900/60 px-3 text-xs font-semibold text-slate-300 backdrop-blur-sm hover:border-slate-500/80 hover:text-white transition-colors"
          >
            <AppIcon name="arrowLeft" class="h-3 w-3 rtl:scale-x-[-1]" aria-hidden="true" />
            {{ t(catalogNavLabelKey(tenant.businessType)) }}
          </RouterLink>
          <span v-if="locationLine" class="inline-flex items-center gap-1 rounded-full border border-slate-700/60 bg-slate-900/55 px-2.5 py-1 text-xs text-slate-300 backdrop-blur-sm">
            <AppIcon name="info" class="h-3 w-3 shrink-0 text-slate-400" aria-hidden="true" />{{ locationLine }}
          </span>
          <span
            v-if="ratingSummary && ratingSummary.count > 0"
            class="inline-flex items-center gap-1 rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-xs backdrop-blur-sm"
            :aria-label="t('menu.ratingLabel', { avg: ratingSummary.average?.toFixed(1), count: ratingSummary.count })"
          >
            <span class="text-amber-400 text-[11px]" aria-hidden="true">★</span>
            <span class="font-semibold text-amber-200">{{ ratingSummary.average !== null ? ratingSummary.average.toFixed(1) : '' }}</span>
            <span class="text-amber-400/60 text-[10px]">({{ ratingSummary.count }})</span>
          </span>
          <!-- W10-L (P3-C): no ready-time estimate while closed — the same
               isRestaurantOpen verdict the status pill above uses. While
               closed the pill + banner already state it; a "Ready in ~X min"
               chip next to "Closed" contradicts them. -->
          <span
            v-if="prepEta && isRestaurantOpen"
            class="inline-flex items-center gap-1 rounded-full border border-slate-600/50 bg-slate-900/55 px-2.5 py-1.5 text-xs font-semibold text-slate-200 backdrop-blur-sm"
            :title="t('common.estimate')"
          >
            <AppIcon name="clock" class="h-3 w-3 shrink-0 text-slate-400" aria-hidden="true" />
            <span dir="ltr">{{ t('menu.etaReadyIn', { min: prepEta.min, max: prepEta.max }) }}</span>
          </span>
          <RouterLink
            v-if="tenant.capabilities.reservations || tenant.canWhatsappReserve"
            :to="{ name: 'reserve' }"
            class="ui-touch-target inline-flex items-center gap-1.5 rounded-full border border-[var(--color-secondary)]/45 bg-[var(--color-secondary)]/10 px-3.5 text-xs font-semibold text-[var(--color-secondary)] backdrop-blur-sm hover:bg-[var(--color-secondary)]/20 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50"
          >
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 shrink-0" aria-hidden="true"><rect x="1.75" y="3.75" width="12.5" height="10.5" rx="1.5"/><path d="M1.75 7h12.5M5.5 3.75V1.75M10.5 3.75V1.75"/></svg>
            {{ t('menu.bookTable') }}
          </RouterLink>
        </div>
      </div>
    </header>

    <!-- Phase 3 (D3): storefront branch (location) picker — renders only
         when the tenant has more than one active branch. -->
    <BranchPicker class="mx-3 mt-3" />

    <!-- ══ Active order tracking strip ══ -->
    <Transition name="ui-fade">
      <RouterLink
        v-if="activeOrder"
        :to="{ name: 'order-status', params: { orderNumber: activeOrder.number } }"
        class="group mx-3 mt-3 flex items-center gap-3 rounded-xl border border-[var(--color-secondary)]/30 bg-[var(--color-secondary)]/8 px-4 py-3 transition hover:border-[var(--color-secondary)]/50 hover:bg-[var(--color-secondary)]/12 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
        :aria-label="t('marketplace.activeOrderLabel', { number: activeOrder.number })"
      >
        <!-- Pulsing live indicator -->
        <span class="relative inline-flex shrink-0" aria-hidden="true">
          <span class="animate-ping absolute inline-flex h-2 w-2 rounded-full opacity-60" style="background:var(--color-secondary)" />
          <span class="relative inline-flex h-2 w-2 rounded-full" style="background:var(--color-secondary)" />
        </span>
        <div class="min-w-0 flex-1">
          <p class="text-sm font-semibold text-white">{{ t('marketplace.activeOrderTitle', { number: activeOrder.number }) }}</p>
          <p class="mt-0.5 text-[11px] text-slate-400">{{ t('marketplace.activeOrderHint') }}</p>
        </div>
        <svg aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4 shrink-0 text-slate-400 transition-transform group-hover:translate-x-0.5 rtl:rotate-180"><path d="M6 12l4-4-4-4"/></svg>
        <button
          type="button"
          class="ui-touch-target ms-2 grid shrink-0 place-items-center rounded-full p-1 text-slate-500 transition hover:text-slate-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-slate-500"
          :aria-label="t('common.dismiss')"
          @click.prevent="activeOrderDismissed = true"
        >
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" class="h-3.5 w-3.5" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>
        </button>
      </RouterLink>
    </Transition>

    <!-- QR table-context TTL expiry notice -->
    <div
      v-if="cart.tableContextExpired || cart.cartExpired"
      class="mx-3 mt-3 flex items-start justify-between gap-3 rounded-2xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-100 sm:mx-4"
      role="alert"
    >
      <span>
        <span class="block font-semibold">{{ t('dailyReady.tableExpiredTitle') }}</span>
        <span class="block text-xs text-amber-200/85">{{ cart.tableContextExpired ? t('dailyReady.tableExpiredBody') : t('dailyReady.cartExpiredBody') }}</span>
      </span>
      <button type="button" class="ui-touch-target shrink-0 rounded-xl border border-amber-400/50 px-3 text-xs font-semibold" @click="cart.dismissExpiryNotice()">{{ t('common.dismiss') }}</button>
    </div>

    <!-- ══ Table context banner ══ -->
    <div v-if="tableContextBanner" class="mx-3 mt-3 flex items-center justify-between gap-3 rounded-2xl border border-emerald-500/30 bg-emerald-500/8 px-4 py-3 text-sm text-emerald-100 shadow-sm shadow-black/20">
      <span class="flex min-w-0 items-start gap-2 font-medium leading-snug" :title="tableContextBanner">
        <AppIcon name="check" class="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" aria-hidden="true" />
        {{ tableContextBanner }}
      </span>
      <button
        v-if="tenant.capabilities.waiter !== false"
        type="button"
        class="ui-touch-target shrink-0 whitespace-nowrap rounded-xl border px-3.5 text-xs font-semibold transition active:scale-95 disabled:opacity-50"
        :class="waiterCooldown > 0
          ? 'border-emerald-500/40 bg-emerald-500/12 text-emerald-300 hover:bg-emerald-500/20'
          : 'border-amber-400/50 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25'"
        :disabled="callingWaiter || waiterCooldown > 0"
        @click="callWaiter"
      >
        <!-- spinner while calling -->
        <svg v-if="callingWaiter" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="inline-block h-3.5 w-3.5 animate-spin"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
        <!-- check icon after success -->
        <svg v-else-if="waiterCooldown > 0" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="inline-block h-3.5 w-3.5"><path d="M2.5 8.5 6 12 13.5 4"/></svg>
        <!-- bell icon default -->
        <svg v-else aria-hidden="true" viewBox="0 0 16 16" fill="currentColor" class="inline-block h-3.5 w-3.5"><path d="M8 16a2 2 0 0 0 2-2H6a2 2 0 0 0 2 2ZM8 1.918l-.797.161A4.002 4.002 0 0 0 4 6c0 .628-.134 2.197-.459 3.742-.16.767-.376 1.566-.663 2.258h10.244c-.287-.692-.502-1.49-.663-2.258C12.134 8.197 12 6.628 12 6a4.002 4.002 0 0 0-3.203-3.92L8 1.917Z"/></svg>
        {{ callingWaiter ? t('menu.callingWaiter') : (waiterCooldown > 0 ? t('menu.waiterNotifiedCooldown', { sec: waiterCooldown }) : t('menu.callWaiter')) }}
      </button>
    </div>

    <!-- Guest table bill: own rounds/share, pending state, ask-bill,
         wallet split (participant-token proof; hidden slug-only) -->
    <GuestTableBill
      v-if="cart.tableSlug"
      :table-slug="cart.tableSlug"
      class="mx-3 mt-3 sm:mx-4"
    />

    <!-- ══ QR-3: sign-in moment — link this order to the account now ══ -->
    <p
      v-if="tableContextBanner && !customerStore.isAuthenticated"
      class="mx-3 mt-2 text-[11px] leading-relaxed text-slate-400 sm:mx-4"
    >
      {{ t('menu.tableSignInHint') }}
      <RouterLink :to="{ name: 'customer-account' }" class="ui-touch-target inline-flex items-center font-semibold text-slate-200 underline hover:text-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-slate-400/40 rounded">{{ t('menu.tableSignInLink') }}</RouterLink>
    </p>

    <!-- ══ QR-2: dead table code — persistent, plain-language state ══ -->
    <div
      v-if="tableContextDead"
      class="mx-3 mt-3 space-y-1 rounded-2xl border border-red-500/40 bg-red-500/10 px-4 py-3 shadow-sm shadow-black/20 sm:mx-4"
      role="alert"
    >
      <p class="text-sm font-semibold text-red-200">{{ t('menu.tableDeadTitle') }}</p>
      <p class="text-xs leading-relaxed text-red-300/90">{{ t('menu.tableDeadBody') }}</p>
      <p class="text-[11px] leading-relaxed text-slate-400">{{ t('menu.tableDeadHint') }}</p>
    </div>

    <!-- ══ Order-again quick chip ══ -->
    <!-- Shown when there's a recent order with items, not in browse-only mode, restaurant not showing its own active-order strip for the SAME order -->
    <Transition name="ui-fade">
      <div
        v-if="quickReorderOrder && !isBrowseOnly"
        class="mx-3 mt-3 flex items-center gap-2 rounded-2xl border border-[var(--color-secondary)]/25 bg-[var(--color-secondary)]/6 px-3.5 py-2.5"
        role="note"
      >
        <svg aria-hidden="true" viewBox="0 0 16 16" fill="currentColor" class="h-3.5 w-3.5 shrink-0 text-[var(--color-secondary)]/70"><path fill-rule="evenodd" d="M8 3a5 5 0 1 1-4.546 2.914.5.5 0 0 0-.908-.417A6 6 0 1 0 8 2v1z"/><path d="M8 4.466V.534a.25.25 0 0 0-.41-.192L5.23 2.308a.25.25 0 0 0 0 .384l2.36 1.966A.25.25 0 0 0 8 4.466z"/></svg>
        <p class="min-w-0 flex-1 truncate text-[12px] text-slate-300 leading-snug">
          {{ quickReorderLabel }}
        </p>
        <button
          type="button"
          class="ui-press ui-touch-target shrink-0 rounded-full border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 px-3 py-1 text-[11px] font-semibold text-[var(--color-secondary)] transition hover:bg-[var(--color-secondary)]/20 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/40"
          @click="reorderItems(quickReorderOrder)"
        >{{ t('menu.reorder') }}</button>
      </div>
    </Transition>

    <!-- ══ Sticky categories bar ══
         Row 1: search input (always visible on first paint — most decision-relevant)
         Row 2: category pills + "Filter" pill (allergens collapsed into it)
         Net: 2 rows instead of 3, search visible without scrolling on 375px phone -->
    <nav v-if="visibleCategories.length > 0" :aria-label="t('menu.categoryNav', { groupPlural })" class="ui-menu-category-nav sticky z-20" :style="{ top: headerOffset + 'px' }">

      <!-- Row 1: Search — always first so it's visible on first paint -->
      <div class="px-3 py-2 sm:px-4">
        <div class="relative flex items-center">
          <span class="pointer-events-none absolute start-3 top-1/2 -translate-y-1/2 text-slate-500" aria-hidden="true">
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-3.5 w-3.5"><circle cx="6.5" cy="6.5" r="4"/><path d="M10.5 10.5 14 14"/></svg>
          </span>
          <input
            v-model="menuSearchQuery"
            type="search"
            :placeholder="t('menu.dishSearchPlaceholder')"
            :aria-label="t('menu.search')"
            class="ui-input ps-8 pe-11 text-base"
          />
          <button
            v-if="isSearchActive"
            type="button"
            class="absolute end-1 top-1/2 grid h-11 w-11 -translate-y-1/2 place-items-center rounded-full text-slate-500 transition-colors hover:text-slate-300"
            :aria-label="t('menu.searchClear')"
            @click="menuSearchQuery = ''"
          >
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" class="h-3.5 w-3.5" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>
          </button>
        </div>
      </div>

      <!-- Row 2: Category pills + "Filter" pill (allergens) -->
      <div class="relative border-t border-slate-800/40">
        <div
          ref="pillRowEl"
          class="flex gap-1.5 overflow-x-auto px-3 py-2 sm:px-4 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          <button
            v-for="cat in visibleCategories"
            :key="cat.slug"
            :data-cat-pill="cat.slug"
            class="ui-pill-nav inline-flex min-h-[2.75rem] shrink-0 items-center gap-1 whitespace-nowrap px-4 text-[13px] font-medium"
            :class="selectedAllergenFilter.length && filteredCountBySlug.get(cat.slug) === 0 ? 'opacity-40' : ''"
            :data-active="activeCategorySlug === cat.slug"
            :aria-current="activeCategorySlug === cat.slug ? 'page' : undefined"
            @click="scrollToSection(cat.slug)"
          >
            {{ cat.name }}
            <span
              v-if="selectedAllergenFilter.length"
              class="rounded-full px-1.5 py-px text-[10px] font-bold tabular-nums leading-none"
              :class="filteredCountBySlug.get(cat.slug) === 0
                ? 'bg-slate-800/60 text-slate-500'
                : 'bg-[var(--color-secondary)]/20 text-[var(--color-secondary)]'"
              aria-hidden="true"
            >{{ filteredCountBySlug.get(cat.slug) ?? 0 }}</span>
          </button>

          <template v-if="isOverflowing">
            <span class="mx-1 w-px shrink-0 self-stretch bg-slate-700/50" aria-hidden="true" />
            <button
              ref="catSheetTriggerEl"
              class="ui-pill-nav min-h-[2.75rem] shrink-0 px-3.5 text-xs font-bold tracking-widest"
              :data-active="catSheetOpen"
              :aria-expanded="catSheetOpen"
              :aria-label="t('menu.allCategories', { groupPlural })"
              @click="catSheetOpen = !catSheetOpen"
            >···</button>
          </template>

          <!-- "Filter" pill — collapses allergen strip into end of category row -->
          <template v-if="availableAllergens.length">
            <span class="mx-1 w-px shrink-0 self-stretch bg-slate-700/50" aria-hidden="true" />
            <button
              ref="allergenSheetTriggerEl"
              type="button"
              :aria-pressed="allergenSheetOpen || selectedAllergenFilter.length > 0"
              :aria-expanded="allergenSheetOpen"
              :aria-label="t('menu.allergenFilter')"
              class="ui-pill-nav inline-flex min-h-[2.75rem] shrink-0 items-center gap-1.5 whitespace-nowrap px-4 text-[13px] font-medium"
              :data-active="allergenSheetOpen || selectedAllergenFilter.length > 0"
              @click="allergenSheetOpen = !allergenSheetOpen"
            >
              <svg viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" class="h-3 w-3 shrink-0" aria-hidden="true"><path d="M2 4h10M4 7h6M6 10h2"/></svg>
              {{ t('menu.filterPill') }}
              <span
                v-if="selectedAllergenFilter.length"
                class="rounded-full bg-[var(--color-secondary)]/20 px-1.5 py-px text-[10px] font-bold tabular-nums leading-none text-[var(--color-secondary)]"
                aria-hidden="true"
              >{{ selectedAllergenFilter.length }}</span>
            </button>
          </template>
        </div>

        <!-- All-categories sheet -->
        <Transition name="cat-sheet">
          <div
            v-if="catSheetOpen"
            ref="catSheetEl"
            class="absolute left-0 right-0 top-full z-30 border-b border-slate-800/60 bg-slate-950/98 px-4 py-4 backdrop-blur-xl"
          >
            <div class="flex flex-wrap gap-2">
              <button
                v-for="cat in visibleCategories"
                :key="`sheet-${cat.slug}`"
                class="ui-pill-nav inline-flex min-h-[2.75rem] items-center gap-1 whitespace-nowrap px-4 text-[13px] font-medium"
                :class="selectedAllergenFilter.length && filteredCountBySlug.get(cat.slug) === 0 ? 'opacity-40' : ''"
                :data-active="activeCategorySlug === cat.slug"
                @click="scrollToSection(cat.slug); catSheetOpen = false"
              >
                {{ cat.name }}
                <span
                  v-if="selectedAllergenFilter.length"
                  class="rounded-full px-1.5 py-px text-[10px] font-bold tabular-nums leading-none"
                  :class="filteredCountBySlug.get(cat.slug) === 0
                    ? 'bg-slate-800/60 text-slate-500'
                    : 'bg-[var(--color-secondary)]/20 text-[var(--color-secondary)]'"
                  aria-hidden="true"
                >{{ filteredCountBySlug.get(cat.slug) ?? 0 }}</span>
              </button>
            </div>
          </div>
        </Transition>

        <!-- Allergen sheet — slides out below the category row when "Filter" pill is tapped -->
        <Transition name="cat-sheet">
          <div
            v-if="allergenSheetOpen && availableAllergens.length"
            ref="allergenSheetEl"
            class="absolute left-0 right-0 top-full z-30 border-b border-slate-800/60 bg-slate-950/98 px-4 py-3 backdrop-blur-xl"
            role="group"
            :aria-label="t('menu.allergenFilter')"
          >
            <p class="mb-2 text-[10px] font-semibold uppercase tracking-widest text-slate-500">{{ t('menu.freeFrom') }}</p>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="allergen in availableAllergens"
                :key="allergen"
                :aria-pressed="selectedAllergenFilter.includes(allergen)"
                class="ui-touch-target shrink-0 whitespace-nowrap rounded-full border px-2.5 text-[11px] font-medium transition-colors"
                :class="selectedAllergenFilter.includes(allergen)
                  ? 'border-amber-400/70 bg-amber-500/20 text-amber-200'
                  : 'border-slate-700 bg-slate-900/60 text-slate-400 hover:border-slate-600 hover:text-slate-300'"
                @click="toggleAllergenFilter(allergen)"
              >{{ t(`menu.allergen_${allergen}`) }}</button>
            </div>
          </div>
        </Transition>
      </div>
    </nav>

    <!-- ══ Menu loading / empty (no categories yet) ══ -->
    <div v-if="!visibleCategories.length && menu.loading" class="px-3 sm:px-4 mt-4 space-y-4" aria-busy="true" :aria-label="t(loadingCatalogKey(tenant.businessType))">
      <div class="ui-skeleton h-11 rounded-full" />
      <div class="ui-skeleton h-7 w-44 rounded-xl" />
      <div v-for="n in 3" :key="n" class="ui-skeleton h-[7rem] rounded-2xl" />
    </div>
    <div
      v-else-if="!visibleCategories.length && !menu.error"
      class="mx-3 sm:mx-4 mt-4 flex flex-col items-center gap-2 rounded-2xl border border-slate-800/60 bg-slate-900/40 px-4 py-12 text-center"
      role="status"
    >
      <p class="ui-display text-lg font-semibold text-white">{{ t(emptyCatalogTitleKey(tenant.businessType), { catalog }) }}</p>
      <p class="max-w-xs text-sm leading-relaxed text-slate-400">{{ t(emptyCatalogBodyKey(tenant.businessType)) }}</p>
      <button type="button" class="ui-btn-outline ui-touch-target mt-2 px-5 text-sm font-semibold" @click="menu.fetchCategories(true)">{{ t('common.retry') }}</button>
    </div>

    <!-- ══ Sections ══ -->
    <div class="px-3 sm:px-4 mt-4 space-y-6 sm:space-y-7">

      <!-- ── Search results (query active) ────────────────────────────────── -->
      <template v-if="isSearchActive">
        <!-- Has results -->
        <template v-if="menuSearchResults.length">
          <p class="text-[11px] font-semibold uppercase tracking-widest text-slate-500">
            {{ t('menu.searchResultsKicker') }}
            <span class="ms-1.5 font-normal normal-case tabular-nums text-slate-600">({{ totalSearchCount }})</span>
          </p>
          <section
            v-for="group in menuSearchResults"
            :key="group.category.slug"
            class="space-y-3"
          >
            <h2 class="flex items-center gap-2 text-xs font-semibold uppercase tracking-widest text-slate-500">
              <span class="h-px w-4 shrink-0 rounded-full" style="background:var(--color-secondary)" aria-hidden="true" />
              {{ group.category.name }}
            </h2>
            <div :class="dishGridClass">
              <DishCard
                v-for="dish in group.dishes"
                :key="dish.slug"
                :dish="dish"
                :layout="cardLayout"
                :category-slug="group.category.slug"
                :currency="cartCurrency"
                :is-browse-only="isBrowseOnly"
                :is-open="isRestaurantOpen"
              />
            </div>
          </section>
        </template>

        <!-- No results -->
        <div
          v-else
          class="flex flex-col items-center gap-3 rounded-2xl border border-slate-800/50 bg-slate-900/30 px-4 py-12 text-center"
        >
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" class="h-10 w-10 text-slate-700" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.25"/><path d="M13 13 17 17"/></svg>
          <p class="text-sm font-medium text-slate-400">{{ t('menu.noMatchDish') }}</p>
          <button type="button" class="ui-touch-target inline-flex items-center px-2 text-xs text-slate-500 underline transition-colors hover:text-slate-300" @click="menuSearchQuery = ''">{{ t('menu.searchClear') }}</button>
        </div>
      </template>

      <!-- ── Normal category sections (search inactive) ──────────────────── -->
      <template v-else>
        <section
          v-for="(cat, index) in visibleCategories"
          :id="`section-${cat.slug}`"
          :key="cat.slug"
          :ref="el => registerSection(el, cat.slug)"
          :data-slug="cat.slug"
          class="ui-reveal scroll-mt-24 space-y-3 md:scroll-mt-32"
          :style="{ '--ui-delay': `${Math.min(index, 6) * 40}ms` }"
        >
          <!-- Section header -->
          <div class="flex items-center justify-between gap-3 border-b border-slate-800/60 pb-3">
            <div class="flex items-center gap-3 min-w-0">
              <span
                class="shrink-0 block h-7 w-1 rounded-full"
                style="background:linear-gradient(180deg,var(--color-secondary) 0%,var(--color-primary) 100%)"
                aria-hidden="true"
              />
              <div class="min-w-0">
                <h2 class="ui-display text-xl font-semibold leading-tight text-white sm:text-[1.35rem] tracking-tight">{{ cat.name }}</h2>
                <p v-if="cat.description" class="mt-0.5 line-clamp-1 text-[11px] text-slate-500 leading-relaxed" :title="cat.description">{{ cat.description }}</p>
              </div>
            </div>
            <span
              v-if="sectionDishes(cat.slug).length"
              class="shrink-0 rounded-full border border-slate-800/80 bg-slate-900/70 px-2.5 py-0.5 text-[11px] font-medium text-slate-500 tabular-nums"
              :aria-label="sectionDishes(cat.slug).length === 1 ? t('common.item_one', { count: sectionDishes(cat.slug).length }) : t('common.item_other', { count: sectionDishes(cat.slug).length })"
            >{{ sectionDishes(cat.slug).length }}</span>
          </div>

          <!-- Loading skeletons -->
          <div v-if="!menu.dishes[cat.slug]" :class="dishGridClass" aria-busy="true" :aria-label="t(loadingCatalogKey(tenant.businessType))">
            <div v-for="n in 3" :key="n" class="ui-skeleton" :class="cardLayout === 'card' ? 'h-80 rounded-[1.8rem]' : 'h-[7rem] rounded-2xl'" />
          </div>

          <!-- Dish list -->
          <div v-else-if="sectionDishes(cat.slug).length" :class="dishGridClass">
            <DishCard
              v-for="dish in sectionDishes(cat.slug)"
              :key="dish.slug"
              :dish="dish"
              :layout="cardLayout"
              :category-slug="cat.slug"
              :currency="cartCurrency"
              :is-browse-only="isBrowseOnly"
              :is-open="isRestaurantOpen"
            />
          </div>

          <!-- Empty state after allergen filter -->
          <div
            v-else-if="menu.dishes[cat.slug] && selectedAllergenFilter.length"
            class="flex flex-col items-center gap-2 rounded-2xl border border-slate-800/50 bg-slate-900/30 px-4 py-8 text-center"
          >
            <p class="text-sm font-medium text-slate-400">{{ t('menu.noMatchText') }}</p>
          </div>
        </section>
      </template>

      <!-- Error state -->
      <div v-if="menu.error" class="flex items-start gap-3 rounded-2xl border border-red-500/25 bg-red-500/8 px-4 py-3.5 shadow-sm shadow-black/20" role="alert">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-sm text-red-300">{{ menu.error }}</p>
        <button class="shrink-0 text-xs font-medium text-slate-400 underline hover:text-slate-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-400" @click="menu.fetchCategories(true)">{{ t('common.retry') }}</button>
      </div>

      <!-- Recent orders -->
      <section v-if="cart.recentOrders?.length" class="ui-panel ui-reveal space-y-3 p-4" :aria-label="t('menu.recentOrdersTitle')">
        <p class="ui-kicker">{{ t('menu.recentOrdersTitle') }}</p>
        <ul class="space-y-2">
          <li v-for="order in cart.recentOrders.slice(0, 5)" :key="order.order_number">
            <div class="flex items-center gap-3 rounded-xl border border-slate-700/50 bg-slate-900/40 px-3.5 py-3">
              <!-- Order info — tapping navigates to status -->
              <RouterLink
                :to="{ name: 'order-status', params: { orderNumber: order.order_number } }"
                class="min-w-0 flex-1 space-y-0.5"
                :aria-label="`${t('menu.viewStatus')} ${order.order_number}`"
              >
                <p class="text-xs font-semibold tracking-wide text-slate-200 tabular-nums">{{ order.order_number }}</p>
                <p v-if="order.items?.length" class="truncate text-[11px] text-slate-400 leading-relaxed" :title="order.items.map(i => i.dish_name || i.name).join(', ')">
                  {{ order.items.slice(0, 3).map(i => i.dish_name || i.name).join(', ') }}{{ order.items.length > 3 ? '…' : '' }}
                </p>
              </RouterLink>
              <!-- Price + reorder -->
              <div class="shrink-0 flex items-center gap-2.5">
                <p class="text-sm font-bold tabular-nums" style="color:var(--color-secondary)">{{ formatPrice(order.total) }}</p>
                <button
                  v-if="!isBrowseOnly && order.items?.length"
                  type="button"
                  class="ui-press ui-touch-target rounded-full border border-[var(--color-secondary)]/30 bg-[var(--color-secondary)]/8 px-2.5 py-1 text-[11px] font-semibold text-[var(--color-secondary)] transition hover:bg-[var(--color-secondary)]/15 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/40"
                  :aria-label="`${t('menu.reorder')} — ${order.order_number}`"
                  @click="reorderItems(order)"
                >
                  {{ t('menu.reorder') }}
                </button>
              </div>
            </div>
          </li>
        </ul>
      </section>

    </div>

    <!-- ══ Loyalty programme teaser ══ -->
    <div
      v-if="loyaltyConfig?.enabled && !isBrowseOnly && !tenant.isMenuOnlyMode"
      class="ui-reveal mx-3 mt-6 flex items-center gap-2.5 rounded-xl border border-violet-500/25 bg-violet-500/8 px-4 py-2 sm:mx-4"
      :style="{ '--ui-delay': '50ms' }"
      role="note"
    >
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="currentColor" class="h-3.5 w-3.5 shrink-0 text-violet-400" aria-hidden="true">
        <path d="M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 .416 1.279l-3.046 2.97.719 4.192a.75.75 0 0 1-1.088.791L8 12.347l-3.766 1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z" />
      </svg>
      <div class="min-w-0 flex-1">
        <p class="text-[12px] font-semibold leading-tight text-violet-200">
          {{ customerStore.isAuthenticated && loyaltyPoints > 0
              ? t('menu.loyaltyTeaserPts', { points: loyaltyPoints })
              : t('menu.loyaltyTeaserEarn') }}
        </p>
        <p v-if="loyaltyAvailable" class="mt-0.5 text-[10px] leading-tight text-violet-400/80">{{ t('menu.loyaltyTeaserRedeem') }}</p>
        <RouterLink
          v-else-if="!customerStore.isAuthenticated"
          :to="{ name: 'customer-account' }"
          class="ui-touch-target mt-0.5 flex items-center text-[11px] leading-tight text-violet-300 underline hover:text-violet-200 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-violet-400/40 rounded"
        >{{ t('menu.loyaltySignIn') }}</RouterLink>
      </div>
      <span
        v-if="customerStore.isAuthenticated && loyaltyPoints > 0"
        class="shrink-0 rounded-full border border-violet-500/20 bg-violet-500/15 px-2 py-0.5 text-[11px] font-bold tabular-nums text-violet-300"
        :aria-label="`${loyaltyPoints} ${t('menu.loyaltyTeaserPts', { points: '' }).trim()}`"
      >{{ loyaltyPoints }}</span>
    </div>

    <!-- ══ Recent customer reviews ══ -->
    <div
      v-if="recentReviews.length"
      class="ui-reveal mt-6 space-y-2"
      :style="{ '--ui-delay': '80ms' }"
    >
      <p class="ui-kicker px-3 sm:px-4">{{ t('mktMenu.reviewsTitle') }}</p>
      <div
        ref="reviewsCarouselRef"
        role="group"
        tabindex="0"
        :aria-label="t('mktMenu.reviewsCarouselLabel')"
        class="flex gap-2.5 overflow-x-auto px-3 pb-1 sm:px-4 snap-x rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
        style="scrollbar-width: none; -webkit-overflow-scrolling: touch;"
        @keydown="onReviewsCarouselKeydown"
      >
        <div
          v-for="(review, idx) in recentReviews"
          :key="idx"
          class="w-56 shrink-0 snap-start rounded-xl border border-slate-800/70 bg-slate-900/50 px-3 py-2.5 space-y-1"
        >
          <div class="flex items-center gap-0.5 text-amber-400 text-[11px]">
            <span :aria-label="review.score === 1 ? t('common.starsAria_one', { count: review.score }) : t('common.starsAria_other', { count: review.score })">{{ '★'.repeat(review.score) }}<span class="opacity-25">{{ '★'.repeat(5 - review.score) }}</span></span>
          </div>
          <p class="line-clamp-3 text-[11px] leading-relaxed text-slate-300">{{ review.comment }}</p>
        </div>
      </div>
    </div>

    <!-- ── Sticky cart bar — full-width on mobile, floating pill bottom-right on desktop ── -->
    <Transition name="cart-bar">
      <RouterLink
        v-if="cart.count"
        ref="menuCartBarRef"
        :to="{ name: 'cart' }"
        class="ui-cart-bar fixed z-20 flex items-center justify-between gap-4 rounded-2xl px-4 py-3 backdrop-blur-xl bottom-[calc(5.15rem+var(--safe-bottom))] left-3 right-3 sm:left-auto sm:right-6 sm:rtl:left-6 sm:rtl:right-auto sm:bottom-6 sm:w-auto sm:min-w-[15rem] sm:shadow-2xl"
        :aria-label="t('common.cart')"
      >
        <div class="flex items-center gap-2.5">
          <span class="flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold text-slate-950 shadow-sm" style="background:var(--color-secondary)">{{ cart.count }}</span>
          <p class="text-sm font-semibold text-white">{{ t('common.cart') }}</p>
        </div>
        <div class="flex items-center gap-2">
          <p class="text-base font-bold tabular-nums" style="color:var(--color-secondary)">{{ formatPrice(cart.total) }}</p>
          <AppIcon name="cart" class="h-4 w-4" style="color:var(--color-secondary)" aria-hidden="true" />
        </div>
      </RouterLink>
    </Transition>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppIcon   from '../components/AppIcon.vue'
import DishCard  from '../components/DishCard.vue'
import BranchPicker from '../components/BranchPicker.vue'
import GuestTableBill from '../components/GuestTableBill.vue'
import { useI18n } from '../composables/useI18n'
import { useVocabulary } from '../composables/useVocabulary'
import { showsAllergens } from '../lib/verticals'
import {
  catalogNavLabelKey,
  emptyCatalogBodyKey,
  emptyCatalogTitleKey,
  loadingCatalogKey,
} from '../lib/deliveryVocab'
import { useReorder } from '../composables/useReorder'
import { useEscapeDismiss } from '../composables/useFocusTrap'
import { withImageFallback } from '../lib/images'
import { trackEvent } from '../lib/analytics'
import { getNextOpenInfo, getTodayClosingTime, isCurrentlyOpenBySchedule, isRestaurantOpenNow } from '../lib/businessHours'
import api from '../lib/api'
import { useCartStore }     from '../stores/cart'
import { useCustomerStore } from '../stores/customer'
import { useMenuStore }     from '../stores/menu'
import { useTenantStore }   from '../stores/tenant'
import { useToastStore }    from '../stores/toast'
import { useBranchStore }   from '../stores/branch'
import { useToastClearance } from '../composables/useToastClearance'

const menu           = useMenuStore()
const tenant         = useTenantStore()
const cart           = useCartStore()
const toast          = useToastStore()
const branchStore    = useBranchStore()
const menuCartBarRef = ref(null)
useToastClearance(menuCartBarRef)
const customerStore  = useCustomerStore()
const route  = useRoute()
const { currentLocale, formatPrice, t } = useI18n()
const { catalog, groupPlural } = useVocabulary()
const { reorderFromOrder, hydrateServerHistory } = useReorder()

// ── Quick-reorder chip near the top ──────────────────────────────────────────
// Show the most-recent order (if not already shown as active-order strip) as a
// compact one-tap "Order again" chip near the top of the menu.
const quickReorderOrder = computed(() => {
  const orders = cart.recentOrders || []
  if (!orders.length) return null
  const latest = orders[0]
  if (!latest?.items?.length) return null
  // If this order is already shown in the active-order tracking strip, skip it
  // (both reference the same first order within the 2-hour window).
  const age = latest?.created_at ? Date.now() - new Date(latest.created_at).getTime() : Infinity
  if (age <= 7_200_000) return null   // the active-order strip is showing; don't double-show
  return latest
})

const quickReorderLabel = computed(() => {
  const order = quickReorderOrder.value
  if (!order) return ''
  const firstName = order.items[0]?.dish_name || order.items[0]?.name || ''
  const extra = order.items.length > 1 ? ` +${order.items.length - 1}` : ''
  return t('menu.orderAgainChip', { name: firstName, extra })
})

// ── Active order tracking strip ───────────────────────────────────────────────
// Show a persistent "track your order" pill for 2 h after a checkout
const activeOrderDismissed = ref(false)
const activeOrder = computed(() => {
  if (activeOrderDismissed.value) return null
  try {
    const latest = cart.recentOrders?.[0]
    if (!latest?.order_number || !latest?.created_at) return null
    const age = Date.now() - new Date(latest.created_at).getTime()
    if (age > 7_200_000) return null  // 2-hour window
    return { number: latest.order_number }
  } catch { return null }
})

// ── Route props (passed by /m/:menuSlug) ─────────────────────────────────────
const props = defineProps({
  menuSlug: { type: String, default: '' },
})

// ── Table QR context ─────────────────────────────────────────────────────────
const tableContextLabel = ref('')
const tableContextBanner = computed(() => tableContextLabel.value ? t('menu.tableContextSet', { table: tableContextLabel.value }) : '')
// QR-2: persistent dead-QR state — the scanned table code no longer works
// (unknown slug or disabled table). A toast alone is too easy to miss.
const tableContextDead = ref(false)
// ── Call waiter (dine-in, table context only) ────────────────────────────────
const callingWaiter       = ref(false)
const waiterCooldown      = ref(0)   // seconds remaining; >0 means "just notified, please wait"
let   _waiterCooldownTimer = null

const callWaiter = async () => {
  const slug = cart.tableSlug
  if (!slug || callingWaiter.value || waiterCooldown.value > 0) return
  callingWaiter.value = true
  try {
    await api.post('/waiter-call/', { table: slug })
    toast.show(t('menu.waiterCalled'), 'success')
    // Start a 30-second cooldown so the user can see "Notified" and can't double-tap
    waiterCooldown.value = 30
    clearInterval(_waiterCooldownTimer)
    _waiterCooldownTimer = setInterval(() => {
      waiterCooldown.value = Math.max(0, waiterCooldown.value - 1)
      if (waiterCooldown.value <= 0) clearInterval(_waiterCooldownTimer)
    }, 1000)
  } catch (e) {
    const status = e?.response?.status
    toast.show(status === 429 ? t('menu.waiterCallThrottled') : t('menu.waiterCallFailed'), 'error')
  } finally {
    callingWaiter.value = false
  }
}

const resolveTableContext = async () => {
  const tableSlug = route.params?.tableSlug
  if (!tableSlug) return
  try {
    const { data } = await api.get(`/table-context/${tableSlug}/`)
    if (data?.label && data?.slug) {
      cart.setTableContext(data.label, data.slug)
      tableContextLabel.value = data.label
    }
  } catch (err) {
    if (err?.response?.status === 404) {
      tableContextDead.value = true
      toast.show(t('menu.tableNotFound'), 'error')
    }
  }
}

// ── Filters ──────────────────────────────────────────────────────────────────
const selectedAllergenFilter = ref([])   // allergens to EXCLUDE
const selectedSuperCategorySlug = ref('')

// ── Categories sheet ─────────────────────────────────────────────────────────
const catSheetOpen      = ref(false)
const catSheetEl        = ref(null)
const catSheetTriggerEl = ref(null)

// ── Allergen filter sheet (collapsed into "Filter" pill in the category row) ──
const allergenSheetOpen = ref(false)
const allergenSheetEl = ref(null)
const allergenSheetTriggerEl = ref(null)

watch(catSheetOpen, (open) => {
  if (open) nextTick(() => catSheetEl.value?.querySelector('button')?.focus())
})
// Heavy31-A: allergen sheet had no Escape and no focus move at all;
// category sheet Escape was subtree-only. Both are non-modal layers
// on the shared stack (most recently opened closes first), focus
// returns to the pill that opened them.
watch(allergenSheetOpen, (open) => {
  if (open) nextTick(() => allergenSheetEl.value?.querySelector('button')?.focus())
})
const closeCatSheet = () => {
  catSheetOpen.value = false
  nextTick(() => catSheetTriggerEl.value?.focus())
}
const closeAllergenSheet = () => {
  allergenSheetOpen.value = false
  nextTick(() => allergenSheetTriggerEl.value?.focus())
}
useEscapeDismiss(catSheetOpen, closeCatSheet)
useEscapeDismiss(allergenSheetOpen, closeAllergenSheet)

// ── Tenant / profile data ────────────────────────────────────────────────────
const meta             = computed(() => tenant.resolvedMeta || null)
const profile          = computed(() => meta.value?.profile || null)
const menuTheme        = computed(() => profile.value?.menu_theme || 'dark')
const isBrowseOnly     = computed(() => tenant.isBrowseOnlyPlan === true)
const ratingSummary    = computed(() => meta.value?.rating_summary || null)
const recentReviews    = computed(() => meta.value?.recent_reviews  || [])

// ── Pre-order prep ETA ('Ready in ~X–Y min') ─────────────────────────────────
// Kitchen prep estimate surfaced on the menu header BEFORE ordering, mirroring
// Uber Eats / Deliveroo. The backend exposes prep_eta_min/max on the profile
// (rolling avg of recent orders → configured default → platform default).
const prepEta = computed(() => {
  // 'Ready in ~X-Y min' is kitchen prep wording; shop trades
  // (retail/grocery/pharmacy) prepare nothing, so never show it there.
  if (!['restaurant', 'cafe', 'bakery'].includes(tenant.businessType)) return null
  const lo = profile.value?.prep_eta_min
  const hi = profile.value?.prep_eta_max
  if (lo == null || hi == null) return null
  return { min: lo, max: hi }
})

// ── Reviews carousel keyboard reach ───────────────────────────────────────────
// The carousel hides its scrollbar, so it isn't reachable by mouse-drag for
// keyboard users. Make it focusable (tabindex on the element) and let arrow keys
// scroll it horizontally.
const reviewsCarouselRef = ref(null)
const scrollReviewsCarousel = (direction) => {
  const el = reviewsCarouselRef.value
  if (!el) return
  // Scroll roughly one card width per keypress.
  // RTL: scrollLeft is negative-based (Chrome) and the visual "forward"
  // direction is reversed, so ArrowRight must scroll the opposite way from
  // LTR. Flip the sign here — this helper serves the keyboard handler (the
  // only caller in this page; there are no click-arrow buttons), so the one
  // correction covers every scroll path.
  const isRtl = (document.documentElement?.dir || document.dir) === 'rtl'
  const step = Math.max(160, Math.round(el.clientWidth * 0.6))
  el.scrollBy({ left: (isRtl ? -1 : 1) * direction * step, behavior: 'smooth' })
}
const onReviewsCarouselKeydown = (e) => {
  if (e.key === 'ArrowRight') {
    e.preventDefault()
    scrollReviewsCarousel(1)
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault()
    scrollReviewsCarousel(-1)
  }
}

// ── Loyalty programme teaser ──────────────────────────────────────────────────
const loyaltyConfig  = ref(null)
const loyaltyPoints  = computed(() => Number(customerStore.customer?.loyalty_points) || 0)
const loyaltyAvailable = computed(() =>
  customerStore.isAuthenticated &&
  !!loyaltyConfig.value?.enabled &&
  loyaltyPoints.value >= (Number(loyaltyConfig.value?.redeem_threshold) || 0) &&
  (Number(loyaltyConfig.value?.points_value) || 0) > 0
)
const fetchLoyaltyConfig = async () => {
  if (tenant.isMenuOnlyMode) { loyaltyConfig.value = null; return }
  try {
    const res = await api.get('/customer/loyalty/config/')
    loyaltyConfig.value = res.data?.enabled ? res.data : null
  } catch {
    loyaltyConfig.value = null
  }
}
const tenantName       = computed(() => meta.value?.name || t('customerLayout.fallbackTenantName'))
const tenantInitial    = computed(() => (tenantName.value || '?').trim().charAt(0).toUpperCase() || '?')
const tenantDescription = computed(() => String(profile.value?.description || profile.value?.tagline || '').trim() || t(tenant.isMenuOnlyMode ? 'customerLeadPage.menuOnlyDescription' : 'customerLeadPage.fallbackDescription'))
const heroImage        = computed(() => String(profile.value?.hero_url || '').trim())
const logoImage        = computed(() => String(profile.value?.logo_url || '').trim())
const locationLine     = computed(() => String(profile.value?.address || meta.value?.name || '').trim())
const cartCurrency     = computed(() => cart.items.find(i => i.currency)?.currency || meta.value?.plan?.currency || 'MAD')

/** Card layout from profile: 'row' | 'card' | 'compact', defaults to 'row' */
const cardLayout = computed(() => profile.value?.menu_card_layout || 'row')

/** CSS grid/flex class applied to every dish list, adapts to the chosen layout */
const dishGridClass = computed(() => {
  if (cardLayout.value === 'card')    return 'grid gap-4 sm:grid-cols-2 xl:grid-cols-3'
  if (cardLayout.value === 'compact') return 'grid gap-2 lg:grid-cols-2'
  return 'grid gap-3 lg:grid-cols-2'   // row (default): two columns on desktop, no cavernous rows
})

// ── Open/status ──────────────────────────────────────────────────────────────
// Server-authoritative open/closed verdict (tenant-local, temp-disable + closure
// aware). Centralized in lib/businessHours so every storefront surface agrees.
const isRestaurantOpen = computed(() => isRestaurantOpenNow(profile.value))
const statusLabel = computed(() => {
  const schedule = profile.value?.business_hours_schedule
  // Keep the badge TEXT in lock-step with the verdict above.
  if (!isRestaurantOpen.value) {
    // Closed per the verdict; if the schedule can name the next opening, surface it
    // ("Opens at ...") rather than a bare "Closed", matching CustomerLeadPage.
    if (schedule && Object.keys(schedule).length) {
      const next = getNextOpenInfo(schedule, currentLocale.value)
      if (next) {
        const dayPart = next.isTomorrow ? t('menu.tomorrow') : next.dayLabel
        return t('menu.opensAt', { day: dayPart, time: next.openTime })
      }
    }
    return t('customerLeadPage.closedNow')
  }
  // Verdict is OPEN here; enrich the label with the schedule's closing time when
  // the browser-clock schedule also reads open. (If they disagree — e.g. server
  // says open but the visitor's tz reads closed — show a plain "open" rather than
  // contradict the authoritative verdict with an "opens at" string.)
  if (schedule && Object.keys(schedule).length) {
    if (isCurrentlyOpenBySchedule(schedule) === true) {
      const closeTime = getTodayClosingTime(schedule)
      return closeTime ? t('menu.opensUntil', { time: closeTime }) : t('customerLeadPage.openNow')
    }
  }
  return t('customerLeadPage.openNow')
})

// ── Category data ────────────────────────────────────────────────────────────
const menuCategories     = computed(() => Array.isArray(menu.categories) ? menu.categories : [])
const storeSuperCategories = computed(() => Array.isArray(menu.superCategories) ? menu.superCategories : [])

const superCategories = computed(() => {
  if (storeSuperCategories.value.length) return [...storeSuperCategories.value].sort((a, b) => (a.position || 0) - (b.position || 0))
  const seen = new Map()
  menuCategories.value.forEach(cat => {
    const slug = String(cat.super_category_slug || 'menu').trim()
    if (!slug || seen.has(slug)) return
    seen.set(slug, { id: cat.super_category || slug, slug, name: cat.super_category_name || 'Menu', position: 0 })
  })
  return [...seen.values()]
})

const visibleCategories = computed(() => {
  const activeSlug = String(selectedSuperCategorySlug.value || '').trim()
  return [...menuCategories.value]
    .filter(cat => !activeSlug || String(cat.super_category_slug || '').trim() === activeSlug)
    .sort((a, b) => (a.position || 0) - (b.position || 0))
})

const allLoadedDishes = computed(() => {
  const slugs = new Set(visibleCategories.value.map(c => c.slug))
  return Object.entries(menu.dishes || {})
    .filter(([slug]) => slugs.has(slug))
    .flatMap(([, dishes]) => dishes)
})

const availableAllergens = computed(() => {
  // Retail/pharmacy/other shops: no allergen filter, even if legacy
  // allergen data exists on a product.
  if (!showsAllergens(tenant.businessType)) return []
  const allergens = new Set()
  allLoadedDishes.value.forEach(d => (d.allergens || []).forEach(a => allergens.add(a)))
  return [...allergens].sort()
})

/** Return dishes for a section, applying allergen exclusion */
const sectionDishes = (slug) => {
  let dishes = menu.dishes[slug] || []
  if (selectedAllergenFilter.value.length) {
    dishes = dishes.filter(d => !selectedAllergenFilter.value.some(a => (d.allergens || []).includes(a)))
  }
  return dishes
}

/**
 * When an allergen filter is active, maps each visible category slug to the
 * number of dishes that survive the filter. Empty when no filter is set
 * (avoids re-computing on every render when no filter is active).
 */
const filteredCountBySlug = computed(() => {
  const m = new Map()
  if (!selectedAllergenFilter.value.length) return m
  visibleCategories.value.forEach(cat => {
    const dishes = menu.dishes[cat.slug] || []
    m.set(cat.slug, dishes.filter(
      d => !selectedAllergenFilter.value.some(a => (d.allergens || []).includes(a))
    ).length)
  })
  return m
})

// ── Menu text search ──────────────────────────────────────────────────────────
const menuSearchQuery = ref('')
const isSearchActive  = computed(() => menuSearchQuery.value.trim().length > 0)

/** Search results grouped by category — applies allergen filter via sectionDishes */
const menuSearchResults = computed(() => {
  const q = menuSearchQuery.value.trim().toLowerCase()
  if (!q) return []
  const groups = []
  for (const cat of visibleCategories.value) {
    const dishes = sectionDishes(cat.slug)
    const matched = dishes.filter(d =>
      (d.name || '').toLowerCase().includes(q) ||
      (d.description || '').toLowerCase().includes(q) ||
      (d.attributes?.sku || '').toLowerCase().includes(q) ||
      (d.attributes?.barcode || '').toLowerCase().includes(q) ||
      (d.attributes?.brand || '').toLowerCase().includes(q) ||
      [...(d.options || []), ...(d.option_groups || []).flatMap(g => g.options || [])]
        .some(o => (o.sku || '').toLowerCase().includes(q) || (o.barcode || '').toLowerCase().includes(q))
    )
    if (matched.length) groups.push({ category: cat, dishes: matched })
  }
  return groups
})

const totalSearchCount = computed(() =>
  menuSearchResults.value.reduce((n, g) => n + g.dishes.length, 0)
)

/** Pre-load all visible categories when search activates for comprehensive results */
watch(isSearchActive, (active) => {
  if (!active) return
  for (const cat of visibleCategories.value) {
    if (!loadedSlugs.value.has(cat.slug)) {
      loadedSlugs.value.add(cat.slug)
      menu.fetchDishesByCategory(cat.slug)
    }
  }
})

// ── Reorder from recent orders ────────────────────────────────────────────────
// Unified, availability-safe path (useReorder): re-resolves every line against the
// live menu (dropping sold-out items, refreshing prices), restores fulfillment
// context, and toasts. Shared verbatim with OrderStatus.vue.
const reorderItems = (order) => reorderFromOrder(order, { profile: profile.value })

// ── Sticky category nav ──────────────────────────────────────────────────────
// The customer layout renders a sticky header (.ui-header, top:0) whose height
// differs by breakpoint. The category nav must stick directly BELOW it (not at a
// hardcoded offset, where it hides behind the header) and the scroll-to math must
// clear it — so we measure the header height at runtime.
const headerOffset = ref(0)
const measureHeaderOffset = () => {
  const h = document.querySelector('.ui-header')
  headerOffset.value = h ? Math.round(h.getBoundingClientRect().height) : 0
}
const activeCategorySlug = ref('')
const pillRowEl          = ref(null)
const isOverflowing      = ref(false)
let _pillObserver        = null

const checkPillOverflow = () => {
  if (!pillRowEl.value) return
  isOverflowing.value = pillRowEl.value.scrollWidth > pillRowEl.value.clientWidth
}

watch(isOverflowing, (v) => { if (!v) catSheetOpen.value = false })
watch(visibleCategories, () => nextTick(checkPillOverflow))

/** Auto-scroll the pill row so the active pill is always centred */
const syncPillScroll = (slug) => {
  nextTick(() => {
    const pill = pillRowEl.value?.querySelector(`[data-cat-pill="${slug}"]`)
    if (pill) pill.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' })
  })
}

watch(activeCategorySlug, syncPillScroll)

/** Scroll listener — updates activeCategorySlug as the user scrolls */
const updateActiveCategory = () => {
  const cats = visibleCategories.value
  const navEl = document.querySelector('.ui-menu-category-nav')
  const OFFSET = headerOffset.value + (navEl ? navEl.offsetHeight : 0) + 12
  for (let i = cats.length - 1; i >= 0; i--) {
    const el = document.getElementById(`section-${cats[i].slug}`)
    if (!el) continue
    if (el.getBoundingClientRect().top + window.scrollY <= window.scrollY + OFFSET + 10) {
      if (activeCategorySlug.value !== cats[i].slug) {
        activeCategorySlug.value = cats[i].slug
      }
      return
    }
  }
  if (cats.length && activeCategorySlug.value !== cats[0].slug) {
    activeCategorySlug.value = cats[0].slug
  }
}

/** Tap category pill → smooth scroll to its section */
const scrollToSection = (slug) => {
  menuSearchQuery.value = ''        // clear search so sections are visible
  activeCategorySlug.value = slug  // optimistic update
  nextTick(() => {
    const el = document.getElementById(`section-${slug}`)
    if (!el) return
    const navEl = document.querySelector('.ui-menu-category-nav')
    const OFFSET = headerOffset.value + (navEl ? navEl.offsetHeight : 0) + 8
    const top = el.getBoundingClientRect().top + window.scrollY - OFFSET
    window.scrollTo({ top, behavior: 'smooth' })
  })
  try { navigator.vibrate?.(10) } catch { /* not supported */ }
}

// ── Lazy dish loading per section ────────────────────────────────────────────
const loadedSlugs = ref(new Set())
let loadObserver = null

const registerSection = (el, slug) => {
  if (!el) return
  if (loadObserver && !loadedSlugs.value.has(slug)) {
    loadObserver.observe(el)
  }
}

// ── Sync / initialise selection ──────────────────────────────────────────────
const syncSelection = () => {
  if (!superCategories.value.length) { selectedSuperCategorySlug.value = ''; return }
  // When a menuSlug prop is provided (route /m/:menuSlug), lock to that menu
  if (props.menuSlug && superCategories.value.some(g => g.slug === props.menuSlug)) {
    selectedSuperCategorySlug.value = props.menuSlug
  } else if (!superCategories.value.some(g => g.slug === selectedSuperCategorySlug.value)) {
    selectedSuperCategorySlug.value = String(superCategories.value[0]?.slug || '')
  }
  if (visibleCategories.value.length && !activeCategorySlug.value) {
    activeCategorySlug.value = visibleCategories.value[0].slug
  }
}

// ── Lifecycle ────────────────────────────────────────────────────────────────
const applyMenuTheme = (restaurantTheme) => {
  // Default to 'dark' so first-time visitors always start in dark mode.
  // 'system' is only active if the user explicitly toggled to it.
  let userPref = 'dark'
  try { userPref = localStorage.getItem('ui-color-scheme') || 'dark' } catch { /* blocked storage: keep dark */ }
  if (userPref === 'dark') {
    document.documentElement.removeAttribute('data-menu-theme')
    return
  }
  // userPref === 'system' — follow OS; restaurantTheme drives which light palette to use
  const osDark = window.matchMedia('(prefers-color-scheme: dark)').matches
  if (osDark) document.documentElement.removeAttribute('data-menu-theme')
  else document.documentElement.setAttribute('data-menu-theme', restaurantTheme || 'light')
}

watch(menuTheme, applyMenuTheme, { immediate: true })
watch([superCategories, menuCategories], syncSelection, { immediate: true })

// React to route prop changes (e.g. navigating directly from one menu to another)
watch(() => props.menuSlug, (slug) => {
  if (slug) {
    activeCategorySlug.value = ''
    syncSelection()
  }
})

watch(() => currentLocale.value, () => menu.fetchCategories(true))

// When super-category filter changes, reset to first section
watch(selectedSuperCategorySlug, () => {
  if (visibleCategories.value.length) {
    activeCategorySlug.value = visibleCategories.value[0].slug
  }
})

onMounted(async () => {
  cart.expireStaleContext()
  await resolveTableContext()
  branchStore.load()  // Phase 3 (D3): branch list for the location picker
  if (!menuCategories.value.length) await menu.fetchCategories()
  fetchLoyaltyConfig()  // non-blocking — teaser fades in when data arrives
  // Server-source reorder history so "Order again" survives a device switch /
  // cleared storage (merges account-bound orders into cart.recentOrders).
  hydrateServerHistory()  // non-blocking, best-effort

  syncSelection()

  // ① Pre-load first 3 categories immediately
  const cats = visibleCategories.value
  const preload = Math.min(3, cats.length)
  for (let i = 0; i < preload; i++) {
    const slug = cats[i].slug
    loadedSlugs.value.add(slug)
    if (!menu.dishes[slug]) menu.fetchDishesByCategory(slug)
  }
  if (cats.length) activeCategorySlug.value = cats[0].slug

  // ② IntersectionObserver — lazy-load remaining sections
  loadObserver = new IntersectionObserver(entries => {
    entries.forEach(entry => {
      if (!entry.isIntersecting) return
      const slug = entry.target.dataset?.slug
      if (slug && !loadedSlugs.value.has(slug)) {
        loadedSlugs.value.add(slug)
        if (!menu.dishes[slug]) menu.fetchDishesByCategory(slug)
      }
      loadObserver.unobserve(entry.target)
    })
  }, { rootMargin: '400px 0px' })

  // ③ Scroll listener for active pill tracking
  window.addEventListener('scroll', updateActiveCategory, { passive: true })
  measureHeaderOffset()
  nextTick(measureHeaderOffset)  // re-measure after the layout settles
  window.addEventListener('resize', measureHeaderOffset, { passive: true })

  // ④ Pill-row overflow detector
  await nextTick()
  checkPillOverflow()
  _pillObserver = new ResizeObserver(checkPillOverflow)
  if (pillRowEl.value) _pillObserver.observe(pillRowEl.value)

  trackEvent('menu_view', { source: 'customer_menu_browse' })
})

onUnmounted(() => {
  loadObserver?.disconnect()
  _pillObserver?.disconnect()
  window.removeEventListener('scroll', updateActiveCategory)
  window.removeEventListener('resize', measureHeaderOffset)
  // NOTE: do NOT remove data-menu-theme here.
  // CustomerLayout's route watcher fires before this hook runs, so removing
  // the attribute here would undo the theme already re-applied by applyColorScheme().
  clearInterval(_waiterCooldownTimer)
})

// ── Utilities ────────────────────────────────────────────────────────────────
const toggleAllergenFilter = (allergen) => {
  const idx = selectedAllergenFilter.value.indexOf(allergen)
  if (idx === -1) selectedAllergenFilter.value = [...selectedAllergenFilter.value, allergen]
  else selectedAllergenFilter.value = selectedAllergenFilter.value.filter(a => a !== allergen)
}

const handleHeroImageError  = e => withImageFallback(e)
const handleLogoImageError  = e => withImageFallback(e)
</script>

<style scoped>
/* Categories all-sheet slide-down */
.cat-sheet-enter-active { transition: opacity 160ms ease, transform 160ms cubic-bezier(0.22,1,0.36,1); }
.cat-sheet-leave-active { transition: opacity 120ms ease, transform 120ms ease; }
.cat-sheet-enter-from   { opacity: 0; transform: translateY(-6px); }
.cat-sheet-leave-to     { opacity: 0; transform: translateY(-4px); }

/* Cart bar slide-up / fade transition */
.cart-bar-enter-active {
  transition: opacity 220ms ease, transform 220ms cubic-bezier(0.22,1,0.36,1);
}
.cart-bar-leave-active {
  transition: opacity 160ms ease, transform 160ms ease;
}
.cart-bar-enter-from {
  opacity: 0;
  transform: translateY(10px) scale(0.97);
}
.cart-bar-leave-to {
  opacity: 0;
  transform: translateY(6px) scale(0.98);
}
</style>
