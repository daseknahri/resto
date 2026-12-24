<template>
  <div class="ui-page-shell space-y-4">
    <!-- Header -->
    <header class="ui-hero-ribbon ui-reveal flex items-start justify-between gap-3 px-4 py-3.5">
      <div class="min-w-0">
        <p class="ui-kicker">{{ t('driver.kicker') }}</p>
        <h1 class="ui-display text-2xl font-semibold leading-tight text-white">{{ t('driver.title') }}</h1>
      </div>
      <div class="flex flex-wrap items-center justify-end gap-2">
        <!-- Wave D-C: in-screen driver language switcher (Darija one tap). -->
        <div dir="ltr" class="flex overflow-hidden rounded-full border border-slate-600/60" role="group" :aria-label="t('driver.languageLabel')" data-testid="driver-lang-switcher">
          <button
            v-for="opt in DRIVER_LOCALE_OPTIONS"
            :key="opt.code"
            type="button"
            class="min-h-[48px] min-w-[48px] px-2.5 text-xs font-bold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400"
            :class="currentLocale === opt.code ? 'bg-emerald-600 text-white' : 'bg-slate-900/60 text-slate-300 hover:text-white'"
            :aria-pressed="currentLocale === opt.code"
            @click="setDriverLocale(opt.code)"
          >{{ opt.nativeLabel }}</button>
        </div>
        <!-- Sound mute toggle -->
        <button
          class="ui-btn-outline ui-press ui-touch-target px-3 py-2 text-sm"
          :class="driverSoundOn ? '' : 'opacity-50'"
          :aria-label="driverSoundOn ? t('ownerOrders.muteAlerts') : t('ownerOrders.unmuteAlerts')"
          @click="driverSoundOn = !driverSoundOn"
        >
          <span aria-hidden="true">{{ driverSoundOn ? '🔔' : '🔕' }}</span>
        </button>
        <!-- Persistent driver⇄client switch: returns the rider to the consumer hub. -->
        <RouterLink
          v-if="customerStore.isAuthenticated"
          :to="{ name: 'super-app-hub' }"
          class="ui-btn-outline ui-touch-target inline-flex items-center gap-1.5 px-3 py-2 text-[11px] sm:text-sm"
        >
          <AppIcon name="home" class="h-3.5 w-3.5" aria-hidden="true" />
          <span>{{ t('driver.switchToOrdering') }}</span>
        </RouterLink>
      </div>
    </header>

    <!-- Driver language C: ask once, remember on the account -->
    <div v-if="showDriverLangAsk" ref="driverLangAskDialogRef" class="fixed inset-0 z-50 flex items-end justify-center bg-black/70 p-4 sm:items-center" role="dialog" aria-modal="true" :aria-label="t('driver.langAskTitle')" data-testid="driver-lang-ask">
      <div class="w-full max-w-sm rounded-3xl border border-slate-700 bg-slate-900 p-5 space-y-4">
        <div>
          <h2 class="text-lg font-bold text-white">{{ t('driver.langAskTitle') }}</h2>
          <p class="mt-1 text-sm text-slate-400">{{ t('driver.langAskNote') }}</p>
        </div>
        <div class="grid grid-cols-2 gap-2">
          <button
            v-for="opt in DRIVER_LOCALE_OPTIONS"
            :key="opt.code"
            type="button"
            class="min-h-[56px] rounded-2xl border border-slate-600 px-3 text-base font-bold text-slate-100 transition-colors hover:border-emerald-400 hover:bg-emerald-500/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400"
            :data-testid="`driver-lang-ask-${opt.code}`"
            @click="chooseDriverLang(opt.code)"
          >{{ opt.nativeLabel }}</button>
        </div>
      </div>
    </div>

    <!-- Loading -->
    <div v-if="!customerStore.loaded" class="ui-skeleton h-28" aria-busy="true" :aria-label="t('common.loading')" />

    <!-- Not signed in — public rider acquisition + install-first PWA -->
    <div v-else-if="!customerStore.isAuthenticated" class="space-y-4 ui-reveal">
      <div class="ui-panel p-5 space-y-4">
        <div class="flex items-center gap-3">
          <div class="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-emerald-500/30 bg-emerald-500/10">
            <AppIcon name="truck" class="h-5 w-5 text-emerald-300" aria-hidden="true" />
          </div>
          <p class="text-base font-semibold text-slate-100">{{ t('driver.earnTitle') }}</p>
        </div>
        <p class="ui-subtle">{{ t('driver.earnSubtitle') }}</p>
        <ul class="space-y-2 text-sm text-slate-300">
          <li class="flex items-start gap-2.5">
            <AppIcon name="check" class="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" aria-hidden="true" />
            <span>{{ t('driver.benefit1') }}</span>
          </li>
          <li class="flex items-start gap-2.5">
            <AppIcon name="check" class="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" aria-hidden="true" />
            <span>{{ t('driver.benefit2') }}</span>
          </li>
          <li class="flex items-start gap-2.5">
            <AppIcon name="check" class="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" aria-hidden="true" />
            <span>{{ t('driver.benefit3') }}</span>
          </li>
        </ul>
      </div>

      <!-- Install the app (riders work from the installed app) -->
      <div v-if="!isStandalone && !continueInBrowser" class="rounded-2xl border border-emerald-500/30 bg-emerald-500/8 p-4 space-y-3">
        <p class="text-sm font-semibold text-emerald-200">{{ t('driver.installTitle') }}</p>
        <p class="text-xs text-slate-300">{{ t('driver.installDesc') }}</p>
        <button v-if="canInstall" class="ui-btn-primary ui-touch-target w-full text-sm" @click="promptInstall">
          {{ t('driver.installCta') }}
        </button>
        <p v-else class="text-xs text-slate-400">{{ t('driver.installManual') }}</p>
        <button class="ui-touch-target text-[11px] text-slate-500 underline hover:text-slate-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400" @click="continueInBrowser = true">
          {{ t('driver.continueInBrowser') }}
        </button>
      </div>

      <!-- Sign in to apply -->
      <div class="ui-panel p-5 text-center space-y-3">
        <p class="text-sm text-slate-300">{{ t('driver.signInPrompt') }}</p>
        <RouterLink :to="{ name: 'customer-account' }" class="ui-btn-primary inline-flex px-6 py-2.5 text-sm">
          {{ t('driver.signInCta') }}
        </RouterLink>
      </div>
    </div>

    <!-- Signed in, but a prior application was rejected — distinct from the
         never-applied screen below (D-2a). Re-applying is allowed by default. -->
    <div v-else-if="driverRejected" class="ui-panel p-5 space-y-4 ui-reveal">
      <div class="flex items-center gap-3">
        <div class="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-red-500/30 bg-red-500/10">
          <AppIcon name="info" class="h-5 w-5 text-red-300" aria-hidden="true" />
        </div>
        <p class="text-base font-semibold text-slate-100">{{ t('driver.rejectedTitle') }}</p>
      </div>
      <p class="ui-subtle">{{ driverRejectionReason ? t('driver.rejectedReasonPrefix', { reason: driverRejectionReason }) : t('driver.rejectedBody') }}</p>

      <div class="space-y-1.5">
        <label class="text-xs font-medium text-slate-400" for="driver-vehicle-reapply">{{ t('driver.vehicleLabel') }}</label>
        <input
          id="driver-vehicle-reapply"
          v-model.trim="vehicle"
          type="text"
          class="ui-input"
          :placeholder="t('driver.vehiclePlaceholder')"
        />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-slate-400" for="driver-plate-reapply">{{ t('driver.plateLabel') }}</label>
        <input id="driver-plate-reapply" v-model.trim="driverPlate" type="text" class="ui-input" autocomplete="off" />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-slate-400" for="driver-zone-reapply">{{ t('driver.zoneLabel') }}</label>
        <input id="driver-zone-reapply" v-model.trim="driverZone" type="text" class="ui-input" autocomplete="address-level2" />
      </div>
      <div v-if="errorMsg" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
        <p class="flex-1 text-sm text-red-300">{{ errorMsg }}</p>
      </div>
      <button
        class="ui-btn-primary ui-touch-target inline-flex w-full items-center justify-center gap-2 text-sm"
        :disabled="busy"
        :aria-busy="busy"
        @click="becomeDriver"
      >
        <svg v-if="busy" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
        {{ busy ? t('common.loading') : t('driver.reapplyCta') }}
      </button>
    </div>

    <!-- Signed in but not yet a driver -->
    <div v-else-if="!isDriver" class="ui-panel p-5 space-y-4 ui-reveal">
      <div class="flex items-center gap-3">
        <div class="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-emerald-500/30 bg-emerald-500/10">
          <AppIcon name="truck" class="h-5 w-5 text-emerald-300" aria-hidden="true" />
        </div>
        <p class="text-base font-semibold text-slate-100">{{ t('driver.becomeTitle') }}</p>
      </div>
      <p class="ui-subtle">{{ t('driver.becomeDesc') }}</p>
      <p class="text-xs leading-relaxed text-slate-400">{{ t('driver.papersHint') }}</p>

      <!-- Install the app first (drivers work from the installed app) -->
      <div v-if="!isStandalone && !continueInBrowser" class="rounded-2xl border border-emerald-500/30 bg-emerald-500/8 p-4 space-y-3">
        <p class="text-sm font-semibold text-emerald-200">{{ t('driver.installTitle') }}</p>
        <p class="text-xs text-slate-300">{{ t('driver.installDesc') }}</p>
        <button v-if="canInstall" class="ui-btn-primary ui-touch-target w-full text-sm" @click="promptInstall">
          {{ t('driver.installCta') }}
        </button>
        <p v-else class="text-xs text-slate-400">{{ t('driver.installManual') }}</p>
        <button class="ui-touch-target text-[11px] text-slate-500 underline hover:text-slate-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400" @click="continueInBrowser = true">
          {{ t('driver.continueInBrowser') }}
        </button>
      </div>

      <!-- Apply (after install, or after explicitly continuing in the browser) -->
      <template v-else>
        <div class="space-y-1.5">
          <label class="text-xs font-medium text-slate-400" for="driver-vehicle">{{ t('driver.vehicleLabel') }}</label>
          <input
            id="driver-vehicle"
            v-model.trim="vehicle"
            type="text"
            class="ui-input"
            :placeholder="t('driver.vehiclePlaceholder')"
          />
        </div>
      <div class="space-y-1.5">
        <p class="text-xs font-medium text-slate-400">{{ t('driverRides.vehicleTypeLabel') }}</p>
        <div class="flex gap-2" role="group" :aria-label="t('driverRides.vehicleTypeLabel')">
          <button
            v-for="vt in VEHICLE_TYPES"
            :key="vt.value"
            type="button"
            class="ui-press flex-1 rounded-xl border px-3 py-2 text-sm font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
            :class="applyVehicleType === vt.value
              ? 'border-emerald-500/50 bg-emerald-600/20 text-emerald-300'
              : 'border-slate-700 bg-slate-900/40 text-slate-400 hover:border-slate-600 hover:text-slate-200'"
            :aria-pressed="applyVehicleType === vt.value"
            @click="applyVehicleType = vt.value"
          >{{ t(vt.label) }}</button>
        </div>
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-slate-400" for="driver-plate">{{ t('driver.plateLabel') }}</label>
        <input id="driver-plate" v-model.trim="driverPlate" type="text" class="ui-input" autocomplete="off" />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-slate-400" for="driver-zone">{{ t('driver.zoneLabel') }}</label>
        <input id="driver-zone" v-model.trim="driverZone" type="text" class="ui-input" autocomplete="address-level2" />
      </div>
        <div v-if="errorMsg" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
          <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
          <p class="flex-1 text-sm text-red-300">{{ errorMsg }}</p>
        </div>
        <button
          class="ui-btn-primary ui-touch-target inline-flex w-full items-center justify-center gap-2 text-sm"
          :disabled="busy"
          :aria-busy="busy"
          @click="becomeDriver"
        >
          <svg v-if="busy" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
          {{ busy ? t('common.loading') : t('driver.becomeCta') }}
        </button>
      </template>
    </div>

    <!-- Applied, awaiting admin approval -->
    <div v-else-if="!approved" class="ui-panel p-6 space-y-4 text-center ui-reveal">
      <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl border border-amber-500/30 bg-amber-500/10">
        <AppIcon name="info" class="h-6 w-6 text-amber-300" aria-hidden="true" />
      </div>
      <div class="space-y-1.5">
        <p class="text-base font-semibold text-slate-100">{{ t('driver.pendingTitle') }}</p>
        <p class="ui-subtle">{{ t('driver.pendingBody') }}</p>
      </div>
      <DriverPapersChecklist
        :papers="driverPapers"
        :uploading="uploadingDoc"
        :uploading-kind="uploadingDocKind"
        @upload="uploadDoc"
      />
      <button
        class="ui-btn-outline ui-press ui-touch-target inline-flex items-center justify-center gap-2 px-5 py-2 text-sm"
        :disabled="busy || refreshingStatus"
        :aria-busy="refreshingStatus"
        @click="refreshStatus"
      >
        <svg v-if="refreshingStatus" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
        {{ refreshingStatus ? t('common.loading') : t('driver.pendingRefresh') }}
      </button>
    </div>

    <!-- Driver dashboard (approved) -->
    <template v-else>
      <!-- D-9: subtle staleness indicator — background polling has missed a few
           beats in a row (extended outage), instead of failing silently. Not a
           toast (would spam every failed tick); clears itself once a poll succeeds. -->
      <div
        v-if="connectionStale"
        class="ui-panel flex items-center gap-2 border-amber-500/30 bg-amber-500/8 px-3 py-2 ui-reveal"
        role="status"
        aria-live="polite"
      >
        <svg aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 shrink-0 animate-spin text-amber-300"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
        <p class="text-xs font-medium text-amber-200">{{ t('driver.connectionLost') }}</p>
      </div>

      <!-- First-approved welcome (one-time, dismissible) -->
      <div v-if="!driverWelcomed" class="ui-panel space-y-3 border border-emerald-500/30 bg-emerald-900/10 p-4 ui-reveal">
        <div class="space-y-1">
          <p class="text-base font-semibold text-emerald-200">{{ t('driver.welcomeTitle') }}</p>
          <p class="ui-subtle text-sm">{{ t('driver.welcomeBody') }}</p>
        </div>
        <button class="ui-btn-outline ui-press w-full px-4 py-2 text-sm" @click="dismissDriverWelcome">
          {{ t('driver.welcomeDismiss') }}
        </button>
      </div>

      <!-- ═══════════════════════════════════════════════════════════
           ACTIVE-JOB STICKY HERO — Uber Driver / Dasher parity
           When an active delivery job exists this block is the FIRST
           thing on screen and is position:sticky so it pins while the
           driver scrolls supporting detail (items, call links, etc.)
           below. The single dominant next-action button is here; all
           earnings/settings chrome is collapsed below the fold.
           ═══════════════════════════════════════════════════════════ -->
      <!-- Wave D-B: today earned + cash-held summary chip, always at the top
           (red when cash is held); the D-A panel below carries the detail. -->
      <div
        v-if="earnings || cashStore.known"
        class="flex flex-wrap items-center gap-2 ui-reveal"
        data-testid="driver-money-strip"
      >
        <span class="rounded-full border border-emerald-600/40 bg-emerald-900/15 px-3 py-1.5 text-xs font-bold tabular-nums text-emerald-300">
          {{ t('driver.todayEarnedChip', { amount: fmtMoney(earnings?.earned_today ?? 0) }) }}
        </span>
        <span
          v-if="cashStore.known"
          class="rounded-full border px-3 py-1.5 text-xs font-bold tabular-nums"
          :class="cashStore.hasCash
            ? 'border-red-500/60 bg-red-500/15 text-red-200'
            : 'border-slate-600/50 bg-slate-800/40 text-slate-300'"
        >{{ t('driver.cashHeldChip', { amount: fmtMoney(cashStore.cashHeld) }) }}</span>
      </div>

      <!-- Wave D-C: rating is a deferrable card, never a modal gate. -->
      <DriverRateCustomerModal
        v-if="ratingJob"
        v-model:score="custRatingScore"
        v-model:note="custRatingNote"
        :job="ratingJob"
        :busy="submittingRating"
        @close="requestCloseCustomerRating"
        @submit="submitCustomerRating"
      />

      <!-- Wave D-D stacked jobs: one hero, tap to switch between held jobs -->
      <div
        v-if="activeJobs.length > 1"
        class="flex gap-2 ui-reveal"
        role="tablist"
        :aria-label="t('driver.stackedJobsTitle')"
        data-testid="driver-stacked-selector"
      >
        <button
          v-for="(job, index) in activeJobs"
          :key="job.id"
          type="button"
          role="tab"
          :aria-selected="activeJob && String(activeJob.id) === String(job.id)"
          class="ui-press min-h-[56px] flex-1 rounded-2xl border px-3 py-2 text-start"
          :class="activeJob && String(activeJob.id) === String(job.id)
            ? 'border-sky-500/60 bg-sky-900/25 text-white'
            : 'border-slate-700 bg-slate-900/40 text-slate-300'"
          @click="selectActiveJob(job)"
        >
          <span class="block text-[11px] font-bold uppercase tracking-wider text-sky-300">
            {{ t('driver.stackedJobN', { n: index + 1, max: activeJobs.length }) }}
          </span>
          <span class="block truncate text-sm font-semibold">
            {{ job.restaurant_name || ('#' + job.order_number) }} · {{ fmtMoney(job.driver_payout_effective || job.driver_payout) }}
          </span>
        </button>
      </div>

      <!-- ── ACTIVE JOB HERO (sticky) — RISK FE-2 ── -->
      <DriverPageActiveJob
        v-if="activeJob"
        :job="activeJob"
        :next-action="nextAction"
        :ready-eta="activeReadyEta"
        :navigate-href="activeJobNavigateHref"
        :busy="busy"
        :error="errorMsg"
        :detail-open="showActiveJobDetail"
        :status-label="statusLabel"
        :fmt-money="fmtMoney"
        :maps-link="mapsLink"
        :local-contact-attempts="localContactAttempts[activeJob.id] || 0"
        :handover-forced="handoverForced"
        :handover-needs-override="handoverNeedsOverride"
        :handover-error="handoverError"
        @advance="advance"
        @fail="onActiveJobFail"
        @contact="onJobContact"
        @release="onJobRelease"
        @arrived="onJobArrived"
        @no-show="onJobNoShow"
        @return-job="onJobReturn"
        @return-confirm="onJobReturnConfirm"
        @handover="onJobHandover"
        @toggle-detail="showActiveJobDetail = !showActiveJobDetail"
      />

      <!-- ── Online toggle — high prominence when NO active job ── -->
      <div
        class="ui-panel flex items-center justify-between gap-3 p-4 ui-reveal"
        :class="online ? 'border-emerald-500/30 bg-emerald-900/10' : ''"
      >
        <div class="min-w-0">
          <div class="flex items-center gap-2">
            <span
              class="ui-live-dot"
              :class="online ? 'bg-emerald-400' : 'bg-slate-600'"
              aria-hidden="true"
            />
            <p class="text-base font-semibold" :class="online ? 'text-emerald-300' : 'text-slate-300'">
              {{ online ? t('driver.online') : t('driver.offline') }}
            </p>
          </div>
          <p class="mt-0.5 text-xs text-slate-500">{{ online ? t('driver.onlineHint') : t('driver.offlineHint') }}</p>
          <!-- D-5: geolocation-denied error gets a retry button + short re-enable hint,
               since a driver who dismissed the browser's location prompt has no other
               way back into the flow without knowing to change browser/OS settings. -->
          <div v-if="geoError" class="mt-1 space-y-1">
            <p class="text-xs text-amber-300" role="status">{{ geoError }}</p>
            <p class="text-[11px] text-slate-500">{{ t('driver.geoRetryHint') }}</p>
            <button
              class="ui-press ui-touch-target min-h-[44px] rounded-lg border border-amber-500/40 px-2.5 py-1 text-[11px] font-semibold text-amber-300 hover:border-amber-400/70 hover:text-amber-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-400"
              @click="startGeo"
            >{{ t('driver.geoRetry') }}</button>
          </div>
          <!-- Stale-GPS warning: a stationary 'online' driver whose last fix is old
               drops out of the rankable pool, so warn them to surface it. -->
          <p v-else-if="online && gpsStale" class="mt-1 flex items-center gap-1 text-xs text-amber-300" role="status">
            <AppIcon name="info" class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />{{ t('driver.gpsStale') }}
          </p>
        </div>
        <button
          class="ui-press shrink-0 rounded-full px-6 text-base font-bold transition-colors disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2"
          style="min-height: 56px"
          :class="online
            ? 'border border-slate-600 text-slate-300 hover:border-slate-400 focus-visible:outline-slate-400'
            : 'bg-emerald-600 text-white hover:bg-emerald-500 focus-visible:outline-emerald-400 shadow-lg shadow-emerald-900/40'"
          :disabled="busy"
          role="switch"
          :aria-checked="online"
          :aria-label="t('driver.availability')"
          @click="toggleOnline"
        >
          {{ online ? t('driver.goOffline') : t('driver.goOnline') }}
        </button>
      </div>
      <!-- Pending jobs (online with stack capacity — Wave D-D) -->
      <div v-if="online && stackState.hasCapacity" class="ui-panel p-4 space-y-3 ui-reveal">
        <div class="flex items-center justify-between gap-2">
          <p class="text-sm font-semibold text-slate-200">{{ t('driver.pendingTitle') }}</p>
          <button
            class="ui-press ui-touch-target min-h-[44px] px-2 text-xs text-slate-400 hover:text-slate-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
            :disabled="loadingJobs"
            @click="fetchJobs"
          >
            {{ t('driver.refresh') }}
          </button>
        </div>
        <div v-if="loadingJobs && !pendingJobs.length" class="space-y-2" aria-busy="true">
          <div v-for="i in 2" :key="i" class="ui-skeleton h-24" />
        </div>
        <div v-else-if="!pendingJobs.length" class="ui-empty-state text-center py-5 space-y-2">
          <AppIcon name="truck" class="mx-auto h-7 w-7 text-slate-600" aria-hidden="true" />
          <p class="text-sm font-semibold text-slate-100">{{ t('driver.noPending') }}</p>
        </div>
        <ul v-else class="space-y-2">
          <li
            v-for="(job, index) in pendingJobs"
            :key="job.id"
            class="ui-reveal rounded-2xl border border-slate-700/60 bg-slate-900/40 p-3 space-y-2.5 transition-opacity duration-500"
            :class="{ 'opacity-30 pointer-events-none': job.offer_expires_at && offerSecondsLeft(job.offer_expires_at) <= 2 }"
            :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
          >
            <!-- Job header row -->
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <p class="truncate text-sm font-semibold text-slate-100" :title="job.restaurant_name || ('#' + job.order_number)">{{ job.restaurant_name || ('#' + job.order_number) }}</p>
                <p class="text-[11px] text-slate-500">{{ t('driver.order') }} #{{ job.order_number }}</p>
              </div>
              <span class="shrink-0 text-base font-bold tabular-nums text-emerald-300">{{ fmtMoney(job.driver_payout_effective || job.driver_payout) }}</span>
            </div>
            <!-- Meta: distance, items, payment type, offer countdown -->
            <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-xs text-slate-400">
              <span v-if="job.offered_to_me" class="rounded-full bg-sky-500/15 px-2.5 py-0.5 font-semibold text-sky-300">
                {{ t('driver.offeredToYou') }}
              </span>
              <span v-if="job.stacked" class="rounded-full bg-sky-500/15 px-2.5 py-0.5 font-semibold text-sky-300">
                {{ job.stack_same_restaurant ? t('driver.stackedSameRestaurant') : t('driver.stackedOfferTitle') }}
              </span>
              <span v-if="job.toward_destination" class="rounded-full bg-emerald-500/15 px-2.5 py-0.5 font-semibold text-emerald-300">
                {{ t('driver.towardDestination') }}
              </span>
              <!-- Offer countdown — amber when time is low, red when near zero -->
              <span
                v-if="job.offer_expires_at && offerSecondsLeft(job.offer_expires_at) > 0"
                class="rounded-full px-2.5 py-0.5 font-semibold tabular-nums"
                :class="offerSecondsLeft(job.offer_expires_at) <= 5 ? 'bg-red-500/20 text-red-300' : offerSecondsLeft(job.offer_expires_at) <= 10 ? 'bg-amber-500/20 text-amber-300' : 'bg-slate-700/60 text-slate-300'"
              >
                {{ t('driver.offerSecondsLeft', { n: offerSecondsLeft(job.offer_expires_at) }) }}
              </span>
              <!-- Distance to the pickup (restaurant) from the driver's current GPS —
                   parity with how ride offers surface "to pickup". Sky chip. -->
              <span v-if="job.distance_to_pickup_km != null" class="inline-flex items-center gap-1 rounded-full bg-sky-500/15 px-2.5 py-0.5 font-semibold text-sky-300">
                <AppIcon name="location" class="h-3 w-3" aria-hidden="true" />{{ t('driver.toPickupKm', { km: job.distance_to_pickup_km }) }}
              </span>
              <span v-if="job.distance_km != null" class="inline-flex items-center gap-1">
                <AppIcon name="location" class="h-3 w-3" aria-hidden="true" />{{ t('driver.distanceKm', { km: job.distance_km }) }}
              </span>
              <span v-if="job.items_count">{{ job.items_count === 1 ? t('driver.itemsCount_one', { n: job.items_count }) : t('driver.itemsCount_other', { n: job.items_count }) }}</span>
              <span v-if="job.collect_cash" class="rounded-full bg-amber-500/15 px-2.5 py-0.5 font-semibold text-amber-300">
                {{ t('driver.cashShort', { amount: fmtMoney(job.order_total) }) }}
              </span>
              <span v-else-if="job.order_total" class="rounded-full bg-emerald-500/12 px-2.5 py-0.5 font-semibold text-emerald-300">
                {{ t('driver.prepaidShort') }}
              </span>
            </div>
            <!-- Wave D-C offer completion: pickup + dropoff untruncated,
                 landmark, duration estimate, payment type. -->
            <p v-if="job.pickup_address" class="flex items-start gap-1.5 text-sm text-amber-200">
              <AppIcon name="location" class="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" aria-hidden="true" />
              <span><span class="text-[11px] uppercase tracking-wider text-slate-500">{{ t('driver.pickupAddress') }} · </span>{{ job.pickup_address }}</span>
            </p>
            <p v-if="job.delivery_address" class="flex items-start gap-1.5 text-sm text-slate-100">
              <AppIcon name="location" class="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300" aria-hidden="true" />
              <span><span class="text-[11px] uppercase tracking-wider text-slate-500">{{ t('driver.dropoffAddress') }} · </span>{{ job.delivery_address }}<span v-if="job.dropoff_landmark" class="block text-xs text-slate-400">{{ t('driver.landmarkLabel') }}: {{ job.dropoff_landmark }}</span></span>
            </p>
            <div class="flex flex-wrap items-center gap-2 text-xs font-semibold">
              <span v-if="job.estimated_duration_minutes" class="rounded-full bg-slate-700/60 px-2.5 py-1 text-slate-200">{{ t('driver.durationEstimate', { minutes: job.estimated_duration_minutes }) }}</span>
              <span v-if="offerPaymentType(job)" class="rounded-full px-2.5 py-1" :class="offerPaymentType(job) === 'cash' ? 'bg-amber-500/20 text-amber-200' : 'bg-emerald-500/15 text-emerald-200'"><span aria-hidden="true">{{ offerPaymentType(job) === 'cash' ? '💵' : '💳' }}</span> {{ t(offerPaymentType(job) === 'cash' ? 'driver.paymentCash' : 'driver.paymentPrepaid') }}</span>
            </div>
            <div v-if="job.offered_to_me" class="flex gap-2">
              <button class="ui-btn-primary flex-[2] text-base font-bold" style="min-height: 64px" :disabled="busy" @click="accept(job.id)">
                {{ t('driver.accept') }}
              </button>
              <button class="ui-btn-outline flex-1 text-sm" style="min-height: 48px" :disabled="busy" @click="decline(job.id)">
                {{ t('driver.decline') }}
              </button>
            </div>
            <button v-else class="ui-btn-primary w-full text-base font-bold" style="min-height: 64px" :disabled="busy" @click="accept(job.id)">
              {{ t('driver.accept') }}
            </button>
          </li>
        </ul>
      </div>


      <!-- Page-level error for the no-active-job dashboard (online toggle, accept/
           decline, cash-out). When an active job exists the same errorMsg is shown
           inside the sticky hero (:error) instead, and when the exclusive-offer
           takeover is up it is shown inside that overlay (:error) — so suppress it
           here in both cases to avoid a duplicate stranded off-screen (below the
           tall hero, or behind the opaque full-screen offer modal). -->
      <div v-if="errorMsg && !activeJob && !exclusiveOffer" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
        <p class="flex-1 text-sm text-red-300">{{ errorMsg }}</p>
      </div>

      <!-- Push failure surfaced (Wave D-A P0 #5): an online-idle driver
           waiting screen-off depends on push; a failed subscribe must not
           be silently swallowed. -->
      <div
        v-if="pushNeedsAttention"
        class="flex items-start gap-3 rounded-2xl border border-amber-500/30 bg-amber-500/8 px-4 py-3 ui-reveal"
        role="alert"
      >
        <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
        <div class="min-w-0 flex-1">
          <p class="text-sm font-semibold text-amber-200">{{ t('driver.pushFailedTitle') }}</p>
          <p class="mt-0.5 text-xs text-slate-400">{{ t('driver.pushFailedHint') }}</p>
        </div>
        <button
          type="button"
          class="ui-btn-outline ui-press min-h-[48px] shrink-0 px-3 py-2 text-xs font-semibold"
          @click="attemptPushSubscribe"
        >{{ t('driver.pushRetry') }}</button>
      </div>

      <!-- Offline queue visibility + cash-in-hand (Wave D-A) -->
      <DriverQueueStatus :fmt-money="fmtMoney" />
      <DriverCashHeldPanel :fmt-money="fmtMoney" />
      <DriverScalePanel
        :scale="driverScale"
        :active-jobs="activeJobs"
        :active-job-id="activeJob ? activeJob.id : null"
        @updated="onScaleUpdated"
      />

      <!-- ── Wallet accordion — today strip is the collapsed header ──
           Always collapsed while active job is running; driver can expand
           to see earnings/available/cash-out. Default collapsed otherwise. -->
      <div v-if="earnings" class="ui-panel overflow-hidden p-0 ui-reveal">
        <!-- Today strip / accordion trigger -->
        <button
          class="flex w-full items-center justify-between gap-3 px-4 py-3 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
          :aria-expanded="showWallet"
          aria-controls="driver-wallet-panel"
          @click="showWallet = !showWallet"
        >
          <div class="flex items-center gap-2 min-w-0">
            <AppIcon name="wallet" class="h-4 w-4 shrink-0 text-emerald-400" aria-hidden="true" />
            <span class="flex-1 text-xs font-medium text-slate-300">
              {{ t('driver.walletSection') }}
              <span v-if="earnings.deliveries_today > 0 || earnings.earned_today" class="ms-2 text-slate-500">
                · {{ t('driver.todayStrip', { deliveries_today: earnings.deliveries_today, earned_today: fmtMoney(earnings.earned_today) }) }}
              </span>
            </span>
          </div>
          <div class="flex shrink-0 items-center gap-2">
            <!-- Live cash-out indicator: a pending code renders only inside the
                 (default-collapsed) accordion, so surface a credential-free
                 "code active" chip in the header so the driver knows to expand
                 it and read the code out. Never render the 6-digit code here. -->
            <span
              v-if="cashout"
              class="inline-flex items-center gap-1.5 rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-300"
            >
              <span class="ui-live-dot bg-amber-400" aria-hidden="true" />
              {{ t('driver.cashoutCodeActive') }}
            </span>
            <span class="text-sm font-bold tabular-nums text-emerald-400">{{ fmtMoney(earnings.available) }}</span>
            <AppIcon :name="showWallet ? 'chevronUp' : 'chevronDown'" class="h-4 w-4 text-slate-500" aria-hidden="true" />
          </div>
        </button>
        <div id="driver-wallet-panel">
          <template v-if="showWallet">
            <!-- Earnings summary grid -->
            <div class="border-t border-slate-700/40 grid grid-cols-3 divide-x divide-slate-700/40">
              <div class="flex flex-col items-center justify-center px-3 py-4 text-center">
                <p class="ui-stat-label">{{ t('driver.earned') }}</p>
                <p class="mt-1 text-base font-bold tabular-nums text-slate-200">{{ fmtMoney(earnings.earned) }}</p>
              </div>
              <div class="flex flex-col items-center justify-center px-3 py-4 text-center">
                <p class="ui-stat-label">{{ t('driver.paidOut') }}</p>
                <p class="mt-1 text-base font-bold tabular-nums text-slate-400">{{ fmtMoney(earnings.paid) }}</p>
              </div>
              <div class="flex flex-col items-center justify-center px-3 py-4 text-center">
                <p class="ui-stat-label">{{ t('driver.owed') }}</p>
                <p class="mt-1 text-base font-bold tabular-nums text-emerald-400">{{ fmtMoney(earnings.owed) }}</p>
              </div>
            </div>
            <!-- Today breakdown: deliveries + return/no-show + tips (yours) -->
            <div v-if="earningsBreakdownView && earningsBreakdownView.hasBreakdown" class="border-t border-slate-700/40 space-y-1 px-4 py-3 text-sm">
              <div class="flex items-center justify-between">
                <span class="text-slate-400">{{ t('driver.earningsDeliveredToday') }}</span>
                <span class="font-semibold tabular-nums text-slate-200">{{ fmtMoney(earningsBreakdownView.deliveredToday) }}</span>
              </div>
              <div v-if="earningsBreakdownView.returnNoShowToday > 0" class="flex items-center justify-between">
                <span class="text-slate-400">{{ t('driver.earningsReturnNoShowToday') }}</span>
                <span class="font-semibold tabular-nums text-slate-200">{{ fmtMoney(earningsBreakdownView.returnNoShowToday) }}</span>
              </div>
              <div v-if="earningsBreakdownView.tipsToday > 0" class="flex items-center justify-between">
                <span class="text-slate-400">{{ t('driver.earningsTipsToday') }}</span>
                <span class="font-semibold tabular-nums text-emerald-300">{{ fmtMoney(earningsBreakdownView.tipsToday) }}</span>
              </div>
            </div>
            <!-- Ride earnings row — only shown when driver has completed rides -->
            <div v-if="earnings.rides_completed > 0" class="border-t border-slate-700/40 flex items-center justify-between px-4 py-3">
              <p class="ui-stat-label">{{ t('driverRides.earningsLabel') }}</p>
              <div class="text-end">
                <p class="text-sm font-bold tabular-nums text-sky-300">{{ fmtMoney(earnings.ride_earned) }}</p>
                <p class="text-[11px] text-slate-400">{{ earnings.rides_completed === 1 ? t('driverRides.earningsCount_one', { n: earnings.rides_completed }) : t('driverRides.earningsCount_other', { n: earnings.rides_completed }) }}</p>
              </div>
            </div>
            <!-- Cash-out -->
            <div class="border-t border-slate-700/40 p-4 space-y-3">
              <div class="flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <p class="ui-stat-label">{{ t('driver.available') }}</p>
                  <p class="mt-1 text-xl font-bold tabular-nums text-white">{{ fmtMoney(earnings.available) }}</p>
                </div>
                <button
                  v-if="!cashout"
                  class="ui-btn-primary ui-press shrink-0 px-4 py-2 text-sm disabled:opacity-50"
                  :disabled="!earnings.can_cash_out || busy || (earningsBreakdownView && earningsBreakdownView.cashoutBlockedByHeld)"
                  @click="requestCashout"
                >{{ t('driver.cashOut') }}</button>
              </div>
              <p v-if="!earnings.can_cash_out && !cashout" class="text-[11px] text-slate-500">
                {{ t('driver.cashOutMin', { amount: fmtMoney(earnings.cashout_min) }) }}
              </p>
              <p
                v-if="earningsBreakdownView && earningsBreakdownView.cashoutBlockedByHeld && !cashout"
                class="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs font-semibold text-red-200"
                role="alert"
              >{{ t('driver.cashOutBlockedByHeld', { held: fmtMoney(earningsBreakdownView.cashHeld), net: fmtMoney(earningsBreakdownView.netCashoutMax), min: fmtMoney(earningsBreakdownView.cashoutMin) }) }}</p>
              <p
                v-else-if="earningsBreakdownView && earningsBreakdownView.cashoutReducedByHeld && !cashout"
                class="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs font-semibold text-amber-200"
                role="alert"
              >{{ t('driver.cashOutHeldWarning', { held: fmtMoney(earningsBreakdownView.cashHeld), net: fmtMoney(earningsBreakdownView.netCashoutMax) }) }}</p>
              <!-- Active cash-out request: show the code to read to a restaurant -->
              <div v-if="cashout" class="rounded-2xl border border-emerald-500/30 bg-emerald-500/8 p-4 text-center space-y-2.5">
                <p class="text-xs font-medium text-emerald-200">{{ t('driver.cashOutShowCode', { amount: fmtMoney(cashout.amount) }) }}</p>
                <p class="my-1 text-4xl font-bold tracking-[0.35em] text-white tabular-nums">
                  <span class="sr-only">{{ t('driver.cashOutCode') }}: </span>{{ cashout.code }}
                </p>
                <p
                  v-if="cashout.expires_at"
                  class="text-[11px] font-medium"
                  :class="cashoutSecondsLeft <= 60 ? 'text-red-300' : 'text-emerald-300/70'"
                >{{ t('driver.cashOutExpiresIn', { time: fmtCountdown(cashoutSecondsLeft) }) }}</p>
                <button
                  class="ui-btn-outline ui-press px-5 py-2 text-sm"
                  :class="cancelCashoutConfirming ? 'border-red-500/60 bg-red-500/18 text-red-200' : ''"
                  :disabled="busy"
                  @click="cancelCashout"
                >
                  {{ cancelCashoutConfirming ? t('ridePage.cancelConfirmCta') : t('driver.cashOutCancel') }}
                </button>
              </div>
              <div v-if="cashoutErrorMessage" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
                <p class="text-sm text-red-300">{{ cashoutErrorMessage }}</p>
              </div>
            </div>
          </template>
        </div>
      </div>

      <!-- ── Driver performance stats strip ── -->
      <DriverPagePerformanceStats
        v-if="earnings && earnings.total_deliveries > 0"
        :earnings="earnings"
      />

      <!-- ── Driver settings accordion (vehicle picker + docs) ──
           Collapsed by default; rarely-changed controls out of the way. -->
      <div class="ui-panel p-0 overflow-hidden ui-reveal">
        <button
          class="flex w-full items-center justify-between gap-2 px-4 py-3 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
          :aria-expanded="showSettings"
          aria-controls="driver-settings-panel"
          @click="showSettings = !showSettings"
        >
          <div class="flex items-center gap-2">
            <AppIcon name="info" class="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
            <p class="text-xs font-medium text-slate-400">{{ t('driver.settingsSection') }}</p>
            <span class="text-[11px] text-slate-600">{{ t(`driverRides.vehicle${driverVehicleType.charAt(0).toUpperCase() + driverVehicleType.slice(1)}`) }}</span>
          </div>
          <AppIcon :name="showSettings ? 'chevronUp' : 'chevronDown'" class="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
        </button>
        <div id="driver-settings-panel">
          <template v-if="showSettings">
            <div class="border-t border-slate-700/30 p-4 space-y-4">
              <!-- Wave D-C: navigation app choice (remembered) -->
              <div class="space-y-2.5">
                <p class="text-xs font-medium text-slate-400">{{ t('driver.navAppLabel') }}</p>
                <div class="flex gap-2" role="group" :aria-label="t('driver.navAppLabel')">
                  <button
                    v-for="app in NAV_APPS"
                    :key="app"
                    type="button"
                    class="ui-press min-h-[48px] flex-1 rounded-xl border px-3 text-sm font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400"
                    :class="navApp === app ? 'border-emerald-500/50 bg-emerald-600/20 text-emerald-200' : 'border-slate-700 bg-slate-900/40 text-slate-300'"
                    :aria-pressed="navApp === app"
                    @click="chooseNavApp(app)"
                  >{{ t(app === 'waze' ? 'driver.navWaze' : 'driver.navGoogleMaps') }}</button>
                </div>
              </div>
              <!-- Wave D-C: low-bandwidth mode -->
              <div class="flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <p class="text-sm font-medium text-slate-200">{{ t('driver.lowBandwidth') }}</p>
                  <p class="text-[11px] text-slate-500">{{ t('driver.lowBandwidthHint') }}</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  :aria-checked="lowBandwidth"
                  :aria-label="t('driver.lowBandwidth')"
                  class="ui-press min-h-[48px] shrink-0 rounded-full border px-4 text-sm font-bold focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400"
                  :class="lowBandwidth ? 'border-emerald-500/50 bg-emerald-600/25 text-emerald-200' : 'border-slate-600 text-slate-300'"
                  @click="toggleLowBandwidth"
                >{{ lowBandwidth ? t('driver.online') : t('driver.offline') }}</button>
              </div>
              <!-- Vehicle-type picker -->
              <div class="space-y-2.5">
                <div class="flex items-center justify-between gap-2">
                  <p class="text-xs font-medium text-slate-400">{{ t('driverRides.vehicleTypeLabel') }}</p>
                  <p class="text-[11px]" :class="driverVehicleType === 'car' ? 'text-emerald-400' : 'text-amber-400'">{{ t('driverRides.vehicleTypeHint') }}</p>
                </div>
                <div class="flex gap-2" role="group" :aria-label="t('driverRides.vehicleTypeLabel')">
                  <button
                    v-for="vt in VEHICLE_TYPES"
                    :key="vt.value"
                    class="ui-press flex-1 rounded-xl border px-3 py-2 text-sm font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
                    :class="driverVehicleType === vt.value
                      ? 'border-emerald-500/50 bg-emerald-600/20 text-emerald-300'
                      : 'border-slate-700 bg-slate-900/40 text-slate-400 hover:border-slate-600 hover:text-slate-200'"
                    :aria-pressed="driverVehicleType === vt.value"
                    :disabled="busy"
                    @click="setVehicleType(vt.value)"
                  >
                    {{ t(vt.label) }}
                  </button>
                </div>
              </div>

              <!-- Papers checklist: all four docs, every vehicle type
                   (21 Dec 2026 — moto drivers were locked out before) -->
              <div class="space-y-3">
                <div v-if="driverVehicleType === 'car' && driverCarApproved" class="flex items-center gap-2">
                  <span class="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/15 px-3 py-1 text-xs font-semibold text-emerald-300">
                    <AppIcon name="check" class="h-3.5 w-3.5" aria-hidden="true" />
                    {{ t('driverDocs.approved') }}
                  </span>
                </div>
                <DriverPapersChecklist
                  :papers="driverPapers"
                  :uploading="uploadingDoc"
                  :uploading-kind="uploadingDocKind"
                  @upload="uploadDoc"
                />
              </div>
            </div>
          </template>
        </div>
      </div>

      <!-- Offline + no active job — go online prompt -->
      <div v-if="!activeJob && !online" class="ui-panel p-5 space-y-4 ui-reveal text-center">
        <div class="flex h-14 w-14 items-center justify-center rounded-full bg-slate-800/80 mx-auto">
          <AppIcon name="truck" class="h-7 w-7 text-slate-500" aria-hidden="true" />
        </div>
        <div class="space-y-1">
          <p class="text-sm font-semibold text-slate-100">{{ t('driver.offlineTitle') }}</p>
          <p class="text-[12px] text-slate-400">{{ t('driver.offlineHint') }}</p>
        </div>
        <!-- Quick checklist before going online -->
        <ul class="mx-auto max-w-[240px] space-y-1.5 text-start text-[12px] text-slate-400">
          <li class="flex items-center gap-2" :class="!geoError ? 'text-emerald-400' : 'text-amber-400'">
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4 shrink-0" aria-hidden="true">
              <template v-if="!geoError"><path d="M3.5 8.5l3 3 6-6"/></template>
              <template v-else><path d="M3 3l10 10M13 3 3 13"/></template>
            </svg>
            {{ geoError ? t('driver.offlineCheckGPS') : t('driver.offlineGPSOk') }}
          </li>
          <li class="flex items-center gap-2 text-emerald-400">
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4 shrink-0" aria-hidden="true"><path d="M3.5 8.5l3 3 6-6"/></svg>
            {{ t('driver.offlineCheckProfile') }}
          </li>
        </ul>
        <button
          class="ui-btn-primary mx-auto w-full max-w-[200px] py-2.5 text-sm font-semibold"
          :disabled="busy"
          @click="toggleOnline"
        >{{ t('driver.goOnline') }}</button>
      </div>

      <!-- ── Rides section (car drivers only, while online and no active delivery) ── -->
      <template v-if="online && !activeJob && driverVehicleType === 'car'">
        <!-- Waiting-for-car-approval notice -->
        <div
          v-if="!driverCarApproved && (driverLicenceUrl || driverInsuranceUrl)"
          class="ui-panel p-4 flex items-start gap-3 ui-reveal"
        >
          <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
          <p class="text-sm text-amber-200">{{ t('driverRides.waitingCarApproval') }}</p>
        </div>

        <!-- Rate last passenger inline card -->
        <div
          v-if="lastCompleted && lastCompleted.driver_rider_rating == null && !riderRateDone"
          class="ui-panel p-4 space-y-3 ui-reveal"
        >
          <p class="text-sm font-semibold text-slate-100">{{ t('driverRides.lastRideTitle') }}</p>
          <p class="text-xs text-slate-400">{{ t('driverRides.rateRider') }}</p>
          <div class="flex items-center gap-1" role="group" :aria-label="t('driverRides.rateRider')">
            <button
              v-for="n in 5" :key="n" type="button"
              class="ui-press text-3xl leading-none transition-transform hover:scale-110 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-400"
              :class="n <= riderRatingScore ? 'text-amber-400' : 'text-slate-600'"
              :aria-label="t('common.rateNStars', { n })"
              @click="riderRatingScore = n"
            >★</button>
          </div>
          <button
            class="ui-btn-primary ui-press inline-flex items-center gap-2 px-4 py-2 text-sm disabled:opacity-50"
            :disabled="!riderRatingScore || submittingRiderRating"
            :aria-busy="submittingRiderRating"
            @click="submitRiderRating"
          >
            <svg v-if="submittingRiderRating" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ submittingRiderRating ? t('common.loading') : t('driver.rateSubmit') }}
          </button>
        </div>

        <!-- Active ride card -->
        <div v-if="activeRide" class="ui-panel p-0 overflow-hidden ui-reveal">
          <div class="flex items-center justify-between gap-2 border-b border-slate-700/40 px-4 py-3">
            <p class="text-sm font-semibold text-slate-200">{{ t('driverRides.offersTitle') }}</p>
            <span class="ui-status-pill">{{ rideStatusLabel(activeRide.status) }}</span>
          </div>
          <div class="p-4 space-y-3">
            <!-- Pickup / dropoff addresses -->
            <div class="space-y-2">
              <a
                v-if="activeRide.pickup_address"
                :href="mapsLink(null, null, activeRide.pickup_address)"
                target="_blank" rel="noopener"
                class="flex items-center gap-3 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-3 transition-colors hover:border-slate-600/80 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
              >
                <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-amber-500/15">
                  <AppIcon name="location" class="h-4 w-4 text-amber-300" aria-hidden="true" />
                </span>
                <div class="min-w-0 flex-1">
                  <p class="text-[11px] uppercase tracking-wider text-slate-500">{{ t('ridePage.pickupLabel') }}</p>
                  <p class="truncate text-sm text-slate-200" :title="activeRide.pickup_address">{{ activeRide.pickup_address }}</p>
                </div>
                <AppIcon name="chevronRight" class="h-4 w-4 shrink-0 text-slate-600 rtl:scale-x-[-1]" aria-hidden="true" />
              </a>
              <a
                v-if="activeRide.dropoff_address"
                :href="mapsLink(null, null, activeRide.dropoff_address)"
                target="_blank" rel="noopener"
                class="flex items-center gap-3 rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-3 transition-colors hover:border-slate-600/80 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
              >
                <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-emerald-500/15">
                  <AppIcon name="location" class="h-4 w-4 text-emerald-300" aria-hidden="true" />
                </span>
                <div class="min-w-0 flex-1">
                  <p class="text-[11px] uppercase tracking-wider text-slate-500">{{ t('ridePage.dropoffLabel') }}</p>
                  <p class="truncate text-sm text-slate-200" :title="activeRide.dropoff_address">{{ activeRide.dropoff_address }}</p>
                </div>
                <AppIcon name="chevronRight" class="h-4 w-4 shrink-0 text-slate-600 rtl:scale-x-[-1]" aria-hidden="true" />
              </a>
            </div>
            <!-- Fare + payment -->
            <div class="flex items-center justify-between rounded-xl border border-emerald-700/30 bg-emerald-900/10 px-3 py-2.5">
              <span class="text-xs font-medium text-slate-400">{{ t('driverRides.fareLabel') }}</span>
              <div class="flex items-center gap-2">
                <span class="text-base font-bold tabular-nums text-emerald-300">{{ fmtMoney(activeRide.fare) }}</span>
                <span
                  v-if="activeRide.payment_method === 'cash'"
                  class="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-300"
                >{{ t('driverRides.collectCash', { amount: fmtMoney(activeRide.fare) }) }}</span>
                <span
                  v-else
                  class="rounded-full bg-emerald-500/12 px-2 py-0.5 text-[11px] font-semibold text-emerald-300"
                >{{ t('driverRides.paidWallet') }}</span>
              </div>
            </div>
            <!-- Call recipient (packages only — PII gated to own active trip) -->
            <a
              v-if="activeRide.kind === 'package' && activeRide.recipient_phone"
              :href="`tel:${activeRide.recipient_phone}`"
              class="flex items-center gap-3 rounded-xl border border-sky-700/50 bg-sky-900/20 px-3 py-3 transition-colors hover:border-sky-600/60 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400"
              :aria-label="`${t('driverRides.callRecipient')}: ${activeRide.recipient_phone}`"
            >
              <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-sky-500/15">
                <AppIcon name="phone" class="h-4 w-4 text-sky-300" aria-hidden="true" />
              </span>
              <div class="min-w-0 flex-1">
                <p class="text-[11px] uppercase tracking-wider text-slate-500">{{ t('driverRides.callRecipient') }}</p>
                <p class="truncate text-sm text-slate-200">{{ activeRide.recipient_phone }}</p>
              </div>
              <span class="shrink-0 text-xs font-semibold text-sky-300">{{ t('driver.call') }}</span>
            </a>
            <!-- Action buttons -->
            <button
              v-if="activeRide.status === 'accepted'"
              class="ui-btn-primary ui-touch-target inline-flex w-full items-center justify-center gap-2 text-sm"
              :disabled="busy"
              :aria-busy="busy"
              @click="advanceRide(activeRide.id, 'arrived')"
            >
              <svg v-if="busy" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
              {{ busy ? t('common.loading') : t('driverRides.arrivedCta') }}
            </button>
            <button
              v-else-if="activeRide.status === 'arrived'"
              class="ui-btn-primary ui-touch-target inline-flex w-full items-center justify-center gap-2 text-sm"
              :disabled="busy"
              :aria-busy="busy"
              @click="advanceRide(activeRide.id, 'in_progress')"
            >
              <svg v-if="busy" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
              <!-- Sender-handover opt-in (Wave 4): for a package on a handover-enabled
                   trip, this arrived→in_progress tap IS the 'collected / handed to
                   courier' confirmation, so label it 'Confirm pickup'. Default (flag
                   off) or a ride keeps the unchanged 'Start ride' wording; the
                   transition is identical either way. -->
              {{ busy
                ? t('common.loading')
                : (activeRide.kind === 'package' && activeRide.package_handover_milestone
                    ? t('driverRides.confirmPickupCta')
                    : t('driverRides.startCta')) }}
            </button>
            <!-- Package in_progress: inline code entry -->
            <template v-else-if="activeRide.status === 'in_progress' && activeRide.kind === 'package'">
              <div class="space-y-2">
                <label class="block text-xs font-medium text-slate-400" :for="`pkg-code-${activeRide.id}`">
                  {{ t('driverRides.enterCode') }}
                </label>
                <input
                  :id="`pkg-code-${activeRide.id}`"
                  v-model="packageCodeInput"
                  type="text"
                  inputmode="numeric"
                  maxlength="6"
                  autocomplete="one-time-code"
                  class="ui-input text-center text-lg tracking-[0.35em] font-bold tabular-nums"
                  :placeholder="t('driverRides.enterCode')"
                  :aria-label="t('driverRides.enterCode')"
                  :aria-invalid="packageCodeError ? 'true' : undefined"
                  :aria-describedby="packageCodeError ? 'driver-package-code-error' : undefined"
                  :disabled="busy"
                  @keydown.enter="submitPackageCode(activeRide.id)"
                />
                <div v-if="packageCodeError" id="driver-package-code-error" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
                  <p class="text-sm text-red-300">{{ packageCodeError }}</p>
                </div>
                <button
                  class="ui-btn-primary ui-touch-target inline-flex w-full items-center justify-center gap-2 text-sm disabled:opacity-50"
                  :disabled="busy || !packageCodeInput.trim()"
                  :aria-busy="busy"
                  @click="submitPackageCode(activeRide.id)"
                >
                  <svg v-if="busy" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                  {{ busy ? t('common.loading') : t('driverRides.codeCta') }}
                </button>
              </div>
            </template>
            <!-- Non-package in_progress: normal complete button -->
            <button
              v-else-if="activeRide.status === 'in_progress'"
              class="ui-btn-primary ui-touch-target inline-flex w-full items-center justify-center gap-2 text-sm"
              :disabled="busy"
              :aria-busy="busy"
              @click="advanceRide(activeRide.id, 'completed')"
            >
              <svg v-if="busy" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
              {{ busy ? t('common.loading') : t('driverRides.completeCta') }}
            </button>
            <!-- Release / abandon -->
            <button
              v-if="activeRide.status !== 'completed'"
              class="ui-touch-target w-full rounded-xl border border-red-500/40 px-4 py-2 text-xs text-red-300 hover:border-red-400/70 hover:text-red-200 transition-colors disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-400"
              :disabled="busy"
              @click="confirmReleaseRide"
            >
              {{ t('driverRides.abandonCta') }}
            </button>
          </div>
        </div>

        <!-- Ride offer cards -->
        <div v-else class="ui-panel p-4 space-y-3 ui-reveal">
          <div class="flex items-center justify-between gap-2">
            <p class="text-sm font-semibold text-slate-200">{{ t('driverRides.offersTitle') }}</p>
            <button
              class="ui-press ui-touch-target min-h-[44px] px-2 text-xs text-slate-400 hover:text-slate-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
              :disabled="loadingRides"
              @click="fetchRides"
            >
              {{ t('driver.refresh') }}
            </button>
          </div>
          <div v-if="loadingRides && !rideOffers.length" class="space-y-2" aria-busy="true">
            <div v-for="i in 2" :key="i" class="ui-skeleton h-24" />
          </div>
          <div v-else-if="!rideOffers.length" class="ui-empty-state text-center py-5 space-y-2">
            <AppIcon name="location" class="mx-auto h-7 w-7 text-slate-600" aria-hidden="true" />
            <p class="text-sm font-semibold text-slate-100">{{ t('driverRides.noOffers') }}</p>
          </div>
          <ul v-else class="space-y-2">
            <li
              v-for="(ride, index) in rideOffers"
              :key="ride.id"
              class="ui-reveal rounded-2xl border border-slate-700/60 bg-slate-900/40 p-3 space-y-2.5"
              :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
            >
              <!-- Pickup / dropoff row -->
              <div class="space-y-1.5">
                <p class="flex items-start gap-1.5 text-sm text-slate-200" :title="ride.pickup_address">
                  <span class="mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-amber-500/20 text-[10px] font-bold text-amber-300">A</span>
                  <span class="truncate">{{ ride.pickup_address || t('driverRides.exactAddressAfterAccept') }}</span>
                </p>
                <p class="flex items-start gap-1.5 text-sm text-slate-300" :title="ride.dropoff_address">
                  <span class="mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-emerald-500/20 text-[10px] font-bold text-emerald-300">B</span>
                  <span class="truncate">{{ ride.dropoff_address || t('driverRides.exactAddressAfterAccept') }}</span>
                </p>
              </div>
              <!-- Package badge + recipient info -->
              <template v-if="ride.kind === 'package'">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="inline-flex items-center gap-1 rounded-full bg-sky-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-sky-300">
                    <span aria-hidden="true">📦</span>{{ t('driverRides.packageBadge') }}
                  </span>
                  <span v-if="ride.recipient_name" class="text-xs text-slate-300">
                    <span class="text-slate-500">{{ t('driverRides.recipientLabel') }}:</span> {{ ride.recipient_name }}
                  </span>
                </div>
                <p v-if="ride.package_note" class="text-xs text-slate-500 leading-snug">{{ ride.package_note }}</p>
              </template>
              <!-- Meta chips: fare, distance, to-pickup, payment -->
              <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-xs text-slate-400">
                <span class="text-base font-bold tabular-nums text-emerald-300">{{ fmtMoney(ride.fare) }}</span>
                <span v-if="ride.distance_km != null" class="inline-flex items-center gap-1">
                  <AppIcon name="location" class="h-3 w-3" aria-hidden="true" />{{ t('driver.distanceKm', { km: ride.distance_km }) }}
                </span>
                <span v-if="ride.distance_to_pickup_km != null" class="inline-flex items-center gap-1 text-sky-300">
                  <AppIcon name="location" class="h-3 w-3" aria-hidden="true" />{{ t('driverRides.toPickup', { km: ride.distance_to_pickup_km }) }}
                </span>
                <span
                  v-if="ride.payment_method === 'cash'"
                  class="rounded-full bg-amber-500/15 px-2.5 py-0.5 font-semibold text-amber-300"
                >{{ t('driverRides.collectCash', { amount: fmtMoney(ride.fare) }) }}</span>
                <span
                  v-else
                  class="rounded-full bg-emerald-500/12 px-2.5 py-0.5 font-semibold text-emerald-300"
                >{{ t('driverRides.paidWallet') }}</span>
              </div>
              <!-- Accept button -->
              <button
                class="ui-btn-primary ui-touch-target w-full text-sm"
                :disabled="busy"
                @click="acceptRide(ride.id)"
              >
                {{ t('driverRides.acceptCta') }}
              </button>
            </li>
          </ul>
        </div>
      </template>

      <!-- Recent deliveries (history) -->
      <DriverPageDeliveryHistory
        :show="showHistory"
        :loading="loadingHistory"
        :items="history"
        :has-more="historyHasMore"
        :status-label="statusLabel"
        :fmt-date="fmtDate"
        :fmt-money="fmtMoney"
        @toggle="toggleHistory"
        @load-more="loadMoreHistory"
      />

      <!-- Cash-out history (resolved requests: paid / cancelled / expired) -->
      <DriverPageCashoutHistory
        :show="showCashoutHistory"
        :loading="loadingCashoutHistory"
        :items="cashoutHistory"
        :has-more="cashoutHistoryHasMore"
        :fmt-date="fmtDate"
        :fmt-money="fmtMoney"
        @toggle="toggleCashoutHistory"
        @load-more="loadMoreCashoutHistory"
      />

      <!-- Ride history (car drivers only) -->
      <DriverPageRideHistory
        v-if="driverVehicleType === 'car'"
        :show="showRideHistory"
        :loading="loadingRideHistory"
        :items="rideHistory"
        :fmt-date="fmtDate"
        :fmt-money="fmtMoney"
        @toggle="toggleRideHistory"
      />
    </template>
  </div>

  <!-- Full-screen exclusive-offer takeover (sound + haptic + countdown ring).
       Auto-opens whenever a delivery job is exclusively offered to THIS driver.
       The inline pending list above stays as the fallback for open-pool offers.
       Accept/Pass reuse the existing accept(id) / decline(id) handlers. -->
  <DriverOfferModal
    ref="offerModalRef"
    :offer="exclusiveOffer"
    :seconds-left="exclusiveOfferSeconds"
    :total-seconds="OFFER_WINDOW_SECONDS"
    :busy="busy"
    :error="errorMsg"
    :fmt-money="fmtMoney"
    :low-bandwidth="lowBandwidth"
    :active-jobs="activeJobs"
    @accept="accept"
    @pass="decline"
  />

  <!-- Cash-collected confirmation — shown briefly after a COD delivery completes. -->
  <Teleport to="body">
    <Transition name="ui-fade">
      <div
        v-if="lastCollectedCash"
        ref="driverCashBannerRef"
        class="fixed bottom-[calc(4.5rem+var(--safe-bottom))] inset-x-0 z-[1499] mx-4 flex items-center gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 backdrop-blur-sm print:hidden"
        role="status"
        aria-live="polite"
      >
        <svg viewBox="0 0 20 20" fill="currentColor" class="h-5 w-5 shrink-0 text-amber-400" aria-hidden="true"><path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm.75-11.25a.75.75 0 00-1.5 0v2.5h-2.5a.75.75 0 000 1.5h2.5v2.5a.75.75 0 001.5 0v-2.5h2.5a.75.75 0 000-1.5h-2.5v-2.5z" clip-rule="evenodd"/></svg>
        <div class="flex-1 min-w-0">
          <p class="text-sm font-bold text-amber-200">{{ t('driver.cashCollectedTitle') }}</p>
          <p class="text-lg font-bold tabular-nums text-white">{{ fmtMoney(lastCollectedCash) }}</p>
        </div>
        <button
          class="ui-press shrink-0 rounded-full p-1.5 text-amber-300/60 hover:text-amber-200"
          :aria-label="t('driver.dismissCash')"
          @click="lastCollectedCash = null"
        >
          <svg viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4" aria-hidden="true"><path d="M6.28 5.22a.75.75 0 00-1.06 1.06L8.94 10l-3.72 3.72a.75.75 0 101.06 1.06L10 11.06l3.72 3.72a.75.75 0 101.06-1.06L11.06 10l3.72-3.72a.75.75 0 00-1.06-1.06L10 8.94 6.28 5.22z"/></svg>
        </button>
      </div>
    </Transition>
  </Teleport>

  <!-- Post-delivery "Go online for the next drop" sticky CTA.
       Only shown when the driver just completed a delivery, is now offline,
       and has no active job. Dismissable. Does NOT change backend behaviour. -->
  <Teleport to="body">
    <div
      v-if="showGoOnlineCta"
      ref="driverGoOnlineBarRef"
      class="fixed bottom-0 inset-x-0 z-[1500] flex items-center gap-3 border-t border-emerald-500/30 bg-slate-950/95 px-4 py-3 backdrop-blur-sm safe-b print:hidden"
      role="status"
      aria-live="polite"
    >
      <button
        class="ui-btn-primary ui-touch-target flex-1 text-sm font-semibold shadow-lg shadow-emerald-900/40"
        @click="handleGoOnlineCta"
      >
        {{ t('driver.goOnlineNextDrop') }}
      </button>
      <button
        class="ui-press shrink-0 rounded-full p-2 text-slate-400 hover:text-slate-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
        :aria-label="t('driver.goOnlineNextDropDismiss')"
        @click="showGoOnlineCta = false"
      >
        <AppIcon name="close" class="h-5 w-5" aria-hidden="true" />
      </button>
    </div>
  </Teleport>

  <!-- Release-ride confirm modal -->
  <Teleport to="body">
    <div
      v-if="releaseRideConfirmOpen"
      class="fixed inset-0 z-[2000] flex items-end justify-center bg-black/60 p-3 backdrop-blur-sm sm:items-center"
      @click.self="releaseRideConfirmOpen = false"
    >
      <div
        ref="releaseRideDialogRef"
        role="dialog"
        aria-modal="true"
        :aria-label="t('driverRides.abandonCta')"
        tabindex="-1"
        class="w-full max-w-sm space-y-4 rounded-2xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
      >
        <p class="text-sm font-semibold text-white">{{ t('driverRides.abandonCta') }}?</p>
        <div class="flex items-center justify-end gap-2 pt-1">
          <button class="ui-btn-outline ui-press px-3 py-2 text-xs" @click="releaseRideConfirmOpen = false">
            {{ t('common.cancel') }}
          </button>
          <button
            class="ui-press inline-flex items-center gap-2 rounded-xl border border-red-500/60 px-4 py-2 text-sm font-semibold text-red-300 hover:border-red-400 disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-400"
            :disabled="busy"
            :aria-busy="busy"
            @click="releaseRide"
          >
            <svg v-if="busy" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ busy ? t('common.loading') : t('driverRides.abandonCta') }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>

  <!-- Delivery code modal (RISK FE-2) -->
  <DriverDeliveryCodeModal
    v-model:code-input="codeInput"
    v-model:code-error="codeError"
    v-model:code-error-field="codeErrorField"
    v-model:proof-photo-file="proofPhotoFile"
    v-model:cash-collected="cashCollectedInput"
    v-model:cash-state="cashStateInput"
    v-model:cash-short-reason="cashShortReasonInput"
    v-model:tendered="tenderedInput"
    :collect-cash="Boolean(activeJob?.collect_cash) || activeAmountDue > 0"
    :order-total="activeJob?.order_total || ''"
    :amount-due="activeAmountDue"
    :fmt-money="fmtMoney"
    :open="codeModalOpen"
    :submitting="codeSubmitting"
    @close="closeCodeModal"
    @submit="submitDeliveryCode"
  />

  <!-- Cash-out amount modal (RISK FE-2) -->
  <DriverCashoutModal
    v-model:amount="cashoutInput"
    v-model:error="cashoutModalError"
    :open="cashoutModalOpen"
    :busy="busy"
    :max-amount="earningsBreakdownView ? earningsBreakdownView.netCashoutMax : (earnings ? Number(earnings.available) : null)"
    :fmt-money="fmtMoney"
    @close="closeCashoutModal"
    @submit="submitCashout"
  />
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import DriverOfferModal from '../components/DriverOfferModal.vue';
import DriverPageDeliveryHistory from '../components/DriverPageDeliveryHistory.vue';
import DriverPageCashoutHistory from '../components/DriverPageCashoutHistory.vue';
import DriverPageRideHistory from '../components/DriverPageRideHistory.vue';
import DriverPagePerformanceStats from '../components/DriverPagePerformanceStats.vue';
import DriverPageActiveJob from '../components/DriverPageActiveJob.vue';
import DriverRateCustomerModal from '../components/DriverRateCustomerModal.vue';
import DriverDeliveryCodeModal from '../components/DriverDeliveryCodeModal.vue';
import DriverCashoutModal from '../components/DriverCashoutModal.vue';
import DriverCashHeldPanel from '../components/DriverCashHeldPanel.vue';
import DriverScalePanel from '../components/DriverScalePanel.vue';
import DriverQueueStatus from '../components/DriverQueueStatus.vue';
import DriverPapersChecklist from '../components/DriverPapersChecklist.vue';
import { useI18n } from '../composables/useI18n';
import { useCustomerStore } from '../stores/customer';
import { useToastStore } from '../stores/toast';
import { useCustomerPush } from '../composables/useCustomerPush';
import { useDriverRealtime } from '../composables/useDriverRealtime';
import { useWakeLock } from '../composables/useWakeLock';
import { useDriverQueueStore } from '../stores/driverQueue';
import { useDriverCashStore } from '../stores/driverCash';
import { useFocusTrap } from '../composables/useFocusTrap';
import { usePromptModal } from '../composables/usePromptModal';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useToastClearance } from '../composables/useToastClearance';
import api, { extractApiErrorMessage } from '../lib/api';
import { boundIdempotencyKey } from '../lib/idempotency';
import { formatCurrencyString } from '../lib/intlFormatters';
import { pickupLabelKey } from '../lib/deliveryVocab';
import { DRIVER_LOCALE_OPTIONS, DRIVER_DEFAULT_LOCALE } from '../i18n/config';
import { useLocaleStore } from '../stores/locale';
import {
  NAV_APPS, getNavApp, setNavApp, navigationUrl,
  getLowBandwidth, setLowBandwidth, lowBandwidthPollMs,
  getDriverLang, setDriverLang,
} from '../lib/driverPrefs';
import { offerPaymentType } from '../lib/deliveryWaveDc';
import { earningsBreakdown } from '../lib/dailyReadiness';
import { stackCapacity } from '../lib/deliveryWaveDd';
import {
  amountDue as jobAmountDue,
  HANDOVER_ERROR_CODES,
  handoverRequired,
  isFeatureUnavailable,
  nextPollMs,
} from '../lib/deliveryWaveDb';

