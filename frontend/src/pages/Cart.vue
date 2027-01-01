<template>
  <div class="space-y-3 px-3 py-2 pb-28 sm:space-y-4 sm:px-4 sm:py-4 sm:pb-6 ui-safe-bottom">

    <!-- ── Header (RISK FE-2) ──────────────────────────────────────────────── -->
    <CartHeader
      :has-items="cart.items.length > 0"
      :count-label="itemCountLabel(cart.count)"
      :plan-label="planLabel"
      :table-label="tableLabelModel"
      :busy="cartBusy"
      @clear="clearCart"
    />

    <!-- ── Status banners + empty state (RISK FE-2) ────────────────────────── -->
    <div
      v-if="cart.tableContextExpired || cart.cartExpired"
      class="flex items-start justify-between gap-3 rounded-2xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-100"
      role="alert"
    >
      <span>
        <span class="block font-semibold">{{ t('dailyReady.tableExpiredTitle') }}</span>
        <span class="block text-xs text-amber-200/85">{{ cart.tableContextExpired ? t('dailyReady.tableExpiredBody') : t('dailyReady.cartExpiredBody') }}</span>
      </span>
      <button type="button" class="ui-touch-target shrink-0 rounded-xl border border-amber-400/50 px-3 text-xs font-semibold" @click="cart.dismissExpiryNotice()">{{ t('common.dismiss') }}</button>
    </div>

    <CartClosedBanner v-if="!isRestaurantOpen && !isBrowseOnlyPlan" />

    <!-- A7: WhatsApp is the only ordering channel here but it cannot be
         reached (entitlement off, or no resolvable number -> backend
         contact_missing after the whole form). Say so up front, with a
         call fallback when a number is known; never a silent dead end. -->
    <div
      v-if="showNoOrderChannel"
      data-testid="cart-no-order-channel"
      role="status"
      class="space-y-2 rounded-2xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-amber-100"
    >
      <p class="text-sm font-semibold">{{ t('cartPage.noOrderChannelTitle') }}</p>
      <p class="text-xs leading-relaxed text-amber-200/85">{{ t('cartPage.noOrderChannelBody') }}</p>
      <a
        v-if="callHref"
        :href="callHref"
        data-testid="cart-call-business"
        class="ui-btn-outline ui-touch-target inline-flex justify-center px-4 text-sm"
      >{{ t('cartPage.callBusiness') }}</a>
    </div>

    <!-- P0-5: mixed priced + devis cart -- name the split instead
         of silently hiding every in-app CTA for all lines. -->
    <div
      v-if="hasQuoteLines && hasPricedLines && cart.items.length"
      data-testid="mixed-quote-banner"
      role="status"
      class="rounded-2xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-100"
    >
      <p class="text-xs leading-relaxed">{{ t('cartPage.mixedQuoteBanner') }}</p>
    </div>

    <CartBrowseOnlyBanner v-if="isBrowseOnlyPlan" />
    <CartEmptyState v-else-if="!cart.items.length" />

    <!-- ── Main ─────────────────────────────────────────────────────────────── -->
    <!-- Heavy37 A: fieldset-disabled locks EVERY form control (name/
         phone/fulfillment/schedule/address/tip/payment/loyalty/auth)
         while an order/handoff/checkout is in flight; buildPayload()
         reads them after the tip/HH awaits. -->
    <fieldset
      v-else
      class="grid gap-3 xl:grid-cols-[minmax(0,1.15fr),minmax(21rem,0.85fr)] xl:items-start m-0 min-w-0 border-0 p-0"
      :aria-busy="cartBusy"
      :disabled="cartBusy"
    >

      <!-- ── Left: item list ─────────────────────────────────────────────── -->
      <div class="min-w-0 space-y-2">
        <CartLineItem
          v-for="(item, index) in cart.items"
          :key="item.key"
          :item="item"
          :index="index"
          :editable="isLineEditable(item)"
          :busy="cartBusy"
          :format-price="formatPrice"
          @decrement="decrementLine(item.key)"
          @increment="incrementLine(item.key)"
          @remove="removeLine(item.key)"
          @edit="openEditLine(item)"
        />

        <!-- Unavailable items warning -->
        <div
          v-if="unavailableSlugs.length"
          role="alert"
          class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2.5 text-xs text-amber-100"
        >
          <p class="min-w-0 flex-1">{{ t('cartPage.unavailableItemsDetected', { items: unavailableNames.join(', ') }) }}</p>
          <button class="ui-touch-target shrink-0 ui-btn-outline px-2.5 py-1 text-xs disabled:opacity-50" :disabled="cartBusy" @click="removeUnavailable">
            <AppIcon name="close" class="h-3 w-3" aria-hidden="true" />
            {{ t('cartPage.removeUnavailableItems') }}
          </button>
        </div>
      </div>

      <!-- ── Right: order panel ──────────────────────────────────────────── -->
      <aside
        v-if="!isBrowseOnlyPlan"
        class="ui-reveal min-w-0 xl:sticky xl:top-[calc(var(--safe-top)+5.75rem)] xl:self-start"
        :style="{ '--ui-delay': '84ms' }"
      >
        <section class="ui-glass p-4 sm:p-5 space-y-4">

          <!-- Compact total header (RISK FE-2) -->
          <CartTotalHeader
            :grand-total="orderGrandTotal"
            :count-label="itemCountLabel(cart.count)"
            :fulfillment-type="fulfillmentType"
            :format-price="formatPrice"
          />

          <div class="border-t border-slate-800/50" />

          <!-- ── Table QR context ── -->
          <div
            v-if="isTableContextOrder"
            class="rounded-xl border border-emerald-500/35 bg-emerald-500/10 p-3 space-y-2"
          >
            <div>
              <p class="text-sm font-semibold text-emerald-100">{{ t('cartPage.tableQrOrder') }}</p>
              <p class="text-xs text-emerald-200/75 mt-0.5">
                {{ t('cartPage.tableContextDetected', { table: cart.tableLabel || '-' }) }}
                {{ t('cartPage.optionalNoteOnly') }}
              </p>
            </div>
            <label class="block space-y-1">
              <span class="text-[11px] text-emerald-200/75">{{ t('cartPage.tableCustomerNameOptional') }}</span>
              <input
                v-model.trim="customerNameModel"
                type="text"
                maxlength="80"
                class="ui-input"
                autocomplete="name"
                :placeholder="t('cartPage.tableCustomerNamePlaceholder')"
                @input="clearFieldError('customer_name')"
              />
            </label>
            <label class="block space-y-1">
              <span class="text-[11px] text-emerald-200/75">{{ t('cartPage.tableCustomerPhoneOptional') }}</span>
              <input
                v-model.trim="customerPhoneModel"
                type="tel"
                maxlength="30"
                class="ui-input"
                autocomplete="tel"
                inputmode="tel"
                :placeholder="t('cartPage.tableCustomerPhonePlaceholder')"
                @input="clearFieldError('customer_phone')"
              />
              <span class="block text-[10px] text-emerald-200/60">{{ t('cartPage.tableCustomerPhoneHint') }}</span>
            </label>
          </div>

          <!-- ── Fulfillment selector ── -->
          <!-- Signed-in customers, plus guests when this restaurant allows
               guest cash-on-delivery (no OTP; staff confirm by phone). -->
          <div v-else-if="customerStore.isAuthenticated || guestMode || whatsappGuestMode" class="space-y-3">
            <!-- Guest COD identity: name + phone for the confirmation call -->
            <div v-if="guestMode || whatsappGuestMode" class="space-y-2 rounded-xl border border-emerald-500/30 bg-emerald-500/8 p-3" data-testid="guest-cod-panel">
              <p class="text-sm font-semibold text-emerald-200">{{ isMenuOnlyMode ? t('cartPage.menuOnlyTitle') : t('cartPage.guestCodTitle') }}</p>
              <p class="text-[13px] leading-relaxed text-slate-300">{{ isMenuOnlyMode ? t('cartPage.menuOnlyBody') : t(guestCodBodyKey(tenant.businessType)) }}</p>
              <label class="block space-y-1">
                <span class="text-xs font-medium text-slate-300">{{ t('cartPage.guestCodName') }}</span>
                <input id="cart-guest-name" v-model.trim="customerNameModel" type="text" maxlength="120" class="ui-input" autocomplete="name" :aria-invalid="fieldErrors.customer_name ? 'true' : undefined" :aria-describedby="fieldErrors.customer_name ? 'cart-guest-name-error' : undefined" @input="clearFieldError('customer_name')" />
                <p v-if="fieldErrors.customer_name" id="cart-guest-name-error" role="alert" class="text-xs text-red-300">{{ fieldErrors.customer_name }}</p>
              </label>
              <label class="block space-y-1">
                <span class="text-xs font-medium text-slate-300">{{ t('cartPage.guestCodPhone') }}</span>
                <input id="cart-guest-phone" v-model.trim="customerPhoneModel" type="tel" maxlength="30" class="ui-input" autocomplete="tel" inputmode="tel" placeholder="+212 6XX XXX XXX" :aria-invalid="fieldErrors.customer_phone ? 'true' : undefined" :aria-describedby="fieldErrors.customer_phone ? 'cart-guest-phone-error' : undefined" @input="clearFieldError('customer_phone')" />
                <p v-if="fieldErrors.customer_phone" id="cart-guest-phone-error" role="alert" class="text-xs text-red-300">{{ fieldErrors.customer_phone }}</p>
              </label>
              <button type="button" class="ui-touch-target inline-flex items-center text-[13px] font-semibold text-slate-200 underline underline-offset-2 hover:text-white" @click="showAuthModal = true">{{ isMenuOnlyMode ? t('cartPage.joinSignInInstead') : t('cartPage.guestCodSignInInstead') }}</button>
            </div>
            <div :class="['grid gap-2', deliveryEnabled ? 'grid-cols-2' : 'grid-cols-1']">
              <!-- Pickup pill -->
              <button
                class="relative flex items-center gap-2 min-h-[2.75rem] rounded-xl border px-3 text-[13px] font-semibold transition-all focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 focus:outline-none"
                :aria-pressed="fulfillmentType === 'pickup'"
                :class="fulfillmentType === 'pickup'
                  ? 'border-[var(--color-secondary)]/55 bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]'
                  : 'border-slate-700/60 bg-slate-900/40 text-slate-400 hover:border-slate-600 hover:text-slate-200'"
                @click="fulfillmentType = 'pickup'"
              >
                <AppIcon name="menu" class="h-3.5 w-3.5 shrink-0" />
                {{ t('cartPage.pickup') }}
                <span v-if="fulfillmentType === 'pickup'" class="ms-auto h-1.5 w-1.5 rounded-full bg-[var(--color-secondary)]" />
              </button>
              <!-- Delivery pill -->
              <button
                v-if="deliveryEnabled"
                class="relative flex items-center gap-2 min-h-[2.75rem] rounded-xl border px-3 text-[13px] font-semibold transition-all focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 focus:outline-none"
                :aria-pressed="fulfillmentType === 'delivery'"
                :class="fulfillmentType === 'delivery'
                  ? 'border-[var(--color-secondary)]/55 bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]'
                  : 'border-slate-700/60 bg-slate-900/40 text-slate-400 hover:border-slate-600 hover:text-slate-200'"
                @click="fulfillmentType = 'delivery'"
              >
                <AppIcon name="truck" class="h-3.5 w-3.5 shrink-0" />
                {{ t('cartPage.delivery') }}
                <span v-if="fulfillmentType === 'delivery'" class="ms-auto h-1.5 w-1.5 rounded-full bg-[var(--color-secondary)]" />
              </button>
            </div>
            <p v-if="fieldErrors.fulfillment_type" id="cart-fulfillment-error" role="alert" class="text-xs text-red-300">{{ fieldErrors.fulfillment_type }}</p>

            <!-- ── Express checkout (opt-in: remember fulfillment + address + payment) ── -->
            <div v-if="customerStore.isAuthenticated && !isMenuOnlyMode" class="rounded-xl border border-slate-700/60 bg-slate-900/40 p-3">
              <div class="flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <p class="text-xs font-semibold text-slate-200">{{ t('cartPage.expressCheckoutTitle') }}</p>
                  <p class="text-[11px] text-slate-400 mt-0.5">{{ t('cartPage.expressCheckoutHint') }}</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  :aria-checked="expressCheckout"
                  :aria-label="t('cartPage.expressCheckoutTitle')"
                  class="ui-tap-expand relative h-6 w-11 shrink-0 rounded-full border transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
                  :class="expressCheckout ? 'border-[var(--color-secondary)]/60 bg-[var(--color-secondary)]/30' : 'border-slate-600 bg-slate-800'"
                  @click="toggleExpressCheckout"
                >
                  <span
                    class="absolute top-[1px] h-5 w-5 rounded-full transition-transform"
                    :class="expressCheckout ? 'translate-x-5 rtl:-translate-x-5 bg-[var(--color-secondary)]' : 'translate-x-[1px] rtl:-translate-x-[1px] bg-slate-500'"
                  />
                </button>
              </div>
              <p v-if="expressCheckout && expressApplied" class="mt-1.5 flex items-center gap-1 text-[11px] text-emerald-400">
                <AppIcon name="check" class="h-3 w-3 shrink-0" />
                {{ t('cartPage.expressCheckoutApplied') }}
              </p>
            </div>

            <!-- ── When: ASAP vs scheduled (pickup/delivery only) ── -->
            <div v-if="canSchedule" class="space-y-2 rounded-xl border border-slate-700/50 bg-slate-950/40 p-3">
              <p class="text-xs font-semibold text-slate-300">{{ t('cartPage.whenTitle') }}</p>
              <div class="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  class="min-h-[2.75rem] rounded-xl border px-3 text-[13px] font-semibold transition-all focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 focus:outline-none"
                  :aria-pressed="!scheduleEnabled"
                  :class="!scheduleEnabled
                    ? 'border-[var(--color-secondary)]/55 bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]'
                    : 'border-slate-700/60 bg-slate-900/40 text-slate-400 hover:border-slate-600 hover:text-slate-200'"
                  @click="scheduleEnabled = false"
                >
                  {{ t('cartPage.scheduleAsap') }}
                </button>
                <button
                  type="button"
                  class="min-h-[2.75rem] rounded-xl border px-3 text-[13px] font-semibold transition-all focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 focus:outline-none"
                  :aria-pressed="scheduleEnabled"
                  :class="scheduleEnabled
                    ? 'border-[var(--color-secondary)]/55 bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]'
                    : 'border-slate-700/60 bg-slate-900/40 text-slate-400 hover:border-slate-600 hover:text-slate-200'"
                  @click="scheduleEnabled = true"
                >
                  {{ t('cartPage.scheduleLater') }}
                </button>
              </div>
              <div v-if="scheduleEnabled" class="space-y-1">
                <input
                  id="cart-scheduled-for"
                  v-model="scheduledFor"
                  type="datetime-local"
                  :min="minScheduleDatetime"
                  :aria-label="t('cartPage.scheduleLater')"
                  :aria-invalid="fieldErrors.scheduled_for ? 'true' : undefined"
                  :aria-describedby="fieldErrors.scheduled_for ? 'cart-scheduled-for-error' : undefined"
                  class="w-full rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2 text-sm text-slate-100 focus:border-[var(--color-secondary)]/55 focus:outline-none"
                />
                <p class="text-[11px] text-slate-500">{{ t('cartPage.scheduleHint') }}</p>
                <p v-if="fieldErrors.scheduled_for" id="cart-scheduled-for-error" class="text-xs text-red-300">{{ fieldErrors.scheduled_for }}</p>
              </div>
            </div>

            <!-- ── Delivery form ── -->
            <div v-if="isDelivery" class="space-y-3 rounded-xl border border-slate-700/50 bg-slate-950/40 p-3">

              <!-- Saved addresses -->
              <div v-if="customerStore.isAuthenticated && savedAddresses.length" class="space-y-1.5">
                <p class="text-[10px] font-semibold uppercase tracking-widest text-slate-500">{{ t('cartPage.savedAddresses') }}</p>
                <div class="space-y-1">
                  <div
                    v-for="addr in savedAddresses"
                    :key="addr.id"
                    class="flex items-center gap-2 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2 text-xs"
                  >
                    <button class="ui-touch-target min-h-[44px] min-w-0 flex-1 text-start hover:text-indigo-300 transition-colors focus-visible:underline focus:outline-none" @click="applySavedAddress(addr)">
                      <span v-if="addr.label" class="font-medium text-slate-200 me-1.5">{{ addr.label }}</span>
                      <span class="text-slate-400 truncate" :title="addr.address">{{ addr.address }}</span>
                    </button>
                    <button class="ui-tap-expand shrink-0 text-slate-600 hover:text-red-400 transition-colors" :aria-label="t('common.remove')" @click="deleteSavedAddress(addr.id)">
                      <AppIcon name="close" class="h-3 w-3" />
                    </button>
                  </div>
                </div>
              </div>

              <!-- Zone info chips -->
              <div v-if="deliveryZoneDesc || deliveryMinOrder > 0" class="flex flex-wrap gap-1.5">
                <span v-if="deliveryZoneDesc" class="inline-flex items-center gap-1 rounded-full border border-slate-700/60 bg-slate-900/60 px-2.5 py-1 text-[11px] text-slate-300">
                  <AppIcon name="info" class="h-3 w-3 shrink-0 text-slate-400" />
                  {{ t('cartPage.deliveryZoneInfo', { desc: deliveryZoneDesc }) }}
                </span>
                <span
                  v-if="deliveryMinOrder > 0"
                  class="inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px]"
                  :class="Number(cart.total) >= deliveryMinOrder
                    ? 'border-emerald-500/40 bg-emerald-500/8 text-emerald-300'
                    : 'border-amber-500/40 bg-amber-500/8 text-amber-300'"
                >
                  {{ deliveryMinGap > 0
                    ? t('cartPage.deliveryMinAddMore', { amount: formatPrice(deliveryMinGap) })
                    : t('cartPage.deliveryMinOrderLabel', { amount: formatPrice(deliveryMinOrder) }) }}
                </span>
              </div>

              <!-- Delivery fee note (distance-aware) -->
              <div v-if="deliveryOutOfRange" class="flex items-start gap-1.5 text-[11px] text-rose-300">
                <AppIcon name="info" class="h-3 w-3 shrink-0 mt-px" />
                {{ t('cartPage.deliveryOutOfRange', { km: deliveryPricing.radiusKm }) }}
              </div>
              <div v-else-if="deliveryIsFree" class="flex items-center gap-1.5 text-[11px] text-emerald-400">
                <AppIcon name="check" class="h-3 w-3 shrink-0" />
                {{ t('cartPage.deliveryFee') }}: {{ t('cartPage.free') }}
              </div>
              <div v-else-if="deliveryFeeIsDistance" class="flex items-center gap-1.5 text-[11px] text-slate-400">
                <AppIcon name="location" class="h-3 w-3 shrink-0" />
                {{ t('cartPage.deliveryFeeDistance', { fee: formatPrice(deliveryFeeAmount), km: deliveryDistanceKm }) }}
              </div>
              <div v-else-if="deliveryPricing.perKm > 0" class="flex items-center gap-1.5 text-[11px] text-slate-400">
                <AppIcon name="location" class="h-3 w-3 shrink-0" />
                {{ t('cartPage.deliveryFeeByDistance') }}
              </div>
              <div v-else-if="deliveryFeeAmount === 0" class="flex items-center gap-1.5 text-[11px] text-emerald-400">
                <AppIcon name="check" class="h-3 w-3 shrink-0" />
                {{ t('cartPage.deliveryFee') }}: {{ t('cartPage.free') }}
              </div>
              <div v-else class="flex items-center gap-1.5 text-[11px] text-slate-400">
                <AppIcon name="truck" class="h-3 w-3 shrink-0" />
                {{ t('cartPage.deliveryFee') }}: {{ formatPrice(deliveryFeeAmount) }}
              </div>

              <!-- ── Delivery location ── -->
              <div v-if="!isMenuOnlyMode" class="space-y-2">
                <p class="text-xs font-semibold text-slate-300">{{ t('cartPage.deliveryLocationTitle') }}</p>
                <p class="text-[11px] text-amber-300/90">{{ t('cartPage.pinRequired') }}</p>

                <!-- Primary: use current location (fastest path) -->
                <button
                  class="ui-btn-primary w-full justify-center py-2.5 text-sm disabled:opacity-50"
                  :disabled="locating"
                  :aria-describedby="locationError ? 'cart-location-error' : undefined"
                  @click="useCurrentLocation"
                >
                  <AppIcon name="location" class="h-4 w-4" />
                  {{ locating ? t('cartPage.locating') : t('cartPage.useCurrentLocation') }}
                </button>

                <!-- Secondary actions -->
                <!-- Progressive disclosure: "More location options" and the clear
                     button appear only once a pin/URL is set. This collapses three
                     competing entry methods into one default GPS path. -->
                <div class="flex flex-wrap gap-1.5">
                  <button
                    class="inline-flex items-center gap-1 rounded-full border border-slate-700/60 bg-slate-800/50 px-2.5 py-1 text-[11px] text-slate-300 hover:border-slate-500 hover:text-slate-100 transition-colors"
                    @click="openInAppMapPicker"
                  >
                    <AppIcon name="location" class="h-3 w-3 shrink-0" />
                    {{ t('cartPage.pickPinInApp') }}
                  </button>
                  <button
                    v-if="hasLocationCoords || deliveryLocationUrl"
                    class="inline-flex items-center gap-1 rounded-full border border-slate-700/60 bg-slate-800/50 px-2.5 py-1 text-[11px] text-slate-400 hover:border-slate-500 hover:text-slate-200 transition-colors"
                    :aria-expanded="showMoreLocationOptions || !!deliveryLocationUrl"
                    @click="showMoreLocationOptions = !showMoreLocationOptions"
                  >
                    {{ t('cartPage.moreLocationOptions') }}
                    <span aria-hidden="true" class="text-[10px] rtl:scale-x-[-1]">{{ (showMoreLocationOptions || deliveryLocationUrl) ? '▾' : '▸' }}</span>
                  </button>
                  <button
                    v-if="hasLocationCoords || deliveryLocationUrl"
                    class="inline-flex items-center gap-1 rounded-full border border-red-500/30 bg-red-500/8 px-2.5 py-1 text-[11px] text-red-300 hover:bg-red-500/15 transition-colors"
                    @click="clearLocation"
                  >
                    <AppIcon name="close" class="h-3 w-3 shrink-0" />
                    {{ t('cartPage.clearLocation') }}
                  </button>
                </div>

                <!-- GPS status -->
                <p class="text-[11px]" :class="hasLocationCoords ? 'text-emerald-400/80' : 'text-slate-600'">
                  {{ hasLocationCoords
                    ? t('cartPage.locationReady', { lat: formatCoordinate(deliveryLat), lng: formatCoordinate(deliveryLng) })
                    : t('cartPage.noCoordinatesYet') }}
                </p>
                <p v-if="locationError" id="cart-location-error" role="alert" class="text-xs text-red-300">{{ locationError }}</p>

                <!-- More options: paste a map link (collapsed by default) -->
                <div v-show="showMoreLocationOptions || deliveryLocationUrl" class="space-y-1 pt-1">
                  <button
                    type="button"
                    class="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-slate-200 transition-colors"
                    @click="openExternalMap"
                  >
                    <AppIcon name="link" class="h-3 w-3 shrink-0" />
                    {{ t('cartPage.openExternalMap') }}
                  </button>
                  <span class="block text-[11px] text-slate-400">{{ t('cartPage.pinRequired') }}</span>
                  <div class="flex gap-1.5">
                    <input
                      id="cart-map-url"
                      ref="deliveryUrlInputRef"
                      v-model.trim="deliveryLocationUrl"
                      type="text"
                      maxlength="500"
                      class="ui-input flex-1 min-w-0"
                      :class="waitingForPaste ? 'ring-2 ring-[var(--color-secondary)]/40' : ''"
                      inputmode="url"
                      placeholder="https://maps.google.com/..."
                      :aria-label="t('cartPage.pinRequired')"
                      :aria-invalid="fieldErrors.delivery_location_url ? 'true' : undefined"
                      :aria-describedby="fieldErrors.delivery_location_url ? 'cart-map-url-error' : undefined"
                      @input="clearFieldError('delivery_location_url')"
                    />
                    <button
                      type="button"
                      class="shrink-0 min-h-[2.75rem] rounded-xl border px-3 text-[13px] font-semibold transition-all focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 focus:outline-none"
                      :class="waitingForPaste
                        ? 'border-[var(--color-secondary)]/70 bg-[var(--color-secondary)]/15 text-[var(--color-secondary)]'
                        : 'border-slate-600 bg-slate-800/60 text-slate-400 hover:border-slate-500 hover:text-slate-200'"
                      @click="pasteMapLink"
                    >{{ t('cartPage.pasteLink') }}</button>
                  </div>
                  <p v-if="fieldErrors.delivery_location_url" id="cart-map-url-error" class="text-xs text-red-300">{{ fieldErrors.delivery_location_url }}</p>
                </div>
              </div>

              <!-- Address (SECOND — optional when map link filled) -->
              <label class="block space-y-1">
                <span class="text-[11px]" :class="deliveryLocationUrl ? 'text-slate-500' : 'text-slate-400'">
                  {{ deliveryLocationUrl ? t('cartPage.deliveryAddressOptionalWhenPin') : t('cartPage.deliveryAddressRequired') }}
                </span>
                <textarea
                  id="cart-address"
                  v-model.trim="deliveryAddress"
                  rows="2"
                  maxlength="180"
                  class="ui-textarea"
                  autocomplete="street-address"
                  :placeholder="t('cartPage.deliveryAddressPlaceholder')"
                  :aria-invalid="fieldErrors.delivery_address ? 'true' : undefined"
                  :aria-describedby="fieldErrors.delivery_address ? 'cart-address-error' : undefined"
                  @input="clearFieldError('delivery_address')"
                ></textarea>
                <p v-if="fieldErrors.delivery_address" id="cart-address-error" class="text-xs text-red-300">{{ fieldErrors.delivery_address }}</p>
              </label>

              <!-- Wave D-C: structured dropoff detail (landmark-first) -->
              <div class="grid grid-cols-2 gap-2" data-testid="cart-landmark-fields">
                <label class="block space-y-1">
                  <span class="text-[11px] text-slate-400">{{ t('cartPage.deliveryQuarter') }}</span>
                  <input v-model.trim="deliveryQuarter" type="text" maxlength="120" class="ui-input" :placeholder="t('cartPage.deliveryQuarterPlaceholder')" />
                </label>
                <label class="block space-y-1">
                  <span class="text-[11px] text-slate-400">{{ t('cartPage.deliveryFloor') }}</span>
                  <input v-model.trim="deliveryFloor" type="text" maxlength="60" class="ui-input" :placeholder="t('cartPage.deliveryFloorPlaceholder')" />
                </label>
                <label class="col-span-2 block space-y-1">
                  <span class="text-[11px] text-slate-400">{{ t('cartPage.deliveryLandmark') }}</span>
                  <input v-model.trim="deliveryLandmark" type="text" maxlength="200" class="ui-input" :placeholder="t('cartPage.deliveryLandmarkPlaceholder')" />
                </label>
                <label class="col-span-2 block space-y-1">
                  <span class="text-[11px] text-slate-400">{{ t('cartPage.deliveryInstructions') }}</span>
                  <input v-model.trim="deliveryInstructions" type="text" maxlength="300" class="ui-input" :placeholder="t('cartPage.deliveryInstructionsPlaceholder')" />
                </label>
              </div>

              <!-- Save address -->
              <div v-if="customerStore.isAuthenticated && deliveryAddress" class="space-y-1.5">
                <label class="flex items-center gap-2 cursor-pointer">
                  <input v-model="saveAddressAfterOrder" type="checkbox" class="rounded" />
                  <span class="text-xs text-slate-400">{{ t('cartPage.saveAddress') }}</span>
                </label>
                <input
                  v-if="saveAddressAfterOrder"
                  v-model.trim="saveAddressLabel"
                  type="text"
                  maxlength="60"
                  class="ui-input text-xs"
                  :placeholder="t('cartPage.saveAddressLabelPlaceholder')"
                  :aria-label="t('cartPage.saveAddressLabelPlaceholder')"
                />
              </div>

              <!-- Advanced: lat / lng (collapsed) -->
              <div>
                <button
                  type="button"
                  class="flex items-center gap-1 text-[11px] text-slate-500 hover:text-slate-300 transition-colors"
                  :aria-expanded="locationAdvancedOpen"
                  @click="locationAdvancedOpen = !locationAdvancedOpen"
                >
                  <span aria-hidden="true" class="rtl:scale-x-[-1]">{{ locationAdvancedOpen ? '▾' : '▸' }}</span>
                  {{ t('cartPage.latitudeOptional') }} / {{ t('cartPage.longitudeOptional') }}
                </button>
                <div v-if="locationAdvancedOpen" class="mt-2 grid grid-cols-2 gap-2">
                  <label class="block space-y-1">
                    <span class="text-[11px] text-slate-400">{{ t('cartPage.latitudeOptional') }}</span>
                    <input
                      v-model.number="deliveryLat"
                      type="number"
                      step="any"
                      class="ui-input"
                      inputmode="decimal"
                      placeholder="33.5731"
                      :aria-invalid="fieldErrors.delivery_lat ? 'true' : undefined"
                      :aria-describedby="fieldErrors.delivery_lat ? 'cart-lat-error' : undefined"
                      @input="clearFieldError('delivery_lat')"
                    />
                    <p v-if="fieldErrors.delivery_lat" id="cart-lat-error" class="text-xs text-red-300">{{ fieldErrors.delivery_lat }}</p>
                  </label>
                  <label class="block space-y-1">
                    <span class="text-[11px] text-slate-400">{{ t('cartPage.longitudeOptional') }}</span>
                    <input
                      v-model.number="deliveryLng"
                      type="number"
                      step="any"
                      class="ui-input"
                      inputmode="decimal"
                      placeholder="-7.5898"
                      :aria-invalid="fieldErrors.delivery_lng ? 'true' : undefined"
                      :aria-describedby="fieldErrors.delivery_lng ? 'cart-lng-error' : undefined"
                      @input="clearFieldError('delivery_lng')"
                    />
                    <p v-if="fieldErrors.delivery_lng" id="cart-lng-error" class="text-xs text-red-300">{{ fieldErrors.delivery_lng }}</p>
                  </label>
                </div>
              </div>

            </div><!-- /delivery form -->
          </div><!-- /fulfillment (authenticated) -->

          <!-- ── Guest sign-in wall (non-table, unauthenticated) ── -->
          <div v-else class="rounded-xl border border-amber-500/40 bg-amber-500/8 p-4 space-y-3">
            <div>
              <p class="text-sm font-semibold text-amber-300">{{ t('cartPage.orderAuthRequired') }}</p>
              <p class="text-[11px] text-slate-400 mt-0.5">{{ t('cartPage.orderAuthBody') }}</p>
            </div>
            <button class="ui-btn-primary w-full justify-center" @click="showAuthModal = true">
              <AppIcon name="user" class="h-3.5 w-3.5" />
              {{ t('cartPage.deliveryAuthButton') }}
            </button>
          </div>

          <!-- ── Note / Tip / Promo / Payment — hidden for unauthenticated guests
               on non-table orders; the sign-in wall above is the sole CTA. ── -->
          <template v-if="isTableContextOrder || customerStore.isAuthenticated || guestMode || whatsappGuestMode">

          <!-- ── Note ── -->
          <label class="block space-y-1">
            <span class="text-[11px] text-slate-400">{{ t('cartPage.optionalNoteForRestaurant') }}</span>
            <textarea
              v-model.trim="customerNote"
              rows="2"
              maxlength="300"
              class="ui-textarea"
              :placeholder="isTableContextOrder ? t('cartPage.tableNotePlaceholder') : t('cartPage.generalNotePlaceholder')"
            ></textarea>
          </label>

          <!-- ── Tip (compact row) ── -->
          <!-- Tip is explicit opt-in: default 0% (hardening 12 Dec 2026,
               flagged). No silent auto-tip. -->
          <div v-if="!isMenuOnlyMode" class="space-y-2">
            <div class="flex items-center gap-2">
              <span class="shrink-0 text-xs text-slate-400">{{ t('cartPage.tipLabelOptional') }}</span>
              <div class="flex flex-1 gap-1">
                <button
                  v-for="opt in TIP_OPTIONS"
                  :key="opt.value"
                  type="button"
                  class="ui-press min-h-[2.75rem] flex-1 rounded-lg border text-xs font-semibold transition-colors focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 focus:outline-none"
                  :class="tipPercent === opt.value
                    ? 'border-[var(--color-secondary)]/70 bg-[var(--color-secondary)]/15 text-[var(--color-secondary)]'
                    : 'border-slate-700 bg-slate-800/50 text-slate-400 hover:border-slate-600 hover:text-slate-200'"
                  :aria-pressed="tipPercent === opt.value"
                  @click="setTipPercent(opt.value)"
                >{{ opt.label }}</button>
              </div>
              <span
                v-if="tipAmount > 0"
                class="shrink-0 text-xs font-semibold tabular-nums text-[var(--color-secondary)]"
              >+{{ formatPrice(tipAmount) }}</span>
            </div>
            <!-- Custom tip input -->
            <div v-if="tipPercent === 'custom'" class="space-y-1.5">
              <div class="flex items-center gap-2">
                <span class="text-xs text-slate-400 shrink-0">{{ currencyStore.selected }}</span>
                <input
                  v-model="customTipInput"
                  type="number"
                  min="0"
                  step="0.01"
                  class="ui-input flex-1 text-sm"
                  :aria-label="t('cartPage.tipCustomPlaceholder')"
                  :placeholder="t('cartPage.tipCustomPlaceholder')"
                  @blur="clampCustomTip"
                />
              </div>
              <p v-if="tipHighWarning" class="text-[10px] text-amber-400/80 ps-0.5">
                ⚠ {{ t('cartPage.tipHighWarning') }}
              </p>
            </div>
          </div>

          <!-- ── Promo code (collapsible) ── -->
          <CartPromoCode
            v-if="!isMenuOnlyMode"
            :promo-applied="promoApplied"
            :promo-open="promoOpen"
            :promo-code="promoCode"
            :promo-checking="promoChecking"
            :busy="cartBusy"
            :promo-error="promoError"
            @toggle-open="promoOpen = !promoOpen"
            @promo-code-input="onPromoCodeInput"
            @apply="applyPromoCode"
            @remove="removePromoCode"
          />
          <div v-if="bestAutoPromo && !promoApplied && !promoOptOut" class="flex items-center justify-between gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/8 px-3 py-2" data-testid="auto-promo-banner">
            <p class="text-[11px] text-emerald-300">{{ t('cartPage.autoPromoApplied', { name: bestAutoPromo.promo?.name || promoLabel, amount: formatPrice(bestAutoPromo.discount) }) }}</p>
            <button type="button" class="shrink-0 text-[11px] font-semibold text-slate-300 underline underline-offset-2 hover:text-slate-100 disabled:opacity-50" :disabled="cartBusy" @click="promoOptOut = true">{{ t('cartPage.autoPromoRemove') }}</button>
          </div>
          <div v-else-if="bestAutoPromo && !promoApplied && promoOptOut" class="flex items-center justify-between gap-2 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2">
            <p class="text-[11px] text-slate-400">{{ bestAutoPromo.promo?.name }}</p>
            <button type="button" class="shrink-0 text-[11px] font-semibold text-emerald-300 underline underline-offset-2 hover:text-emerald-200 disabled:opacity-50" :disabled="cartBusy" @click="promoOptOut = false">{{ t('cartPage.autoPromoRestore') }}</button>
          </div>
          <p v-if="supersededAutoPromo" class="text-[11px] text-amber-300/90 ps-1" role="note">
            {{ t('cartPage.promoReplacesAuto', { name: supersededAutoPromo.name }) }}
          </p>

          <!-- ── Pay now (pickup/delivery) ── -->
          <div v-if="requiresPrepay && guestMode && orderGrandTotal > 0" class="rounded-xl border border-emerald-500/30 bg-emerald-500/8 p-3" data-testid="guest-cod-payment">
            <p class="text-xs font-semibold text-emerald-300">{{ t('cartPage.payCashOnHandoverTitle') }}</p>
            <p class="mt-0.5 text-[11px] text-slate-400">{{ t('cartPage.guestCodConfirmCallNote') }}</p>
            <p v-if="guestCodCap > 0" class="mt-0.5 text-[11px] text-slate-500">{{ t('cartPage.guestCodCapNote', { amount: formatPrice(guestCodCap) }) }}</p>
          </div>
          <div v-else-if="!isMenuOnlyMode && requiresPrepay && customerStore.isAuthenticated && orderGrandTotal > 0" class="space-y-2">
            <!-- Trusted customers: choose wallet or cash on handover -->
            <div v-if="codEligible && !scheduleBlocksCash" class="grid grid-cols-2 gap-2">
              <button
                type="button"
                class="min-h-[2.75rem] rounded-xl border px-3 text-[13px] font-semibold transition-colors focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 focus:outline-none"
                :class="paymentMethod === 'wallet' && !walletUnavailable ? 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]' : 'border-slate-700 text-slate-300 hover:border-slate-500'"
                :aria-pressed="paymentMethod === 'wallet' && !walletUnavailable"
                :disabled="walletUnavailable"
                @click="paymentMethod = 'wallet'"
              >{{ t(walletUnavailable ? 'cartPage.walletUnavailableShort' : 'cartPage.payMethodWallet') }}</button>
              <button
                type="button"
                class="min-h-[2.75rem] rounded-xl border px-3 text-[13px] font-semibold transition-colors focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 focus:outline-none"
                :class="paymentMethod === 'cash' ? 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]' : 'border-slate-700 text-slate-300 hover:border-slate-500'"
                :aria-pressed="paymentMethod === 'cash'"
                @click="paymentMethod = 'cash'"
              >{{ t('cartPage.payMethodCash') }}</button>
            </div>
            <!-- Scheduled orders can't be paid on handover — say why the cash option is gone. -->
            <p v-else-if="codEligible" class="text-[11px] text-slate-400">{{ t('cartPage.cashNotForScheduled') }}</p>

            <!-- Cash on handover panel -->
            <div v-if="codChosen" class="rounded-xl border border-emerald-500/30 bg-emerald-500/8 p-3" data-testid="cod-payment-panel">
              <p class="text-xs font-semibold text-emerald-300">{{ t('cartPage.payCashOnHandoverTitle') }}</p>
              <p class="mt-0.5 text-[11px] text-slate-400">{{ codConfirmationRequired ? t('cartPage.guestCodConfirmCallNote') : t('cartPage.payCashOnHandoverNote') }}</p>
              <p v-if="codConfirmationRequired && codMaxTotal > 0" class="mt-0.5 text-[11px] text-slate-500">{{ t('cartPage.guestCodCapNote', { amount: formatPrice(codMaxTotal) }) }}</p>
            </div>

            <!-- Wallet panel -->
            <div
              v-else
              class="rounded-xl border p-3"
              :class="!walletUnavailable && walletCoversTotal ? 'border-emerald-500/30 bg-emerald-500/8' : 'border-amber-500/40 bg-amber-500/8'"
            >
              <div class="flex items-center justify-between gap-3">
                <div>
                  <p class="text-xs font-semibold" :class="!walletUnavailable && walletCoversTotal ? 'text-emerald-300' : 'text-amber-300'">
                    {{ t(walletUnavailable ? 'cartPage.walletUnavailableShort' : 'cartPage.payFromWalletTitle') }}
                  </p>
                  <p class="text-[11px] text-slate-400">{{ walletUnavailable ? t(walletUnavailableLabelKey(tenant.businessType, 'cartPage.walletUnavailable')) : t('cartPage.payWithCreditsBalance', { balance: walletBalance }) }}</p>
                </div>
                <AppIcon :name="!walletUnavailable && walletCoversTotal ? 'check' : 'info'" class="h-4 w-4 shrink-0" :class="!walletUnavailable && walletCoversTotal ? 'text-emerald-400' : 'text-amber-400'" />
              </div>
              <p v-if="!walletUnavailable && !walletCoversTotal" class="mt-1.5 text-[11px] text-amber-200">
                {{ t('cartPage.walletShortNotice', { amount: formatPrice(orderGrandTotal - walletBalance) }) }}
              </p>
              <RouterLink
                v-if="prepayShortfall && !walletUnavailable"
                :to="{ name: 'customer-account', query: { tab: 'wallet' } }"
                class="mt-2 inline-flex items-center gap-1 text-[11px] font-semibold text-amber-300 underline decoration-amber-300/40 underline-offset-2 hover:text-amber-200 transition-colors"
              >
                {{ t('cartPage.topUpWallet') }}
                <AppIcon name="arrowRight" class="h-3 w-3 rtl:scale-x-[-1]" aria-hidden="true" />
              </RouterLink>
            </div>
          </div>

          <!-- ── Wallet credits (opt-in for dine-in tabs) ── -->
          <div
            v-else-if="canPayWithCredits"
            class="rounded-xl border p-3 transition-colors"
            :class="useWallet
              ? 'border-[var(--color-secondary)]/50 bg-[var(--color-secondary)]/8'
              : 'border-slate-700/60 bg-slate-900/30'"
          >
            <div class="flex cursor-pointer items-center justify-between gap-3">
              <div>
                <p class="text-xs font-semibold" :class="useWallet ? 'text-[var(--color-secondary)]' : 'text-slate-300'">
                  {{ t('cartPage.payWithCredits') }}
                </p>
                <p class="text-[11px] text-slate-400">{{ t('cartPage.payWithCreditsBalance', { balance: walletBalance }) }}</p>
              </div>
              <button
                type="button"
                role="switch"
                :aria-checked="useWallet"
                :aria-label="t('cartPage.payWithCredits')"
                class="ui-tap-expand relative h-6 w-11 shrink-0 rounded-full border transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
                :class="useWallet ? 'border-[var(--color-secondary)]/60 bg-[var(--color-secondary)]/30' : 'border-slate-600 bg-slate-800'"
                @click="useWallet = !useWallet"
              >
                <span
                  class="absolute top-[1px] h-5 w-5 rounded-full transition-transform"
                  :class="useWallet ? 'translate-x-5 rtl:-translate-x-5 bg-[var(--color-secondary)]' : 'translate-x-[1px] rtl:-translate-x-[1px] bg-slate-500'"
                />
              </button>
            </div>
            <p v-if="useWallet" class="mt-1 text-[11px] text-emerald-300">
              {{ t('cartPage.creditsApplied', { amount: formatPrice(walletDeduction) }) }}
            </p>
          </div>

          </template><!-- /auth-gated note+tip+promo+payment -->

          <!-- ── Sign-in nudge (table orders) ── -->
          <div
            v-if="isTableContextOrder && !customerStore.isAuthenticated && !tableNudgeDismissed"
            class="rounded-xl border border-slate-700/60 bg-slate-900/60 p-3 space-y-2"
          >
            <div class="flex items-start justify-between gap-2">
              <p class="text-xs font-semibold text-slate-200">{{ t('cartPage.tableNudgeTitle') }}</p>
              <button class="shrink-0 text-slate-500 hover:text-slate-300 transition" :aria-label="t('common.close')" @click="tableNudgeDismissed = true">
                <AppIcon name="close" class="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
            <ul class="space-y-1">
              <li class="flex items-center gap-1.5 text-[11px] text-slate-400">
                <AppIcon name="check" class="h-3 w-3 shrink-0 text-emerald-400" />{{ t('cartPage.tableNudgeBenefit1') }}
              </li>
              <li class="flex items-center gap-1.5 text-[11px] text-slate-400">
                <AppIcon name="check" class="h-3 w-3 shrink-0 text-emerald-400" />{{ t('cartPage.tableNudgeBenefit2') }}
              </li>
              <li class="flex items-center gap-1.5 text-[11px] text-slate-400">
                <AppIcon name="check" class="h-3 w-3 shrink-0 text-emerald-400" />{{ t('cartPage.tableNudgeBenefit3') }}
              </li>
            </ul>
            <button class="ui-btn-outline w-full justify-center text-xs py-1.5" @click="showAuthModal = true">
              <AppIcon name="user" class="h-3.5 w-3.5" />
              {{ t('cartPage.tableNudgeButton') }}
            </button>
          </div>

          <!-- ── Auth status (non-table, authenticated) ── -->
          <!-- Guest case is handled by the sign-in wall inside the fulfillment block. -->
          <template v-if="!isTableContextOrder && customerStore.isAuthenticated && !isMenuOnlyMode">
            <div v-if="isDelivery && !customerStore.isVerified" class="rounded-xl border border-amber-500/40 bg-amber-500/8 px-3 py-2 space-y-1">
              <p class="text-xs font-semibold text-amber-300">{{ t('cartPage.deliveryNotVerified') }}</p>
              <button class="text-[11px] text-slate-400 hover:text-slate-200 underline" @click="showAuthModal = true">{{ t('cartPage.deliveryAuthButton') }}</button>
            </div>
            <div v-else class="flex items-center gap-1.5 rounded-xl border border-emerald-500/30 bg-emerald-500/8 px-3 py-2 text-xs text-emerald-300">
              <AppIcon name="check" class="h-3.5 w-3.5 shrink-0" />
              {{ t('cartPage.signedInAs', { name: customerStore.displayName }) }}
            </div>
          </template>

          <!-- ── Loyalty redemption ── -->
          <label
            v-if="loyaltyAvailable"
            class="flex cursor-pointer items-center gap-2.5 rounded-xl border border-amber-500/30 bg-amber-500/5 px-3 py-2.5"
          >
            <input v-model="useLoyalty" type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-amber-500 focus:ring-amber-500/40" />
            <span class="flex-1 text-xs text-amber-200">{{ t('cartPage.loyaltyRedeem', { points: loyaltyPoints }) }}</span>
            <span v-if="useLoyalty && loyaltyDiscount > 0" class="text-xs font-semibold tabular-nums text-amber-300">-{{ formatPrice(loyaltyDiscount) }}</span>
          </label>
          <!-- ── Loyalty earn projection ── -->
          <p
            v-if="loyaltyConfig?.enabled && loyaltyEarnProjection > 0"
            class="text-[11px] text-violet-400/80 ps-1"
          >{{ t('cartPage.loyaltyEarnProjection', { points: loyaltyEarnProjection }) }}</p>

          <!-- ── Order summary breakdown (RISK FE-2) ── -->
          <CartOrderSummary
            :fulfillment-type="fulfillmentType"
            :subtotal="cart.total"
            :delivery-fee-amount="deliveryFeeAmount"
            :delivery-fee-is-distance="deliveryFeeIsDistance"
            :delivery-distance-km="deliveryDistanceKm"
            :delivery-fee-pending="deliveryFeePending"
            :delivery-out-of-range="deliveryOutOfRange"
            :promo-discount="promoDiscount"
            :promo-label="promoLabel"
            :loyalty-discount="loyaltyDiscount"
            :tip-amount="tipAmount"
            :wallet-applied="walletApplied"
            :wallet-deduction="walletDeduction"
            :grand-total="orderGrandTotal"
            :checkout-eta="checkoutEta"
            :is-open="isRestaurantOpen"
            :is-scheduled="isScheduledOrder"
            :format-price="formatPrice"
          />

          <!-- Payment-timing note: pickup/delivery pay now, dine-in pays at the table -->
          <p
            v-if="!isBrowseOnlyPlan"
            class="flex items-start gap-2 rounded-xl border border-slate-700/50 bg-slate-900/40 px-3 py-2.5 text-[11px] text-slate-400 leading-relaxed"
          >
            <AppIcon name="info" class="h-3.5 w-3.5 mt-0.5 shrink-0 text-slate-500" />
            <span v-if="isMenuOnlyMode">{{ t(whatsappConfirmNoteKey(tenant.businessType)) }}</span>
            <span v-else-if="isTableContextOrder">{{ t('cartPage.payAtEndNote') }}</span>
            <span v-else>{{ t('cartPage.payNowNote') }}</span>
          </p>

          <!-- Phase 3 (D3): storefront branch picker — pickup/delivery only;
               dine-in (table) orders resolve their branch from the table. -->
          <BranchPicker v-if="!isTableContextOrder && !isMenuOnlyMode" />

          <!-- ── CTA buttons ── -->
          <div class="space-y-2.5">
            <!-- Primary place-order CTA (RISK FE-2). The button is a dumb presentational
                 child; placeInAppOrder + the disabled condition + the label expression
                 all stay here in the parent, passed in verbatim. -->
            <CartPlaceOrderButton
              v-if="!isBrowseOnlyPlan && !isMenuOnlyMode && !hasQuoteLines"
              :busy="placingOrder"
              :disabled="cartBusy || prepayShortfall || deliveryBlocked || deliveryMinGap > 0 || closedBlocksOrder || closedNeedsSchedule || unavailableSlugs.length > 0"
              :label="placingOrder ? t('cartPage_order.placing') : (unavailableSlugs.length > 0 ? t('mktMenu.cartHasUnavailableShort') : (closedBlocksOrder ? t(currentlyClosedLabelKey(tenant.businessType, 'cartPage.restaurantCurrentlyClosed')) : (closedNeedsSchedule ? t('cartPage.closedScheduleToOrder') : (deliveryBlocked ? t('cartPage.deliveryOutOfRangeShort') : (prepayShortfall ? t(walletUnavailable ? 'cartPage.walletUnavailableShort' : 'cartPage.walletTopUpRequiredShort') : (deliveryMinGap > 0 ? t('cartPage.deliveryMinAddMore', { amount: formatPrice(deliveryMinGap) }) : t('cartPage_order.placeOrder')))))))"
              @place="placeInAppOrder"
            />
            <!-- WhatsApp handoff CTA (RISK FE-2) — dumb button; openWhatsApp + state stay here. -->
            <CartWhatsAppButton
              v-if="cart.canWhatsapp && (isBrowseOnlyPlan || isMenuOnlyMode)"
              variant="primary"
              :busy="sendingWhatsapp"
              :disabled="cartBusy || closedBlocksOrder || unavailableSlugs.length > 0 || showNoOrderChannel"
              :label="sendingWhatsapp ? t('cartPage.preparingWhatsApp') : (unavailableSlugs.length > 0 ? t('mktMenu.cartHasUnavailableShort') : (closedBlocksOrder ? t(currentlyClosedLabelKey(tenant.businessType, 'cartPage.restaurantCurrentlyClosed')) : t('cartPage.sendViaWhatsApp')))"
              @whatsapp="openWhatsApp"
            />
            <CartWhatsAppButton
              v-else-if="cart.canWhatsapp"
              variant="link"
              :busy="sendingWhatsapp"
              :disabled="cartBusy || closedBlocksOrder || unavailableSlugs.length > 0 || showNoOrderChannel"
              :label="sendingWhatsapp ? t('cartPage.preparingWhatsApp') : (unavailableSlugs.length > 0 ? t('mktMenu.cartHasUnavailableShort') : (closedBlocksOrder ? t(currentlyClosedLabelKey(tenant.businessType, 'cartPage.restaurantCurrentlyClosed')) : t('cartPage.sendViaWhatsApp')))"
              @whatsapp="openWhatsApp"
            />
            <!-- Proceed-to-checkout (PSP) CTA (RISK FE-2) — dumb button; startCheckout + state stay here. -->
            <CartCheckoutButton
              v-if="cart.canCheckout && !hasQuoteLines"
              :busy="processingCheckout"
              :disabled="cartBusy"
              :label="processingCheckout ? t('cartPage.preparingCheckout') : t('cartPage.proceedCheckout')"
              @checkout="startCheckout"
            />
            <button
              v-if="isBrowseOnlyPlan"
              class="ui-btn-outline w-full justify-center opacity-50 cursor-not-allowed"
              disabled
              aria-disabled="true"
            >{{ t('cartPage.orderingDisabledPlan') }}</button>
            <p v-if="isBrowseOnlyPlan" class="text-[11px] text-slate-500 text-center">{{ t('cartPage.orderingDisabledCurrentPlan') }}</p>

            <!-- Platform join (QR flow, 16 Dec): only AFTER the WhatsApp
                 handoff succeeded - value first, account second, never a
                 wall before the menu/order. Dismissal is remembered. -->
            <div
              v-if="showJoinPrompt && !customerStore.isAuthenticated"
              class="space-y-2 rounded-xl border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/8 p-3"
              data-testid="join-prompt"
              role="status"
            >
              <p class="text-sm font-semibold text-slate-100">{{ t('cartPage.joinTitle') }}</p>
              <p class="text-[13px] leading-relaxed text-slate-300">{{ t('cartPage.joinBody') }}</p>
              <div class="flex flex-wrap gap-2">
                <button type="button" class="ui-btn-primary ui-touch-target justify-center px-4 text-sm" @click="openJoinAuth">
                  {{ t('cartPage.joinCta') }}
                </button>
                <button type="button" class="ui-btn-outline ui-touch-target justify-center px-4 text-sm" @click="dismissJoinPrompt">
                  {{ t('cartPage.joinDismiss') }}
                </button>
              </div>
            </div>

            <!-- Closed-now: dine-in can't order (no scheduling) -->
            <div
              v-if="!isBrowseOnlyPlan && closedBlocksOrder"
              class="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/8 px-3 py-2.5"
              role="status"
            >
              <AppIcon name="info" aria-hidden="true" class="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
              <p class="flex-1 text-[12px] leading-relaxed text-amber-200">{{ t(isTableContextOrder ? 'cartPage.closedDineInNotice' : 'cartPage.closedNotice') }}</p>
            </div>

            <!-- Closed-now: pickup/delivery can still order ahead — steer to schedule -->
            <div
              v-else-if="!isBrowseOnlyPlan && closedNeedsSchedule"
              class="space-y-2 rounded-xl border border-amber-500/30 bg-amber-500/8 px-3 py-2.5"
              role="status"
            >
              <p class="flex items-start gap-2 text-[12px] leading-relaxed text-amber-200">
                <AppIcon name="info" aria-hidden="true" class="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span class="flex-1">{{ t('cartPage.closedScheduleNotice') }}</span>
              </p>
              <button
                type="button"
                class="ui-btn-outline w-full justify-center py-2 text-xs font-semibold"
                @click="scheduleEnabled = true"
              >{{ t('cartPage.scheduleLater') }}</button>
            </div>
          </div>

          <!-- Errors (RISK FE-2) -->
          <CartCheckoutErrors
            :place-order-error="placeOrderError"
            :checkout-error="checkoutError"
            :handoff-error="handoffError"
          />

        </section>
      </aside>
    </fieldset>

    <!-- ── Modals ─────────────────────────────────────────────────────────── -->
    <CustomerAuthModal
      v-if="showAuthModal"
      :initial-phone="customerPhoneModel || ''"
      @close="showAuthModal = false"
      @authenticated="onCustomerAuthenticated"
    />

    <!-- Edit a cart line in place: re-open the quick-add sheet pre-filled -->
    <Teleport to="body">
      <QuickAddSheet
        v-if="editingLine"
        :dish="editingLine.dish"
        :currency="editingLine.currency"
        mode="edit"
        :edit-key="editingLine.key"
        :initial-option-ids="editingLine.optionIds"
        :initial-qty="editingLine.qty"
        :initial-qty-decimal="editingLine.qtyDecimal"
        :initial-note="editingLine.note"
        @save="onEditLineSave"
        @close="editingLine = null"
      />
    </Teleport>

    <Teleport to="body">
      <div
        v-if="showMapModal"
        class="fixed inset-0 z-50 flex items-end justify-center bg-slate-950/85 p-3 sm:items-center sm:p-5"
        @click.self="closeMapModal"
      >
        <div ref="mapDialogRef" role="dialog" aria-modal="true" aria-labelledby="cart-map-dialog-title" class="w-full max-w-2xl rounded-2xl border border-slate-700/70 bg-slate-950 shadow-2xl shadow-black/50">
          <header class="flex items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
            <div>
              <p class="ui-kicker">{{ t('cartPage.mapPicker') }}</p>
              <h2 id="cart-map-dialog-title" class="text-base font-semibold text-slate-100">{{ t('cartPage.tapMapToChoosePin') }}</h2>
            </div>
            <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="closeMapModal">
              <AppIcon name="close" class="h-3.5 w-3.5" aria-hidden="true" />
              {{ t('common.close') }}
            </button>
          </header>
          <div class="space-y-3 p-3">
            <p class="text-xs text-slate-400">
              {{ t('cartPage.selected') }}:
              {{
                hasTemporaryMapSelection
                  ? `${formatCoordinate(temporaryMapLat)}, ${formatCoordinate(temporaryMapLng)}`
                  : t('cartPage.noPinSelectedYet')
              }}
            </p>
            <div
              ref="mapContainerRef"
              class="h-[52dvh] min-h-[280px] w-full overflow-hidden rounded-xl border border-slate-700/80"
            ></div>
            <div class="flex flex-wrap items-center justify-end gap-2">
              <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="closeMapModal">
                <AppIcon name="close" class="h-3.5 w-3.5" aria-hidden="true" />
                {{ t('cartPage.cancel') }}
              </button>
              <button
                class="ui-btn-primary px-4 py-2 text-sm"
                :disabled="!hasTemporaryMapSelection"
                @click="applyMapSelection"
              >
                <AppIcon name="check" class="h-3.5 w-3.5" aria-hidden="true" />
                {{ t('cartPage.useSelectedPin') }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from 'vue';
import { useRouter } from 'vue-router';
import AppIcon from '../components/AppIcon.vue';
import BranchPicker from '../components/BranchPicker.vue';
import CartPromoCode from '../components/CartPromoCode.vue';
import CartHeader from '../components/CartHeader.vue';
import CartLineItem from '../components/CartLineItem.vue';
import CartClosedBanner from '../components/CartClosedBanner.vue';
import CartBrowseOnlyBanner from '../components/CartBrowseOnlyBanner.vue';
import CartEmptyState from '../components/CartEmptyState.vue';
import CartOrderSummary from '../components/CartOrderSummary.vue';
import CartTotalHeader from '../components/CartTotalHeader.vue';
import CartCheckoutErrors from '../components/CartCheckoutErrors.vue';
import CartPlaceOrderButton from '../components/CartPlaceOrderButton.vue';
import CartCheckoutButton from '../components/CartCheckoutButton.vue';
import CartWhatsAppButton from '../components/CartWhatsAppButton.vue';
import CustomerAuthModal from '../components/CustomerAuthModal.vue';
import QuickAddSheet from '../components/QuickAddSheet.vue';
import { useI18n } from '../composables/useI18n';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useFocusTrap } from '../composables/useFocusTrap';
import { useSavedAddresses } from '../composables/useSavedAddresses';
import { useCartStore } from '../stores/cart';
import { useCustomerStore } from '../stores/customer';
import { useMenuStore } from '../stores/menu';
import { useOrderStore } from '../stores/order';
import { useBranchStore } from '../stores/branch';
import { useTenantStore } from '../stores/tenant';
import { useToastStore } from '../stores/toast';
import { useCurrencyStore } from '../stores/currency';
import api from '../lib/api';
import { ROAD_FACTOR, AVG_SPEED_KMH, haversineKm, validCoord, parseCoordinateValue, parseCoordinatesFromMapUrl, deliveryFeeUnconfigured } from '../lib/deliveryPricing';
import { trackEvent } from '../lib/analytics';
import { safeExternalUrl } from '../lib/escape';
import { addTileLayer } from '../lib/mapTiles';
import { isRestaurantOpenNow, classifyClosedOrderState } from '../lib/businessHours';
import { pickBestAutoPromo, promoDiscountAmount, promoMeetsMinimum } from '../lib/promoPreview';
import { projectLoyaltyEarn } from '../lib/loyaltyEarn';
import { storeTrackingToken, trackingQuery } from '../lib/trackingToken';
import { isQuoteLine } from '../lib/shopCatalog';
import { toWaPhone } from '../lib/phone';
import { catalogUnavailableLabelKey, currentlyClosedLabelKey, checkoutErrorLabelKey, contactMissingLabelKey, deliveryOutOfRangeLabelKey, guestCodBodyKey, orderingPausedLabelKey, unpublishedCatalogLabelKey, walletUnavailableLabelKey, whatsappConfirmNoteKey, whatsappContactKey } from '../lib/deliveryVocab';
import { useVocabulary } from '../composables/useVocabulary';

