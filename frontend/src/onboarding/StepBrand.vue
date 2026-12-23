<template>
  <div class="space-y-4">
    <div v-if="!props.standalone" class="ui-panel space-y-3 p-5 ui-reveal">
      <h2 class="text-xl font-semibold text-white">{{ t("stepBrand.title") }}</h2>
      <p class="ui-subtle">{{ introText }}</p>
      <div
        v-if="isBrowseOnlyPlan"
        class="flex items-start gap-2 rounded-xl border border-sky-500/40 bg-sky-500/10 p-3 text-xs text-sky-100"
      >
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="currentColor" class="mt-0.5 h-4 w-4 shrink-0 text-sky-400"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a.75.75 0 000 1.5h.253a.25.25 0 01.244.304l-.459 2.066A1.75 1.75 0 0010.747 15H11a.75.75 0 000-1.5h-.253a.25.25 0 01-.244-.304l.459-2.066A1.75 1.75 0 009.253 9H9z" clip-rule="evenodd"/></svg>
        <span>{{ t("stepBrand.warning") }}</span>
      </div>
    </div>

    <!-- Business type — chosen first so tables/dine-in/waiter/kitchen gating and
         the catalog vocabulary adapt across every later step. -->
    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '28ms' }">
      <div class="space-y-1.5">
        <label for="sb-business-type" class="block text-lg font-semibold text-white">{{ t("stepPublish.businessTypeLabel") }}</label>
        <p class="ui-subtle text-sm">{{ t("stepPublish.businessTypeHint") }}</p>
        <select id="sb-business-type" v-model="form.business_type" class="w-full ui-input">
          <option value="restaurant">{{ t("stepPublish.businessTypeRestaurant") }}</option>
          <option value="cafe">{{ t("stepPublish.businessTypeCafe") }}</option>
          <option value="bakery">{{ t("stepPublish.businessTypeBakery") }}</option>
          <option value="grocery">{{ t("stepPublish.businessTypeGrocery") }}</option>
          <option value="retail">{{ t("stepPublish.businessTypeRetail") }}</option>
          <option value="pharmacy">{{ t("stepPublish.businessTypePharmacy") }}</option>
          <option value="other">{{ t("stepPublish.businessTypeOther") }}</option>
        </select>
        <p
          v-if="form.business_type === 'pharmacy'"
          class="rounded-xl border border-sky-500/30 bg-sky-500/10 px-3 py-2 text-[11px] leading-relaxed text-sky-100"
        >
          {{ t("stepPublish.pharmacyParapharmacieHint") }}
        </p>
      </div>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '56ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ props.standalone ? t("common.profile") : t("stepBrand.title") }}</p>
        <h3 class="text-lg font-semibold text-white">{{ t("ownerProfileSections.brandContact") }}</h3>
      </div>

      <div class="grid gap-3 sm:grid-cols-2">
        <!-- Tagline -->
        <div class="space-y-1 text-sm text-slate-200">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span id="step-brand-tagline-label">{{ t("stepBrand.tagline") }}</span>
            <div class="flex flex-wrap gap-1">
              <button
                v-for="localeCode in contentLocaleCodes"
                :key="`tagline-${localeCode}`"
                type="button"
                class="rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
                :class="fieldLocales.tagline === localeCode ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                :aria-pressed="fieldLocales.tagline === localeCode"
                :aria-label="`${localeChipLabel(localeCode)} — ${t('stepBrand.tagline')}`"
                @click="fieldLocales.tagline = localeCode"
              >
                {{ localeChipLabel(localeCode) }}
              </button>
              <button
                v-if="fieldLocales.tagline !== defaultContentLocale && localizedFieldValue('tagline', defaultContentLocale)"
                type="button"
                class="rounded-full border border-sky-700/60 px-2.5 py-1 text-[11px] font-semibold text-sky-300 transition-colors hover:border-sky-500 hover:text-sky-200 disabled:opacity-50"
                :disabled="translating['tagline']"
                :aria-label="`${t('common.translate')} ${t('stepBrand.tagline')}`"
                @click="runTranslate('tagline', 'tagline', fieldLocales.tagline)"
              >
                {{ translating["tagline"] ? t("common.translating") : t("common.translate") }}
              </button>
            </div>
          </div>
          <input
            type="text"
            :value="localizedFieldValue('tagline', fieldLocales.tagline)"
            :class="inputClass('tagline')"
            aria-labelledby="step-brand-tagline-label"
            :aria-invalid="fieldError('tagline') ? 'true' : undefined"
            :aria-describedby="fieldError('tagline') ? 'step-brand-tagline-error' : undefined"
            @input="onLocalizedFieldInput('tagline', fieldLocales.tagline, $event.target.value)"
          />
          <p v-show="fieldError('tagline')" id="step-brand-tagline-error" role="alert" class="text-xs text-red-300">{{ fieldError("tagline") }}</p>
        </div>

        <label class="space-y-1 text-sm text-slate-200">
          {{ t("stepBrand.phone") }}
          <input v-model="form.phone" type="tel" inputmode="tel" autocomplete="tel" :class="inputClass('phone')" :aria-invalid="fieldError('phone') ? 'true' : undefined" :aria-describedby="fieldError('phone') ? 'step-brand-phone-error' : undefined" @input="clearField('phone')" />
          <p v-if="fieldError('phone')" id="step-brand-phone-error" role="alert" class="text-xs text-red-300">{{ fieldError("phone") }}</p>
        </label>
        <label class="space-y-1 text-sm text-slate-200">
          {{ whatsappLabel }}
          <input v-model="form.whatsapp" type="tel" inputmode="tel" autocomplete="tel" :class="inputClass('whatsapp')" :aria-invalid="fieldError('whatsapp') ? 'true' : undefined" :aria-describedby="fieldError('whatsapp') ? 'step-brand-whatsapp-error' : undefined" @input="clearField('whatsapp')" />
          <p v-if="fieldError('whatsapp')" id="step-brand-whatsapp-error" role="alert" class="text-xs text-red-300">{{ fieldError("whatsapp") }}</p>
          <p v-if="isBrowseOnlyPlan" class="text-xs text-slate-500">{{ t("stepBrand.whatsappHint") }}</p>
        </label>
        <!-- Delivery pricing is platform-managed (read-only on the owner ProfileSerializer),
             so there is no fee to set here — a read-only note instead of an input that
             "saved" but never applied. -->
        <div class="space-y-1 text-sm text-slate-200">
          <span>{{ t("stepBrand.deliveryFee") }}</span>
          <p class="rounded-xl border border-slate-800 bg-slate-900/40 px-3 py-2.5 text-[11px] leading-relaxed text-slate-400">
            {{ t("stepPublish.deliveryPricingAdminNote") }}
          </p>
        </div>
        <div class="grid grid-cols-[1fr_auto] gap-3">
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("stepBrand.vatRate") }}
            <div class="relative">
              <input
                v-model="form.vat_rate"
                type="number"
                min="0"
                max="100"
                step="0.01"
                :class="inputClass('vat_rate') + ' pe-10'"
                :aria-invalid="fieldError('vat_rate') ? 'true' : undefined"
                :aria-describedby="fieldError('vat_rate') ? 'step-brand-vat-rate-error' : undefined"
                @input="clearField('vat_rate')"
              />
              <span class="pointer-events-none absolute end-3 top-1/2 -translate-y-1/2 text-xs text-slate-500">%</span>
            </div>
            <p class="text-xs text-slate-500">{{ t("stepBrand.vatRateHint") }}</p>
            <p v-if="fieldError('vat_rate')" id="step-brand-vat-rate-error" role="alert" class="text-xs text-red-300">{{ fieldError("vat_rate") }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("stepBrand.vatLabel") }}
            <input
              v-model="form.vat_label"
              type="text"
              maxlength="20"
              :placeholder="t('stepBrand.vatLabelPlaceholder')"
              :class="inputClass('vat_label') + ' w-24'"
              :aria-invalid="fieldError('vat_label') ? 'true' : undefined"
              :aria-describedby="fieldError('vat_label') ? 'step-brand-vat-label-error' : undefined"
            />
            <p v-if="fieldError('vat_label')" id="step-brand-vat-label-error" role="alert" class="text-xs text-red-300">{{ fieldError("vat_label") }}</p>
          </label>
        </div>

        <!-- Moroccan fiscal identity printed on the facture (ICE/RC/IF/patente).
             Optional: menu-only tenants that never issue receipts leave blank. -->
        <fieldset class="space-y-3 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
          <legend class="px-1 text-xs font-semibold text-slate-300">{{ t("thermal.fiscalIdentity") }}</legend>
          <p class="text-[11px] leading-relaxed text-slate-500">{{ t("thermal.fiscalIdentityHint") }}</p>
          <label class="block space-y-1 text-sm text-slate-200">
            {{ t("thermal.legalName") }}
            <input v-model="form.legal_name" type="text" maxlength="200" :class="inputClass('legal_name')" :aria-invalid="fieldError('legal_name') ? 'true' : undefined" @input="clearField('legal_name')" />
            <p v-if="fieldError('legal_name')" role="alert" class="text-xs text-red-300">{{ fieldError("legal_name") }}</p>
          </label>
          <div class="grid grid-cols-2 gap-3">
            <label class="space-y-1 text-sm text-slate-200">
              ICE
              <input v-model="form.ice" type="text" inputmode="numeric" maxlength="15" placeholder="123456789012345" :class="inputClass('ice')" :aria-invalid="fieldError('ice') ? 'true' : undefined" @input="clearField('ice')" />
              <p class="text-[11px] text-slate-500">{{ t("thermal.iceHint") }}</p>
              <p v-if="fieldError('ice')" role="alert" class="text-xs text-red-300">{{ fieldError("ice") }}</p>
            </label>
            <label class="space-y-1 text-sm text-slate-200">
              RC
              <input v-model="form.rc_number" type="text" maxlength="40" :class="inputClass('rc_number')" @input="clearField('rc_number')" />
            </label>
            <label class="space-y-1 text-sm text-slate-200">
              IF
              <input v-model="form.if_number" type="text" maxlength="40" :class="inputClass('if_number')" @input="clearField('if_number')" />
            </label>
            <label class="space-y-1 text-sm text-slate-200">
              {{ t("thermal.patente") }}
              <input v-model="form.patente_number" type="text" maxlength="40" :class="inputClass('patente_number')" @input="clearField('patente_number')" />
            </label>
          </div>
        </fieldset>

        <!-- Address -->
        <div class="space-y-1 text-sm text-slate-200">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span id="step-brand-address-label">{{ t("common.address") }}</span>
            <div class="flex flex-wrap gap-1">
              <button
                v-for="localeCode in contentLocaleCodes"
                :key="`address-${localeCode}`"
                type="button"
                class="rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
                :class="fieldLocales.address === localeCode ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                :aria-pressed="fieldLocales.address === localeCode"
                :aria-label="`${localeChipLabel(localeCode)} — ${t('common.address')}`"
                @click="fieldLocales.address = localeCode"
              >
                {{ localeChipLabel(localeCode) }}
              </button>
              <button
                v-if="fieldLocales.address !== defaultContentLocale && localizedFieldValue('address', defaultContentLocale)"
                type="button"
                class="rounded-full border border-sky-700/60 px-2.5 py-1 text-[11px] font-semibold text-sky-300 transition-colors hover:border-sky-500 hover:text-sky-200 disabled:opacity-50"
                :disabled="translating['address']"
                :aria-label="`${t('common.translate')} ${t('common.address')}`"
                @click="runTranslate('address', 'address', fieldLocales.address)"
              >
                {{ translating["address"] ? t("common.translating") : t("common.translate") }}
              </button>
            </div>
          </div>
          <input
            type="text"
            :value="localizedFieldValue('address', fieldLocales.address)"
            :class="inputClass('address')"
            aria-labelledby="step-brand-address-label"
            :aria-invalid="fieldError('address') ? 'true' : undefined"
            :aria-describedby="fieldError('address') ? 'step-brand-address-error' : undefined"
            @input="onLocalizedFieldInput('address', fieldLocales.address, $event.target.value)"
          />
          <p v-show="fieldError('address')" id="step-brand-address-error" role="alert" class="text-xs text-red-300">{{ fieldError("address") }}</p>
        </div>
      </div>

      <!-- Description (full-width, spans both columns) -->
      <div class="space-y-1 text-sm text-slate-200">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span id="step-brand-description-label">{{ t("common.description") }}</span>
          <div class="flex flex-wrap gap-1">
            <button
              v-for="localeCode in contentLocaleCodes"
              :key="`description-${localeCode}`"
              type="button"
              class="rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
              :class="fieldLocales.description === localeCode ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
              :aria-pressed="fieldLocales.description === localeCode"
              :aria-label="`${localeChipLabel(localeCode)} — ${t('common.description')}`"
              @click="fieldLocales.description = localeCode"
            >
              {{ localeChipLabel(localeCode) }}
            </button>
            <button
              v-if="fieldLocales.description !== defaultContentLocale && localizedFieldValue('description', defaultContentLocale)"
              type="button"
              class="rounded-full border border-sky-700/60 px-2.5 py-1 text-[11px] font-semibold text-sky-300 transition-colors hover:border-sky-500 hover:text-sky-200 disabled:opacity-50"
              :disabled="translating['description']"
              :aria-label="`${t('common.translate')} ${t('common.description')}`"
              @click="runTranslate('description', 'description', fieldLocales.description)"
            >
              {{ translating["description"] ? t("common.translating") : t("common.translate") }}
            </button>
          </div>
        </div>
        <textarea
          :value="localizedFieldValue('description', fieldLocales.description)"
          rows="3"
          :class="inputClass('description')"
          aria-labelledby="step-brand-description-label"
          :aria-invalid="fieldError('description') ? 'true' : undefined"
          :aria-describedby="fieldError('description') ? 'step-brand-description-error' : undefined"
          @input="onLocalizedFieldInput('description', fieldLocales.description, $event.target.value)"
        ></textarea>
        <p v-show="fieldError('description')" id="step-brand-description-error" role="alert" class="text-xs text-red-300">{{ fieldError("description") }}</p>
      </div>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '84ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepBrand.businessHours") }}</p>
        <h3 class="text-lg font-semibold text-white">{{ t("ownerProfileSections.operations") }}</h3>
      </div>

      <div class="space-y-3 text-sm text-slate-200">
        <div class="flex flex-wrap gap-2">
          <span class="ui-chip tabular-nums">
            {{ t("common.open") }} {{ openBusinessDaysCount }}/7
          </span>
          <span
            v-if="businessHoursPreview"
            class="ui-chip-strong truncate max-w-xs"
          >
            {{ businessHoursPreview }}
          </span>
        </div>

        <div class="space-y-2 rounded-2xl border border-slate-800 bg-slate-950/55 p-3">
          <!-- Convenience: replicate the first open day's hours across the week so
               the owner sets one day, then applies it to all seven in one tap. -->
          <div class="flex justify-end">
            <button
              type="button"
              class="ui-btn-outline ui-touch-target ui-press px-3 py-1.5 text-xs disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!firstConfiguredDayKey"
              @click="copyHoursToAllDays"
            >
              {{ t("stepBrand.copyHoursToAll") }}
            </button>
          </div>
          <div
            v-for="day in weekdayOptions"
            :key="day.key"
            class="rounded-2xl border border-slate-800/90 bg-slate-950/35 px-3 py-3"
          >
            <div class="grid gap-3 sm:grid-cols-[7rem_minmax(0,1fr)_auto] sm:items-center">
              <div class="space-y-0.5">
                <p class="font-medium text-slate-100">{{ day.label }}</p>
                <p class="text-xs text-slate-500">
                  {{ form.business_hours_schedule[day.key].enabled ? t("stepBrand.openLabel") : t("stepBrand.closedAllDay") }}
                </p>
              </div>

              <div v-if="form.business_hours_schedule[day.key].enabled" class="grid gap-2 sm:grid-cols-2">
                <label class="space-y-1 text-[11px] text-slate-400">
                  <span>{{ t("stepBrand.opensAt") }}</span>
                  <input
                    v-model="form.business_hours_schedule[day.key].open"
                    type="time"
                    class="ui-input text-sm"
                    @input="markBusinessHoursEdited"
                  />
                </label>
                <label class="space-y-1 text-[11px] text-slate-400">
                  <span>{{ t("stepBrand.closesAt") }}</span>
                  <input
                    v-model="form.business_hours_schedule[day.key].close"
                    type="time"
                    class="ui-input text-sm"
                    @input="markBusinessHoursEdited"
                  />
                </label>
              </div>

              <div
                v-else
                class="rounded-xl border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs text-slate-500 sm:text-end"
              >
                {{ t("stepBrand.closedAllDay") }}
              </div>

              <button
                type="button"
                role="switch"
                :aria-checked="form.business_hours_schedule[day.key].enabled"
                :aria-label="form.business_hours_schedule[day.key].enabled ? `${t('stepBrand.openLabel')} — ${day.label}` : `${t('common.closed')} — ${day.label}`"
                class="ui-touch-target justify-self-start rounded-full border px-3 text-[11px] font-semibold transition-colors sm:justify-self-end"
                :class="form.business_hours_schedule[day.key].enabled ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-200' : 'border-slate-700 bg-slate-900 text-slate-300'"
                @click="toggleBusinessHoursDay(day.key)"
              >
                {{ form.business_hours_schedule[day.key].enabled ? t("common.open") : t("common.closed") }}
              </button>
            </div>
          </div>
        </div>

        <div v-if="!hasStructuredBusinessHours && localizedFieldValue('business_hours', defaultContentLocale)" class="rounded-2xl border border-slate-800 bg-slate-950/45 px-3 py-2 text-xs text-slate-400">
          {{ t("stepBrand.businessHoursLegacyNotice") }}
        </div>
        <p v-if="fieldError('business_hours')" id="step-brand-business-hours-error" role="alert" class="text-xs text-red-300">{{ fieldError("business_hours") }}</p>
        <p v-if="fieldError('business_hours_schedule')" id="step-brand-business-hours-schedule-error" role="alert" class="text-xs text-red-300">{{ fieldError("business_hours_schedule") }}</p>

        <label class="block space-y-1 text-xs font-medium text-slate-400">
          {{ t("stepBrand.timezoneLabel") }}
          <input
            v-model="form.timezone"
            type="text"
            list="step-brand-timezone-list"
            :placeholder="t('stepBrand.timezoneDefault')"
            :class="inputClass('timezone')"
            :aria-invalid="fieldError('timezone') ? 'true' : undefined"
            :aria-describedby="fieldError('timezone') ? 'step-brand-timezone-error' : undefined"
            @input="clearField('timezone')"
          />
          <datalist id="step-brand-timezone-list">
            <option v-for="tz in TIMEZONE_OPTIONS" :key="tz" :value="tz">{{ tz }}</option>
          </datalist>
          <p class="text-[11px] text-slate-500">{{ t("stepBrand.timezoneHint") }}</p>
          <p class="text-[11px] text-slate-500">{{ t("stepBrand.timezoneCustomHint") }}</p>
          <p v-if="fieldError('timezone')" id="step-brand-timezone-error" role="alert" class="text-xs text-red-300">{{ fieldError("timezone") }}</p>
        </label>

        <!-- Service-day cutover hour (OPS-2 Contract A) -->
        <label class="block space-y-1 text-xs font-medium text-slate-400" for="step-brand-cutover-hour">
          {{ t("stepBrand.cutoverHourLabel") }}
          <select
            id="step-brand-cutover-hour"
            v-model.number="form.service_day_cutover_hour"
            :class="inputClass('service_day_cutover_hour')"
          >
            <option v-for="h in 12" :key="h - 1" :value="h - 1">
              {{ h === 1 ? t("stepBrand.cutoverHourMidnight") : `${h - 1}:00 (${t('stepBrand.cutoverHourOclock', { h: h - 1 })})`  }}
            </option>
          </select>
          <p class="text-[11px] text-slate-500">{{ t("stepBrand.cutoverHourHint") }}</p>
          <p v-if="fieldError('service_day_cutover_hour')" role="alert" class="text-xs text-red-300">{{ fieldError("service_day_cutover_hour") }}</p>
        </label>
      </div>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '112ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("ownerProfileSections.links") }}</p>
        <h3 class="text-lg font-semibold text-white">{{ t("ownerProfileSections.discovery") }}</h3>
      </div>

      <div class="grid gap-3 sm:grid-cols-2">
        <label class="space-y-1 text-sm text-slate-200">
          {{ t("stepBrand.googleMapsUrl") }}
          <input v-model="form.google_maps_url" type="url" inputmode="url" :class="inputClass('google_maps_url')" :aria-invalid="fieldError('google_maps_url') ? 'true' : undefined" :aria-describedby="fieldError('google_maps_url') ? 'step-brand-maps-error' : undefined" @input="clearField('google_maps_url')" />
          <p v-if="fieldError('google_maps_url')" id="step-brand-maps-error" role="alert" class="text-xs text-red-300">{{ fieldError("google_maps_url") }}</p>
        </label>

        <!-- Map location → coordinates used for delivery distance pricing -->
        <div class="space-y-2 rounded-2xl border border-slate-800 bg-slate-950/40 p-3 sm:col-span-2">
          <p class="text-sm font-medium text-slate-100">{{ t("stepBrand.locationTitle") }}</p>
          <p class="text-xs text-slate-500">{{ t("stepBrand.locationHint") }}</p>
          <div class="flex flex-wrap gap-2">
            <button type="button" class="ui-btn-outline ui-press px-3 py-1.5 text-xs" @click="locationFromMapsUrl">
              {{ t("stepBrand.locationFromUrl") }}
            </button>
            <button type="button" class="ui-btn-outline ui-press px-3 py-1.5 text-xs" :disabled="locating" @click="useCurrentLocation">
              {{ locating ? t("stepBrand.locating") : t("stepBrand.locationUseCurrent") }}
            </button>
            <button
              v-if="form.lat != null || form.lng != null"
              type="button"
              class="ui-btn-outline ui-press px-3 py-1.5 text-xs text-red-200"
              @click="clearLocation"
            >
              {{ t("common.clear") }}
            </button>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <label class="space-y-1 text-xs text-slate-400">
              {{ t("stepBrand.latitude") }}
              <input v-model.number="form.lat" type="number" step="any" inputmode="decimal" :class="inputClass('lat')" :aria-invalid="fieldError('lat') ? 'true' : undefined" :aria-describedby="fieldError('lat') ? 'step-brand-lat-error' : undefined" @input="clearField('lat')" />
              <p v-if="fieldError('lat')" id="step-brand-lat-error" role="alert" class="text-xs text-red-300">{{ fieldError("lat") }}</p>
            </label>
            <label class="space-y-1 text-xs text-slate-400">
              {{ t("stepBrand.longitude") }}
              <input v-model.number="form.lng" type="number" step="any" inputmode="decimal" :class="inputClass('lng')" :aria-invalid="fieldError('lng') ? 'true' : undefined" :aria-describedby="fieldError('lng') ? 'step-brand-lng-error' : undefined" @input="clearField('lng')" />
              <p v-if="fieldError('lng')" id="step-brand-lng-error" role="alert" class="text-xs text-red-300">{{ fieldError("lng") }}</p>
            </label>
          </div>
          <p
            v-if="locationMsg"
            class="text-xs"
            :class="form.lat != null && form.lng != null ? 'text-emerald-300' : 'text-amber-300'"
          >
            {{ locationMsg }}
          </p>
        </div>
        <label class="space-y-1 text-sm text-slate-200">
          {{ t("stepBrand.reservationUrl") }}
          <input
            v-model="form.reservation_url"
            type="url"
            inputmode="url"
            :class="inputClass('reservation_url')"
            placeholder="https://..."
            :aria-invalid="fieldError('reservation_url') ? 'true' : undefined"
            :aria-describedby="fieldError('reservation_url') ? 'step-brand-reservation-error' : undefined"
            @input="clearField('reservation_url')"
          />
          <p v-if="fieldError('reservation_url')" id="step-brand-reservation-error" role="alert" class="text-xs text-red-300">{{ fieldError("reservation_url") }}</p>
        </label>
        <label class="space-y-1 text-sm text-slate-200">
          {{ t("stepBrand.facebookUrl") }}
          <input v-model="form.facebook_url" type="url" inputmode="url" :class="inputClass('facebook_url')" :aria-invalid="fieldError('facebook_url') ? 'true' : undefined" :aria-describedby="fieldError('facebook_url') ? 'step-brand-facebook-error' : undefined" @input="clearField('facebook_url')" />
          <p v-if="fieldError('facebook_url')" id="step-brand-facebook-error" role="alert" class="text-xs text-red-300">{{ fieldError("facebook_url") }}</p>
        </label>
        <label class="space-y-1 text-sm text-slate-200">
          {{ t("stepBrand.instagramUrl") }}
          <input v-model="form.instagram_url" type="url" inputmode="url" :class="inputClass('instagram_url')" :aria-invalid="fieldError('instagram_url') ? 'true' : undefined" :aria-describedby="fieldError('instagram_url') ? 'step-brand-instagram-error' : undefined" @input="clearField('instagram_url')" />
          <p v-if="fieldError('instagram_url')" id="step-brand-instagram-error" role="alert" class="text-xs text-red-300">{{ fieldError("instagram_url") }}</p>
        </label>
        <label class="space-y-1 text-sm text-slate-200">
          {{ t("stepBrand.tiktokUrl") }}
          <input v-model="form.tiktok_url" type="url" inputmode="url" :class="inputClass('tiktok_url')" :aria-invalid="fieldError('tiktok_url') ? 'true' : undefined" :aria-describedby="fieldError('tiktok_url') ? 'step-brand-tiktok-error' : undefined" @input="clearField('tiktok_url')" />
          <p v-if="fieldError('tiktok_url')" id="step-brand-tiktok-error" role="alert" class="text-xs text-red-300">{{ fieldError("tiktok_url") }}</p>
        </label>
        <label class="space-y-1 text-sm text-slate-200">
          {{ t("stepBrand.defaultLanguage") }}
          <select v-model="form.language" :class="inputClass('language')" :aria-invalid="fieldError('language') ? 'true' : undefined" :aria-describedby="fieldError('language') ? 'step-brand-language-error' : undefined" @change="onLanguageChange">
            <option v-for="option in localeOptions" :key="option.code" :value="option.code">
              {{ option.label }}
            </option>
          </select>
          <p class="text-xs text-slate-500">{{ t("stepBrand.defaultLanguageHint") }}</p>
          <p v-if="fieldError('language')" id="step-brand-language-error" role="alert" class="text-xs text-red-300">{{ fieldError("language") }}</p>
        </label>
      </div>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '140ms' }">
      <div v-if="fieldError('non_field_errors')" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-sm text-red-300">{{ fieldError("non_field_errors") }}</p>
      </div>

      <div class="flex flex-wrap items-center gap-3">
        <button type="button" class="ui-btn-primary px-4 py-2" :disabled="saving || !profileLoaded" @click="saveAndNext">
          {{ saving ? t("common.saving") : props.standalone ? t("common.save") : t("common.saveAndNext") }}
        </button>
        <button v-if="loadFailed" type="button" class="ui-btn-outline px-4 py-2" @click="load">{{ t("common.retry") }}</button>
        <button v-if="!props.standalone" type="button" class="ui-btn-outline px-4 py-2" @click="$emit('back')">{{ t("common.previous") }}</button>
        <p aria-live="polite" aria-atomic="true" class="text-sm text-slate-400">{{ status }}</p>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import {
  buildBusinessHoursSummaries,
  createEmptyBusinessHoursSchedule,
  hasEnabledBusinessHours,
  normalizeBusinessHoursSchedule,
  WEEKDAY_KEYS,
} from "../lib/businessHours";
import { useI18n } from "../composables/useI18n";
import { useTranslate } from "../composables/useTranslate";
import { LOCALE_OPTIONS, normalizeLocale } from "../i18n/config";
import { profileApi } from "../lib/onboardingApi";
import { useLocaleStore } from "../stores/locale";
import { useTenantStore } from "../stores/tenant";
import { useToastStore } from "../stores/toast";