const { t, currentLocale, setLocale } = useI18n();
const { prompt: promptModal } = usePromptModal();
const customerStore = useCustomerStore();
const toast = useToastStore();
const driverPush = useCustomerPush();

const isDriver = ref(false);
const approved = ref(false);
// D-2a: distinct "application rejected" state (is_driver is also false here, but the
// rejected screen takes priority over the generic never-applied screen — see fetchStatus).
const driverRejected = ref(false);
const driverRejectionReason = ref('');
const offerModalRef = ref(null); // template ref to DriverOfferModal (exposes enableSound)
const driverCashBannerRef = ref(null);
const driverGoOnlineBarRef = ref(null);
useToastClearance(driverCashBannerRef);
useToastClearance(driverGoOnlineBarRef);

// ── Dashboard accordion state ──────────────────────────────────────────────────
// Wallet + settings are collapsed by default so the home screen fits one view.
const showWallet = ref(false);
const showSettings = ref(false);
// Wave D-C prefs: nav app, low-bandwidth, driver language.
const navApp = ref(getNavApp());
const chooseNavApp = (app) => { navApp.value = app; setNavApp(app); };
const lowBandwidth = ref(getLowBandwidth());
const toggleLowBandwidth = () => {
  lowBandwidth.value = !lowBandwidth.value;
  setLowBandwidth(lowBandwidth.value);
  if (pollTimer) restartPoll(_currentPollMs());
};
const localeStore = useLocaleStore();
const showDriverLangAsk = ref(false);
const driverLangAskDialogRef = ref(null);
// Heavy37 A: the ask-once language dialog was aria-modal with no trap,
// Escape or focus-in (the file's only trap was release-ride). Escape
// dismisses without storing a choice, so it re-asks next visit.
useFocusTrap(driverLangAskDialogRef, showDriverLangAsk, { onEscape: () => { showDriverLangAsk.value = false; } });
const syncDriverLocaleToAccount = async (code) => {
  try {
    const { data } = await api.patch('/customer/profile/', { driver_locale: code });
    if (data?.customer && customerStore.customer) {
      customerStore.setCustomer({ ...customerStore.customer, driver_locale: data.customer.driver_locale });
    }
  } catch { /* local choice still remembered; next visit re-syncs */ }
};
const setDriverLocale = async (code) => {
  setDriverLang(code);
  if (typeof setLocale === 'function') await setLocale(code, { persist: false, userOverride: false });
  if (customerStore.isAuthenticated) syncDriverLocaleToAccount(code);
};
const chooseDriverLang = async (code) => {
  showDriverLangAsk.value = false;
  await setDriverLocale(code);
};
// Reversible default (spec decision 6 pending): a driver who never chose a
// language gets French on driver home; Darija is one tap. A stored driver
// choice or a global user override always wins.
const applyDriverLanguageDefault = async () => {
  if (typeof setLocale !== 'function') return;
  const stored = getDriverLang();
  if (stored) {
    if (currentLocale.value !== stored) await setLocale(stored, { persist: false, userOverride: false });
    return;
  }
  if (!localeStore.userOverridden && currentLocale.value !== DRIVER_DEFAULT_LOCALE) {
    await setLocale(DRIVER_DEFAULT_LOCALE, { persist: false, userOverride: false });
  }
};
// Active-job supporting detail (addresses / items / call links) is collapsed
// by default — the hero already shows the primary action; detail is behind one tap.
const showActiveJobDetail = ref(false);

