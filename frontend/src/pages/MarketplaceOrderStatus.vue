<template>
  <div class="ui-shell">

    <!-- Screen-reader live region: announces status transitions only (not every poll cycle). -->
    <div
      v-if="liveStatus"
      role="status"
      aria-live="polite"
      aria-atomic="true"
      class="sr-only"
    >{{ t(`mktOrderStatus.${liveStatus}`) }}</div>

    <div class="mx-auto max-w-md space-y-4 px-4 py-6 pb-16 sm:py-8">
      <!-- Back -->
      <router-link to="/order" class="ui-top-link inline-flex items-center gap-1 text-xs">
        <svg aria-hidden="true" viewBox="0 0 16 16" class="h-3.5 w-3.5 rtl:scale-x-[-1]" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M10 12L6 8l4-4" />
        </svg>
        {{ t('mktOrderStatus.backToMarketplace') }}
      </router-link>

      <!-- Loading skeleton -->
      <div v-if="loading && !order" class="space-y-4 animate-pulse">
        <div class="space-y-2 text-center">
          <div class="mx-auto h-2.5 w-32 rounded bg-slate-700/60" />
          <div class="mx-auto h-5 w-48 rounded bg-slate-700/50" />
        </div>
        <!-- Status stepper skeleton -->
        <div class="ui-panel p-5">
          <div class="flex items-center justify-between gap-1">
            <div v-for="i in 4" :key="i" class="flex flex-1 flex-col items-center gap-1">
              <div class="h-8 w-8 rounded-full bg-slate-700/60" />
              <div class="h-2 w-10 rounded bg-slate-800/50" />
            </div>
          </div>
        </div>
        <!-- Summary card skeleton -->
        <div class="ui-panel space-y-3 p-5">
          <div v-for="i in 3" :key="i" class="flex justify-between">
            <div class="h-3 w-24 rounded bg-slate-700/60" />
            <div class="h-3 w-14 rounded bg-slate-800/50" />
          </div>
        </div>
      </div>

      <!-- Not found: a dead / expired / mistyped order link. Distinct from a transient
           load error — retrying a 404 loops forever, so route the customer back to the
           marketplace instead of offering a Retry that can never succeed. -->
      <div
        v-else-if="notFound && !order"
        class="ui-panel flex flex-col items-center gap-4 px-4 py-8 text-center"
      >
        <div class="flex h-12 w-12 items-center justify-center rounded-2xl border border-slate-700/60 bg-slate-800/50">
          <svg aria-hidden="true" viewBox="0 0 20 20" class="h-6 w-6 text-slate-400" fill="currentColor"><path fill-rule="evenodd" d="M8.257 3.099c.765-1.36 2.722-1.36 3.486 0l5.58 9.92c.75 1.334-.213 2.98-1.742 2.98H4.42c-1.53 0-2.493-1.646-1.743-2.98l5.58-9.92zM11 13a1 1 0 11-2 0 1 1 0 012 0zm-1-8a1 1 0 00-1 1v3a1 1 0 002 0V6a1 1 0 00-1-1z" clip-rule="evenodd"/></svg>
        </div>
        <div class="space-y-1">
          <h1 class="ui-display text-lg text-white">{{ t('mktOrderStatus.notFoundTitle') }}</h1>
          <p class="text-sm text-slate-400">{{ t('mktOrderStatus.notFoundBody') }}</p>
        </div>
        <router-link :to="{ name: 'marketplace' }" class="ui-btn-primary ui-touch-target">
          {{ t('mktOrderStatus.notFoundCta') }}
        </router-link>
      </div>

      <!-- Error -->
      <div
        v-else-if="fetchError && !order"
        role="alert"
        class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3"
      >
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
          <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
        </svg>
        <p class="flex-1 text-sm text-red-300">{{ t('mktOrderStatus.loadError') }}</p>
        <button
          class="ui-press shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400/50"
          @click="fetchStatus"
        >{{ t('common.retry') }}</button>
      </div>

      <template v-else-if="order">
        <!-- Poll-failure warning — shown after 2+ consecutive background refresh failures -->
        <div
          v-if="pollFailures > 1"
          role="alert"
          class="flex items-center gap-2.5 rounded-xl border border-amber-500/25 bg-amber-500/8 px-3.5 py-2.5"
        >
          <svg aria-hidden="true" viewBox="0 0 16 16" fill="currentColor" class="h-3.5 w-3.5 shrink-0 text-amber-400"><path fill-rule="evenodd" d="M8.485 2.495c-.673-1.167-2.357-1.167-3.03 0L1.166 8.741C.473 9.938 1.324 11.5 2.712 11.5h10.576c1.388 0 2.239-1.562 1.546-2.759L8.485 2.495ZM8 5a.75.75 0 0 1 .75.75V8a.75.75 0 1 1-1.5 0V5.75A.75.75 0 0 1 8 5Zm0 6a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z" clip-rule="evenodd"/></svg>
          <p class="flex-1 text-xs text-amber-300">{{ t('orderStatus.pollFailed') }}</p>
          <button
            type="button"
            class="shrink-0 text-xs font-semibold text-amber-300 underline underline-offset-2 hover:text-amber-200 focus-visible:outline-none"
            @click="fetchStatus"
          >{{ t('common.retry') }}</button>
        </div>

        <!-- Just-placed celebration banner — auto-dismisses after 5 s -->
        <Transition name="ui-fade">
          <div
            v-if="showJustPlacedBanner"
            class="ui-reveal flex items-center gap-3 rounded-2xl border border-emerald-400/40 bg-emerald-500/10 px-4 py-3.5"
            role="status"
            :style="{ '--ui-delay': '0ms' }"
          >
            <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-2xl border border-emerald-400/30 bg-emerald-500/15">
              <svg viewBox="0 0 20 20" fill="currentColor" class="h-5 w-5 text-emerald-400" aria-hidden="true">
                <path fill-rule="evenodd" d="M16.704 4.153a.75.75 0 01.143 1.052l-8 10.5a.75.75 0 01-1.127.075l-4.5-4.5a.75.75 0 011.06-1.06l3.894 3.893 7.48-9.817a.75.75 0 011.05-.143z" clip-rule="evenodd" />
              </svg>
            </div>
            <div class="min-w-0 flex-1">
              <p class="text-sm font-bold text-emerald-200">{{ t('mktOrderStatus.justPlacedTitle') }}</p>
              <p class="mt-0.5 text-xs text-emerald-200/70">{{ order?.estimated_ready_minutes ? t('mktOrderStatus.justPlacedSubtitleEta', { min: order.estimated_ready_minutes }) : t('mktOrderStatus.justPlacedSubtitle') }}</p>
            </div>
            <button
              class="shrink-0 rounded-full p-1 text-emerald-400/60 transition hover:text-emerald-300"
              :aria-label="t('common.dismiss')"
              @click="showJustPlacedBanner = false"
            >
              <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" class="h-4 w-4" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>
            </button>
          </div>
        </Transition>

        <!-- Soft-capture: save this guest order to a Kepoli account (one-tap phone verify) -->
        <div
          v-if="showClaimCta"
          class="ui-reveal flex flex-col gap-3 rounded-2xl border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/10 px-4 py-3.5 sm:flex-row sm:items-center"
          :style="{ '--ui-delay': '60ms' }"
        >
          <div class="min-w-0 flex-1">
            <p class="text-sm font-bold text-white">{{ t('mktOrderStatus.claimTitle') }}</p>
            <p class="mt-0.5 text-xs text-slate-300">{{ t('mktOrderStatus.claimSubtitle') }}</p>
          </div>
          <button
            type="button"
            class="ui-btn-primary ui-touch-target shrink-0 whitespace-nowrap"
            :disabled="claiming"
            @click="claimModalOpen = true"
          >
            {{ claiming ? t('common.loading') : t('mktOrderStatus.claimCta') }}
          </button>
        </div>

        <!-- Header -->
        <header class="ui-hero-ribbon ui-reveal px-4 py-4 text-center">
          <p class="ui-kicker">{{ t('mktOrderStatus.restaurant', { name: order.restaurant_name }) }}</p>
          <h1 class="ui-display mt-1 text-xl text-white">{{ t('mktOrderStatus.title', { number: order.order_number }) }}</h1>
          <p class="mt-1 text-xs text-slate-400">{{ t('mktOrderStatus.trackingHint') }}</p>
        </header>

        <div
          v-if="order.confirmation_state === 'awaiting_call'"
          class="ui-reveal rounded-2xl border border-amber-400/50 bg-amber-500/12 p-5 text-center"
          role="status"
        >
          <p class="text-lg font-bold text-amber-100">{{ t('orderStatus.awaitingConfirmationTitle') }}</p>
          <p class="mt-1.5 text-sm leading-relaxed text-amber-100/80">{{ t('orderStatus.awaitingConfirmationBody') }}</p>
        </div>

        <!-- Order-ready celebration banner -->
        <div
          v-if="order.status === 'ready'"
          class="ui-reveal relative overflow-hidden rounded-2xl border border-emerald-400/50 bg-emerald-500/12 p-5 text-center shadow-xl shadow-emerald-900/25"
          :style="{ '--ui-delay': '28ms' }"
          role="alert"
        >
          <div class="pointer-events-none absolute inset-0 rounded-2xl bg-[radial-gradient(ellipse_at_top,rgba(52,211,153,0.18),transparent_60%)]" />
          <div class="relative space-y-1.5">
            <p class="text-3xl" aria-hidden="true">🎉</p>
            <p class="text-xl font-bold text-emerald-200">{{ t('mktOrderStatus.ready') }}</p>
          </div>
        </div>

        <!-- Order-cancelled banner -->
        <div
          v-if="order.status === 'cancelled'"
          class="ui-reveal rounded-2xl border border-red-400/60 bg-red-500/15 p-5 text-center"
          :style="{ '--ui-delay': '28ms' }"
          role="alert"
        >
          <p class="text-lg font-bold text-red-200">{{ t('mktOrderStatus.cancelled') }}</p>
          <router-link
            to="/order"
            class="ui-btn-outline ui-press mt-3 inline-flex"
            style="--color-secondary: #f43f5e; --color-secondary-rgb: 244,63,94"
          >
            {{ t('mktOrderStatus.backToMarketplace') }}
          </router-link>
        </div>

        <!-- Proof-of-delivery code (give it to your driver) -->
        <div
          v-if="order.delivery_code"
          class="ui-reveal rounded-2xl border border-indigo-400/50 bg-indigo-500/12 p-4 text-center"
          :style="{ '--ui-delay': '56ms' }"
        >
          <p class="text-xs font-semibold uppercase tracking-wider text-indigo-300">{{ t('mktOrderStatus.deliveryCodeTitle') }}</p>
          <p class="mt-1 tabular-nums text-3xl font-bold tracking-[0.3em] text-white">{{ order.delivery_code }}</p>
          <p class="mt-1 text-xs text-indigo-100/75">{{ t('mktOrderStatus.deliveryCodeHint') }}</p>
          <button
            class="mt-3 inline-flex items-center gap-1.5 rounded-full border px-4 py-1.5 text-xs font-medium transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/50"
            :class="codeCopied
              ? 'border-emerald-400/50 bg-emerald-500/10 text-emerald-300'
              : 'border-indigo-400/40 text-indigo-300 hover:border-indigo-400/70 hover:bg-indigo-500/10'"
            :aria-label="codeCopied ? t('mktOrderStatus.deliveryCodeCopied') : t('mktOrderStatus.deliveryCodeCopy')"
            @click="copyDeliveryCode(order.delivery_code)"
          >
            <svg v-if="codeCopied" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3.5 w-3.5 shrink-0" aria-hidden="true"><path d="M2.5 8L6 11.5 13.5 4"/></svg>
            <svg v-else viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-3.5 w-3.5 shrink-0" aria-hidden="true"><rect x="5" y="3" width="9" height="11" rx="1.5"/><path d="M11 3V2a1 1 0 0 0-1-1H3a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h1"/></svg>
            {{ codeCopied ? t('mktOrderStatus.deliveryCodeCopied') : t('mktOrderStatus.deliveryCodeCopy') }}
          </button>
        </div>

        <!-- Scheduled (advance order) banner -->
        <div
          v-if="order.status === 'scheduled' && order.scheduled_for"
          class="ui-reveal rounded-2xl border border-violet-400/40 bg-violet-500/10 p-4 text-center"
          :style="{ '--ui-delay': '56ms' }"
        >
          <p class="text-2xl" aria-hidden="true">🗓️</p>
          <p class="mt-1 text-sm font-semibold text-violet-100">{{ t('mktOrderStatus.scheduledFor', { time: formatScheduledFor(order.scheduled_for) }) }}</p>
        </div>

        <!-- Status stepper -->
        <div class="ui-panel ui-reveal p-5" :style="{ '--ui-delay': '84ms' }">
          <!-- Manual refresh — only for active orders (terminal states auto-stop polling) -->
          <div v-if="order && !['completed','cancelled'].includes(order.status)" class="mb-3 flex justify-end">
            <button
              type="button"
              class="ui-press inline-flex items-center gap-1.5 rounded-lg border border-slate-700/60 bg-slate-800/40 px-2.5 py-1 text-[11px] font-medium text-slate-400 transition-colors hover:border-slate-600 hover:text-slate-200 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-slate-600 disabled:opacity-50"
              :disabled="refreshing"
              :aria-busy="refreshing"
              @click="manualRefresh"
            >
              <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 shrink-0" :class="{ 'animate-spin': refreshing }" aria-hidden="true"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
              {{ t('mktOrderStatus.checkNow') }}
            </button>
          </div>
          <div class="flex items-center justify-between gap-1" role="list" :aria-label="t('mktOrderStatus.statusStepperLabel')">
            <template v-for="(step, idx) in statusSteps" :key="step.key">
              <div class="relative flex flex-1 flex-col items-center gap-1.5" role="listitem">
                <!-- Bubble + pulse ring -->
                <div class="relative flex items-center justify-center">
                  <div
                    v-if="isCurrentStep(step.key) && order.status !== 'cancelled' && !stepFailed(step.key)"
                    class="absolute -inset-1.5 motion-safe:animate-ping rounded-full border border-[var(--color-secondary)]/30"
                    aria-hidden="true"
                  />
                  <div
                    class="relative flex h-10 w-10 items-center justify-center rounded-full border-2 text-sm font-bold transition-all duration-500"
                    :class="stepClass(step.key)"
                    :aria-current="isCurrentStep(step.key) ? 'step' : undefined"
                    :aria-label="stepLabel(step.key) + (stepFailed(step.key) ? ' — ' + t('orderStatus.statusDeliveryIssue') : isCurrentStep(step.key) ? ' — ' + t('mktOrderStatus.currentStep') : isStepDone(step.key) ? ' — ' + t('mktOrderStatus.stepDone') : '')"
                  >
                    <span v-if="stepFailed(step.key)" aria-hidden="true">!</span>
                    <span v-else-if="isStepDone(step.key)" aria-hidden="true">✓</span>
                    <span v-else-if="isCurrentStep(step.key)" aria-hidden="true">
                      <span class="block h-2.5 w-2.5 rounded-full bg-current" />
                    </span>
                    <span v-else aria-hidden="true">{{ idx + 1 }}</span>
                  </div>
                </div>
                <span
                  class="text-center text-[10px] leading-tight transition-colors duration-300"
                  :class="stepFailed(step.key) ? 'font-semibold text-amber-300' : isCurrentStep(step.key) ? 'font-semibold text-[var(--color-secondary)]' : isStepDone(step.key) ? 'text-emerald-500/70' : 'text-slate-500'"
                >
                  {{ stepLabel(step.key) }}
                </span>
                <!-- Connector line — sits inside the listitem, bridging to the next step -->
                <div
                  v-if="idx < statusSteps.length - 1"
                  class="absolute top-5 start-1/2 h-0.5 w-full rounded transition-colors duration-500"
                  :class="isStepDone(statusSteps[idx + 1].key) || isCurrentStep(statusSteps[idx + 1].key) ? 'bg-[var(--color-secondary)]/50' : 'bg-slate-700'"
                  aria-hidden="true"
                />
              </div>
            </template>
          </div>

          <!-- Progress bar -->
          <div
            v-if="order.status !== 'cancelled'"
            class="mt-4 relative h-1.5 overflow-hidden rounded-full bg-slate-800"
            role="progressbar"
            :aria-valuenow="progressPercent"
            aria-valuemin="0"
            aria-valuemax="100"
          >
            <span
              class="absolute inset-y-0 start-0 rounded-full bg-[var(--color-secondary)] transition-all duration-700"
              :style="{ width: `${progressPercent}%` }"
            />
          </div>

          <!-- Self-cancel (early pickup/delivery orders only) -->
          <div v-if="order.can_cancel" class="mt-3">
            <Transition name="ui-fade" mode="out-in">
              <div v-if="!cancelConfirming" key="init" class="text-center">
                <button
                  class="ui-press ui-touch-target inline-flex items-center rounded-full border border-red-500/40 px-4 py-1.5 text-xs font-semibold text-red-300 transition-colors hover:bg-red-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400/50 disabled:opacity-50"
                  :disabled="cancelling"
                  @click="cancelConfirming = true"
                >
                  {{ t('mktOrderStatus.cancelOrder') }}
                </button>
              </div>
              <div
                v-else
                key="confirm"
                class="space-y-3 rounded-2xl border border-rose-500/25 bg-rose-500/8 p-4"
              >
                <div class="flex items-start gap-3">
                  <svg class="mt-0.5 h-5 w-5 shrink-0 text-rose-400" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                    <path fill-rule="evenodd" d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 5a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 5zm0 9a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/>
                  </svg>
                  <div class="space-y-0.5">
                    <p class="text-sm font-semibold text-rose-100">{{ t('mktOrderStatus.cancelConfirm') }}</p>
                    <p class="text-xs leading-relaxed text-rose-200/75">{{ t('mktOrderStatus.cancelConfirmBody') }}</p>
                  </div>
                </div>
                <div class="flex gap-2.5">
                  <button
                    class="ui-btn-primary ui-press flex-1 py-2.5 text-sm"
                    style="--color-secondary: #f43f5e; --color-secondary-rgb: 244,63,94"
                    :disabled="cancelling"
                    @click="cancelOrder"
                  >
                    <span aria-live="polite" aria-atomic="true">
                      {{ cancelling ? t('common.saving') : t('mktOrderStatus.cancelConfirmYes') }}
                    </span>
                  </button>
                  <button
                    class="ui-btn-outline ui-press px-4 py-2.5 text-sm"
                    :disabled="cancelling"
                    @click="cancelConfirming = false"
                  >{{ t('common.back') }}</button>
                </div>
              </div>
            </Transition>
          </div>
        </div>

        <!-- ETA countdown pill -->
        <Transition name="ui-fade">
          <div
            v-if="order?.estimated_ready_minutes && ['confirmed', 'preparing'].includes(order.status)"
            class="ui-panel ui-reveal flex items-center gap-3 border-emerald-500/30 bg-emerald-500/5 px-4 py-3"
            :style="{ '--ui-delay': '98ms' }"
            role="status"
          >
            <svg viewBox="0 0 20 20" fill="currentColor" class="h-5 w-5 shrink-0 text-emerald-400" aria-hidden="true"><path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm.75-13a.75.75 0 00-1.5 0v5c0 .414.336.75.75.75h4a.75.75 0 000-1.5h-3.25V5z" clip-rule="evenodd"/></svg>
            <p class="text-sm font-semibold text-emerald-200">
              <template v-if="countdownSeconds !== null && countdownSeconds > 0">
                {{ t('mktOrderStatus.etaReady', { min: Math.ceil(countdownSeconds / 60) }) }}
                <span class="ms-1.5 font-mono text-xs font-normal tabular-nums text-emerald-300/70">{{ Math.floor(countdownSeconds / 60) }}:{{ String(countdownSeconds % 60).padStart(2, '0') }}</span>
              </template>
              <template v-else>
                {{ t('mktOrderStatus.etaAnyMoment') }}
              </template>
            </p>
          </div>
        </Transition>

        <!-- Contact restaurant escape hatch — shown any time order is active and phone is known (B7) -->
        <div
          v-if="!['completed','cancelled'].includes(order.status) && order.tenant_phone"
          class="ui-reveal flex justify-center"
          :style="{ '--ui-delay': '92ms' }"
        >
          <a
            :href="`tel:${order.tenant_phone}`"
            class="inline-flex items-center gap-2 rounded-full border border-slate-700 bg-slate-800/60 px-4 py-2 text-xs font-medium text-slate-300 transition hover:border-slate-600 hover:bg-slate-800 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50"
            :aria-label="`${t(contactLabelKey(order.business_type, 'mktOrderStatus.contactRestaurant'))}: ${order.tenant_phone}`"
          >
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-3.5 w-3.5 shrink-0" aria-hidden="true"><path d="M2.3 2.3c.3-.3.8-.3 1.1 0l2 2c.3.3.3.8 0 1.1L4.2 6.6A9.5 9.5 0 0 0 9.4 11.8l1.2-1.2c.3-.3.8-.3 1.1 0l2 2c.3.3.3.8 0 1.1l-1 1c-1.2 1.2-6-1.2-8.4-3.6C2 8.7-.5 3.8.7 2.5l1-.3.6.1Z"/></svg>
            {{ t(contactLabelKey(order.business_type, 'mktOrderStatus.contactRestaurant')) }}
          </a>
        </div>

        <!-- Delivery-problem banner — a driver marked the delivery failed, but the backend
             keeps order.status at out_for_delivery (owner decides re-dispatch vs refund).
             Reassures the customer instead of the pill/stepper silently contradicting the
             red "Failed" in the tracker below. Shares the tenant OrderStatus.vue #233 copy. -->
        <div
          v-if="deliveryFailed"
          class="ui-reveal rounded-2xl border border-amber-500/40 bg-amber-500/10 px-4 py-3"
          :style="{ '--ui-delay': '104ms' }"
          role="status"
        >
          <p class="text-sm font-semibold text-amber-200">{{ t('orderStatus.deliveryProblemTitle') }}</p>
          <p class="mt-1 text-sm leading-relaxed text-amber-100/80">{{ t('orderStatus.deliveryProblemBody') }}</p>
        </div>

        <!-- Driver tracking panel (shared component) -->
        <DeliveryTracker :delivery="delivery" />

        <!-- Self-delivery (restaurant delivers itself — no platform driver to track) -->
        <div
          v-if="!delivery && order && order.fulfillment_type === 'delivery' && order.status === 'out_for_delivery'"
          class="ui-panel ui-reveal flex items-start gap-3 p-4 text-sm text-slate-300"
          :style="{ '--ui-delay': '112ms' }"
        >
          <span aria-hidden="true" class="shrink-0 text-base">🛵</span>
          <span>{{ t('mktOrderStatus.selfDelivery') }}</span>
        </div>

        <!-- Order items -->
        <div class="ui-panel ui-reveal space-y-3 p-4" :style="{ '--ui-delay': '140ms' }">
          <h2 class="ui-kicker">{{ t('mktOrderStatus.yourItems') }}</h2>
          <ul class="space-y-1.5">
            <li
              v-for="(item, idx) in order.items"
              :key="idx"
              class="flex items-start gap-2.5 rounded-xl border border-slate-800/70 bg-slate-950/40 px-3 py-2.5 text-sm"
              :class="item.is_comped ? 'opacity-60' : ''"
            >
              <span class="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-slate-700 bg-slate-800/60 text-[10px] font-bold text-slate-300 tabular-nums">
                {{ item.qty }}
              </span>
              <div class="min-w-0 flex-1">
                <p class="text-slate-200 leading-snug" :class="item.is_comped ? 'line-through text-slate-500' : ''">{{ item.dish_name }}
                  <span
                    v-if="item.is_comped"
                    class="ms-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-400 leading-none"
                    style="text-decoration:none"
                  >{{ t('waiterPage.compedBadge') }}</span>
                </p>
                <!-- Selected option modifiers (from snapshot) -->
                <p
                  v-if="item.options?.length"
                  class="mt-0.5 text-[11px] text-slate-500 leading-snug"
                >{{ item.options.map(o => o.name).join(' · ') }}</p>
                <!-- Customer note on this item -->
                <p
                  v-if="item.note"
                  class="mt-0.5 text-[11px] italic text-slate-500 leading-snug"
                >{{ item.note }}</p>
              </div>
              <span class="shrink-0 tabular-nums font-semibold text-[var(--color-secondary)]" :class="item.is_comped ? 'line-through text-slate-500' : ''">{{ formatCurrency(item.subtotal, order.currency) }}</span>
            </li>
          </ul>

          <!-- Totals — reconciles to the total:
               subtotal + delivery fee + tip − promo − loyalty = total. -->
          <div class="space-y-1 border-t border-slate-800/80 pt-2 text-sm">
            <div class="flex justify-between text-slate-500">
              <span>{{ t('mktOrderStatus.subtotal') }}</span>
              <span class="tabular-nums">{{ formatCurrency(mktSubtotal, order.currency) }}</span>
            </div>
            <div v-if="Number(order.delivery_fee) > 0" class="flex justify-between text-slate-500">
              <span>{{ t('mktOrderStatus.deliveryFee') }}</span>
              <span class="tabular-nums">{{ formatCurrency(order.delivery_fee, order.currency) }}</span>
            </div>
            <div v-if="Number(order.tip_amount) > 0" class="flex justify-between text-slate-500">
              <span>{{ t('mktOrderStatus.tip') }}</span>
              <span class="tabular-nums">{{ formatCurrency(order.tip_amount, order.currency) }}</span>
            </div>
            <div v-if="Number(order.promotion_discount) > 0" class="flex justify-between text-amber-300">
              <span>{{ order.applied_promotion_name || t('mktOrderStatus.promoDiscount') }}</span>
              <span class="tabular-nums">−{{ formatCurrency(order.promotion_discount, order.currency) }}</span>
            </div>
            <div v-if="Number(order.loyalty_discount) > 0" class="flex justify-between text-amber-400/90">
              <span>{{ t('mktOrderStatus.loyaltyDiscount') }}</span>
              <span class="tabular-nums">−{{ formatCurrency(order.loyalty_discount, order.currency) }}</span>
            </div>
            <div class="flex justify-between font-bold text-white">
              <span>{{ t('mktOrderStatus.total') }}</span>
              <span class="tabular-nums">{{ formatCurrency(order.total, order.currency) }}</span>
            </div>
            <!-- Wallet payment — applied toward the total, shown after it (not a line in the breakdown) -->
            <div v-if="Number(order.wallet_amount_paid) > 0" class="flex justify-between text-emerald-400/80">
              <span>{{ t('mktOrderStatus.walletPaid') }}</span>
              <span class="tabular-nums">−{{ formatCurrency(order.wallet_amount_paid, order.currency) }}</span>
            </div>
            <!-- Points earned celebration — visible on completed orders with loyalty earn -->
            <div
              v-if="order.status === 'completed' && order.points_earned > 0"
              class="mt-1.5 flex items-center justify-between rounded-lg border border-violet-500/20 bg-violet-500/8 px-3 py-1.5"
            >
              <span class="flex items-center gap-1.5 text-[11px] text-violet-300">
                <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="currentColor" class="h-3 w-3 shrink-0 text-violet-400" aria-hidden="true">
                  <path d="M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 .416 1.279l-3.046 2.97.719 4.192a.75.75 0 0 1-1.088.791L8 12.347l-3.766 1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z" />
                </svg>
                {{ t('mktOrderStatus.pointsEarned') }}
              </span>
              <span class="text-[12px] font-bold tabular-nums text-violet-200">+{{ order.points_earned }} {{ t('mktOrderStatus.pointsUnit') }}</span>
            </div>
          </div>
        </div>

        <!-- Terminal-state actions -->
        <div v-if="order.status === 'completed' || order.status === 'cancelled'" class="mt-2 flex gap-2">
          <button
            v-if="order.status === 'completed'"
            type="button"
            class="ui-press ui-reveal inline-flex flex-1 items-center justify-center gap-1.5 rounded-2xl border border-slate-700/60 bg-slate-800/50 py-3 text-sm font-semibold text-slate-300 transition-colors hover:bg-slate-800 print:hidden"
            :style="{ '--ui-delay': '160ms' }"
            @click="printReceipt"
          >
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4 shrink-0" aria-hidden="true">
              <path d="M6 9V2h12v7M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/>
              <rect x="6" y="14" width="12" height="8"/>
            </svg>
            {{ t('mktOrderStatus.printReceipt') }}
          </button>
          <button
            type="button"
            class="ui-press ui-reveal inline-flex flex-1 items-center justify-center gap-2 rounded-2xl border border-[var(--color-secondary)]/40 bg-[var(--color-secondary)]/8 py-3 text-sm font-semibold text-[var(--color-secondary)] transition-colors hover:bg-[var(--color-secondary)]/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40"
            :style="{ '--ui-delay': '180ms' }"
            @click="reorder"
          >
            <svg viewBox="0 0 16 16" class="h-4 w-4 shrink-0" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/>
            </svg>
            {{ t('mktOrderStatus.orderAgain') }}
          </button>
        </div>

        <!-- Rating prompt (completed, not yet rated) -->
        <div
          v-if="order.status === 'completed' && !order.has_rating"
          class="mt-3 ui-panel ui-reveal p-4 space-y-3"
          :style="{ '--ui-delay': '200ms' }"
        >
          <p class="text-sm font-semibold text-slate-200">{{ t('mktOrderStatus.rateTitle') }}</p>
          <div class="flex gap-2" role="radiogroup" :aria-label="t('mktOrderStatus.rateTitle')">
            <button
              v-for="star in 5"
              :key="star"
              type="button"
              role="radio"
              class="ui-touch-target ui-press flex items-center justify-center text-3xl leading-none transition-transform hover:scale-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60 focus-visible:rounded-lg"
              :aria-label="t('mktOrderStatus.ratingLabel', { score: star })"
              :aria-checked="star <= mktRatingScore"
              :tabindex="star === (mktRatingScore || 1) ? 0 : -1"
              @click="mktRatingScore = star"
              @keydown="onStarKey($event, star)"
            >
              <span :class="star <= mktRatingScore ? 'text-amber-400' : 'text-slate-700'">★</span>
            </button>
          </div>
          <textarea
            v-model="mktRatingComment"
            rows="2"
            :placeholder="t('mktOrderStatus.rateCommentPlaceholder')"
            :aria-label="t('mktOrderStatus.rateCommentPlaceholder')"
            class="ui-textarea w-full resize-none text-sm"
          />
          <button
            :disabled="mktRatingScore === 0 || mktRatingSubmitting"
            :aria-busy="mktRatingSubmitting"
            class="ui-btn-primary inline-flex items-center gap-2 px-4 py-2 text-sm disabled:opacity-40"
            @click="submitMktRating"
          >
            <svg v-if="mktRatingSubmitting" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ mktRatingSubmitting ? t('mktOrderStatus.rateSubmitting') : t('mktOrderStatus.rateSubmit') }}
          </button>
        </div>

        <!-- Already rated -->
        <div
          v-else-if="order.status === 'completed' && order.has_rating"
          class="mt-3 flex items-center gap-2.5 rounded-2xl border border-emerald-500/20 bg-emerald-500/6 px-4 py-3 text-sm font-medium text-emerald-300"
        >
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4 shrink-0" aria-hidden="true"><path fill-rule="evenodd" d="M16.704 4.153a.75.75 0 01.143 1.052l-8 10.5a.75.75 0 01-1.127.075l-4.5-4.5a.75.75 0 011.06-1.06l3.894 3.893 7.48-9.817a.75.75 0 011.05-.143z" clip-rule="evenodd" /></svg>
          {{ t('mktOrderStatus.rateThankYou') }}
        </div>
      </template>
    </div>

    <CustomerAuthModal
      v-if="claimModalOpen"
      @close="claimModalOpen = false"
      @authenticated="onClaimAuthenticated"
    />

    <!-- Push-permission priming soft-ask (self-gated; triggered post-checkout) -->
    <PushPrimingSheet ref="pushPrimingSheet" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useI18n } from '../composables/useI18n';