const props = defineProps({
  standalone: {
    type: Boolean,
    default: false,
  },
});

// Curated IANA timezones offered as quick picks in the timezone datalist
// (A3-41); the owner may type any other IANA zone, validated via Intl.
const TIMEZONE_OPTIONS = [
  "Africa/Casablanca", "UTC", "Europe/Paris", "Europe/Madrid", "Europe/London",
  "Africa/Cairo", "Africa/Tunis", "Africa/Algiers", "Asia/Dubai", "America/New_York",
];

const form = reactive({
  tagline: "",
  tagline_i18n: {},
  description: "",
  description_i18n: {},
  business_hours: "",
  business_hours_i18n: {},
  business_hours_schedule: createEmptyBusinessHoursSchedule(),
  timezone: "",
  phone: "",
  whatsapp: "",
  vat_rate: "0",
  vat_label: "",
  legal_name: "",
  ice: "",
  rc_number: "",
  if_number: "",
  patente_number: "",
  address: "",
  address_i18n: {},
  google_maps_url: "",
  lat: null,
  lng: null,
  reservation_url: "",
  facebook_url: "",
  instagram_url: "",
  tiktok_url: "",
  language: "en",
  service_day_cutover_hour: 0,
  // Business vertical — chosen up front so downstream steps (categories, dishes,
  // publish) and the owner surfaces adapt their vocabulary/feature gating from
  // the start. Persisted with the rest of the profile via saveAndNext.
  business_type: "restaurant",
});
const saving = ref(false);
// A3-01: the profile GET runs on mount; until it succeeds the form still holds
// its empty defaults, so Save stays disabled — saving now would PUT those
// defaults over the stored tagline / description / address / hours / socials.
const profileLoaded = ref(false);
const loadFailed = ref(false);
const status = ref("");
const errors = ref({});
const tenant = useTenantStore();
const locale = useLocaleStore();
const toast = useToastStore();
const emit = defineEmits(["next", "back"]);
const { localeOptions, t } = useI18n();
const { translating, translateError, translateField } = useTranslate();