// First-approved welcome (one-time, dismissible). Shows once after a driver is
// approved; a localStorage flag suppresses it thereafter.
const DRIVER_WELCOMED_KEY = 'kepoli.driver.welcomed';
const driverWelcomed = ref(false);
try { driverWelcomed.value = localStorage.getItem(DRIVER_WELCOMED_KEY) === '1'; } catch (e) { void e; driverWelcomed.value = true; }
const dismissDriverWelcome = () => {
  driverWelcomed.value = true;
  try { localStorage.setItem(DRIVER_WELCOMED_KEY, '1'); } catch (e) { void e; }
};
const vehicle = ref('');
const driverPlate = ref('');
const driverZone = ref('');
const online = ref(false);
const activeJob = ref(null);
// Wave D-D: all held jobs (stack) + scale payload (destination/shift/
// support/capacity). activeJob stays the selected hero job.
const activeJobs = ref([]);
const driverScale = ref({});
const stackState = computed(() => stackCapacity(activeJobs.value, driverScale.value));
const selectActiveJob = (job) => { activeJob.value = job; };
const applyScalePayload = (data) => {
  if (!data || typeof data !== 'object') return;
  const keys = [
    'destination_lat', 'destination_lng', 'destination_label',
    'destination_radius_km', 'destination_filter_enabled',
    'support_phone', 'support_whatsapp', 'support_whatsapp_url',
    'support_configured', 'shift_has_schedule', 'shift_in_shift',
    'shift_enforcement_enabled', 'shift_next_start', 'shift_timezone',
    'active_count', 'max_active_jobs', 'has_capacity', 'active_job_ids',
  ];
  const picked = {};
  keys.forEach((k) => { if (k in data) picked[k] = data[k]; });
  if (Object.keys(picked).length) driverScale.value = { ...driverScale.value, ...picked };
};
const onScaleUpdated = (data) => {
  applyScalePayload(data);
  fetchJobs();
};
const pendingJobs = ref([]);

