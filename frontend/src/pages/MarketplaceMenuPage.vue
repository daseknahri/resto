<template>
  <div class="min-h-dvh bg-slate-950 ui-dock-cart-clearance">
    <!-- Single max-width shell — all content lives inside this wrapper -->
    <div class="mx-auto max-w-3xl px-4">

    <!-- Back link -->
    <div class="pt-5">
      <router-link
        to="/order"
        class="inline-flex items-center gap-1 text-xs text-slate-400 transition-colors hover:text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 rounded"
      >
        <svg aria-hidden="true" viewBox="0 0 16 16" class="h-3.5 w-3.5 shrink-0 rtl:scale-x-[-1]" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M10 12L6 8l4-4" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        {{ t('mktMenu.backToList') }}
      </router-link>
    </div>

    <!-- Loading skeleton -->
    <div v-if="loading" class="py-5 space-y-5" aria-busy="true" :aria-label="t('common.loading')">
      <!-- Restaurant header skeleton -->
      <div class="ui-hero-ribbon animate-pulse flex items-start gap-4 p-4">
        <div class="h-16 w-16 shrink-0 rounded-xl bg-slate-800/70" />
        <div class="flex-1 space-y-2.5 pt-1">
          <div class="h-5 w-40 rounded-lg bg-slate-700/60" />
          <div class="h-3 w-56 rounded bg-slate-800/50" />
          <div class="flex gap-2">
            <div class="h-5 w-16 rounded-full bg-slate-800/50" />
            <div class="h-5 w-20 rounded-full bg-slate-800/40" />
          </div>
        </div>
      </div>
      <!-- Category + dish skeletons -->
      <div v-for="i in 2" :key="i" class="space-y-3">
        <div class="h-3.5 w-28 rounded bg-slate-700/50 animate-pulse" />
        <div v-for="j in 3" :key="j" class="ui-panel animate-pulse flex items-center justify-between gap-3 p-3">
          <div class="space-y-1.5">
            <div class="h-3.5 w-36 rounded bg-slate-700/60" />
            <div class="h-2.5 w-52 rounded bg-slate-800/50" />
            <div class="h-5 w-14 rounded-full bg-slate-700/40" />
          </div>
          <div class="h-14 w-14 shrink-0 rounded-xl bg-slate-800/60" />
        </div>
      </div>
    </div>

    <!-- Not found (permanent 404 — this slug has no storefront; Retry would only re-404) -->
    <div v-else-if="notFound" class="py-8">
      <div class="ui-empty-state text-center space-y-1">
        <p class="text-sm font-semibold text-slate-100">{{ t('mktMenu.notFoundTitle') }}</p>
        <p class="text-xs text-slate-400">{{ t('mktMenu.notFoundBody') }}</p>
        <router-link
          :to="{ name: 'marketplace' }"
          class="ui-btn-outline ui-press mt-3 inline-flex items-center gap-1.5 px-5 py-2 text-sm"
        >{{ t('mktMenu.notFoundCta') }}</router-link>
      </div>
    </div>

    <!-- Error -->
    <div v-else-if="fetchError" role="alert" class="py-8">
      <div class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
          <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
        </svg>
        <p class="flex-1 text-sm text-red-300">{{ t('mktMenu.error') }}</p>
        <button
          class="shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10 ui-touch-target"
          @click="fetchMenu"
        >{{ t('common.retry') }}</button>
      </div>
    </div>

    <template v-else-if="restaurant">
      <!-- Restaurant header / about section (presentational; RISK FE-2) -->
      <MarketplaceMenuHeader
        :restaurant="restaurant"
        :prep-eta="prepEta"
        :today-hours="todayHours"
        :weekly-hours="weeklyHours"
        :menu-link-copied="menuLinkCopied"
        :fmt-price="fmtPrice"
        :business-icon="businessIcon"
        @share="shareRestaurant"
      />

      <!-- Fulfillment type quick-switch (shown when restaurant supports delivery) -->
      <div
        v-if="restaurant?.delivery_enabled"
        class="ui-reveal mx-4 mb-2 flex items-center gap-2 rounded-xl border border-slate-700/60 bg-slate-900/50 p-1"
        :style="{ '--ui-delay': '20ms' }"
        role="group"
        :aria-label="t('mktMenu.fulfillmentLabel')"
      >
        <button
          class="flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors"
          :class="form.fulfillment_type === 'pickup' ? 'bg-[var(--color-secondary)] text-white' : 'text-slate-400 hover:text-slate-200'"
          :aria-pressed="form.fulfillment_type === 'pickup'"
          @click="form.fulfillment_type = 'pickup'"
        >
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 shrink-0" aria-hidden="true"><path d="M8 2a4 4 0 1 0 0 8A4 4 0 0 0 8 2z"/><path d="M3.5 14c0-2.485 2.015-4.5 4.5-4.5s4.5 2.015 4.5 4.5"/></svg>
          {{ t('mktMenu.fulfillmentPickup') }}
        </button>
        <button
          class="flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors"
          :class="form.fulfillment_type === 'delivery' ? 'bg-[var(--color-secondary)] text-white' : 'text-slate-400 hover:text-slate-200'"
          :aria-pressed="form.fulfillment_type === 'delivery'"
          @click="form.fulfillment_type = 'delivery'"
        >
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 shrink-0" aria-hidden="true"><path d="M1.5 10.5h9m-9 0V6.5l2-4h6l2 4v4m-9 0a1.5 1.5 0 1 0 3 0m6-4.5h2.5l.5 4.5H13m0 0a1.5 1.5 0 1 0-3 0"/></svg>
          {{ t('mktMenu.fulfillmentDelivery') }}
        </button>
      </div>

      <!-- Flash sale banner (presentational; RISK FE-2). Owns its 1s countdown timer
           (H-2 perf) and emits `ended` when the sale hits 0 so we clear it here. -->
      <MarketplaceMenuFlashSaleBanner
        v-if="restaurant.flash_sale"
        :flash-sale="restaurant.flash_sale"
        @ended="onFlashSaleEnded"
      />

      <!-- Loyalty points teaser — shown when signed in + loyalty enabled (presentational; RISK FE-2) -->
      <MarketplaceMenuLoyaltyTeaser
        v-if="loyaltyConfig?.enabled && customerStore.isAuthenticated"
        :points="loyaltyPoints"
        :earn-projection="loyaltyEarnProjection"
        :available="loyaltyAvailable"
      />

      <!-- Customer reviews rail (presentational; RISK FE-2) -->
      <MarketplaceMenuReviews
        v-if="restaurant.recent_reviews?.length"
        :reviews="restaurant.recent_reviews"
      />

      <!-- Sticky category/search/allergen-filter nav (presentational; RISK FE-2) -->
      <MarketplaceMenuCategoryNav
        :categories="allCategories"
        :active-category-id="activeCatId"
        :search-query="mktSearchQuery"
        :is-search-active="isMktSearchActive"
        :available-allergens="availableAllergens"
        :selected-allergens="selectedAllergenFilter"
        :allergen-hidden-count="allergenHiddenCount"
        @select-category="scrollToCategory"
        @search-input="mktSearchQuery = $event"
        @clear-search="mktSearchQuery = ''"
        @toggle-allergen="toggleAllergenFilter"
      />

      <!-- Menu -->
      <section class="space-y-8">

        <!-- ── Search results (query active) ─────────────────────────────── -->
        <template v-if="isMktSearchActive">
          <template v-if="mktSearchResults.length">
            <p class="text-[11px] font-semibold uppercase tracking-widest text-slate-500">
              {{ t('mktMenu.searchResultsKicker') }}
              <span class="ms-1.5 font-normal normal-case tabular-nums text-slate-600">({{ mktTotalSearchCount }})</span>
            </p>
            <div v-for="group in mktSearchResults" :key="group.catName" class="space-y-2.5">
              <h2 class="flex items-center gap-2 text-xs font-semibold uppercase tracking-widest text-slate-500">
                <span class="h-px w-4 shrink-0 rounded-full" style="background:var(--color-secondary)" aria-hidden="true" />
                {{ group.catName }}
              </h2>
              <article
                v-for="dish in group.dishes"
                :key="dish.slug"
                class="ui-panel ui-surface-lift group flex items-start gap-3.5 p-3.5"
                :class="{ 'opacity-50': !isDishOrderable(dish) }"
              >
                <div
                  class="relative h-20 w-20 shrink-0 overflow-hidden rounded-xl bg-slate-800/50 flex items-center justify-center cursor-pointer"
                  role="button"
                  :aria-label="dish.name"
                  tabindex="0"
                  @click="openOptionPanel(dish)"
                  @keydown.enter="openOptionPanel(dish)"
                  @keydown.space.prevent="openOptionPanel(dish)"
                >
                  <img v-if="dish.image_url" :src="dish.image_url" :alt="dish.name" loading="lazy" decoding="async" class="h-full w-full object-cover transition-transform duration-300 group-hover:scale-105" @error="$event.target.style.display='none'" />
                  <span v-else aria-hidden="true" class="text-2xl select-none">🍴</span>
                  <!-- Sold-out frosted overlay on thumbnail -->
                  <div
                    v-if="!isDishOrderable(dish)"
                    class="pointer-events-none absolute inset-0 z-10 flex items-center justify-center bg-slate-950/60 backdrop-blur-[2px]"
                    aria-hidden="true"
                  >
                    <span class="rounded-full border border-slate-600/40 bg-slate-900/80 px-1.5 py-px text-[8px] font-bold uppercase tracking-widest text-slate-400">
                      {{ dishUnavailableLabel(dish) }}
                    </span>
                  </div>
                </div>
                <div class="flex-1 min-w-0">
                  <p class="text-sm font-semibold text-slate-100 leading-snug cursor-pointer hover:text-white transition-colors" :title="dish.name" @click="openOptionPanel(dish)">{{ dish.name }}</p>
                  <p v-if="dish.description" class="mt-0.5 text-xs text-slate-500 line-clamp-2 leading-relaxed" :title="dish.description">{{ dish.description }}</p>
                  <!-- Dietary tags -->
                  <div v-if="dish.tags?.length" class="mt-1.5 flex flex-wrap gap-1">
                    <span
                      v-for="tag in dish.tags.slice(0, 3)"
                      :key="tag"
                      class="rounded-full border px-1.5 py-0.5 text-[10px] font-medium"
                      :class="tagBadgeClass(tag)"
                    >{{ t(`dishPage.tag_${tag}`) }}</span>
                  </div>
                  <div class="mt-2 flex items-center justify-between gap-2">
                    <!-- Price: happy-hour > flash-sale > regular -->
                    <span v-if="isQuoteMode(dish) || isPriceOnRequest(dish)" class="rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">{{ t('menu.priceOnRequest') }}</span>
                    <span v-else-if="dish.happy_hour && Number(dish.effective_price) < Number(dish.price)" class="flex flex-col items-start gap-0.5">
                      <span class="flex items-baseline gap-1.5">
                        <span class="text-sm font-bold tabular-nums text-[var(--color-secondary)]">{{ fmtPrice(dish.effective_price) }}</span>
                        <span class="text-[11px] tabular-nums text-slate-500 line-through">{{ fmtPrice(dish.price) }}</span>
                      </span>
                      <span class="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">-{{ dish.happy_hour.percent_off }}% <template v-if="hhMinutesLeft(dish.happy_hour.ends_at) !== null">{{ t('happyHour.endsIn', { min: hhMinutesLeft(dish.happy_hour.ends_at) }) }}</template><template v-else>{{ t('happyHour.until', { time: dish.happy_hour.ends_at }) }}</template></span>
                    </span>
                    <span v-else-if="flashSalePct" class="flex flex-col items-start gap-0.5">
                      <span class="flex items-baseline gap-1.5">
                        <span class="text-[11px] tabular-nums text-amber-200/50 line-through">{{ fmtPrice(dish.price) }}</span>
                        <span class="text-sm font-bold tabular-nums text-amber-400">{{ fmtPrice(dishSalePrice(dish.price)) }}</span>
                      </span>
                      <span class="rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">-{{ flashSalePct }}%</span>
                    </span>
                    <span v-else class="text-sm font-bold tabular-nums text-[var(--color-secondary)]">{{ fmtPrice(dish.price) }}</span>
                    <!-- Share dish icon -->
                    <button
                      class="ui-press ms-auto me-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-slate-500 transition hover:text-slate-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-slate-500/50"
                      :aria-label="`${t(shareItemLabelKey(restaurant.value?.business_type))} ${dish.name}`"
                      @click.stop="shareDish(dish)"
                    >
                      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" class="h-3.5 w-3.5 shrink-0" aria-hidden="true"><circle cx="12" cy="3" r="1.5"/><circle cx="4" cy="8" r="1.5"/><circle cx="12" cy="13" r="1.5"/><path d="M5.5 8.9l5 2.7M10.5 4.1l-5 2.7"/></svg>
                    </button>
                    <!-- Inline qty stepper once in cart, plain add button otherwise -->
                    <div v-if="cartQty(dish.slug)" class="inline-flex shrink-0 items-center gap-0.5 rounded-full border border-slate-700/60 bg-slate-900/70 px-0.5">
                      <button
                        class="ui-press ui-tap-expand flex h-7 w-7 items-center justify-center rounded-full text-slate-400 transition hover:text-slate-200 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/60"
                        :aria-label="`${t('dishPage.decreaseQuantity')} ${dish.name}`"
                        @click="removeFromCart(dish.slug)"
                      >
                        <svg viewBox="0 0 12 12" class="h-3 w-3 shrink-0" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" fill="none" aria-hidden="true"><path d="M2 6h8"/></svg>
                      </button>
                      <span class="min-w-[1.25rem] text-center text-sm font-bold tabular-nums text-white" aria-live="polite" aria-atomic="true">{{ cartQtyLabel(dish) }}</span>
                      <button
                        class="ui-press ui-tap-expand flex h-7 w-7 items-center justify-center rounded-full text-[var(--color-secondary)] transition hover:opacity-80 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/60"
                        :aria-label="`${t('dishPage.increaseQuantity')} ${dish.name}`"
                        @click="addToCart(dish)"
                      >
                        <svg viewBox="0 0 12 12" class="h-3 w-3 shrink-0" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" fill="none" aria-hidden="true"><path d="M6 1v10M1 6h10"/></svg>
                      </button>
                    </div>
                    <button
                      v-else-if="isDishOrderable(dish)"
                      class="ui-press inline-flex items-center gap-1.5 rounded-full bg-[var(--color-secondary)] px-3.5 py-1.5 text-xs font-bold text-slate-950 transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50 ui-touch-target"
                      :aria-label="`${t('mktMenu.addToCart')} ${dish.name}`"
                      @click="addToCart(dish)"
                    >
                      <svg viewBox="0 0 12 12" class="h-3 w-3 shrink-0" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" fill="none" aria-hidden="true"><path d="M6 1v10M1 6h10"/></svg>
                      {{ t('mktMenu.addToCart') }}
                    </button>
                    <span
                      v-else
                      class="inline-flex items-center rounded-full border border-slate-700/50 bg-slate-800/60 px-2.5 py-1 text-[10px] font-semibold text-slate-500"
                    >{{ dishUnavailableLabel(dish) }}</span>
                  </div>
                </div>
              </article>
            </div>
          </template>
          <div
            v-else
            class="flex flex-col items-center gap-3 rounded-2xl border border-slate-800/50 bg-slate-900/30 px-4 py-12 text-center"
          >
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" class="h-10 w-10 text-slate-700" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.25"/><path d="M13 13 17 17"/></svg>
            <div>
              <p class="text-sm font-medium text-slate-300">{{ t('mktMenu.noMatchDish') }}</p>
              <p class="mt-0.5 text-xs text-slate-600">{{ t(searchNoMatchHintKey(restaurant.value?.business_type), { q: mktSearchQuery }) }}</p>
            </div>
            <button type="button" class="rounded-full border border-slate-700/60 bg-slate-800/40 px-4 py-1.5 text-xs font-medium text-slate-300 transition-colors hover:border-slate-600 hover:text-white" @click="mktSearchQuery = ''">{{ t(browseAllLabelKey(restaurant.value?.business_type)) }}</button>
          </div>
        </template>

        <!-- ── Normal category sections (search inactive) ─────────────────── -->
        <template v-else>
          <!-- Empty menu state (no dishes at all) -->
          <div
            v-if="!restaurant.super_categories?.length"
            class="ui-empty-state text-center space-y-1"
          >
            <p class="text-sm font-semibold text-slate-100">{{ t('mktMenu.menuEmpty', { catalog }) }}</p>
            <p class="text-xs text-slate-400">{{ t('mktMenu.menuEmptyBody') }}</p>
            <router-link
              :to="{ name: 'marketplace' }"
              class="ui-btn-outline ui-press mt-3 inline-flex items-center gap-1.5 px-5 py-2 text-sm"
            >{{ t('mktMenu.menuEmptyBrowseOther') }}</router-link>
          </div>
          <!-- No dishes pass the active allergen filter -->
          <div
            v-else-if="selectedAllergenFilter.length && !filteredSuperCategories.length"
            class="flex flex-col items-center gap-3 rounded-2xl border border-slate-800/50 bg-slate-900/30 px-4 py-12 text-center"
          >
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" class="h-10 w-10 text-slate-700" aria-hidden="true"><circle cx="10" cy="10" r="7.5"/><path d="M7 10h6M10 7v6"/><path d="M14 6 6 14" stroke-width="1.8"/></svg>
            <p class="text-sm font-medium text-slate-400">{{ t('mktMenu.noMatchDish') }}</p>
            <button
              type="button"
              class="text-xs text-slate-500 underline transition-colors hover:text-slate-300"
              @click="selectedAllergenFilter = []; try { localStorage.removeItem(ALLERGEN_KEY) } catch {}"
            >{{ t('mktMenu.searchClear') }}</button>
          </div>

          <!-- Favourites horizontal rail -->
          <div v-if="favoriteDishes.length" class="space-y-2">
            <p class="ui-kicker">{{ t('mktMenu.favourites') }}</p>
            <div class="flex gap-2.5 overflow-x-auto pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              <button
                v-for="fd in favoriteDishes"
                :key="fd.slug"
                type="button"
                class="ui-press flex shrink-0 flex-col items-start gap-1.5 rounded-2xl border border-rose-500/20 bg-rose-500/5 p-2.5 text-start transition hover:bg-rose-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/40"
                :class="{ 'opacity-50': !isDishOrderable(fd) }"
                style="min-width: 110px; max-width: 140px"
                @click="openOptionPanel(fd)"
              >
                <div
                  v-if="fd.image_url"
                  class="h-12 w-full rounded-xl bg-cover bg-center"
                  :style="{ backgroundImage: `url(${fd.image_url})` }"
                  aria-hidden="true"
                />
                <div v-else class="flex h-12 w-full items-center justify-center rounded-xl bg-rose-500/10 text-xl" aria-hidden="true">❤️</div>
                <p class="line-clamp-2 text-[11px] font-semibold leading-snug text-slate-100">{{ fd.name }}</p>
                <p v-if="!isDishOrderable(fd)" class="text-[10px] font-semibold text-slate-500">{{ dishUnavailableLabel(fd) }}</p>
                <p v-else class="text-[10px] font-bold tabular-nums text-[var(--color-secondary)]">{{ fmtPrice(fd.effective_price || fd.price) }}</p>
              </button>
            </div>
          </div>

          <!-- Recently viewed horizontal rail -->
          <div v-if="recentlyViewed.length" class="space-y-2">
            <p class="ui-kicker">{{ t('mktMenu.recentlyViewed') }}</p>
            <div class="flex gap-2.5 overflow-x-auto pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              <button
                v-for="rd in recentlyViewed"
                :key="rd.slug"
                type="button"
                class="ui-press flex shrink-0 flex-col items-start gap-1.5 rounded-2xl border border-slate-700/40 bg-slate-800/50 p-2.5 text-start transition hover:bg-slate-700/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
                :class="{ 'opacity-50': !rd.is_available }"
                style="min-width: 110px; max-width: 140px"
                @click="openOptionPanel(rd)"
              >
                <div
                  v-if="rd.image_url"
                  class="h-12 w-full rounded-xl bg-cover bg-center"
                  :style="{ backgroundImage: `url(${rd.image_url})` }"
                  aria-hidden="true"
                />
                <div v-else class="flex h-12 w-full items-center justify-center rounded-xl bg-slate-700/50 text-xl" aria-hidden="true">🍽</div>
                <p class="line-clamp-2 text-[11px] font-semibold leading-snug text-slate-100">{{ rd.name }}</p>
                <p v-if="!rd.is_available" class="text-[10px] font-semibold text-slate-500">{{ t('mktMenu.soldOut') }}</p>
                <p v-else class="text-[10px] font-bold tabular-nums text-[var(--color-secondary)]">{{ fmtPrice(rd.effective_price || rd.price) }}</p>
              </button>
            </div>
          </div>

          <div
            v-for="sc in filteredSuperCategories"
            :key="sc.id"
          >
            <p class="ui-kicker mb-2">{{ sc.name }}</p>
            <div
              v-for="cat in sc.categories"
              :id="`mkt-cat-${cat.id}`"
              :key="cat.id"
              :data-mkt-cat="cat.id"
              class="mb-6 scroll-mt-16"
            >
              <h2 class="mb-2.5 text-sm font-semibold text-slate-300">{{ cat.name }}</h2>
              <div class="space-y-2.5">
                <article
                  v-for="(dish, dishIndex) in cat.dishes"
                  :key="dish.slug"
                  class="ui-panel ui-surface-lift ui-reveal group flex items-start gap-3.5 p-3.5"
                  :class="{ 'opacity-50': !isDishOrderable(dish) }"
                  :style="{ '--ui-delay': `${Math.min(dishIndex, 9) * 28}ms` }"
                >
                  <!-- Image (clickable → detail/option sheet) -->
                  <div
                    class="relative h-20 w-20 shrink-0 overflow-hidden rounded-xl bg-slate-800/50 flex items-center justify-center cursor-pointer"
                    role="button"
                    :aria-label="dish.name"
                    tabindex="0"
                    @click="openOptionPanel(dish)"
                    @keydown.enter="openOptionPanel(dish)"
                    @keydown.space.prevent="openOptionPanel(dish)"
                  >
                    <img
                      v-if="dish.image_url"
                      :src="dish.image_url"
                      :alt="dish.name"
                      loading="lazy"
                      decoding="async"
                      class="h-full w-full object-cover transition-transform duration-300 group-hover:scale-105"
                      @error="$event.target.style.display='none'"
                    />
                    <span v-else aria-hidden="true" class="text-2xl select-none">🍴</span>
                    <!-- Sold-out frosted overlay on thumbnail -->
                    <div
                      v-if="!isDishOrderable(dish)"
                      class="pointer-events-none absolute inset-0 z-10 flex items-center justify-center bg-slate-950/60 backdrop-blur-[2px]"
                      aria-hidden="true"
                    >
                      <span class="rounded-full border border-slate-600/40 bg-slate-900/80 px-1.5 py-px text-[8px] font-bold uppercase tracking-widest text-slate-400">
                        {{ dishUnavailableLabel(dish) }}
                      </span>
                    </div>
                  </div>
                  <!-- Info -->
                  <div class="flex-1 min-w-0">
                    <p class="text-sm font-semibold text-slate-100 leading-snug cursor-pointer hover:text-white transition-colors" :title="dish.name" @click="openOptionPanel(dish)">{{ dish.name }}</p>
                    <p v-if="dish.description" class="mt-0.5 text-xs text-slate-500 line-clamp-2 leading-relaxed" :title="dish.description">{{ dish.description }}</p>
                    <!-- Dietary tags -->
                    <div v-if="dish.tags?.length" class="mt-1.5 flex flex-wrap gap-1">
                      <span
                        v-for="tag in dish.tags.slice(0, 3)"
                        :key="tag"
                        class="rounded-full border px-1.5 py-0.5 text-[10px] font-medium"
                        :class="tagBadgeClass(tag)"
                      >{{ t(`dishPage.tag_${tag}`) }}</span>
                    </div>
                    <div class="mt-2 flex items-center justify-between gap-2">
                      <!-- Price: happy-hour > flash-sale > regular -->
                      <span v-if="isQuoteMode(dish) || isPriceOnRequest(dish)" class="rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">{{ t('menu.priceOnRequest') }}</span>
                    <span v-else-if="dish.happy_hour && Number(dish.effective_price) < Number(dish.price)" class="flex flex-col items-start gap-0.5">
                        <span class="flex items-baseline gap-1.5">
                          <span class="text-sm font-bold tabular-nums text-[var(--color-secondary)]">{{ fmtPrice(dish.effective_price) }}</span>
                          <span class="text-[11px] tabular-nums text-slate-500 line-through">{{ fmtPrice(dish.price) }}</span>
                        </span>
                        <span class="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">-{{ dish.happy_hour.percent_off }}% <template v-if="hhMinutesLeft(dish.happy_hour.ends_at) !== null">{{ t('happyHour.endsIn', { min: hhMinutesLeft(dish.happy_hour.ends_at) }) }}</template><template v-else>{{ t('happyHour.until', { time: dish.happy_hour.ends_at }) }}</template></span>
                      </span>
                      <span v-else-if="flashSalePct" class="flex flex-col items-start gap-0.5">
                        <span class="flex items-baseline gap-1.5">
                          <span class="text-[11px] tabular-nums text-amber-200/50 line-through">{{ fmtPrice(dish.price) }}</span>
                          <span class="text-sm font-bold tabular-nums text-amber-400">{{ fmtPrice(dishSalePrice(dish.price)) }}</span>
                        </span>
                        <span class="rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">-{{ flashSalePct }}%</span>
                      </span>
                      <span v-else class="text-sm font-bold tabular-nums text-[var(--color-secondary)]">{{ fmtPrice(dish.price) }}</span>
                      <!-- Favorite (heart) button -->
                      <button
                        class="ui-press ms-auto flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition focus-visible:outline-none focus-visible:ring-1"
                        :class="isFavorite(dish.slug)
                          ? 'text-rose-400 focus-visible:ring-rose-500/40'
                          : 'text-slate-500 hover:text-slate-300 focus-visible:ring-slate-500/50'"
                        :aria-label="`${isFavorite(dish.slug) ? t('mktMenu.unfavorite') : t('mktMenu.favorite')} ${dish.name}`"
                        :aria-pressed="isFavorite(dish.slug)"
                        @click.stop="toggleFavorite(dish)"
                      >
                        <svg viewBox="0 0 16 16" :fill="isFavorite(dish.slug) ? 'currentColor' : 'none'" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" class="h-3.5 w-3.5 shrink-0" aria-hidden="true"><path d="M8 13.5S2 9.5 2 5.5A3 3 0 0 1 8 4a3 3 0 0 1 6 1.5c0 4-6 8-6 8z"/></svg>
                      </button>
                      <!-- Share dish icon -->
                      <button
                        class="ui-press me-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-slate-500 transition hover:text-slate-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-slate-500/50"
                        :aria-label="`${t(shareItemLabelKey(restaurant.value?.business_type))} ${dish.name}`"
                        @click.stop="shareDish(dish)"
                      >
                        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" class="h-3.5 w-3.5 shrink-0" aria-hidden="true"><circle cx="12" cy="3" r="1.5"/><circle cx="4" cy="8" r="1.5"/><circle cx="12" cy="13" r="1.5"/><path d="M5.5 8.9l5 2.7M10.5 4.1l-5 2.7"/></svg>
                      </button>
                      <!-- Inline qty stepper once in cart, plain add button otherwise -->
                      <div v-if="cartQty(dish.slug)" class="inline-flex shrink-0 items-center gap-0.5 rounded-full border border-slate-700/60 bg-slate-900/70 px-0.5">
                        <button
                          class="ui-press ui-tap-expand flex h-7 w-7 items-center justify-center rounded-full text-slate-400 transition hover:text-slate-200 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/60"
                          :aria-label="`${t('dishPage.decreaseQuantity')} ${dish.name}`"
                          @click="removeFromCart(dish.slug)"
                        >
                          <svg viewBox="0 0 12 12" class="h-3 w-3 shrink-0" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" fill="none" aria-hidden="true"><path d="M2 6h8"/></svg>
                        </button>
                        <span class="min-w-[1.25rem] text-center text-sm font-bold tabular-nums text-white" aria-live="polite" aria-atomic="true">{{ cartQtyLabel(dish) }}</span>
                        <button
                          class="ui-press ui-tap-expand flex h-7 w-7 items-center justify-center rounded-full text-[var(--color-secondary)] transition hover:opacity-80 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/60"
                          :aria-label="`${t('dishPage.increaseQuantity')} ${dish.name}`"
                          @click="addToCart(dish)"
                        >
                          <svg viewBox="0 0 12 12" class="h-3 w-3 shrink-0" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" fill="none" aria-hidden="true"><path d="M6 1v10M1 6h10"/></svg>
                        </button>
                      </div>
                      <button
                        v-else-if="isDishOrderable(dish)"
                        class="ui-press inline-flex items-center gap-1.5 rounded-full bg-[var(--color-secondary)] px-3.5 py-1.5 text-xs font-bold text-slate-950 transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50 ui-touch-target"
                        :aria-label="`${t('mktMenu.addToCart')} ${dish.name}`"
                        @click="addToCart(dish)"
                      >
                        <svg viewBox="0 0 12 12" class="h-3 w-3 shrink-0" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" fill="none" aria-hidden="true"><path d="M6 1v10M1 6h10"/></svg>
                        {{ t('mktMenu.addToCart') }}
                      </button>
                      <span
                        v-else
                        class="inline-flex items-center rounded-full border border-slate-700/50 bg-slate-800/60 px-2.5 py-1 text-[10px] font-semibold text-slate-500"
                      >{{ dishUnavailableLabel(dish) }}</span>
                    </div>
                  </div>
                </article>
              </div>
            </div>
          </div>
        </template>
      </section>
    </template>

    </div><!-- /max-w-3xl shell -->

    <!-- Delivery minimum progress strip (shown before checkout opens) -->
    <Transition name="ui-fade">
      <div
        v-if="cart.length && !checkoutOpen && form.fulfillment_type === 'delivery' && deliveryMinGap > 0"
        ref="mktStripRef"
        class="ui-mkt-strip fixed inset-x-3 z-30 mx-auto w-[calc(100%-1.5rem)] max-w-md rounded-t-xl border border-slate-700/60 bg-slate-900/95 px-4 py-2.5 backdrop-blur-sm"
      >
        <div class="flex items-center justify-between gap-2 text-[11px] text-slate-400">
          <span>{{ t('mktMenu.deliveryMinProgress') }}</span>
          <span class="font-semibold text-amber-300">{{ t('mktMenu.deliveryMinAddMore', { amount: fmtPrice(deliveryMinGap) }) }}</span>
        </div>
        <div class="mt-1.5 h-1 overflow-hidden rounded-full bg-slate-700/60">
          <div
            class="h-full rounded-full bg-[var(--color-secondary)] transition-all duration-300"
            :style="{ width: `${Math.min(100, Math.round((cartTotal / deliveryMinOrder) * 100))}%` }"
          />
        </div>
      </div>
    </Transition>

    <!-- Free-delivery progress strip (minimum met, still below the free-delivery threshold) -->
    <Transition name="ui-fade">
      <div
        v-if="cart.length && !checkoutOpen && form.fulfillment_type === 'delivery' && deliveryMinGap === 0 && deliveryFreeGap > 0"
        ref="mktStripRef"
        class="ui-mkt-strip fixed inset-x-3 z-30 mx-auto w-[calc(100%-1.5rem)] max-w-md rounded-t-xl border border-slate-700/60 bg-slate-900/95 px-4 py-2.5 backdrop-blur-sm"
      >
        <div class="flex items-center justify-between gap-2 text-[11px] text-slate-400">
          <span>{{ t('mktMenu.freeDelivery') }}</span>
          <span class="font-semibold text-emerald-300">{{ t('mktMenu.deliveryFreeAddMore', { amount: fmtPrice(deliveryFreeGap) }) }}</span>
        </div>
        <div class="mt-1.5 h-1 overflow-hidden rounded-full bg-slate-700/60">
          <div
            class="h-full rounded-full bg-emerald-400 transition-all duration-300"
            :style="{ width: `${Math.min(100, Math.round((cartTotal / deliveryPricing.freeOver) * 100))}%` }"
          />
        </div>
      </div>
    </Transition>

    <!-- Cart bottom bar (visible when cart has items AND the restaurant is loaded —
         gated on `restaurant` so the total isn't formatted with the 'MAD' currency
         fallback during the pre-load window, which flashed the wrong symbol on a
         reload with a persisted cart before the real currency was known). -->
    <button
      v-if="cart.length && restaurant && !checkoutOpen"
      ref="checkoutTriggerRef"
      class="ui-cart-bar ui-mkt-cart ui-btn-outline ui-press fixed bottom-0 inset-x-3 z-30 mx-auto w-[calc(100%-1.5rem)] max-w-md justify-between rounded-2xl px-6 py-3.5 text-sm font-bold text-white"
      :aria-label="`${t('mktMenu.checkout')} · ${fmtPrice(cartTotal)}`"
      @click="checkoutOpen = true"
    >
      <span class="rounded-full bg-[var(--color-secondary)]/20 px-2 py-0.5 text-xs tabular-nums text-[var(--color-secondary)]" aria-hidden="true">{{ cartTotalQty }}</span>
      <span>{{ t('mktMenu.checkout') }}</span>
      <span class="tabular-nums text-[var(--color-secondary)]">{{ fmtPrice(cartTotal) }}</span>
    </button>

    <!-- Checkout drawer -->
    <Transition name="slide-up">
      <div
        v-if="checkoutOpen"
        ref="checkoutDialogRef"
        role="dialog"
        aria-modal="true"
        :aria-busy="placing"
        aria-labelledby="marketplace-menu-checkout-dialog-title"
        class="fixed inset-0 z-40 flex flex-col bg-slate-950/95 backdrop-blur-sm overflow-y-auto"
      >
        <div class="mx-auto w-full max-w-md px-4 py-6 space-y-5">
          <!-- Header -->
          <div class="flex items-center justify-between">
            <h2 id="marketplace-menu-checkout-dialog-title" class="text-base font-bold text-white">{{ t('mktMenu.yourOrder') }}</h2>
            <div class="flex items-center gap-2">
              <button
                v-if="cart.length > 1"
                class="ui-press rounded-lg px-2 py-1 text-[11px] font-medium text-slate-500 hover:text-rose-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
                :aria-label="t('mktMenu.clearCart')"
                :disabled="placing"
                @click="clearMktCart"
              >
                {{ t('mktMenu.clearCart') }}
              </button>
              <button
                class="ui-press ui-touch-target flex items-center justify-center rounded-xl border border-slate-700/60 bg-slate-900/60 text-slate-400 transition-colors hover:border-slate-600 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
                :aria-label="t('common.close')"
                :disabled="placing"
                @click="requestCloseCheckout"
              >
                <svg aria-hidden="true" viewBox="0 0 16 16" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M4 4l8 8M12 4l-8 8" stroke-linecap="round" />
                </svg>
              </button>
            </div>
          </div>

          <!-- Unavailable items warning banner -->
          <div
            v-if="unavailableSlugs.size > 0"
            class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-500/30 bg-red-900/15 px-3 py-2.5 text-[11px] font-semibold text-red-300"
            role="alert"
          >
            <p class="min-w-0 flex-1">{{ t('mktMenu.cartHasUnavailableItems') }}</p>
            <button
              type="button"
              class="ui-touch-target shrink-0 rounded-lg border border-red-500/40 bg-red-500/10 px-2.5 py-1 text-xs font-semibold text-red-100 transition-colors hover:bg-red-500/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-500/40"
              @click="removeUnavailable"
            >{{ t('cartPage.removeUnavailableItems') }}</button>
          </div>

          <!-- Cart items (RISK FE-2) -->
          <MarketplaceCheckoutCartItems
            :cart="cart"
            :unavailable-slugs="unavailableSlugs"
            :fmt-price="fmtPrice"
            @decrement="decrementCartLine"
            @increment="incrementCartLine"
          />

          <!-- Fulfillment type (RISK FE-2) -->
          <MarketplaceCheckoutFulfillmentType
            v-model:fulfillment-type="form.fulfillment_type"
            :delivery-enabled="restaurant?.delivery_enabled && !deliveryFeeUnconfigured(restaurant)"
          />

          <!-- Customer info -->
          <div class="space-y-3">
            <div>
              <label for="mkt-name" class="block text-xs font-medium text-slate-400 mb-1">
                {{ t('mktMenu.customerName') }}
              </label>
              <input
                id="mkt-name"
                v-model="form.customer_name"
                type="text"
                autocomplete="name"
                aria-required="true"
                :aria-invalid="fieldErrors.customer_name ? 'true' : undefined"
                aria-describedby="mkt-name-error"
                :placeholder="t('mktMenu.customerNamePlaceholder')"
                class="ui-input"
              />
              <p v-if="fieldErrors.customer_name" id="mkt-name-error" role="alert" class="mt-1 text-xs text-red-300">{{ fieldErrors.customer_name }}</p>
            </div>
            <div>
              <label for="mkt-phone" class="block text-xs font-medium text-slate-400 mb-1">
                {{ t('mktMenu.customerPhone') }}
              </label>
              <input
                id="mkt-phone"
                v-model="form.customer_phone"
                type="tel"
                inputmode="tel"
                autocomplete="tel"
                aria-required="true"
                :aria-invalid="fieldErrors.customer_phone ? 'true' : undefined"
                aria-describedby="mkt-phone-error"
                :placeholder="t('mktMenu.customerPhonePlaceholder')"
                class="ui-input"
              />
              <p v-if="fieldErrors.customer_phone" id="mkt-phone-error" role="alert" class="mt-1 text-xs text-red-300">{{ fieldErrors.customer_phone }}</p>
            </div>
            <!-- Delivery details (address / saved addresses / geolocation / fee) (RISK FE-2) -->
            <MarketplaceCheckoutDelivery
              v-if="form.fulfillment_type === 'delivery'"
              v-model:delivery-address="form.delivery_address"
              v-model:save-address="saveAddressAfterOrder"
              v-model:save-address-label="saveAddressLabel"
              v-model:delivery-lat="form.delivery_lat"
              v-model:delivery-lng="form.delivery_lng"
              v-model:map-link="mktMapLink"
              :is-authenticated="customerStore.isAuthenticated"
              :saved-addresses="mktSavedAddresses"
              :locating="locatingMkt"
              :locate-error="locateError"
              :has-location="validCoord(form.delivery_lat, form.delivery_lng)"
              :out-of-range="deliveryOutOfRange"
              :radius-km="deliveryPricing.radiusKm"
              :fee-is-distance="deliveryFeeIsDistance"
              :delivery-fee="deliveryFee"
              :distance-km="deliveryDistanceKm"
              :per-km="deliveryPricing.perKm"
              :address-error="fieldErrors.delivery_address"
              :fmt-price="fmtPrice"
              @apply-address="applyMktSavedAddress"
              @delete-address="deleteMktSavedAddress"
              @locate="useMyLocation"
              @paste-map-link="pasteMktMapLink"
            />
            <div>
              <label for="mkt-note" class="block text-xs font-medium text-slate-400 mb-1">
                {{ t('mktMenu.note') }}
              </label>
              <input
                id="mkt-note"
                v-model="form.customer_note"
                type="text"
                class="ui-input"
              />
            </div>
            <!-- When: ASAP vs scheduled (RISK FE-2) -->
            <MarketplaceCheckoutSchedule
              v-model:schedule-enabled="scheduleEnabled"
              v-model:scheduled-for="scheduledFor"
              :min-schedule-datetime="minScheduleDatetime"
            />
          </div>

          <!-- Loyalty redemption + earn projection (RISK FE-2) -->
          <MarketplaceCheckoutLoyalty
            v-model:use-loyalty="useLoyalty"
            :available="loyaltyAvailable"
            :points="loyaltyPoints"
            :discount="loyaltyDiscount"
            :earn-enabled="loyaltyConfig?.enabled"
            :earn-projection="loyaltyEarnProjection"
            :fmt-price="fmtPrice"
          />

          <!-- Pay now (marketplace orders are pay-now) (RISK FE-2) -->
          <MarketplaceCheckoutPayNow
            v-if="customerStore.isAuthenticated && orderTotal > 0"
            v-model:payment-method="paymentMethod"
            :cod-eligible="codEligible"
            :cod-confirmation-required="codConfirmationRequired"
            :cod-chosen="codChosen"
            :schedule-blocks-cash="scheduleBlocksCash"
            :business-type="restaurant?.business_type"
            :wallet-unavailable="walletUnavailable"
            :wallet-covers-total="walletCoversTotal"
            :wallet-balance="customer?.wallet_balance || 0"
            :currency="restaurant?.currency"
            :order-total="orderTotal"
            :wallet-balance-num="walletBalanceNum"
            :fmt-price="fmtPrice"
          />

          <!-- Guest + pickup: the server rejects any guest pickup/delivery order with a payable
               total (403 auth_required — pickup and delivery are wallet-paid), so prompt the
               sign-in up front instead of promising a pay-in-person option that doesn't exist.
               (Guest + delivery gets the same prompt from MarketplaceCheckoutWarnings below.) -->
          <div
            v-if="guestCodChosen && orderTotal > 0"
            class="rounded-xl border border-emerald-500/30 bg-emerald-500/8 px-3 py-2.5"
            role="status"
          >
            <p class="text-xs font-semibold text-emerald-200">{{ t('cartPage.guestCodTitle') }}</p>
            <p class="mt-0.5 text-xs text-emerald-200/80">{{ t('cartPage.guestCodConfirmCallNote') }}</p>
          </div>
          <div
            v-else-if="!customerStore.isAuthenticated && form.fulfillment_type === 'pickup' && orderTotal > 0"
            class="flex items-center gap-2 rounded-xl border border-sky-500/30 bg-sky-500/8 px-3 py-2.5"
            role="status"
          >
            <svg viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4 shrink-0 text-sky-400" aria-hidden="true"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a.75.75 0 000 1.5h.253a.25.25 0 01.244.304l-.459 2.066A1.75 1.75 0 0010.747 15H11a.75.75 0 000-1.5h-.253a.25.25 0 01-.244-.304l.459-2.066A1.75 1.75 0 009.253 9H9z" clip-rule="evenodd"/></svg>
            <p class="flex-1 text-xs font-medium text-sky-200">{{ t('mktMenu.guestSignInToOrder') }}</p>
            <button
              type="button"
              class="ui-touch-target shrink-0 rounded-lg border border-sky-500/40 bg-sky-500/10 px-2.5 py-1 text-xs font-semibold text-sky-100 transition-colors hover:bg-sky-500/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40"
              @click="showAuthModal = true"
            >{{ t('mktMenu.authRequiredSignIn') }}</button>
          </div>

          <!-- Totals (RISK FE-2) -->
          <MarketplaceCheckoutTotals
            :business-type="restaurant?.business_type"
            :prep-eta="checkoutEta"
            :is-open="restaurant?.is_open"
            :is-scheduled="isScheduledOrder"
            :cart-total="cartTotal"
            :fulfillment-type="form.fulfillment_type"
            :delivery-fee-is-distance="deliveryFeeIsDistance"
            :delivery-distance-km="deliveryDistanceKm"
            :delivery-is-free="deliveryIsFree"
            :delivery-fee="deliveryFee"
            :flash-sale-discount="flashSaleDiscount"
            :flash-sale-pct="restaurant?.flash_sale?.discount_pct"
            :auto-promo-discount="autoPromoDiscount"
            :auto-promo-name="autoPromoName"
            :loyalty-discount="loyaltyDiscount"
            :order-total="orderTotal"
            :fmt-price="fmtPrice"
          />

          <!-- Error -->
          <div v-if="checkoutError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
            <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
            <p class="flex-1 text-sm text-red-300">{{ checkoutError }}</p>
          </div>

          <!-- Pre-submit warning panels (min-order / closed / guest-delivery) (RISK FE-2) -->
          <MarketplaceCheckoutWarnings
            :fulfillment-type="form.fulfillment_type"
            :delivery-min-gap="deliveryMinGap"
            :is-closed="closedNeedsSchedule"
            :business-type="restaurant?.business_type"
            :is-authenticated="customerStore.isAuthenticated"
            :guest-cod="guestCodChosen"
            :fmt-price="fmtPrice"
            @sign-in="showAuthModal = true"
          />

          <!-- Submit -->
          <button
            class="ui-btn-primary ui-press w-full justify-center gap-2 py-3.5 text-sm font-bold disabled:opacity-50"
            :disabled="placing || prepayShortfall || deliveryBlocked || needsLocation || deliveryMinGap > 0 || closedNeedsSchedule || unavailableSlugs.size > 0 || !cart.length"
            :aria-busy="placing"
            @click="placeOrder"
          >
            <svg v-if="placing" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-4 w-4 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ placing ? t('mktMenu.placing') : unavailableSlugs.size > 0 ? t('mktMenu.cartHasUnavailableShort') : closedNeedsSchedule ? t('mktMenu.closed') : deliveryBlocked ? t('mktMenu.deliveryOutOfRangeShort') : prepayShortfall ? t(walletUnavailable ? 'mktMenu.walletUnavailableShort' : 'mktMenu.walletTopUpRequiredShort') : needsLocation ? t('mktMenu.needsLocationShort') : deliveryMinGap > 0 ? t('mktMenu.deliveryMinAddMore', { amount: fmtPrice(deliveryMinGap) }) : (isScheduledOrder ? t('mktMenu.scheduleOrder') : t('mktMenu.placeOrder')) }}
          </button>
        </div>
      </div>
    </Transition>

    <!-- Option group selection panel (bottom sheet) (RISK FE-2) -->
    <Transition name="slide-up">
      <MarketplaceOptionGroupSheet
        v-if="activeOptionDish"
        :dish="activeOptionDish"
        :flash-sale-pct="flashSalePct"
        :show-errors="panelShowErrors"
        :valid="optionPanelValid"
        :unit-price="optionPanelUnitPrice"
        :weight-qty="panelWeightKg"
        :fmt-price="fmtPrice"
        :dish-sale-price="dishSalePrice"
        :tag-badge-class="tagBadgeClass"
        :is-option-selected="isOptionSelected"
        :is-group-at-max="isGroupAtMax"
        @toggle="toggleOption"
        @weight-step="stepPanelWeight"
        @confirm="confirmOptionSelection"
        @close="closeOptionPanel"
      />
    </Transition>

    <!-- Inline sign-in modal — triggered when a delivery order requires auth -->
    <CustomerAuthModal
      v-if="showAuthModal"
      @close="showAuthModal = false"
      @authenticated="onAuthenticated"
    />

    <!-- Floating back-to-top button -->
    <Transition name="ui-fade">
      <button
        v-if="showBackToTop && !checkoutOpen"
        ref="mktBackTopRef"
        type="button"
        :class="{ 'ui-mkt-backtop--stack': cart.length && !checkoutOpen }"
        class="ui-mkt-backtop ui-press fixed end-4 z-[1200] flex h-10 w-10 print:hidden items-center justify-center rounded-full border border-slate-700/60 bg-slate-900/90 shadow-lg backdrop-blur-sm text-slate-300 transition hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
        :aria-label="t('mktMenu.backToTop')"
        @click="() => window.scrollTo({ top: 0, behavior: 'smooth' })"
      >
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4" aria-hidden="true"><path d="M4 10l4-4 4 4"/></svg>
      </button>
    </Transition>

  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useI18n } from '../composables/useI18n';