const runTranslate = async (fieldKey, formField, targetLocale) => {
  const sourceText = localizedFieldValue(formField, defaultContentLocale.value);
  if (!sourceText.trim()) return;
  const result = await translateField(fieldKey, sourceText, targetLocale, defaultContentLocale.value);
  if (result) {
    onLocalizedFieldInput(formField, targetLocale, result);
  } else if (translateError.value === "notConfigured") {
    toast.show(t("common.translateErrorNotConfigured"), "error");
  } else if (translateError.value) {
    toast.show(t("common.translateErrorGeneric"), "error");
  }
};

const canWhatsappOrder = computed(() => tenant.entitlements?.can_whatsapp_order === true);
const isBrowseOnlyPlan = computed(() => tenant.isBrowseOnlyPlan === true);
const introText = computed(() =>
  isBrowseOnlyPlan.value
    ? t("stepBrand.introBrowseOnly")
    : t("stepBrand.introDefault")
);
const whatsappLabel = computed(() => (canWhatsappOrder.value ? t("stepBrand.whatsappOrdering") : t("stepBrand.whatsappContact")));
const maxTranslationLocales = computed(() =>
  Math.max(0, Number(tenant.entitlements?.max_languages || 1) - 1)
);
const defaultContentLocale = computed(() => normalizeLocale(form.language || "en"));
const contentLocaleCodes = computed(() => {
  const fallback = defaultContentLocale.value;
  const secondary = LOCALE_OPTIONS.filter((option) => option.code !== fallback)
    .slice(0, maxTranslationLocales.value)
    .map((option) => option.code);
  return [fallback, ...secondary];
});
const fieldLocales = reactive({
  tagline: defaultContentLocale.value,
  address: defaultContentLocale.value,
  description: defaultContentLocale.value,
});
const businessHoursEdited = ref(false);

