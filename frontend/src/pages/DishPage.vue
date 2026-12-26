<template>
  <div class="relative ui-safe-bottom" :class="dish ? 'pb-56 sm:pb-10' : 'pb-8'">

    <!-- ── Loading ─────────────────────────────────────────────── -->
    <div v-if="menu.loading" role="status" aria-live="polite" :aria-label="t(loadingItemLabelKey(tenant.businessType))">
      <div class="ui-skeleton" style="height:min(70vw,400px)"></div>
      <div class="mt-5 space-y-4 px-4">
        <div class="flex gap-2">
          <div class="ui-skeleton h-5 w-20 rounded-full"></div>
          <div class="ui-skeleton h-5 w-14 rounded-full"></div>
        </div>
        <div class="ui-skeleton h-8 w-4/5 rounded-xl"></div>
        <div class="ui-skeleton h-5 w-2/3 rounded-xl"></div>
        <div class="ui-skeleton h-24 rounded-xl"></div>
        <div class="ui-skeleton h-36 rounded-xl"></div>
      </div>
    </div>

    <!-- ── Not found ────────────────────────────────────────────── -->
    <div v-else-if="!dish" class="ui-empty-state mx-4 mt-8 space-y-3 rounded-2xl" role="alert">
      <p class="ui-kicker">{{ categoryName }}</p>
      <p class="text-lg font-bold text-slate-100">{{ t('dishPage.notFoundTitle') }}</p>
      <p class="text-sm leading-relaxed text-slate-400">{{ t('dishPage.notFoundText') }}</p>
      <RouterLink :to="{ name: 'menu' }" class="ui-btn-primary justify-center">
        <AppIcon name="menu" class="h-3.5 w-3.5" />
        {{ t(catalogNavLabelKey(tenant.businessType)) }}
      </RouterLink>
    </div>

    <!-- ── Main ─────────────────────────────────────────────────── -->
    <template v-else>

      <!-- Full-bleed hero image -->
      <div
        data-theme-dark
        class="relative overflow-hidden bg-slate-950"
        :style="dish.image_url ? 'height:min(70vw,400px)' : 'height:min(44vw,240px)'"
      >
        <DishImage
          :src="heroImage"
          :name="dish.name"
          :seed="dish.slug"
          img-class="h-full w-full object-cover transition-transform duration-500"
          :class="selectedGalleryImage ? 'cursor-zoom-in' : ''"
          loading="eager"
          fetchpriority="high"
          @click="selectedGalleryImage && (lightboxOpen = true)"
        />
        <!-- gradient from top so controls are always readable -->
        <div class="pointer-events-none absolute inset-x-0 top-0 h-32 bg-gradient-to-b from-black/65 to-transparent" />
        <!-- gradient at bottom for depth -->
        <div class="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-black/40 to-transparent" />

        <!-- Back -->
        <button
          class="ui-touch-target absolute start-3 top-3 flex h-11 w-11 items-center justify-center rounded-full border border-white/25 bg-black/50 text-white backdrop-blur-md transition hover:bg-black/70 active:scale-95"
          :aria-label="t('common.goBack')"
          @click="goBack"
        >
          <AppIcon name="arrowLeft" class="h-4 w-4 rtl:scale-x-[-1]" />
        </button>

        <!-- Cart badge -->
        <RouterLink
          v-if="cart.count"
          :to="{ name: 'cart' }"
          :aria-label="t('dishPage.cartWithCount', { count: cart.count })"
          class="ui-touch-target absolute end-3 top-3 flex h-11 items-center gap-1.5 rounded-full border border-white/25 bg-black/50 px-3.5 text-xs font-bold text-white backdrop-blur-md transition hover:bg-black/70"
        >
          <AppIcon name="cart" class="h-3.5 w-3.5" />
          {{ cart.count }}
        </RouterLink>

        <!-- Zoom hint — only shown when a real image exists -->
        <div
          v-if="selectedGalleryImage"
          class="pointer-events-none absolute bottom-3 end-3 flex h-8 w-8 items-center justify-center rounded-full bg-black/45 text-white/70 backdrop-blur-sm"
        >
          <svg xmlns="http://www.w3.org/2000/svg" class="h-3.5 w-3.5" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
            <path fill-rule="evenodd" d="M8 4a4 4 0 100 8 4 4 0 000-8zM2 8a6 6 0 1110.89 3.476l4.817 4.817a1 1 0 01-1.414 1.414l-4.816-4.816A6 6 0 012 8z" clip-rule="evenodd"/>
            <path d="M8 6a.75.75 0 01.75.75V7.5h.75a.75.75 0 010 1.5H8.75v.75a.75.75 0 01-1.5 0V9H6.5a.75.75 0 010-1.5h.75V6.75A.75.75 0 018 6z"/>
          </svg>
        </div>
      </div>

      <!-- ── Content ──────────────────────────────────────────── -->
      <!-- Heavy26 C gallery carousel: thumbnails switch the hero/lightbox -->
      <div v-if="galleryList.length > 1" class="flex gap-2 overflow-x-auto px-4 pt-3" role="listbox" :aria-label="t('menu.photos')">
        <button
          v-for="(src, idx) in galleryList"
          :key="src"
          type="button"
          role="option"
          :aria-selected="idx === selectedGalleryIndex"
          :aria-label="`${t('menu.photos')} ${idx + 1}/${galleryList.length}`"
          class="h-16 w-16 shrink-0 overflow-hidden rounded-xl border-2 transition"
          :class="idx === selectedGalleryIndex ? 'border-[var(--color-secondary)]' : 'border-slate-800 opacity-70'"
          @click="selectedGalleryIndex = idx"
        >
          <img :src="src" :alt="dish.name" loading="lazy" decoding="async" class="h-full w-full object-cover" />
        </button>
      </div>

      <div class="px-4 pt-5 space-y-6 ui-reveal">

        <!-- Chips / status badges -->
        <div class="flex flex-wrap gap-2">
          <span class="ui-chip-strong text-[11px] tracking-wide uppercase">{{ categoryName }}</span>
          <span v-if="dish.is_combo" class="ui-chip border-violet-500/40 bg-violet-500/10 text-violet-300 text-[11px] font-semibold">{{ t('combos.badge') }}</span>
          <span v-for="tag in dish.tags" :key="tag" class="ui-chip text-[11px]">{{ tagLabel(tag) }}</span>
          <span v-if="isBrowseOnlyPlan" class="ui-chip bg-sky-500/20 text-sky-200 text-[11px]">{{ t('dishPage.menuOnly') }}</span>
          <span v-if="dish.is_available === false" class="ui-chip border-red-500/40 bg-red-500/10 text-red-300 text-[11px]">{{ t('menu.soldOut') }}</span>
          <span v-if="dish.is_schedule_available === false" class="ui-chip border-slate-600/50 bg-slate-800/60 text-slate-400 text-[11px]">{{ t('menu.notAvailableNow') }}</span>
          <span v-if="dish.combo_unavailable" class="ui-chip border-amber-500/40 bg-amber-500/10 text-amber-300 text-[11px]">{{ t('combos.unavailable') }}</span>
          <span v-if="isWeightDish" class="ui-chip border-teal-500/40 bg-teal-500/10 text-teal-300 text-[11px] font-semibold">{{ t('menu.perKg') }}</span>
          <span v-if="isQuoteDish" class="ui-chip border-amber-500/40 bg-amber-500/10 text-amber-300 text-[11px] font-semibold">{{ t('menu.priceOnRequest') }}</span>
          <span v-if="dish.is_demo" class="ui-chip border-cyan-500/40 bg-cyan-500/10 text-cyan-300 text-[11px] font-semibold">{{ t('menu.demoBadge') }}</span>
          <span v-if="galleryCount > 1" class="ui-chip border-slate-700/50 text-slate-400 text-[11px]">{{ galleryCount }} {{ t('menu.photos') }}</span>
        </div>

        <!-- Title + price -->
        <div class="flex items-start gap-4">
          <h1 class="ui-display flex-1 text-2xl font-extrabold leading-snug tracking-tight text-slate-50 sm:text-3xl">{{ dish.name }}</h1>
          <div class="mt-0.5 shrink-0 flex flex-col items-end gap-0.5">
            <span class="rounded-full bg-[var(--color-secondary)] px-4 py-1.5 text-sm font-extrabold tabular-nums text-slate-900 shadow-lg shadow-[var(--color-secondary)]/30">
              {{ isQuoteDish ? t('menu.priceOnRequest') : dish.happy_hour && Number(dish.effective_price) < Number(dish.price) ? formatPrice(dish.effective_price) : formatPrice(dish.price) }}
            </span>
            <template v-if="dish.happy_hour && Number(dish.effective_price) < Number(dish.price)">
              <span class="tabular-nums text-xs text-slate-500 line-through">{{ formatPrice(dish.price) }}</span>
              <span class="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">{{ t('happyHour.percentOff', { pct: dish.happy_hour.percent_off }) }} {{ t('happyHour.until', { time: dish.happy_hour.ends_at }) }}</span>
            </template>
          </div>
        </div>

        <!-- Brand / pack-size (retail attributes) -->
        <p v-if="dish.attributes?.brand || dish.attributes?.unit" class="text-[11px] text-slate-500">{{ [dish.attributes?.brand, dish.attributes?.unit].filter(Boolean).join(' · ') }}</p>

        <!-- Description -->
        <p v-if="dish.description" class="text-[15px] leading-relaxed text-slate-300/90">{{ dish.description }}</p>

        <!-- Combo includes -->
        <div v-if="dish.is_combo && dish.combo_components?.length" class="rounded-xl border border-violet-900/40 bg-violet-950/15 px-4 py-3 space-y-1.5">
          <p class="text-xs font-semibold uppercase tracking-wide text-violet-300">{{ t('combos.includes') }}</p>
          <ul class="space-y-1">
            <li v-for="comp in dish.combo_components" :key="comp.component_id" class="flex items-center gap-2 text-sm text-slate-300">
              <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-violet-400/60" aria-hidden="true" />
              <span>{{ comp.name }}</span>
              <span class="text-slate-500">×{{ comp.qty }}</span>
            </li>
          </ul>
        </div>

        <!-- Option groups -->
        <div v-if="dish.option_groups?.length" class="ui-section-band space-y-5">
          <fieldset v-for="group in dish.option_groups" :key="group.id" class="space-y-3 border-0 m-0 p-0">
            <div class="flex items-center justify-between gap-2">
              <legend class="float-start text-sm font-bold text-slate-200 tracking-tight">
                {{ group.name }}
                <span v-if="group.min_select > 0" class="ms-1.5 rounded-full bg-amber-400/15 px-2 py-0.5 text-[10px] font-semibold text-amber-300 ring-1 ring-amber-400/20">{{ t('dishPage.required') }}</span>
              </legend>
              <span class="ui-data-strip text-[11px] shrink-0">{{ group.max_select > 1 ? t('dishPage.pickUpTo', { n: group.max_select }) : t('dishPage.pickOne') }}</span>
            </div>
            <ul class="grid gap-2 text-sm sm:grid-cols-2 clear-both">
              <li
                v-for="opt in group.options" :key="opt.id"
                class="ui-selection-card"
                :data-active="groupIsSelected(group.id, opt.id)"
                :data-warning="group.min_select > 0 && groupSelectedCount(group.id) < group.min_select"
              >
                <label class="flex min-h-[2.75rem] w-full cursor-pointer items-center gap-3 py-1">
                  <input
                    v-if="group.max_select === 1"
                    type="radio"
                    :name="`group-${group.id}`"
                    :value="opt.id"
                    :checked="groupIsSelected(group.id, opt.id)"
                    :disabled="!variantAvailable(opt)"
                    class="h-4 w-4 shrink-0 accent-[var(--color-secondary)] disabled:opacity-40"
                    @change="toggleInGroup(group.id, opt.id, group.max_select, group.min_select, $event)"
                  />
                  <input
                    v-else
                    type="checkbox"
                    :value="opt.id"
                    :checked="groupIsSelected(group.id, opt.id)"
                    :disabled="!variantAvailable(opt)"
                    class="h-4 w-4 shrink-0 rounded accent-[var(--color-secondary)] disabled:opacity-40"
                    @change="toggleInGroup(group.id, opt.id, group.max_select, group.min_select, $event)"
                  />
                  <p class="min-w-0 flex-1 font-medium text-slate-100 leading-snug">{{ opt.name }}</p>
                  <span v-if="optionDisplayPrice(opt).amount > 0" class="shrink-0 text-xs font-bold tabular-nums text-[var(--color-secondary)]">
                    {{ optionDisplayPrice(opt).absolute ? '' : '+' }}{{ formatPrice(optionDisplayPrice(opt).amount) }}
                  </span>
                </label>
              </li>
            </ul>
          </fieldset>
          <p v-if="hasGroupMissing" role="alert" class="flex items-center gap-1.5 text-xs font-medium text-amber-300">
            <AppIcon name="info" class="h-3 w-3 shrink-0" aria-hidden="true" />
            {{ t('dishPage.selectRequiredOptions') }}
          </p>
        </div>

        <!-- Flat options (legacy) -->
        <fieldset v-if="dish.options?.length" class="ui-section-band space-y-3 border-0 m-0 p-0">
          <legend class="text-sm font-bold text-slate-200 tracking-tight">{{ t('dishPage.options') }}</legend>
          <ul class="grid gap-2 text-sm sm:grid-cols-2">
            <li
              v-for="opt in dish.options" :key="opt.id"
              class="ui-selection-card"
              :data-active="isOptionSelected(opt.id)"
              :data-warning="opt.is_required && !isOptionSelected(opt.id)"
            >
              <label class="flex min-h-[2.75rem] w-full cursor-pointer items-center gap-3 py-1">
                <input
                  v-model="selectedOptionIds"
                  type="checkbox"
                  :value="opt.id"
                  :disabled="!variantAvailable(opt)"
                  class="h-4 w-4 shrink-0 rounded accent-[var(--color-secondary)] disabled:opacity-40"
                />
                <div class="min-w-0 flex-1">
                  <p class="font-medium text-slate-100 leading-snug">{{ opt.name }}</p>
                  <p v-if="opt.is_required" class="text-[10px] text-amber-300 mt-0.5">{{ t('dishPage.required') }}</p>
                </div>
                <span v-if="optionDisplayPrice(opt).amount > 0" class="shrink-0 text-xs font-bold tabular-nums text-[var(--color-secondary)]">{{ optionDisplayPrice(opt).absolute ? '' : '+' }}{{ formatPrice(optionDisplayPrice(opt).amount) }}</span>
              </label>
            </li>
          </ul>
          <p v-if="hasUngroupedRequiredMissing" role="alert" class="flex items-center gap-1.5 text-xs font-medium text-amber-300">
            <AppIcon name="info" class="h-3 w-3 shrink-0" aria-hidden="true" />
            {{ t('dishPage.selectRequiredOptions') }}
          </p>
        </fieldset>

        <!-- Desktop add-to-cart (sm+) -->
        <div class="hidden sm:block rounded-2xl border border-slate-700/50 bg-slate-900/60 p-5 space-y-4 shadow-lg shadow-black/20">
          <!-- Selected options summary -->
          <div v-if="selectedOptionObjects.length" class="flex flex-wrap gap-1.5">
            <span
              v-for="opt in selectedOptionObjects" :key="opt.id"
              class="inline-flex items-center gap-1 rounded-full border border-slate-700/60 bg-slate-800/70 px-2.5 py-1 text-[11px] text-slate-300"
            >
              {{ opt.name }}
              <span v-if="optionDisplayPrice(opt).amount > 0" class="font-semibold text-[var(--color-secondary)]">{{ optionDisplayPrice(opt).absolute ? '' : '+' }}{{ formatPrice(optionDisplayPrice(opt).amount) }}</span>
            </span>
          </div>
          <!-- Price + controls row -->
          <div class="flex items-center gap-3">
            <span class="ui-qty-control inline-flex items-center rounded-full border p-1">
              <button class="ui-press h-9 w-9 rounded-full text-base font-bold text-slate-200" :aria-label="t('dishPage.decreaseQuantity')" @click="decrementQty">−</button>
              <input v-model.number="qty" type="number" :min="isWeightDish ? weightMinOf(dish) : 1" :max="isWeightDish ? 999 : 99" :step="isWeightDish ? weightStepOf(dish) : 1" class="w-14 border-0 bg-transparent text-center text-sm font-semibold text-slate-100 focus:outline-none" :aria-label="t('dishPage.qty')" />
              <button class="ui-press h-9 w-9 rounded-full text-base font-bold text-slate-200" :aria-label="t('dishPage.increaseQuantity')" @click="incrementQty">+</button>
            </span>
            <div class="min-w-0">
              <p class="text-xl font-extrabold tabular-nums text-[var(--color-secondary)]">{{ isQuoteDish ? t('menu.priceOnRequest') : formatPrice(totalWithOptions) }}</p>
              <p v-if="isWeightDish || qty > 1" class="text-[11px] text-slate-500 tabular-nums">{{ qtyDisplay }} × {{ formatPrice(unitPriceWithOptions) }}</p>
            </div>
            <button
              class="ui-btn-primary ms-auto px-7 py-3 text-sm font-bold tracking-tight"
              :disabled="orderingDisabled"
              :class="orderingDisabled ? 'cursor-not-allowed opacity-60' : ''"
              @click="addToCart"
            >
              <AppIcon v-if="!isBrowseOnlyPlan" name="plus" class="h-4 w-4" />
              {{ isQuoteDish ? t('menu.quoteRequest') : isBrowseOnlyPlan ? t('dishPage.browseOnlyPlan') : cart.canCheckout || cart.canWhatsapp ? t('dishPage.addToCart') : t('dishPage.addContactToOrder') }}
            </button>
            <button
              class="ui-share-btn shrink-0 rounded-xl border border-slate-700/60 bg-slate-800/50 p-2.5 text-slate-400 transition-colors hover:text-slate-200 hover:bg-slate-700/50"
              :aria-label="t('dishPage.shareDish')"
              @click="shareDish"
            >
              <AppIcon name="share" class="h-4 w-4" />
            </button>
          </div>
          <p v-if="hasRequiredMissing" role="alert" class="flex items-center gap-1.5 text-xs font-medium text-amber-300">
            <AppIcon name="info" class="h-3 w-3 shrink-0" aria-hidden="true" />
            {{ t('dishPage.selectRequiredOptions') }}
          </p>
          <p v-if="!isRestaurantOpen" class="text-xs text-amber-300">{{ t('dishPage.restaurantClosedNotice') }}</p>
        </div>

        <!-- Similar dishes -->
        <div v-if="similarDishes.length" :ref="similarVis.target" class="space-y-3 pb-4">
          <p class="ui-kicker tracking-widest">{{ t('dishPage.similarDishes') }}</p>
          <div class="grid gap-3 sm:grid-cols-2">
            <template v-if="showSimilarSkeletons">
              <div v-for="n in 2" :key="'sk-' + n" class="h-32 ui-skeleton rounded-2xl"></div>
            </template>
            <RouterLink
              v-for="(item, index) in visibleSimilarDishes" :key="item.slug"
              :to="{ name: 'dish', params: { category: props.category, dish: item.slug } }"
              class="group ui-panel ui-surface-lift ui-reveal overflow-hidden"
              :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
              :aria-label="item.name"
            >
              <div class="relative h-28 overflow-hidden rounded-t-2xl">
                <DishImage :src="item.image_url" :name="item.name" :seed="item.slug" img-class="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.05]" loading="lazy" />
              </div>
              <div class="flex items-start justify-between gap-2 p-3 pb-3.5">
                <p class="line-clamp-2 text-sm font-semibold leading-snug text-slate-100" :title="item.name">{{ item.name }}</p>
                <p class="shrink-0 text-sm font-extrabold tabular-nums text-[var(--color-secondary)]">{{ formatPrice(item.price) }}</p>
              </div>
            </RouterLink>
          </div>
        </div>

      </div>
    </template>

    <!-- ══ Lightbox ══ -->
    <Teleport to="body">
      <Transition name="lightbox">
        <div
          v-if="lightboxOpen && dish"
          ref="lightboxDialogRef"
          role="dialog"
          aria-modal="true"
          aria-labelledby="dish-lightbox-dialog-title"
          class="fixed inset-0 z-[200] flex cursor-zoom-out items-center justify-center bg-black/96 backdrop-blur-sm"
          @click="lightboxOpen = false"
        >
          <h2 id="dish-lightbox-dialog-title" class="sr-only">{{ dish.name }}</h2>
          <img
            :src="heroImage"
            :alt="dish.name"
            loading="lazy"
            decoding="async"
            class="max-h-[95dvh] max-w-[95vw] rounded-xl object-contain shadow-2xl shadow-black/60"
            @click.stop
          />
          <button
            class="absolute end-4 top-4 flex h-10 w-10 items-center justify-center rounded-full border border-white/20 bg-black/60 text-white transition-colors hover:bg-black/80"
            :aria-label="t('common.close')"
            @click="lightboxOpen = false"
          >
            <AppIcon name="close" class="h-5 w-5" />
          </button>
        </div>
      </Transition>
    </Teleport>

    <!-- ══ Mobile sticky bottom bar ══ -->
    <div
      v-if="dish"
      ref="dishBarRef"
      class="ui-dish-bar fixed bottom-[calc(5.15rem+var(--safe-bottom))] start-3 end-3 z-20 overflow-hidden rounded-2xl px-4 py-3.5 backdrop-blur-xl sm:hidden"
      :class="hasRequiredMissing ? 'ring-1 ring-amber-500/50' : ''"
    >
      <!-- top shimmer line — amber when options missing, secondary otherwise -->
      <div
        class="pointer-events-none absolute inset-x-0 top-0 h-px"
        :style="hasRequiredMissing
          ? 'background: linear-gradient(90deg, transparent, rgba(245,158,11,0.7), transparent)'
          : 'background: linear-gradient(90deg, transparent, rgba(var(--color-secondary-rgb,245,158,11),0.5), transparent)'"
      />

      <!-- Row 1: dish name + price -->
      <div class="flex items-start justify-between gap-3">
        <div class="min-w-0">
          <p class="truncate text-sm font-bold text-slate-100 leading-snug" :title="dish.name">{{ dish.name }}</p>
          <!-- selected options summary chips -->
          <div v-if="selectedOptionObjects.length" class="mt-1.5 flex flex-wrap gap-1">
            <span
              v-for="opt in selectedOptionObjects"
              :key="opt.id"
              class="inline-flex items-center gap-0.5 rounded-full border border-slate-700/60 bg-slate-800/70 px-2 py-0.5 text-[10px] text-slate-300"
            >
              {{ opt.name }}<span v-if="Number(opt.price_delta) > 0" class="font-semibold text-[var(--color-secondary)]">&nbsp;+{{ formatPrice(opt.price_delta) }}</span>
            </span>
          </div>
          <!-- required-options warning -->
          <p v-if="hasRequiredMissing" role="alert" class="mt-1 flex items-center gap-1 text-[11px] font-medium text-amber-400">
            <AppIcon name="info" class="h-3 w-3 shrink-0" aria-hidden="true" />
            {{ t('dishPage.selectRequiredOptions') }}
          </p>
        </div>
        <!-- price block -->
        <div class="shrink-0 text-end">
          <p class="text-base font-extrabold tabular-nums text-[var(--color-secondary)]">{{ formatPrice(totalWithOptions) }}</p>
          <p v-if="isWeightDish || qty > 1" class="text-[11px] tabular-nums text-slate-500">{{ qtyDisplay }} × {{ formatPrice(unitPriceWithOptions) }}</p>
        </div>
      </div>

      <!-- Row 2: qty stepper + share + add button -->
      <div class="mt-3 flex items-center gap-2">
        <span class="ui-qty-control inline-flex items-center rounded-full border p-1">
          <QtyStepperButton :aria-label="t('dishPage.decreaseQuantity')" @click="decrementQty">−</QtyStepperButton>
          <input v-model.number="qty" type="number" :min="isWeightDish ? weightMinOf(dish) : 1" :max="isWeightDish ? 999 : 99" :step="isWeightDish ? weightStepOf(dish) : 1" class="w-14 border-0 bg-transparent text-center text-sm font-semibold text-slate-100 focus:outline-none" :aria-label="t('dishPage.qty')" />
          <QtyStepperButton :aria-label="t('dishPage.increaseQuantity')" @click="incrementQty">+</QtyStepperButton>
        </span>
        <button
          class="ui-share-btn shrink-0 rounded-xl border border-slate-700/60 bg-slate-800/50 p-2.5 text-slate-400 transition-colors hover:text-slate-200"
          :aria-label="t('dishPage.shareDish')"
          @click="shareDish"
        >
          <AppIcon name="share" class="h-4 w-4" />
        </button>
        <button
          class="ui-btn-primary ms-auto flex-1 py-3 text-sm font-bold tracking-tight"
          :disabled="orderingDisabled"
          :class="orderingDisabled ? 'cursor-not-allowed opacity-60' : ''"
          @click="addToCart"
        >
          <AppIcon name="plus" class="h-4 w-4" />
          {{ isQuoteDish ? t('menu.quoteRequest') : isBrowseOnlyPlan ? t('dishPage.viewOnly') : t('dishPage.add') }}
        </button>
      </div>
    </div>

  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch, watchEffect } from 'vue';