import { useOrderRating } from '../composables/useOrderRating';
import { useToastStore } from '../stores/toast';
import api from '../lib/api';
import DeliveryTracker from '../components/DeliveryTracker.vue';
import CustomerAuthModal from '../components/CustomerAuthModal.vue';
import PushPrimingSheet from '../components/PushPrimingSheet.vue';
import { useCustomerStore } from '../stores/customer';
import { customerStatusKey } from '../lib/orderStatusMeta';
import { cancelFailedLabelKey, contactLabelKey } from '../lib/deliveryVocab';

const { t, formatDateTime, formatCurrency } = useI18n();
const route = useRoute();
const router = useRouter();
const toast = useToastStore();
const customerStore = useCustomerStore();


const slug = route.params.slug;
const orderNumber = route.params.orderNumber;

const loading = ref(true);
const refreshing = ref(false);
const fetchError = ref(false);
// Distinguish a 404 (dead / expired / mistyped link) from a transient error so the
// UI can offer "back to marketplace" instead of a Retry that loops forever.
const notFound = ref(false);
const order = ref(null);
const pollFailures = ref(0);
// Only announce when status genuinely changes — not on every poll cycle that
// re-assigns the same order object (which would re-trigger screen readers).
const liveStatus = ref('');
watch(() => order.value?.status, (newStatus) => {
  if (newStatus && newStatus !== liveStatus.value) liveStatus.value = newStatus;
});