import { useVocabulary } from '../composables/useVocabulary';
import { showsAllergens } from '../lib/verticals';
import { browseAllLabelKey, closedLabelKey, searchNoMatchHintKey, shareItemLabelKey, soldOutToastKey, walletUnavailableLabelKey } from '../lib/deliveryVocab';
import { useCustomerStore } from '../stores/customer';
import CustomerAuthModal from '../components/CustomerAuthModal.vue';
import MarketplaceOptionGroupSheet from '../components/MarketplaceOptionGroupSheet.vue';
import MarketplaceCheckoutCartItems from '../components/MarketplaceCheckoutCartItems.vue';
import MarketplaceCheckoutFulfillmentType from '../components/MarketplaceCheckoutFulfillmentType.vue';
import MarketplaceCheckoutSchedule from '../components/MarketplaceCheckoutSchedule.vue';
import MarketplaceCheckoutLoyalty from '../components/MarketplaceCheckoutLoyalty.vue';
import MarketplaceCheckoutDelivery from '../components/MarketplaceCheckoutDelivery.vue';
import MarketplaceCheckoutPayNow from '../components/MarketplaceCheckoutPayNow.vue';
import MarketplaceCheckoutTotals from '../components/MarketplaceCheckoutTotals.vue';
import MarketplaceCheckoutWarnings from '../components/MarketplaceCheckoutWarnings.vue';
import MarketplaceMenuCategoryNav from '../components/MarketplaceMenuCategoryNav.vue';
import MarketplaceMenuFlashSaleBanner from '../components/MarketplaceMenuFlashSaleBanner.vue';
import MarketplaceMenuHeader from '../components/MarketplaceMenuHeader.vue';
import MarketplaceMenuLoyaltyTeaser from '../components/MarketplaceMenuLoyaltyTeaser.vue';
import MarketplaceMenuReviews from '../components/MarketplaceMenuReviews.vue';
import api from '../lib/api';
import { afterFailedCheckout, checkoutSnapshot, isSameSnapshot, keyForCheckoutSnapshot } from '../lib/checkoutIdempotency';
import { projectLoyaltyEarn } from '../lib/loyaltyEarn';
import { pickBestAutoPromo, promoDiscountAmount } from '../lib/promoPreview';
import { AVG_SPEED_KMH, ROAD_FACTOR, haversineKm, validCoord, parseCoordinateValue, parseCoordinatesFromMapUrl, deliveryFeeUnconfigured } from '../lib/deliveryPricing';
import { cartLineUnavailable, resolveMarketplaceReorderItems } from '../lib/reorder';
import { dishSoldOutByStock, formatWeightQty, isPriceOnRequest, isQuoteMode, isWeightMode, lineQtyAmount, mergeWeightQty, nextWeightQty, packLineFields, stepLineQty, variantAvailable, variantUnitPrice, weightLineFields, weightMinOf } from '../lib/shopCatalog';
import { classifyClosedOrderState } from '../lib/businessHours';
import { useSavedAddresses } from '../composables/useSavedAddresses';
import { useToastStore } from '../stores/toast';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useToastClearance } from '../composables/useToastClearance';
import { useFocusTrap } from '../composables/useFocusTrap';