import { useRouter } from 'vue-router';
import AppIcon from '../components/AppIcon.vue';
import DishImage from '../components/DishImage.vue';
import QtyStepperButton from '../components/QtyStepperButton.vue';
import { useI18n } from '../composables/useI18n';
import { useFocusTrap } from '../composables/useFocusTrap';
import { useMenuStore } from '../stores/menu';
import { useCartStore } from '../stores/cart';
import { useToastStore } from '../stores/toast';
import { useTenantStore } from '../stores/tenant';
import { useVisibility } from '../composables/useVisibility';
import { useToastClearance } from '../composables/useToastClearance';
import { canAddToCartNow } from '../lib/businessHours';
import { catalogNavLabelKey, currentlyClosedLabelKey, loadingItemLabelKey, soldOutToastKey } from '../lib/deliveryVocab';
import {
  dishVariantsSoldOut, firstAvailableOption, formatWeightQty,
  isPriceOnRequest, isQuoteMode, isWeightMode, nextWeightQty,
  optionDisplayPrice, packLineFields, quoteLineFields, selectedVariantImage, snapPackQty,
  snapWeightQty, variantAvailable, variantGalleryImages, variantUnitPrice, weightMinOf, weightStepOf,
} from '../lib/shopCatalog';
import { trackEvent } from '../lib/analytics';