const router = useRouter();
const cart = useCartStore();
const customerStore = useCustomerStore();
const menu = useMenuStore();
const order = useOrderStore();
const branchStore = useBranchStore();
const tenant = useTenantStore();
const { catalog: catalogNoun } = useVocabulary();
const toast = useToastStore();
const { confirm } = useConfirmModal();
const { formatPrice, itemCountLabel, formatDateTime, currentLocale, t } = useI18n();
const currencyStore = useCurrencyStore();

const showAuthModal = ref(false);
// QR platform-join prompt: shown once after a successful WhatsApp handoff
// to a guest; dismissal (or joining) is remembered on this device.
const JOIN_DISMISSED_KEY = "rostoy.joinPrompt.dismissed";
const showJoinPrompt = ref(false);
// True only when the auth modal was opened from the join prompt, so the
// join_complete event measures prompt conversion, not any sign-in.
const joinAuthPending = ref(false);
const dismissJoinPrompt = () => {
  showJoinPrompt.value = false;
  trackEvent('join_prompt_dismiss', { source: 'cart_join_prompt' }, { once: false });
  try { localStorage.setItem(JOIN_DISMISSED_KEY, "1"); } catch { /* private mode */ }
};
const openJoinAuth = () => {
  joinAuthPending.value = true;
  trackEvent('join_prompt_click', { source: 'cart_join_prompt' }, { once: false });
  showAuthModal.value = true;
};
const maybeShowJoinPrompt = () => {
  if (customerStore.isAuthenticated) return;
  try { if (localStorage.getItem(JOIN_DISMISSED_KEY) === "1") return; } catch { /* show */ }
  showJoinPrompt.value = true;
  trackEvent('join_prompt_view', { source: 'cart_join_prompt' });
};
const tableNudgeDismissed = ref(false);
const useWallet = ref(false);