// Wave D-A: persisted offline action queue + cash-in-hand. The queue store
// owns accept/status/delivered writes so a dead-zone tap (or an app kill at
// the door) cannot lose the delivery code, cash amount, or proof photo.
const queueStore = useDriverQueueStore();
const cashStore = useDriverCashStore();
// Wave D-B: optimistic contact-attempt counts per job (no-show evidence),
// handover-code retry state, explicit cash-close state.
const localContactAttempts = ref({});
const handoverForced = ref(false);
const handoverNeedsOverride = ref(false);
const handoverError = ref('');
const cashStateInput = ref('full');
const cashShortReasonInput = ref('');
const tenderedInput = ref('');

// Push subscribe failure is surfaced (banner + re-subscribe), never silently
// swallowed: screen-off offer delivery depends on it.
const pushAttempted = ref(false);
const pushNeedsAttention = computed(
  () => online.value && pushAttempted.value && !driverPush.subscribed.value,
);
const attemptPushSubscribe = async () => {
  pushAttempted.value = true;
  try {
    const res = await driverPush.subscribe();
    if (res && !res.ok && res.reason !== 'busy') {
      toast.show(t('driver.pushUnavailable'), 'error', 5000);
    }
    return res;
  } catch { /* lastError carries the reason; banner stays up */ return null; }
};
const ensurePushOnOnline = async () => {
  pushAttempted.value = true;
  try {
    if (driverPush.subscribed.value) await driverPush.autoRestore();
    else if (driverPush.permission.value === 'granted') await driverPush.subscribe();
    // Permission not granted yet: leave the banner up — its button is the
    // user gesture the permission prompt needs.
  } catch { /* surfaced via the banner */ }
};