// ── Just-placed celebration banner ────────────────────────────────────────────
const showJustPlacedBanner = ref(false);
let _justPlacedTimer = null;

// ── Soft-capture: claim this guest order into a platform account ───────────────
// A guest who just placed this order can one-tap verify their phone to save it to their
// Kepoli account, which links the order server-side (POST /customer/orders/claim/) so it
// becomes reorderable — the acquisition-flywheel keystone. Shown only to a not-signed-in
// viewer of their just-placed order; the backend enforces the phone-digits match, so the
// CTA is optimistic (a mismatch surfaces as a clear message rather than being pre-hidden).
const canClaim = ref(false);        // set in onMounted when the device stamp matches this order
const claimed = ref(false);
const claiming = ref(false);
const claimModalOpen = ref(false);
const showClaimCta = computed(
  () => canClaim.value && !customerStore.isAuthenticated && !claimed.value
);
// Push-permission priming soft-ask — triggered post-checkout (high-intent moment).
// The sheet self-gates (supported + permission==='default' + push enabled + not
// recently dismissed) and only fires the real OS prompt on accept. It owns the
// permission ask: no raw Notification.requestPermission() on mount (C-04).
const pushPrimingSheet = ref(null);
const onClaimAuthenticated = async () => {
  claimModalOpen.value = false;
  claiming.value = true;
  try {
    await api.post('/customer/orders/claim/', { restaurant: slug, order_number: orderNumber });
    claimed.value = true;
    toast.show(t('mktOrderStatus.claimSuccess'), 'success');
  } catch (err) {
    const code = err?.response?.data?.code;
    if (code === 'already_claimed') {
      claimed.value = true;
      toast.show(t('mktOrderStatus.claimAlready'), 'info');
    } else if (code === 'phone_mismatch') {
      toast.show(t('mktOrderStatus.claimPhoneMismatch'), 'error');
    } else {
      toast.show(t('mktOrderStatus.claimError'), 'error');
    }
  } finally {
    claiming.value = false;
  }
};