const { t, formatCurrency, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const route = useRoute();
const router = useRouter();
const customerStore = useCustomerStore();
const toastStore = useToastStore();

const slug = route.params.slug;

// ── State ─────────────────────────────────────────────────────────────────────
const loading = ref(true);
const fetchError = ref(false);
// A 404 (this slug has no storefront) is a PERMANENT miss, not a transient error:
// retrying will always re-404, so it gets its own "not found" state (no Retry, offers
// Browse) instead of the retryable `fetchError` panel.
const notFound = ref(false);
const restaurant = ref(null);

const { catalog } = useVocabulary(() => restaurant.value?.business_type);

// Returns an emoji placeholder icon appropriate for the restaurant's business_type.
const businessIcon = (r) => {
  const type = r?.business_type || 'restaurant';
  if (type === 'cafe') return '☕';
  if (type === 'bakery') return '🥖';
  if (type === 'pharmacy') return '💊';
  if (type === 'retail' || type === 'grocery' || type === 'other') return '🛍️';
  return '🍽️';
};

// ── Happy-hour minutes-left helper (minute resolution) ────────────────────────
const _nowHHMM = ref(new Date().toTimeString().slice(0, 5));
let _hhTick = setInterval(() => { _nowHHMM.value = new Date().toTimeString().slice(0, 5); }, 30_000);
const hhMinutesLeft = (endsAt) => {
  if (!endsAt) return null;
  const [eh, em] = endsAt.split(':').map(Number);
  const [nh, nm] = _nowHHMM.value.split(':').map(Number);
  let diff = (eh * 60 + em) - (nh * 60 + nm);
  if (diff < 0) diff += 1440; // next-day wrap
  return diff <= 120 ? diff : null; // only show when ≤ 2 h left
};
// ── Flash sale end handler ─────────────────────────────────────────────────────
// The banner child (MarketplaceMenuFlashSaleBanner) now owns the 1-second countdown
// timer — H-2 perf fix: a per-second ref in this page re-rendered the whole ~150-dish
// catalog every second during a live sale. When the sale reaches 0 the child emits
// `ended`; dropping `flash_sale` here reverts the per-dish price badges (flashSalePct)
// and the checkout discount (flashSaleDiscount) exactly as the old inline countdown did.
const onFlashSaleEnded = () => {
  if (restaurant.value?.flash_sale) {
    restaurant.value = { ...restaurant.value, flash_sale: null };
  }
};

const checkoutOpen = ref(false);
// Heavy35-A: no close path (X/Escape) while the order POST is in flight --
// the error landed in a closed drawer and the cart could be cleared under
// a placing order. `placing` is declared below; the closure reads it at
// call time, after setup has run.
const requestCloseCheckout = () => { if (placing.value) return; checkoutOpen.value = false; };
const checkoutDialogRef = ref(null);
// Ref to the element that opened the checkout drawer — used to restore focus on close.
const checkoutTriggerRef = ref(null);
const mktStripRef = ref(null);
const mktBackTopRef = ref(null);
useToastClearance(checkoutTriggerRef);
useToastClearance(mktStripRef);
useToastClearance(mktBackTopRef);


// Heavy29-A: shared stack-aware trap; Escape closes only the
// checkout layer (CustomerAuthModal/option sheet above it first).
useFocusTrap(checkoutDialogRef, checkoutOpen, {
  onEscape: () => requestCloseCheckout(),
});

watch(checkoutOpen, async (open) => {
  if (open) {
    if (!cart.value.length) { checkoutOpen.value = false; return; }
  } else {
    // Restore focus to the trigger element so keyboard users are not stranded on <body>.
    await nextTick();
    checkoutTriggerRef.value?.focus();
  }
});
onBeforeUnmount(() => {
  if (_catObserver) { _catObserver.disconnect(); _catObserver = null; }
  clearInterval(_hhTick);
  clearTimeout(_mktSearchDebounce);
  window.removeEventListener('scroll', _onPageScroll);
});
// ── Share restaurant link ─────────────────────────────────────────────────────
const menuLinkCopied = ref(false);
let _menuLinkCopyTimer = null;
const shareRestaurant = async () => {
  const url = window.location.href;
  const title = restaurant.value?.name || '';
  try {
    if (navigator.share) {
      await navigator.share({ title, url });
    } else {
      await navigator.clipboard.writeText(url);
      menuLinkCopied.value = true;
      if (_menuLinkCopyTimer) clearTimeout(_menuLinkCopyTimer);
      _menuLinkCopyTimer = setTimeout(() => { menuLinkCopied.value = false; }, 1800);
    }
  } catch { /* user cancelled share or clipboard denied */ }
};

const shareDish = async (dish) => {
  const url = `${window.location.origin}${window.location.pathname}#dish-${dish.slug}`;
  try {
    if (navigator.share) {
      await navigator.share({ title: dish.name, text: dish.description || dish.name, url });
    } else {
      await navigator.clipboard.writeText(url);
      toastStore.show(t('mktMenu.linkCopied'), 'success', 1600);
    }
  } catch { /* user cancelled or clipboard denied */ }
};

const placing = ref(false);
// Idempotency state of the retryable checkout attempt ({ key, fingerprint, outcomeUnknown };
// null between orders — lib/checkoutIdempotency, L14): a retry of the SAME cart reuses the key
// so the backend replays instead of double-charging; after an unknown outcome the key is kept
// even across edits (that attempt may have charged); after definitive rejections an edited cart
// gets a new key. Reset after a confirmed success.
let checkoutIdem = null;
const checkoutError = ref('');
const showAuthModal = ref(false); // opens when delivery order requires sign-in

// After the customer signs in mid-checkout, retry placing the order automatically.
const onAuthenticated = async () => {
  showAuthModal.value = false;
  checkoutError.value = '';
  await customerStore.fetchCustomer(true);
  fetchMktSavedAddresses(); // load addresses now that the customer is signed in
  placeOrder(); // retry with the newly established session
};

// Fulfillment preference — saved to localStorage per restaurant so returning
// delivery customers don't have to re-select every visit.
const MKT_FULFILLMENT_KEY = `mkt:fulfillment:${slug}`;
const _savedFulfillment = (() => {
  try { return localStorage.getItem(MKT_FULFILLMENT_KEY); } catch { return null; }
})();

// Cart: [{slug, name, price, qty}] — persisted to localStorage so items survive
// tab close / crash and navigation back from the marketplace listing page.
const MKT_CART_KEY = `mkt:cart:${slug}`;
const _savedCart = (() => {
  try { return JSON.parse(localStorage.getItem(MKT_CART_KEY) || 'null'); } catch { return null; }
})();
const cart = ref(Array.isArray(_savedCart) ? _savedCart : []);
watch(cart, (v) => {
  try { localStorage.setItem(MKT_CART_KEY, JSON.stringify(v)); } catch { /* quota */ }
}, { deep: true });

const form = reactive({
  fulfillment_type: 'pickup',
  customer_name: '',
  customer_phone: '',
  delivery_address: '',
  delivery_lat: null,
  delivery_lng: null,
  customer_note: '',
});

// Per-field checkout validation errors (parity with the tenant Cart). Kept separate
// from the global `checkoutError` so an invalid name/phone/address surfaces INLINE at
// the field — on a phone the summary banner can be scrolled off-screen, leaving the
// customer unsure what to fix. `failValidation` also scrolls + focuses the field.
const fieldErrors = reactive({ customer_name: '', customer_phone: '', delivery_address: '' });
const FIELD_INPUT_IDS = { customer_name: 'mkt-name', customer_phone: 'mkt-phone', delivery_address: 'mkt-address' };
const failValidation = (field, message) => {
  fieldErrors[field] = message;
  nextTick(() => {
    if (typeof document === 'undefined') return;
    const el = document.getElementById(FIELD_INPUT_IDS[field]);
    if (!el) return;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    el.focus({ preventScroll: true });
  });
};
// Clear a field's error as the customer edits it, so a fixed field stops showing red.
watch(() => form.customer_name, () => { if (fieldErrors.customer_name) fieldErrors.customer_name = ''; });
watch(() => form.customer_phone, () => { if (fieldErrors.customer_phone) fieldErrors.customer_phone = ''; });
watch(() => form.delivery_address, () => { if (fieldErrors.delivery_address) fieldErrors.delivery_address = ''; });

// Persist the fulfillment type. MUST come after `const form` above: watch()
// evaluates its source getter synchronously at registration, so referencing
// `form` before its declaration throws "Cannot access 'form' before
// initialization" (TDZ) and crashes setup on page load.
watch(() => form.fulfillment_type, (v) => {
  try { localStorage.setItem(MKT_FULFILLMENT_KEY, v); } catch { /* quota */ }
});

// Keep the checkout contact fields pre-filled from the signed-in customer so a
// daily customer never retypes name/phone. The menu-fetch pre-fill (below) only
// runs once and only if the session is already resolved; this watcher also covers
// an async session resolve and a mid-checkout sign-in. Only fills EMPTY fields, so
// it never clobbers something the customer typed.
watch(() => customerStore.customer, (c) => {
  if (!c) return;
  if (!form.customer_name) form.customer_name = c.name || '';
  if (!form.customer_phone) form.customer_phone = c.phone || '';
}, { immediate: true });

// ── Saved addresses (signed-in customers) ────────────────────────────────────
// Saved addresses — shared CRUD in composables/useSavedAddresses; the marketplace keeps its
// auto-select-most-recent behavior on top.
const {
  savedAddresses: mktSavedAddresses,
  saveAddressAfterOrder,
  saveAddressLabel,
  loadSavedAddresses,
  removeSavedAddress,
  persistSavedAddress,
} = useSavedAddresses();

const fetchMktSavedAddresses = async () => {
  await loadSavedAddresses();
  // Auto-select the most recent saved address for a delivery order so a repeat customer
  // doesn't have to tap to pick it (they can still choose another).
  if (form.fulfillment_type === 'delivery' && !form.delivery_address && mktSavedAddresses.value.length) {
    applyMktSavedAddress(mktSavedAddresses.value[0]);
  }
};

const applyMktSavedAddress = (addr) => {
  form.delivery_address = addr.address || '';
  if (addr.lat != null) form.delivery_lat = addr.lat;
  if (addr.lng != null) form.delivery_lng = addr.lng;
};

// Clearing a multi-item cart is irreversible — confirm first, for parity with the tenant
// Cart (which already guards clear-cart). Reuses the shared cartPage.clearCart* copy.
const clearMktCart = async () => {
  if (placing.value) return;
  const ok = await confirm({
    title: t('cartPage.clearCartConfirm'),
    body: t('cartPage.clearCartConfirmBody'),
    confirmLabel: t('cartPage.clearCartConfirmYes'),
    danger: true,
  });
  if (!ok) return;
  cart.value.splice(0);
  checkoutOpen.value = false;
};

const deleteMktSavedAddress = async (id) => {
  // Deleting a saved address is irreversible — confirm first (Cart / CustomerAccount
  // already guard this; the marketplace checkout used to delete on a single tap).
  const ok = await confirm({
    title: t('mktMenu.deleteAddressConfirmTitle'),
    body: t('mktMenu.deleteAddressConfirmBody'),
    danger: true,
  });
  if (!ok) return;
  try {
    await removeSavedAddress(id);
  } catch {
    // Surface the failure instead of swallowing it — the address is still there.
    toastStore.show(t('cartPage.addressDeleteFailed'), 'error');
  }
};

// When the customer switches to delivery, auto-fill their most recent saved
// address if they haven't picked one yet — one less tap for a daily delivery order.
watch(() => form.fulfillment_type, (ft) => {
  if (ft === 'delivery' && !form.delivery_address && mktSavedAddresses.value.length) {
    applyMktSavedAddress(mktSavedAddresses.value[0]);
  }
});

// Capture the customer's coordinates so the delivery fee can be priced by distance.
const locatingMkt = ref(false);
const locateError = ref('');
const useMyLocation = () => {
  locateError.value = '';
  if (!navigator.geolocation) {
    locateError.value = t('mktMenu.locateUnsupported');
    return;
  }
  locatingMkt.value = true;
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      form.delivery_lat = Number(pos.coords.latitude.toFixed(6));
      form.delivery_lng = Number(pos.coords.longitude.toFixed(6));
      locatingMkt.value = false;
    },
    () => {
      locateError.value = t('mktMenu.locateFailed');
      locatingMkt.value = false;
    },
    { enableHighAccuracy: true, timeout: 10000 },
  );
};