// ── Job-offer audio alert ────────────────────────────────────────────────────
const DRIVER_SOUND_KEY = typeof window === 'undefined' ? 'driver:sound' : `driver:sound:${window.location.hostname}`;
const driverSoundOn = ref((() => { try { return localStorage.getItem(DRIVER_SOUND_KEY) !== 'off'; } catch { return true; } })());
watch(driverSoundOn, (v) => { try { localStorage.setItem(DRIVER_SOUND_KEY, v ? 'on' : 'off'); } catch { /* ignore */ } });
const _driverKnownJobIds = new Set();
const _playJobAlert = () => {
  if (!driverSoundOn.value) return;
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    [0, 0.15, 0.30].forEach((delay, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain); gain.connect(ctx.destination);
      osc.type = 'sine';
      osc.frequency.setValueAtTime([600, 900, 600][i], ctx.currentTime + delay);
      gain.gain.setValueAtTime(0.4, ctx.currentTime + delay);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + delay + 0.2);
      osc.start(ctx.currentTime + delay); osc.stop(ctx.currentTime + delay + 0.2);
    });
  } catch { /* blocked */ }
};
const _checkNewJobs = (jobs) => {
  if (!_driverKnownJobIds.size) { jobs.forEach(j => _driverKnownJobIds.add(j.id)); return; }
  const hasNew = jobs.some(j => !_driverKnownJobIds.has(j.id));
  jobs.forEach(j => _driverKnownJobIds.add(j.id));
  if (hasNew) _playJobAlert();
};
watch(pendingJobs, _checkNewJobs, { deep: false });

// Auto-expand active-job detail the first time a job arrives so the driver can
// orient themselves, then collapse automatically when it clears.
watch(
  () => activeJob.value?.id,
  (newId, oldId) => {
    if (newId && !oldId) showActiveJobDetail.value = true;
    if (!newId) showActiveJobDetail.value = false;
  },
);

// ── Rides (ride-hailing) ─────────────────────────────────────────────────────
const driverVehicleType = ref('motorbike'); // populated from /driver/status/
const rideOffers = ref([]);
const activeRide = ref(null);
// Screen-off idle (Wave D-A P0 #5): wake-lock while online — waiting for an
// offer counts, not only an active job — released on offline, and dropped
// on low battery unless a job/ride is actually in progress.
useWakeLock({
  enabled: online,
  essential: () => Boolean(activeJob.value || activeRide.value),
});
const loadingRides = ref(false);
const releaseRideConfirmOpen = ref(false);
const releaseRideDialogRef = ref(null);
useFocusTrap(releaseRideDialogRef, releaseRideConfirmOpen, { onEscape: () => { releaseRideConfirmOpen.value = false; } }); // D-8: Tab focus-trap

// ── Package handover code (inline on ride completion) ─────────────────────────
const packageCodeInput = ref('');
const packageCodeError = ref('');

// ── Car documents ─────────────────────────────────────────────────────────────
const driverCarApproved = ref(false);
const driverLicenceUrl = ref('');
const driverInsuranceUrl = ref('');
const uploadingDoc = ref(false);
const uploadingDocKind = ref('');
const { confirm } = useConfirmModal();
// Papers checklist state (21 Dec 2026): all four docs, every vehicle type.
const driverPapers = ref({ id: false, licence: false, insurance: false, registration: false });
const driverStatus = ref('none');
const applyVehicleType = ref('motorbike');

// ── Rate last passenger (from last_completed window) ──────────────────────────
const lastCompleted = ref(null);
const riderRatingScore = ref(0);
const riderRateDone = ref(false);
const submittingRiderRating = ref(false);

const VEHICLE_TYPES = [
  { value: 'car', label: 'driverRides.vehicleCar' },
  { value: 'motorbike', label: 'driverRides.vehicleMotorbike' },
  { value: 'bicycle', label: 'driverRides.vehicleBicycle' },
];

// Ride statuses that aren't shown as a driver-facing CTA above reuse the canonical
// translated ride-status set (adminRides.status*) so none leaks the raw enum token.
const RIDE_STATUS_LABELS = {
  scheduled: 'adminRides.statusScheduled',
  accepted: 'adminRides.statusAccepted',
  completed: 'adminRides.statusCompleted',
  cancelled: 'adminRides.statusCancelled',
};
const rideStatusLabel = (s) => {
  if (s === 'searching') return t('driver.online'); // "on the way"
  if (s === 'arrived') return t('driverRides.arrivedCta');
  if (s === 'in_progress') return t('driverRides.startCta');
  return RIDE_STATUS_LABELS[s] ? t(RIDE_STATUS_LABELS[s]) : s;
};

// ── Install-first PWA — drivers work from the installed app ──────────────────────
const isStandalone = ref(
  typeof window !== 'undefined' && (
    window.matchMedia?.('(display-mode: standalone)').matches || window.navigator.standalone === true
  )
);
const continueInBrowser = ref(false);
const canInstall = ref(false);
let deferredInstallPrompt = null;
const onBeforeInstallPrompt = (e) => {
  e.preventDefault();           // stash it so we can trigger our own button
  deferredInstallPrompt = e;
  canInstall.value = true;
};
const onAppInstalled = () => {
  canInstall.value = false;
  isStandalone.value = true;
};
const promptInstall = async () => {
  if (!deferredInstallPrompt) return;
  deferredInstallPrompt.prompt();
  try { await deferredInstallPrompt.userChoice; } catch { /* ignore */ }
  deferredInstallPrompt = null;
  canInstall.value = false;
};
const busy = ref(false);
const loadingJobs = ref(false);
const errorMsg = ref('');
const geoError = ref('');

let pollTimer = null;
let geoWatchId = null;
let lastPositionSent = 0;

// ── Item B: shared countdown clock for offer expiry chips ─────────────────────
// A single 1-second interval keeps all chips in sync without N timers.
const offerNow = ref(Date.now());
let offerCountdownTimer = null;
// Remaining seconds for an offer — computed against the shared clock.
const offerSecondsLeft = (isoExpiry) => {
  if (!isoExpiry) return 0;
  return Math.max(0, Math.round((Date.parse(isoExpiry) - offerNow.value) / 1000));
};

// ── Full-screen exclusive-offer takeover ──────────────────────────────────────
// The takeover only fires for an offer EXCLUSIVELY offered to this driver with a
// live deadline (offered_to_me + a future offer_expires_at). Open-pool offers keep
// using the inline list (the fallback). Typical exclusive offer window in seconds —
// sizes the countdown ring's "full" state at the start.
const OFFER_WINDOW_SECONDS = 60; // Gap-hunt 2026-11-22 (D G14): match server offer TTL (dispatch.py:36)
const exclusiveOffer = computed(() => {
  // Wave D-D: a stacked offer still takes over while capacity remains;
  // at capacity it never interrupts the held jobs.
  if (!stackState.value.hasCapacity) return null;
  return (
    pendingJobs.value.find(
      (j) => j.offered_to_me && j.offer_expires_at && offerSecondsLeft(j.offer_expires_at) > 0,
    ) || null
  );
});
const exclusiveOfferSeconds = computed(() =>
  exclusiveOffer.value ? offerSecondsLeft(exclusiveOffer.value.offer_expires_at) : 0,
);

// Clear a stale accept/decline error when a DIFFERENT exclusive offer takes over
// the screen, so the fresh offer never carries the previous one's failure message
// (accept()/decline() only reset errorMsg on the driver's own tap). A failed tap
// on the SAME offer keeps its error visible (id unchanged → watcher doesn't fire),
// letting the driver see why it failed and retry or pass.
watch(
  () => exclusiveOffer.value?.id,
  (id, prevId) => {
    if (id != null && id !== prevId) errorMsg.value = '';
  },
);

// ── Item D: post-delivery "go online for next drop" sticky CTA ────────────────
const showGoOnlineCta = ref(false);
const lastCollectedCash = ref(null); // amount collected on last COD delivery
const handleGoOnlineCta = async () => {
  showGoOnlineCta.value = false;
  lastCollectedCash.value = null;
  await toggleOnline();
};

const fmtMoney = (v) =>
  formatCurrencyString(currentLocale.value, v, 'MAD', { maximumFractionDigits: 2 });

const fmtDate = (iso) => {
  if (!iso) return '';
  try {
    return new Date(iso).toLocaleDateString(currentLocale.value || undefined, { month: 'short', day: 'numeric' });
  } catch {
    return '';
  }
};

// Owner's food-ready ETA for the active job → { clock: "14:30", mins: 12 }, so the
// driver can time their arrival at the restaurant. Null when no estimate is set.
const activeReadyEta = computed(() => {
  const iso = activeJob.value?.food_ready_at;
  if (!iso) return null;
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return null;
  let clock;
  try {
    clock = new Date(ts).toLocaleTimeString(currentLocale.value || undefined, { hour: '2-digit', minute: '2-digit' });
  } catch {
    clock = '';
  }
  return { clock, mins: Math.round((ts - Date.now()) / 60000) };
});

// Recent deliveries (history) — lazy-loaded the first time the driver expands it.
const showHistory = ref(false);
const history = ref([]);
const loadingHistory = ref(false);
const historyPage = ref(1);
const historyHasMore = ref(false);
const fetchHistory = async (page = 1) => {
  loadingHistory.value = true;
  try {
    const { data } = await api.get(`/driver/deliveries/?page=${page}`);
    const incoming = Array.isArray(data.results) ? data.results : [];
    history.value = page === 1 ? incoming : [...history.value, ...incoming];
    historyHasMore.value = Boolean(data.has_more);
    historyPage.value = page;
  } catch {
    /* keep last */
  } finally {
    loadingHistory.value = false;
  }
};
const loadMoreHistory = () => fetchHistory(historyPage.value + 1);
const toggleHistory = () => {
  showHistory.value = !showHistory.value;
  if (showHistory.value && !history.value.length) fetchHistory(1);
};

// D-3: Cash-out history (resolved requests — paid/cancelled/expired) — lazy-loaded
// the first time the driver expands it, mirroring the Recent Deliveries accordion.
const showCashoutHistory = ref(false);
const cashoutHistory = ref([]);
const loadingCashoutHistory = ref(false);
const cashoutHistoryPage = ref(1);
const cashoutHistoryHasMore = ref(false);
const fetchCashoutHistory = async (page = 1) => {
  loadingCashoutHistory.value = true;
  try {
    const { data } = await api.get(`/driver/cashout/history/?page=${page}`);
    const incoming = Array.isArray(data.results) ? data.results : [];
    cashoutHistory.value = page === 1 ? incoming : [...cashoutHistory.value, ...incoming];
    cashoutHistoryHasMore.value = Boolean(data.has_more);
    cashoutHistoryPage.value = page;
  } catch {
    /* keep last */
  } finally {
    loadingCashoutHistory.value = false;
  }
};
const loadMoreCashoutHistory = () => fetchCashoutHistory(cashoutHistoryPage.value + 1);
const toggleCashoutHistory = () => {
  showCashoutHistory.value = !showCashoutHistory.value;
  if (showCashoutHistory.value && !cashoutHistory.value.length) fetchCashoutHistory(1);
};

// Ride history (driver's completed/cancelled rides) — lazy-loaded on first expand.
const showRideHistory = ref(false);
const rideHistory = ref([]);
const loadingRideHistory = ref(false);
const fetchRideHistory = async () => {
  loadingRideHistory.value = true;
  try {
    const { data } = await api.get('/driver/rides/history/');
    rideHistory.value = Array.isArray(data) ? data : [];
  } catch {
    /* keep last */
  } finally {
    loadingRideHistory.value = false;
  }
};
const toggleRideHistory = () => {
  showRideHistory.value = !showRideHistory.value;
  if (showRideHistory.value && !rideHistory.value.length) fetchRideHistory();
};

const STATUS_LABELS = {
  assigned: 'driver.statusAssigned',
  at_restaurant: 'driver.statusAtRestaurant',
  picked_up: 'driver.statusPickedUp',
  arrived_at_customer: 'driver.statusArrived',
  returning: 'driver.statusReturning',
  returned: 'driver.statusReturned',
  delivered: 'driver.statusDelivered',
  failed: 'driver.statusFailed',
};
// at_restaurant label branches on the active job's business_type via deliveryVocab.
const statusLabel = (s, businessType) => {
  if (s === 'at_restaurant') return t(pickupLabelKey(businessType, 'at'));
  return t(STATUS_LABELS[s] || 'driver.statusAssigned');
};