const props = defineProps({ category: String, dish: String });

const router = useRouter();
const menu   = useMenuStore();
const cart   = useCartStore();
const tenant = useTenantStore();
const toast  = useToastStore();
const { currentLocale, formatPrice, t } = useI18n();
// Free-form owner tags have no i18n key: fall back to the raw tag, never the key.
const tagLabel = (tag) => { const k = `dishPage.tag_${tag}`; const v = t(k); return v === k ? String(tag).replace(/_/g, ' ') : v; };
const similarVis = useVisibility();

const qty               = ref(1);
const dishBarRef        = ref(null);
useToastClearance(dishBarRef);
const selectedOptionIds = ref([]);
const groupSelections   = ref({});
const lightboxOpen      = ref(false);
const lightboxDialogRef = ref(null);
useFocusTrap(lightboxDialogRef, lightboxOpen, { onEscape: () => { lightboxOpen.value = false; } });

const meta          = computed(() => tenant.resolvedMeta || null);
const dishes        = computed(() => menu.dishes[props.category] || []);
const dish          = computed(() => dishes.value.find((d) => d.slug === props.dish));

const menuCategories = computed(() => Array.isArray(menu.categories) ? menu.categories : []);
const categoryName   = computed(() => menuCategories.value.find((c) => c.slug === props.category)?.name || props.category);