// ── Tip ──────────────────────────────────────────────────────────────────────
// Explicit opt-in (hardening 12 Dec 2026, flagged): default 0%, the
// customer picks a tip themselves. No silent auto-tip.
const TIP_OPTIONS = [
  { value: 5,        label: '5%' },
  { value: 10,       label: '10%' },
  { value: 15,       label: '15%' },
  { value: 20,       label: '20%' },
  { value: 'custom', label: '…' },
  { value: 0,        label: '0%' },
];
const tipPercent    = ref(0);
const customTipInput = ref('');

const tipAmount = computed(() => {
  if (tipPercent.value === 'custom') {
    const v = parseFloat(customTipInput.value);
    if (!Number.isFinite(v) || v <= 0) return 0;
    // If user has a display currency selected, convert their input → MAD
    const sel = currencyStore.selected;
    if (sel && sel !== 'MAD') {
      const rate = currencyStore.rates[sel];
      const madPerUnit = Number(rate?.mad_per_unit ?? 1);
      if (madPerUnit > 0) return Math.round(v * madPerUnit * 100) / 100;
    }
    return Math.round(v * 100) / 100;
  }
  const pct = Number(tipPercent.value) || 0;
  if (pct === 0) return 0;
  const base = Number(cart.total) || 0;
  return Math.round(base * pct) / 100;
});