// No-GPS fallback (parity with the tenant Cart): a customer who denies geolocation /
// is on desktop can paste a Google/OSM map link or type coordinates. Parsing a valid
// pair sets the delivery coords, which clears `needsLocation` so the order is no longer
// a dead-end. The watch only SETS on a successful parse — it never clears coords the
// customer already captured via GPS.
const mktMapLink = ref('');
watch(mktMapLink, (value) => {
  const parsed = parseCoordinatesFromMapUrl(value);
  if (parsed) {
    form.delivery_lat = parsed.lat;
    form.delivery_lng = parsed.lng;
    locateError.value = '';
  }
});
const pasteMktMapLink = async () => {
  try {
    if (navigator.clipboard?.readText) {
      const text = await navigator.clipboard.readText();
      if (!text?.trim()) {
        toastStore.show(t('cartPage.clipboardEmpty'), 'info');
        return;
      }
      mktMapLink.value = text.trim();
      if (parseCoordinatesFromMapUrl(mktMapLink.value)) {
        toastStore.show(t('cartPage.mapLinkPasted'), 'success');
      }
    } else {
      // Clipboard API unavailable — the customer can paste manually into the field.
      toastStore.show(t('cartPage.pasteMapLinkManually'), 'info');
    }
  } catch {
    // Permission denied — fall back to manual paste into the field.
    toastStore.show(t('cartPage.pasteMapLinkManually'), 'info');
  }
};