// Similarity ranking (C-11): `dishes` is already this dish's own category list,
// so every candidate shares the category. Rank by shared tags first, then
// price proximity; slug breaks ties so the order is deterministic. The old
// code just took the four cheapest dishes in the catalogue.
const similarDishes = computed(() => {
  const current = dish.value;
  if (!current) return [];
  const currentTags = new Set(Array.isArray(current.tags) ? current.tags : []);
  const currentPrice = Number(current.price) || 0;
  const scored = dishes.value
    .filter((d) => d.slug !== props.dish)
    .map((d) => {
      const tags = Array.isArray(d.tags) ? d.tags : [];
      return {
        dish: d,
        sharedTags: tags.filter((tag) => currentTags.has(tag)).length,
        priceGap: Math.abs((Number(d.price) || 0) - currentPrice),
      };
    });
  scored.sort((a, b) =>
    b.sharedTags - a.sharedTags ||
    a.priceGap - b.priceGap ||
    String(a.dish.slug).localeCompare(String(b.dish.slug))
  );
  return scored.slice(0, 4).map((entry) => entry.dish);
});
const showSimilarSkeletons  = computed(() => menu.loading && !similarVis.isVisible.value);
const visibleSimilarDishes  = computed(() => similarVis.isVisible.value ? similarDishes.value : []);

