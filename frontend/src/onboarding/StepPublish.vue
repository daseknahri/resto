<template>
  <div class="space-y-4">
    <section v-if="!standalone" class="ui-panel space-y-3 p-5 ui-reveal">
      <p class="ui-kicker">{{ t("stepPublish.title") }}</p>
      <h2 class="text-xl font-semibold text-white leading-tight">{{ t("stepPublish.readinessSection") }}</h2>
      <p class="ui-subtle">{{ t("stepPublish.description") }}</p>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '28ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepPublish.title") }}</p>
        <h3 class="text-lg font-semibold text-white leading-tight">{{ t("stepPublish.readinessSection") }}</h3>
      </div>

      <div class="flex flex-wrap gap-2">
        <span class="ui-chip tabular-nums">
          {{ categoriesCount }} {{ groupPlural.toLowerCase() }}
        </span>
        <span class="ui-chip tabular-nums">
          {{ dishesCount }} {{ itemPlural.toLowerCase() }}
        </span>
        <span
          class="ui-chip"
          :class="published ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-200' : ''"
        >
          {{ published ? t("stepPublish.liveBadge") : t("stepPublish.draftBadge") }}
        </span>
        <span
          class="ui-chip"
          :class="form.is_open ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-200' : ''"
        >
          {{ form.is_open ? t("stepPublish.restaurantOpen") : t("common.closed") }}
        </span>
      </div>

      <div v-if="isBrowseOnlyPlan" class="rounded-xl border border-sky-500/40 bg-sky-500/10 p-3 text-xs text-sky-100">
        {{ t("stepPublish.browseOnlyWarning") }}
      </div>

      <div class="grid gap-4 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)]">
        <ul class="space-y-2 text-sm" role="list">
          <li
            v-for="(item, index) in checks"
            :key="item.key"
            class="ui-readiness-item flex items-center justify-between gap-3 ui-reveal"
            :data-complete="item.ok || undefined"
            :data-warning="!item.ok || undefined"
            :style="{ '--ui-delay': `${index * 28}ms` }"
          >
            <div class="flex items-center gap-2.5 min-w-0">
              <span class="ui-readiness-dot shrink-0" aria-hidden="true"></span>
              <span class="min-w-0 truncate text-slate-200">{{ item.label }}</span>
            </div>
            <span
              class="shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold"
              :class="item.ok ? 'bg-emerald-500/10 text-emerald-200' : 'bg-amber-500/10 text-amber-200'"
            >
              {{ item.ok ? t("stepPublish.ok") : t("stepPublish.missing") }}
            </span>
          </li>
        </ul>

        <div class="space-y-3">
          <div class="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 space-y-2 text-sm">
            <p class="ui-section-kicker">{{ t("stepPublish.menuUrl") }}</p>
            <p class="break-all text-slate-100 text-sm tabular-nums" dir="ltr">{{ menuUrl }}</p>
            <p v-if="publishedAt" class="text-xs text-slate-400">{{ t("stepPublish.publishedAt", { date: formattedPublishedAt }) }}</p>
          </div>

          <div class="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
            <div class="flex items-center justify-between gap-3">
              <div class="min-w-0">
                <p class="ui-section-kicker">{{ t("stepPublish.publishStatus") }}</p>
                <p class="text-lg font-semibold text-white leading-tight">
                  {{ published ? t("stepPublish.published") : t("stepPublish.draft") }}
                </p>
              </div>
              <span
                class="shrink-0 rounded-full px-3 py-1 text-xs font-semibold"
                :class="published ? 'bg-emerald-500/10 text-emerald-200' : 'bg-slate-800 text-slate-300'"
              >
                {{ published ? t("stepPublish.liveBadge") : t("stepPublish.draftBadge") }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '56ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepPublish.publishActions") }}</p>
        <h3 class="text-lg font-semibold text-white leading-tight">{{ t("stepPublish.publishSectionTitle") }}</h3>
      </div>

      <!-- A3-09: the readiness list above can show brand "missing" while the
           Publish button stays enabled — the brand gate below disables it, and
           the v-else-if block says why instead of the menu requirement. -->
      <div v-if="!menuReady" role="alert" class="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/8 px-3 py-2.5">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-amber-400" fill="currentColor"><path fill-rule="evenodd" d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 5a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 5zm0 9a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-xs text-amber-200">{{ t("stepPublish.publishRequirement") }}</p>
      </div>
      <div v-else-if="!hasBrand" role="alert" class="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/8 px-3 py-2.5">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-amber-400" fill="currentColor"><path fill-rule="evenodd" d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 5a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 5zm0 9a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-xs text-amber-200">{{ t("stepPublish.publishBrandRequirement") }}</p>
      </div>

      <!-- Price-0 warning (non-blocking) -->
      <div v-if="priceZeroWarning" role="alert" class="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/8 px-3 py-2.5">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-amber-400" fill="currentColor"><path fill-rule="evenodd" d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 5a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 5zm0 9a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <div class="min-w-0 flex-1 space-y-0.5">
          <p class="text-xs font-semibold text-amber-200">{{ t("stepPublish.priceZeroWarningTitle") }}</p>
          <p class="text-xs text-amber-200/80">{{ t("stepPublish.priceZeroWarningBody") }}</p>
        </div>
        <button class="shrink-0 text-[11px] text-amber-400 hover:text-amber-200 focus:outline-none" @click="priceZeroDismissed = true">
          {{ t("stepPublish.priceZeroDismiss") }}
        </button>
      </div>

      <div v-if="errors.is_menu_published" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-sm text-red-300">{{ errors.is_menu_published }}</p>
      </div>
      <div v-if="errors.non_field_errors" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-sm text-red-300">{{ errors.non_field_errors }}</p>
      </div>

      <div class="grid gap-2 sm:flex sm:flex-wrap">
        <button
          class="ui-btn-primary w-full justify-center sm:w-auto disabled:opacity-60"
          :disabled="publishing || !canPublish"
          :title="publishDisabledTitle"
          @click="publish"
        >
          {{ publishing ? t("stepPublish.publishing") : published ? t("stepPublish.republishMenu", { catalog }) : t("stepPublish.publishMenu", { catalog }) }}
        </button>
        <button
          v-if="published && !confirmingUnpublish"
          class="ui-btn-outline w-full justify-center text-rose-300 sm:w-auto disabled:opacity-60"
          :disabled="publishing"
          data-testid="unpublish-menu"
          @click="confirmingUnpublish = true"
        >
          {{ t("stepPublish.unpublishMenu", { catalog }) }}
        </button>
        <span v-if="published && confirmingUnpublish" class="flex w-full flex-wrap items-center gap-2 sm:w-auto" role="alert">
          <span class="text-xs text-amber-200">{{ t("stepPublish.unpublishConfirm") }}</span>
          <button class="ui-btn-outline justify-center text-rose-300 disabled:opacity-60" :disabled="publishing" data-testid="unpublish-confirm" @click="unpublish">
            {{ publishing ? t("stepPublish.unpublishing") : t("stepPublish.unpublishYes") }}
          </button>
          <button class="ui-btn-outline justify-center disabled:opacity-60" :disabled="publishing" @click="confirmingUnpublish = false">
            {{ t("common.cancel") }}
          </button>
        </span>
        <button class="ui-btn-outline w-full justify-center sm:w-auto disabled:opacity-60" :disabled="loadingChecks" @click="refreshChecks()">
          {{ loadingChecks ? t("stepPublish.refreshingChecks") : t("stepPublish.refreshChecks") }}
        </button>
        <RouterLink v-if="published" to="/owner/launch" class="ui-btn-outline w-full justify-center sm:w-auto">
          {{ t("stepPublish.launchSummary") }}
        </RouterLink>
        <RouterLink to="/browse" class="ui-btn-outline w-full justify-center sm:w-auto">{{ t("stepPublish.previewMenu", { catalog }) }}</RouterLink>
        <button class="ui-btn-outline w-full justify-center sm:w-auto" @click="copyMenuUrl">{{ t("stepPublish.copyMenuUrl") }}</button>
        <RouterLink to="/" class="ui-btn-outline w-full justify-center sm:w-auto">{{ t("stepPublish.backToLanding") }}</RouterLink>
      </div>
      <p class="text-xs text-slate-500">{{ t("stepPublish.publishReassurance") }}</p>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '84ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepPublish.availabilityControls") }}</p>
        <h3 class="text-lg font-semibold text-white leading-tight">{{ t("stepPublish.availabilitySectionTitle") }}</h3>
      </div>

      <div class="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
        <!-- Business type now lives on step 1 (StepBrand) so downstream steps
             adapt from the outset; availability toggles start below. -->
        <label for="sp-is-open" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
          <div class="space-y-0.5">
            <span class="text-sm font-medium text-slate-100">{{ t("stepPublish.restaurantOpen") }}</span>
            <p class="text-xs text-slate-500">{{ t("stepPublish.restaurantOpenHint") }}</p>
          </div>
          <input id="sp-is-open" v-model="form.is_open" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
        </label>

        <label for="sp-menu-disabled" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
          <div class="space-y-0.5">
            <span class="text-sm font-medium text-slate-100">{{ t("stepPublish.disablePublicMenu") }}</span>
            <p class="text-xs text-slate-500">{{ t("stepPublish.disablePublicMenuHint") }}</p>
          </div>
          <input
            id="sp-menu-disabled"
            v-model="form.is_menu_temporarily_disabled"
            type="checkbox"
            class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary"
            @change="clearError('is_menu_temporarily_disabled')"
          />
        </label>

        <div v-if="form.is_menu_temporarily_disabled" class="space-y-2 rounded-xl border border-slate-800 bg-slate-950/45 p-3">
          <label for="sp-disabled-note" class="text-sm font-medium text-slate-200">{{ t("stepPublish.disableMessage") }}</label>
          <textarea
            id="sp-disabled-note"
            v-model="form.menu_disabled_note"
            rows="2"
            class="ui-textarea"
            :class="errors.menu_disabled_note ? 'border-red-400' : ''"
            :aria-invalid="errors.menu_disabled_note ? 'true' : undefined"
            aria-describedby="step-publish-disabled-note-error"
            :placeholder="t('stepPublish.disableMessagePlaceholder')"
            @input="clearError('menu_disabled_note')"
          ></textarea>
          <p v-if="errors.menu_disabled_note" id="step-publish-disabled-note-error" class="text-xs text-red-300" role="alert">{{ errors.menu_disabled_note }}</p>
        </div>

        <!-- Receipt message -->
        <div v-if="!isMenuOnlyMode" class="space-y-2 rounded-xl border border-slate-800 bg-slate-950/45 p-3">
          <div class="space-y-0.5">
            <label for="sp-receipt-message" class="text-sm font-medium text-slate-200">{{ t("stepPublish.receiptMessage") }}</label>
            <p class="text-xs text-slate-500">{{ t("stepPublish.receiptMessageHint") }}</p>
          </div>
          <textarea
            id="sp-receipt-message"
            v-model="form.receipt_message"
            rows="2"
            maxlength="300"
            class="ui-textarea"
            :placeholder="t('stepPublish.receiptMessagePlaceholder')"
          ></textarea>
          <p class="text-end text-[11px] text-slate-600 tabular-nums">{{ (form.receipt_message || "").length }}/300</p>
        </div>

        <!-- SMS notifications -->
        <label v-if="!isMenuOnlyMode" for="sp-sms-notifications" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
          <div class="space-y-0.5">
            <span class="text-sm font-medium text-slate-100">{{ t("stepPublish.smsNotifications") }}</span>
            <p class="text-xs text-slate-500">{{ t("stepPublish.smsNotificationsHint") }}</p>
          </div>
          <input id="sp-sms-notifications" v-model="form.sms_notifications_enabled" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
        </label>

        <!-- Cash on handover for trusted customers -->
        <label v-if="!isMenuOnlyMode" for="sp-cod-enabled" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
          <div class="space-y-0.5">
            <span class="text-sm font-medium text-slate-100">{{ t("stepPublish.codEnabled") }}</span>
            <p class="text-xs text-slate-500">{{ t("stepPublish.codEnabledHint") }}</p>
          </div>
          <input id="sp-cod-enabled" v-model="form.cod_enabled" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
        </label>
        <div v-if="!isMenuOnlyMode && form.cod_enabled" class="space-y-1.5 rounded-xl border border-slate-800 bg-slate-950/45 px-3 py-3">
          <label for="sp-cod-min-orders" class="text-xs font-medium text-slate-300">{{ t("stepPublish.codMinOrders") }}</label>
          <div class="flex items-center gap-2">
            <input
              id="sp-cod-min-orders"
              v-model.number="form.cod_min_paid_orders"
              type="number"
              min="1"
              max="100"
              class="w-24 ui-input tabular-nums"
            />
            <span class="text-xs text-slate-500">{{ t("stepPublish.codMinOrdersUnit") }}</span>
          </div>
        </div>

        <!-- Auto-confirm reservations (restaurant only) -->
        <label v-if="!isShop && !isMenuOnlyMode" for="sp-auto-confirm" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
          <div class="space-y-0.5">
            <span class="text-sm font-medium text-slate-100">{{ t("stepPublish.autoConfirmReservations") }}</span>
            <p class="text-xs text-slate-500">{{ t("stepPublish.autoConfirmReservationsHint") }}</p>
          </div>
          <input id="sp-auto-confirm" v-model="form.auto_confirm_reservations" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
        </label>
        <div v-if="!isShop && !isMenuOnlyMode && form.auto_confirm_reservations" class="space-y-1.5 rounded-xl border border-slate-800 bg-slate-950/45 px-3 py-3">
          <label for="sp-auto-confirm-min-hours" class="text-xs font-medium text-slate-300">{{ t("stepPublish.autoConfirmMinHours") }}</label>
          <div class="flex items-center gap-2">
            <input
              id="sp-auto-confirm-min-hours"
              v-model.number="form.auto_confirm_min_hours"
              type="number"
              min="0"
              max="168"
              class="w-24 ui-input tabular-nums"
            />
            <span class="text-xs text-slate-500">{{ t("stepPublish.autoConfirmMinHoursUnit") }}</span>
          </div>
          <p class="text-xs text-slate-500">{{ t("stepPublish.autoConfirmMinHoursHint") }}</p>
        </div>

        <!-- Reservation reminders (restaurant only) -->
        <label v-if="!isShop && !isMenuOnlyMode" for="sp-reservation-reminders" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
          <div class="space-y-0.5">
            <span class="text-sm font-medium text-slate-100">{{ t("stepPublish.reservationReminders") }}</span>
            <p class="text-xs text-slate-500">{{ t("stepPublish.reservationRemindersHint") }}</p>
          </div>
          <input id="sp-reservation-reminders" v-model="form.reservation_reminders_enabled" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
        </label>

        <!-- Delivery settings -->
        <div class="space-y-3 rounded-xl border border-slate-800 bg-slate-950/45 p-3">
          <div class="space-y-0.5">
            <p class="ui-section-kicker">{{ t("stepPublish.deliverySettings") }}</p>
            <p class="text-xs text-slate-500">{{ t("stepPublish.deliverySettingsHint") }}</p>
          </div>

          <label for="sp-delivery-enabled" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
            <div class="space-y-0.5 min-w-0">
              <span class="text-sm font-medium text-slate-200">{{ t("stepPublish.deliveryEnabled") }}</span>
              <p class="text-xs text-slate-500">{{ t("stepPublish.deliveryEnabledHint") }}</p>
            </div>
            <input id="sp-delivery-enabled" v-model="form.delivery_enabled" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
          </label>

          <!-- Product1: delivery needs a carrier -- own rider or platform
               signed riders (admin-enrolled). Backend refuses activation
               without one. -->
          <div v-if="form.delivery_enabled" class="space-y-3">
            <div class="space-y-1">
              <label for="sp-delivery-provider" class="text-xs font-medium text-slate-300">{{ t("stepPublish.deliveryProvider") }}</label>
              <select id="sp-delivery-provider" v-model="form.delivery_provider" class="w-full ui-input">
                <option value="">{{ t("stepPublish.deliveryProviderNone") }}</option>
                <option value="own">{{ t("stepPublish.deliveryProviderOwn") }}</option>
                <option value="platform" :disabled="!form.platform_delivery_enabled">{{ t("stepPublish.deliveryProviderPlatform") }}</option>
              </select>
              <p v-if="!form.platform_delivery_enabled" class="text-[11px] text-slate-500">{{ t("stepPublish.deliveryProviderPlatformHint") }}</p>
            </div>
            <div v-if="form.delivery_provider === 'own'" class="grid gap-3 sm:grid-cols-2">
              <div class="space-y-1">
                <label for="sp-own-rider-name" class="text-xs font-medium text-slate-300">{{ t("stepPublish.ownRiderName") }}</label>
                <input id="sp-own-rider-name" v-model="form.own_rider_name" type="text" maxlength="80" class="w-full ui-input" />
              </div>
              <div class="space-y-1">
                <label for="sp-own-rider-phone" class="text-xs font-medium text-slate-300">{{ t("stepPublish.ownRiderPhone") }}</label>
                <input id="sp-own-rider-phone" v-model="form.own_rider_phone" type="tel" maxlength="50" class="w-full ui-input" />
              </div>
            </div>
          </div>
          <label for="sp-account-required" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
            <div class="space-y-0.5 min-w-0">
              <span class="text-sm font-medium text-slate-200">{{ t("stepPublish.accountRequired") }}</span>
              <p class="text-xs text-slate-500">{{ t("stepPublish.accountRequiredHint") }}</p>
            </div>
            <input id="sp-account-required" v-model="form.account_required_pickup_delivery" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
          </label>

          <!-- Guest COD (heavy38 C): the Morocco norm - guests order
               without an account and pay cash; staff confirm by phone
               first. Field existed BE-side with no owner toggle. -->
          <div class="space-y-2 rounded-xl border border-slate-800 bg-slate-900/70 px-3 py-2">
            <label for="sp-guest-cod-enabled" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3">
              <div class="space-y-0.5 min-w-0">
                <span class="text-sm font-medium text-slate-200">{{ t("stepPublish.guestCod") }}</span>
                <p class="text-xs text-slate-500">{{ t("stepPublish.guestCodHint") }}</p>
                <p v-if="form.account_required_pickup_delivery" class="text-xs text-amber-300">{{ t("stepPublish.guestCodBlockedHint") }}</p>
              </div>
              <input id="sp-guest-cod-enabled" v-model="form.guest_cod_enabled" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
            </label>
            <div v-if="form.guest_cod_enabled" class="space-y-1">
              <label for="sp-guest-cod-max-total" class="text-xs font-medium text-slate-300">{{ t("stepPublish.guestCodMaxTotal") }}</label>
              <input id="sp-guest-cod-max-total" v-model.number="form.guest_cod_max_total" type="number" min="0" max="100000" step="10" class="w-full ui-input tabular-nums" />
            </div>
          </div>

          <!-- Delivery pricing (heavy37 C): the owner prices their OWN
               delivery (P1 WhatsApp + P2/P3 own rider) - flat fee,
               distance pricing, free-over, minimum, radius, zone.
               Platform-carried pricing stays admin-managed (backend
               reverts owner-submitted values for platform carrier). -->
          <div v-if="showsOwnerDeliveryPricing" class="space-y-3">
            <p class="text-[11px] leading-relaxed text-slate-500">{{ t("stepPublish.deliveryPricingOwnHint") }}</p>
            <div class="grid gap-3 sm:grid-cols-2">
              <div class="space-y-1">
                <label for="sp-delivery-fee" class="text-xs font-medium text-slate-300">{{ t("stepPublish.deliveryFeeOwn") }}</label>
                <p class="text-[11px] text-slate-500">{{ t("stepPublish.deliveryFeeOwnHint") }}</p>
                <input id="sp-delivery-fee" v-model.number="form.delivery_fee" type="number" min="0" max="10000" step="0.5" class="w-full ui-input tabular-nums" />
              </div>
              <div class="space-y-1">
                <label for="sp-delivery-minimum" class="text-xs font-medium text-slate-300">{{ t("stepPublish.deliveryMinimumOwn") }}</label>
                <p class="text-[11px] text-slate-500">{{ t("stepPublish.deliveryMinimumOwnHint") }}</p>
                <input id="sp-delivery-minimum" v-model.number="form.delivery_minimum_order" type="number" min="0" max="10000" step="1" class="w-full ui-input tabular-nums" />
              </div>
              <div class="space-y-1">
                <label for="sp-delivery-base-fee" class="text-xs font-medium text-slate-300">{{ t("stepPublish.deliveryBaseFee") }}</label>
                <input id="sp-delivery-base-fee" v-model.number="form.delivery_base_fee" type="number" min="0" max="10000" step="0.5" class="w-full ui-input tabular-nums" />
              </div>
              <div class="space-y-1">
                <label for="sp-delivery-per-km" class="text-xs font-medium text-slate-300">{{ t("stepPublish.deliveryPerKm") }}</label>
                <input id="sp-delivery-per-km" v-model.number="form.delivery_per_km" type="number" min="0" max="10000" step="0.5" class="w-full ui-input tabular-nums" />
              </div>
              <div class="space-y-1">
                <label for="sp-delivery-free-over" class="text-xs font-medium text-slate-300">{{ t("stepPublish.deliveryFreeOver") }}</label>
                <input id="sp-delivery-free-over" v-model.number="form.delivery_free_over" type="number" min="0" max="100000" step="1" class="w-full ui-input tabular-nums" />
              </div>
              <div class="space-y-1">
                <label for="sp-delivery-radius" class="text-xs font-medium text-slate-300">{{ t("stepPublish.deliveryRadiusKm") }}</label>
                <input id="sp-delivery-radius" v-model.number="form.delivery_radius_km" type="number" min="0" max="100" step="0.5" class="w-full ui-input tabular-nums" />
              </div>
            </div>
            <div class="space-y-1">
              <label for="sp-delivery-zone" class="text-xs font-medium text-slate-300">{{ t("stepPublish.deliveryZoneDescription") }}</label>
              <p class="text-[11px] text-slate-500">{{ t("stepPublish.deliveryZoneDescriptionHint") }}</p>
              <input id="sp-delivery-zone" v-model="form.delivery_zone_description" type="text" maxlength="200" :placeholder="t('stepPublish.deliveryZoneDescriptionPlaceholder')" class="w-full ui-input" />
            </div>
          </div>
          <p
            v-else-if="form.delivery_enabled && form.delivery_provider === 'platform'"
            class="rounded-xl border border-slate-800 bg-slate-900/40 px-3 py-2.5 text-[11px] leading-relaxed text-slate-400"
          >
            {{ t("stepPublish.deliveryPricingAdminNote") }}
          </p>
        </div>

        <!-- Reservation capacity settings (restaurant only) -->
        <div v-if="!isShop && !isMenuOnlyMode" class="space-y-3 rounded-xl border border-slate-800 bg-slate-950/45 p-3">
          <div class="space-y-0.5">
            <p class="ui-section-kicker">{{ t("stepPublish.capacitySettings") }}</p>
            <p class="text-xs text-slate-500">{{ t("stepPublish.capacitySettingsHint") }}</p>
          </div>

          <div class="grid gap-3 sm:grid-cols-2">
            <div class="space-y-1">
              <label for="sp-max-covers" class="text-xs font-medium text-slate-300">{{ t("stepPublish.maxCoversPerSlot") }}</label>
              <p class="text-[11px] text-slate-500">{{ t("stepPublish.maxCoversPerSlotHint") }}</p>
              <input
                id="sp-max-covers"
                v-model.number="form.max_covers_per_slot"
                type="number"
                min="0"
                step="1"
                class="w-full ui-input tabular-nums"
              />
            </div>
            <div class="space-y-1">
              <label for="sp-slot-duration" class="text-xs font-medium text-slate-300">{{ t("stepPublish.slotDuration") }}</label>
              <p class="text-[11px] text-slate-500">{{ t("stepPublish.slotDurationHint") }}</p>
              <select
                id="sp-slot-duration"
                v-model.number="form.slot_duration_minutes"
                class="w-full ui-input"
              >
                <option :value="30">30 {{ t("stepPublish.minuteUnit") }}</option>
                <option :value="60">1 {{ t("stepPublish.hour") }}</option>
                <option :value="90">1.5 {{ t("stepPublish.hours") }}</option>
                <option :value="120">2 {{ t("stepPublish.hours") }}</option>
              </select>
            </div>
          </div>
        </div>

        <div class="flex flex-wrap gap-3">
          <button
            class="ui-btn-outline ui-press disabled:opacity-60"
            :disabled="savingStatus"
            @click="saveStatus"
          >
            {{ savingStatus ? t("stepPublish.savingStatus") : t("stepPublish.saveStatus") }}
          </button>
        </div>
      </div>
    </section>

    <!-- Platform directory (menu-only tenants are excluded from the
         marketplace by design — their own QR/link only) -->
    <section v-if="!isMenuOnlyMode" :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '112ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepPublish.directoryControls") }}</p>
        <h3 class="text-lg font-semibold text-white leading-tight">{{ t("stepPublish.directoryTitle") }}</h3>
        <p class="ui-subtle">{{ t("stepPublish.directoryHint") }}</p>
      </div>
      <div class="space-y-3 rounded-xl border border-slate-800 bg-slate-950/45 p-3">
        <!-- Opt-in toggle -->
        <label for="sp-directory-opt-in" class="ui-touch-target flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 px-3">
          <div class="space-y-0.5">
            <p class="text-sm font-medium text-slate-100">{{ t("stepPublish.directoryOptIn") }}</p>
          </div>
          <input id="sp-directory-opt-in" v-model="form.directory_opt_in" type="checkbox" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
        </label>

        <template v-if="form.directory_opt_in">
          <div class="grid gap-3 sm:grid-cols-2">
            <div v-if="showsCuisine(form.business_type)" class="space-y-1">
              <label for="sp-cuisine-type" class="text-xs font-medium text-slate-300">{{ t("stepPublish.cuisineType") }}</label>
              <input
                id="sp-cuisine-type"
                v-model="form.cuisine_type"
                type="text"
                maxlength="60"
                :placeholder="t('stepPublish.cuisineTypePlaceholder')"
                class="w-full ui-input"
              />
            </div>
            <div class="space-y-1">
              <label for="sp-city" class="text-xs font-medium text-slate-300">{{ t("stepPublish.cityLabel") }}</label>
              <input
                id="sp-city"
                v-model="form.city"
                type="text"
                maxlength="80"
                :placeholder="t('stepPublish.cityPlaceholder')"
                class="w-full ui-input"
                :class="errors.city ? 'border-red-400' : ''"
                :aria-invalid="errors.city ? 'true' : undefined"
                :aria-describedby="errors.city ? 'step-publish-city-error' : undefined"
                @input="clearError('city')"
              />
              <p v-if="errors.city" id="step-publish-city-error" class="text-xs text-red-300" role="alert">{{ errors.city }}</p>
            </div>
          </div>

          <!-- Price tier -->
          <div class="space-y-1.5">
            <p class="text-xs font-medium text-slate-300">{{ t("stepPublish.priceTierLabel") }}</p>
            <p class="text-[11px] text-slate-500">{{ t("stepPublish.priceTierHint") }}</p>
            <div class="flex gap-2">
              <button
                v-for="tier in [1, 2, 3]"
                :key="tier"
                type="button"
                class="ui-touch-target rounded-full border px-4 text-sm font-semibold transition-colors"
                :class="form.price_tier === tier
                  ? 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]'
                  : 'border-slate-700 text-slate-300 hover:border-slate-500'"
                :aria-pressed="form.price_tier === tier"
                :aria-label="t(`stepPublish.priceTier${tier}`)"
                @click="form.price_tier = tier"
              >
                {{ '●'.repeat(tier) }}
              </button>
            </div>
          </div>

          <!-- Tags -->
          <div class="space-y-1.5">
            <p class="text-xs font-medium text-slate-300">{{ t("stepPublish.tagsLabel") }}</p>
            <p class="text-[11px] text-slate-500">{{ t("stepPublish.tagsHint") }}</p>
            <div class="flex flex-wrap gap-2">
              <label
                v-for="tag in MARKETPLACE_TAGS"
                :key="tag"
                class="flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors focus-within:ring-2 focus-within:ring-[var(--color-secondary)]/60 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-[var(--color-secondary)]/60 has-[:focus-visible]:outline-none"
                :class="form.tags.includes(tag)
                  ? 'border-[var(--color-secondary)]/60 bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]'
                  : 'border-slate-700 text-slate-400 hover:border-slate-500'"
              >
                <input
                  type="checkbox"
                  class="sr-only"
                  :checked="form.tags.includes(tag)"
                  @change="toggleTag(tag)"
                />
                {{ tagLabel(tag) }}
              </label>
            </div>
          </div>

          <!-- Location -->
          <div class="space-y-2 rounded-xl border border-slate-800 bg-slate-950/40 p-3">
            <p class="text-xs font-medium text-slate-300">{{ t("stepPublish.locationTitle") }}</p>
            <p class="text-[11px] text-slate-500">{{ t("stepPublish.locationHint") }}</p>
            <button
              type="button"
              class="ui-btn-outline ui-press px-3 py-1 text-xs disabled:opacity-50"
              :disabled="gettingLocation"
              @click="useMyLocation"
            >
              <template v-if="gettingLocation">…</template>
              <template v-else><span aria-hidden="true">📍 </span>{{ t("stepPublish.useMyLocation") }}</template>
            </button>
            <div class="grid gap-2 sm:grid-cols-2">
              <div class="space-y-0.5">
                <label for="sp-lat" class="text-[10px] text-slate-500">{{ t("stepPublish.latLabel") }}</label>
                <input
                  id="sp-lat"
                  v-model.number="form.lat"
                  type="number"
                  step="0.0001"
                  :placeholder="t('stepPublish.latPlaceholder')"
                  class="w-full ui-input tabular-nums"
                  :class="errors.lat ? 'border-red-400' : ''"
                  :aria-invalid="errors.lat ? 'true' : undefined"
                  :aria-describedby="errors.lat ? 'step-publish-lat-error' : undefined"
                  @input="clearError('lat')"
                />
                <p v-if="errors.lat" id="step-publish-lat-error" class="text-xs text-red-300" role="alert">{{ errors.lat }}</p>
              </div>
              <div class="space-y-0.5">
                <label for="sp-lng" class="text-[10px] text-slate-500">{{ t("stepPublish.lngLabel") }}</label>
                <input
                  id="sp-lng"
                  v-model.number="form.lng"
                  type="number"
                  step="0.0001"
                  :placeholder="t('stepPublish.lngPlaceholder')"
                  class="w-full ui-input tabular-nums"
                  :class="errors.lng ? 'border-red-400' : ''"
                  :aria-invalid="errors.lng ? 'true' : undefined"
                  :aria-describedby="errors.lng ? 'step-publish-lng-error' : undefined"
                  @input="clearError('lng')"
                />
                <p v-if="errors.lng" id="step-publish-lng-error" class="text-xs text-red-300" role="alert">{{ errors.lng }}</p>
              </div>
            </div>
          </div>
        </template>
      </div>
      <div class="flex flex-wrap gap-3">
        <button
          class="ui-btn-outline ui-press disabled:opacity-60"
          :disabled="savingDirectory"
          @click="saveDirectory"
        >
          {{ savingDirectory ? t("stepPublish.savingStatus") : t("common.save") }}
        </button>
      </div>
    </section>

    <!-- Menu visual theme -->
    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '140ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepPublish.menuThemeControls") }}</p>
        <h3 class="text-lg font-semibold text-white leading-tight">{{ t("stepPublish.menuThemeSectionTitle") }}</h3>
        <p class="ui-subtle">{{ t("stepPublish.menuThemeHint") }}</p>
      </div>

      <div class="grid grid-cols-3 gap-3">
        <button
          v-for="theme in MENU_THEMES"
          :key="theme.value"
          type="button"
          class="relative overflow-hidden rounded-2xl border p-0 transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
          :class="form.menu_theme === theme.value
            ? 'border-[var(--color-secondary)] ring-2 ring-[var(--color-secondary)]/30'
            : 'border-slate-700 hover:border-slate-500'"
          :aria-pressed="form.menu_theme === theme.value"
          :aria-label="t(theme.labelKey)"
          @click="form.menu_theme = theme.value"
        >
          <!-- Swatch preview -->
          <div class="h-16 w-full" :style="{ background: theme.preview }"></div>
          <div class="space-y-0.5 px-3 py-2 text-start bg-slate-900/80">
            <p class="text-xs font-semibold text-slate-100">{{ t(theme.labelKey) }}</p>
          </div>
          <!-- Active checkmark -->
          <div
            v-if="form.menu_theme === theme.value"
            class="absolute end-2 top-2 flex h-5 w-5 items-center justify-center rounded-full bg-[var(--color-secondary)] text-slate-950"
            aria-hidden="true"
          >
            <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3">
              <path d="M2 6l3 3 5-5" />
            </svg>
          </div>
        </button>
      </div>

      <div class="flex flex-wrap gap-3">
        <button
          class="ui-btn-outline ui-press disabled:opacity-60"
          :disabled="savingTheme"
          @click="saveTheme"
        >
          {{ savingTheme ? t("stepPublish.savingStatus") : t("stepPublish.saveTheme") }}
        </button>
      </div>
    </section>

    <!-- Menu card layout picker -->
    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '168ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepPublish.cardLayoutControls") }}</p>
        <h3 class="text-lg font-semibold text-white leading-tight">{{ t("stepPublish.cardLayoutSectionTitle") }}</h3>
        <p class="ui-subtle">{{ t("stepPublish.cardLayoutHint") }}</p>
      </div>

      <div class="grid grid-cols-3 gap-3">
        <button
          v-for="layout in CARD_LAYOUTS"
          :key="layout.value"
          type="button"
          class="relative overflow-hidden rounded-2xl border p-0 transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
          :class="form.menu_card_layout === layout.value
            ? 'border-[var(--color-secondary)] ring-2 ring-[var(--color-secondary)]/30'
            : 'border-slate-700 hover:border-slate-500'"
          :aria-pressed="form.menu_card_layout === layout.value"
          :aria-label="t(layout.labelKey)"
          @click="form.menu_card_layout = layout.value"
        >
          <!-- Visual preview mockup -->
          <div class="h-16 w-full overflow-hidden bg-slate-950/60" :style="{ background: layout.preview }"></div>
          <div class="space-y-0.5 bg-slate-900/80 px-3 py-2 text-start">
            <p class="text-xs font-semibold text-slate-100">{{ t(layout.labelKey) }}</p>
          </div>
          <div
            v-if="form.menu_card_layout === layout.value"
            class="absolute end-2 top-2 flex h-5 w-5 items-center justify-center rounded-full bg-[var(--color-secondary)] text-slate-950"
            aria-hidden="true"
          >
            <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3">
              <path d="M2 6l3 3 5-5" />
            </svg>
          </div>
        </button>
      </div>

      <div class="flex flex-wrap gap-3">
        <button
          class="ui-btn-outline ui-press disabled:opacity-60"
          :disabled="savingTheme"
          @click="saveCardLayout"
        >
          {{ savingTheme ? t("stepPublish.savingStatus") : t("stepPublish.saveCardLayout") }}
        </button>
      </div>
    </section>

    <!-- Closure dates / holiday closures -->
    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '196ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepPublish.closureDatesControls") }}</p>
        <h3 class="text-lg font-semibold text-white leading-tight">{{ t("stepPublish.closureDatesSectionTitle") }}</h3>
        <p class="ui-subtle">{{ t("stepPublish.closureDatesHint") }}</p>
      </div>
      <ClosureDates />
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useToastStore } from "../stores/toast";
import { categoryApi, dishApi, profileApi, superCategoryApi } from "../lib/onboardingApi";
import { toWaPhone } from "../lib/phone";
import { countCustomerVisible } from "../lib/menuVisibility";
import { useI18n } from "../composables/useI18n";
import { useVocabulary } from "../composables/useVocabulary";
import { showsCuisine } from "../lib/verticals";
import { useTenantStore } from "../stores/tenant";
import { trackEvent } from "../lib/analytics";
import ClosureDates from "../components/ClosureDates.vue";