const inputClass = (field) =>
  `w-full rounded-xl bg-slate-900 px-3 py-2 border ${errors.value[field] ? "border-red-400" : "border-slate-700"}`;

const fieldError = (field) => (errors.value[field] ? String(errors.value[field]) : "");
const sectionPanelClass = computed(() =>
  props.standalone
    ? "ui-panel space-y-4 p-5"
    : "ui-panel space-y-4 p-5"
);
const clearField = (field) => {
  if (errors.value[field]) {
    const next = { ...errors.value };
    delete next[field];
    errors.value = next;
  }
};

const normalizeI18nMap = (value) => {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const out = {};
  Object.entries(value).forEach(([rawLocale, rawText]) => {
    const locale = normalizeLocale(rawLocale);
    const text = String(rawText || "").trim();
    if (!locale || !text) return;
    out[locale] = text;
  });
  return out;
};

const i18nFieldName = (field) => `${field}_i18n`;

const localizedFieldValue = (field, localeCode) => {
  const localeCodeNormalized = normalizeLocale(localeCode || defaultContentLocale.value);
  if (localeCodeNormalized === defaultContentLocale.value) return String(form[field] || "");
  const map = form[i18nFieldName(field)];
  if (!map || typeof map !== "object") return "";
  return String(map[localeCodeNormalized] || "");
};