const isBrowseOnlyPlan  = computed(() => tenant.isBrowseOnlyPlan === true);
// Raw manual `is_open` toggle — one input to the add-to-cart permission. The
// "closed" notice (template) reads this same flag so it stays in lockstep with
// the gate text (notice says ordering is disabled).
const isRestaurantOpen  = computed(() => meta.value?.profile?.is_open !== false);
// Dine-in (table QR) is immediate-only. When the authoritative verdict says the
// restaurant is closed NOW, a dine-in add builds a cart that can never check out
// (table orders have no order-ahead escape), so block it — mirroring the backend
// order gate. Pickup/delivery stay addable when closed-now (order-ahead valid).
const isTableContextOrder = computed(() => Boolean(cart.tableSlug || cart.tableLabel));
const dineInClosed      = computed(
  () => !canAddToCartNow({ profile: meta.value?.profile, isTableContext: isTableContextOrder.value })
);

// ── Option helpers ────────────────────────────────────────────────────────────
const groupIsSelected = (groupId, optionId) => {
  const sel = groupSelections.value[groupId];
  return Array.isArray(sel) ? sel.includes(optionId) : sel === optionId;
};

const toggleInGroup = (groupId, optionId, maxSelect, minSelect = 0, event = null) => {
  const current = Array.isArray(groupSelections.value[groupId])
    ? [...groupSelections.value[groupId]]
    : groupSelections.value[groupId] != null ? [groupSelections.value[groupId]] : [];
  const idx = current.indexOf(optionId);
  if (idx >= 0) {
    if (current.length > Math.max(minSelect, 0)) current.splice(idx, 1);
  } else {
    if (current.length >= maxSelect) {
      if (maxSelect <= 1) {
        // Single-select (radio) group: picking another option replaces the
        // current one — that IS the pick, so the swap stays allowed.
        current.splice(0, current.length, optionId);
      } else {
        // Multi-select group at capacity: block the new pick and say so —
        // never silently drop the oldest selection (C-11). The existing
        // selection is left unchanged (early return skips the assignment).
        toast.show(t('dishPage.maxSelectReached', { n: maxSelect }), 'error');
        // Reset the just-clicked box to the true selection state: the browser
        // already toggled it before firing change, and the block changes no
        // state, so the next render produces identical vnodes and Vue never
        // re-patches :checked -- without this the box stays visually checked
        // although the pick was refused (C-11).
        if (event?.target) event.target.checked = groupIsSelected(groupId, optionId);
        return;
      }
    } else {
      current.push(optionId);
    }
  }
  groupSelections.value = { ...groupSelections.value, [groupId]: current };
};