const setTipPercent = (val) => {
  if (cartBusy.value) return;
  tipPercent.value = val;
  if (val !== 'custom') customTipInput.value = '';
};

const clampCustomTip = () => {
  const v = parseFloat(customTipInput.value);
  if (!Number.isFinite(v) || v < 0) customTipInput.value = '';
};

// Warn if custom tip exceeds the order total (generous but probably a typo)
const tipHighWarning = computed(() => {
  if (tipPercent.value !== 'custom') return false;
  const tip = tipAmount.value;
  const base = Number(cart.total) || 0;
  return tip > 0 && base > 0 && tip > base;
});

// Promo code
const promoCode = ref('');
const promoChecking = ref(false);
const promoApplied = ref(null);   // { name, promo_type, discount_value, min_order_amount }
const promoError = ref('');
const promoOpen = ref(false);
// CartPromoCode emits the raw typed value (it doesn't own promoCode); this
// mirrors the exact transform the original inline <input> handler used to do.
const onPromoCodeInput = (value) => {
  promoCode.value = value.toUpperCase();
  promoError.value = '';
};
// Code-less promotions checkout applies on its own (GET /promo-code-check/?auto=1 — live,
// uncapped, in the server's order). Previewed below so the total isn't higher than the charge.
const autoPromos = ref([]);
const promoOptOut = ref(false); // explicit opt-out of the automatic offer
const fetchAutoPromos = async () => {
  // Menu-only: promotions are a POS surface (403 by design) — never call.
  if (tenant.isMenuOnlyMode) { autoPromos.value = []; return; }
  try {
    const res = await api.get('/promo-code-check/?auto=1');
    autoPromos.value = Array.isArray(res?.data?.auto_promos) ? res.data.auto_promos : [];
  } catch {
    autoPromos.value = []; // no preview — the server still applies them at checkout
  }
};

// Saved addresses — shared CRUD in composables/useSavedAddresses (loadSavedAddresses aliased to
// the existing fetchSavedAddresses call site). Page-specific apply/clear stays below.
const {
  savedAddresses,
  saveAddressAfterOrder,
  saveAddressLabel,
  loadSavedAddresses: fetchSavedAddresses,
  removeSavedAddress,
  persistSavedAddress,
} = useSavedAddresses();

const appliedSavedAddressId = ref(null);

const applySavedAddress = (addr) => {
  if (cartBusy.value) return;
  deliveryAddress.value = addr.address;
  deliveryQuarter.value = addr.quarter || '';
  deliveryLandmark.value = addr.landmark || '';
  deliveryFloor.value = addr.floor || '';
  deliveryInstructions.value = addr.instructions || '';
  deliveryLocationUrl.value = addr.location_url || '';
  deliveryLat.value = addr.lat ?? null;
  deliveryLng.value = addr.lng ?? null;
  appliedSavedAddressId.value = addr.id;
  clearFieldError('delivery_address');
  clearFieldError('delivery_location_url');
};

const deleteSavedAddress = async (id) => {
  if (cartBusy.value) return;
  const ok = await confirm({
    title: t('cartPage.deleteAddressConfirm'),
    danger: true,
  });
  if (!ok || cartBusy.value) return;
  try {
    await removeSavedAddress(id);
    if (appliedSavedAddressId.value === id) {
      appliedSavedAddressId.value = null;
      deliveryAddress.value = '';
      deliveryLocationUrl.value = '';
      deliveryLat.value = null;
      deliveryLng.value = null;
    }
  } catch {
    toast.show(t('cartPage.addressDeleteFailed'), 'error');
  }
};

const sendingWhatsapp = ref(false);
const processingCheckout = ref(false);
const placingOrder = ref(false);
// Heavy36 A: one busy truth across place-order / WhatsApp handoff /
// PSP checkout -- the three CTAs cross-disable and cart mutations
// (clear/steppers/remove/edit/promo) lock while any is in flight,
// because buildPayload() runs after the awaits and edits would
// silently change the order being placed/quoted.
const cartBusy = computed(() => placingOrder.value || sendingWhatsapp.value || processingCheckout.value);
const decrementLine = (key) => { if (!cartBusy.value) cart.decrement(key); };
const incrementLine = (key) => { if (!cartBusy.value) cart.increment(key); };
const removeLine = (key) => { if (!cartBusy.value) cart.remove(key); };
const handoffError = ref('');
const checkoutError = ref('');
const placeOrderError = ref('');
const customerNote = ref('');
const unavailableSlugs = ref([]);
const unavailableNames = computed(() =>
  unavailableSlugs.value.map((slug) => cart.items.find((i) => i.slug === slug)?.name || slug)
);

// ── Edit a cart line in place ────────────────────────────────────────────────
// Build a slug→dish lookup from whatever the menu store has loaded so we can
// re-open the QuickAddSheet seeded with the full dish (option groups + options).
const dishBySlug = computed(() => {
  const map = {};
  for (const list of Object.values(menu.dishes || {})) {
    if (!Array.isArray(list)) continue;
    for (const d of list) {
      if (d?.slug && !map[d.slug]) map[d.slug] = d;
    }
  }
  return map;
});

// A line is editable when we can find its dish definition AND that dish has any
// customizable options. Note-only lines are still editable so the diner can
// change their special instructions.
const isLineEditable = (item) => {
  const dish = dishBySlug.value[item?.slug];
  if (!dish) return false;
  const hasOptions = (dish.options?.length || 0) > 0 || (dish.option_groups?.length || 0) > 0;
  // Heavy26 C: weight lines are editable (kg picker) even with no options.
  return hasOptions || (item?.option_ids?.length || 0) > 0 || item?.qty_decimal != null;
};

const editingLine = ref(null); // { key, dish, currency, optionIds, qty, note }

const openEditLine = async (item) => {
  if (cartBusy.value) return;
  let dish = dishBySlug.value[item?.slug];
  // If the menu isn't loaded yet (cold cart load), fetch categories then retry.
  if (!dish) {
    try { await menu.fetchCategories?.(); } catch { /* best-effort */ }
    dish = dishBySlug.value[item?.slug];
  }
  if (cartBusy.value) return;
  if (!dish) { toast.show(t('cartPage.editUnavailable'), 'error'); return; }
  editingLine.value = {
    key: item.key,
    dish,
    currency: item.currency || dish.currency || '',
    optionIds: Array.isArray(item.option_ids) ? [...item.option_ids] : [],
    qty: Number(item.qty) > 0 ? Number(item.qty) : 1,
    qtyDecimal: item.qty_decimal != null ? Number(item.qty_decimal) : null,
    note: typeof item.note === 'string' ? item.note : '',
  };
};

const onEditLineSave = ({ oldKey, line }) => {
  if (cartBusy.value) return;
  cart.replaceLine(oldKey, line);
  editingLine.value = null;
};

const fulfillmentType = ref('');
// ── Express checkout (remember last fulfillment + address + payment) ──────────
// Opt-in, default OFF, persisted per-host in the cart store. When ON, the last
// successful order's fulfillment/address/payment are pre-applied on mount so a
// repeat order is near-1-tap (still fully overridable below). When OFF, mount
// behaves exactly as before — see onMounted / applyExpressCheckout.
const expressCheckout = ref(cart.isExpressCheckoutEnabled());
// Set true once we've pre-applied remembered context, to surface the
// "Pre-filled from your last order" hint.
const expressApplied = ref(false);
const toggleExpressCheckout = () => {
  if (cartBusy.value) return;
  expressCheckout.value = !expressCheckout.value;
  cart.setExpressCheckoutEnabled(expressCheckout.value);
  if (!expressCheckout.value) expressApplied.value = false;
};
// Advance/scheduled order — pickup & delivery may be placed now for a future time.
const scheduleEnabled = ref(false);
const scheduledFor = ref(''); // <input type="datetime-local"> value: "YYYY-MM-DDTHH:mm" (local)
const deliveryAddress = ref('');
const deliveryQuarter = ref('');
const deliveryLandmark = ref('');
const deliveryFloor = ref('');
const deliveryInstructions = ref('');
const deliveryLocationUrl = ref('');
const deliveryLat = ref(null);
const deliveryLng = ref(null);
const locating = ref(false);
const locationError = ref('');
const locationAdvancedOpen = ref(false);
const showMoreLocationOptions = ref(false);
const waitingForPaste = ref(false);
const deliveryUrlInputRef = ref(null);
let waitingForPasteTimer = null;
const fieldErrors = ref({});
const showMapModal = ref(false);
const mapContainerRef = ref(null);
const mapDialogRef = ref(null);
// APG dialog pattern: remember the control that opened the map dialog so focus
// can be restored to it when the dialog closes.
const mapTriggerEl = ref(null);