const onLocalizedFieldInput = (field, localeCode, value) => {
  const localeCodeNormalized = normalizeLocale(localeCode || defaultContentLocale.value);
  const nextValue = String(value || "");
  if (localeCodeNormalized === defaultContentLocale.value) {
    form[field] = nextValue;
  } else {
    if (!form[i18nFieldName(field)] || typeof form[i18nFieldName(field)] !== "object") {
      form[i18nFieldName(field)] = {};
    }
    if (nextValue.trim()) {
      form[i18nFieldName(field)][localeCodeNormalized] = nextValue;
    } else {
      delete form[i18nFieldName(field)][localeCodeNormalized];
    }
  }
  clearField(field);
};

const localeChipLabel = (localeCode) => {
  const locale = LOCALE_OPTIONS.find((item) => item.code === normalizeLocale(localeCode));
  return locale?.nativeLabel || String(localeCode || "").toUpperCase();
};

const weekdayOptions = computed(() =>
  WEEKDAY_KEYS.map((day) => ({
    key: day,
    label: t(`stepBrand.weekdays.${day}`),
  }))
);

const hasStructuredBusinessHours = computed(() =>
  WEEKDAY_KEYS.some((day) => Boolean(form.business_hours_schedule?.[day]?.enabled))
);

const buildLocalizedBusinessHours = () => buildBusinessHoursSummaries(form.business_hours_schedule);