const allSelectedOptionIds = computed(() => {
  const grouped = Object.values(groupSelections.value)
    .flatMap((sel) => (Array.isArray(sel) ? sel : sel != null ? [sel] : []))
    .filter((id) => id != null);
  return [...selectedOptionIds.value, ...grouped];
});

const allSelectedOptionIdsSorted = computed(() =>
  [...allSelectedOptionIds.value].map((x) => Number(x)).filter((x) => Number.isInteger(x) && x > 0).sort((a, b) => a - b)
);

const selectedOptionObjects = computed(() => {
  if (!dish.value) return [];
  const allOptions = [...(dish.value.options || []), ...(dish.value.option_groups || []).flatMap((g) => g.options || [])];
  const byId = new Map(allOptions.map((o) => [o.id, o]));
  return allSelectedOptionIdsSorted.value.map((id) => byId.get(id)).filter(Boolean);
});

const selectedOptionNote = computed(() => {
  if (!selectedOptionObjects.value.length || !dish.value) return '';
  const bits = selectedOptionObjects.value.map((opt) => { const p = optionDisplayPrice(opt); return `${opt.name} (${p.absolute ? '' : '+'}${formatPrice(p.amount)})`; });
  return `${t('dishPage.options')}: ${bits.join(', ')}`;
});