// Next forward transition for the active job's current status.
// The button label for "go to at_restaurant" also branches on business_type.
const nextAction = computed(() => {
  const job = activeJob.value;
  if (!job) return null;
  const bt = job.business_type;
  const NEXT = {
    assigned: { to: 'at_restaurant', label: pickupLabelKey(bt, 'collect') },
    at_restaurant: { to: 'picked_up', label: 'driver.actionPickedUp' },
    picked_up: { to: 'delivered', label: 'driver.actionDelivered' },
    arrived_at_customer: { to: 'delivered', label: 'driver.actionDelivered' },
  };
  const n = NEXT[job.status];
  return n ? { to: n.to, label: t(n.label) } : null;
});

const mapsLink = (lat, lng, address) => navigationUrl(navApp.value, lat, lng, address);

// Correct-leg navigate link for the active-job hero.
// Before pickup (assigned / at_restaurant) → link to pickup location.
// After pickup (picked_up / en-route to customer) → link to dropoff location.
// Returns null when there is no active job or no coordinates/address to navigate to.
const activeJobNavigateHref = computed(() => {
  const job = activeJob.value;
  if (!job) return null;
  const beforePickup = ['assigned', 'at_restaurant', 'returning', 'returned'].includes(job.status);
  if (beforePickup) {
    if (job.pickup_lat != null && job.pickup_lng != null) return mapsLink(job.pickup_lat, job.pickup_lng, null);
    if (job.pickup_address) return mapsLink(null, null, job.pickup_address);
  } else {
    if (job.delivery_lat != null && job.delivery_lng != null) return mapsLink(job.delivery_lat, job.delivery_lng, null);
    if (job.delivery_address) return mapsLink(null, null, job.delivery_address);
  }
  return null;
});

const earnings = ref(null);
const earningsBreakdownView = computed(() =>
  earningsBreakdown(earnings.value, cashStore.known ? cashStore.cashHeld : null),
);
const activeAmountDue = computed(() => jobAmountDue(activeJob.value));
const fetchEarnings = async () => {
  try {
    const { data } = await api.get('/driver/earnings/');
    earnings.value = data;
    cashStore.applyCashPayload(data);
    applyScalePayload(data);
  } catch {
    // Keep the last-known earnings on a transient blip. Nulling it collapses the whole
    // wallet + cash-out + stats block (rendered under v-if="earnings"), locking the driver
    // out of cashing out until they complete another job or reload — a common failure right
    // after a delivery on a flaky mobile connection.
  }
};

// ── Delivery-code modal (replaces window.prompt) ─────────────────────────────────
const codeModalOpen = ref(false);
const codeInput = ref('');
const codeError = ref('');
const codeErrorField = ref(''); // Heavy33-A: field codeError names
const codeSubmitting = ref(false);
// The delivery-code modal UI (dialog + focus trap + proof-photo lifecycle) lives in
// DriverDeliveryCodeModal; the parent keeps the code / error / selected-file state
// (read by submitDeliveryCode) and the open / return-focus handling.
const proofPhotoFile = ref(null);   // File object selected by the camera (set by the modal)
const cashCollectedInput = ref(''); // R6-10: cash actually collected on handover (prefilled with the order total)
let _codeReturnFocus = null;

const closeCodeModal = (force = false) => {
  if (codeSubmitting.value && !force) return;
  codeModalOpen.value = false;
  _codeReturnFocus?.focus();
  _codeReturnFocus = null;
};

// After a terminal job transition (delivered OR failed) the driver STAYS online
// (continuous availability — the backend no longer force-offlines after a drop).
// Re-sync the real online/geo state from the server so we reconcile any server-side
// change (e.g. a stale-GPS sweep that offlined the driver) rather than assuming a
// state client-side.
const _syncOnlineAfterTerminal = async () => {
  const wasOnline = online.value;
  await fetchStatus();
  if (online.value) {
    if (!wasOnline) startGeo(); // server says still online — keep tracking location
  } else {
    stopGeo();
  }
};

const _afterDelivered = async (data, job) => {
  closeCodeModal(true);
  if (data.is_terminal) {
    if ((job?.collect_cash || jobAmountDue(job) > 0) && cashStateInput.value !== 'refused') {
      // Show what the driver actually collected, not the amount due — a
      // short payment must stay visible (the order stays UNPAID).
      lastCollectedCash.value = cashStateInput.value === 'full'
        ? String(jobAmountDue(job))
        : cashCollectedInput.value.trim();
    }
    activeJob.value = null;
    await _syncOnlineAfterTerminal();
    toast.show(t('driver.deliveredToast'), 'success');
    // Only prompt to go online if the sync shows the driver actually ended up offline
    // (e.g. a stale-GPS sweep) — normally they stay online across jobs.
    showGoOnlineCta.value = !online.value;
    if (job && job.restaurant_slug) openCustomerRating(job);
    await fetchJobs();
    fetchEarnings();
    cashStore.fetchCashHeld();
  } else {
    activeJob.value = data;
  }
};

const submitDeliveryCode = async () => {
  // Defense-in-depth: block re-entry (e.g. an Enter keypress) while a submit is in flight,
  // mirroring the `:submitting="codeSubmitting"` state that disables the modal's submit button.
  if (codeSubmitting.value) return;
  const code = codeInput.value.trim();
  // Must have either a code or a proof photo.
  if (!code && !proofPhotoFile.value) {
    codeError.value = t('driver.enterDeliveryCode');
    codeErrorField.value = 'code';
    return;
  }
  const job = activeJob.value;
  if (!job) return;
  // Wave D-B: cash state is explicit (full/partial/refused) and the collected
  // amount is always sent for a COD close — an omitted field no longer means
  // "collected in full" on the backend.
  const _due = jobAmountDue(job);
  const _isCod = Boolean(job?.collect_cash) || _due > 0;
  const _cash = !_isCod
    ? ''
    : cashStateInput.value === 'full'
      ? String(_due)
      : cashStateInput.value === 'refused'
        ? '0'
        : cashCollectedInput.value.trim();
  if (_isCod && cashStateInput.value !== 'full'
      && cashShortReasonInput.value.trim().length < 3) {
    codeError.value = t('driver.cashShortReasonRequired');
    codeErrorField.value = 'cashShortReason';
    return;
  }
  if (_isCod && cashStateInput.value === 'partial' && !_cash) {
    // Validate BEFORE setting codeSubmitting: returning with the flag set
    // wedged the modal (submit disabled + early-return) even after
    // close/reopen, so a COD delivery could never be closed.
    codeError.value = t('driver.cashPartialAmountRequired');
    codeErrorField.value = 'cashCollected';
    return;
  }
  codeError.value = '';
  codeErrorField.value = '';
  codeSubmitting.value = true;
  try {
    // Through the offline queue: a dead-zone close (code + cash, or proof
    // photo + cash) is persisted and replayed idempotently on reconnect.
    // A wrong code is a permanent error and still surfaces immediately.
    const payload = { status: 'delivered' };
    if (code) payload.code = code;
    if (_isCod) {
      // BE contract: explicit cash_collected always; full also sends the
      // confirm flag so an omitted amount can never read as full.
      payload.cash_collected = _cash;
      if (cashStateInput.value === 'full') payload.confirm_cash_collected_full = true;
      if (cashStateInput.value !== 'full') {
        payload.cash_short_reason = cashShortReasonInput.value.trim();
      }
    }
    // Photo proof is GPS-checked at the door (21 Dec 2026): send a
    // FRESH judged fix (coords + accuracy) with the close; a stale
    // lastKnownPos is omitted so the BE stored-fix fallback decides
    // (Next7-C: accuracy was dropped, age was unbounded).
    Object.assign(payload, transitionGpsPayload());
    const result = await queueStore.submit(
      { kind: 'delivered', jobId: job.id, payload },
      { photoFile: proofPhotoFile.value },
    );
    if (result.queued) {
      if (_isCod && Number(_cash) > 0) lastCollectedCash.value = _cash;
      proofPhotoFile.value = null;
      codeInput.value = '';
      closeCodeModal(true);
      activeJob.value = null;
      toast.show(t('driver.queuedToast'), 'info', 4000);
    } else {
      await _afterDelivered(result.data, job);
    }
  } catch (err) {
    const errCode = err?.response?.data?.code;
    if (err?.code === 'photo_too_large') {
      codeError.value = t('driver.photoTooLarge');
      codeErrorField.value = 'proofPhoto';
    } else {
      codeError.value = errCode === 'bad_delivery_code'
        ? t('driver.badDeliveryCode')
        : extractApiErrorMessage(err, t('driver.errorGeneric'));
      codeErrorField.value = errCode === 'bad_delivery_code' ? 'code' : '';
    }
  } finally {
    codeSubmitting.value = false;
  }
};

// D-10: distinct copy per backend error `code` for the cash-out request/cancel flow
// (e.g. lockout / not_approved / stale-ish codes), instead of one generic message.
const CASHOUT_ERROR_KEYS = {
  not_approved: 'driver.cashOutErrorNotApproved',
  below_min: 'driver.cashOutErrorBelowMin',
  bad_amount: 'driver.cashOutErrorBadAmount',
  already_pending: 'driver.cashOutErrorAlreadyPending',
  locked: 'driver.cashOutErrorLocked',
  retry: 'driver.cashOutErrorRetry',
};
const cashoutErrorMessageFor = (err) => {
  const code = err?.response?.data?.code;
  if (code === 'cashout_exceeds_net_of_cod_held') {
    const b = earningsBreakdownView.value;
    return t('driver.cashOutBlockedByHeld', {
      held: fmtMoney(err?.response?.data?.cash_held ?? b?.cashHeld ?? 0),
      net: fmtMoney(err?.response?.data?.net_available ?? err?.response?.data?.net ?? b?.netCashoutMax ?? 0),
      min: fmtMoney(b?.cashoutMin ?? earnings.value?.cashout_min ?? 0),
    });
  }
  const retryAfter = err?.response?.data?.retry_after;
  if (code === 'locked' && retryAfter) return t('driver.cashOutErrorLockedRetry', { seconds: retryAfter });
  if (code && CASHOUT_ERROR_KEYS[code]) return t(CASHOUT_ERROR_KEYS[code]);
  // C-06: never surface raw backend `detail` — a known `code` maps to its
  // localized apiClient message via the shared extractor; anything else shows
  // the localized generic fallback.
  return extractApiErrorMessage(err, t('driver.errorGeneric'));
};

// ── Cash-out modal (replaces window.prompt) ───────────────────────────────────────
const cashoutModalOpen = ref(false);
const cashoutInput = ref('');
const cashoutModalError = ref('');
// The cash-out modal UI (dialog + focus trap) lives in DriverCashoutModal; the parent
// keeps the amount / error state (read+written by submitCashout) and open/return-focus.
let _cashoutReturnFocus = null;
// Payload-bound cash-out create key: a lost-response retry replays the
// same request/code; editing the amount mints a fresh key.
let cashoutKey = null;

const closeCashoutModal = (force = false) => {
  if (busy.value && !force) return; // heavy32-A: cash-out POST in flight (success forces)
  cashoutModalOpen.value = false;
  _cashoutReturnFocus?.focus();
  _cashoutReturnFocus = null;
};

const submitCashout = async () => {
  if (busy.value) return; // Enter in the modal bypasses the disabled button
  const amount = Number(String(cashoutInput.value).replace(',', '.'));
  if (!Number.isFinite(amount) || amount <= 0) {
    cashoutModalError.value = t('driver.cashoutInvalidAmount');
    return;
  }
  cashoutModalError.value = '';
  busy.value = true;
  cashoutKey = boundIdempotencyKey(cashoutKey, [amount.toFixed(2)]);
  try {
    const { data } = await api.post('/driver/cashout/', {
      amount, idempotency_key: cashoutKey.key,
    });
    cashoutKey = null; // confirmed — next cash-out gets a fresh key
    cashout.value = data;
    closeCashoutModal(true);
    toast.show(t('driver.cashOutSubmitted'), 'success');
  } catch (err) {
    cashoutModalError.value = cashoutErrorMessageFor(err);
  } finally {
    busy.value = false;
  }
};