// ── ETA countdown (estimated_ready_minutes from backend) ─────────────────────
const countdownSeconds = ref(null);
let _countdownTimer = null;
const _updateCountdown = () => {
  const o = order.value;
  if (!o?.estimated_ready_minutes || !o?.created_at || !['confirmed', 'preparing'].includes(o.status)) {
    countdownSeconds.value = null;
    return;
  }
  // Prefer the server "ready by" anchor (owner's "ready in X min from now" intent); fall back to
  // created_at + minutes for pre-migration / placement-time ETAs where created_at is valid.
  const readyAt = o.estimated_ready_at
    ? new Date(o.estimated_ready_at).getTime()
    : new Date(o.created_at).getTime() + o.estimated_ready_minutes * 60_000;
  countdownSeconds.value = Math.floor((readyAt - Date.now()) / 1000);
};
watch(() => [order.value?.estimated_ready_minutes, order.value?.estimated_ready_at, order.value?.created_at, order.value?.status], () => {
  _updateCountdown();
  clearInterval(_countdownTimer);
  if (countdownSeconds.value !== null) _countdownTimer = setInterval(_updateCountdown, 1000);
});

// ── Delivery-code copy ─────────────────────────────────────────────────────────
const codeCopied = ref(false);
let _codeCopiedTimer = null;
const copyDeliveryCode = (code) => {
  if (!code) return;
  navigator.clipboard.writeText(String(code)).then(() => {
    codeCopied.value = true;
    clearTimeout(_codeCopiedTimer);
    _codeCopiedTimer = setTimeout(() => { codeCopied.value = false; }, 2000);
  }).catch(() => {/* best-effort */});
};