const props = defineProps({
  standalone: {
    type: Boolean,
    default: false,
  },
});
const emit = defineEmits(["publish", "can-publish"]);
const toast = useToastStore();
const tenant = useTenantStore();
const { t, formatDateTime } = useI18n();
const { isShop, groupPlural, itemPlural, catalog } = useVocabulary();
const publishing = ref(false);
const confirmingUnpublish = ref(false);
const savingStatus = ref(false);
const savingTheme = ref(false);
const loadingChecks = ref(false);
const published = ref(false);
const publishedAt = ref(null);
const profileSnapshot = ref({});
const categoriesCount = ref(0);
const dishesCount = ref(0);
const priceZeroDismissed = ref(false);

const priceZeroWarning = computed(() => {
  if (priceZeroDismissed.value) return null;
  const warnings = profileSnapshot.value?.publish_warnings;
  if (!Array.isArray(warnings)) return null;
  return warnings.find((w) => w?.code === "zero_price_dishes") || null;
});

const MENU_THEMES = [
  {
    value: "dark",
    labelKey: "stepPublish.menuThemeDark",
    preview: "linear-gradient(135deg, #060b12 0%, #0d1722 50%, #0f1d2b 100%)",
  },
  {
    value: "light",
    labelKey: "stepPublish.menuThemeLight",
    preview: "linear-gradient(135deg, #f0f4f8 0%, #e2e8f0 50%, #f8fafc 100%)",
  },
  {
    value: "warm",
    labelKey: "stepPublish.menuThemeWarm",
    preview: "linear-gradient(135deg, #fdf6ef 0%, #fef3e2 50%, #fdf8f2 100%)",
  },
];

