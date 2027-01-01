<template>
  <div class="space-y-4 sm:space-y-5">

    <!-- ── Current plan ──────────────────────────────────────────────── -->
    <section class="ui-panel ui-reveal space-y-4 p-4">
      <div class="space-y-0.5">
        <p class="ui-section-kicker">{{ t('ownerBilling.currentPlanSection') }}</p>
        <h2 class="ui-display text-lg font-semibold text-white">{{ t('ownerBilling.yourPlan') }}</h2>
      </div>

      <div class="ui-glass p-4">
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="space-y-3">
            <div class="flex flex-wrap items-center gap-3">
              <span class="ui-chip-strong">
                {{ currentTierName }}
              </span>
              <span class="ui-status-pill">
                {{ t('ownerBilling.active') }}
              </span>
              <span v-if="currentPlanPrice" class="text-sm font-semibold tabular-nums text-slate-200">
                {{ currentPlanPrice }}
              </span>
            </div>
            <ul class="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2">
              <li
                v-for="f in currentPlanFeatures"
                :key="f.label"
                class="flex items-center gap-2 text-sm"
              >
                <svg v-if="f.ok" aria-hidden="true" viewBox="0 0 16 16" class="h-3.5 w-3.5 shrink-0 text-emerald-400" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M3 8l4 4 6-7"/>
                </svg>
                <svg v-else aria-hidden="true" viewBox="0 0 16 16" class="h-3.5 w-3.5 shrink-0 text-slate-600" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M4 12l8-8M12 12L4 4"/>
                </svg>
                <span :class="f.ok ? 'text-slate-200' : 'text-slate-500'">{{ f.label }}</span>
                <span class="sr-only">{{ f.ok ? t('common.included') : t('common.notIncluded') }}</span>
              </li>
            </ul>
          </div>
        </div>
      </div>

      <!-- Usage limits (only shown when plan has limits set) -->
      <div v-if="usageLimits.length" class="space-y-3">
        <p class="ui-section-kicker">{{ t('ownerBilling.usageTitle') }}</p>
        <div class="space-y-3">
          <div v-for="u in usageLimits" :key="u.key" class="space-y-1.5">
            <div class="flex items-center justify-between text-sm">
              <span class="text-slate-300">{{ u.label }}</span>
              <span class="tabular-nums" :class="u.pct >= 100 ? 'font-semibold text-red-400' : u.pct >= 80 ? 'text-amber-300' : 'text-slate-400'">
                {{ u.current }} / {{ u.limit }}
              </span>
            </div>
            <div
              class="h-1.5 w-full rounded-full bg-slate-800"
              role="progressbar"
              :aria-valuenow="u.current"
              :aria-valuemin="0"
              :aria-valuemax="u.limit"
              :aria-label="u.label"
            >
              <div
                class="h-1.5 rounded-full transition-all duration-500"
                :class="u.pct >= 100 ? 'bg-red-500' : u.pct >= 80 ? 'bg-amber-400' : 'bg-emerald-500/80'"
                :style="{ width: Math.min(u.pct, 100) + '%' }"
              />
            </div>
            <p v-if="u.pct >= 100" class="text-xs text-red-400" role="alert">
              {{ t('ownerBilling.limitReached', { label: u.label }) }}
            </p>
          </div>
        </div>
      </div>

      <div
        v-if="hasPendingRequest"
        class="flex items-start gap-3 rounded-xl border border-amber-500/30 bg-amber-500/8 px-4 py-3"
        role="status"
      >
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-amber-400" fill="currentColor">
          <path fill-rule="evenodd" d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 5a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 5zm0 9a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/>
        </svg>
        <div class="flex-1 space-y-2">
          <p class="text-sm text-amber-200">{{ t('ownerBilling.pendingRequestNote') }}</p>
          <button
            v-if="pendingRequest"
            type="button"
            class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-60"
            :disabled="planActionBusy === 'cancel-upgrade'"
            :aria-busy="planActionBusy === 'cancel-upgrade'"
            @click="cancelPendingUpgrade"
          >{{ t('ownerBilling.cancelRequest') }}</button>
        </div>
      </div>
    </section>

    <!-- ── Available upgrades ─────────────────────────────────────────── -->

    <!-- Cash subscription (16 Dec 2026): trial countdown, amount due,
         cash instructions + WhatsApp. No online payment rail. -->
    <section v-if="cashError && !cashBilling" class="ui-panel ui-reveal p-4">
      <div role="alert" class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3">
        <p id="billing-cash-error" class="flex-1 text-sm text-red-300">{{ t('cashBilling.loadFailed') }}</p>
        <button
          type="button"
          class="ui-press ui-touch-target shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
          aria-describedby="billing-cash-error"
          @click="fetchAll(true)"
        >{{ t('common.retry') }}</button>
      </div>
    </section>
    <section v-if="cashBilling" class="ui-panel ui-reveal space-y-4 p-4">
      <div class="space-y-0.5">
        <p class="ui-section-kicker">{{ t('cashBilling.title') }}</p>
        <h2 class="ui-display text-lg font-semibold text-white">
          <span v-if="cashBilling.in_trial || cashBilling.trial_pending_publish">{{ t('cashBilling.trialTitle') }}</span>
          <span v-else-if="cashBilling.amount_due">{{ t('cashBilling.amountDue') }}: {{ cashBilling.amount_due }} {{ cashBilling.currency }}</span>
          <span v-else>{{ t('cashBilling.statusPaid') }}</span>
        </h2>
        <p v-if="cashBilling.in_trial" class="ui-subtle text-sm">
          {{ t('cashBilling.trialDaysLeft', { days: cashBilling.trial_days_left, date: cashBilling.trial_ends_at?.slice(0, 10) }) }}
        </p>
        <p v-else-if="cashBilling.trial_pending_publish" class="ui-subtle text-sm">
          {{ t('cashBilling.trialPendingPublish', { days: cashBilling.trial_days_total }) }}
        </p>
        <p v-if="cashBilling.status === 'grace'" role="alert" class="text-sm font-semibold text-amber-300">
          {{ t('cashBilling.statusGrace', { date: cashBilling.grace_ends_at }) }}
        </p>
        <p v-if="cashBilling.status === 'suspended'" role="alert" class="text-sm font-semibold text-red-300">
          {{ t('cashBilling.statusSuspended') }}
        </p>
        <!-- Arrears truth (21 Dec): stacked unpaid invoices total, not
             just the oldest month amount_due points at. -->
        <p
          v-if="cashBilling.arrears?.arrears_count > 1"
          role="alert"
          class="rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2 text-sm font-semibold text-red-200"
        >
          {{ t('cashBilling.arrearsTotal', { total: cashBilling.arrears.arrears_total, currency: cashBilling.arrears.currency, count: cashBilling.arrears.arrears_count, date: cashBilling.arrears.oldest_due_date, days: cashBilling.arrears.days_overdue }) }}
        </p>
        <p v-else-if="cashBilling.arrears?.stage === 'due_soon'" role="status" class="text-sm font-semibold text-amber-200">
          {{ t('cashBilling.dueSoonNote', { total: cashBilling.arrears.total_unpaid, currency: cashBilling.arrears.currency, date: cashBilling.arrears.next_due_date, days: cashBilling.arrears.days_until_due }) }}
        </p>
      </div>
      <div v-if="cashBilling.current_invoice" class="ui-glass space-y-2 p-4 text-sm text-slate-200">
        <p>{{ t('cashBilling.amountDue') }}: <strong class="tabular-nums">{{ cashBilling.current_invoice.amount }} {{ cashBilling.current_invoice.currency }}</strong></p>
        <p>{{ t('cashBilling.dueDate') }}: {{ cashBilling.current_invoice.due_date }} · {{ t('cashBilling.period') }}: {{ cashBilling.current_invoice.period_start }} → {{ cashBilling.current_invoice.period_end }}</p>
        <p class="font-semibold text-white">{{ t('cashBilling.cashTitle') }}</p>
        <p>{{ t('cashBilling.cashReference') }}: <code>{{ cashBilling.cash_instructions?.reference }}</code></p>
        <a
          v-if="cashBilling.whatsapp_reminder?.link"
          :href="cashBilling.whatsapp_reminder.link"
          target="_blank"
          rel="noopener"
          class="ui-btn-primary inline-flex px-4 py-2 text-sm"
        >{{ t('cashBilling.whatsappCta') }}</a>
        <p v-else class="text-xs text-slate-400">{{ t('cashBilling.whatsappNotConfigured') }}</p>
        <div class="border-t border-slate-800 pt-3">
          <p class="font-semibold text-white">{{ t('cashBilling.wireTitle') }}</p>
          <template v-if="cashBilling.bank_instructions?.configured">
            <p>{{ t('cashBilling.wireBeneficiary') }}: <strong>{{ cashBilling.bank_instructions.beneficiary }}</strong></p>
            <p v-if="cashBilling.bank_instructions.bank_name">{{ t('cashBilling.wireBank') }}: {{ cashBilling.bank_instructions.bank_name }}</p>
            <p>{{ t('cashBilling.wireRib') }}: <code class="break-all">{{ cashBilling.bank_instructions.rib }}</code></p>
            <p>{{ t('cashBilling.wireReference') }}: <code>{{ cashBilling.bank_instructions.reference }}</code></p>
            <p class="text-xs text-slate-400">{{ t('cashBilling.wireProof') }}</p>
          </template>
          <p v-else class="text-xs text-slate-400">{{ t('cashBilling.wireNotConfigured') }}</p>
        </div>
      </div>
      <div v-if="cashBilling.invoices?.length" class="space-y-1 text-xs text-slate-400">
        <p class="ui-kicker">{{ t('cashBilling.historyTitle') }}</p>
        <p v-for="inv in cashBilling.invoices" :key="inv.id" class="tabular-nums">
          {{ inv.period_start }} → {{ inv.period_end }} · {{ inv.amount }} {{ inv.currency }} · {{ inv.status }}<span v-if="inv.status === 'paid'"> · {{ inv.payment_method === 'bank_transfer' ? t('cashBilling.methodWire') : t('cashBilling.methodCash') }}</span>
        </p>
      </div>
    </section>
    <section v-if="loading" class="ui-panel p-4 ui-reveal" style="--ui-delay: 56ms">
      <div class="mb-3 space-y-1">
        <div class="h-2.5 w-20 animate-pulse rounded bg-slate-700/50" />
        <div class="h-5 w-40 animate-pulse rounded bg-slate-700/60" />
      </div>
      <div class="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <div v-for="i in 2" :key="i" class="animate-pulse space-y-3 rounded-2xl border border-slate-700/40 bg-slate-900/40 p-4">
          <div class="h-5 w-24 rounded-full bg-slate-700/60" />
          <div class="space-y-2">
            <div v-for="j in 4" :key="j" class="flex items-center gap-2">
              <div class="h-3.5 w-3.5 rounded-full bg-slate-700/50" />
              <div class="h-3 rounded bg-slate-800/60" :style="`width: ${80 + j * 20}px`" />
            </div>
          </div>
          <div class="h-9 rounded-xl bg-slate-700/40" />
        </div>
      </div>
    </section>

    <section v-else-if="targets.length" class="ui-panel ui-reveal space-y-4 p-4" style="--ui-delay: 56ms">
      <div class="space-y-0.5">
        <p class="ui-section-kicker">{{ t('ownerBilling.upgradeSection') }}</p>
        <h2 class="ui-display text-lg font-semibold text-white">{{ t('ownerBilling.upgradeTitle') }}</h2>
        <p class="ui-subtle">{{ t('ownerBilling.upgradeHint') }}</p>
        <p class="text-xs text-amber-300">{{ t('ownerBilling.upgradeApprovalsHeld') }}</p>
      </div>

      <div
        class="grid gap-4"
        :class="targets.length === 1 ? 'max-w-sm' : targets.length === 2 ? 'sm:grid-cols-2' : 'sm:grid-cols-2 xl:grid-cols-3'"
      >
        <button
          v-for="target in targets"
          :key="target.code"
          type="button"
          class="relative rounded-2xl border p-4 text-start transition-all duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/50 disabled:cursor-not-allowed disabled:opacity-40 ui-press"
          :class="selectedCode === target.code
            ? 'border-[var(--color-secondary)] ring-2 ring-[var(--color-secondary)]/20 bg-[var(--color-secondary)]/6'
            : 'border-slate-700 bg-slate-900/50 hover:border-slate-500 hover:bg-slate-900/80'"
          :disabled="!target.can_request || hasPendingRequest"
          :aria-pressed="selectedCode === target.code"
          :aria-label="target.name"
          @click="selectedCode === target.code ? (selectedCode = '') : (selectedCode = target.code)"
        >
          <!-- Selected badge -->
          <div
            v-if="selectedCode === target.code"
            class="absolute end-3 top-3 flex h-5 w-5 items-center justify-center rounded-full bg-[var(--color-secondary)] text-slate-950"
            aria-hidden="true"
          >
            <svg aria-hidden="true" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3">
              <path d="M2 6l3 3 5-5"/>
            </svg>
          </div>

          <!-- Coming soon / unpriced badge: not sellable, can_request=false -->
          <span
            v-if="!target.is_active"
            class="absolute start-3 top-3 rounded-full border border-sky-700/50 bg-sky-900/30 px-2 py-0.5 text-[10px] font-semibold text-sky-400"
          >
            {{ t('common.soon') }}
          </span>
          <span
            v-else-if="target.can_request_reason === 'plan_unpriced'"
            class="absolute start-3 top-3 rounded-full border border-amber-700/50 bg-amber-900/30 px-2 py-0.5 text-[10px] font-semibold text-amber-300"
          >
            {{ t('pricing.priceTodo') }}
          </span>

          <div class="space-y-4 pe-6">
            <div class="flex flex-wrap items-center gap-2">
              <span class="rounded-full border border-slate-600 bg-slate-800 px-3 py-1 text-[11px] font-bold uppercase tracking-widest text-slate-200">
                {{ target.name }}
              </span>
              <span v-if="targetPriceLabel(target)" class="text-sm font-semibold tabular-nums text-slate-100">
                {{ targetPriceLabel(target) }}
              </span>
            </div>
            <p v-if="target.proration_quote" class="rounded-lg border border-slate-700/70 bg-slate-950/50 px-3 py-2 text-xs leading-relaxed text-slate-200">
              <span v-if="Number(target.proration_quote.amount) > 0" class="font-semibold text-white">
                {{ t('ownerBilling.quoteDueToday', { amount: target.proration_quote.amount, currency: target.proration_quote.currency }) }}
              </span>
              <span v-else class="font-semibold text-emerald-300">{{ t('ownerBilling.quoteFreeToday') }}</span>
              <span v-if="Number(target.proration_quote.base_amount_due) > 0" class="block text-amber-300">
                {{ t('ownerBilling.quoteBaseDue', { base: target.proration_quote.base_amount_due, prorated: target.proration_quote.prorated_amount, currency: target.proration_quote.currency }) }}
              </span>
              <span class="block text-slate-400">
                {{ target.proration_quote.basis === 'trial'
                  ? t('ownerBilling.quoteTrialNote', { amount: target.proration_quote.renewal_amount, currency: target.proration_quote.currency, date: target.proration_quote.period_end })
                  : t('ownerBilling.quoteBasis', { remaining: target.proration_quote.remaining_days, period: target.proration_quote.period_days, amount: target.proration_quote.renewal_amount, currency: target.proration_quote.currency, date: target.proration_quote.period_end }) }}
              </span>
            </p>
            <ul class="space-y-2">
              <li
                v-for="f in targetFeatures(target)"
                :key="f.label"
                class="flex items-center gap-2.5 text-xs"
              >
                <svg v-if="f.ok" aria-hidden="true" viewBox="0 0 16 16" class="h-3.5 w-3.5 shrink-0 text-emerald-400" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M3 8l4 4 6-7"/>
                </svg>
                <svg v-else aria-hidden="true" viewBox="0 0 16 16" class="h-3.5 w-3.5 shrink-0 text-slate-700" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M4 12l8-8M12 12L4 4"/>
                </svg>
                <span :class="f.ok ? 'text-slate-200' : 'text-slate-600'">{{ f.label }}</span>
                <span class="sr-only">{{ f.ok ? t('common.included') : t('common.notIncluded') }}</span>
              </li>
            </ul>
          </div>
        </button>
      </div>

      <!-- Upgrade request form -->
      <Transition name="billing-form">
        <div
          v-if="selectedCode && !hasPendingRequest"
          class="overflow-hidden rounded-2xl border border-slate-700 bg-slate-900/70"
        >
          <div class="space-y-4 p-4">
            <div class="space-y-0.5">
              <p class="text-sm font-semibold text-white">
                {{ t('ownerBilling.requestFormTitle', { plan: selectedPlanName }) }}
              </p>
              <p class="ui-subtle text-xs">{{ t('ownerBilling.requestFormHint') }}</p>
              <p v-if="selectedQuote" class="rounded-lg border border-amber-500/30 bg-amber-500/8 px-3 py-2 text-sm text-amber-100" role="status">
                {{ Number(selectedQuote.amount) > 0
                  ? t('ownerBilling.quoteDueToday', { amount: selectedQuote.amount, currency: selectedQuote.currency })
                  : t('ownerBilling.quoteFreeToday') }}
                <span v-if="Number(selectedQuote.base_amount_due) > 0" class="block text-xs text-amber-200">
                  {{ t('ownerBilling.quoteBaseDue', { base: selectedQuote.base_amount_due, prorated: selectedQuote.prorated_amount, currency: selectedQuote.currency }) }}
                </span>
                <span class="block text-xs text-amber-200/80">
                  {{ selectedQuote.basis === 'trial'
                    ? t('ownerBilling.quoteTrialNote', { amount: selectedQuote.renewal_amount, currency: selectedQuote.currency, date: selectedQuote.period_end })
                    : t('ownerBilling.quoteBasis', { remaining: selectedQuote.remaining_days, period: selectedQuote.period_days, amount: selectedQuote.renewal_amount, currency: selectedQuote.currency, date: selectedQuote.period_end }) }}
                </span>
              </p>
            </div>
            <textarea
              v-model="note"
              rows="3"
              maxlength="500"
              :aria-label="t('ownerBilling.notePlaceholder')"
              :placeholder="t('ownerBilling.notePlaceholder')"
              class="ui-textarea w-full resize-none text-sm"
            />
            <p class="mt-1 text-end text-xs tabular-nums" :class="note.length >= 480 ? 'text-amber-400' : 'text-slate-600'" aria-live="polite">{{ note.length }}/500</p>
            <div v-if="submitError" role="alert" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5">
              <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
              <p class="flex-1 text-sm text-red-300">{{ submitError }}</p>
            </div>
            <div class="flex flex-wrap gap-3">
              <button
                type="button"
                class="ui-btn-primary inline-flex items-center gap-2 px-6 py-2 text-sm disabled:opacity-60"
                :disabled="submitting"
                :aria-busy="submitting"
                @click="submitRequest"
              >
                <svg v-if="submitting" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                {{ submitting ? t('ownerBilling.sending') : t('ownerBilling.submitRequest') }}
              </button>
              <button type="button" class="ui-btn-outline px-4 py-2 text-sm" @click="selectedCode = ''">
                {{ t('common.cancel') }}
              </button>
            </div>
          </div>
        </div>
      </Transition>
    </section>

    <!-- Upgrade-targets load failed (no cache) — must NOT fall through to the
         "highest tier" success message below, which would mislead the owner. -->
    <section v-else-if="!loading && targetsError" class="ui-panel ui-reveal p-4" style="--ui-delay: 56ms">
      <div role="alert" class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
          <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
        </svg>
        <p id="billing-targets-error" class="flex-1 text-sm text-red-300">{{ t('ownerBilling.loadFailed') }}</p>
        <button
          type="button"
          class="ui-press ui-touch-target shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
          aria-describedby="billing-targets-error"
          @click="fetchAll(true)"
        >{{ t('common.retry') }}</button>
      </div>
    </section>

    <section v-else-if="!loading" class="ui-panel ui-reveal p-4" style="--ui-delay: 56ms">
      <div class="ui-empty-state space-y-3 py-6 text-center">
        <div class="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-amber-500/30 bg-amber-500/10 text-amber-400">
          <span class="text-xl leading-none" aria-hidden="true">★</span>
        </div>
        <p class="text-sm font-semibold text-slate-100">{{ t('ownerBilling.highestTier') }}</p>
      </div>
    </section>

    <!-- ── Downgrade (scheduled at renewal, no refund) ─────────────── -->
    <section v-if="downgradeTargets.length || pendingPlanCode" class="ui-panel ui-reveal space-y-4 p-4" style="--ui-delay: 70ms">
      <div class="space-y-0.5">
        <p class="ui-section-kicker">{{ t('ownerBilling.downgradeSection') }}</p>
        <h2 class="ui-display text-lg font-semibold text-white">{{ t('ownerBilling.downgradeTitle') }}</h2>
        <p class="ui-subtle">{{ t('ownerBilling.downgradeHint') }}</p>
      </div>
      <div
        v-if="pendingPlanCode"
        class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-500/8 px-4 py-3"
        role="status"
      >
        <p class="text-sm text-amber-200">
          {{ t('ownerBilling.pendingDowngradeNote', { plan: pendingPlanName, date: pendingPlanEffectiveDate }) }}
        </p>
        <button
          type="button"
          class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-60"
          :disabled="planActionBusy === 'cancel-downgrade'"
          :aria-busy="planActionBusy === 'cancel-downgrade'"
          @click="cancelDowngrade"
        >{{ t('ownerBilling.cancelDowngrade') }}</button>
      </div>
      <p v-if="planActionError" role="alert" class="rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5 text-sm text-red-300">{{ planActionError }}</p>
      <!-- Targets stay visible with a pending downgrade: the backend
           supports re-scheduling a different target, so hiding the
           list trapped the owner behind cancel-first. -->
      <ul class="space-y-2">
        <li
          v-for="target in downgradeTargets"
          :key="target.code"
          class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/50 p-3"
        >
          <div class="min-w-0">
            <p class="text-sm font-semibold text-slate-100">{{ target.name }}</p>
            <p v-if="targetPriceLabel(target)" class="text-xs tabular-nums text-slate-400">{{ targetPriceLabel(target) }}</p>
            <span v-if="!target.is_active" class="mt-1 inline-block rounded-full bg-slate-700 px-2.5 py-0.5 text-[11px] font-semibold text-slate-200">{{ t('common.soon') }}</span>
            <span v-else-if="target.can_request_reason === 'plan_unpriced'" class="mt-1 inline-block rounded-full bg-slate-700 px-2.5 py-0.5 text-[11px] font-semibold text-slate-200">{{ t('pricing.priceTodo') }}</span>
          </div>
          <button
            type="button"
            class="ui-btn-outline px-4 py-2 text-sm disabled:opacity-60"
            :disabled="!target.can_request || target.code === pendingPlanCode || planActionBusy === 'downgrade-' + target.code"
            :aria-busy="planActionBusy === 'downgrade-' + target.code"
            @click="scheduleDowngrade(target)"
          >{{ t('ownerBilling.downgradeSchedule') }}</button>
        </li>
      </ul>
    </section>

    <!-- ── Request history ────────────────────────────────────────────── -->
    <section class="ui-panel ui-reveal space-y-4 p-4" style="--ui-delay: 84ms">
      <div class="flex items-center justify-between gap-3">
        <div class="space-y-0.5">
          <p class="ui-section-kicker">{{ t('ownerBilling.historySection') }}</p>
          <h2 class="ui-display text-lg font-semibold text-white">{{ t('ownerBilling.historyTitle') }}</h2>
        </div>
        <button
          type="button"
          class="ui-touch-target flex items-center justify-center rounded-lg border border-slate-700 text-slate-400 transition-colors hover:border-slate-500 hover:text-slate-200 disabled:opacity-50"
          :disabled="loading || updating"
          :aria-label="t('common.refresh')"
          :aria-busy="loading || updating"
          @click="fetchAll(true)"
        >
          <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4" :class="(loading || updating) ? 'animate-spin' : ''">
            <path d="M4 10a6 6 0 1 0 1.5-4M4 6v4h4"/>
          </svg>
        </button>
      </div>

      <div v-if="loading" class="space-y-2" aria-busy="true">
        <div v-for="i in 2" :key="i" class="animate-pulse rounded-xl border border-slate-800 bg-slate-900/40 p-4 min-h-[72px]">
          <div class="flex items-center justify-between gap-3">
            <div class="space-y-1.5">
              <div class="h-3.5 w-24 rounded bg-slate-700/60" />
              <div class="h-3 w-16 rounded bg-slate-800/50" />
            </div>
            <div class="h-5 w-16 rounded-full bg-slate-800/60" />
          </div>
        </div>
      </div>

      <div v-else-if="requestsError" role="alert" class="flex items-start gap-3 rounded-xl border border-red-500/30 bg-red-500/8 px-4 py-3">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
          <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
        </svg>
        <p id="billing-requests-error" class="flex-1 text-sm text-red-300">{{ t('ownerBilling.loadFailed') }}</p>
        <button
          type="button"
          class="ui-press ui-touch-target shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
          aria-describedby="billing-requests-error"
          @click="fetchAll(true)"
        >{{ t('common.retry') }}</button>
      </div>

      <div
        v-else-if="!requests.length"
        class="ui-empty-state py-10 text-center"
      >
        <svg aria-hidden="true" viewBox="0 0 40 40" class="mx-auto h-10 w-10 text-slate-600" fill="none" stroke="currentColor" stroke-width="1.25">
          <rect x="8" y="6" width="24" height="28" rx="3"/>
          <path d="M14 14h12M14 19h12M14 24h8" stroke-linecap="round"/>
        </svg>
        <p class="mt-3 text-sm text-slate-400">{{ t('ownerBilling.noRequests') }}</p>
      </div>

      <ul v-else class="space-y-2">
        <li
          v-for="(req, index) in requests"
          :key="req.id"
          class="ui-reveal rounded-xl border border-slate-800 bg-slate-900/50 p-3"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
        >
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0 flex-1 space-y-1.5">
              <div class="flex flex-wrap items-center gap-2">
                <span class="truncate text-sm font-medium text-slate-200">{{ req.current_plan_name }}</span>
                <svg aria-hidden="true" viewBox="0 0 20 12" class="h-3 w-4 shrink-0 text-slate-500 rtl:scale-x-[-1]" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M1 6h18M13 1l5 5-5 5"/>
                </svg>
                <span class="text-sm font-semibold text-[var(--color-secondary)]">{{ req.target_plan_name }}</span>
              </div>
              <p class="text-xs text-slate-500">{{ formatDateTime(req.requested_at) }}</p>
            </div>
            <span
              class="shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold"
              :class="requestStatusClass(req.status)"
            >
              {{ requestStatusLabel(req.status) }}
            </span>
          </div>
          <!-- Customer note -->
          <blockquote v-if="req.customer_note" class="mt-3 rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2 text-xs text-slate-400">
            "{{ req.customer_note }}"
          </blockquote>
          <!-- Admin note -->
          <div v-if="req.admin_note" class="mt-2 flex items-start gap-2 rounded-lg border border-slate-700/60 bg-slate-950/50 px-3 py-2 text-xs">
            <svg aria-hidden="true" viewBox="0 0 16 16" class="mt-0.5 h-3 w-3 shrink-0 text-slate-400" fill="none" stroke="currentColor" stroke-width="1.5">
              <rect x="2" y="2" width="12" height="12" rx="2"/>
              <path d="M5 6h6M5 9h4" stroke-linecap="round"/>
            </svg>
            <span class="text-slate-300">{{ req.admin_note }}</span>
          </div>
          <div v-if="req.status === 'pending'" class="mt-3">
            <button
              type="button"
              class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-60"
              :disabled="planActionBusy === 'cancel-upgrade'"
              @click="cancelPendingUpgrade"
            >{{ t('ownerBilling.cancelRequest') }}</button>
          </div>
          <!-- Invoice download -->
          <div v-if="req.status === 'approved'" class="mt-3">
            <button
              v-if="req.invoice_amount"
              type="button"
              class="ui-touch-target flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs font-medium text-emerald-300 transition-colors hover:bg-emerald-500/20 disabled:opacity-60"
              :disabled="downloadingInvoice === req.id"
              @click="downloadInvoice(req.id)"
            >
              <svg v-if="downloadingInvoice !== req.id" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-3.5 w-3.5">
                <path d="M8 3v7M5 7l3 3 3-3"/>
                <path d="M3 13h10"/>
              </svg>
              <svg v-else aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin">
                <path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/>
              </svg>
              {{ downloadingInvoice === req.id ? t('ownerBilling.invoiceDownloading') : t('ownerBilling.invoiceDownload') }}
            </button>
            <p v-else class="text-[11px] italic text-slate-500">{{ t('ownerBilling.invoiceNotReady') }}</p>
          </div>
        </li>
      </ul>
    </section>

    <!-- ── Data & privacy ──────────────────────────────────────────────── -->
    <section class="ui-panel ui-reveal space-y-4 p-4" style="--ui-delay: 112ms">
      <div class="space-y-0.5">
        <p class="ui-section-kicker">{{ t('ownerBilling.dataExportSection') }}</p>
        <h2 class="ui-display text-lg font-semibold text-white">{{ t('ownerBilling.dataExportTitle') }}</h2>
        <p class="ui-subtle">{{ t('ownerBilling.dataExportHint') }}</p>
      </div>

      <button
        type="button"
        class="ui-btn-outline inline-flex gap-2 px-4 py-2 text-sm disabled:opacity-60"
        :disabled="exporting"
        @click="downloadDataExport"
      >
        <svg v-if="!exporting" aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4">
          <path d="M10 3v10M6 9l4 4 4-4"/>
          <path d="M4 17h12"/>
        </svg>
        <svg v-else aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-4 w-4 animate-spin">
          <path d="M4 10a6 6 0 1 0 1.5-4M4 6v4h4"/>
        </svg>
        {{ exporting ? t('ownerBilling.dataExporting') : t('ownerBilling.dataExportButton') }}
      </button>
    </section>

    <!-- ── Commission statement (full POS only: the API is menu-only
         blocked, and a WhatsApp-only tenant has no platform commission) ── -->
    <section v-if="!isMenuOnly" class="ui-panel ui-reveal space-y-4 p-4" style="--ui-delay: 140ms">
      <div class="space-y-0.5">
        <p class="ui-section-kicker">{{ t('ownerBilling.commissionSection') }}</p>
        <h2 class="ui-display text-lg font-semibold text-white">{{ t('ownerBilling.commissionTitle') }}</h2>
        <p class="ui-subtle">{{ t('ownerBilling.commissionHint') }}</p>
      </div>
      <div class="flex flex-wrap items-end gap-3">
        <div class="space-y-1">
          <label for="commission-year" class="block text-xs font-medium text-slate-400">{{ t('ownerBilling.commissionYear') }}</label>
          <select id="commission-year" v-model="commissionYear" class="ui-input text-sm">
            <option v-for="y in commissionYears" :key="y" :value="y">{{ y }}</option>
          </select>
        </div>
        <div class="space-y-1">
          <label for="commission-month" class="block text-xs font-medium text-slate-400">{{ t('ownerBilling.commissionMonth') }}</label>
          <select id="commission-month" v-model="commissionMonth" class="ui-input text-sm">
            <option v-for="m in 12" :key="m" :value="m" :disabled="isFutureCommissionMonth(m)">{{ commissionMonthName(m) }}</option>
          </select>
        </div>
        <div v-if="branchStore.hasChoice" class="space-y-1">
          <label for="commission-branch" class="block text-xs font-medium text-slate-400">{{ t('ownerBilling.commissionBranch') }}</label>
          <select id="commission-branch" v-model="statementBranchId" class="ui-input text-sm">
            <option value="">{{ t('ownerBilling.commissionBranchAll') }}</option>
            <option v-for="b in branchStore.branches" :key="b.id" :value="String(b.id)">{{ b.name }}</option>
          </select>
        </div>
        <button
          type="button"
          class="ui-btn-outline inline-flex gap-2 px-4 py-2 text-sm disabled:opacity-60"
          :disabled="commissionDownloading"
          @click="downloadCommissionPdf"
        >
          <svg v-if="!commissionDownloading" aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4">
            <path d="M10 3v10M6 9l4 4 4-4"/>
            <path d="M4 17h12"/>
          </svg>
          <svg v-else aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-4 w-4 animate-spin">
            <path d="M4 10a6 6 0 1 0 1.5-4M4 6v4h4"/>
          </svg>
          {{ commissionDownloading ? t('ownerBilling.commissionDownloading') : t('ownerBilling.commissionDownload') }}
        </button>
      </div>
      <p v-if="branchStore.hasChoice" class="ui-subtle text-xs">{{ t('ownerBilling.commissionBranchHint') }}</p>

      <!-- On-screen statement preview (D-03) + issue actions (D-04) ─────── -->
      <div v-if="statementLoading" class="space-y-2" aria-busy="true">
        <div class="h-5 w-40 animate-pulse rounded bg-slate-700/60" />
        <div class="h-24 animate-pulse rounded-xl border border-slate-800 bg-slate-900/40" />
      </div>
      <div v-else-if="statementError" role="alert" class="flex items-start gap-3 rounded-xl border border-red-500/30 bg-red-500/8 px-4 py-3">
        <p class="flex-1 text-sm text-red-300">{{ statementError }}</p>
        <button
          type="button"
          class="ui-press ui-touch-target shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
          @click="fetchStatementPreview"
        >{{ t('common.retry') }}</button>
      </div>
      <div v-else-if="statementPreview" class="space-y-4">
        <!-- Issued / provisional badge -->
        <div class="flex flex-wrap items-center gap-2">
          <span
            v-if="statementPreview.issued"
            class="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-semibold text-emerald-300"
          >
            {{ t('ownerBilling.statementIssuedBadge', { rev: statementPreview.revision }) }}
          </span>
          <span
            v-else
            class="rounded-full border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-semibold text-amber-300"
          >
            {{ t('ownerBilling.statementProvisional') }}
          </span>
          <span v-if="statementPreview.issued_at" class="text-xs text-slate-500">{{ formatDateTime(statementPreview.issued_at) }}</span>
          <span v-if="statementPreview.branch_filter && !statementPreview.branch_filter.applied" class="text-xs text-slate-500">{{ statementPreview.branch_filter.reason }}</span>
        </div>

        <!-- Summary totals -->
        <div v-if="statementPreview.summary" class="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div class="rounded-xl border border-slate-800 bg-slate-900/50 px-3 py-2.5">
            <p class="text-[11px] text-slate-500">{{ t('ownerBilling.statementOrders') }}</p>
            <p class="text-base font-semibold tabular-nums text-slate-100">{{ statementPreview.summary.order_count }}</p>
          </div>
          <div class="rounded-xl border border-slate-800 bg-slate-900/50 px-3 py-2.5">
            <p class="text-[11px] text-slate-500">{{ t('ownerBilling.statementRevenue') }}</p>
            <p class="text-base font-semibold tabular-nums text-slate-100">{{ fmtStatementMoney(statementPreview.summary.total_revenue, statementPreview.summary.currency) }}</p>
          </div>
          <div class="rounded-xl border border-slate-800 bg-slate-900/50 px-3 py-2.5">
            <p class="text-[11px] text-slate-500">{{ t('ownerBilling.statementCommission') }}</p>
            <p class="text-base font-semibold tabular-nums text-slate-100">{{ fmtStatementMoney(statementPreview.summary.total_commission, statementPreview.summary.currency) }}</p>
          </div>
          <div class="rounded-xl border border-slate-800 bg-slate-900/50 px-3 py-2.5">
            <p class="text-[11px] text-slate-500">{{ t('ownerBilling.statementNetPayout') }}</p>
            <p class="text-base font-semibold tabular-nums text-slate-100">{{ fmtStatementMoney(statementPreview.summary.net_payout, statementPreview.summary.currency) }}</p>
          </div>
        </div>

        <!-- Per-currency breakdown (mixed-currency months only) -->
        <div v-if="(statementPreview.per_currency || []).length > 1" class="overflow-x-auto rounded-xl border border-slate-800">
          <table class="w-full text-start text-sm">
            <thead>
              <tr class="border-b border-slate-800 text-xs text-slate-500">
                <th class="px-3 py-2 font-medium">{{ t('ownerBilling.statementCurrency') }}</th>
                <th class="px-3 py-2 text-end font-medium">{{ t('ownerBilling.statementOrders') }}</th>
                <th class="px-3 py-2 text-end font-medium">{{ t('ownerBilling.statementRevenue') }}</th>
                <th class="px-3 py-2 text-end font-medium">{{ t('ownerBilling.statementCommission') }}</th>
                <th class="px-3 py-2 text-end font-medium">{{ t('ownerBilling.statementNetPayout') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="pc in statementPreview.per_currency" :key="pc.currency" class="border-b border-slate-800/60 last:border-0">
                <td class="px-3 py-2 font-medium text-slate-200">{{ pc.currency }}</td>
                <td class="px-3 py-2 text-end tabular-nums text-slate-300">{{ pc.order_count }}</td>
                <td class="px-3 py-2 text-end tabular-nums text-slate-300">{{ fmtStatementMoney(pc.total_revenue, pc.currency) }}</td>
                <td class="px-3 py-2 text-end tabular-nums text-slate-300">{{ fmtStatementMoney(pc.total_commission, pc.currency) }}</td>
                <td class="px-3 py-2 text-end tabular-nums text-slate-300">{{ fmtStatementMoney(pc.net_payout, pc.currency) }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Per-order rows -->
        <div v-if="(statementPreview.orders || []).length" class="overflow-x-auto rounded-xl border border-slate-800">
          <table class="w-full text-start text-sm">
            <thead>
              <tr class="border-b border-slate-800 text-xs text-slate-500">
                <th class="px-3 py-2 font-medium">{{ t('ownerBilling.statementOrderNumber') }}</th>
                <th class="px-3 py-2 font-medium">{{ t('ownerBilling.statementDate') }}</th>
                <th class="px-3 py-2 text-end font-medium">{{ t('ownerBilling.statementRevenue') }}</th>
                <th class="px-3 py-2 text-end font-medium">{{ t('ownerBilling.statementCommission') }}</th>
                <th class="px-3 py-2 text-end font-medium">{{ t('ownerBilling.statementNetPayout') }}</th>
                <th class="px-3 py-2 text-end font-medium">{{ t('ownerBilling.statementPayment') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="o in statementPreview.orders" :key="o.order_number" class="border-b border-slate-800/60 last:border-0">
                <td class="px-3 py-2 font-medium text-slate-200">{{ o.order_number }}</td>
                <td class="px-3 py-2 text-slate-400">{{ (o.created_at || '').slice(0, 10) }}</td>
                <td class="px-3 py-2 text-end tabular-nums text-slate-300">{{ fmtStatementMoney(o.total, o.currency) }}</td>
                <td class="px-3 py-2 text-end tabular-nums text-slate-300">{{ fmtStatementMoney(o.commission_amount, o.currency) }}</td>
                <td class="px-3 py-2 text-end tabular-nums text-slate-300">{{ fmtStatementMoney(o.net_payout, o.currency) }}</td>
                <td class="px-3 py-2 text-end">
                  <span
                    class="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                    :class="o.is_cod ? 'bg-amber-500/15 text-amber-300' : 'bg-emerald-500/15 text-emerald-300'"
                  >{{ o.is_cod ? t('ownerBilling.statementCod') : t('ownerBilling.statementPaid') }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="text-sm text-slate-500">{{ t('ownerBilling.statementNoOrders') }}</p>

        <!-- Issue / re-issue (D-04) -->
        <div class="flex flex-wrap items-center gap-3">
          <button
            v-if="!statementPreview.issued"
            type="button"
            class="ui-btn-primary inline-flex items-center gap-2 px-4 py-2 text-sm disabled:opacity-60"
            :disabled="statementIssuing"
            @click="onIssueClick"
          >
            {{ statementIssuing ? t('ownerBilling.statementIssuing') : t('ownerBilling.statementIssue') }}
          </button>
          <button
            v-else
            type="button"
            class="ui-btn-outline px-4 py-2 text-sm disabled:opacity-60"
            :disabled="statementIssuing"
            @click="showReissueForm = !showReissueForm"
          >
            {{ t('ownerBilling.statementReissue') }}
          </button>
          <span v-if="statementPreview.issued" class="text-xs text-slate-500">{{ t('ownerBilling.statementIssuedHint') }}</span>
        </div>

        <!-- Current-month confirm strip (D-09: the backend refuses a silent
             mid-month freeze; the owner confirms explicitly here). -->
        <div v-if="issueConfirming" class="space-y-3 rounded-xl border border-amber-500/30 bg-amber-500/8 p-4" role="alert">
          <p class="text-sm text-amber-200">{{ t('ownerBilling.statementConfirmCurrent') }}</p>
          <div class="flex flex-wrap gap-2">
            <button
              type="button"
              class="rounded-full border border-amber-500/50 bg-amber-500/15 px-4 py-2 text-sm text-amber-200 transition-colors hover:bg-amber-500/25 disabled:opacity-60"
              :disabled="statementIssuing"
              @click="issueStatement(false, true)"
            >
              {{ t('ownerBilling.statementIssueAnyway') }}
            </button>
            <button type="button" class="ui-btn-outline px-4 py-2 text-sm" :disabled="statementIssuing" @click="issueConfirming = false">
              {{ t('common.cancel') }}
            </button>
          </div>
        </div>

        <!-- Re-issue form (reason required by the API) -->
        <div v-if="showReissueForm" class="space-y-3 rounded-xl border border-slate-700 bg-slate-900/70 p-4">
          <label class="block space-y-1">
            <span class="text-xs font-medium text-slate-400">{{ t('ownerBilling.statementReasonLabel') }}</span>
            <textarea
              v-model="reissueReason"
              rows="2"
              maxlength="500"
              :aria-label="t('ownerBilling.statementReasonLabel')"
              :placeholder="t('ownerBilling.statementReasonPlaceholder')"
              class="ui-textarea w-full resize-none text-sm"
            />
          </label>
          <div class="flex flex-wrap gap-2">
            <button
              type="button"
              class="ui-btn-primary px-4 py-2 text-sm disabled:opacity-60"
              :disabled="statementIssuing"
              @click="issueStatement(true)"
            >
              {{ statementIssuing ? t('ownerBilling.statementIssuing') : t('ownerBilling.statementReissue') }}
            </button>
            <button type="button" class="ui-btn-outline px-4 py-2 text-sm" :disabled="statementIssuing" @click="showReissueForm = false">
              {{ t('common.cancel') }}
            </button>
          </div>
        </div>
      </div>
    </section>

    <!-- ── Close account ────────────────────────────────────────────────── -->
    <section class="ui-panel ui-reveal space-y-4 p-4" style="--ui-delay: 168ms">
      <div class="space-y-0.5">
        <p class="ui-section-kicker">{{ t('ownerBilling.deletionSection') }}</p>
        <h2 class="ui-display text-lg font-semibold text-white">{{ t('ownerBilling.deletionTitle') }}</h2>
        <p class="ui-subtle">{{ t('ownerBilling.deletionHint') }}</p>
      </div>

      <!-- Already requested -->
      <div v-if="deletionAlreadyRequested" class="flex items-start gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200" role="status">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-amber-400" fill="currentColor">
          <path fill-rule="evenodd" d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 5a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 5zm0 9a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/>
        </svg>
        <span>{{ t('ownerBilling.deletionAlreadyRequested') }}</span>
      </div>

      <!-- Request form -->
      <template v-else>
        <Transition name="billing-form">
          <div v-if="showDeletionConfirm" class="space-y-3 rounded-xl border border-red-500/30 bg-red-500/8 p-4">
            <p class="text-sm font-medium text-red-200">{{ t('ownerBilling.deletionConfirmPrompt') }}</p>
            <textarea
              v-model="deletionReason"
              rows="2"
              maxlength="500"
              class="ui-textarea w-full text-sm focus:border-red-400"
              :aria-label="t('ownerBilling.deletionReasonPlaceholder')"
              :placeholder="t('ownerBilling.deletionReasonPlaceholder')"
            ></textarea>
            <p class="mt-1 text-end text-xs tabular-nums" :class="deletionReason.length >= 480 ? 'text-amber-400' : 'text-slate-600'" aria-live="polite">{{ deletionReason.length }}/500</p>
            <div class="flex flex-wrap gap-2">
              <button
                type="button"
                class="ui-touch-target rounded-full border border-red-500/50 bg-red-500/15 px-4 py-2 text-sm text-red-200 transition-colors hover:bg-red-500/25 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-400/60 disabled:opacity-60"
                :disabled="requestingDeletion"
                @click="submitDeletionRequest"
              >
                {{ requestingDeletion ? t('ownerBilling.deletionRequesting') : t('ownerBilling.deletionButton') }}
              </button>
              <button
                type="button"
                class="ui-btn-outline px-4 py-2 text-sm disabled:opacity-60"
                :disabled="requestingDeletion"
                @click="showDeletionConfirm = false"
              >
                {{ t('common.cancel') }}
              </button>
            </div>
          </div>
        </Transition>

        <button
          v-if="!showDeletionConfirm"
          type="button"
          class="ui-touch-target rounded-full border border-red-500/40 px-4 py-2 text-sm text-red-300 transition-colors hover:border-red-400/70 hover:text-red-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-400/50"
          @click="showDeletionConfirm = true"
        >
          {{ t('ownerBilling.deletionButton') }}
        </button>
      </template>
    </section>

  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import api from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useVocabulary } from '../composables/useVocabulary'
import { useTenantStore } from '../stores/tenant'
import { useBranchStore } from '../stores/branch'
import { useToastStore } from '../stores/toast'
import { useConfirmModal } from '../composables/useConfirmModal'
import { bustCache, isFresh, readCache, writeCache } from '../lib/staleCache'
import { formatPlanPrice, resolvePlanPricing } from '../lib/pricing'

const { t, formatDateTime, currentLocale } = useI18n()
const { itemPlural } = useVocabulary()
const tenant = useTenantStore()
const branchStore = useBranchStore()
const toast = useToastStore()
const { confirm } = useConfirmModal()

const BILLING_CACHE_KEY = 'owner.billing'
const BILLING_TTL_MS = 5 * 60 * 1000 // 5 min

const loading = ref(false)
const cashBilling = ref(null)
const updating = ref(false)
const exporting = ref(false)
const downloadingInvoice = ref(null)
const requestingDeletion = ref(false)
const commissionDownloading = ref(false)
// ── Statement preview (D-03) + issue (D-04) ────────────────────────────────
const statementPreview = ref(null)
const statementLoading = ref(false)
const statementError = ref('')
const statementIssuing = ref(false)
const showReissueForm = ref(false)
const reissueReason = ref('')
const issueConfirming = ref(false)
const commissionYear = ref(new Date().getFullYear())
const commissionMonth = ref(new Date().getMonth() + 1)
// Statement branch filter (Run 7 step 6): '' = all locations (account level).
// The branch LIST is shared with the storefront picker via useBranchStore,
// but the selection is local — the store's persisted storefront choice must
// never leak into an owner's statement. Shown only when there is a real choice.
const statementBranchId = ref('')
const showDeletionConfirm = ref(false)
const deletionReason = ref('')
const targets = ref([])
const downgradeTargets = ref([])
const pendingPlanCode = ref(null)
const pendingPlanEffectiveDate = ref(null)
const planActionBusy = ref('')
const planActionError = ref('')
// A rejected request under Promise.allSettled below doesn't throw, so without these a
// failed load would silently render a misleading state (the "highest tier" success for
// a failed upgrade-targets fetch, "no requests" for a failed history fetch). True only
// when the fetch failed AND there is no cached data to fall back on.
const targetsError = ref(false)
const requestsError = ref(false)
// Newwork23 B: the cash pay section had no failure state -- a failed
// /owner/billing/ silently removed amount due + WhatsApp pay CTA,
// exactly for the grace/suspended owner who came to pay.
const cashError = ref(false)
const requests = ref([])
const upgradeMeta = ref({ current_tier_code: '', current_tier_name: '', has_pending_request: false, current_price_monthly: null, current_currency: 'MAD', current_billing_period: 'monthly' })
const selectedCode = ref('')
const note = ref('')
const submitting = ref(false)
const submitError = ref('')

// ── Usage tracking ───────────────────────────────────────────────────────────
const usageDishes = ref(null)   // current dish count
const usageStaff = ref(null)    // current staff count

const isMenuOnly = computed(() => tenant.isMenuOnlyMode === true)
const currentTierCode = computed(
  () => upgradeMeta.value.current_tier_code || tenant.entitlements?.tier_code || 'basic'
)
const currentTierName = computed(
  () => upgradeMeta.value.current_tier_name || tenant.entitlements?.tier_name || 'Basic'
)
const hasPendingRequest = computed(
  () =>
    upgradeMeta.value.has_pending_request ||
    requests.value.some((r) => r.status === 'pending')
)
const selectedPlanName = computed(
  () => targets.value.find((t) => t.code === selectedCode.value)?.name || selectedCode.value
)
const pendingRequest = computed(
  () => requests.value.find((r) => r.status === 'pending') || null
)
const selectedQuote = computed(
  () => targets.value.find((t) => t.code === selectedCode.value)?.proration_quote || null
)
const pendingPlanName = computed(
  () =>
    downgradeTargets.value.find((t) => t.code === pendingPlanCode.value)?.name ||
    pendingPlanCode.value ||
    ''
)

// Stored plan price display (99 menu-only / 249 full POS seeds): the
// API price is the only price. A null price shows no label at all —
// no founding fallback for a cleared price (P0-3).
const priceLabel = (code, priceMonthly, currency, period, priceStatus) => {
  const resolved = resolvePlanPricing(
    priceMonthly !== null && priceMonthly !== undefined && priceMonthly !== ''
      ? { [code]: { price_monthly: priceMonthly, currency, billing_period: period, price_status: priceStatus } }
      : {},
    code
  )
  const price = formatPlanPrice(resolved.price)
  if (!price) return ''
  const base = `${price} ${resolved.currency}/${t('pricing.period.' + resolved.period)}`
  // Only a tbd_placeholder tier reads as TBD; P2 149 is decided-for-start.
  return resolved.priceStatus === 'tbd_placeholder' ? `${base} (${t('pricing.priceTodo')})` : base
}
const currentPlanPrice = computed(() =>
  priceLabel(
    currentTierCode.value,
    upgradeMeta.value.current_price_monthly,
    upgradeMeta.value.current_currency,
    upgradeMeta.value.current_billing_period
  )
)
const targetPriceLabel = (target) =>
  priceLabel(target.code, target.price_monthly, target.currency, target.billing_period, target.price_status)

// ── Feature helpers ─────────────────────────────────────────────────────────

const buildFeatures = (plan) => [
  { label: t('ownerBilling.featureMenu'),         ok: true },
  { label: t('ownerBilling.featureReservations'), ok: true },
  { label: t('ownerBilling.featureBranding'),     ok: true },
  { label: t('ownerBilling.featureOrdering'),     ok: Boolean(plan?.can_checkout) },
  { label: t('ownerBilling.featureWhatsApp'),     ok: Boolean(plan?.can_whatsapp_order) },
  {
    label:
      (plan?.max_languages || 1) > 1
        ? t('ownerBilling.featureLanguages', { count: plan.max_languages })
        : t('ownerBilling.featureOneLanguage'),
    ok: (plan?.max_languages || 1) > 1,
  },
]

const currentPlanFeatures = computed(() =>
  buildFeatures({
    can_checkout:       tenant.entitlements?.can_checkout,
    can_whatsapp_order: tenant.entitlements?.can_whatsapp_order,
    max_languages:      tenant.entitlements?.max_languages,
  })
)
const targetFeatures = (plan) => buildFeatures(plan)

// Usage vs limit rows — only shown when plan imposes a limit (limit > 0)
const usageLimits = computed(() => {
  const rows = []
  const maxDishes = tenant.entitlements?.max_dishes ?? 0
  const maxStaff = tenant.entitlements?.max_staff_accounts ?? 0

  if (maxDishes > 0 && usageDishes.value !== null) {
    rows.push({
      key: 'dishes',
      label: t('ownerBilling.usageDishes', { items: itemPlural.value }),
      current: usageDishes.value,
      limit: maxDishes,
      pct: Math.round((usageDishes.value / maxDishes) * 100),
    })
  }
  if (maxStaff > 0 && usageStaff.value !== null) {
    rows.push({
      key: 'staff',
      label: t('ownerBilling.usageStaff'),
      current: usageStaff.value,
      limit: maxStaff,
      pct: Math.round((usageStaff.value / maxStaff) * 100),
    })
  }
  return rows
})

// ── Status helpers ──────────────────────────────────────────────────────────

const requestStatusClass = (s) => {
  if (s === 'pending')   return 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
  if (s === 'approved')  return 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
  if (s === 'rejected')  return 'bg-red-500/15 text-red-300 border border-red-500/30'
  if (s === 'canceled')  return 'bg-slate-800 text-slate-400 border border-slate-700'
  return 'bg-slate-800 text-slate-400 border border-slate-700'
}
const requestStatusLabel = (s) => {
  if (s === 'pending')   return t('ownerBilling.statusPending')
  if (s === 'approved')  return t('ownerBilling.statusApproved')
  if (s === 'rejected')  return t('ownerBilling.statusRejected')
  if (s === 'canceled')  return t('ownerBilling.statusCanceled')
  return s
}

// ── Data fetching ────────────────────────────────────────────────────────────

const applyBillingData = (d) => {
  if (d.targets !== undefined) {
    targets.value = d.targets
    downgradeTargets.value = Array.isArray(d.downgrade_targets) ? d.downgrade_targets : []
    pendingPlanCode.value = d.pending_plan_code || null
    pendingPlanEffectiveDate.value = d.pending_plan_effective_date || null
    upgradeMeta.value = {
      current_tier_code:   d.current_tier_code   || currentTierCode.value,
      current_tier_name:   d.current_tier_name   || currentTierName.value,
      has_pending_request: d.has_pending_request === true,
      current_price_monthly: d.current_price_monthly ?? null,
      current_currency: d.current_currency || 'MAD',
      current_billing_period: d.current_billing_period || 'monthly',
    }
  }
  if (d.requests !== undefined) {
    requests.value = d.requests
    upgradeMeta.value = {
      ...upgradeMeta.value,
      has_pending_request: d.requests.some((r) => r.status === 'pending'),
    }
  }
  if (d.cashBilling !== undefined) cashBilling.value = d.cashBilling
  if (d.usageDishes !== undefined) usageDishes.value = d.usageDishes
  if (d.usageStaff  !== undefined) usageStaff.value  = d.usageStaff
}

// Money state is never persisted (22 Dec next7 A): the snapshot
// cache is localStorage, scoped only by hostname+locale, with no
// expiry on read -- cashBilling (amounts, invoices, bank RIB,
// WhatsApp), upgrade requests (notes/payment references) and
// proration quotes (arrears totals) sat at rest indefinitely and
// rendered instantly for the NEXT owner signing in on the same
// browser/host. Only page chrome (plan targets without quotes,
// usage counts) is cached; money sections always revalidate and
// live in memory only. Legacy snapshots are stripped on read.
const stripMoneyState = (data) => {
  if (!data || typeof data !== 'object') return data
  const safe = { ...data }
  delete safe.cashBilling
  delete safe.requests
  if (Array.isArray(safe.targets)) {
    safe.targets = safe.targets.map((target) => {
      const rest = { ...(target || {}) }
      delete rest.proration_quote
      return rest
    })
  }
  return safe
}

const fetchAll = async (force = false) => {
  if (force) bustCache(BILLING_CACHE_KEY)
  const cached = stripMoneyState(readCache(BILLING_CACHE_KEY))
  if (cached) {
    applyBillingData(cached)
    if (isFresh(BILLING_CACHE_KEY, BILLING_TTL_MS)) {
      // Fresh chrome cache: still revalidate every money section
      // (cash state, requests, quotes) -- a payment recorded by
      // admin must show on revisit, not after the snapshot TTL,
      // and none of it is written back to localStorage.
      const [targetsRes, requestsRes, cashRes] = await Promise.allSettled([
        api.get('/tier-upgrade-targets/'),
        api.get('/tier-upgrade-requests/'),
        api.get('/owner/billing/'),
      ])
      if (targetsRes.status === 'fulfilled') {
        const d = targetsRes.value.data
        applyBillingData({
          targets: Array.isArray(d?.targets) ? d.targets : [],
          downgrade_targets: Array.isArray(d?.downgrade_targets) ? d.downgrade_targets : [],
          pending_plan_code: d?.pending_plan_code || null,
          pending_plan_effective_date: d?.pending_plan_effective_date || null,
          current_tier_code: d?.current_tier_code || '',
          current_tier_name: d?.current_tier_name || '',
          current_price_monthly: d?.current_price_monthly ?? null,
          current_currency: d?.current_currency || 'MAD',
          current_billing_period: d?.current_billing_period || 'monthly',
          has_pending_request: d?.has_pending_request === true,
        })
      }
      if (requestsRes.status === 'fulfilled') {
        applyBillingData({
          requests: Array.isArray(requestsRes.value.data) ? requestsRes.value.data : [],
        })
      }
      if (cashRes.status === 'fulfilled') {
        cashBilling.value = cashRes.value.data
        cashError.value = false
      } else if (!cashBilling.value) {
        cashError.value = true
      }
      return
    }
    updating.value = true
  } else {
    loading.value = true
  }
  try {
    const [targetsRes, requestsRes, dishesRes, staffRes, cashRes] = await Promise.allSettled([
      api.get('/tier-upgrade-targets/'),
      api.get('/tier-upgrade-requests/'),
      api.get('/dishes/', { params: { page_size: 1 } }),
      // Staff surface is menu-only blocked (403): skip the call entirely
      // for a WhatsApp-only tenant instead of logging a console error.
      isMenuOnly.value ? Promise.resolve({ data: null }) : api.get('/owner/staff/'),
      api.get('/owner/billing/'),
    ])
    const snapshot = {}
    if (targetsRes.status === 'fulfilled') {
      const d = targetsRes.value.data
      snapshot.targets            = Array.isArray(d?.targets) ? d.targets : []
      snapshot.current_tier_code  = d?.current_tier_code  || ''
      snapshot.current_tier_name  = d?.current_tier_name  || ''
      snapshot.current_price_monthly = d?.current_price_monthly ?? null
      snapshot.current_currency = d?.current_currency || 'MAD'
      snapshot.current_billing_period = d?.current_billing_period || 'monthly'
      snapshot.has_pending_request = d?.has_pending_request === true
      snapshot.downgrade_targets = Array.isArray(d?.downgrade_targets) ? d.downgrade_targets : []
      snapshot.pending_plan_code = d?.pending_plan_code || null
      snapshot.pending_plan_effective_date = d?.pending_plan_effective_date || null
    }
    // Requests/cash/quotes: memory only, never in the snapshot.
    const memoryData = {}
    if (requestsRes.status === 'fulfilled') {
      memoryData.requests = Array.isArray(requestsRes.value.data) ? requestsRes.value.data : []
    }
    if (dishesRes.status === 'fulfilled') {
      const d = dishesRes.value.data
      snapshot.usageDishes = d?.count ?? (Array.isArray(d) ? d.length : null)
    }
    if (staffRes.status === 'fulfilled') {
      snapshot.usageStaff = staffRes.value.data?.count ?? null
    }
    if (cashRes.status === 'fulfilled') {
      cashBilling.value = cashRes.value.data
      cashError.value = false
    } else if (!cashBilling.value) {
      cashError.value = true
    }
    // A failed revalidate keeps the in-memory cash state (never a
    // persisted one) and must not resurrect a previous owner's.
    applyBillingData({ ...snapshot, ...memoryData })
    // Surface a distinct error state when a section failed and nothing filled it
    // (no cache, no successful response) — otherwise it degrades to a misleading empty.
    targetsError.value = targetsRes.status === 'rejected' && !targets.value.length
    requestsError.value = requestsRes.status === 'rejected' && !requests.value.length
    if (Object.keys(snapshot).length) writeCache(BILLING_CACHE_KEY, stripMoneyState(snapshot))
  } catch {
    if (!cached) toast.show(t('ownerBilling.loadFailed'), 'error')
  } finally {
    loading.value = false
    updating.value = false
  }
}

// ── Submit upgrade request ───────────────────────────────────────────────────

const submitRequest = async () => {
  if (!selectedCode.value || submitting.value) return
  // B-40: a pending request blocks further requests, so the owner gets one
  // explicit confirm (target plan named) before the POST fires.
  const ok = await confirm({
    title: t('ownerBilling.upgradeConfirmTitle', { plan: selectedPlanName.value }),
    body: selectedQuote.value
      ? `${t('ownerBilling.upgradeConfirmBody')} ${
          Number(selectedQuote.value.amount) > 0
            ? t('ownerBilling.quoteDueToday', {
                amount: selectedQuote.value.amount,
                currency: selectedQuote.value.currency,
              })
            : t('ownerBilling.quoteFreeToday')
        }`
      : t('ownerBilling.upgradeConfirmBody'),
    confirmLabel: t('ownerBilling.submitRequest'),
    danger: false,
  })
  if (!ok) return
  submitError.value = ''
  submitting.value = true
  try {
    const { data } = await api.post('/tier-upgrade-requests/', {
      target_plan_code: selectedCode.value,
      customer_note: note.value.trim(),
    })
    requests.value.unshift(data)
    upgradeMeta.value = { ...upgradeMeta.value, has_pending_request: true }
    bustCache(BILLING_CACHE_KEY) // force fresh load next visit
    selectedCode.value = ''
    note.value = ''
    toast.show(t('ownerBilling.requestSent'), 'success')
  } catch (err) {
    const detail = err?.response?.data?.detail || t('ownerBilling.requestFailed')
    submitError.value = detail
  } finally {
    submitting.value = false
  }
}

// ── Plan-change cancel / downgrade (21 Dec P1 fix A) ──────────────────────
const cancelPendingUpgrade = async () => {
  const req = pendingRequest.value
  if (!req || planActionBusy.value) return
  const ok = await confirm({
    title: t('ownerBilling.cancelRequestConfirmTitle'),
    body: t('ownerBilling.cancelRequestConfirmBody', { plan: req.target_plan_name || '' }),
    confirmLabel: t('ownerBilling.cancelRequest'),
    danger: true,
  })
  if (!ok) return
  planActionError.value = ''
  planActionBusy.value = 'cancel-upgrade'
  try {
    const { data } = await api.post(`/tier-upgrade-requests/${req.id}/cancel/`)
    requests.value = requests.value.map((r) => (r.id === req.id ? data : r))
    upgradeMeta.value = { ...upgradeMeta.value, has_pending_request: false }
    bustCache(BILLING_CACHE_KEY)
    toast.show(t('ownerBilling.requestCanceled'), 'success')
    await fetchAll(true)
  } catch (err) {
    planActionError.value = err?.response?.data?.detail || t('ownerBilling.planActionFailed')
    toast.show(planActionError.value, 'error')
  } finally {
    planActionBusy.value = ''
  }
}

const scheduleDowngrade = async (target) => {
  if (!target?.code || planActionBusy.value) return
  const ok = await confirm({
    title: t('ownerBilling.downgradeConfirmTitle', { plan: target.name }),
    body: t('ownerBilling.downgradeConfirmBody', { plan: target.name }),
    confirmLabel: t('ownerBilling.downgradeSchedule'),
    danger: true,
  })
  if (!ok) return
  planActionError.value = ''
  planActionBusy.value = 'downgrade-' + target.code
  try {
    const { data } = await api.post('/tier-downgrade/', { target_plan_code: target.code })
    // Applied immediately (no paid period remained) returns
    // pending_plan_code=null: do not invent a pending downgrade.
    pendingPlanCode.value = data?.pending_plan_code ?? null
    pendingPlanEffectiveDate.value = data?.applied
      ? null
      : data?.effective_date || null
    bustCache(BILLING_CACHE_KEY)
    toast.show(
      data?.applied && data?.detail
        ? data.detail
        : t('ownerBilling.downgradeScheduled'),
      'success'
    )
    await fetchAll(true)
  } catch (err) {
    planActionError.value = err?.response?.data?.detail || t('ownerBilling.planActionFailed')
  } finally {
    planActionBusy.value = ''
  }
}

const cancelDowngrade = async () => {
  if (!pendingPlanCode.value || planActionBusy.value) return
  const ok = await confirm({
    title: t('ownerBilling.cancelDowngradeConfirmTitle'),
    body: t('ownerBilling.cancelDowngradeConfirmBody', { plan: pendingPlanName.value }),
    confirmLabel: t('ownerBilling.cancelDowngrade'),
    danger: false,
  })
  if (!ok) return
  planActionError.value = ''
  planActionBusy.value = 'cancel-downgrade'
  try {
    await api.delete('/tier-downgrade/')
    pendingPlanCode.value = null
    pendingPlanEffectiveDate.value = null
    bustCache(BILLING_CACHE_KEY)
    toast.show(t('ownerBilling.downgradeCanceled'), 'success')
    await fetchAll(true)
  } catch (err) {
    planActionError.value = err?.response?.data?.detail || t('ownerBilling.planActionFailed')
  } finally {
    planActionBusy.value = ''
  }
}

// ── Deletion request ──────────────────────────────────────────────────────
const deletionAlreadyRequested = computed(() => Boolean(tenant.meta?.deletion_requested_at))

const submitDeletionRequest = async () => {
  if (requestingDeletion.value) return
  requestingDeletion.value = true
  try {
    await api.post('/owner/deletion-request/', { reason: deletionReason.value.trim() })
    showDeletionConfirm.value = false
    deletionReason.value = ''
    await tenant.fetchMeta()
    toast.show(t('ownerBilling.deletionRequestSent'), 'success')
  } catch {
    toast.show(t('ownerBilling.deletionRequestFailed'), 'error')
  } finally {
    requestingDeletion.value = false
  }
}

// ── Invoice download ─────────────────────────────────────────────────────────

const downloadInvoice = async (requestId) => {
  if (downloadingInvoice.value === requestId) return
  downloadingInvoice.value = requestId
  try {
    const res = await api.get('/owner/invoice/', {
      params: { request_id: requestId },
      responseType: 'blob',
    })
    const url = URL.createObjectURL(new Blob([res.data], { type: 'application/pdf' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `invoice-INV-${String(requestId).padStart(5, '0')}.pdf`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
    toast.show(t('ownerBilling.invoiceDownloaded'), 'success')
  } catch {
    toast.show(t('ownerBilling.invoiceDownloadFailed'), 'error')
  } finally {
    downloadingInvoice.value = null
  }
}

// ── Data export ─────────────────────────────────────────────────────────────

const downloadDataExport = async () => {
  if (exporting.value) return
  exporting.value = true
  try {
    const res = await api.get('/owner/data-export/', { responseType: 'blob' })
    const url = URL.createObjectURL(new Blob([res.data], { type: 'application/json' }))
    const a = document.createElement('a')
    const date = new Date().toISOString().slice(0, 10).replace(/-/g, '')
    a.href = url
    a.download = `restaurant-export-${date}.json`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
    toast.show(t('ownerBilling.dataExportSuccess'), 'success')
  } catch {
    toast.show(t('ownerBilling.dataExportFailed'), 'error')
  } finally {
    exporting.value = false
  }
}

// ── Commission statement ──────────────────────────────────────────────────────

const currentYear = new Date().getFullYear()
// B-40: 3 years back hid older statements. No first-statement year is exposed
// by the API, so a fixed 10-year window is the minimal slice.
const commissionYears = computed(() => {
  const years = []
  for (let y = currentYear; y >= currentYear - 10; y--) years.push(y)
  return years
})

const commissionMonthName = (m) => {
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { month: 'long' }).format(new Date(2000, m - 1, 1))
  } catch {
    return String(m)
  }
}

const currentMonth = new Date().getMonth() + 1
const isFutureCommissionMonth = (m) => commissionYear.value === currentYear && m > currentMonth

watch(commissionYear, () => {
  if (isFutureCommissionMonth(commissionMonth.value)) commissionMonth.value = currentMonth
})

// D-03: the preview follows the same selects (year / month / branch) as the
// PDF download, so what the owner sees on screen is the month they'd freeze.
watch([commissionYear, commissionMonth, statementBranchId], () => {
  fetchStatementPreview()
})

const downloadCommissionPdf = async () => {
  if (commissionDownloading.value) return
  if (isFutureCommissionMonth(commissionMonth.value)) {
    toast.show(t('ownerBilling.commissionFuturePeriod'), 'error')
    return
  }
  commissionDownloading.value = true
  try {
    const params = { year: commissionYear.value, month: commissionMonth.value, format: 'pdf' }
    // Preview-only filter (FO1): a chosen branch narrows the live preview;
    // issued months serve the frozen account-level snapshot and ignore it.
    if (statementBranchId.value) params.branch = statementBranchId.value
    const res = await api.get('/owner/commission-statement/', {
      params,
      responseType: 'blob',
    })
    const url = URL.createObjectURL(new Blob([res.data], { type: 'application/pdf' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `commission-${commissionYear.value}-${String(commissionMonth.value).padStart(2, '0')}.pdf`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
    toast.show(t('ownerBilling.commissionDownloaded'), 'success')
  } catch {
    toast.show(t('ownerBilling.commissionDownloadFailed'), 'error')
  } finally {
    commissionDownloading.value = false
  }
}

// ── Statement preview (D-03) ───────────────────────────────────────────────

const fmtStatementMoney = (value, currency) => {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return currency ? `${currency} ${n.toFixed(2)}` : n.toFixed(2)
}

const isCurrentCommissionMonth = () =>
  commissionYear.value === currentYear && commissionMonth.value === currentMonth

const fetchStatementPreview = async () => {
  if (isMenuOnly.value) return
  if (statementLoading.value) return
  statementLoading.value = true
  statementError.value = ''
  try {
    const params = { year: commissionYear.value, month: commissionMonth.value }
    // Preview-only filter (FO1): a chosen branch narrows the live preview;
    // issued months serve the frozen account-level snapshot and ignore it.
    if (statementBranchId.value) params.branch = statementBranchId.value
    const { data } = await api.get('/owner/commission-statement/', { params })
    statementPreview.value = data || null
    // A newly selected month starts un-issued: hide the stale re-issue form.
    showReissueForm.value = false
    reissueReason.value = ''
    issueConfirming.value = false
  } catch {
    statementPreview.value = null
    statementError.value = t('ownerBilling.statementLoadFailed')
  } finally {
    statementLoading.value = false
  }
}

// ── Statement issue / re-issue (D-04) ──────────────────────────────────────

const onIssueClick = () => {
  if (statementIssuing.value) return
  // The backend refuses a silent mid-month freeze (D-09): the owner
  // confirms explicitly in the inline strip below instead.
  if (isCurrentCommissionMonth()) {
    issueConfirming.value = true
    return
  }
  issueStatement(false)
}

const issueStatement = async (isReissue, confirmCurrent = false) => {
  if (statementIssuing.value) return
  if (isReissue && !reissueReason.value.trim()) {
    toast.show(t('ownerBilling.statementReasonRequired'), 'error')
    return
  }
  statementIssuing.value = true
  try {
    const payload = { year: commissionYear.value, month: commissionMonth.value }
    if (isReissue) {
      payload.reissue = true
      payload.reason = reissueReason.value.trim()
    }
    if (isCurrentCommissionMonth() || confirmCurrent) payload.confirm_current = true
    const { data } = await api.post('/owner/commission-statement/issue/', payload)
    // POST returns the frozen payload in the same envelope as GET.
    statementPreview.value = data || null
    showReissueForm.value = false
    reissueReason.value = ''
    issueConfirming.value = false
    toast.show(t('ownerBilling.statementIssued'), 'success')
  } catch (err) {
    const status = err?.response?.status
    const code = err?.response?.data?.code
    const detail = err?.response?.data?.detail
    if (status === 409) {
      toast.show(detail || t('ownerBilling.statementAlreadyIssued'), 'error')
    } else if (code === 'confirm_current_required') {
      issueConfirming.value = true
      toast.show(t('ownerBilling.statementConfirmCurrent'), 'error')
    } else {
      toast.show(detail || t('ownerBilling.statementIssueFailed'), 'error')
    }
  } finally {
    statementIssuing.value = false
  }
}

onMounted(() => {
  fetchAll()
  // Branch list for the statement filter (cached by the store; a failed
  // fetch just leaves the filter hidden — the download stays account-level).
  if (!isMenuOnly.value) branchStore.load()
  fetchStatementPreview()
})
</script>

<style scoped>
.billing-form-enter-active,
.billing-form-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease, max-height 0.3s ease;
  max-height: 400px;
  overflow: hidden;
}
.billing-form-enter-from,
.billing-form-leave-to {
  opacity: 0;
  transform: translateY(-6px);
  max-height: 0;
}

@media (prefers-reduced-motion: reduce) {
  .billing-form-enter-active,
  .billing-form-leave-active {
    transition: opacity 0.1s ease, max-height 0.1s ease;
  }
  .billing-form-enter-from,
  .billing-form-leave-to {
    transform: none;
  }
}
</style>