// Heavy29-A: shared stack-aware trap; Escape closes only the map
// layer. CustomerAuthModal above it carries its own trap/Escape, so
// the old window Escape handler (which closed auth AND map in one
// press) is gone.
useFocusTrap(mapDialogRef, showMapModal, { onEscape: () => closeMapModal() });
const leafletMap = ref(null);
const leafletMarker = ref(null);
const leafletModuleRef = ref(null);
const leafletAssetsReady = ref(false);
const temporaryMapLat = ref(null);
const temporaryMapLng = ref(null);
const meta = computed(() => tenant.resolvedMeta || null);

// Delivery settings from restaurant profile. Delivery pricing never
// configured (legacy tenant) hides the option: direct checkout now refuses
// it with delivery_fee_unconfigured instead of charging fee 0. Menu-only
// mode is exempt — its WhatsApp handoff quotes fee-pending by design.
const deliveryEnabled = computed(
  () => meta.value?.profile?.delivery_enabled !== false
    && (tenant.isMenuOnlyMode === true || !deliveryFeeUnconfigured(meta.value?.profile)),
);

// ── Distance-based delivery pricing ─────────────────────────────────────────
// Mirrors backend tenancy/delivery_pricing.compute_delivery_fee so the customer
// sees the same fee before placing. The backend recomputes authoritatively.
// ROAD_FACTOR / haversineKm / validCoord / AVG_SPEED_KMH are shared with the
// marketplace flow — see lib/deliveryPricing.js.