const CARD_LAYOUTS = [
  {
    value: "row",
    labelKey: "stepPublish.cardLayoutRow",
    // Mockup: text bars left, image square right
    preview: `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='64'%3E%3Crect width='120' height='64' fill='%230d1722'/%3E%3Crect x='8' y='10' width='64' height='6' rx='3' fill='%23334155'/%3E%3Crect x='8' y='22' width='48' height='4' rx='2' fill='%231e293b'/%3E%3Crect x='8' y='32' width='36' height='4' rx='2' fill='%231e293b'/%3E%3Crect x='8' y='46' width='28' height='6' rx='3' fill='%23f59e0b' opacity='.7'/%3E%3Crect x='84' y='8' width='28' height='28' rx='4' fill='%23334155'/%3E%3Ccircle cx='112' cy='44' r='8' fill='%23f59e0b'/%3E%3C/svg%3E")`,
  },
  {
    value: "card",
    labelKey: "stepPublish.cardLayoutCard",
    // Mockup: full-width image top, text + button below
    preview: `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='64'%3E%3Crect width='120' height='64' fill='%230d1722'/%3E%3Crect width='120' height='30' rx='0' fill='%23334155'/%3E%3Crect x='6' y='35' width='60' height='5' rx='2' fill='%23475569'/%3E%3Crect x='6' y='44' width='44' height='4' rx='2' fill='%231e293b'/%3E%3Crect x='6' y='53' width='108' height='7' rx='3' fill='%23f59e0b' opacity='.7'/%3E%3C/svg%3E")`,
  },
  {
    value: "compact",
    labelKey: "stepPublish.cardLayoutCompact",
    // Mockup: three single-line rows
    preview: `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='64'%3E%3Crect width='120' height='64' fill='%230d1722'/%3E%3Crect x='6' y='8' width='120' height='14' rx='3' fill='%231e293b'/%3E%3Crect x='10' y='12' width='52' height='5' rx='2' fill='%23334155'/%3E%3Ccircle cx='108' cy='15' r='7' fill='%23f59e0b' opacity='.7'/%3E%3Crect x='6' y='26' width='120' height='14' rx='3' fill='%231e293b'/%3E%3Crect x='10' y='30' width='44' height='5' rx='2' fill='%23334155'/%3E%3Ccircle cx='108' cy='33' r='7' fill='%23f59e0b' opacity='.7'/%3E%3Crect x='6' y='44' width='120' height='14' rx='3' fill='%231e293b'/%3E%3Crect x='10' y='48' width='58' height='5' rx='2' fill='%23334155'/%3E%3Ccircle cx='108' cy='51' r='7' fill='%23f59e0b' opacity='.7'/%3E%3C/svg%3E")`,
  },
];