const businessHoursPreview = computed(() => {
  const summaries = buildLocalizedBusinessHours();
  const summary = summaries[defaultContentLocale.value] || "";
  if (summary) return summary;
  return localizedFieldValue("business_hours", defaultContentLocale.value);
});
const openBusinessDaysCount = computed(() =>
  WEEKDAY_KEYS.filter((day) => Boolean(form.business_hours_schedule?.[day]?.enabled)).length
);

const markBusinessHoursEdited = () => {
  businessHoursEdited.value = true;
  clearField("business_hours");
  clearField("business_hours_schedule");
};

const toggleBusinessHoursDay = (day) => {
  const current = form.business_hours_schedule?.[day];
  if (!current) return;
  current.enabled = !current.enabled;
  markBusinessHoursEdited();
};

// First open day in the week — the source row "Copy to all days" replicates.
// Null (button disabled) until the owner has enabled at least one day.
const firstConfiguredDayKey = computed(
  () => WEEKDAY_KEYS.find((day) => Boolean(form.business_hours_schedule?.[day]?.enabled)) || null
);

// Pure convenience: copy the first open day's open/close (and its open toggle)
// onto every other day. Writes only values the owner could type themselves — no
// validation or logic change; save-time checks still apply per day.
const copyHoursToAllDays = () => {
  const sourceKey = firstConfiguredDayKey.value;
  const source = sourceKey && form.business_hours_schedule?.[sourceKey];
  if (!source) return;
  WEEKDAY_KEYS.forEach((day) => {
    if (day === sourceKey) return;
    const entry = form.business_hours_schedule?.[day];
    if (!entry) return;
    entry.enabled = source.enabled;
    entry.open = source.open;
    entry.close = source.close;
  });
  markBusinessHoursEdited();
};