// Advance/scheduled order + loyalty redemption (parity with the direct checkout).
const scheduleEnabled = ref(false);
const scheduledFor = ref(''); // <input type="datetime-local"> value (local wall-clock)
const loyaltyConfig = ref(null);
const useLoyalty = ref(false);
const minScheduleDatetime = computed(() => {
  const d = new Date(Date.now() + 30 * 60 * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
});
// A valid advance order = "Schedule for later" on with a chosen time meeting the
// 30-min lead (mirrors the placeOrder guard below). The backend accepts SCHEDULED
// pickup/delivery even while the restaurant is closed-now, so such an order must
// stay placeable off-hours.
const isScheduledOrder = computed(
  () => scheduleEnabled.value
    && Boolean(scheduledFor.value)
    && scheduledFor.value >= minScheduleDatetime.value,
);
// Mirror the backend closed-order gate (accounts.MarketplacePlaceOrderView: an ASAP
// order while closed 409s "restaurant_closed"; a SCHEDULED one bypasses it). Shared
// classifier with the direct checkout (Cart.vue). Marketplace is pickup/delivery only,
// so this yields 'open' (open-now OR a valid scheduled order) or 'schedule' (closed-now
// + immediate → steer to scheduling instead of dead-ending on "Closed").
const closedNeedsSchedule = computed(
  () => classifyClosedOrderState({
    profile: { is_open: restaurant.value?.is_open },
    isTableContext: false,
    isScheduled: isScheduledOrder.value,
  }) === 'schedule',
);

// ── Customer ─────────────────────────────────────────────────────────────────
const customer = computed(() => customerStore.customer);

// ── Cart helpers ──────────────────────────────────────────────────────────────
// Composite line key: slug + a signature of the selected option ids (sorted, deduped,
// positive integers). Mirrors the cart-store pattern used by CategoryPage/DishPage
// (`${slug}::${optionSig}`) so two DIFFERENT configurations of the same dish are
// distinct cart lines instead of silently overwriting each other.
const mktOptionSig = (options) =>
  (Array.isArray(options) ? options : [])
    .map((o) => Number(o?.id))
    .filter((id) => Number.isInteger(id) && id > 0)
    .sort((a, b) => a - b)
    .join(',');
const mktLineKey = (dishSlug, options) => `${dishSlug}::${mktOptionSig(options)}`;
// Resolve a cart line's key, falling back to a computed key for lines persisted to
// localStorage before this field existed (no migration needed).
const cartLineKey = (line) => line?.key ?? mktLineKey(line?.slug, line?.options);

// Total quantity of a dish across ALL its configurations (the menu tile aggregates
// every configured line of that dish into one stepper count).
const cartQty = (dishSlug) =>
  cart.value.reduce((sum, i) => (i.slug === dishSlug ? sum + lineQtyAmount(i) : sum), 0);
const cartQtyLabel = (dish) => {
  const amount = cartQty(dish.slug);
  return isWeightMode(dish) ? `${formatWeightQty(amount)} kg` : amount;
};

const addToCart = (dish) => {
  // Heavy27 C: quote/service is request-only — never cart-priced here.
  // Heavy30 C: price-on-request likewise.
  if (isQuoteMode(dish) || isPriceOnRequest(dish)) { toastStore.show(t('menu.quoteRequest'), 'info'); return; }
  // Dishes with option groups are always configured through the selection panel — the
  // tile's quick +/- can't know WHICH configuration to add, and each distinct
  // configuration is its own cart line (see confirmOptionSelection).
  if (dish.option_groups?.length) {
    openOptionPanel(dish);
    return;
  }
  const effectivePrice = (dish.happy_hour && Number(dish.effective_price) < Number(dish.price))
    ? Number(dish.effective_price)
    : Number(dish.price);
  // No options → key is `${slug}::` (optionSig empty), so the slug and the line key
  // are 1:1 for option-less dishes.
  const lineKey = mktLineKey(dish.slug, []);
  const existing = cart.value.find((i) => cartLineKey(i) === lineKey);
  if (existing) {
    const stepped = stepLineQty(existing, 1);
    if (stepped) { existing.qty = stepped.qty; existing.qty_decimal = stepped.qty_decimal; }
    // refresh happy_hour_ends_at / happy_hour_starts_at in case window changed
    existing.happy_hour_ends_at = dish.happy_hour?.ends_at ?? null;
    existing.happy_hour_starts_at = dish.happy_hour?.starts_at ?? null;
  } else {
    cart.value.push({
      key: lineKey,
      slug: dish.slug,
      name: dish.name,
      image_url: dish.image_url || '',
      price: dish.price,
      unitPrice: effectivePrice,
      qty: packLineFields(dish)?.qty || 1,
      // Heavy27 C: weight dishes seed at the sellable kg minimum.
      // Heavy30 C: pack dishes seed at pack minimum with step fields.
      ...(weightLineFields(dish) || {}),
      ...(packLineFields(dish)
        ? { pack_min_qty: packLineFields(dish).pack_min_qty,
            pack_step_qty: packLineFields(dish).pack_step_qty }
        : {}),
      options: [],
      happy_hour_ends_at: dish.happy_hour?.ends_at ?? null,
      happy_hour_starts_at: dish.happy_hour?.starts_at ?? null,
    });
    toastStore.show(t('mktMenu.addedToCart', { name: dish.name }), 'success', 2000);
  }
};

// The checkout-drawer per-line steppers target the EXACT tapped line by its composite
// key (slug + option signature), so two configurations of one dish are stepped
// independently. (The menu-tile steppers instead aggregate a dish across all its
// configs and use removeFromCart(slug) / addToCart(dish).)
const incrementCartLine = (key) => {
  if (placing.value) return;
  const line = cart.value.find((i) => cartLineKey(i) === key);
  const stepped = line && stepLineQty(line, 1);
  if (stepped) { line.qty = stepped.qty; line.qty_decimal = stepped.qty_decimal; }
};

const decrementCartLine = (key) => {
  if (placing.value) return;
  const idx = cart.value.findIndex((i) => cartLineKey(i) === key);
  if (idx < 0) return;
  const stepped = stepLineQty(cart.value[idx], -1);
  if (stepped) {
    cart.value[idx].qty = stepped.qty;
    cart.value[idx].qty_decimal = stepped.qty_decimal;
  } else {
    cart.value.splice(idx, 1);
  }
  // Removing the last line empties the cart — close the checkout drawer so the
  // customer isn't stranded on a 0-total drawer (mirrors clearMktCart).
  if (!cart.value.length) checkoutOpen.value = false;
};

const removeFromCart = (dishSlug) => {
  const idx = cart.value.findIndex((i) => i.slug === dishSlug);
  if (idx < 0) return;
  const stepped = stepLineQty(cart.value[idx], -1);
  if (stepped) {
    cart.value[idx].qty = stepped.qty;
    cart.value[idx].qty_decimal = stepped.qty_decimal;
  } else {
    cart.value.splice(idx, 1);
  }
  // Removing the last line empties the cart — close the checkout drawer so the
  // customer isn't stranded on a 0-total drawer (mirrors clearMktCart).
  if (!cart.value.length) checkoutOpen.value = false;
};

const cartTotalQty = computed(() => cart.value.reduce((s, i) => s + i.qty, 0));

const cartTotal = computed(() =>
  cart.value.reduce((s, i) => s + Number(i.unitPrice ?? i.price) * lineQtyAmount(i), 0)
);

// (The checkout's flash-sale vs restaurant-promo discount is resolved after the delivery fee,
// below — a free-delivery promo is worth the fee.)

// Per-dish flash-sale helpers
const flashSalePct = computed(() => Number(restaurant.value?.flash_sale?.discount_pct) || 0);
const dishSalePrice = (price) => {
  const pct = flashSalePct.value;
  if (!pct) return null;
  return Math.round(Number(price) * (100 - pct)) / 100;
};

// Dietary tag badge colours (mirrors DishCard.vue)
const TAG_COLOURS = {
  vegan:       'border-green-500/40 bg-green-500/10 text-green-300',
  vegetarian:  'border-emerald-500/40 bg-emerald-500/10 text-emerald-300',
  spicy:       'border-red-500/40 bg-red-500/10 text-red-300',
  gluten_free: 'border-sky-500/40 bg-sky-500/10 text-sky-300',
  halal:       'border-teal-500/40 bg-teal-500/10 text-teal-300',
  kosher:      'border-violet-500/40 bg-violet-500/10 text-violet-300',
  nuts:        'border-amber-500/40 bg-amber-500/10 text-amber-300',
};
const tagBadgeClass = (tag) => TAG_COLOURS[tag] ?? 'border-slate-700/50 bg-slate-900/60 text-slate-400';

// ── Allergen "Free from" filter ───────────────────────────────────────────────
const ALLERGEN_KEY = `mkt-allergens-${slug}`;
const FAVORITES_KEY = `mkt-favs-${slug}`;
const favorites = ref((() => {
  try { return new Set(JSON.parse(localStorage.getItem(FAVORITES_KEY) || '[]')); } catch { return new Set(); }
})());
const isFavorite = (dishSlug) => favorites.value.has(dishSlug);
const toggleFavorite = (dish) => {
  const next = new Set(favorites.value);
  if (next.has(dish.slug)) { next.delete(dish.slug); } else { next.add(dish.slug); }
  favorites.value = next;
  try { localStorage.setItem(FAVORITES_KEY, JSON.stringify([...next])); } catch { /* quota */ }
};

const RECENTLY_VIEWED_KEY = `mkt-recent-${slug}`;
const RECENTLY_VIEWED_MAX = 6;
const recentlyViewed = ref((() => {
  try { return JSON.parse(localStorage.getItem(RECENTLY_VIEWED_KEY) || '[]'); } catch { return []; }
})());
const trackRecentlyViewed = (dish) => {
  const list = recentlyViewed.value.filter((d) => d.slug !== dish.slug);
  list.unshift({ slug: dish.slug, name: dish.name, price: dish.price, effective_price: dish.effective_price, image_url: dish.image_url || '', is_available: dish.is_available });
  recentlyViewed.value = list.slice(0, RECENTLY_VIEWED_MAX);
  try { localStorage.setItem(RECENTLY_VIEWED_KEY, JSON.stringify(recentlyViewed.value)); } catch { /* quota */ }
};
const selectedAllergenFilter = ref((() => {
  try { return JSON.parse(localStorage.getItem(ALLERGEN_KEY) || '[]'); } catch { return []; }
})());

const favoriteDishes = computed(() => {
  if (!favorites.value.size) return [];
  const all = [];
  for (const sc of (restaurant.value?.super_categories || [])) {
    for (const cat of (sc.categories || [])) {
      for (const d of (cat.dishes || [])) {
        if (favorites.value.has(d.slug)) all.push(d);
      }
    }
  }
  return all;
});

const availableAllergens = computed(() => {
  if (!showsAllergens(restaurant.value?.business_type)) return [];
  const seen = new Set();
  for (const sc of restaurant.value?.super_categories || []) {
    for (const cat of sc.categories || []) {
      for (const dish of cat.dishes || []) {
        for (const a of dish.allergens || []) seen.add(a);
      }
    }
  }
  return [...seen].sort();
});

const toggleAllergenFilter = (allergen) => {
  const idx = selectedAllergenFilter.value.indexOf(allergen);
  if (idx >= 0) selectedAllergenFilter.value.splice(idx, 1);
  else selectedAllergenFilter.value.push(allergen);
  try { localStorage.setItem(ALLERGEN_KEY, JSON.stringify(selectedAllergenFilter.value)); } catch { /* quota */ }
};

/** Returns true when the dish is safe for the active allergen exclusions. */
const dishPassesAllergenFilter = (dish) => {
  if (!selectedAllergenFilter.value.length) return true;
  return !selectedAllergenFilter.value.some(a => (dish.allergens || []).includes(a));
};

/** Super-categories with allergen-filtered dish lists (empty cats/SCs hidden). */
const filteredSuperCategories = computed(() => {
  if (!selectedAllergenFilter.value.length) return restaurant.value?.super_categories || [];
  return (restaurant.value?.super_categories || []).map(sc => ({
    ...sc,
    categories: (sc.categories || []).map(cat => ({
      ...cat,
      dishes: (cat.dishes || []).filter(dishPassesAllergenFilter),
    })).filter(cat => cat.dishes.length > 0),
  })).filter(sc => sc.categories.length > 0);
});

/** How many dishes are hidden by the active allergen filter. */
const allergenHiddenCount = computed(() => {
  if (!selectedAllergenFilter.value.length) return 0;
  let total = 0;
  for (const sc of (restaurant.value?.super_categories || [])) {
    for (const cat of (sc.categories || [])) {
      for (const d of (cat.dishes || [])) {
        if (!dishPassesAllergenFilter(d)) total += 1;
      }
    }
  }
  return total;
});

// ── Option group selection panel ─────────────────────────────────────────────
const activeOptionDish = ref(null);   // dish object when panel is open, null = closed
const panelWeightKg = ref(0);         // Heavy28 C: picked kg in the option panel
const panelSelections = ref({});      // groupId → [selectedOptionId, ...]
const panelShowErrors = ref(false);

// A dish is orderable only when the server clears ALL three signals — the owner's
// availability switch, its combo components, and its time window — mirroring DishCard.vue
// (isSoldOut / isScheduleUnavailable) on the direct storefront. Missing flags (older
// cached payloads, the recently-viewed snapshots) read as "no objection".
const isDishOrderable = (dish) =>
  Boolean(dish?.is_available) && dish.combo_unavailable !== true && dish.is_schedule_available !== false
  // Heavy36 C: stock truth parity -- exhausted dish stock or a dead
  // required variant reads sold out here, not only at checkout.
  && !dishSoldOutByStock(dish);
// "Not available now" (outside its time window) is a different message from "Sold out".
const isScheduleOnlyUnavailable = (dish) =>
  Boolean(dish?.is_available) && dish.combo_unavailable !== true && dish.is_schedule_available === false;
const dishUnavailableLabel = (dish) =>
  isScheduleOnlyUnavailable(dish) ? t('mktMenu.notAvailableNow') : t('mktMenu.soldOut');
const dishUnavailableToast = (dish) =>
  isScheduleOnlyUnavailable(dish) ? t('mktMenu.notAvailableNow') : t(soldOutToastKey(restaurant.value?.business_type));

const openOptionPanel = (dish) => {
  if (isQuoteMode(dish) || isPriceOnRequest(dish)) { toastStore.show(t('menu.quoteRequest'), 'info'); return; }
  if (!isDishOrderable(dish)) {
    toastStore.show(dishUnavailableToast(dish), 'error', 2500);
    return;
  }
  trackRecentlyViewed(dish);
  const sel = {};
  for (const grp of dish.option_groups || []) sel[grp.id] = [];
  panelSelections.value = sel;
  panelShowErrors.value = false;
  panelWeightKg.value = isWeightMode(dish) ? weightMinOf(dish) : 0;
  activeOptionDish.value = dish;
  // (MarketplaceOptionGroupSheet moves initial focus into the sheet on open.)
};

const closeOptionPanel = () => { activeOptionDish.value = null; };

const isOptionSelected = (groupId, optionId) =>
  (panelSelections.value[groupId] || []).includes(optionId);

const isGroupAtMax = (grp) =>
  (panelSelections.value[grp.id] || []).length >= grp.max_select;

const stepPanelWeight = (direction) => {
  if (activeOptionDish.value && isWeightMode(activeOptionDish.value)) {
    panelWeightKg.value = nextWeightQty(activeOptionDish.value, panelWeightKg.value, direction);
  }
};

const toggleOption = (grp, optionId) => {
  // Heavy28 C: dead variants (unavailable / stock 0) are never selectable.
  const opt = (grp.options || []).find((o) => o.id === optionId);
  if (opt && !variantAvailable(opt)) return;
  const sel = panelSelections.value[grp.id] || [];
  const idx = sel.indexOf(optionId);
  if (grp.max_select === 1) {
    // Single-select: toggle (selecting the same option deselects it)
    panelSelections.value[grp.id] = idx >= 0 ? [] : [optionId];
  } else {
    // Multi-select: add up to max_select
    if (idx >= 0) {
      panelSelections.value[grp.id] = sel.filter(id => id !== optionId);
    } else if (sel.length < grp.max_select) {
      panelSelections.value[grp.id] = [...sel, optionId];
    }
  }
};

const optionPanelValid = computed(() => {
  if (!activeOptionDish.value) return false;
  // Only live selections count toward a group's minimum.
  return (activeOptionDish.value.option_groups || []).every((grp) => {
    const live = (panelSelections.value[grp.id] || []).filter((id) => {
      const opt = (grp.options || []).find((o) => o.id === id);
      return opt && variantAvailable(opt);
    });
    return live.length >= grp.min_select;
  });
});

const optionPanelUnitPrice = computed(() => {
  if (!activeOptionDish.value) return 0;
  const d = activeOptionDish.value;
  // Use happy-hour effective price as base; option deltas are never discounted.
  // Heavy30 C: an absolute variant price replaces the base.
  const base = (d.happy_hour && Number(d.effective_price) < Number(d.price))
    ? Number(d.effective_price)
    : Number(d.price) || 0;
  const selected = [];
  for (const grp of d.option_groups || []) {
    for (const opt of grp.options || []) {
      if (isOptionSelected(grp.id, opt.id)) selected.push(opt);
    }
  }
  return variantUnitPrice(base, selected);
});

const confirmOptionSelection = () => {
  const dish = activeOptionDish.value;
  if (!dish) return;
  // Heavy32 C: quote/on-request never cart-priced, even if the panel
  // was somehow opened for one (openOptionPanel already guards).
  if (isQuoteMode(dish) || isPriceOnRequest(dish)) {
    toastStore.show(t('menu.quoteRequest'), 'info');
    closeOptionPanel();
    return;
  }
  if (!isDishOrderable(dish)) {
    toastStore.show(dishUnavailableToast(dish), 'error', 2500);
    closeOptionPanel();
    return;
  }
  // Validate only when the dish actually has option groups
  if (dish.option_groups?.length && !optionPanelValid.value) {
    panelShowErrors.value = true;
    return;
  }
  const selectedOptions = [];
  for (const grp of dish.option_groups || []) {
    for (const opt of grp.options || []) {
      if (isOptionSelected(grp.id, opt.id)) {
        selectedOptions.push({ id: opt.id, name: opt.name, price_delta: opt.price_delta, price_absolute: opt.price_absolute ?? null, image_url: opt.image_url || '' });
      }
    }
  }
  const dishEffectiveBase = (dish.happy_hour && Number(dish.effective_price) < Number(dish.price))
    ? Number(dish.effective_price)
    : Number(dish.price);
  const unitPrice = dish.option_groups?.length ? optionPanelUnitPrice.value : dishEffectiveBase;
  // Match the line by its slug + selected-option signature, NOT slug alone. Re-confirming
  // the SAME configuration merges (qty++); a DIFFERENT configuration of the same dish is a
  // distinct line. (Previously this matched by slug only, so reconfiguring an in-cart dish
  // silently overwrote the first unit's price/options for the entire line.)
  const lineKey = mktLineKey(dish.slug, selectedOptions);
  const existing = cart.value.find((i) => cartLineKey(i) === lineKey);
  if (existing) {
    if (isWeightMode(dish)) {
      // Heavy28 C: confirming adds the PICKED kg, not one step.
      existing.qty = 1;
      existing.qty_decimal = mergeWeightQty(dish, existing.qty_decimal, panelWeightKg.value);
    } else {
      const stepped = stepLineQty(existing, 1);
      if (stepped) { existing.qty = stepped.qty; existing.qty_decimal = stepped.qty_decimal; }
    }
    existing.unitPrice = unitPrice;
    existing.options = selectedOptions;
    existing.image_url = selectedOptions.find((o) => o.image_url)?.image_url || dish.image_url || existing.image_url || '';
    existing.happy_hour_ends_at = dish.happy_hour?.ends_at ?? null;
    existing.happy_hour_starts_at = dish.happy_hour?.starts_at ?? null;
  } else {
    cart.value.push({
      key: lineKey,
      slug: dish.slug,
      name: dish.name,
      image_url: selectedOptions.find((o) => o.image_url)?.image_url || dish.image_url || '',
      price: dish.price,
      unitPrice,
      qty: packLineFields(dish)?.qty || 1,
      ...(weightLineFields(dish)
        ? { ...weightLineFields(dish), qty_decimal: mergeWeightQty(dish, null, panelWeightKg.value) }
        : {}),
      ...(packLineFields(dish)
        ? { pack_min_qty: packLineFields(dish).pack_min_qty,
            pack_step_qty: packLineFields(dish).pack_step_qty }
        : {}),
      options: selectedOptions,
      happy_hour_ends_at: dish.happy_hour?.ends_at ?? null,
      happy_hour_starts_at: dish.happy_hour?.starts_at ?? null,
    });
  }
  closeOptionPanel();
};

// ── Distance-based delivery pricing (mirrors backend compute_delivery_fee) ────
// ROAD_FACTOR / haversineKm / validCoord are shared with the tenant storefront —
// see lib/deliveryPricing.js.
const deliveryPricing = computed(() => {
  const p = restaurant.value || {};
  return {
    flat: Number(p.delivery_fee) || 0,
    base: Number(p.delivery_base_fee) || 0,
    perKm: Number(p.delivery_per_km) || 0,
    freeOver: Number(p.delivery_free_over) || 0,
    radiusKm: p.delivery_radius_km == null ? null : Number(p.delivery_radius_km),
    lat: p.lat,
    lng: p.lng,
  };
});
const deliveryDistanceKm = computed(() => {
  const p = deliveryPricing.value;
  // Only compute distance when BOTH the restaurant and the chosen address are real
  // points; a bogus/unset restaurant coordinate must NOT read as "outside delivery
  // area" — fall back to flat pricing instead.
  if (!validCoord(p.lat, p.lng) || !validCoord(form.delivery_lat, form.delivery_lng)) return null;
  const d = haversineKm(p.lat, p.lng, form.delivery_lat, form.delivery_lng);
  // Approximate the road distance the driver drives (× road factor), matching
  // backend tenancy/routing.road_distance_km so the previewed fee lines up.
  return d == null ? null : Math.round(d * ROAD_FACTOR * 10) / 10;
});
const deliveryOutOfRange = computed(() => {
  const p = deliveryPricing.value, d = deliveryDistanceKm.value;
  return d != null && p.radiusKm != null && p.radiusKm > 0 && d > p.radiusKm;
});
const deliveryFeeIsDistance = computed(
  () => deliveryPricing.value.perKm > 0 && deliveryDistanceKm.value != null,
);
// Distance pricing needs a usable coordinate. Any of the three entry paths — GPS,
// pasted map link, or manual lat/lng — satisfies this, so it is no longer a dead-end
// when geolocation is denied. `validCoord` also rejects the null-island (0,0) a failed
// geocode can leave behind, which the old `== null` check let through.
const needsLocation = computed(
  () => form.fulfillment_type === 'delivery'
    && deliveryPricing.value.perKm > 0
    && !validCoord(form.delivery_lat, form.delivery_lng),
);
const deliveryIsFree = computed(() => {
  const p = deliveryPricing.value;
  return p.freeOver > 0 && cartTotal.value >= p.freeOver && !deliveryOutOfRange.value;
});
const deliveryFee = computed(() => {
  const p = deliveryPricing.value;
  if (form.fulfillment_type !== 'delivery') return 0;
  if (deliveryOutOfRange.value) return 0;
  if (p.freeOver > 0 && cartTotal.value >= p.freeOver) return 0;
  if (deliveryFeeIsDistance.value) {
    return Math.max(0, Math.round((p.base + p.perKm * deliveryDistanceKm.value) * 100) / 100);
  }
  return p.flat > 0 ? p.flat : 0;
});
const deliveryMinOrder = computed(() => {
  const raw = restaurant.value?.delivery_minimum_order;
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? n : 0;
});
const deliveryMinGap = computed(() =>
  form.fulfillment_type === 'delivery'
    ? Math.max(0, deliveryMinOrder.value - cartTotal.value)
    : 0
);
// Amount still needed to unlock free delivery (delivery_free_over). 0 when not on
// delivery, no free-delivery threshold is configured, the threshold is already met,
// or the address is out of range (the fee is moot). Mirrors the min-order gap.
const deliveryFreeGap = computed(() => {
  const p = deliveryPricing.value;
  if (form.fulfillment_type !== 'delivery' || p.freeOver <= 0 || deliveryOutOfRange.value) return 0;
  return Math.max(0, p.freeOver - cartTotal.value);
});
const deliveryBlocked = computed(
  () => form.fulfillment_type === 'delivery' && deliveryOutOfRange.value,
);

// ── Checkout discount: restaurant auto promo vs platform flash sale (M8) ──────
// Mirrors MarketplacePlaceOrderView exactly, so the summary, the total and the wallet gate use
// the charge the server will actually make (the server stays authoritative):
//   • auto promo — the best live code-less restaurant promo (menu payload `auto_promos`, already
//     filtered server-side to live + uncapped + code="" in the placement loop's order): skip one
//     below its min_order_amount, strictly-largest discount wins (lib/promoPreview). Percentage /
//     fixed apply to the FOOD subtotal; free_delivery is worth the delivery fee (0 on pickup —
//     deliveryFee is already 0 there, as the server's is).
//   • flash sale — its percentage of the FOOD subtotal (same cent rounding as the server).
//   • No stacking: the flash sale wins only when STRICTLY larger; a tie keeps the promo.
// The marketplace has no promo-code entry, so a code-protected promo never applies (#455).
const bestAutoPromo = computed(() =>
  pickBestAutoPromo(restaurant.value?.auto_promos, {
    subtotal: cartTotal.value,
    deliveryFee: deliveryFee.value,
  }),
);
const flashSaleCandidateDiscount = computed(() => {
  const pct = restaurant.value?.flash_sale?.discount_pct;
  if (!(Number(pct) > 0)) return 0;
  return promoDiscountAmount({ promo_type: 'percentage', discount_value: pct }, { subtotal: cartTotal.value });
});
const flashSaleWins = computed(
  () => flashSaleCandidateDiscount.value > (bestAutoPromo.value?.discount || 0),
);
const flashSaleDiscount = computed(() => (flashSaleWins.value ? flashSaleCandidateDiscount.value : 0));
const autoPromoDiscount = computed(() => (flashSaleWins.value ? 0 : (bestAutoPromo.value?.discount || 0)));
const autoPromoName = computed(() => (autoPromoDiscount.value > 0 ? (bestAutoPromo.value?.promo?.name || '') : ''));
// The one discount the order gets (flash sale OR restaurant promo — never both).
const promoDiscount = computed(() => flashSaleDiscount.value + autoPromoDiscount.value);

// ── Loyalty redemption ───────────────────────────────────────────────────────
const loyaltyPoints = computed(() => Number(customerStore.customer?.loyalty_points) || 0);
const loyaltyAvailable = computed(() =>
  customerStore.isAuthenticated &&
  !!loyaltyConfig.value?.enabled &&
  loyaltyPoints.value >= (Number(loyaltyConfig.value?.redeem_threshold) || 0) &&
  (Number(loyaltyConfig.value?.points_value) || 0) > 0
);
const orderBaseTotal = computed(() => {
  let total = cartTotal.value;
  if (form.fulfillment_type === 'delivery') {
    total += deliveryFee.value;
  }
  return total;
});
const loyaltyDiscount = computed(() => {
  if (!useLoyalty.value || !loyaltyAvailable.value) return 0;
  const ptsValue = Number(loyaltyConfig.value.points_value) || 0;
  // Cap redeemable amount against the post-promo / post-flash-sale total (mirrors backend)
  const maxRedeemable = Math.max(0, orderBaseTotal.value - promoDiscount.value);
  return Math.max(0, Math.min(loyaltyPoints.value * ptsValue, maxRedeemable));
});

// Rounded to the cent (the server's Decimal total) so float noise can't make the wallet gate
// read a covered total as a shortfall.
const orderTotal = computed(() =>
  Math.max(0, Math.round((orderBaseTotal.value - promoDiscount.value - loyaltyDiscount.value) * 100) / 100)
);

// Projected points this order credits — the server's exact formula (lib/loyaltyEarn): on the
// FOOD subtotal (MarketplacePlaceOrderView earns on food_subtotal — never the delivery fee),
// × the tier multiplier, + the first-order bonus. Only a signed-in customer earns.
const loyaltyEarnProjection = computed(() =>
  projectLoyaltyEarn({
    cfg: loyaltyConfig.value,
    foodSubtotal: cartTotal.value,
    lifetimePoints: customer.value?.lifetime_loyalty_points,
    signedIn: customerStore.isAuthenticated,
  }),
);

// Marketplace orders are pay-now: settled in full from the wallet at checkout.
const walletBalanceNum = computed(() => {
  const n = Number(customer.value?.wallet_balance);
  return Number.isFinite(n) && n > 0 ? n : 0;
});
const walletCoversTotal = computed(() => walletBalanceNum.value >= orderTotal.value);
// Licence gate, fail-closed (P0 truth): explicit true only; unloaded or
// older payloads must not offer the wallet rail while OFF.
const walletUnavailable = computed(
  () => customerStore.platform?.wallet_real_money_enabled !== true,
);
// Trusted-customer cash-on-handover (COD): eligibility comes from the marketplace
// menu payload (backend reports cod_eligible for the signed-in customer).
const codEligible = computed(() => restaurant.value?.cod_eligible === true);
// Signed-in confirmation-COD (21 Dec 2026): untrusted signed-in cash is
// held for the staff confirmation call, capped like guest COD.
const codConfirmationRequired = computed(
  () => restaurant.value?.cod_confirmation_required === true
);
// Guest COD parity: signed-out customers may pay cash (confirmation call)
// when the restaurant opted in — no wallet/sign-in wall on the hub.
const guestCodEligible = computed(
  () => !customerStore.isAuthenticated && restaurant.value?.guest_cod_enabled === true
);
// P0 truth: default cash/COD until the wallet rail is explicitly ON.
const paymentMethod = ref('cash'); // 'wallet' | 'cash' (cash only when codEligible)
// The server only honours cash-on-handover for IMMEDIATE orders — a scheduled (advance)
// order silently falls back to the wallet. So while "Schedule for later" is on, cash is
// not offered and never reported as chosen (the wallet panel + shortfall gate apply).
const scheduleBlocksCash = computed(() => scheduleEnabled.value);
const codChosen = computed(
  () => (codEligible.value || guestCodEligible.value) && !scheduleBlocksCash.value && paymentMethod.value === 'cash'
);
const guestCodChosen = computed(() => guestCodEligible.value && codChosen.value);
// Default guests to cash when guest COD is on (only rail they have).
watch(guestCodEligible, (ok) => {
  if (ok && paymentMethod.value !== 'cash') paymentMethod.value = 'cash';
}, { immediate: true });
// If eligibility drops (e.g. a different restaurant), fall back to wallet.
watch(codEligible, (ok) => {
  if (!ok && paymentMethod.value === 'cash' && !walletUnavailable.value) paymentMethod.value = 'wallet';
  if (ok && walletUnavailable.value && !scheduleBlocksCash.value) paymentMethod.value = 'cash';
});
watch(walletUnavailable, (unavailable) => {
  if (unavailable && codEligible.value && !scheduleBlocksCash.value) paymentMethod.value = 'cash';
});
const prepayShortfall = computed(
  () => customerStore.isAuthenticated && orderTotal.value > 0 && !codChosen.value &&
    (walletUnavailable.value || !walletCoversTotal.value)
);

// ── Pre-order prep ETA ('Ready in ~X–Y min') for the menu header ─────────────
// Kitchen prep estimate shown BEFORE ordering (Uber Eats / Deliveroo pattern).
// prep_eta_min/max come from the marketplace menu payload.
const prepEta = computed(() => {
  const lo = restaurant.value?.prep_eta_min;
  const hi = restaurant.value?.prep_eta_max;
  if (lo == null || hi == null) return null;
  return { min: lo, max: hi };
});

// Travel minutes for the chosen delivery address (floored at 1), 0 when unknown — mirrors
// Cart.vue's deliveryTravelMin using the same AVG_SPEED_KMH the backend routing uses.
const deliveryTravelMin = computed(() => {
  const km = deliveryDistanceKm.value;
  if (km == null || km <= 0) return 0;
  return Math.max(1, Math.round((km / AVG_SPEED_KMH) * 60));
});
// The ETA shown at CHECKOUT: for delivery it's prep + travel (the arrival time), so a delivery
// customer isn't shown the prep-only estimate as if the food arrives then. Pickup = prep only.
// (The menu header keeps prepEta — no address is chosen there yet.)
const checkoutEta = computed(() => {
  const base = prepEta.value;
  if (!base) return null;
  if (form.fulfillment_type === 'delivery') {
    const travel = deliveryTravelMin.value;
    return { min: base.min + travel, max: base.max + travel };
  }
  return base;
});

// ── Opening hours ─────────────────────────────────────────────────────────────
const _JS_DAY_KEYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];
const _SCHEDULE_KEYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
// Reference Mondays for Intl.DateTimeFormat day-name generation (avoids 21 i18n keys).
// 2023-01-02 is a Monday; index 0=Mon...index 6=Sun.
const _scheduleRefDates = _SCHEDULE_KEYS.map((_, i) => new Date(2023, 0, 2 + i));