// ── Delivery tracking (driver card + live map rendered by <DeliveryTracker>) ─────
const delivery = ref(null);

const fetchDelivery = async () => {
  try {
    const res = await api.get(`/marketplace/track/${orderNumber}/`, {
      params: { restaurant: slug },
    });
    delivery.value = res.data;
  } catch (err) {
    // Only a real 404 means there is no delivery job (pickup order, or not yet
    // dispatched) — clear the panel. A transient 5xx / network blip on the 10s poll
    // must NOT null the job: that would make the driver card + live map vanish AND
    // render the "restaurant is delivering it itself" self-delivery block (an
    // affirmatively false state) until the next good poll, thrashing the Leaflet map.
    // Keep the last-known job — mirrors fetchStatus's 404-only reset above.
    if (err?.response?.status === 404) delivery.value = null;
  }
};

// A driver marked the delivery FAILED, but the backend deliberately leaves order.status at
// out_for_delivery (the owner decides re-dispatch vs refund). Without this, the stepper keeps
// highlighting "Out for delivery" as the active step while the driver card below shows a red
// "Failed" — a direct on-screen contradiction with no clear problem state for the customer.
// When true we surface a reassuring banner and stop the stepper asserting the step is in
// progress. Mirrors the tenant OrderStatus.vue #233 fix (reuses the shared orderStatus.* copy).
const deliveryFailed = computed(() =>
  delivery.value?.status === 'failed'
  && order.value?.status === 'out_for_delivery'
);