const syncFieldLocales = () => {
  const allowed = new Set(contentLocaleCodes.value);
  const fallback = defaultContentLocale.value;
  ["tagline", "address", "description"].forEach((field) => {
    if (!allowed.has(fieldLocales[field])) {
      fieldLocales[field] = fallback;
    }
  });
};

watch([contentLocaleCodes, defaultContentLocale], syncFieldLocales, { immediate: true });

// ── Map location → restaurant coordinates (drives delivery distance pricing) ──
const locating = ref(false);
const locationMsg = ref("");

const _validLatLng = (la, ln) =>
  Number.isFinite(la) && Number.isFinite(ln) &&
  la >= -90 && la <= 90 && ln >= -180 && ln <= 180 &&
  !(Math.abs(la) < 1e-6 && Math.abs(ln) < 1e-6);

// Extract coordinates from a pasted Google Maps link (@lat,lng / ?q=lat,lng / !3d!4d).
const locationFromMapsUrl = () => {
  const url = (form.google_maps_url || "").trim();
  if (!url) { locationMsg.value = t("stepBrand.locationNoUrl"); return; }
  const patterns = [
    /@(-?\d{1,2}(?:\.\d+)?),(-?\d{1,3}(?:\.\d+)?)/,
    /[?&]q=(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)/,
    /!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)/,
  ];
  for (const re of patterns) {
    const m = url.match(re);
    if (m) {
      const la = parseFloat(m[1]); const ln = parseFloat(m[2]);
      if (_validLatLng(la, ln)) {
        form.lat = la; form.lng = ln;
        clearField("lat"); clearField("lng");
        locationMsg.value = t("stepBrand.locationSet");
        return;
      }
    }
  }
  locationMsg.value = t("stepBrand.locationParseFailed");
};

const useCurrentLocation = () => {
  if (!navigator.geolocation) { locationMsg.value = t("stepBrand.locationUnsupported"); return; }
  locating.value = true;
  locationMsg.value = "";
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      const la = pos.coords.latitude; const ln = pos.coords.longitude;
      if (_validLatLng(la, ln)) {
        form.lat = Number(la.toFixed(6)); form.lng = Number(ln.toFixed(6));
        clearField("lat"); clearField("lng");
        locationMsg.value = t("stepBrand.locationSet");
      } else {
        locationMsg.value = t("stepBrand.locationParseFailed");
      }
      locating.value = false;
    },
    () => { locationMsg.value = t("stepBrand.locationDenied"); locating.value = false; },
    { enableHighAccuracy: true, timeout: 10000 },
  );
};

const clearLocation = () => { form.lat = null; form.lng = null; locationMsg.value = ""; clearField("lat"); clearField("lng"); };

// ── A3-11: coordinates ────────────────────────────────────────────────
// The server silently nulls out-of-range or (0,0) coordinates, so validate
// here and show the error inline instead of letting typed values vanish.
const coordError = () => {
  const toNum = (v) => (v === "" || v == null ? null : Number(v));
  const lat = toNum(form.lat);
  const lng = toNum(form.lng);
  if (lat != null && (!Number.isFinite(lat) || lat < -90 || lat > 90)) {
    return { field: "lat", message: t("stepBrand.latRange") };
  }
  if (lng != null && (!Number.isFinite(lng) || lng < -180 || lng > 180)) {
    return { field: "lng", message: t("stepBrand.lngRange") };
  }
  if (lat != null && lng != null && Math.abs(lat) < 1e-6 && Math.abs(lng) < 1e-6) {
    return { field: "lat", message: t("stepBrand.latLngZero") };
  }
  if ((lat == null) !== (lng == null)) {
    return { field: lat == null ? "lat" : "lng", message: t("stepBrand.latLngPair") };
  }
  return null;
};