const todayHours = computed(() => {
  const sched = restaurant.value?.business_hours_schedule;
  if (!sched || typeof sched !== 'object') return null;
  const key = _JS_DAY_KEYS[new Date().getDay()];
  const entry = sched[key];
  if (!entry || typeof entry !== 'object') return { closed: true };
  if (!entry.enabled) return { closed: true };
  return { closed: false, open: entry.open, close: entry.close };
});

const weeklyHours = computed(() => {
  const sched = restaurant.value?.business_hours_schedule;
  if (!sched || typeof sched !== 'object') return null;
  const todayKey = _JS_DAY_KEYS[new Date().getDay()];
  return _SCHEDULE_KEYS.map((key, idx) => {
    const entry = sched[key];
    const enabled = entry?.enabled;
    const label = new Intl.DateTimeFormat(currentLocale.value, { weekday: 'short' }).format(_scheduleRefDates[idx]);
    return {
      key,
      label,
      isToday: key === todayKey,
      open: enabled ? entry.open : null,
      close: enabled ? entry.close : null,
    };
  });
});

const fmtPrice = (amount) => {
  const cur = restaurant.value?.currency || 'MAD';
  try {
    return formatCurrency(Number(amount || 0), cur);
  } catch {
    return `${Number(amount || 0).toFixed(2)} ${cur}`;
  }
};