const MARKETPLACE_TAGS = [
  "Vegetarian", "Vegan", "Halal", "Kosher",
  "Gluten-Free", "Seafood", "BBQ", "Pizza", "Burgers", "Sushi",
];

// The tag VALUE stored on form.tags stays the canonical English string (the backend
// directory matches on it); only the chip LABEL is localized. Normalise to a key so
// "Gluten-Free" -> stepPublish.tag_gluten_free, "BBQ" -> stepPublish.tag_bbq.
const tagLabel = (tag) => t(`stepPublish.tag_${String(tag).toLowerCase().replace(/[^a-z0-9]+/g, "_")}`);

const gettingLocation = ref(false);

const form = reactive({
  is_open: true,
  is_menu_temporarily_disabled: false,
  menu_disabled_note: "",
  receipt_message: "",
  menu_theme: "dark",
  sms_notifications_enabled: false,
  cod_enabled: false,
  cod_min_paid_orders: 3,
  auto_confirm_reservations: false,
  auto_confirm_min_hours: 24,
  reservation_reminders_enabled: false,
  menu_card_layout: "row",
  delivery_enabled: false,
  delivery_provider: "",
  own_rider_name: "",
  own_rider_phone: "",
  account_required_pickup_delivery: false,
  guest_cod_enabled: true,
  guest_cod_max_total: 300,
  delivery_fee: 0,
  delivery_base_fee: 0,
  delivery_per_km: 0,
  delivery_free_over: 0,
  delivery_radius_km: null,
  delivery_minimum_order: 0,
  delivery_zone_description: "",
  platform_delivery_enabled: false,
  max_covers_per_slot: 0,
  slot_duration_minutes: 60,
  business_type: "restaurant",
  // Opt-out marketplace default: a new business is listed by default (once its menu is
  // published — the marketplace query also requires is_menu_published). Mirrors the
  // Profile.directory_opt_in model default; the owner unchecks to opt out.
  directory_opt_in: true,
  cuisine_type: "",
  city: "",
  lat: null,
  lng: null,
  price_tier: 2,
  tags: [],
});
const savingDirectory = ref(false);
const errors = reactive({});