// ── A3-41: any IANA zone is valid; Intl is the authority, not the list. ───
const isValidTimezone = (tz) => {
  if (!tz) return true;
  try {
    Intl.DateTimeFormat(undefined, { timeZone: tz });
    return true;
  } catch {
    return false;
  }
};

// ── A3-40: default-language switch ────────────────────────────────────────
// The base columns hold the default-locale text while *_i18n maps hold the
// rest, so switching the language would silently re-attribute the existing
// base text as the new language. On change, move each non-empty base value
// into the OLD locale's map entry (never overwriting an existing translation
// there) and promote the NEW locale's map entry — if any — to the base.
const LOCALIZED_BASE_FIELDS = ["tagline", "description", "address"];
const prevLanguage = ref("en");
const onLanguageChange = (event) => {
  clearField("language");
  const oldLocale = normalizeLocale(prevLanguage.value || "en");
  // Read the new value from the event, not form.language: a native @change
  // handler can run before v-model's own change listener updates the model.
  const newLocale = normalizeLocale(event?.target?.value || form.language || "en");
  form.language = newLocale;
  prevLanguage.value = newLocale;
  if (oldLocale === newLocale) return;
  let moved = 0;
  LOCALIZED_BASE_FIELDS.forEach((field) => {
    const base = String(form[field] || "").trim();
    const map = form[i18nFieldName(field)];
    if (base) {
      if (map && typeof map === "object" && !String(map[oldLocale] || "").trim()) {
        map[oldLocale] = base;
      }
      moved += 1;
    }
    const incoming = map && typeof map === "object" ? String(map[newLocale] || "") : "";
    form[field] = incoming;
    if (incoming && map) delete map[newLocale];
  });
  if (moved) {
    status.value = t("stepBrand.languageChangedMoved", { old: oldLocale.toUpperCase() });
  }
};

const load = async () => {
  loadFailed.value = false;
  status.value = "";
  try {
    const data = await profileApi.get();
    Object.assign(form, data || {});
    form.tagline_i18n = normalizeI18nMap(data?.tagline_i18n);
    form.address_i18n = normalizeI18nMap(data?.address_i18n);
    form.description_i18n = normalizeI18nMap(data?.description_i18n);
    form.business_hours_i18n = normalizeI18nMap(data?.business_hours_i18n);
    form.business_hours_schedule = normalizeBusinessHoursSchedule(data?.business_hours_schedule);
    prevLanguage.value = normalizeLocale(form.language || "en");
    businessHoursEdited.value = false;
    profileLoaded.value = true;
  } catch {
    profileLoaded.value = false;
    loadFailed.value = true;
    status.value = t("stepBrand.statusLoadFailed");
  }
};

const saveAndNext = async () => {
  // A3-01: never save the untouched default form — the profile GET must have
  // succeeded first (the button is disabled until then; this guards programmatic
  // calls too). Without it a failed load + Save would PUT empty defaults over
  // the stored profile.
  if (!profileLoaded.value) return;
  // Validate business hours: opening and closing must differ for every enabled
  // day. A close EARLIER than the open is an overnight window (e.g. a bar open
  // 18:00-02:00) — the backend (tenancy/openstate.schedule_open_now) evaluates
  // it as spanning midnight, so only open == close is rejected (A3-08).
  for (const day of WEEKDAY_KEYS) {
    const entry = form.business_hours_schedule?.[day];
    if (entry?.enabled && entry.open && entry.close && entry.open === entry.close) {
      toast.show(t('stepBrand.businessHoursTimeEqual', { day: t(`stepBrand.weekdays.${day}`) }), 'error');
      return;
    }
  }
  saving.value = true;
  status.value = "";
  errors.value = {};
  // A3-11: reject bad coordinates here — the server would silently null them.
  const badCoord = coordError();
  if (badCoord) {
    errors.value = { [badCoord.field]: badCoord.message };
    toast.show(badCoord.message, "error");
    saving.value = false;
    return;
  }
  // A3-41: a typed zone must be a real IANA zone; blank means platform default.
  const timezone = String(form.timezone || "").trim();
  if (timezone && !isValidTimezone(timezone)) {
    errors.value = { timezone: t("stepBrand.timezoneInvalid") };
    toast.show(t("stepBrand.timezoneInvalid"), "error");
    saving.value = false;
    return;
  }
  form.timezone = timezone;
  try {
    const normalizedSchedule = normalizeBusinessHoursSchedule(form.business_hours_schedule);
    const payload = {
      ...form,
      business_hours_schedule: hasEnabledBusinessHours(normalizedSchedule) || businessHoursEdited.value ? normalizedSchedule : {},
    };

    if (businessHoursEdited.value || hasStructuredBusinessHours.value) {
      const summaries = buildLocalizedBusinessHours();
      payload.business_hours = summaries[defaultContentLocale.value] || "";
      payload.business_hours_i18n = Object.fromEntries(
        Object.entries(summaries).filter(([localeCode, summary]) => localeCode !== defaultContentLocale.value && summary)
      );
    }

    const saved = await profileApi.save(payload);
    tenant.mergeProfile(saved);
    locale.setTenantDefault(saved?.language || form.language);
    status.value = t("stepBrand.statusSaved");
    toast.show(t("stepBrand.toastSaved"), "success");
    businessHoursEdited.value = false;
    if (!props.standalone) {
      emit("next");
    }
  } catch (e) {
    status.value = t("stepBrand.statusSaveFailed");
    errors.value = e?.fieldErrors || {};
    toast.show(e?.message || t("stepBrand.toastFailed"), "error");
  } finally {
    saving.value = false;
  }
};

onMounted(load);

// Run 8 S1 (A3-07): expose the saver so Wizard.saveAndExit can save first.
defineExpose({ saveAndNext });
</script>