// ── Cash-out: redeem wallet balance for cash at a restaurant ─────────────────────
const cashout = ref(null); // current pending request { id, amount, code, ... }
// D-6: remaining seconds on the displayed code, driven by the shared 1s offer clock
// (offerNow / offerSecondsLeft) so we don't spin up a second timer.
const cashoutSecondsLeft = computed(() =>
  cashout.value?.expires_at ? offerSecondsLeft(cashout.value.expires_at) : 0,
);
const fmtCountdown = (secs) => {
  const s = Math.max(0, secs);
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, '0')}`;
};
// D-10: cancel-flow error (request-flow errors surface inline in the cash-out modal
// via cashoutModalError instead — see submitCashout).
const cashoutErrorMessage = ref('');
const fetchCashout = async () => {
  try {
    const { data } = await api.get('/driver/cashout/');
    const wasPending = Boolean(cashout.value);
    const nowPending = data.pending || null;
    // D-4: the driver's own pending cash-out just resolved (redeemed/expired elsewhere) —
    // poll-detected since no push exists for this event yet. Only announce success;
    // history section (fetched lazily) picks up the resolved row on next expand.
    if (wasPending && !nowPending) {
      toast.show(t('driver.cashOutRedeemed'), 'success');
    }
    cashout.value = nowPending;
  } catch {
    // C-17: keep the last-good pending cash-out on a poll failure — a
    // transient network blip must not make the driver think the code
    // vanished. Only a successful response with no pending request
    // clears it (above).
    /* keep last */
  }
};
const requestCashout = () => {
  _cashoutReturnFocus = document.activeElement;
  errorMsg.value = '';
  const max = earningsBreakdownView.value
    ? earningsBreakdownView.value.netCashoutMax
    : Number(earnings.value?.available || 0);
  cashoutInput.value = String(max);
  cashoutModalError.value = '';
  cashoutModalOpen.value = true;
  // (DriverCashoutModal's focus trap moves focus to the amount input on open.)
};
// C-14: two-tap guard on cash-out cancel — a mis-tap must not cancel a money
// code with no undo. Mirrors RidePage's armCancelGuard (same 3s expiry), but
// the armed state is VISIBLE: the button text swaps to
// ridePage.cancelConfirmCta and its styling intensifies while armed, and on
// expiry the button visibly reverts to "Cancel" (no silent expiry).
const cancelCashoutConfirming = ref(false);
let _cancelCashoutGuardTimer = null;
const armCashoutCancelGuard = () => {
  cancelCashoutConfirming.value = true;
  clearTimeout(_cancelCashoutGuardTimer);
  _cancelCashoutGuardTimer = setTimeout(() => { cancelCashoutConfirming.value = false; }, 3000);
};
const clearCashoutCancelGuard = () => {
  cancelCashoutConfirming.value = false;
  clearTimeout(_cancelCashoutGuardTimer);
};
const cancelCashout = async () => {
  if (!cashout.value || busy.value) return;
  if (!cancelCashoutConfirming.value) {
    armCashoutCancelGuard();
    return;
  }
  clearCashoutCancelGuard();
  busy.value = true;
  cashoutErrorMessage.value = '';
  try {
    await api.post(`/driver/cashout/${cashout.value.id}/cancel/`);
    cashout.value = null;
  } catch (err) {
    cashoutErrorMessage.value = cashoutErrorMessageFor(err);
  } finally {
    busy.value = false;
  }
};

const fetchStatus = async () => {
  try {
    const { data } = await api.get('/driver/status/');
    isDriver.value = Boolean(data.is_driver);
    driverStatus.value = data.driver_status || 'none';
    if (data.papers) driverPapers.value = { ...driverPapers.value, ...data.papers };
    // Verification status is authoritative: a pending re-vet (doc
    // replaced / identity changed) shows the pending screen with the
    // papers checklist even while driver_approved is still set.
    approved.value = Boolean(data.driver_approved)
      && !['pending', 'rejected', 'suspended'].includes(driverStatus.value);
    online.value = Boolean(data.is_driver_online);
    if (data.driver_vehicle_type) driverVehicleType.value = data.driver_vehicle_type;
    driverCarApproved.value = Boolean(data.driver_car_approved);
    driverLicenceUrl.value = data.papers?.licence ? 'uploaded' : '';
    driverInsuranceUrl.value = data.papers?.insurance ? 'uploaded' : '';
    // D-2a: show a distinct rejected screen instead of the generic apply screen.
    driverRejected.value = Boolean(data.driver_rejected);
    driverRejectionReason.value = data.driver_rejection_reason || '';
    cashStore.applyCashPayload(data);
    applyScalePayload(data);
    if (customerStore.customer?.id) queueStore.setDriverId(customerStore.customer.id);
  } catch {
    isDriver.value = Boolean(customerStore.customer?.is_driver);
  }
};

// Dedicated busy flag for the manual "Refresh" affordance on the pending-approval
// screen — fetchStatus itself stays side-effect-free (it also runs on mount and
// after terminal transitions), so wrapping the shared `busy` in it would be wrong.
const refreshingStatus = ref(false);
const refreshStatus = async () => {
  if (refreshingStatus.value) return;
  refreshingStatus.value = true;
  try {
    await fetchStatus();
  } finally {
    refreshingStatus.value = false;
  }
};

// D-9: background poll failures were silently swallowed — surface a subtle
// "connection lost / retrying" indicator after a few consecutive misses, instead
// of leaving an extended outage invisible. Clears as soon as a poll succeeds again.
// Deliberately not a toast (would spam on every failed 5s/15s tick).
const STALE_AFTER_FAILURES = 2;
const _pollFailCount = ref(0);
const connectionStale = computed(() => _pollFailCount.value >= STALE_AFTER_FAILURES);

// Queued offline actions are the driver's latest intent: a poll that still
// shows the pre-action server state must not resurrect a delivered job or
// un-accept an accepted one. Overlay queued entries onto the fetched state.
const _applyQueuedOptimistic = () => {
  for (const entry of queueStore.queuedEntries) {
    const jobId = String(entry.jobId);
    if (entry.kind === 'accept') {
      const offered = pendingJobs.value.find((j) => String(j.id) === jobId);
      if (offered && !activeJob.value) {
        activeJob.value = { ...offered, status: 'assigned' };
        pendingJobs.value = pendingJobs.value.filter((j) => String(j.id) !== jobId);
      }
    } else if (entry.kind === 'decline') {
      pendingJobs.value = pendingJobs.value.filter((j) => String(j.id) !== jobId);
    } else if (entry.kind === 'delivered') {
      if (activeJob.value && String(activeJob.value.id) === jobId) activeJob.value = null;
    } else if (entry.kind === 'release') {
      if (activeJob.value && String(activeJob.value.id) === jobId) activeJob.value = null;
    } else if (entry.kind === 'arrived' && activeJob.value && String(activeJob.value.id) === jobId) {
      activeJob.value = { ...activeJob.value, status: 'arrived_at_customer', arrived_at_customer_at: activeJob.value.arrived_at_customer_at || new Date(entry.queuedAt).toISOString() };
    } else if (entry.kind === 'return' && activeJob.value && String(activeJob.value.id) === jobId) {
      activeJob.value = { ...activeJob.value, status: 'returning' };
    } else if (entry.kind === 'status' && activeJob.value && String(activeJob.value.id) === jobId) {
      activeJob.value = entry.payload?.status === 'failed'
        ? null
        : { ...activeJob.value, status: entry.payload?.status || activeJob.value.status };
    }
  }
};

let _jobsEtag = null;
const fetchJobs = async () => {
  if (!isDriver.value) return;
  loadingJobs.value = true;
  try {
    const res = await api.get('/driver/jobs/', {
      headers: _jobsEtag ? { 'If-None-Match': _jobsEtag } : {},
      validateStatus: (s) => s === 304 || (s >= 200 && s < 300),
    });
    if (res.status === 304) {
      _pollFailCount.value = 0; // unchanged: keep last payload
      return;
    }
    _jobsEtag = res.headers?.etag || _jobsEtag;
    const { data } = res;
    cashStore.applyCashPayload(data);
    applyScalePayload(data);
    activeJobs.value = data.active || [];
    // Keep the selected hero if still held; otherwise first held job.
    activeJob.value = activeJobs.value.find(
      (j) => activeJob.value && String(j.id) === String(activeJob.value.id),
    ) || activeJobs.value[0] || null;
    pendingJobs.value = data.pending || [];
    _applyQueuedOptimistic();
    _pollFailCount.value = 0;
  } catch {
    /* keep last */
    _pollFailCount.value += 1;
  } finally {
    loadingJobs.value = false;
  }
};

// Keep the job list fresh while the page is open (idempotent — never double-starts).
// Adaptive interval: 5 s when there's an active job or ride (driver is mid-run and
// needs low-latency status echoes), 15 s otherwise (idle browsing — saves battery).
// Cadence lives in nextPollMs(): 5s active / 15s idle / 60s idle-with-WS.

const pollTick = () => {
  // Wave D-B: hidden tab pauses idle polling (WS/push carry offers; the
  // visibility handler re-ticks on return). Active work keeps a slow beat.
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden'
      && !activeJob.value && !activeRide.value) return;
  fetchJobs();
  // Wave D-C low-bandwidth: idle ticks skip secondary fetches (earnings /
  // rides / cash-out / cash-held); jobs + WS/push stay live.
  if (lowBandwidth.value && !activeJob.value && !activeRide.value) {
    if (queueStore.queuedEntries.length) queueStore.flushQueue();
    return;
  }
  // Earnings can change with no driver action now that the owner completing a delivery
  // order credits the driver (fix/owner-complete-driver-reconcile) — poll so the balance
  // and cash-out stay live, and so a transient earnings blip self-heals next cycle.
  fetchEarnings();
  if (driverVehicleType.value === 'car') fetchRides();
  // D-4: no push exists yet for a redeemed cash-out (see backend contract), so poll —
  // catches a PENDING→PAID/expired transition within one cycle; fetchCashout itself
  // fires the "redeemed" toast when it notices the pending request just resolved.
  fetchCashout();
  // Replay any queued offline actions and keep cash-in-hand current (a
  // hand-in confirmed by admin lands here within one poll cycle).
  if (queueStore.queuedEntries.length) queueStore.flushQueue();
  cashStore.fetchCashHeld();
};

// Wave D-A: with the driver socket live, offers/cancels arrive by push-frame
// in <3s, so the idle poll relaxes to a 60s safety net (earnings/cash-out
// echoes). Socket down (or auth-rejected) -> back to the 15s idle poll.
// Active work keeps 5s: status echoes/rides are not on the socket yet.
const POLL_IDLE_WS_MS = 60000; // nextPollMs() encodes 5s/15s/60s + backoff
const driverRealtime = useDriverRealtime((event) => {
  if (event === 'driver.connected') return; // hello/auth proof only
  // offer_new / offer_cancelled / job_cancelled / hand_in_confirmed: refetch
  // from the authenticated API — the frame is a ping, never rendered as-is.
  pollTick();
});
const _currentPollMs = () => {
  const base = nextPollMs({
    active: Boolean(activeJob.value || activeRide.value),
    wsConnected: driverRealtime.connected.value,
    hidden: typeof document !== 'undefined' && document.visibilityState === 'hidden',
    failCount: _pollFailCount.value,
  }) ?? POLL_IDLE_WS_MS;
  // Wave D-C low-bandwidth: stretch cadence; WS/push still deliver offers.
  return lowBandwidth.value
    ? lowBandwidthPollMs(base, { active: Boolean(activeJob.value || activeRide.value) })
    : base;
};

const restartPoll = (intervalMs) => {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  pollTimer = setInterval(pollTick, intervalMs);
};

const ensurePoll = () => {
  if (!pollTimer) pollTimer = setInterval(pollTick, _currentPollMs());
};

// Whenever the active-job / active-ride state changes, re-tune the poll interval.
watch([activeJob, activeRide, driverRealtime.connected, _pollFailCount], () => {
  if (pollTimer) restartPoll(_currentPollMs());
});

const becomeDriver = async () => {
  errorMsg.value = '';
  busy.value = true;
  try {
    const { data } = await api.post('/driver/register/', { vehicle: vehicle.value, vehicle_type: applyVehicleType.value, plate: driverPlate.value, zone: driverZone.value });
    isDriver.value = Boolean(data.is_driver);
    driverStatus.value = data.driver_status || 'pending';
    if (data.papers) driverPapers.value = { ...driverPapers.value, ...data.papers };
    approved.value = Boolean(data.driver_approved)
      && !['pending', 'rejected', 'suspended'].includes(driverStatus.value);
    online.value = Boolean(data.is_driver_online);
    // A successful (re)application clears the prior-rejection screen.
    driverRejected.value = false;
    driverRejectionReason.value = '';
    if (customerStore.customer) customerStore.setCustomer({ ...customerStore.customer, is_driver: true });
    toast.show(approved.value ? t('driver.registered') : t('driver.applied'), 'success');
    if (approved.value) {
      await fetchJobs();
      ensurePoll();
      driverRealtime.connect();
    }
  } catch (err) {
    errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
  } finally {
    busy.value = false;
  }
};

const SOUND_KEY = 'kepoli.driver.offerSound';

const toggleOnline = async () => {
  errorMsg.value = '';
  busy.value = true;
  const next = !online.value;
  try {
    const { data } = await api.patch('/driver/status/', { online: next });
    online.value = Boolean(data.is_driver_online);
    if (online.value) {
      toast.show(t('driver.nowOnline'), 'success', 2500);
      showGoOnlineCta.value = false; // dismiss the CTA once truly online
      startGeo();
      // One-time sound unlock: call enableSound within this user-gesture context so
      // the AudioContext is unblocked before the first offer arrives. This moves the
      // prompt OUT of the offer modal (which now shows only Accept/Pass) and into
      // the "go online" tap — a natural point where the driver is interacting.
      try {
        if (localStorage.getItem(SOUND_KEY) !== '1') {
          offerModalRef.value?.enableSound?.();
        }
      } catch { /* storage unavailable — non-fatal */ }
      // Subscribe to web push so new jobs reach the driver even when
      // backgrounded; failure is surfaced (toast + banner with
      // re-subscribe), never swallowed.
      attemptPushSubscribe();
      if (queueStore.queuedEntries.length) queueStore.flushQueue();
      cashStore.fetchCashHeld();
      await fetchJobs();
      if (driverVehicleType.value === 'car') fetchRides();
    } else {
      toast.show(t('driver.nowOffline'), 'info', 2000);
      stopGeo();
      rideOffers.value = [];
      activeRide.value = null;
    }
  } catch (err) {
    errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
  } finally {
    busy.value = false;
  }
};

const accept = async (jobId) => {
  if (busy.value) return;
  errorMsg.value = '';
  busy.value = true;
  try {
    const result = await queueStore.submit({ kind: 'accept', jobId });
    if (result.queued) {
      const offered = pendingJobs.value.find((j) => String(j.id) === String(jobId));
      if (offered) {
        const optimistic = { ...offered, status: 'assigned' };
        activeJobs.value = [...activeJobs.value.filter(
          (j) => String(j.id) !== String(jobId)), optimistic];
        activeJob.value = optimistic;
      }
      pendingJobs.value = pendingJobs.value.filter(
        (j) => String(j.id) !== String(jobId));
      toast.show(t('driver.queuedToast'), 'info', 4000);
    } else {
      activeJobs.value = [...activeJobs.value.filter(
        (j) => String(j.id) !== String(result.data.id)), result.data];
      activeJob.value = result.data;
      pendingJobs.value = pendingJobs.value.filter(
        (j) => String(j.id) !== String(jobId));
      // Refresh so a remaining stack slot shows compatible offers.
      fetchJobs();
    }
  } catch (err) {
    errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
    await fetchJobs(); // someone else may have taken it
  } finally {
    busy.value = false;
  }
};

// Pass on an exclusive offer → it cascades to the next-nearest driver immediately.
const decline = async (jobId) => {
  if (busy.value) return;
  errorMsg.value = '';
  busy.value = true;
  try {
    const result = await queueStore.submit({ kind: 'decline', jobId });
    // Drop it from view right away; the next poll reflects the cascade.
    pendingJobs.value = pendingJobs.value.filter((j) => j.id !== jobId);
    if (result.queued) toast.show(t('driver.queuedToast'), 'info', 4000);
  } catch {
    errorMsg.value = t('driver.errorGeneric');
    await fetchJobs();
  } finally {
    busy.value = false;
  }
};

// ── Ride-hailing functions ────────────────────────────────────────────────────
const fetchRides = async () => {
  if (!isDriver.value) return;
  loadingRides.value = true;
  try {
    const { data } = await api.get('/driver/rides/');
    rideOffers.value = data.open_rides || [];
    const prevRideId = activeRide.value?.id;
    activeRide.value = data.active_ride || null;
    // Reset package code state when the ride changes
    if (activeRide.value?.id !== prevRideId) {
      packageCodeInput.value = '';
      packageCodeError.value = '';
    }
    if (data.last_completed) {
      lastCompleted.value = data.last_completed;
      // Reset the rating UI if a new last_completed arrived with no rating yet
      if (data.last_completed.driver_rider_rating == null) {
        riderRateDone.value = false;
        riderRatingScore.value = 0;
      }
    } else {
      lastCompleted.value = null;
    }
  } catch {
    /* keep last */
  } finally {
    loadingRides.value = false;
  }
};

const setVehicleType = async (vt) => {
  if (driverVehicleType.value === vt) return;
  busy.value = true;
  try {
    const { data } = await api.patch('/driver/status/', { driver_vehicle_type: vt });
    driverVehicleType.value = vt;
    if (data?.driver_status) driverStatus.value = data.driver_status;
    if (data?.papers) driverPapers.value = { ...driverPapers.value, ...data.papers };
    if (['pending', 'rejected', 'suspended'].includes(driverStatus.value)) {
      approved.value = false;
      online.value = false;
    }
    // Refresh rides — car gets offers, others won't
    if (vt === 'car') fetchRides();
    else { rideOffers.value = []; activeRide.value = null; }
  } catch (err) {
    errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
  } finally {
    busy.value = false;
  }
};

const acceptRide = async (rideId) => {
  errorMsg.value = '';
  busy.value = true;
  try {
    const { data } = await api.post(`/driver/rides/${rideId}/accept/`, {});
    activeRide.value = data;
    rideOffers.value = [];
  } catch (err) {
    if (err?.response?.status === 409) {
      toast.show(t('driver.errorGeneric'), 'error');
    } else {
      errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
    }
    await fetchRides();
  } finally {
    busy.value = false;
  }
};

const advanceRide = async (rideId, status) => {
  errorMsg.value = '';
  busy.value = true;
  try {
    const { data } = await api.post(`/driver/rides/${rideId}/status/`,
      { status, ...transitionGpsPayload() });
    if (data.status === 'completed') {
      activeRide.value = null;
      toast.show(t('driver.deliveredToast'), 'success');
      fetchEarnings();
      fetchRides();
    } else {
      activeRide.value = data;
    }
  } catch (err) {
    errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
  } finally {
    busy.value = false;
  }
};

// Package handover code submission — sends {status: 'completed', code} to the ride endpoint.
const submitPackageCode = async (rideId) => {
  const code = packageCodeInput.value.trim();
  if (!code) return;
  // Guard against a double-submit: the `@keydown.enter` handler can re-fire this while the
  // click-path submit is still in flight (the button is disabled, but Enter bypasses that),
  // so gate on the same `busy` ref that disables the submit button.
  if (busy.value) return;
  packageCodeError.value = '';
  busy.value = true;
  try {
    await api.post(`/driver/rides/${rideId}/status/`,
      { status: 'completed', code, ...transitionGpsPayload() });
    packageCodeInput.value = '';
    activeRide.value = null;
    toast.show(t('driver.deliveredToast'), 'success');
    fetchEarnings();
    fetchRides();
  } catch (err) {
    const errCode = err?.response?.data?.code;
    if (errCode === 'bad_code') {
      packageCodeError.value = t('driverRides.badCode');
    } else if (errCode === 'code_locked') {
      packageCodeError.value = t('driverRides.codeLocked');
    } else {
      packageCodeError.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
    }
  } finally {
    busy.value = false;
  }
};

const confirmReleaseRide = () => {
  releaseRideConfirmOpen.value = true;
};

const releaseRide = async () => {
  if (!activeRide.value) return;
  busy.value = true;
  try {
    await api.post(`/driver/rides/${activeRide.value.id}/status/`, { status: 'searching' });
    activeRide.value = null;
    releaseRideConfirmOpen.value = false;
    await fetchRides();
  } catch (err) {
    errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
  } finally {
    busy.value = false;
  }
};

// ── Car-document upload ───────────────────────────────────────────────────────
const uploadDoc = async (kind, event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  // Replacing a submitted document sends it back for review -- an
  // approved driver goes back to pending (and cannot go online) until
  // re-approved. Confirm first (uiux23-b); the hint text already
  // carries the consequence in every locale, no new copy invented.
  if (driverPapers.value?.[kind]) {
    const ok = await confirm({
      title: t('driverDocs.replace'),
      body: t('driverDocs.papersHint'),
      danger: true,
    });
    if (!ok) { event.target.value = ''; return; }
  }
  uploadingDoc.value = true;
  uploadingDocKind.value = kind;
  try {
    const fd = new FormData();
    fd.append('kind', kind);
    fd.append('image', file);
    const { data } = await api.post('/driver/docs/', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    // Reflect returned urls immediately
    driverCarApproved.value = Boolean(data.driver_car_approved);
    driverLicenceUrl.value = data.papers?.licence ? 'uploaded' : '';
    driverInsuranceUrl.value = data.papers?.insurance ? 'uploaded' : '';
    if (data.papers) driverPapers.value = { ...driverPapers.value, ...data.papers };
    toast.show(t('driverDocs.uploaded'), 'success');
    // A replaced doc on an approved driver sends them back to pending
    // review — refresh so the pending screen + checklist take over.
    await fetchStatus();
  } catch {
    toast.show(t('driverDocs.uploadFailed'), 'error');
  } finally {
    uploadingDoc.value = false;
    uploadingDocKind.value = '';
    // Reset the file input so the same file can be re-selected after Replace
    event.target.value = '';
  }
};

// ── Rate last passenger ───────────────────────────────────────────────────────
const submitRiderRating = async () => {
  if (!lastCompleted.value || !riderRatingScore.value || submittingRiderRating.value) return;
  submittingRiderRating.value = true;
  try {
    await api.post(`/driver/rides/${lastCompleted.value.id}/rate/`, { rating: riderRatingScore.value });
    riderRateDone.value = true;
    toast.show(t('driverRides.rateThanks'), 'success');
  } catch {
    toast.show(t('driver.ratingFailed'), 'error');
  } finally {
    submittingRiderRating.value = false;
  }
};

const advance = async (toStatus, extra = {}) => {
  if (busy.value) return;
  errorMsg.value = '';
  if (toStatus === 'delivered') {
    // Proof of delivery — open the code modal instead of window.prompt().
    // (The modal's focus trap moves focus into the dialog on open.)
    _codeReturnFocus = document.activeElement;
    codeInput.value = '';
    codeError.value = '';
    codeErrorField.value = '';
    // Prefill with the explicit amount due; state starts at "full" and the
    // driver switches to partial/refused when reality differs.
    cashCollectedInput.value = activeAmountDue.value > 0 ? String(activeAmountDue.value) : '';
    cashStateInput.value = 'full';
    cashShortReasonInput.value = '';
    tenderedInput.value = '';
    codeModalOpen.value = true;
    return;
  }
  // Wave D-B handover: pickup needs the staff 4-digit code when the payload
  // asks for it — open the entry instead of firing a doomed transition.
  if (toStatus === 'picked_up' && handoverRequired(activeJob.value) && !extra.pickup_code) {
    handoverForced.value = true;
    handoverError.value = t('driver.handoverCodePrompt');
    return;
  }
  const payload = { status: toStatus, ...extra };
  // Next7-C: at-restaurant/returned transitions carry the judged fix
  // too (BE soft-gates at-restaurant; return proof uses it).
  if (['at_restaurant', 'returned'].includes(toStatus)
      && payload.lat === undefined) {
    Object.assign(payload, transitionGpsPayload());
  }
  busy.value = true;
  try {
    const job = activeJob.value;
    const result = await queueStore.submit({ kind: 'status', jobId: job.id, payload });
    if (result.queued) {
      // Optimistic: the driver keeps moving; sync replays in order and a
      // permanent refusal surfaces in the queue panel, never silently.
      activeJob.value = ['failed', 'returned'].includes(toStatus) ? null : { ...job, status: toStatus };
      toast.show(t('driver.queuedToast'), 'info', 4000);
      return;
    }
    const data = result.data;
    if (data.is_terminal) {
      // advance() only reaches a terminal state via 'failed' ('delivered' returns early
      // to the code modal above). Don't tell a driver who just reported a no-show / bad
      // address that the delivery "completed" (a green success toast) and then open the
      // customer-rating modal — that rating POST 404s for a non-delivered job. Branch on
      // the real status so failure gets neutral copy and no rating prompt.
      const wasDelivered = data.status === 'delivered';
      activeJob.value = null;
      // The driver stays online across jobs; re-sync real online/geo state from the
      // server (reconciles e.g. a stale-GPS sweep) rather than assuming offline.
      await _syncOnlineAfterTerminal();
      toast.show(
        wasDelivered ? t('driver.deliveredToast') : t('driver.failedToast'),
        wasDelivered ? 'success' : 'info',
      );
      // Only prompt to go online if the sync shows the driver actually ended up offline.
      showGoOnlineCta.value = !online.value;
      if (wasDelivered && job && job.restaurant_slug) openCustomerRating(job);
      await fetchJobs();
      fetchEarnings(); // re-sync earnings (a completed delivery just credited)
    } else {
      activeJob.value = data;
    }
  } catch (err) {
    const errCode = err?.response?.data?.code;
    if (toStatus === 'picked_up' && HANDOVER_ERROR_CODES.has(errCode)) {
      // BE: bad_pickup_code / pickup_code_locked / pickup_gps_too_far.
      // Surface the entry inline (GPS refusal also opens the override
      // reason) and let the driver retry — never a dead end.
      handoverForced.value = true;
      handoverNeedsOverride.value =
        errCode === 'pickup_gps_too_far' || errCode === 'handover_override_required';
      handoverError.value = t('driver.handoverCodeError');
    } else if (isFeatureUnavailable(err) && toStatus === 'returned') {
      toast.show(t('driver.featureUnavailable'), 'error', 5000);
    } else {
      errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
    }
  } finally {
    busy.value = false;
  }
};

// ── Wave D-B job actions (release / arrived / return / contact / no-show) ──
// All go through the offline queue; a 404/409 from a not-yet-live backend is
// a feature-unavailable toast, never a crash or a stuck hero.
const _runJobAction = async (kind, payload, optimistic) => {
  const job = activeJob.value;
  if (!job || busy.value) return;
  errorMsg.value = '';
  busy.value = true;
  try {
    const result = await queueStore.submit({ kind, jobId: job.id, payload });
    if (result.queued) {
      if (optimistic) activeJob.value = optimistic(job);
      toast.show(t('driver.queuedToast'), 'info', 4000);
      return;
    }
    const data = result.data;
    // Release answers {ok, released, job:{status:'searching'}} — the job is
    // no longer ours; arrived/returning answer the job object itself.
    const jobData = data?.released ? null : (data?.job && data?.ok ? data.job : data);
    if (jobData && jobData.id && !jobData.is_terminal) {
      activeJob.value = jobData;
    } else {
      activeJob.value = null;
      await _syncOnlineAfterTerminal();
      await fetchJobs();
      fetchEarnings();
    }
  } catch (err) {
    if (isFeatureUnavailable(err)) {
      toast.show(t('driver.featureUnavailable'), 'error', 5000);
      await fetchJobs();
    } else {
      errorMsg.value = extractApiErrorMessage(err, t('driver.errorGeneric'));
    }
  } finally {
    busy.value = false;
  }
};

const onJobRelease = ({ reason } = {}) =>
  _runJobAction('release', reason ? { reason } : {}, () => null);
const onJobArrived = () =>
  _runJobAction(
    'arrived',
    transitionGpsPayload(),
    (job) => ({ ...job, status: 'arrived_at_customer', arrived_at_customer_at: new Date().toISOString() }),
  );
const onJobReturn = ({ reason } = {}) =>
  _runJobAction('return', { reason, ...transitionGpsPayload() },
    (job) => ({ ...job, status: 'returning' }));
const onJobReturnConfirm = async () => {
  // P1-4: staff return code confirms the food is back and releases
  // return pay immediately; without it pay waits for owner confirm.
  // Gap round 14 Dec 2026: in-app prompt modal instead of
  // window.prompt — cancelling now ABORTS (the old prompt returned
  // '' on cancel and still marked the food returned). Confirming
  // with an empty code keeps the old no-code semantics.
  const code = await promptModal({
    title: t('driver.returnCodePrompt'),
    required: false,
  });
  if (code === null) return;
  advance('returned', code.trim() ? { return_code: code.trim() } : {});
};
const onJobNoShow = () =>
  advance('failed', { failure_reason: 'customer_no_show', failure_note: '' });
const onJobHandover = ({ code, overrideReason } = {}) => {
  handoverError.value = '';
  const extra = { pickup_code: code };
  if (overrideReason) extra.gps_override_reason = overrideReason;
  Object.assign(extra, transitionGpsPayload());
  advance('picked_up', extra).then(() => {
    if (activeJob.value?.status === 'picked_up') {
      handoverForced.value = false;
      handoverNeedsOverride.value = false;
    }
  });
};
// Contact taps: log fire-and-forget (queued offline), count locally at once
// so the no-show evidence checklist reacts without waiting for a poll.
const onJobContact = ({ channel, target } = {}) => {
  const job = activeJob.value;
  if (!job) return;
  localContactAttempts.value = {
    ...localContactAttempts.value,
    [job.id]: (localContactAttempts.value[job.id] || 0) + 1,
  };
  queueStore
    .submit({ kind: 'contact', jobId: job.id, payload: { channel, target } })
    .catch(() => { /* pre-BE 404 etc: the call/WhatsApp tap itself still worked */ });
};

// Failure handling — the fail-reason picker UI lives in DriverPageActiveJob, which
// emits `fail` with the chosen reason + note; we run the same advance('failed', …).
const onActiveJobFail = ({ reason, note }) =>
  advance('failed', { failure_reason: reason, failure_note: (note || '').trim() });

// ── Rate the customer (driver → customer, after delivery) ──────────────────────
const ratingJob = ref(null);
const custRatingScore = ref(0);
const custRatingNote = ref('');
const submittingRating = ref(false);
// (The rating modal's focus trap now lives inside DriverRateCustomerModal.)

// Heavy37 A: Later/open while the rating POST is in flight closed or
// swapped the card; failure then landed with no retry surface.
const requestCloseCustomerRating = () => { if (!submittingRating.value) ratingJob.value = null; };
const openCustomerRating = (job) => {
  if (submittingRating.value) return;
  ratingJob.value = job;
  custRatingScore.value = 0;
  custRatingNote.value = '';
};

const submitCustomerRating = async () => {
  const job = ratingJob.value;
  if (!job || !custRatingScore.value || submittingRating.value) return;
  submittingRating.value = true;
  try {
    await api.post(
      `/marketplace/track/${job.order_number}/rate/?restaurant=${encodeURIComponent(job.restaurant_slug)}`,
      { role: 'driver', score: custRatingScore.value, note: custRatingNote.value },
    );
    ratingJob.value = null;
    toast.show(t('driver.ratingThanks'), 'success');
  } catch {
    toast.show(t('driver.ratingFailed'), 'error');
  } finally {
    submittingRating.value = false;
  }
};

// ── Geolocation ───────────────────────────────────────────────────────────────
// Last fix we have on file — used by the heartbeat to re-post the same position so
// a stationary "online" driver keeps a fresh driver_position_updated_at and stays
// in the rankable pool (otherwise the dispatcher's freshness window drops them).
let lastKnownPos = null; // { lat, lng, accuracy, at } -- at = fix time

// Next7-C: judged transition fix -- only a fresh (<=120 s) fix with
// its accuracy rides a transition; older fixes are omitted so the
// BE stored-fix freshness rule decides instead of a stale copy
// being judged as if live. Heartbeat reposts keep the original
// fix time (below), so a dead GPS cannot stay "fresh" forever.
const transitionGpsPayload = () => {
  if (!lastKnownPos || Date.now() - (lastKnownPos.at || 0) > 120000) {
    return {};
  }
  return {
    lat: lastKnownPos.lat,
    lng: lastKnownPos.lng,
    ...(Number.isFinite(lastKnownPos.accuracy)
      ? { accuracy_m: lastKnownPos.accuracy } : {}),
  };
};
let lastPositionAckMs = 0; // when a /position/ POST last succeeded
let gpsHeartbeatTimer = null;
const gpsNow = ref(Date.now()); // reactive clock so the stale warning re-evaluates

// A position fix is "stale" once the last successful post is older than 4 min —
// the dispatcher's freshness window is ~5 min, so 4 min warns before they fall out.
const GPS_STALE_MS = 4 * 60 * 1000;
const gpsStale = computed(
  () => lastPositionAckMs > 0 && gpsNow.value - lastPositionAckMs > GPS_STALE_MS,
);

const sendPosition = (lat, lng,
  { force = false, accuracy = null, fixAt = null } = {}) => {
  const nowMs = Date.now();
  if (!force && nowMs - lastPositionSent < 10000) return; // throttle to ~10s
  lastPositionSent = nowMs;
  lastKnownPos = { lat, lng, accuracy, at: fixAt || nowMs };
  api.post('/driver/position/', {
    lat, lng,
    ...(Number.isFinite(accuracy) ? { accuracy_m: accuracy } : {}),
  })
    .then(() => { lastPositionAckMs = Date.now(); })
    .catch(() => {});
};

// Heartbeat: even with no movement (watchPosition stays quiet when stationary),
// re-post the last known fix every ~120s so the driver stays rankable while parked.
const startGpsHeartbeat = () => {
  if (gpsHeartbeatTimer) return;
  gpsHeartbeatTimer = setInterval(() => {
    gpsNow.value = Date.now();
    if (online.value && lastKnownPos) {
      sendPosition(lastKnownPos.lat, lastKnownPos.lng,
        { force: true, accuracy: lastKnownPos.accuracy,
          fixAt: lastKnownPos.at });
    }
  }, 120000);
};
const stopGpsHeartbeat = () => {
  if (gpsHeartbeatTimer) { clearInterval(gpsHeartbeatTimer); gpsHeartbeatTimer = null; }
};

const startGeo = () => {
  geoError.value = '';
  if (!('geolocation' in navigator)) {
    geoError.value = t('driver.geoUnavailable');
    return;
  }
  startGpsHeartbeat();
  if (geoWatchId !== null) return;
  geoWatchId = navigator.geolocation.watchPosition(
    (pos) => {
      geoError.value = '';
      sendPosition(pos.coords.latitude, pos.coords.longitude,
        { accuracy: pos.coords.accuracy, fixAt: pos.timestamp });
    },
    () => { geoError.value = t('driver.locationDenied'); },
    { enableHighAccuracy: true, maximumAge: 15000, timeout: 20000 },
  );
};

const stopGeo = () => {
  if (geoWatchId !== null) {
    navigator.geolocation.clearWatch(geoWatchId);
    geoWatchId = null;
  }
  stopGpsHeartbeat();
  lastKnownPos = null;
  lastPositionAckMs = 0;
};

// ── Visibility: wake-lock itself is owned by useWakeLock (online-idle
// included, see setup above); here we only refresh data + replay the
// offline queue when the driver surfaces the app again.
const onVisibilityChange = () => {
  if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
    // LOG-05: refresh immediately on unlock so the driver doesn't stare at stale
    // jobs/rides until the next poll tick (mirrors WaiterPage / OwnerKitchen).
    pollTick();
    if (queueStore.queuedEntries.length) queueStore.flushQueue();
  }
};

// ── Approved-driver dashboard bootstrap ───────────────────────────────────────
// Loads jobs/earnings/cash-out (+ rides), starts geo + push, and kicks off polling.
// Runs once on mount AND again if a driver is approved mid-session — they tap
// "Refresh" on the pending screen, `approved` flips false→true and the dashboard
// renders, but without this it would sit inert (no data, no polling) until a manual
// reload. Guarded so the two entry points can't double-start geo/polling.
let dashboardBootstrapped = false;
const bootstrapDriverDashboard = async () => {
  if (!isDriver.value || !approved.value || dashboardBootstrapped) return;
  dashboardBootstrapped = true;
  queueStore.setCallbacks({
    onSynced: () => {
      if (queueStore.queuedEntries.length) return; // one toast/refresh per flush
      toast.show(t('driver.syncedToast'), 'success', 3000);
      fetchJobs();
      fetchEarnings();
      cashStore.fetchCashHeld();
    },
    onFailed: () => {
      toast.show(t('driver.queueFailedToast'), 'error', 5000);
      fetchJobs();
    },
  });
  queueStore.setupConnectivityListeners();
  await fetchJobs();
  fetchEarnings();
  fetchCashout();
  cashStore.fetchCashHeld();
  if (driverVehicleType.value === 'car') fetchRides();
  if (online.value) {
    startGeo(); // idempotent — no-op if the geo watch is already running
    ensurePushOnOnline(); // re-arm push; failure surfaces as a banner
  }
  ensurePoll(); // idempotent — never double-starts the poll timer
  driverRealtime.connect(); // Wave D-A offer socket; polling stays as fallback
};

// Mid-session approval (false→true) bootstraps the dashboard the same as a fresh
// mount; the guard above keeps it from running twice.
watch(approved, (isApproved, wasApproved) => {
  if (isApproved && !wasApproved && isDriver.value) bootstrapDriverDashboard();
});

onMounted(async () => {
  if (typeof window !== 'undefined') {
    window.addEventListener('beforeinstallprompt', onBeforeInstallPrompt);
    window.addEventListener('appinstalled', onAppInstalled);
  }
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisibilityChange);
  }
  // Item B: start the shared 1-second countdown clock for offer expiry chips.
  offerCountdownTimer = setInterval(() => {
    offerNow.value = Date.now();
    // Auto-remove offers whose countdown has elapsed so stale cards don't linger.
    // Only reassign when an offer actually expired: filter() never reorders or
    // mutates survivors, so an unchanged length means an unchanged array — this
    // skips the needless new-array-ref reassignment (and the re-render it forces)
    // on every no-op tick.
    if (pendingJobs.value.length) {
      const stillActive = pendingJobs.value.filter(
        (j) => !j.offer_expires_at || Date.parse(j.offer_expires_at) > Date.now(),
      );
      if (stillActive.length !== pendingJobs.value.length) {
        pendingJobs.value = stillActive;
      }
    }
    // D-6: once the displayed cash-out code's expiry passes, drop it client-side
    // (instead of showing a stale/unusable code) — the next fetchCashout poll then
    // reconciles with the server (e.g. a fresh pending request, if any).
    if (cashout.value?.expires_at && Date.parse(cashout.value.expires_at) <= Date.now()) {
      cashout.value = null;
    }
  }, 1000);

  await applyDriverLanguageDefault();
  await customerStore.fetchCustomer();
  if (!customerStore.isAuthenticated) return;
  // Option C: account choice wins and is remembered locally; never asked
  // (blank on the account and nothing stored) -> ask once.
  const accountDriverLang = customerStore.customer?.driver_locale || '';
  if (accountDriverLang) {
    if (getDriverLang() !== accountDriverLang) setDriverLang(accountDriverLang);
    if (currentLocale.value !== accountDriverLang && typeof setLocale === 'function') {
      await setLocale(accountDriverLang, { persist: false, userOverride: false });
    }
  } else if (!getDriverLang()) {
    // Ask once on the driver/apply screen itself (21 Dec 2026): an
    // applicant who is not a driver yet previously got French signup
    // with no choice. Signed-in only (apply requires an account).
    showDriverLangAsk.value = true;
  } else if (getDriverLang()) {
    syncDriverLocaleToAccount(getDriverLang());
  }
  await fetchStatus();
  await bootstrapDriverDashboard();
});

onBeforeUnmount(() => {
  clearCashoutCancelGuard();
  driverRealtime.disconnect();
  if (pollTimer) clearInterval(pollTimer);
  if (offerCountdownTimer) clearInterval(offerCountdownTimer); // Item B cleanup
  stopGeo();
  queueStore.teardownConnectivityListeners();
  if (typeof window !== 'undefined') {
    window.removeEventListener('beforeinstallprompt', onBeforeInstallPrompt);
    window.removeEventListener('appinstalled', onAppInstalled);
  }
  if (typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', onVisibilityChange);
  }
});
</script>