const menuUrl = computed(() => {
  // /browse = dishes (auto-redirects a single menu); /menu is the Infos/lead
  // page — the link the owner shares/prints must land scanners on food,
  // same target as the menu QR card.
  if (typeof window === "undefined") return "/browse";
  return `${window.location.origin}/browse`;
});

const formattedPublishedAt = computed(() => {
  if (!publishedAt.value) return "";
  return formatDateTime(publishedAt.value);
});
const canCheckout = computed(() => tenant.entitlements?.can_checkout === true);
const canWhatsappOrder = computed(() => tenant.entitlements?.can_whatsapp_order === true);
const isBrowseOnlyPlan = computed(() => tenant.isBrowseOnlyPlan === true);
// Menu-only product (own POS, WhatsApp orders): receipt/SMS/COD/reservation/
// capacity/directory controls cannot do anything — hide them (values still
// round-trip unchanged in the save payload).
const isMenuOnlyMode = computed(() => tenant.isMenuOnlyMode === true);
// Heavy37 C: owner prices own-carried delivery; platform carrier = admin note.
const showsOwnerDeliveryPricing = computed(() => form.delivery_enabled && form.delivery_provider !== "platform");
const sectionPanelClass = computed(() => "ui-panel space-y-4 p-5");

// Brand readiness — the same definition the readiness list shows (A3-46: tagline
// AND a contact channel; tagline alone is a nameless listing, contact alone is
// an unbranded one). Extracted so the publish gate and the list can never
// disagree again (A3-09).
const hasBrand = computed(() => {
  const p = profileSnapshot.value || {};
  // Menu-only: WhatsApp IS the ordering channel, so the contact must
  // resolve to a wa.me link (same rule as the backend publish gate) —
  // Publish disables here instead of erroring after the click.
  const hasContact = isMenuOnlyMode.value
    ? Boolean(toWaPhone(p.whatsapp || "") || toWaPhone(p.phone || ""))
    : Boolean((p.phone || "").trim() || (p.whatsapp || "").trim());
  return Boolean((p.tagline || "").trim() && hasContact);
});