// ── API ───────────────────────────────────────────────────────────────────────
// `silent` = a background refresh while the customer is mid-checkout: keep the menu on
// screen (no skeleton flash) and, if the refetch fails, keep showing the last good menu
// instead of replacing it with an error panel.
const fetchMenu = async ({ silent = false } = {}) => {
  if (!silent) loading.value = true;
  fetchError.value = false;
  notFound.value = false;
  try {
    const res = await api.get(`/marketplace/menu/${slug}/`);
    restaurant.value = res.data;
    loyaltyConfig.value = res.data?.loyalty?.enabled ? res.data.loyalty : null;
    // Track visit for "Continue browsing" on the marketplace landing page
    // Format: [{slug, ts}] — ts is unix-ms; entries older than 30 days are pruned on load.
    try {
      const raw = JSON.parse(localStorage.getItem('marketplace:recent') || '[]');
      // Normalise legacy plain-string entries (no ts → treat as expired, drop them)
      const existing = raw
        .filter(e => e && typeof e === 'object' && e.slug && e.slug !== slug);
      localStorage.setItem('marketplace:recent', JSON.stringify(
        [{ slug, ts: Date.now() }, ...existing].slice(0, 8)
      ));
    } catch { /* storage unavailable */ }
    // First-load defaults only — a silent mid-checkout refresh must NOT clobber what the
    // customer has since chosen (pickup vs delivery) or typed (name / phone).
    if (!silent) {
      // Restore fulfillment preference — only if that type is available here
      if (_savedFulfillment === 'delivery' && res.data?.delivery_enabled && !deliveryFeeUnconfigured(res.data)) {
        form.fulfillment_type = 'delivery';
      }
      // Pre-fill customer info if signed in
      if (customer.value) {
        form.customer_name = customer.value.name || '';
        form.customer_phone = customer.value.phone || '';
      }
    }
  } catch (err) {
    if (silent) return; // keep the last good menu on screen
    if (err?.response?.status === 404) {
      notFound.value = true;
    } else {
      fetchError.value = true;
    }
  } finally {
    loading.value = false;
  }
};