const deliveryPricing = computed(() => {
  const p = meta.value?.profile || {};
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

// Straight-line km from the restaurant to the chosen delivery address (1dp), or null.
const deliveryDistanceKm = computed(() => {
  const p = deliveryPricing.value;
  // Only compute distance when BOTH the restaurant and the chosen address are real
  // points. A bogus/unset restaurant coordinate must NOT read as "outside delivery
  // area" — fall back to flat pricing instead.
  if (!validCoord(p.lat, p.lng) || !validCoord(deliveryLat.value, deliveryLng.value)) return null;
  const d = haversineKm(p.lat, p.lng, deliveryLat.value, deliveryLng.value);
  // Approximate the road distance the driver drives (× road factor), matching
  // backend tenancy/routing.road_distance_km so the previewed fee lines up.
  return d == null ? null : Math.round(d * ROAD_FACTOR * 10) / 10;
});

// ── Pre-order ETA at checkout ('Ready in ~X–Y min' / 'Delivery ~X–Y min') ─────
// Mirrors Uber Eats / Deliveroo: show a time estimate BEFORE the customer pays.
// prep_eta_min/max come from the restaurant profile (rolling avg of recent
// orders → configured default → platform default). For delivery we add the
// travel leg using the SAME road-distance + average-speed the backend
// tenancy/routing._eta_minutes uses, so the quoted range lines up with reality.
const prepEtaRange = computed(() => {
  const lo = meta.value?.profile?.prep_eta_min;
  const hi = meta.value?.profile?.prep_eta_max;
  if (lo == null || hi == null) return null;
  return { min: Number(lo), max: Number(hi) };
});
// Travel minutes for the chosen delivery address (floored at 1), or 0 when unknown.
const deliveryTravelMin = computed(() => {
  const km = deliveryDistanceKm.value;
  if (km == null || km <= 0) return 0;
  return Math.max(1, Math.round((km / AVG_SPEED_KMH) * 60));
});
// The combined range shown at checkout. For delivery, prep + travel.
const checkoutEta = computed(() => {
  const base = prepEtaRange.value;
  if (!base) return null;
  if (fulfillmentType.value === 'delivery') {
    const travel = deliveryTravelMin.value;
    return { type: 'delivery', min: base.min + travel, max: base.max + travel };
  }
  return { type: 'pickup', min: base.min, max: base.max };
});

// True when the chosen address is beyond the restaurant's max delivery radius.
const deliveryOutOfRange = computed(() => {
  const p = deliveryPricing.value;
  const d = deliveryDistanceKm.value;
  return d != null && p.radiusKm != null && p.radiusKm > 0 && d > p.radiusKm;
});

// Whether distance pricing is actually in effect (per-km set AND distance known).
const deliveryFeeIsDistance = computed(
  () => deliveryPricing.value.perKm > 0 && deliveryDistanceKm.value != null,
);

// True when delivery is free because the subtotal cleared the free-over threshold.
const deliveryIsFree = computed(() => {
  const p = deliveryPricing.value;
  const subtotal = Number(cart.total) || 0;
  return p.freeOver > 0 && subtotal >= p.freeOver && !deliveryOutOfRange.value;
});

// Delivery fee preview (0 = free / out of range). Distance pricing when configured,
// else the flat fee.
// Heavy35 C Magic R1: quote-request lines are priced by the owner
// in the WhatsApp chat -- direct checkout/place-order must not take
// them, and a quote-only cart has no delivery fee/minimum to quote
// (backend handoff mirrors this: priced_lines only).
const hasQuoteLines = computed(() => cart.items.some((i) => isQuoteLine(i)));
const hasPricedLines = computed(() => cart.items.some((i) => !isQuoteLine(i)));

const deliveryFeeAmount = computed(() => {
  const p = deliveryPricing.value;
  const subtotal = Number(cart.total) || 0;
  if (!hasPricedLines.value) return 0;
  if (deliveryOutOfRange.value) return 0;
  if (p.freeOver > 0 && subtotal >= p.freeOver) return 0;
  if (deliveryFeeIsDistance.value) {
    const fee = p.base + p.perKm * deliveryDistanceKm.value;
    return Math.max(0, Math.round(fee * 100) / 100);
  }
  return p.flat > 0 ? p.flat : 0;
});

// Block placing a delivery order when the chosen address is out of range.
const deliveryBlocked = computed(
  () => fulfillmentType.value === 'delivery' && deliveryOutOfRange.value,
);

// Distance pricing configured but no location yet → fee not knowable (don't show "Free").
const deliveryFeePending = computed(
  () =>
    fulfillmentType.value === 'delivery' &&
    deliveryPricing.value.perKm > 0 &&
    deliveryDistanceKm.value == null &&
    !deliveryIsFree.value,
);

// Minimum order total required for delivery (0 = no minimum)
const deliveryMinOrder = computed(() => {
  const raw = meta.value?.profile?.delivery_minimum_order;
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? n : 0;
});

// How much more is needed to reach the delivery minimum (0 = already met).
// Delivery-only: the minimum-order threshold never gates pickup or dine-in, so it
// must not disable the Place Order CTA for those fulfillment types. Mirrors
// validateForm() and MarketplaceMenuPage.vue, which both gate on delivery only.
const deliveryMinGap = computed(() =>
  fulfillmentType.value === 'delivery' && hasPricedLines.value
    ? Math.max(0, deliveryMinOrder.value - (Number(cart.total) || 0))
    : 0,
);

// Short zone description shown to customers (empty = not set)
const deliveryZoneDesc = computed(() => String(meta.value?.profile?.delivery_zone_description || '').trim());

// Promo discount preview — MIRRORS PlaceOrderView (menu/views.py) so the order summary
// shows the discount line AND the pay-now affordability gate (validateForm /
// prepayShortfall) uses the real (lower) charge instead of the pre-promo total. The
// backend recomputes authoritatively at checkout; this is the client-side preview only.
// Rule: a typed code REPLACES auto-apply entirely (even a smaller one); with no code, the
// best live code-less promo applies. Math: lib/promoPreview (= _compute_promo_discount).
//
// The fee the promo math sees: the backend's delivery_fee is 0 for pickup/dine-in, so a
// free_delivery promo is only worth something on a delivery order.
const promoDeliveryFee = computed(() => (fulfillmentType.value === 'delivery' ? deliveryFeeAmount.value : 0));

// The applied code's discount. Below its min_order_amount it yields nothing (the backend
// rejects the code at checkout), so the preview must show nothing off.
const codePromoDiscount = computed(() => {
  const promo = promoApplied.value;
  if (!promo) return 0;
  const subtotal = Number(cart.total) || 0;
  if (!promoMeetsMinimum(promo, subtotal)) return 0;
  return promoDiscountAmount(promo, { subtotal, deliveryFee: promoDeliveryFee.value });
});

// The auto promo checkout would pick for this cart (ignoring any typed code). Promotions
// only apply to an in-app order — the WhatsApp handoff of a browse-only plan has none.
const bestAutoPromo = computed(() => {
  if (tenant.isBrowseOnlyPlan === true || tenant.isMenuOnlyMode === true) return null;
  return pickBestAutoPromo(autoPromos.value, {
    subtotal: Number(cart.total) || 0,
    deliveryFee: promoDeliveryFee.value,
  });
});

const promoDiscount = computed(() =>
  tenant.isMenuOnlyMode === true
    ? 0
    : promoApplied.value ? codePromoDiscount.value : (promoOptOut.value ? 0 : (bestAutoPromo.value?.discount || 0)),
);
const promoLabel = computed(() =>
  promoApplied.value ? (promoApplied.value.name || '') : (promoOptOut.value ? '' : (bestAutoPromo.value?.promo?.name || '')),
);
// The typed code costs the customer an automatic offer worth more — say so (the server
// would silently honour the code instead).
const supersededAutoPromo = computed(() =>
  promoApplied.value && !promoOptOut.value && bestAutoPromo.value && bestAutoPromo.value.discount > codePromoDiscount.value
    ? bestAutoPromo.value.promo
    : null,
);

// Grand total = items subtotal + delivery fee (when applicable)
// ── Loyalty redemption at checkout ──────────────────────────────────────────
const loyaltyConfig = ref(null);
const useLoyalty = ref(false);
const loyaltyPoints = computed(() => Number(customerStore.customer?.loyalty_points) || 0);
const loyaltyAvailable = computed(() =>
  tenant.isMenuOnlyMode !== true &&
  customerStore.isAuthenticated &&
  !!loyaltyConfig.value?.enabled &&
  loyaltyPoints.value >= (Number(loyaltyConfig.value?.redeem_threshold) || 0) &&
  (Number(loyaltyConfig.value?.points_value) || 0) > 0
);
// Discount preview = value of all the customer's points, capped to the pre-tip charge.
// The backend re-caps and spends only the points the order actually consumes.
const loyaltyDiscount = computed(() => {
  if (!useLoyalty.value || !loyaltyAvailable.value) return 0;
  const ptsValue = Number(loyaltyConfig.value.points_value) || 0;
  const subtotal = Number(cart.total) || 0;
  // Cap loyalty at the POST-promo charge — the backend sizes redemption on
  // max(0, food_subtotal + delivery_fee - promo_discount) (menu/views.py).
  const base = Math.max(
    0,
    (fulfillmentType.value === 'delivery' ? subtotal + deliveryFeeAmount.value : subtotal) - promoDiscount.value,
  );
  return Math.max(0, Math.min(loyaltyPoints.value * ptsValue, base));
});

// Projected points this order credits — the server's exact formula (lib/loyaltyEarn):
// floor(food subtotal × points_per_unit × tier multiplier) + the first-order bonus.
const loyaltyEarnProjection = computed(() =>
  projectLoyaltyEarn({
    cfg: loyaltyConfig.value,
    foodSubtotal: cart.total,
    lifetimePoints: customerStore.customer?.lifetime_loyalty_points,
    signedIn: customerStore.isAuthenticated,
  }),
);

const orderGrandTotal = computed(() => {
  const subtotal = Number(cart.total) || 0;
  const base = fulfillmentType.value === 'delivery'
    ? subtotal + deliveryFeeAmount.value
    : subtotal;
  // Backend order of operations (menu/views.py): base - promo, then - loyalty,
  // then + tip. Subtracting the promo here also corrects prepayShortfall / the
  // wallet affordability gate, which derive from this total.
  return Math.max(0, base - promoDiscount.value - loyaltyDiscount.value) + tipAmount.value;
});

// Wallet credits
const walletBalance = computed(() => {
  const raw = customerStore.customer?.wallet_balance;
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? n : 0;
});
// Licence gate, fail-closed (P0 truth): wallet is available only on an
// explicit true. Before the platform payload loads (undefined) or on an
// older payload without the flag, the rail must not flash selectable and
// park the customer in a wallet dead-end while OFF.
const walletUnavailable = computed(
  () => customerStore.platform?.wallet_real_money_enabled !== true,
);
const canPayWithCredits = computed(() =>
  customerStore.isAuthenticated && !walletUnavailable.value && walletBalance.value > 0 && !isBrowseOnlyPlan.value && tenant.isMenuOnlyMode !== true
);
const walletDeduction = computed(() => Math.min(walletBalance.value, orderGrandTotal.value));

const currency = computed(() => {
  const firstItemCurrency = cart.items.find((item) => item.currency)?.currency;
  return firstItemCurrency || meta.value?.plan?.currency || 'MAD';
});
const planLabel = computed(
  () => meta.value?.plan?.tier_name || meta.value?.plan?.name || 'Basic'
);
const isBrowseOnlyPlan = computed(() => tenant.isBrowseOnlyPlan === true);
// Menu-only product: WhatsApp is the only ordering channel (no in-system
// order, wallet, promo, tip or loyalty). Minimal gating hooks only — the
// cart visuals are shared with the full product.
const isMenuOnlyMode = computed(() => tenant.isMenuOnlyMode === true);
// A7 dead-end guard. Mirror the backend handoff number rule exactly
// (menu/views order-handoff: sanitize profile.whatsapp, then profile.phone,
// via the same toWaPhone rule) so the banner shows precisely when the
// handoff would refuse with contact_missing.
const whatsappDigits = computed(
  () => toWaPhone(meta.value?.profile?.whatsapp || '') || toWaPhone(meta.value?.profile?.phone || '')
);
// Call fallback: the resolved international number, else a plainly dialable
// stored phone (national format still rings locally even when wa.me refuses).
const callHref = computed(() => {
  if (whatsappDigits.value) return `tel:+${whatsappDigits.value}`;
  const raw = String(meta.value?.profile?.phone || '').replace(/[\s().-]/g, '');
  return /^\+?\d{6,15}$/.test(raw) ? `tel:${raw}` : '';
});
// True when NO ordering CTA can succeed: place-order and checkout are both
// hidden (menu-only and/or quote lines) and WhatsApp is off or unreachable.
// Browse-only already explains itself; a normal P2/P3 cart keeps place-order.
const showNoOrderChannel = computed(() => {
  if (isBrowseOnlyPlan.value || !cart.items.length) return false;
  const hasPlaceOrder = !isMenuOnlyMode.value && !hasQuoteLines.value;
  const hasCheckout = cart.canCheckout && !hasQuoteLines.value;
  if (hasPlaceOrder || hasCheckout) return false;
  return !cart.canWhatsapp || !whatsappDigits.value;
});
// Display-only "restaurant closed" notice (it does NOT gate checkout here), so it
// uses the shared server-authoritative verdict to agree with Menu/MenuSelect.
const isRestaurantOpen = computed(() => isRestaurantOpenNow(meta.value?.profile));
const tableLabelModel = computed(() => cart.tableLabel || '');
// Dine-in (table) context only applies to businesses with the dine_in
// capability. Without this gate, appending ?table= to a shop/pharmacy URL
// would activate the dine-in flow (pay-at-table, no wallet debit) — so a
// shop order could be placed with no payment collected.
const isTableContextOrder = computed(() =>
  Boolean(cart.tableSlug || cart.tableLabel) && tenant.capabilities.dine_in !== false
);
const isDelivery = computed(
  () => !isTableContextOrder.value && fulfillmentType.value === 'delivery'
);
// Advance orders apply to pickup & delivery (not dine-in). The "Schedule for later"
// toggle is offered once one of those is chosen.
const canSchedule = computed(
  () => !isMenuOnlyMode.value && !isTableContextOrder.value && customerStore.isAuthenticated &&
    (fulfillmentType.value === 'pickup' || fulfillmentType.value === 'delivery')
);
// Earliest selectable time = now + 30 min lead, formatted for <input type="datetime-local">
// in the browser's local wall-clock (no timezone suffix).
const minScheduleDatetime = computed(() => {
  const d = new Date(Date.now() + 30 * 60 * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
});
// Pickup & delivery are pay-now: settled in full from the wallet at checkout
// (the only online method for now). Dine-in (table) pays at the end.
const requiresPrepay = computed(
  () => !isTableContextOrder.value &&
    (fulfillmentType.value === 'pickup' || fulfillmentType.value === 'delivery')
);
const walletCoversTotal = computed(() => walletBalance.value >= orderGrandTotal.value);
// Trusted-customer cash-on-handover (COD): eligibility comes from the backend.
const codEligible = ref(false);
const codMinOrders = ref(3);
// A3 (14 Dec 2026): signed-in COD-with-confirmation — same call discipline
// and cap as guest COD until the customer is trusted-COD eligible.
const codConfirmationRequired = ref(false);
const codMaxTotal = ref(0);
// Guest COD (hardening 12 Dec 2026): eligibility endpoint is authoritative;
// profile meta is the pre-fetch fallback. Default ON per restaurant (flagged).
const guestCodEligibility = ref(null); // { enabled, cap } | null
const guestCodEnabled = computed(() =>
  guestCodEligibility.value ? guestCodEligibility.value.enabled : meta.value?.profile?.guest_cod_enabled !== false
);
const guestCodCap = computed(() => {
  const raw = guestCodEligibility.value ? guestCodEligibility.value.cap : meta.value?.profile?.guest_cod_max_total;
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? n : 0;
});
const guestMode = computed(() =>
  !customerStore.isAuthenticated && !isTableContextOrder.value && guestCodEnabled.value && !isBrowseOnlyPlan.value && !isMenuOnlyMode.value
);
// Menu-only guest: no account, no COD confirmation call — name/phone/address
// ride in the WhatsApp message and the restaurant confirms in the chat.
const whatsappGuestMode = computed(() =>
  isMenuOnlyMode.value && !customerStore.isAuthenticated && !isTableContextOrder.value
);
// P0 truth: default cash/COD; wallet is chosen only when the licence rail
// is explicitly ON (fetchCodEligibility flips non-COD customers to wallet).
const paymentMethod = ref('cash'); // 'wallet' | 'cash' (cash only when codEligible)
// The server only honours cash-on-handover for IMMEDIATE orders — a scheduled
// (advance) order silently falls back to the wallet. So while "Schedule for later"
// is on, cash is not offered and never reported as chosen (the wallet panel shows).
const scheduleBlocksCash = computed(() => canSchedule.value && scheduleEnabled.value);
const codChosen = computed(
  () => requiresPrepay.value && !scheduleBlocksCash.value &&
    (guestMode.value || (codEligible.value && paymentMethod.value === 'cash'))
);
// Wallet is applied for prepay orders unless the customer picked cash-on-handover.
const walletApplied = computed(
  () => !walletUnavailable.value && (
    (requiresPrepay.value && customerStore.isAuthenticated && !codChosen.value) ||
    (useWallet.value && canPayWithCredits.value)
  )
);
// Block checkout when a signed-in customer's wallet can't cover a pay-now order
// (unless they chose trusted cash-on-handover).
const prepayShortfall = computed(
  () => requiresPrepay.value && orderGrandTotal.value > 0 &&
    customerStore.isAuthenticated && !codChosen.value &&
    (walletUnavailable.value || !walletCoversTotal.value)
);

// ── Closed-now ordering gate (mirror backend, prevent the checkout-time 409) ──
// The backend lets the SCHEDULE win for an IMMEDIATE order and 409s
// "restaurant_closed"; SCHEDULED pickup/delivery bypass that gate. We mirror it
// here so the cart never silently builds an un-checkout-able immediate order.
//
// A scheduled order = the "Schedule for later" toggle is on with a chosen time
// (only offered for pickup/delivery via canSchedule). It must remain placeable
// even when closed-now — that is the whole point of order-ahead.
const isScheduledOrder = computed(
  () => canSchedule.value && scheduleEnabled.value && Boolean(scheduledFor.value)
);
// One shared classification (open | blocked | schedule) — see businessHours.js.
const closedOrderState = computed(() =>
  classifyClosedOrderState({
    profile: meta.value?.profile,
    isTableContext: isTableContextOrder.value,
    isScheduled: isScheduledOrder.value,
    // Menu-only + guest carts have no schedule UI — closed-now is a hard
    // block for them, not a steer to a button that does nothing.
    canSchedule: canSchedule.value,
  })
);
// Closed-now AND placing an IMMEDIATE (non-scheduled) order (any context).
const closedNowImmediate = computed(() => closedOrderState.value !== 'open');
// Dine-in (table) has no scheduling → closed-now immediate is a hard block.
const closedBlocksOrder = computed(() => closedOrderState.value === 'blocked');
// Pickup/delivery → closed-now immediate is recoverable: steer to "Schedule for
// later" instead of letting Place Order blind-409.
const closedNeedsSchedule = computed(() => closedOrderState.value === 'schedule');

// Pull COD eligibility for the signed-in customer at this restaurant.
const fetchCodEligibility = async () => {
  if (tenant.isMenuOnlyMode) { codEligible.value = false; return; }
  if (isTableContextOrder.value) {
    codEligible.value = false;
    return;
  }
  try {
    const res = await api.get('/order-eligibility/');
    codEligible.value = customerStore.isAuthenticated && res.data?.cod_eligible === true;
    codConfirmationRequired.value = res.data?.cod_confirmation_required === true;
    codMaxTotal.value = Number(res.data?.cod_max_total) || 0;
    codMinOrders.value = Number(res.data?.cod_min_paid_orders) || 3;
    // Wallet can't cover it and cash is available: preselect cash so the
    // signed-in customer is never parked on the top-up dead-end.
    if (codEligible.value && orderGrandTotal.value > 0 &&
        (walletUnavailable.value || !walletCoversTotal.value)) {
      paymentMethod.value = 'cash';
    }
    guestCodEligibility.value = {
      enabled: res.data?.guest_cod_enabled !== false,
      cap: Number(res.data?.guest_cod_max_total) || 0,
    };
    if (!codEligible.value && paymentMethod.value === 'cash' && !walletUnavailable.value) paymentMethod.value = 'wallet';
  } catch {
    codEligible.value = false;
    codConfirmationRequired.value = false;
    // Keep the profile-meta fallback for guest COD visibility.
  }
};
const fetchLoyaltyConfig = async () => {
  if (tenant.isMenuOnlyMode || !customerStore.isAuthenticated) {
    loyaltyConfig.value = null;
    return;
  }
  try {
    const res = await api.get('/customer/loyalty/config/');
    loyaltyConfig.value = res.data?.enabled ? res.data : null;
  } catch {
    loyaltyConfig.value = null;
  }
};
const hasLocationCoords = computed(() => {
  const lat = parseCoordinateValue(deliveryLat.value);
  const lng = parseCoordinateValue(deliveryLng.value);
  return lat !== null && lng !== null;
});
const hasTemporaryMapSelection = computed(() => {
  const lat = parseCoordinateValue(temporaryMapLat.value);
  const lng = parseCoordinateValue(temporaryMapLng.value);
  return lat !== null && lng !== null;
});

const customerNameModel = computed({
  get: () => cart.customerName || '',
  set: (value) => cart.setCustomerName(value),
});

// Optional dine-in phone — powers the post-order "save this order" soft-capture claim
// (the claim endpoint matches this phone against the verified account). Skippable, so the
// dine-in flow stays frictionless/anonymous when left blank.
const customerPhoneModel = computed({
  get: () => cart.customerPhone || '',
  set: (value) => cart.setCustomerPhone(value),
});

const formatCoordinate = (value) => {
  const number = Number(value);
  if (!Number.isFinite(number)) return '-';
  return number.toFixed(6);
};

const clearFieldError = (field) => {
  if (!fieldErrors.value?.[field]) return;
  const next = { ...fieldErrors.value };
  delete next[field];
  fieldErrors.value = next;
};

const clearCart = async () => {
  if (cartBusy.value) return;
  const ok = await confirm({
    title: t('cartPage.clearCartConfirm'),
    body: t('cartPage.clearCartConfirmBody'),
    confirmLabel: t('cartPage.clearCartConfirmYes'),
    danger: true,
  });
  if (!ok || cartBusy.value) return;
  cart.clear();
  unavailableSlugs.value = [];
  toast.show(t('cartPage.cartCleared'), 'info');
};

const setLocationCoordinates = (lat, lng) => {
  deliveryLat.value = Number(Number(lat).toFixed(6));
  deliveryLng.value = Number(Number(lng).toFixed(6));
  clearFieldError('delivery_lat');
  clearFieldError('delivery_lng');
  clearFieldError('delivery_location_url');
};

const resolveMapCenter = () => {
  const lat = parseCoordinateValue(deliveryLat.value);
  const lng = parseCoordinateValue(deliveryLng.value);
  if (lat !== null && lng !== null) {
    return { lat, lng, zoom: 16, hasMarker: true };
  }
  const parsedFromUrl = parseCoordinatesFromMapUrl(deliveryLocationUrl.value);
  if (parsedFromUrl) {
    return {
      lat: parsedFromUrl.lat,
      lng: parsedFromUrl.lng,
      zoom: 16,
      hasMarker: true,
    };
  }
  return { lat: 33.5731, lng: -7.5898, zoom: 12, hasMarker: false };
};

const ensureLeafletLoaded = async () => {
  if (leafletModuleRef.value) return leafletModuleRef.value;

  const [{ default: Leaflet }, marker2x, marker, shadow] = await Promise.all([
    import('leaflet'),
    import('leaflet/dist/images/marker-icon-2x.png'),
    import('leaflet/dist/images/marker-icon.png'),
    import('leaflet/dist/images/marker-shadow.png'),
  ]);

  if (!leafletAssetsReady.value) {
    await import('leaflet/dist/leaflet.css');
    delete Leaflet.Icon.Default.prototype._getIconUrl;
    Leaflet.Icon.Default.mergeOptions({
      iconRetinaUrl: marker2x.default,
      iconUrl: marker.default,
      shadowUrl: shadow.default,
    });
    leafletAssetsReady.value = true;
  }

  leafletModuleRef.value = Leaflet;
  return Leaflet;
};

const updateLeafletMarker = (lat, lng) => {
  if (!leafletMap.value) return;
  if (!leafletMarker.value) {
    const Leaflet = leafletModuleRef.value;
    leafletMarker.value = Leaflet.marker([lat, lng]).addTo(leafletMap.value);
    return;
  }
  leafletMarker.value.setLatLng([lat, lng]);
};

const removeLeafletMarker = () => {
  if (!leafletMap.value || !leafletMarker.value) return;
  leafletMap.value.removeLayer(leafletMarker.value);
  leafletMarker.value = null;
};

const initLeafletMap = async () => {
  if (!mapContainerRef.value) return;
  const Leaflet = await ensureLeafletLoaded();
  const center = resolveMapCenter();

  if (!leafletMap.value) {
    leafletMap.value = Leaflet.map(mapContainerRef.value, {
      zoomControl: true,
      attributionControl: true,
    });
    addTileLayer(Leaflet, leafletMap.value);
    leafletMap.value.on('click', (event) => {
      const lat = Number(event?.latlng?.lat);
      const lng = Number(event?.latlng?.lng);
      if (!Number.isFinite(lat) || !Number.isFinite(lng)) return;
      temporaryMapLat.value = Number(lat.toFixed(6));
      temporaryMapLng.value = Number(lng.toFixed(6));
      updateLeafletMarker(temporaryMapLat.value, temporaryMapLng.value);
    });
  }

  leafletMap.value.setView([center.lat, center.lng], center.zoom);
  leafletMap.value.invalidateSize();

  if (center.hasMarker) {
    temporaryMapLat.value = Number(center.lat.toFixed(6));
    temporaryMapLng.value = Number(center.lng.toFixed(6));
    updateLeafletMarker(temporaryMapLat.value, temporaryMapLng.value);
  } else {
    temporaryMapLat.value = null;
    temporaryMapLng.value = null;
    removeLeafletMarker();
  }
};

const openInAppMapPicker = () => {
  if (cartBusy.value) return;
  // Remember the trigger so focus returns here when the dialog closes (APG).
  mapTriggerEl.value =
    typeof document !== 'undefined' && document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
  showMapModal.value = true;
  trackEvent('contact_click', {
    source: 'cart_delivery_location',
    metadata: { action: 'open_in_app_map_picker' },
  });
};

const closeMapModal = () => {
  showMapModal.value = false;
};

const applyMapSelection = () => {
  if (cartBusy.value) return;
  const lat = parseCoordinateValue(temporaryMapLat.value);
  const lng = parseCoordinateValue(temporaryMapLng.value);
  if (lat === null || lng === null) {
    toast.show(t('cartPage.selectPinFirst'), 'error');
    return;
  }
  setLocationCoordinates(lat, lng);
  deliveryLocationUrl.value = `https://maps.google.com/?q=${deliveryLat.value},${deliveryLng.value}`;
  clearFieldError('delivery_location_url');
  locationError.value = '';
  closeMapModal();
  trackEvent('contact_click', {
    source: 'cart_delivery_location',
    metadata: { action: 'map_pin_selected' },
  });
  toast.show(t('cartPage.deliveryPinSelected'), 'success');
};

const clearLocation = () => {
  if (cartBusy.value) return;
  deliveryLocationUrl.value = '';
  deliveryLat.value = null;
  deliveryLng.value = null;
  temporaryMapLat.value = null;
  temporaryMapLng.value = null;
  removeLeafletMarker();
  locationError.value = '';
  clearFieldError('delivery_location_url');
  clearFieldError('delivery_lat');
  clearFieldError('delivery_lng');
};

watch(deliveryLocationUrl, (value) => {
  if (value) {
    waitingForPaste.value = false;
    clearTimeout(waitingForPasteTimer);
  }
  const parsed = parseCoordinatesFromMapUrl(value);
  if (parsed) {
    setLocationCoordinates(parsed.lat, parsed.lng);
  }
});

watch(isTableContextOrder, (value) => {
  if (!value) return;
  fieldErrors.value = {};
  locationError.value = '';
});

// If delivery gets disabled server-side, reset to pickup automatically
watch(deliveryEnabled, (enabled) => {
  if (!enabled && fulfillmentType.value === 'delivery') {
    fulfillmentType.value = 'pickup';
  }
});

watch(canPayWithCredits, (val) => {
  if (!val) useWallet.value = false;
});

watch(walletUnavailable, (unavailable) => {
  if (unavailable && codEligible.value && !scheduleBlocksCash.value) {
    paymentMethod.value = 'cash';
  }
});

watch(() => customerStore.isAuthenticated, (isAuth) => {
  fetchCodEligibility();
  // Saved addresses load only when signed in; refetch once auth resolves
  // (onMounted fires before fetchCustomer settles — QA P2).
  if (isAuth) fetchSavedAddresses();
});

watch(fulfillmentType, (value) => {
  clearFieldError('fulfillment_type');
  // whatsappGuestMode (menu-only) must be exempt like guestMode: picking
  // pickup/delivery opened the auth modal for QR guests despite the
  // "no account required" promise (live smoke 16 Dec).
  if (value && !isTableContextOrder.value && !customerStore.isAuthenticated && !guestMode.value && !whatsappGuestMode.value) {
    showAuthModal.value = true;
  }
  if (value !== 'delivery') {
    closeMapModal();
    deliveryAddress.value = '';
    deliveryLocationUrl.value = '';
    deliveryLat.value = null;
    deliveryLng.value = null;
    temporaryMapLat.value = null;
    temporaryMapLng.value = null;
    removeLeafletMarker();
    locationError.value = '';
    clearFieldError('delivery_address');
    clearFieldError('delivery_location_url');
    clearFieldError('delivery_lat');
    clearFieldError('delivery_lng');
    // Invalidate a "free delivery" promo when switching away from delivery —
    // it would be rejected at checkout anyway since it's delivery-only.
    if (promoApplied.value?.promo_type === 'free_delivery') {
      promoApplied.value = null;
      promoCode.value = '';
      toast.show(t('cartPage.promoFreeDeliveryRemoved'), 'info');
    }
  }
});

watch(showMapModal, async (value) => {
  if (!value) {
    // Destroy the map instance when the modal closes to free memory
    if (leafletMap.value) {
      leafletMap.value.remove();
      leafletMap.value = null;
      leafletMarker.value = null;
    }
    // APG: restore focus to the control that opened the dialog.
    const trigger = mapTriggerEl.value;
    mapTriggerEl.value = null;
    if (trigger && typeof trigger.focus === 'function' && trigger.isConnected) {
      nextTick(() => trigger.focus());
    }
    return;
  }
  await nextTick();
  try {
    await initLeafletMap();
  } catch {
    toast.show(t('cartPage.unableToLoadMapPicker'), 'error');
    showMapModal.value = false;
  }
});

const useCurrentLocation = () => {
  if (cartBusy.value) return;
  locationError.value = '';
  if (typeof navigator === 'undefined' || !navigator.geolocation) {
    locationError.value = t('cartPage.locationNotSupported');
    return;
  }
  locating.value = true;
  navigator.geolocation.getCurrentPosition(
    (position) => {
      if (cartBusy.value) { locating.value = false; return; }
      const lat = position?.coords?.latitude;
      const lng = position?.coords?.longitude;
      if (!Number.isFinite(lat) || !Number.isFinite(lng)) {
        locationError.value = t('cartPage.unableToReadGps');
        locating.value = false;
        return;
      }
      setLocationCoordinates(lat, lng);
      // GPS-first: pre-seed the map with the GPS point and open the picker so
      // the customer can confirm / drag the pin before committing.
      // The URL + coords are stored so if they dismiss the map without confirming
      // the pin the GPS fix is still usable.
      deliveryLocationUrl.value = `https://maps.google.com/?q=${deliveryLat.value},${deliveryLng.value}`;
      clearFieldError('delivery_location_url');
      waitingForPaste.value = false;
      clearTimeout(waitingForPasteTimer);
      trackEvent('contact_click', {
        source: 'cart_delivery_location',
        metadata: { action: 'use_current_location' },
      });
      locationError.value = '';
      locating.value = false;
      // Auto-open the in-app map picker pre-centred on the GPS point (ITEM 3).
      openInAppMapPicker();
    },
    (err) => {
      if (err?.code === 1) {
        locationError.value = t('cartPage.locationPermissionDenied');
      } else if (err?.code === 3) {
        locationError.value = t('cartPage.locationRequestTimedOut');
      } else {
        locationError.value = t('cartPage.unableToCaptureLocation');
      }
      locating.value = false;
    },
    {
      enableHighAccuracy: true,
      timeout: 12000,
      maximumAge: 60000,
    }
  );
};

const openExternalMap = () => {
  const lat = parseCoordinateValue(deliveryLat.value);
  const lng = parseCoordinateValue(deliveryLng.value);
  const url =
    lat !== null && lng !== null
      ? `https://www.google.com/maps/search/?api=1&query=${lat},${lng}`
      : 'https://www.google.com/maps';
  window.open(url, '_blank', 'noopener,noreferrer');
  trackEvent('contact_click', {
    source: 'cart_delivery_location',
    metadata: { action: 'open_external_map' },
  });
  // Highlight the paste button for 30 s so user knows what to do next
  waitingForPaste.value = true;
  clearTimeout(waitingForPasteTimer);
  waitingForPasteTimer = setTimeout(() => { waitingForPaste.value = false; }, 30000);
  toast.show(t('cartPage.openMapsInstruction'), 'info');
};

const pasteMapLink = async () => {
  if (cartBusy.value) return;
  waitingForPaste.value = false;
  clearTimeout(waitingForPasteTimer);
  try {
    if (navigator.clipboard?.readText) {
      const text = await navigator.clipboard.readText();
      if (cartBusy.value) return;
      if (!text?.trim()) {
        deliveryUrlInputRef.value?.focus();
        toast.show(t('cartPage.clipboardEmpty'), 'info');
        return;
      }
      deliveryLocationUrl.value = text.trim();
      clearFieldError('delivery_location_url');
      toast.show(t('cartPage.mapLinkPasted'), 'success');
    } else {
      // Clipboard API unavailable — focus field for manual Ctrl+V
      deliveryUrlInputRef.value?.focus();
      toast.show(t('cartPage.pasteMapLinkManually'), 'info');
    }
  } catch {
    // Permission denied — focus field for manual paste
    deliveryUrlInputRef.value?.focus();
    toast.show(t('cartPage.pasteMapLinkManually'), 'info');
  }
};

const validateForm = () => {
  // Closed-now + IMMEDIATE order: mirror the backend gate so we never blind-409.
  // Scheduled pickup/delivery (isScheduledOrder) is exempt — order-ahead is valid.
  if (closedNowImmediate.value) {
    if (closedBlocksOrder.value) {
      // No scheduling escape (dine-in / menu-only / guest) — cannot order.
      toast.show(t(currentlyClosedLabelKey(tenant.businessType, 'cartPage.restaurantCurrentlyClosed')), 'error');
    } else {
      // Pickup/delivery — point the customer at "Schedule for later".
      toast.show(t('cartPage.closedScheduleNotice'), 'error');
    }
    return false;
  }

  if (isTableContextOrder.value) {
    fieldErrors.value = {};
    return true;
  }

  // Delivery minimum order check
  if (fulfillmentType.value === 'delivery' && deliveryMinOrder.value > 0 && Number(cart.total) < deliveryMinOrder.value) {
    toast.show(t('cartPage.deliveryMinOrderNotMet', {
      amount: formatPrice(deliveryMinOrder.value),
    }), 'error');
    return false;
  }

  // Non-table orders require a signed-in customer, except guest COD
  // (name + phone + confirmation call instead of OTP).
  if (!customerStore.isAuthenticated && !guestMode.value && !whatsappGuestMode.value) {
    showAuthModal.value = true;
    return false;
  }
  if (guestMode.value && guestCodCap.value > 0 && orderGrandTotal.value > guestCodCap.value) {
    toast.show(t('cartPage.guestCodCapExceeded', { amount: formatPrice(guestCodCap.value) }), 'error');
    return false;
  }
  // Delivery also requires a verified account (signed-in path)
  if (!isMenuOnlyMode.value && customerStore.isAuthenticated && fulfillmentType.value === 'delivery' && !customerStore.isVerified) {
    toast.show(t('cartPage.deliveryNotVerified'), 'error');
    return false;
  }
  // Delivery requires a phone number so the driver can reach the customer
  if (!isMenuOnlyMode.value && customerStore.isAuthenticated && fulfillmentType.value === 'delivery' && !customerStore.customer?.phone) {
    toast.show(t('cartPage.deliveryPhoneRequired'), 'error');
    return false;
  }
  // Pickup & delivery are pay-now: the wallet must cover the full total (unless the
  // customer chose trusted cash-on-handover).
  if (!isMenuOnlyMode.value && customerStore.isAuthenticated && requiresPrepay.value && !codChosen.value && orderGrandTotal.value > 0 && (walletUnavailable.value || walletBalance.value < orderGrandTotal.value)) {
    toast.show(walletUnavailable.value
      ? t(walletUnavailableLabelKey(tenant.businessType, 'cartPage.walletUnavailable'))
      : t('cartPage.walletTopUpRequired', {
        balance: formatPrice(walletBalance.value),
        total: formatPrice(orderGrandTotal.value),
      }), 'error');
    return false;
  }

  const errors = {};
  if (!fulfillmentType.value) {
    errors.fulfillment_type = t('cartPage.selectPickupOrDelivery');
  }
  if (guestMode.value || whatsappGuestMode.value) {
    const digits = String(cart.customerPhone || '').replace(/\D/g, '');
    const contactError = isMenuOnlyMode.value
      ? t(whatsappContactKey(tenant.businessType))
      : t('cartPage.guestCodContactRequired');
    if (!String(cart.customerName || '').trim()) {
      errors.customer_name = contactError;
    }
    // Menu-only pickup: phone optional (WhatsApp itself carries the number).
    const phoneRequired = guestMode.value || fulfillmentType.value === 'delivery';
    if (phoneRequired && (digits.length < 9 || digits.length > 15)) {
      errors.customer_phone = contactError;
    } else if (digits.length > 0 && (digits.length < 9 || digits.length > 15)) {
      errors.customer_phone = contactError;
    }
  }
  if (canSchedule.value && scheduleEnabled.value) {
    if (!scheduledFor.value) {
      errors.scheduled_for = t('cartPage.scheduleRequired');
    } else if (scheduledFor.value < minScheduleDatetime.value) {
      errors.scheduled_for = t('cartPage.scheduleInPast');
    }
  }
  if (fulfillmentType.value === 'delivery') {
    if (whatsappGuestMode.value || (isMenuOnlyMode.value && customerStore.isAuthenticated)) {
      if (!deliveryAddress.value && !deliveryLandmark.value && !deliveryQuarter.value) {
        errors.delivery_address = t('cartPage.menuOnlyAddressRequired');
      }
    } else if (guestMode.value) {
      if (!deliveryAddress.value && !deliveryLandmark.value && !deliveryQuarter.value) {
        errors.delivery_address = t('cartPage.guestCodAddressRequired');
      }
    } else if (!deliveryAddress.value && !deliveryLocationUrl.value.trim()) {
      errors.delivery_address = t('cartPage.deliveryAddressRequiredError');
    }
    const latValue = parseCoordinateValue(deliveryLat.value);
    const lngValue = parseCoordinateValue(deliveryLng.value);
    const hasLat = latValue !== null;
    const hasLng = lngValue !== null;
    if (hasLat && (latValue < -90 || latValue > 90)) {
      errors.delivery_lat = t('cartPage.latitudeRangeError');
    }
    if (hasLng && (lngValue < -180 || lngValue > 180)) {
      errors.delivery_lng = t('cartPage.longitudeRangeError');
    }
    if (hasLat !== hasLng) {
      errors.delivery_lat = t('cartPage.latLngTogetherError');
      errors.delivery_lng = t('cartPage.latLngTogetherError');
    }
    if (!isMenuOnlyMode.value && !hasLocationCoords.value && !deliveryLocationUrl.value.trim() && !deliveryLandmark.value) {
      errors.delivery_location_url = t('cartPage.pinRequiredError');
    }
  }

  fieldErrors.value = errors;
  if (Object.keys(errors).length) {
    toast.show(t('cartPage.completeRequiredOrderDetails'), 'error');
    // Scroll + focus the first invalid field (uiux23-b, marketplace
    // checkout parity): on a phone the CTA sits far below the guest
    // name/phone/address fields, so a toast alone leaves the customer
    // hunting for what to fix.
    const FIELD_IDS = {
      customer_name: 'cart-guest-name',
      customer_phone: 'cart-guest-phone',
      delivery_address: 'cart-address',
      delivery_location_url: 'cart-map-url',
      scheduled_for: 'cart-scheduled-for',
    };
    const firstField = Object.keys(errors).find((f) => FIELD_IDS[f]);
    if (firstField) {
      nextTick(() => {
        const el = document.getElementById(FIELD_IDS[firstField]);
        if (!el) return;
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        el.focus({ preventScroll: true });
      });
    }
    return false;
  }
  return true;
};

const applyPromoCode = async () => {
  if (promoChecking.value || cartBusy.value) return;
  const code = promoCode.value.trim().toUpperCase();
  if (!code) return;
  promoError.value = '';
  promoChecking.value = true;
  try {
    const res = await api.get(`/promo-code-check/?code=${encodeURIComponent(code)}`);
    if (res.data?.valid) {
      promoApplied.value = res.data;
      promoError.value = '';
    } else {
      promoApplied.value = null;
      // OPS-6b: never surface raw backend detail to customers — use the localized message.
      promoError.value = t('cartPage.promoInvalid');
    }
  } catch {
    promoApplied.value = null;
    promoError.value = t('cartPage.promoCheckFailed');
  } finally {
    promoChecking.value = false;
  }
};

const removePromoCode = () => {
  if (cartBusy.value) return;
  promoApplied.value = null;
  promoCode.value = '';
  promoError.value = '';
};

const buildPayload = () => {
  const payload = {
    items: cart.items.map((item) => ({
      slug: item.slug,
      qty: item.qty,
      ...(item.qty_decimal != null ? { qty_decimal: item.qty_decimal } : {}),
      ...(Array.isArray(item.option_ids) && item.option_ids.length
        ? { option_ids: item.option_ids }
        : {}),
      ...(item.note ? { note: item.note } : {}),
    })),
  };

  if (customerNote.value) payload.customer_note = customerNote.value;
  // The WhatsApp message is written in the guest's UI language (BE labels).
  payload.locale = currentLocale.value;
  if (isMenuOnlyMode.value) {
    // WhatsApp-only: no payment/wallet/promo/loyalty/tip fields ever ride
    // the handoff; identity fields do (the restaurant confirms in chat).
    if (String(cart.customerName || '').trim()) payload.customer_name = String(cart.customerName).trim();
    if (String(cart.customerPhone || '').trim()) payload.customer_phone = String(cart.customerPhone).trim();
  } else if (codChosen.value) {
    payload.payment_method = 'cash';
  } else if (!walletUnavailable.value && (requiresPrepay.value || (useWallet.value && canPayWithCredits.value))) {
    payload.use_wallet = true;
  }
  if (!isMenuOnlyMode.value && promoApplied.value) payload.promo_code = promoCode.value.trim().toUpperCase();
  else if (!isMenuOnlyMode.value && promoOptOut.value) payload.promo_opt_out = true;
  if (guestMode.value) {
    payload.guest_cod = true;
    payload.payment_method = 'cash';
    payload.customer_name = String(cart.customerName || '').trim();
    payload.customer_phone = String(cart.customerPhone || '').trim();
  }
  // Loyalty redemption — send the full balance; the backend caps the discount to the
  // order and debits only the points actually consumed.
  if (!isMenuOnlyMode.value && useLoyalty.value && loyaltyAvailable.value && loyaltyPoints.value > 0) {
    payload.redeem_points = loyaltyPoints.value;
  }
  if (!isMenuOnlyMode.value && tipAmount.value > 0) payload.tip_amount = tipAmount.value;
  if (cart.tableLabel) payload.table_label = cart.tableLabel;
  if (cart.tableSlug) payload.table_slug = cart.tableSlug;
  // Phase 3 (D3): the picker's branch slug — the backend's
  // resolve_order_branch honours it first for storefront orders. Table
  // orders omit it: their branch comes from the table's section.
  if (!isMenuOnlyMode.value && !isTableContextOrder.value && branchStore.selectedSlug) {
    payload.branch = branchStore.selectedSlug;
  }
  // customer_name: only for table context (optional)
  if (isTableContextOrder.value && cart.customerName) payload.customer_name = cart.customerName;
  // customer_phone: only for table context, and only if the diner chose to provide it —
  // it stays optional (frictionless), and enables the post-order soft-capture claim.
  // (Pickup stays anonymous; delivery uses the signed-in customer profile.)
  if (isTableContextOrder.value && cart.customerPhone) payload.customer_phone = cart.customerPhone;

  if (!isTableContextOrder.value) {
    if (fulfillmentType.value) payload.fulfillment_type = fulfillmentType.value;
    // Advance/scheduled order — send the chosen local time as a UTC instant.
    if (canSchedule.value && scheduleEnabled.value && scheduledFor.value) {
      const dt = new Date(scheduledFor.value);
      if (!Number.isNaN(dt.getTime())) payload.scheduled_for = dt.toISOString();
    }
    if (isDelivery.value) {
      const latValue = parseCoordinateValue(deliveryLat.value);
      const lngValue = parseCoordinateValue(deliveryLng.value);
      if (deliveryAddress.value)
        payload.delivery_address = deliveryAddress.value;
      if (deliveryQuarter.value) payload.delivery_quarter = deliveryQuarter.value;
      if (deliveryLandmark.value) payload.delivery_landmark = deliveryLandmark.value;
      if (deliveryFloor.value) payload.delivery_floor = deliveryFloor.value;
      if (deliveryInstructions.value) payload.delivery_instructions = deliveryInstructions.value;
      if (deliveryLocationUrl.value)
        payload.delivery_location_url = deliveryLocationUrl.value;
      if (latValue !== null && lngValue !== null) {
        payload.delivery_lat = Number(latValue.toFixed(6));
        payload.delivery_lng = Number(lngValue.toFixed(6));
      }
    }
  }
  return payload;
};

const assignFieldErrors = (data) => {
  if (!data || typeof data !== 'object') return;
  const mapped = {};
  const keys = [
    'fulfillment_type',
    'customer_name',
    'customer_phone',
    'delivery_address',
    'delivery_location_url',
    'delivery_lat',
    'delivery_lng',
    'scheduled_for',
  ];
  keys.forEach((key) => {
    const value = data[key];
    if (Array.isArray(value) && value.length) {
      mapped[key] = String(value[0]);
    } else if (typeof value === 'string' && value.trim()) {
      mapped[key] = value.trim();
    }
  });
  if (Object.keys(mapped).length) {
    fieldErrors.value = { ...fieldErrors.value, ...mapped };
  }
};

const mapOrderApiError = (err, fallback) => {
  const data = err?.response?.data || {};
  const code = data?.code || '';
  // The place-order endpoints reject unorderable lines as `{ code: 'items_unavailable',
  // slugs: [...] }`; only the WhatsApp / checkout-intent endpoints use `unavailable_slugs`.
  // Read both so a rejected line is always actionable (named + removable), never a
  // generic "something went wrong".
  const unavailableRaw = code === 'items_unavailable' && Array.isArray(data?.slugs)
    ? data.slugs
    : Array.isArray(data?.unavailable_slugs)
      ? data.unavailable_slugs
      : [];
  const unavailable = unavailableRaw.map(String);
  unavailableSlugs.value = unavailable;
  const note =
    typeof data?.note === 'string' && data.note.trim() ? data.note.trim() : '';

  assignFieldErrors(data);

  if (code === 'promo_not_found' || code === 'promo_invalid') {
    promoApplied.value = null;
    // Never surface raw backend detail to the customer; use the localized message.
    return t('cartPage.promoInvalid');
  }
  if (code === 'guest_cod_duplicate') {
    if (data?.order_number) {
      // Audit A1: the duplicate response carries the tracking token (same
      // phone + identical cart) — persist + carry it so the guest lands on
      // the full tracking page, not the minimal anonymous payload.
      storeTrackingToken(data.order_number, data.tracking_token);
      Promise.resolve(router.push({ name: 'order-status', params: { orderNumber: data.order_number }, query: trackingQuery(data.order_number, data.tracking_token) })).catch(() => {});
    }
    return t('cartPage.guestCodDuplicate');
  }
  if (code === 'guest_cod_blocked') return t('cartPage.guestCodBlocked');
  if (code === 'guest_cod_phone_rate_limited' || code === 'guest_cod_ip_rate_limited'
      || code === 'trusted_cod_rate_limited') {
    return t('cartPage.guestCodRateLimited');
  }
  if (code === 'guest_cod_cap_exceeded' || code === 'trusted_cod_cap_exceeded') {
    return t('cartPage.guestCodCapExceeded', { amount: formatPrice(Number(data?.cap) || guestCodCap.value) });
  }
  if (code === 'wallet_real_money_disabled') {
    return t(walletUnavailableLabelKey(tenant.businessType, 'cartPage.walletUnavailable'));
  }
  if (code === 'guest_cod_contact_required') return t('cartPage.guestCodContactRequired');
  if (code === 'guest_cod_address_required') return t('cartPage.guestCodAddressRequired');
  if (code === 'guest_cod_no_schedule') return t('cartPage.guestCodConfirmCallNote');
  if (code === 'auth_required') {
    showAuthModal.value = true;
    return t('cartPage.deliveryAuthRequired');
  }
  if (code === 'wallet_insufficient') {
    // Our cached balance was stale (the server says it can't cover the order) — re-sync it
    // so the wallet panel and the shortfall gate show the real number.
    customerStore.fetchCustomer(true);
    return t('cartPage.walletInsufficientError');
  }
  if (code === 'not_verified') {
    return t('cartPage.deliveryNotVerified');
  }
  if (code === 'phone_required') {
    return t('cartPage.deliveryPhoneRequired');
  }
  if (code === 'items_unavailable' && unavailable.length) {
    // Name the lines the way the customer sees them (the cart line name), not the slug.
    return t('cartPage.itemsUnavailable', { items: unavailableNames.value.join(', ') });
  }
  if (code === 'plan_forbidden' || code === 'plan_forbidden_checkout') {
    return t('cartPage.actionNotAvailableOnPlan');
  }
  if (code === 'menu_unpublished') {
    return t(unpublishedCatalogLabelKey(tenant.businessType),
      { catalog: catalogNoun.value });
  }
  if (code === 'restaurant_closed') {
    return t(currentlyClosedLabelKey(tenant.businessType, 'cartPage.restaurantCurrentlyClosed'));
  }
  if (typeof code === 'string' && code.startsWith('loyalty_')) {
    // Points balance changed under us → refresh the customer so the UI re-syncs.
    customerStore.fetchCustomer(true);
    useLoyalty.value = false;
    // Never surface raw backend detail to the customer; use the localized message.
    return t('cartPage.loyaltyRedeemFailed');
  }
  if (typeof code === 'string' && code.startsWith('schedule_')) {
    // Never surface raw backend detail to the customer; use the localized message,
    // and mirror it onto the field error so the input shows a customer-safe hint.
    const scheduleMsg = t('cartPage.scheduleInvalid');
    fieldErrors.value = { ...fieldErrors.value, scheduled_for: scheduleMsg };
    return scheduleMsg;
  }
  if (code === 'contact_missing') {
    return t(contactMissingLabelKey(tenant.businessType));
  }
  if (code === 'table_unavailable') {
    return t('cartPage.tableQrUnavailable');
  }
  if (code === 'mixed_currency') {
    return t('cartPage.mixedCurrency');
  }
  if (code === 'stale_options') {
    // Menu changed under the cart (option prices/availability changed).
    // The toast is the primary action signal; the customer can review and retry.
    return t('cartPage.staleOptions');
  }
  if (code === 'menu_temporarily_disabled') {
    const unavailableKey = catalogUnavailableLabelKey(tenant.businessType);
    if (!note) return t(unavailableKey);
    // The neutral shop key has no {note} slot; append the owner's
    // note instead of dropping it.
    return unavailableKey === 'cartPage.menuTemporarilyUnavailable'
      ? t('cartPage.menuTemporarilyUnavailableWithNote', { note })
      : `${t(unavailableKey)}. ${note}`;
  }
  if (code === 'below_delivery_minimum') {
    const minimum = data?.minimum ? formatPrice(Number(data.minimum)) : '';
    return minimum
      ? t('cartPage.deliveryMinOrderNotMet', { amount: minimum })
      : t(checkoutErrorLabelKey(tenant.businessType));
  }
  if (code === 'delivery_out_of_range') {
    return t(deliveryOutOfRangeLabelKey(tenant.businessType));
  }
  // Store B pharmacy guardrails: medicines / expired / age-restricted
  // products are refused server-side on every online channel.
  if (code === 'medicine_not_sold_online') {
    return t('cartPage.medicineNotSoldOnline');
  }
  if (code === 'product_expired' || code === 'product_expiry_unverified') {
    return t('cartPage.productExpiredOnline');
  }
  if (code === 'age_restricted_online') {
    return t('cartPage.ageRestrictedOnline');
  }
  if (code === 'delivery_fee_unconfigured') {
    // Legacy tenant never priced delivery: backend refused delivery-only.
    if (fulfillmentType.value === 'delivery') fulfillmentType.value = 'pickup';
    return t('cartPage.deliveryFeeUnconfigured');
  }
  if (code === 'ordering_paused') {
    const resumeAt = typeof data?.resume_at === 'string' ? formatDateTime(data.resume_at, { dateStyle: undefined, timeStyle: 'short' }) : '';
    return resumeAt
      ? t('cartPage.orderingPausedUntil', { time: resumeAt })
      : t(orderingPausedLabelKey(tenant.businessType));
  }
  if (code === 'dine_in_unavailable') {
    return t('cartPage.dineInUnavailable');
  }
  // C-07: the call sites pass a contextual fallback (unable to start checkout /
  // prepare the WhatsApp order / place the order) — it wins over the internal
  // generic when provided.
  return fallback || t(checkoutErrorLabelKey(tenant.businessType));
};

const removeUnavailable = () => {
  if (cartBusy.value || !unavailableSlugs.value.length) return;
  const blocked = new Set(unavailableSlugs.value);
  const toRemove = cart.items
    .filter((item) => blocked.has(item.slug))
    .map((item) => item.key);
  toRemove.forEach((key) => cart.remove(key));
  unavailableSlugs.value = [];
  toast.show(t('cartPage.unavailableItemsRemoved'), 'success');
};

// Editing a line (e.g. lowering a quantity the server said was no longer in stock)
// invalidates the rejection. Drop the stale "unavailable" block — it disables Place
// Order — so the customer can retry; the server re-rejects if the line is still bad.
watch(
  () => cart.items.map((i) => `${i.key}:${i.qty}`).join('|'),
  () => {
    if (unavailableSlugs.value.length) unavailableSlugs.value = [];
  }
);

// Mobile Safari/Chrome block window.open() called after an await (the tap's
// user-activation is gone), which silently killed the WhatsApp handoff —
// the bottom-layer product's only conversion. Open the blank tab
// synchronously inside the tap, navigate it when the URL arrives, close it
// on error. If even the synchronous open was blocked, fall back to a
// same-tab navigation so the order still reaches WhatsApp/checkout.
const preOpenExternalTab = () => {
  try {
    const tab = window.open('', '_blank');
    if (tab) tab.opener = null;
    return tab;
  } catch {
    return null;
  }
};
const navigateExternalTab = (tab, url) => {
  if (tab && !tab.closed) {
    tab.location.href = url;
  } else {
    window.location.href = url;
  }
};
const closeExternalTab = (tab) => {
  try {
    if (tab && !tab.closed) tab.close();
  } catch { /* already gone */ }
};

const startCheckout = async () => {
  if (cartBusy.value) return;
  checkoutError.value = '';
  handoffError.value = '';
  unavailableSlugs.value = [];
  fieldErrors.value = {};
  if (!cart.canCheckout || hasQuoteLines.value) return;
  if (!cart.items.length) {
    toast.show(t('cartPage.cartEmpty'), 'error');
    return;
  }
  if (!validateForm()) return;
  const checkoutTab = preOpenExternalTab();

  processingCheckout.value = true;
  try {
    trackEvent('checkout_click', {
      source: 'cart_checkout',
      metadata: {
        items_count: cart.count,
        total: cart.total,
        currency: currency.value,
      },
    });
    const res = await api.post('/checkout-intent/', buildPayload());
    const data = res?.data || {};
    if (safeExternalUrl(data.checkout_url)) {
      navigateExternalTab(checkoutTab, safeExternalUrl(data.checkout_url));
      toast.show(t('cartPage.openingCheckout'), 'success');
      return;
    }
    // C-06: never surface raw backend `detail` to the customer. Map the backend
    // `code` through mapOrderApiError (known codes get their localized message;
    // unmapped codes get the contextual fallback below) and fall back to the
    // localized generic when there is no code at all.
    closeExternalTab(checkoutTab);
    const detail = data?.code
      ? mapOrderApiError({ response: { data } }, t('cartPage.checkoutNotConfigured'))
      : t('cartPage.checkoutNotConfigured');
    checkoutError.value = detail;
    toast.show(detail, 'info');
  } catch (err) {
    closeExternalTab(checkoutTab);
    const detail = mapOrderApiError(err, t('cartPage.unableToStartCheckout'));
    checkoutError.value = detail;
    toast.show(detail, 'error');
  } finally {
    processingCheckout.value = false;
  }
};

const openWhatsApp = async () => {
  if (cartBusy.value) return;
  handoffError.value = '';
  checkoutError.value = '';
  unavailableSlugs.value = [];
  fieldErrors.value = {};
  if (!cart.canWhatsapp) return;
  if (!cart.items.length) {
    toast.show(t('cartPage.cartEmpty'), 'error');
    return;
  }
  if (!validateForm()) return;
  const whatsappTab = preOpenExternalTab();

  sendingWhatsapp.value = true;
  try {
    trackEvent('order_handoff_click', {
      source: 'cart_whatsapp',
      metadata: {
        items_count: cart.count,
        total: cart.total,
        currency: currency.value,
      },
    });
    const res = await api.post('/order-handoff/', buildPayload());
    const url = safeExternalUrl(res?.data?.url);
    if (!url) throw new Error(t('cartPage.missingWhatsappHandoffUrl'));
    navigateExternalTab(whatsappTab, url);
    toast.show(t('cartPage.openingWhatsApp'), 'success');
    maybeShowJoinPrompt();
  } catch (err) {
    closeExternalTab(whatsappTab);
    const detail = mapOrderApiError(
      err,
      t('cartPage.unableToPrepareWhatsAppOrder')
    );
    handoffError.value = detail;
    toast.show(detail, 'error');
  } finally {
    sendingWhatsapp.value = false;
  }
};

// Heavy36 A: wrapper holds placingOrder for the WHOLE attempt
// (tip-high confirm + stale-HH refetch awaits included) so a double
// tap cannot run two attempts and cartBusy locks from the first tap.
const placeInAppOrder = async () => {
  if (cartBusy.value) return;
  placingOrder.value = true;
  try { await placeInAppOrderInner(); } finally { placingOrder.value = false; }
};
const placeInAppOrderInner = async () => {
  placeOrderError.value = '';
  handoffError.value = '';
  checkoutError.value = '';
  unavailableSlugs.value = [];
  fieldErrors.value = {};
  if (isBrowseOnlyPlan.value || isMenuOnlyMode.value || hasQuoteLines.value) return;
  if (!cart.items.length) {
    toast.show(t('cartPage.cartEmpty'), 'error');
    return;
  }
  if (!validateForm()) return;

  if (tipHighWarning.value) {
    const ok = await confirm({
      title: t('cartPage.tipHighConfirmTitle'),
      body: t('cartPage.tipHighConfirmBody', { amount: formatPrice(tipAmount.value) }),
      confirmLabel: t('cartPage.tipHighConfirmYes'),
    });
    if (!ok) return;
  }

  // Stale happy-hour guard: if any cart line was priced during a happy-hour
  // window that has since ended, refetch menu prices, update lines, and let the
  // user re-confirm.
  // Overnight windows (starts_at > ends_at, e.g. 22:00–02:00) are handled
  // correctly: a line with ends_at='02:00' at 23:30 is NOT stale, because the
  // gap where the window is inactive is 02:00–22:00, not 22:00–02:00.
  {
    const nowHHMM = new Date().toTimeString().slice(0, 5); // "HH:MM"
    const hasStaleHH = cart.items.some((i) => {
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
      await menu.fetchCategories(true);
      const allDishes = Object.values(menu.dishes).flat();
      const dishMap = new Map(allDishes.map((d) => [d.slug, d]));
      for (const line of cart.items) {
        const live = dishMap.get(line.slug);
        if (!live) continue;
        const liveEffective = (live.happy_hour && Number(live.effective_price) < Number(live.price))
          ? Number(live.effective_price)
          : Number(live.price);
        line.price = liveEffective;
        line.happy_hour_ends_at = live.happy_hour?.ends_at ?? null;
        line.happy_hour_starts_at = live.happy_hour?.starts_at ?? null;
      }
      cart.persist();
      toast.show(t('happyHour.ended'), 'info');
      return; // let user re-confirm with updated prices
    }
  }

  try {
    trackEvent('place_order_click', {
      source: 'cart_in_app',
      metadata: {
        items_count: cart.count,
        total: cart.total,
        currency: currency.value,
      },
    });
    const result = await order.placeOrder(buildPayload());
    // idempotent_replay: an earlier attempt (whose response was lost) had already placed the
    // order — don't announce a new one, say it had already gone through.
    const replayed = result?.idempotent_replay === true;
    // The order spent wallet balance and earned/redeemed loyalty points server-side —
    // force-refresh the customer (fire-and-forget) so the next screen (order status,
    // account, next checkout) never shows the stale pre-order balance.
    if (customerStore.isAuthenticated) customerStore.fetchCustomer(true);
    if (result?.replayed_previous_cart === true) {
      // The lost attempt was for an EARLIER version of this cart, and the key was kept (its
      // outcome was unknown) so it couldn't be charged twice. That order is the one that
      // exists — show it — but it doesn't include the later edits. Say so and leave the
      // edited cart untouched (not recorded as this order, not cleared) so nothing is lost.
      try {
        localStorage.setItem('lastOrderNumber', result.order_number);
        localStorage.setItem('lastOrderAt', String(Date.now()));
      } catch { /* best-effort: ignore failures */ }
      toast.show(t('cartPage_order.orderAlreadyPlacedEditsKept'), 'warning', 9000);
      storeTrackingToken(result.order_number, result.tracking_token);
      await Promise.resolve(router.push({ name: 'order-status', params: { orderNumber: result.order_number }, query: trackingQuery(result.order_number, result.tracking_token) }))
        .catch(() => { window.location.assign(result.tracking_token ? `/orders/${result.order_number}?t=${encodeURIComponent(result.tracking_token)}` : `/orders/${result.order_number}`); });
      return;
    }
    // Save to recent orders BEFORE clearing the cart so we still have item data
    cart.pushRecentOrder({
      order_number: result.order_number,
      total: result.total ?? cart.total,
      currency: result.currency ?? currency.value,
      created_at: result.created_at ?? new Date().toISOString(),
      items: cart.items,
      fulfillment_type: fulfillmentType.value,
      delivery_address: deliveryAddress.value,
      delivery_lat: deliveryLat.value,
      delivery_lng: deliveryLng.value,
    });
    // Persist so next reorder can restore context
    cart.persistFulfillmentContext({
      fulfillment_type: fulfillmentType.value,
      delivery_address: deliveryAddress.value,
      delivery_lat: deliveryLat.value,
      delivery_lng: deliveryLng.value,
    });
    // Express checkout: remember fulfillment + address + payment for next time.
    // No-op unless the customer opted in (guarded inside the store action).
    cart.persistExpressCheckout({
      fulfillment_type: fulfillmentType.value,
      delivery_address: deliveryAddress.value,
      delivery_lat: deliveryLat.value,
      delivery_lng: deliveryLng.value,
      payment_method: paymentMethod.value,
    });
    // Persist the order number so the layout can show a "track order" banner
    try {
      localStorage.setItem('lastOrderNumber', result.order_number);
      localStorage.setItem('lastOrderAt', String(Date.now()));
    } catch { /* best-effort: ignore failures */ }
    // Optionally save the delivery address for future use
    if (isDelivery.value && saveAddressAfterOrder.value && deliveryAddress.value) {
      try {
        await persistSavedAddress({
          label: saveAddressLabel.value.trim() || '',
          address: deliveryAddress.value,
          location_url: deliveryLocationUrl.value || '',
          lat: deliveryLat.value,
          lng: deliveryLng.value,
          quarter: deliveryQuarter.value,
          landmark: deliveryLandmark.value,
          floor: deliveryFloor.value,
          instructions: deliveryInstructions.value,
        });
      } catch { /* non-critical */ }
    }
    if (replayed) {
      toast.show(t('cartPage_order.orderAlreadyPlaced'), 'info');
    } else {
      toast.show(t('cartPage_order.placeOrderSuccess'), 'success');
    }
    // Land on tracking BEFORE clearing the cart — clearing first flashed
    // the empty-cart state and could swallow the navigation (QA P2).
    storeTrackingToken(result.order_number, result.tracking_token);
    await Promise.resolve(router.push({ name: 'order-status', params: { orderNumber: result.order_number }, query: trackingQuery(result.order_number, result.tracking_token) }))
      .catch(() => { window.location.assign(result.tracking_token ? `/orders/${result.order_number}?t=${encodeURIComponent(result.tracking_token)}` : `/orders/${result.order_number}`); });
    cart.clear();
  } catch (err) {
    const detail = mapOrderApiError(err, t('cartPage_order.placeOrderError'));
    placeOrderError.value = detail;
    toast.show(detail, 'error');
    // A promo window may have closed (or a cap been hit) while the cart was open — refresh
    // the auto-promo preview so the retry quotes and wallet-gates on the right total.
    fetchAutoPromos();
  }
};

const onCustomerAuthenticated = (customer) => {
  if (joinAuthPending.value) {
    joinAuthPending.value = false;
    showJoinPrompt.value = false;
    try { localStorage.setItem(JOIN_DISMISSED_KEY, "1"); } catch { /* private mode */ }
    trackEvent('join_complete', { source: 'cart_join_prompt' }, { once: false });
  }
  customerStore.setCustomer(customer);
  fetchCodEligibility();
  fetchSavedAddresses();
  fetchLoyaltyConfig();
  toast.show(t('cartPage.signedIn'), 'success');
};

// Pre-apply the remembered express-checkout context. Returns true when it
// applied something (so the reorder-context restore below is skipped to avoid a
// conflicting double-apply). DEFAULT-OFF: loadExpressCheckout() returns null
// unless the customer opted in, so this is a no-op for everyone else and the
// reorder-context restore keeps today's exact behavior. The payment method is
// applied separately (after COD eligibility resolves) in fetchCodEligibility's
// caller below, since cash is only valid for eligible customers.
const applyExpressCheckout = () => {
  const ctx = cart.loadExpressCheckout();
  if (!ctx || !ctx.fulfillment_type) return false;
  fulfillmentType.value = ctx.fulfillment_type;
  if (ctx.fulfillment_type === 'delivery') {
    if (ctx.delivery_address) deliveryAddress.value = ctx.delivery_address;
    if (ctx.delivery_lat !== null) deliveryLat.value = ctx.delivery_lat;
    if (ctx.delivery_lng !== null) deliveryLng.value = ctx.delivery_lng;
  }
  expressApplied.value = true;
  return true;
};

onMounted(async () => {
  cart.expireStaleContext();
  customerStore.fetchCustomer(); // no-op if layout already fetched it
  branchStore.load(); // Phase 3 (D3): branch list for the storefront picker
  fetchSavedAddresses();
  fetchLoyaltyConfig();
  fetchAutoPromos();
  // Express checkout (opt-in, or auto-on for returning customers) takes
  // precedence over the reorder-context restore.
  const expressDidApply = applyExpressCheckout();
  if (!expressDidApply) {
    // Restore fulfillment context from a prior reorder (written by Menu/OrderStatus reorderItems).
    const savedCtx = cart.loadFulfillmentContext();
    if (savedCtx?.fulfillment_type) {
      fulfillmentType.value = savedCtx.fulfillment_type;
      if (savedCtx.fulfillment_type === 'delivery') {
        if (savedCtx.delivery_address) deliveryAddress.value = savedCtx.delivery_address;
        if (savedCtx.delivery_lat !== null)  deliveryLat.value  = savedCtx.delivery_lat;
        if (savedCtx.delivery_lng !== null)  deliveryLng.value  = savedCtx.delivery_lng;
      }
      // When express is auto-enabled for a returning customer and we just
      // applied their saved context via the fulfillment fallback, surface the
      // "Pre-filled from your last order" hint so they know what happened.
      if (expressCheckout.value) expressApplied.value = true;
    }
  }
  // COD eligibility resolves the valid payment methods; apply the remembered
  // payment choice only after we know cash is allowed for this customer.
  await fetchCodEligibility();
  if (expressDidApply) {
    const ctx = cart.loadExpressCheckout();
    if (ctx?.payment_method === 'cash' && codEligible.value) {
      paymentMethod.value = 'cash';
    } else if (ctx?.payment_method === 'wallet' && !walletUnavailable.value) {
      paymentMethod.value = 'wallet';
    } else if (walletUnavailable.value && codEligible.value) {
      paymentMethod.value = 'cash';
    }
  }
  trackEvent(
    'cart_view',
    { source: 'customer_cart' },
    { onceKey: 'cart:view' }
  );
});

onBeforeUnmount(() => {
  clearTimeout(waitingForPasteTimer);
  if (leafletMap.value) {
    leafletMap.value.remove();
    leafletMap.value = null;
    leafletMarker.value = null;
  }
  leafletModuleRef.value = null;
});
</script>