// Delivery is publishable when it is off, or a fee is actually set (flat,
// base, or per-km — the backend's delivery_pricing_configured rule). Reads
// the live form so a menu-only owner typing their fee unblocks publish.
const deliveryOk = computed(() =>
  !form.delivery_enabled ||
  ((form.delivery_provider === "platform" && form.platform_delivery_enabled) ||
    (form.delivery_provider === "own" && form.own_rider_name.trim() && form.own_rider_phone.trim())) && (
  Number(form.delivery_fee) > 0 ||
  Number(form.delivery_base_fee) > 0 ||
  Number(form.delivery_per_km) > 0)
);

const checks = computed(() => {
  const p = profileSnapshot.value || {};
  // A3-46: colours alone must not pass — primary/secondary always carry model
  // defaults, so they made this check true for every tenant from birth. Only a
  // real logo or hero image counts as a configured theme.
  const hasTheme = Boolean((p.logo_url || "").trim() || (p.hero_url || "").trim());
  const items = [
    { key: "brand", label: t("stepPublish.checkBrandContact"), ok: hasBrand.value },
    { key: "categories", label: t("stepPublish.checkCategories", { count: categoriesCount.value, group: groupPlural.value }), ok: categoriesCount.value > 0 },
    { key: "dishes", label: t("stepPublish.checkDishes", { count: dishesCount.value, item: itemPlural.value }), ok: dishesCount.value > 0 },
    { key: "theme", label: t("stepPublish.checkTheme"), ok: hasTheme },
    // Free-delivery trap: delivery on with no fee set quotes/charges 0.
    // Mirrors the backend fresh-publish gate (delivery_pricing_configured).
    { key: "delivery", label: t("stepPublish.checkDelivery"), ok: deliveryOk.value },
  ];
  if (isBrowseOnlyPlan.value) {
    items.push({ key: "plan_mode", label: t("stepPublish.checkPlanBrowseOnly"), ok: true });
  } else if (canCheckout.value || canWhatsappOrder.value) {
    items.push({ key: "plan_mode", label: t("stepPublish.checkPlanOrdering"), ok: true });
  }
  return items;
});

// Single source of truth for "is the menu ready to publish". Drives the readiness
// warning, the disabled publish button, and (via the can-publish event) the parent
// wizard's forward-progression guard on the Publish step.
// A3-09: this was menu-only (categories + dishes) even though the wizard comment
// calls the gate "menu non-empty + brand/profile essentials" — so a menu could go
// live with no tagline, no contact details, no logo while the readiness list
// above showed brand "missing". The gate now also requires the brand check, the
// same definition the list shows, so the button and the list agree.
const menuReady = computed(() => categoriesCount.value > 0 && dishesCount.value > 0);
const canPublish = computed(() => menuReady.value && hasBrand.value && deliveryOk.value);
const publishDisabledTitle = computed(() => {
  if (canPublish.value) return undefined;
  if (!menuReady.value) return t("stepPublish.publishDisabledHint");
  if (!hasBrand.value) return t("stepPublish.publishBrandDisabledHint");
  return t("stepPublish.publishDeliveryDisabledHint");
});
const standalone = computed(() => props.standalone);

// Keep the parent wizard's forward-progression guard in sync with readiness.
watch(canPublish, (value) => emit("can-publish", value), { immediate: true });

// A3-33: 0 is a valid, meaningful value ("always auto-confirm regardless of
// timing", tenancy/models.py) — Number(...) || 24 silently turned it into 24.
// Only null/undefined/blank/non-numeric fall back to the 24h default.
const normalizeAutoConfirmHours = (value) => {
  if (value === null || value === undefined || value === "") return 24;
  const n = Number(value);
  return Number.isFinite(n) ? n : 24;
};

const clearErrors = () => {
  Object.keys(errors).forEach((key) => delete errors[key]);
};
const clearError = (key) => {
  if (errors[key]) delete errors[key];
};