// Driver rating now lives in <DeliveryTracker> (shared by both order pages).

const printReceipt = () => window.print();

// ── Rating ────────────────────────────────────────────────────────────────────
// Shared rating submit + error-code mapping (see composables/useOrderRating). Destructured to
// the template's existing names. On success: mark rated locally so the prompt hides without
// waiting for the next poll.
const {
  score: mktRatingScore,
  comment: mktRatingComment,
  submitting: mktRatingSubmitting,
  submit: submitMktRating,
} = useOrderRating({
  getOrderNumber: () => order.value.order_number,
  i18nPrefix: 'mktOrderStatus',
  onRated: () => { if (order.value) order.value = { ...order.value, has_rating: true }; },
  // Public host: post to the SHARED marketplace order-rating route (the tenant
  // /orders/<n>/rate/ route 404s here), carrying the restaurant slug so the backend
  // enters the right tenant schema. `slug` = route.params.slug (same as every other call).
  buildRateUrl: (num) => `/marketplace/order/${num}/rate/?restaurant=${encodeURIComponent(slug)}`,
});

// Roving-tabindex keyboard support for the star radiogroup: only the selected star (or the
// first, when none is chosen) is tabbable, and Arrow/Home/End move both selection and focus —
// the ARIA radiogroup contract. Click behaviour is unchanged. (C-05; mirrors OrderStatus.vue.)
const onStarKey = (e, star) => {
  let next;
  switch (e.key) {
    case "ArrowRight":
    case "ArrowUp":
      next = Math.min(5, star + 1);
      break;
    case "ArrowLeft":
    case "ArrowDown":
      next = Math.max(1, star - 1);
      break;
    case "Home":
      next = 1;
      break;
    case "End":
      next = 5;
      break;
    default:
      return;
  }
  e.preventDefault();
  mktRatingScore.value = next;
  e.currentTarget?.parentElement?.querySelectorAll('[role="radio"]')?.[next - 1]?.focus();
};