const placeOrderInner = async () => {
  checkoutError.value = '';
  fieldErrors.customer_name = '';
  fieldErrors.customer_phone = '';
  fieldErrors.delivery_address = '';
  if (!form.customer_name.trim()) {
    failValidation('customer_name', t('mktMenu.nameRequired'));
    return;
  }
  if (!form.customer_phone.trim()) {
    failValidation('customer_phone', t('mktMenu.phoneRequired'));
    return;
  }
  if (form.customer_phone.replace(/\D/g, '').length < 7) {
    failValidation('customer_phone', t('mktMenu.phoneInvalid'));
    return;
  }
  if (form.fulfillment_type === 'delivery' && !form.delivery_address.trim()) {
    failValidation('delivery_address', t('mktMenu.addressRequired'));
    return;
  }
  if (scheduleEnabled.value) {
    if (!scheduledFor.value) {
      checkoutError.value = t('mktMenu.scheduleRequired');
      return;
    }
    if (scheduledFor.value < minScheduleDatetime.value) {
      checkoutError.value = t('mktMenu.scheduleInPast');
      return;
    }
  }
  // Pay-now: a signed-in customer's wallet must cover the full total
  // (unless they chose trusted cash-on-handover).
  if (customerStore.isAuthenticated && orderTotal.value > 0 && !codChosen.value && (walletUnavailable.value || walletBalanceNum.value < orderTotal.value)) {
    checkoutError.value = walletUnavailable.value
      ? t(walletUnavailableLabelKey(restaurant.value?.business_type, 'mktMenu.walletUnavailable'))
      : t('mktMenu.walletTopUpRequired', {
        balance: fmtPrice(walletBalanceNum.value),
        total: fmtPrice(orderTotal.value),
      });
    return;
  }

  // Stale happy-hour guard: if any cart line was priced during a happy-hour window
  // that has since ended, refetch prices and let the user re-confirm.
  // Overnight windows (starts_at > ends_at, e.g. 22:00–02:00) are handled
  // correctly: ends_at='02:00' at 23:30 is NOT stale — the inactive gap is 02:00–22:00.
  const nowHHMM = new Date().toTimeString().slice(0, 5); // "HH:MM"
  const hasStaleHH = cart.value.some((i) => {
    const endsAt = i.happy_hour_ends_at;
    if (typeof endsAt !== 'string') return false;
    const startsAt = i.happy_hour_starts_at;
    const isOvernight = typeof startsAt === 'string' && startsAt > endsAt;
    // Overnight: stale only in the gap between end and next start (daytime).
    if (isOvernight) return nowHHMM >= endsAt && nowHHMM < startsAt;
    // Normal window: stale when current time has passed ends_at.
    return nowHHMM >= endsAt;
  });
  if (hasStaleHH) {
    await fetchMenu();
    // Re-sync prices: for each cart line find the current effective_price
    const allDishes = (restaurant.value?.super_categories || [])
      .flatMap((sc) => sc.categories || [])
      .flatMap((c) => c.dishes || []);
    const dishMap = new Map(allDishes.map((d) => [d.slug, d]));
    for (const line of cart.value) {
      const live = dishMap.get(line.slug);
      if (!live) continue;
      const liveEffective = (live.happy_hour && Number(live.effective_price) < Number(live.price))
        ? Number(live.effective_price)
        : Number(live.price);
      line.unitPrice = liveEffective;
      line.happy_hour_ends_at = live.happy_hour?.ends_at ?? null;
      line.happy_hour_starts_at = live.happy_hour?.starts_at ?? null;
    }
    toastStore.show(t('happyHour.ended'), 'info');
    return; // let user re-confirm
  }

  placing.value = true;
  try {
    const items = cart.value.map((i) => ({
      slug: i.slug,
      qty: i.qty,
      ...(i.qty_decimal != null ? { qty_decimal: i.qty_decimal } : {}),
      ...(i.options?.length ? { option_ids: i.options.map(o => o.id) } : {}),
    }));
    const payload = {
      restaurant: slug,
      items,
      fulfillment_type: form.fulfillment_type,
      customer_name: form.customer_name,
      customer_phone: form.customer_phone,
      customer_note: form.customer_note,
      delivery_address: form.delivery_address,
      // Coerce the (possibly manually-typed) coordinate fields to number|null so an
      // emptied manual input never posts '' to the backend serializer.
      delivery_lat: parseCoordinateValue(form.delivery_lat),
      delivery_lng: parseCoordinateValue(form.delivery_lng),
    };
    if (codChosen.value) {
      payload.payment_method = 'cash';
      if (guestCodChosen.value) payload.guest_cod = true;
    } else if (customerStore.isAuthenticated && !walletUnavailable.value) {
      // Wallet is a signed-in-only rail — a guest (pickup) order has no wallet to draw
      // on, so never send use_wallet for an unauthenticated customer.
      payload.use_wallet = true;
    }
    if (scheduleEnabled.value && scheduledFor.value) {
      const dt = new Date(scheduledFor.value);
      if (!Number.isNaN(dt.getTime())) payload.scheduled_for = dt.toISOString();
    }
    if (useLoyalty.value && loyaltyAvailable.value && loyaltyPoints.value > 0) {
      payload.redeem_points = loyaltyPoints.value;
    }
    const snapshot = checkoutSnapshot(payload);
    checkoutIdem = keyForCheckoutSnapshot(checkoutIdem, snapshot);
    const sameCart = isSameSnapshot(checkoutIdem, snapshot);
    payload.idempotency_key = checkoutIdem.key;
    let res;
    try {
      res = await api.post('/marketplace/order/', payload);
    } catch (postErr) {
      // Unknown outcome (no response / 5xx) keeps the key even if the cart is edited next —
      // that attempt may have placed and charged an order (lib/checkoutIdempotency).
      checkoutIdem = afterFailedCheckout(checkoutIdem, postErr);
      throw postErr;
    }
    checkoutIdem = null;
    const replayed = res.data?.idempotent_replay === true;
    // The order spent wallet balance / moved loyalty points server-side — force-refresh the
    // customer (fire-and-forget) so the order-status / account screens never show the stale
    // pre-order balance.
    if (customerStore.isAuthenticated) customerStore.fetchCustomer(true);
    if (replayed && !sameCart) {
      // The lost attempt was for an EARLIER version of this cart (key kept so it couldn't be
      // charged twice). That order is the one that exists — show it — but it lacks the later
      // edits: say so, and keep the edited cart (not cleared) so nothing is silently lost.
      try {
        localStorage.setItem('mktLastOrderNumber', String(res.data.order_number));
        localStorage.setItem('mktLastOrderAt', String(Date.now()));
        localStorage.setItem('mktLastOrderSlug', String(slug));
      } catch { /* storage unavailable */ }
      toastStore.show(t('cartPage_order.orderAlreadyPlacedEditsKept'), 'warning', 9000);
      router.push({ name: 'marketplace-order-status', params: { slug, orderNumber: res.data.order_number } });
      return;
    }
    // idempotent_replay for this same cart: an earlier attempt (response lost) had already
    // placed it — say it had already gone through rather than presenting it as freshly placed.
    if (replayed) {
      toastStore.show(t('cartPage_order.orderAlreadyPlaced'), 'info');
    }
    // Optionally persist the delivery address for future orders.
    if (form.fulfillment_type === 'delivery' && saveAddressAfterOrder.value && form.delivery_address) {
      try {
        // persistSavedAddress POSTs + prepends (so it's auto-selected next time), capped at 10.
        await persistSavedAddress({
          label: saveAddressLabel.value.trim() || '',
          address: form.delivery_address,
          location_url: '',
          lat: parseCoordinateValue(form.delivery_lat),
          lng: parseCoordinateValue(form.delivery_lng),
        });
      } catch { /* non-critical */ }
    }
    // Stamp localStorage so MarketplaceOrderStatus can show a "just placed" banner
    try {
      localStorage.setItem('mktLastOrderNumber', String(res.data.order_number));
      localStorage.setItem('mktLastOrderAt', String(Date.now()));
      localStorage.setItem('mktLastOrderSlug', String(slug));
    } catch { /* storage unavailable */ }
    // Clear the persisted cart now that the order is placed
    try { localStorage.removeItem(MKT_CART_KEY); } catch { /* ignore */ }
    // Navigate to order status page
    router.push({ name: 'marketplace-order-status', params: { slug, orderNumber: res.data.order_number } });
  } catch (err) {
    const code = err?.response?.data?.code;
    const guestCodErrors = {
      guest_cod_duplicate: 'cartPage.guestCodDuplicate',
      guest_cod_blocked: 'cartPage.guestCodBlocked',
      guest_cod_phone_rate_limited: 'cartPage.guestCodRateLimited',
      guest_cod_ip_rate_limited: 'cartPage.guestCodRateLimited',
      guest_cod_contact_required: 'cartPage.guestCodContactRequired',
      guest_cod_address_required: 'cartPage.guestCodAddressRequired',
      guest_cod_no_schedule: 'mktMenu.cashNotForScheduled',
      guest_cod_disabled: 'mktMenu.guestSignInToOrder',
    };
    if (code === 'wallet_real_money_disabled') {
      checkoutError.value = t(walletUnavailableLabelKey(restaurant.value?.business_type, 'mktMenu.walletUnavailable'));
    } else if (code === 'trusted_cod_rate_limited') {
      checkoutError.value = t('cartPage.guestCodRateLimited');
    } else if (code === 'guest_cod_cap_exceeded' || code === 'trusted_cod_cap_exceeded') {
      const cap = err?.response?.data?.cap ? fmtPrice(Number(err.response.data.cap)) : fmtPrice(Number(restaurant.value?.guest_cod_max_total || 0));
      checkoutError.value = t('cartPage.guestCodCapExceeded', { amount: cap });
    } else if (guestCodErrors[code]) {
      checkoutError.value = t(guestCodErrors[code]);
    } else if (code === 'auth_required') {
      // Don't leave the customer stuck with an error — open the sign-in modal so
      // they can sign in inline and retry without losing their cart.
      showAuthModal.value = true;
    } else if (code === 'wallet_insufficient') {
      // Our cached balance was stale — re-sync it so the wallet panel + shortfall gate are right.
      customerStore.fetchCustomer(true);
      checkoutError.value = t('mktMenu.walletInsufficientError');
    } else if (code === 'stale_options') {
      checkoutError.value = t('cartPage.staleOptions');
      toastStore.show(t('cartPage.staleOptions'), 'error');
    } else if (code === 'restaurant_closed') {
      checkoutError.value = t(closedLabelKey(restaurant.value?.business_type));
    } else if (code === 'items_unavailable') {
      // Mark the exact lines the server rejected (flagged in the cart, Place disabled,
      // "Remove" offered), name them, and refetch the menu in the background so the
      // storefront catches up with whatever changed (sold out / off-menu / out of window).
      const rejectedSlugs = Array.isArray(err?.response?.data?.slugs) ? err.response.data.slugs.map(String) : [];
      const marked = new Map();
      for (const rejectedSlug of rejectedSlugs) {
        if (cart.value.some((i) => i.slug === rejectedSlug)) marked.set(rejectedSlug, cartQty(rejectedSlug));
      }
      serverRejected.value = marked;
      checkoutError.value = unavailableNames.value.length
        ? t('cartPage.itemsUnavailable', { items: unavailableNames.value.join(', ') })
        : t('mktMenu.itemsUnavailable');
      fetchMenu({ silent: true });
    } else if (code === 'delivery_fee_unconfigured') {
      // Legacy tenant never priced delivery: backend refused delivery-only.
      form.fulfillment_type = 'pickup';
      checkoutError.value = t('cartPage.deliveryFeeUnconfigured');
    } else if (code === 'below_delivery_minimum') {
      const minimum = err?.response?.data?.minimum ? fmtPrice(Number(err.response.data.minimum)) : '';
      checkoutError.value = minimum
        ? t('mktMenu.deliveryMinOrderNotMet', { amount: minimum })
        : t('mktMenu.orderError');
    } else if (typeof code === 'string' && code.startsWith('loyalty_')) {
      // Points balance changed under us → refresh the customer so the UI re-syncs.
      customerStore.fetchCustomer(true);
      useLoyalty.value = false;
      // OPS-6b: never surface raw backend detail to customers — use the localized message.
      checkoutError.value = t('cartPage.loyaltyRedeemFailed');
    } else if (typeof code === 'string' && code.startsWith('schedule_')) {
      // OPS-6b: never surface raw backend detail to customers — use the localized message.
      checkoutError.value = t('cartPage.scheduleInvalid');
    } else {
      checkoutError.value = t('mktMenu.orderError');
    }
  } finally {
    placing.value = false;
  }
};

// Heavy35-A: re-entry guard across the WHOLE attempt, including the stale
// happy-hour price refetch await before the POST -- `placing` only turned
// on at the POST, so a double tap (or the sign-in retry) during that await
// ran two attempts. The wrapper holds `placing` from the first tap.
const placeOrder = async () => {
  if (placing.value) return;
  placing.value = true;
  try {
    await placeOrderInner();
  } finally {
    placing.value = false;
  }
};

// ── Category navigation (sticky nav + IntersectionObserver) ──────────────────
const activeCatId = ref(null);

const allCategories = computed(() => {
  const cats = [];
  for (const sc of filteredSuperCategories.value) {
    for (const cat of sc.categories || []) {
      if (cat.dishes?.length) cats.push({ id: cat.id, name: cat.name });
    }
  }
  return cats;
});

const scrollToCategory = (catId) => {
  mktSearchQuery.value = '';  // clear search so normal sections are visible
  activeCatId.value = catId;
  const el = document.getElementById(`mkt-cat-${catId}`);
  if (!el) return;
  // 56px: sticky nav height + a bit of breathing room
  const offset = 56;
  const top = el.getBoundingClientRect().top + window.scrollY - offset;
  window.scrollTo({ top, behavior: 'smooth' });
};

// ── Menu text search ──────────────────────────────────────────────────────────
const mktSearchQuery = ref('');
// Debounced mirror of mktSearchQuery (M-3 perf): the search-mode gate and the
// per-dish filter below read *this*, so the heavy filter over every dish only
// recomputes ~180ms after typing stops instead of on every keystroke. The input
// stays bound to the immediate mktSearchQuery for responsive typing; clearing
// (empty) applies at once so exiting search mode stays instant.
const mktSearchQueryDebounced = ref('');
let _mktSearchDebounce = null;
watch(mktSearchQuery, (q) => {
  clearTimeout(_mktSearchDebounce);
  if (!q) { mktSearchQueryDebounced.value = ''; return; }
  _mktSearchDebounce = setTimeout(() => { mktSearchQueryDebounced.value = q; }, 180);
});
const isMktSearchActive = computed(() => mktSearchQueryDebounced.value.trim().length > 0);

/** Search results grouped by category across all super-categories (also respects allergen filter). */
const mktSearchResults = computed(() => {
  const q = mktSearchQueryDebounced.value.trim().toLowerCase();
  if (!q) return [];
  const groups = [];
  for (const sc of restaurant.value?.super_categories || []) {
    for (const cat of sc.categories || []) {
      const matched = (cat.dishes || []).filter(d =>
        dishPassesAllergenFilter(d) && (
          (d.name || '').toLowerCase().includes(q) ||
          (d.description || '').toLowerCase().includes(q) ||
          (d.attributes?.sku || '').toLowerCase().includes(q) ||
          (d.attributes?.barcode || '').toLowerCase().includes(q) ||
          (d.attributes?.brand || '').toLowerCase().includes(q) ||
          [...(d.options || []), ...(d.option_groups || []).flatMap(g => g.options || [])]
            .some(o => (o.sku || '').toLowerCase().includes(q) || (o.barcode || '').toLowerCase().includes(q))
        )
      );
      if (matched.length) groups.push({ catName: cat.name, dishes: matched });
    }
  }
  return groups;
});

const mktTotalSearchCount = computed(() =>
  mktSearchResults.value.reduce((n, g) => n + g.dishes.length, 0)
);

let _catObserver = null;
const _setupCatObserver = () => {
  if (_catObserver) { _catObserver.disconnect(); _catObserver = null; }
  const sections = document.querySelectorAll('[data-mkt-cat]');
  if (!sections.length) return;
  _catObserver = new IntersectionObserver(
    (entries) => {
      // Pick the topmost intersecting section
      const visible = entries.filter((e) => e.isIntersecting);
      if (!visible.length) return;
      visible.sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      activeCatId.value = Number(visible[0].target.dataset.mktCat);
    },
    { rootMargin: '-15% 0px -70% 0px', threshold: 0 },
  );
  sections.forEach((el) => _catObserver.observe(el));
};

// Build a slug → live dish map from the loaded menu for price resolution.
const _buildDishMap = () => {
  const map = new Map();
  for (const sc of restaurant.value?.super_categories || []) {
    for (const cat of sc.categories || []) {
      for (const dish of cat.dishes || []) {
        if (dish.slug) map.set(dish.slug, dish);
      }
    }
  }
  return map;
};

// Cart lines the SERVER rejected at checkout (`items_unavailable` → `slugs`), as
// slug → quantity-in-cart at rejection time. The menu can't always explain a rejection
// (the dish went off-menu or finite stock ran short after the 60s menu cache), so the
// rejection itself marks the line. Keyed to the quantity so that lowering a qty the
// server said wasn't in stock lapses the mark (the customer can retry) instead of
// leaving the Place button disabled behind a stale flag.
const serverRejected = ref(new Map());

// Reactive set of cart slugs that can't be ordered right now: the live menu marks the
// dish sold-out / combo-unmakeable / outside its time window, or the server just rejected
// the line. Updates whenever the restaurant menu refreshes or the cart changes.
const unavailableSlugs = computed(() => {
  const map = _buildDishMap();
  const slugs = new Set();
  for (const item of cart.value) {
    const live = map.get(item.slug);
    // Heavy55 C: quote/on-request/stock-dead/dead-variant lines
    // block checkout too (off-menu stays server-rejection marked).
    if (live && cartLineUnavailable(item, live)) {
      slugs.add(item.slug);
    }
  }
  for (const [rejectedSlug, rejectedQty] of serverRejected.value) {
    if (cartQty(rejectedSlug) === rejectedQty) slugs.add(rejectedSlug);
  }
  return slugs;
});

// Customer-facing names of the unavailable cart lines (the line name, never the slug).
const unavailableNames = computed(() => {
  const names = [];
  for (const item of cart.value) {
    if (unavailableSlugs.value.has(item.slug) && !names.includes(item.name || item.slug)) {
      names.push(item.name || item.slug);
    }
  }
  return names;
});

// One-tap "Remove unavailable items" — drops every flagged line so the order can proceed.
const removeUnavailable = () => {
  const blocked = unavailableSlugs.value;
  if (!blocked.size) return;
  cart.value = cart.value.filter((i) => !blocked.has(i.slug));
  serverRejected.value = new Map();
  checkoutError.value = ''; // the "…unavailable: X, Y" message no longer applies
  // Removing the last line empties the cart — close the drawer (mirrors removeFromCart).
  if (!cart.value.length) checkoutOpen.value = false;
  toastStore.show(t('cartPage.unavailableItemsRemoved'), 'success');
};

// Pre-fill the cart from a re-order navigation (items_snapshot from CustomerOrderRef).
// Called after fetchMenu so live prices are available. Silently drops items no longer
// on the menu and shows a toast only when at least one price changed or an item was dropped.
const applyReorderItems = () => {
  const items = history.state?.reorderItems;
  if (!Array.isArray(items) || !items.length) return;
  // Resolve against the live menu: drops sold-out / off-menu dishes and re-prices the
  // rest (see lib/reorder.js). Dropping sold-out items here keeps reorder from seeding
  // a dish that would then block checkout via the unavailableSlugs guard.
  const { cart: newCart, priceChanged, dropped } = resolveMarketplaceReorderItems(items, _buildDishMap());
  if (!newCart.length) return;
  cart.value = newCart;
  if (priceChanged || dropped) {
    toastStore.show(t('cartPage.reorderPriceNote'), 'info');
  }
};

const showBackToTop = ref(false);
const _onPageScroll = () => { showBackToTop.value = window.scrollY > 400; };

onMounted(async () => {
  window.addEventListener('scroll', _onPageScroll, { passive: true });
  await customerStore.fetchCustomer();
  fetchMktSavedAddresses(); // non-blocking — degrades gracefully if unauthenticated
  await fetchMenu();
  applyReorderItems(); // resolve live prices after menu is loaded
  // Set up category observer after the menu DOM is rendered
  await nextTick();
  _setupCatObserver();
  // Highlight the first category by default
  if (allCategories.value.length) activeCatId.value = allCategories.value[0].id;
});
</script>

<style scoped>
.slide-up-enter-active,
.slide-up-leave-active {
  transition: transform 0.3s ease, opacity 0.3s ease;
}
.slide-up-enter-from,
.slide-up-leave-to {
  transform: translateY(100%);
  opacity: 0;
}

@media (prefers-reduced-motion: reduce) {
  .slide-up-enter-active,
  .slide-up-leave-active {
    transition: opacity 0.15s ease;
  }
  .slide-up-enter-from,
  .slide-up-leave-to {
    transform: none;
    opacity: 0;
  }
}
</style>