const load = async () => {
  try {
    const data = await profileApi.get();
    profileSnapshot.value = data || {};
    published.value = data?.is_menu_published === true;
    publishedAt.value = data?.published_at || null;
    form.is_open = data?.is_open !== false;
    form.is_menu_temporarily_disabled = data?.is_menu_temporarily_disabled === true;
    form.menu_disabled_note = data?.menu_disabled_note || "";
    form.receipt_message = data?.receipt_message || "";
    form.menu_theme = data?.menu_theme || "dark";
    form.sms_notifications_enabled = data?.sms_notifications_enabled === true;
    form.cod_enabled = data?.cod_enabled === true;
    form.cod_min_paid_orders = Number(data?.cod_min_paid_orders ?? 3) || 3;
    form.auto_confirm_reservations = data?.auto_confirm_reservations === true;
    form.auto_confirm_min_hours = normalizeAutoConfirmHours(data?.auto_confirm_min_hours);
    form.reservation_reminders_enabled = data?.reservation_reminders_enabled === true;
    form.menu_card_layout = data?.menu_card_layout || "row";
    form.delivery_enabled = data?.delivery_enabled === true;
    form.delivery_provider = data?.delivery_provider || "";
    form.own_rider_name = data?.own_rider_name || "";
    form.own_rider_phone = data?.own_rider_phone || "";
    form.account_required_pickup_delivery = data?.account_required_pickup_delivery === true;
    form.guest_cod_enabled = data?.guest_cod_enabled !== false;
    form.guest_cod_max_total = Number(data?.guest_cod_max_total ?? 300);
    form.delivery_fee = Number(data?.delivery_fee ?? 0);
    form.delivery_base_fee = Number(data?.delivery_base_fee ?? 0);
    form.delivery_per_km = Number(data?.delivery_per_km ?? 0);
    form.delivery_free_over = Number(data?.delivery_free_over ?? 0);
    form.delivery_radius_km = data?.delivery_radius_km ?? null;
    form.delivery_minimum_order = Number(data?.delivery_minimum_order ?? 0);
    form.delivery_zone_description = data?.delivery_zone_description || "";
    form.platform_delivery_enabled = Boolean(data?.platform_delivery_enabled);
    form.max_covers_per_slot = Number(data?.max_covers_per_slot ?? 0);
    form.slot_duration_minutes = Number(data?.slot_duration_minutes ?? 60) || 60;
    form.business_type = data?.business_type || "restaurant";
    form.directory_opt_in = Boolean(data?.directory_opt_in);
    form.cuisine_type = data?.cuisine_type || "";
    form.city = data?.city || "";
    form.lat = data?.lat ?? null;
    form.lng = data?.lng ?? null;
    form.price_tier = Number(data?.price_tier ?? 2) || 2;
    form.tags = Array.isArray(data?.tags) ? [...data.tags] : [];
    return data || {};
  } catch {
    toast.show(t("stepPublish.loadFailed"), "error");
    return null;
  }
};

// A3-45: accepts a profile already fetched by load() so the initial refresh
// does not issue a second profile GET. The Refresh button (no argument) and a
// failed load (null) still fetch fresh.
const refreshChecks = async (existingProfile = null) => {
  loadingChecks.value = true;
  try {
    const [profile, superCategories, categories, dishes] = await Promise.all([
      existingProfile ?? profileApi.get(),
      superCategoryApi.list(),
      categoryApi.list(),
      dishApi.list(),
    ]);
    profileSnapshot.value = profile || {};
    // The owner's lists include hidden rows (preview mode) — count only what a customer
    // would see, matching the server's publish gate (menu.visibility).
    const visible = countCustomerVisible({ superCategories, categories, dishes });
    categoriesCount.value = visible.categories;
    dishesCount.value = visible.dishes;
  } catch {
    toast.show(t("stepPublish.refreshChecksFailed"), "error");
  } finally {
    loadingChecks.value = false;
  }
};

const saveProfile = async (publishFlag = null) => {
  const current = await profileApi.get();
  const payload = {
    ...(current || {}),
    is_open: form.is_open,
    is_menu_temporarily_disabled: form.is_menu_temporarily_disabled,
    menu_disabled_note: form.menu_disabled_note,
    receipt_message: form.receipt_message,
    menu_theme: form.menu_theme,
    sms_notifications_enabled: form.sms_notifications_enabled,
    cod_enabled: Boolean(form.cod_enabled),
    cod_min_paid_orders: Math.max(1, Number(form.cod_min_paid_orders) || 3),
    auto_confirm_reservations: form.auto_confirm_reservations,
    auto_confirm_min_hours: normalizeAutoConfirmHours(form.auto_confirm_min_hours),
    reservation_reminders_enabled: form.reservation_reminders_enabled,
    menu_card_layout: form.menu_card_layout,
    business_type: form.business_type,
    delivery_enabled: form.delivery_enabled,
    delivery_provider: form.delivery_provider || "",
    own_rider_name: form.own_rider_name || "",
    own_rider_phone: form.own_rider_phone || "",
    account_required_pickup_delivery: Boolean(form.account_required_pickup_delivery),
    guest_cod_enabled: Boolean(form.guest_cod_enabled),
    guest_cod_max_total: Math.max(0, Number(form.guest_cod_max_total) || 0),
    delivery_fee: Number(form.delivery_fee) || 0,
    delivery_base_fee: Number(form.delivery_base_fee) || 0,
    delivery_per_km: Number(form.delivery_per_km) || 0,
    delivery_free_over: Number(form.delivery_free_over) || 0,
    delivery_radius_km:
      form.delivery_radius_km === null || form.delivery_radius_km === ""
        ? null
        : Number(form.delivery_radius_km),
    delivery_minimum_order: Number(form.delivery_minimum_order) || 0,
    delivery_zone_description: form.delivery_zone_description || "",
    platform_delivery_enabled: Boolean(form.platform_delivery_enabled),
    max_covers_per_slot: Number(form.max_covers_per_slot) || 0,
    slot_duration_minutes: Number(form.slot_duration_minutes) || 60,
  };
  if (publishFlag !== null) payload.is_menu_published = publishFlag;
  return profileApi.save(payload);
};

const saveStatus = async () => {
  savingStatus.value = true;
  clearErrors();
  try {
    const saved = await saveProfile(null);
    profileSnapshot.value = saved || {};
    form.is_open = saved?.is_open !== false;
    form.is_menu_temporarily_disabled = saved?.is_menu_temporarily_disabled === true;
    form.menu_disabled_note = saved?.menu_disabled_note || "";
    form.receipt_message = saved?.receipt_message || "";
    form.menu_theme = saved?.menu_theme || "dark";
    form.sms_notifications_enabled = saved?.sms_notifications_enabled === true;
    // A3-31: re-sync the COD fields too — saveProfile clamps a typed 0 to 3, so
    // without this the UI kept showing the pre-save 0 until reload.
    form.cod_enabled = saved?.cod_enabled === true;
    form.cod_min_paid_orders = Math.max(1, Number(saved?.cod_min_paid_orders ?? 3) || 3);
    form.auto_confirm_reservations = saved?.auto_confirm_reservations === true;
    form.auto_confirm_min_hours = normalizeAutoConfirmHours(saved?.auto_confirm_min_hours);
    form.reservation_reminders_enabled = saved?.reservation_reminders_enabled === true;
    form.menu_card_layout = saved?.menu_card_layout || "row";
    form.delivery_enabled = saved?.delivery_enabled === true;
    form.delivery_provider = saved?.delivery_provider || "";
    form.own_rider_name = saved?.own_rider_name || "";
    form.own_rider_phone = saved?.own_rider_phone || "";
    form.account_required_pickup_delivery = saved?.account_required_pickup_delivery === true;
    form.guest_cod_enabled = saved?.guest_cod_enabled !== false;
    form.guest_cod_max_total = Number(saved?.guest_cod_max_total ?? 300);
    form.delivery_fee = Number(saved?.delivery_fee ?? 0);
    form.delivery_base_fee = Number(saved?.delivery_base_fee ?? 0);
    form.delivery_per_km = Number(saved?.delivery_per_km ?? 0);
    form.delivery_free_over = Number(saved?.delivery_free_over ?? 0);
    form.delivery_radius_km = saved?.delivery_radius_km ?? null;
    form.delivery_minimum_order = Number(saved?.delivery_minimum_order ?? 0);
    form.delivery_zone_description = saved?.delivery_zone_description || "";
    form.platform_delivery_enabled = Boolean(saved?.platform_delivery_enabled);
    form.max_covers_per_slot = Number(saved?.max_covers_per_slot ?? 0);
    form.slot_duration_minutes = Number(saved?.slot_duration_minutes ?? 60) || 60;
    form.business_type = saved?.business_type || "restaurant";
    await tenant.fetchMeta();
    toast.show(t("stepPublish.statusSaved"), "success");
    return true;
  } catch (e) {
    Object.assign(errors, e?.fieldErrors || {});
    toast.show(e?.message || t("stepPublish.statusSaveFailed"), "error");
    return false;
  } finally {
    savingStatus.value = false;
  }
};