// Heavy30 C: absolute variant price replaces base (variantUnitPrice).
// Use effective_price (happy-hour discounted base) when active; option deltas are never discounted.
const dishBasePrice        = computed(() => {
  const d = dish.value;
  if (d?.happy_hour && Number(d.effective_price) < Number(d.price)) return Number(d.effective_price);
  return Number(d?.price) || 0;
});
const unitPriceWithOptions = computed(() => variantUnitPrice(dishBasePrice.value, selectedOptionObjects.value));
const totalWithOptions     = computed(() => unitPriceWithOptions.value * (qty.value || 1));

const groupSelectedCount = (groupId) => {
  const sel = groupSelections.value[groupId];
  return Array.isArray(sel) ? sel.length : sel != null ? 1 : 0;
};

const hasUngroupedRequiredMissing = computed(() =>
  dish.value?.options?.some((opt) => opt.is_required && variantAvailable(opt) && !selectedOptionIds.value.includes(opt.id)) || false
);
const hasGroupMissing = computed(() =>
  dish.value?.option_groups?.some((g) => g.min_select > 0 && groupSelectedCount(g.id) < g.min_select) || false
);
const hasRequiredMissing  = computed(() => hasUngroupedRequiredMissing.value || hasGroupMissing.value);
const isDishSoldOut       = computed(() => dish.value?.is_available === false || dishVariantsSoldOut(dish.value));
// Heavy24 C: quote/service is request-only everywhere — the detail page
// used to add it to the cart at a fixed price (checkout then refused).
// Heavy30 C: price-on-request is request-only here too (was addable
// to cart at a null price; checkout then refused).
const isQuoteDish         = computed(() => isQuoteMode(dish.value) || isPriceOnRequest(dish.value));
const isWeightDish        = computed(() => isWeightMode(dish.value));
const galleryList         = computed(() => variantGalleryImages(dish.value, selectedOptionObjects.value));
const galleryCount        = computed(() => galleryList.value.length);
const selectedGalleryIndex = ref(0);
const selectedGalleryImage = computed(() =>
  galleryList.value[Math.min(selectedGalleryIndex.value, galleryList.value.length - 1)] || '');
// Heavy39 C: the variant photo leads galleryList, so the hero is
// the tapped thumb (variant first) instead of the variant photo
// overriding every gallery tap. Picking a new variant re-leads.
const heroImage = computed(() =>
  selectedGalleryImage.value || dish.value?.image_url || '');
watch(() => selectedVariantImage(selectedOptionObjects.value),
  () => { selectedGalleryIndex.value = 0; });
const isDishScheduleUnavailable = computed(() => dish.value?.is_schedule_available === false);
const isComboUnavailable  = computed(() => dish.value?.combo_unavailable === true);
const orderingDisabled    = computed(() => hasRequiredMissing.value || !isRestaurantOpen.value || dineInClosed.value || isBrowseOnlyPlan.value || isDishSoldOut.value || isDishScheduleUnavailable.value || isComboUnavailable.value);
const isOptionSelected    = (optionId) => selectedOptionIds.value.includes(optionId);

// ── Qty ───────────────────────────────────────────────────────────────────────
// Heavy26 C: qty is kg (fractional, step/min snapped) for weight
// dishes, whole units otherwise. Backend validates the same rules.
const normalizeQty  = (v) => {
  if (isWeightDish.value) return snapWeightQty(dish.value, Number(v) > 0 ? Number(v) : weightMinOf(dish.value));
  // Heavy30 C: pack products snap to pack min/step (cap 999 like cart).
  if (packLineFields(dish.value)) return snapPackQty(dish.value, Number(v) > 0 ? Number(v) : 1);
  const p = Number(v); return !Number.isFinite(p) ? 1 : Math.min(999, Math.max(1, Math.round(p)));
};
const incrementQty  = () => {
  const step = packLineFields(dish.value)?.pack_step_qty || 1;
  qty.value = isWeightDish.value ? nextWeightQty(dish.value, qty.value, 1) : normalizeQty((qty.value || 1) + step);
};
const decrementQty  = () => {
  const step = packLineFields(dish.value)?.pack_step_qty || 1;
  qty.value = isWeightDish.value ? nextWeightQty(dish.value, qty.value, -1) : normalizeQty((qty.value || 1) - step);
};
const qtyDisplay = computed(() => (isWeightDish.value ? `${formatWeightQty(qty.value)} kg` : String(qty.value)));