// ── Reorder ───────────────────────────────────────────────────────────────────
const reorder = () => {
  if (!order.value?.items?.length) return;
  router.push({
    name: 'marketplace-menu',
    params: { slug },
    state: {
      reorderItems: order.value.items.map((i) => ({
        slug: i.dish_slug,
        name: i.dish_name,
        price: Number(i.unit_price),
        qty: i.qty,
        // Carry the selected options + note so reorder rebuilds the exact line (the
        // resolver revalidates + re-prices them). Dropping them re-priced at base and
        // hard-failed checkout for required-option dishes. The track payload exposes
        // both (accounts.views MarketplaceOrderStatusView items).
        options: Array.isArray(i.options) ? i.options : [],
        note: typeof i.note === 'string' ? i.note : '',
      })),
    },
  });
};

const formatScheduledFor = (iso) => {
  if (!iso) return '';
  try {
    return formatDateTime(iso, { weekday: 'short', dateStyle: undefined, timeStyle: undefined, day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  } catch {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString();
  }
};

// ── Status stepper ────────────────────────────────────────────────────────────
// Fulfillment-aware stepper: pickup / dine-in orders never go "out for delivery",
// so that phantom step — and the progress math it skews (a ready-for-pickup order
// otherwise reads 4/6) — must not show for them. Mirrors the tenant OrderStatus.vue,
// which builds its steps per fulfillment type.
const statusSteps = computed(() => {
  const steps = [];
  // A scheduled (advance) order is a real first step: without it a scheduled order
  // matches no step, so currentStatusIdx is -1 and progress reads 0% (C-01). The
  // step stays first once scheduled_for is set, even after the order moves on (it
  // was scheduled) — the label resolves via the existing mktOrderStatus.scheduled key.
  if (order.value?.status === 'scheduled' || order.value?.scheduled_for) steps.push({ key: 'scheduled' });
  steps.push(
    { key: 'pending' },
    { key: 'confirmed' },
    { key: 'preparing' },
    { key: 'ready' },
  );
  if (order.value?.fulfillment_type === 'delivery') steps.push({ key: 'out_for_delivery' });
  steps.push({ key: 'completed' });
  return steps;
});

// Stepper node label. A delivery order's "ready" node means the food is packed
// and waiting for a driver — "Ready to dispatch" — not "Ready for pickup".
const stepLabel = (key) =>
  key === 'ready' && order.value?.fulfillment_type === 'delivery'
    ? t('mktOrderStatus.readyDispatch')
    : key === 'preparing'
      // Heavy40 C: shop stepper reads "Packing" (existing key).
      ? t(customerStatusKey("preparing", order.value?.business_type) === 'ownerOrders.statusPacking'
        ? 'ownerOrders.statusPacking'
        : 'mktOrderStatus.preparing')
      : t(`mktOrderStatus.${key}`);

// True food subtotal, derived by inverting the backend total identity
// (total = food_subtotal + delivery_fee − promo − loyalty + tip) so the receipt
// breakdown reconciles to the total exactly.
const mktSubtotal = computed(() => {
  const o = order.value || {};
  return (
    (Number(o.total) || 0)
    - (Number(o.delivery_fee) || 0)
    - (Number(o.tip_amount) || 0)
    + (Number(o.promotion_discount) || 0)
    + (Number(o.loyalty_discount) || 0)
  );
});

const currentStatusIdx = computed(() => {
  if (!order.value) return -1;
  return statusSteps.value.findIndex((s) => s.key === order.value.status);
});

const isCurrentStep = (key) => order.value?.status === key;
const isStepDone = (key) => {
  const idx = statusSteps.value.findIndex((s) => s.key === key);
  return idx >= 0 && idx < currentStatusIdx.value;
};
// The out-for-delivery node when the driver marked the delivery failed: it must read as a
// problem, not an in-progress step (no pulse ring, no "current" styling/label).
const stepFailed = (key) => deliveryFailed.value && key === 'out_for_delivery';

const stepClass = (key) => {
  if (order.value?.status === 'cancelled') {
    return 'border-slate-700 bg-slate-900 text-slate-600';
  }
  if (stepFailed(key)) return 'border-amber-500/60 bg-amber-500/20 text-amber-300';
  if (isCurrentStep(key)) return 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/20 text-[var(--color-secondary)]';
  if (isStepDone(key)) return 'border-[var(--color-secondary)] bg-[var(--color-secondary)] text-slate-950';
  return 'border-slate-700 bg-slate-900 text-slate-600';
};

const progressPercent = computed(() => {
  const idx = currentStatusIdx.value;
  if (idx < 0) return 0;
  return Math.round(((idx + 1) / statusSteps.value.length) * 100);
});

// ── Polling ───────────────────────────────────────────────────────────────────
let _pollTimer = null;
const TERMINAL_STATUSES = new Set(['completed', 'cancelled']);

const manualRefresh = async () => {
  if (refreshing.value) return;
  refreshing.value = true;
  try { await fetchStatus(); } finally { refreshing.value = false; }
};

const fetchStatus = async () => {
  fetchError.value = false;
  notFound.value = false;
  try {
    const res = await api.get(`/marketplace/order/${orderNumber}/`, {
      params: { restaurant: slug },
    });
    order.value = res.data;
    pollFailures.value = 0;
    // Stop polling when terminal
    if (TERMINAL_STATUSES.has(res.data.status)) {
      clearInterval(_pollTimer);
      _pollTimer = null;
    }
  } catch (err) {
    // A 404 means the order number is dead / expired / mistyped — retrying can never
    // succeed, so flag it as not-found (only when we have no order to keep showing) and
    // stop the poll instead of hammering a permanent 404.
    if (err?.response?.status === 404 && !order.value) {
      notFound.value = true;
      clearInterval(_pollTimer);
      _pollTimer = null;
    } else {
      fetchError.value = true;
      pollFailures.value += 1;
    }
  } finally {
    loading.value = false;
  }
};

const cancelling = ref(false);
const cancelConfirming = ref(false);
const cancelOrder = async () => {
  if (cancelling.value) return;
  cancelling.value = true;
  try {
    await api.post(`/marketplace/order/${orderNumber}/cancel/`, { restaurant: slug });
    // The server auto-refunds the wallet on cancel — force-refresh the customer
    // (fire-and-forget) so the balance isn't the stale pre-refund one.
    if (customerStore.isAuthenticated) customerStore.fetchCustomer(true);
    toast.show(t('mktOrderStatus.cancelledOk'), 'success');
    cancelConfirming.value = false;
    await fetchStatus();
  } catch (err) {
    const code = err?.response?.data?.code;
    toast.show(code === 'cancel_too_late' ? t('mktOrderStatus.cancelTooLate') : t(cancelFailedLabelKey(order.value?.business_type)), 'error');
    cancelConfirming.value = false;
  } finally {
    cancelling.value = false;
  }
};

const onMktStatusVisible = () => {
  if (document.visibilityState === 'visible' && _pollTimer) {
    fetchStatus();
    fetchDelivery();
  }
};

onMounted(() => {
  // Show celebration banner if arriving within 60s of placing this order
  try {
    const lastNum = localStorage.getItem('mktLastOrderNumber');
    const lastAt = parseInt(localStorage.getItem('mktLastOrderAt') || '0', 10);
    if (lastNum === String(orderNumber)) {
      // Guest soft-capture CTA — persists (no time cap) until claimed or the viewer signs
      // in, so it survives the multi-step phone-OTP flow.
      canClaim.value = true;
      // Celebration banner — only within the first 60 s, and auto-hides after 5 s.
      if ((Date.now() - lastAt) < 60000) {
        showJustPlacedBanner.value = true;
        _justPlacedTimer = setTimeout(() => { showJustPlacedBanner.value = false; }, 5000);
        // High-intent moment: just placed this order → soft-ask for push permission.
        // The sheet self-gates and only fires the real OS prompt on accept (C-04).
        pushPrimingSheet.value?.maybeShow?.();
      }
    }
  } catch { /* storage unavailable */ }
  fetchStatus();
  fetchDelivery();
  document.addEventListener('visibilitychange', onMktStatusVisible);
  _pollTimer = setInterval(() => {
    if (document.visibilityState === 'hidden') return;
    fetchStatus();
    fetchDelivery();
  }, 10000);
});

onBeforeUnmount(() => {
  if (_justPlacedTimer) clearTimeout(_justPlacedTimer);
  clearInterval(_pollTimer);
  clearInterval(_countdownTimer);
  document.removeEventListener('visibilitychange', onMktStatusVisible);
});
</script>