// Exposed so a parent (e.g. the onboarding Wizard's "Save & exit") can persist
// this step's edits before navigating away. saveStatus saves the whole step form
// (availability, settings, theme/layout fields) via saveProfile and returns a
// boolean so the caller knows whether leaving is safe.
defineExpose({ save: saveStatus, saveStatus });

const saveDirectory = async () => {
  savingDirectory.value = true;
  clearErrors();
  try {
    const saved = await profileApi.save({
      directory_opt_in: form.directory_opt_in,
      cuisine_type: form.cuisine_type.trim(),
      city: form.city.trim(),
      lat: form.lat || null,
      lng: form.lng || null,
      price_tier: form.price_tier,
      tags: form.tags,
    });
    form.directory_opt_in = Boolean(saved?.directory_opt_in);
    form.cuisine_type = saved?.cuisine_type || "";
    form.city = saved?.city || "";
    form.lat = saved?.lat ?? null;
    form.lng = saved?.lng ?? null;
    form.price_tier = Number(saved?.price_tier ?? 2) || 2;
    form.tags = Array.isArray(saved?.tags) ? [...saved.tags] : [];
    toast.show(t("stepPublish.directorySaved"), "success");
  } catch (e) {
    // A3-12: the server 400s the directory OFF->ON transition when city/coords
    // are missing — surface the field errors like saveStatus does instead of
    // swallowing them behind the generic toast.
    Object.assign(errors, e?.fieldErrors || {});
    toast.show(e?.message || t("stepPublish.directorySaveFailed"), "error");
  } finally {
    savingDirectory.value = false;
  }
};

const toggleTag = (tag) => {
  const idx = form.tags.indexOf(tag);
  if (idx >= 0) {
    form.tags.splice(idx, 1);
  } else {
    form.tags.push(tag);
  }
};

const useMyLocation = () => {
  if (!navigator.geolocation) {
    toast.show(t("stepPublish.locationUnavailable"), "error");
    return;
  }
  gettingLocation.value = true;
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      form.lat = Math.round(pos.coords.latitude * 10000) / 10000;
      form.lng = Math.round(pos.coords.longitude * 10000) / 10000;
      gettingLocation.value = false;
    },
    () => {
      gettingLocation.value = false;
      toast.show(t("stepPublish.locationDenied"), "error");
    },
    { timeout: 8000 }
  );
};

const saveTheme = async () => {
  savingTheme.value = true;
  try {
    // Partial save only (1 Jan): a get+spread full-profile PUT
    // revalidates every stored field, so a legacy/demo
    // delivery_provider value 400s a pure theme change. Same fix as
    // OwnerMenuProImport card apply (470870c2); profileApi.save keeps
    // a partial payload partial.
    const saved = await profileApi.save({ menu_theme: form.menu_theme });
    form.menu_theme = saved?.menu_theme || "dark";
    await tenant.fetchMeta();
    toast.show(t("stepPublish.themeSaved"), "success");
  } catch (e) {
    toast.show(e?.message || t("stepPublish.themeSaveFailed"), "error");
  } finally {
    savingTheme.value = false;
  }
};

const saveCardLayout = async () => {
  savingTheme.value = true;  // reuse the loading flag
  try {
    // Partial save only -- see saveTheme above.
    const saved = await profileApi.save({ menu_card_layout: form.menu_card_layout });
    form.menu_card_layout = saved?.menu_card_layout || "row";
    await tenant.fetchMeta();
    toast.show(t("stepPublish.cardLayoutSaved"), "success");
  } catch (e) {
    toast.show(e?.message || t("stepPublish.cardLayoutSaveFailed"), "error");
  } finally {
    savingTheme.value = false;
  }
};

const publish = async () => {
  publishing.value = true;
  clearErrors();
  try {
    const saved = await saveProfile(true);
    profileSnapshot.value = saved || {};
    published.value = saved?.is_menu_published === true;
    publishedAt.value = saved?.published_at || null;
    form.is_open = saved?.is_open !== false;
    form.is_menu_temporarily_disabled = saved?.is_menu_temporarily_disabled === true;
    form.menu_disabled_note = saved?.menu_disabled_note || "";
    form.receipt_message = saved?.receipt_message || "";
    form.menu_theme = saved?.menu_theme || "dark";
    form.sms_notifications_enabled = saved?.sms_notifications_enabled === true;
    // A3-31: re-sync the COD fields too — saveProfile clamps a typed 0 to 3, so
    // without this the UI kept showing the pre-save 0 until reload.
    form.cod_enabled = saved?.cod_enabled === true;
    form.cod_min_paid_orders = Math.max(1, Number(saved?.cod_min_paid_orders ?? 3) || 3);
    form.auto_confirm_reservations = saved?.auto_confirm_reservations === true;
    form.auto_confirm_min_hours = normalizeAutoConfirmHours(saved?.auto_confirm_min_hours);
    form.reservation_reminders_enabled = saved?.reservation_reminders_enabled === true;
    form.menu_card_layout = saved?.menu_card_layout || "row";
    form.delivery_enabled = saved?.delivery_enabled === true;
    form.delivery_provider = saved?.delivery_provider || "";
    form.own_rider_name = saved?.own_rider_name || "";
    form.own_rider_phone = saved?.own_rider_phone || "";
    form.account_required_pickup_delivery = saved?.account_required_pickup_delivery === true;
    form.guest_cod_enabled = saved?.guest_cod_enabled !== false;
    form.guest_cod_max_total = Number(saved?.guest_cod_max_total ?? 300);
    form.delivery_fee = Number(saved?.delivery_fee ?? 0);
    form.delivery_base_fee = Number(saved?.delivery_base_fee ?? 0);
    form.delivery_per_km = Number(saved?.delivery_per_km ?? 0);
    form.delivery_free_over = Number(saved?.delivery_free_over ?? 0);
    form.delivery_radius_km = saved?.delivery_radius_km ?? null;
    form.delivery_minimum_order = Number(saved?.delivery_minimum_order ?? 0);
    form.delivery_zone_description = saved?.delivery_zone_description || "";
    form.platform_delivery_enabled = Boolean(saved?.platform_delivery_enabled);
    form.max_covers_per_slot = Number(saved?.max_covers_per_slot ?? 0);
    form.slot_duration_minutes = Number(saved?.slot_duration_minutes ?? 60) || 60;
    form.business_type = saved?.business_type || "restaurant";
    await tenant.fetchMeta();
    trackEvent("owner_publish", {
      source: "owner_wizard",
      metadata: {
        categories_count: categoriesCount.value,
        dishes_count: dishesCount.value,
      },
    });
    emit("publish");
    toast.show(t("stepPublish.publishedSuccess"), "success");
  } catch (e) {
    Object.assign(errors, e?.fieldErrors || {});
    toast.show(e?.message || t("stepPublish.publishFailed"), "error");
  } finally {
    publishing.value = false;
  }
};

// True unpublish (menu-owner panel, 16 Dec): takes the public menu offline
// until the owner publishes again. Distinct from the temporary-disable
// toggle below, which keeps the published state + shows a note.
const unpublish = async () => {
  publishing.value = true;
  clearErrors();
  try {
    const saved = await saveProfile(false);
    profileSnapshot.value = saved || {};
    published.value = saved?.is_menu_published === true;
    publishedAt.value = saved?.published_at || null;
    confirmingUnpublish.value = false;
    await tenant.fetchMeta();
    toast.show(t("stepPublish.unpublishedSuccess"), "success");
  } catch (e) {
    Object.assign(errors, e?.fieldErrors || {});
    toast.show(e?.message || t("stepPublish.unpublishFailed"), "error");
  } finally {
    publishing.value = false;
  }
};

const copyMenuUrl = async () => {
  try {
    await navigator.clipboard.writeText(menuUrl.value);
    toast.show(t("stepPublish.menuCopied"), "success");
  } catch {
    toast.show(t("stepPublish.copyFailed"), "error");
  }
};

onMounted(async () => {
  const profile = await load();
  await refreshChecks(profile);
});
</script>