// ── Cart ──────────────────────────────────────────────────────────────────────
const addToCart = () => {
  if (!isRestaurantOpen.value)        { toast.show(t('dishPage.restaurantCurrentlyClosed'), 'error'); return; }
  if (dineInClosed.value)             { toast.show(t(currentlyClosedLabelKey(tenant.businessType, 'cartPage.restaurantCurrentlyClosed')), 'error'); return; }
  if (isDishSoldOut.value)            { toast.show(t(soldOutToastKey(tenant.businessType)), 'error'); return; }
  if (isDishScheduleUnavailable.value){ toast.show(t('menu.notAvailableNow'), 'error'); return; }
  if (isBrowseOnlyPlan.value)         { toast.show(t('dishPage.orderingDisabledForPlan'), 'info'); return; }
  if (!dish.value) return;
  if (hasRequiredMissing.value)       { toast.show(t('dishPage.selectRequiredOptionsFirst'), 'error'); return; }
  const quantity = isWeightDish.value ? 1 : normalizeQty(qty.value);
  const weightQty = isWeightDish.value ? snapWeightQty(dish.value, qty.value) : null;
  const optionSig = allSelectedOptionIdsSorted.value.join(',');
  cart.add({
    key:              `${dish.value.slug}::${optionSig}`,
    slug:             dish.value.slug,
    name:             dish.value.name,
    image_url:        selectedVariantImage(selectedOptionObjects.value) || dish.value.image_url || '',
    price:            Number(unitPriceWithOptions.value),
    currency:         dish.value.currency,
    qty:              quantity,
    ...(weightQty != null ? {
      selling_mode: 'weight', qty_decimal: weightQty,
      unit_step: weightStepOf(dish.value), min_qty: weightMinOf(dish.value),
    } : packLineFields(dish.value) ? {
      pack_min_qty: packLineFields(dish.value).pack_min_qty,
      pack_step_qty: packLineFields(dish.value).pack_step_qty,
    } : {}),
    // Heavy35 C: quote/on-request request line (price 0, pack kept).
    ...(quoteLineFields(dish.value) || {}),
    note:             selectedOptionNote.value,
    option_ids:       allSelectedOptionIdsSorted.value,
    option_labels:    selectedOptionObjects.value.map((opt) => opt.name),
    happy_hour_ends_at: dish.value.happy_hour?.ends_at ?? null,
    happy_hour_starts_at: dish.value.happy_hour?.starts_at ?? null,
  });
  toast.show(t('dishPage.addedToCart'), 'success');
};

// ── Navigation ──────────────────────────────────────────────────────────────
// Guard the back button (mirrors NotFound.vue): only pop history when there is
// somewhere to pop to, otherwise land on the menu instead of dead-ending or
// exiting the app on a deep-linked / first-visit dish page.
const goBack = () => {
  if (window.history.length > 2) router.back();
  else router.push({ name: 'menu' });
};

// ── Share ─────────────────────────────────────────────────────────────────────
const shareDish = async () => {
  if (!dish.value) return;
  const url = window.location.href;
  const title = dish.value.name || '';
  const text = dish.value.description ? dish.value.description.slice(0, 100) : title;
  if (typeof navigator.share === 'function') {
    try { await navigator.share({ title, text, url }); return; } catch { /* best-effort: ignore failures */ }
  }
  try { await navigator.clipboard.writeText(url); toast.show(t('dishPage.shareDishCopied'), 'success'); }
  catch { toast.show(t('dishPage.shareDishFailed'), 'error'); }
};

// ── Watches ───────────────────────────────────────────────────────────────────
watch(() => dish.value?.id, () => {
  qty.value = isWeightDish.value ? weightMinOf(dish.value) : (packLineFields(dish.value)?.qty || 1);
  selectedGalleryIndex.value = 0;
  selectedOptionIds.value = []; groupSelections.value = {};
});

watch(() => dish.value?.slug, (slug) => {
  if (!slug) return;
  trackEvent('dish_view', { source: 'customer_dish', category_slug: props.category, dish_slug: slug }, { onceKey: `dish:${slug}` });
}, { immediate: true });

watch(() => props.category, (slug) => {
  if (slug) { if (!menuCategories.value.length) menu.fetchCategories(); menu.fetchDishesByCategory(slug); }
}, { flush: 'post' });

watch(() => currentLocale.value, () => {
  if (!props.category) return;
  menu.fetchCategories(true);
  menu.fetchDishesByCategory(props.category, true);
});

onMounted(() => {
  if (!tenant.meta) tenant.fetchMeta();
  if (!menuCategories.value.length) menu.fetchCategories();
  if (!menu.dishes[props.category]) menu.fetchDishesByCategory(props.category);
});

watchEffect(() => {
  qty.value = normalizeQty(qty.value);
  if (dish.value?.options?.length) {
    dish.value.options.forEach((opt) => {
      if (opt.is_required && variantAvailable(opt) && !selectedOptionIds.value.includes(opt.id)) selectedOptionIds.value.push(opt.id);
    });
  }
  if (dish.value?.option_groups?.length) {
    dish.value.option_groups.forEach((group) => {
      const first = firstAvailableOption(group.options);
      if (group.min_select > 0 && first && groupSelectedCount(group.id) === 0) {
        groupSelections.value = { ...groupSelections.value, [group.id]: [first.id] };
      }
    });
  }
});
</script>

<style scoped>
.lightbox-enter-active { transition: opacity 200ms ease; }
.lightbox-leave-active { transition: opacity 150ms ease; }
.lightbox-enter-from,
.lightbox-leave-to     { opacity: 0; }
</style>
