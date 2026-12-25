<!-- eslint-disable vue/html-indent -->
<template>
  <div class="mx-auto max-w-7xl px-4 py-6 pb-28 md:pb-6 space-y-6 ui-safe-bottom">
    <div class="ui-workspace-stage space-y-4 p-4 md:p-5">
      <div class="ui-workspace-grid items-start">
        <div class="space-y-2">
          <p class="ui-kicker">{{ t("adminConsole.superAdmin") }}</p>
          <h1 class="ui-display text-3xl font-semibold text-white">{{ activeAdminViewTitle }}</h1>
          <p class="mt-1 text-xs text-slate-400">{{ t("adminConsole.reviewIncomingLeads") }}</p>
          <div class="flex flex-wrap gap-2">
            <span class="ui-chip">{{ activeAdminViewLabel }}</span>
            <span class="ui-chip">{{ currentDomainSuffixLabel }}</span>
          </div>
        </div>
        <div class="grid gap-3 self-start">
          <article class="ui-action-tile space-y-3">
            <div class="space-y-1">
              <p class="ui-kicker">{{ t("adminConsole.tenantLifecycleControls") }}</p>
              <p class="text-sm text-slate-400">{{ t("adminConsole.suffixOptional") }}</p>
            </div>
            <input
              v-model="domainSuffix"
              type="text"
              class="ui-input w-full px-3 py-2 text-sm"
              :aria-label="t('adminConsole.suffixOptional')"
              :placeholder="`${t('adminConsole.suffixOptional')} (${inferredDomainSuffix})`"
            />
            <div class="grid grid-cols-2 gap-2">
              <button class="ui-btn-outline w-full px-4 py-2 text-sm disabled:opacity-50" :disabled="activeAdminViewLoading" @click="refreshCurrentView">{{ t("common.refresh") }}</button>
              <a
                :href="djangoAdminUrl"
                target="_blank"
                rel="noopener noreferrer"
                class="ui-btn-outline w-full px-4 py-2 text-sm"
              >
                {{ t("adminConsole.djangoAdmin") }}
              </a>
            </div>
            <div class="grid grid-cols-2 gap-2">
              <router-link
                :to="{ name: 'admin-delivery-zones' }"
                class="ui-btn-outline w-full px-4 py-2 text-sm text-center inline-flex items-center justify-center gap-1.5"
              >
                <AppIcon name="location" class="h-4 w-4" aria-hidden="true" />
                {{ t("adminConsole.deliveryZones") }}
              </router-link>
              <router-link
                :to="{ name: 'admin-drivers' }"
                class="ui-btn-outline w-full px-4 py-2 text-sm text-center inline-flex items-center justify-center gap-1.5"
              >
                <AppIcon name="user" class="h-4 w-4" aria-hidden="true" />
                {{ t("adminConsole.drivers") }}
              </router-link>
              <router-link
                :to="{ name: 'admin-analytics' }"
                class="ui-btn-outline w-full px-4 py-2 text-sm text-center inline-flex items-center justify-center gap-1.5"
              >
                <AppIcon name="chart" class="h-4 w-4" aria-hidden="true" />
                {{ t("adminConsole.analytics") }}
              </router-link>
              <router-link
                :to="{ name: 'admin-wallets' }"
                class="ui-btn-outline w-full px-4 py-2 text-sm text-center inline-flex items-center justify-center gap-1.5"
              >
                <AppIcon name="wallet" class="h-4 w-4" aria-hidden="true" />
                {{ t("adminConsole.wallets") }}
              </router-link>
              <router-link
                :to="{ name: 'admin-customers' }"
                class="ui-btn-outline w-full px-4 py-2 text-sm text-center inline-flex items-center justify-center gap-1.5"
              >
                <AppIcon name="users" class="h-4 w-4" aria-hidden="true" />
                {{ t("adminConsole.customers") }}
              </router-link>
              <router-link
                :to="{ name: 'admin-delivery-jobs' }"
                class="ui-btn-outline w-full px-4 py-2 text-sm text-center inline-flex items-center justify-center gap-1.5"
              >
                <AppIcon name="receipt" class="h-4 w-4" aria-hidden="true" />
                {{ t("adminConsole.deliveryJobs") }}
              </router-link>
              <router-link
                :to="{ name: 'admin-rides' }"
                class="ui-btn-outline w-full px-4 py-2 text-sm text-center inline-flex items-center justify-center gap-1.5"
              >
                <AppIcon name="truck" class="h-4 w-4" aria-hidden="true" />
                {{ t("adminConsole.rides") }}
              </router-link>
              <router-link
                :to="{ name: 'admin-flash-sales' }"
                class="ui-btn-outline w-full px-4 py-2 text-sm text-center inline-flex items-center justify-center gap-1.5"
              >
                <AppIcon name="sparkles" class="h-4 w-4" aria-hidden="true" />
                {{ t("adminConsole.flashSales") }}
              </router-link>
            </div>
          </article>
          <article class="ui-orbit-card space-y-2">
            <p class="ui-kicker">{{ activeAdminViewLabel }}</p>
            <p class="text-lg font-semibold text-white">{{ currentDomainSuffixLabel }}</p>
            <p class="text-sm text-slate-400">{{ activeAdminViewLoading ? t("common.loading") : t("common.available") }}</p>
          </article>
        </div>
      </div>

      <div class="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <article v-for="(metric, index) in activeAdminMetrics" :key="metric.label" class="ui-stat-tile ui-reveal" :style="{ '--ui-delay': `${index * 28}ms` }">
          <p class="ui-stat-label">{{ metric.label }}</p>
          <p class="ui-stat-value tabular-nums" :class="metric.valueClass">{{ metric.value }}</p>
          <p class="ui-stat-note">{{ metric.note }}</p>
        </article>
      </div>

      <div class="ui-scroll-row md:hidden">
        <button
          class="ui-pill-nav text-xs"
          :class="activeAdminView === 'operations' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="activeAdminView === 'operations'"
          @click="selectAdminView('operations')"
        >
          {{ t("adminConsole.provisioningOperations") }}
        </button>
        <button
          class="ui-pill-nav text-xs"
          :class="activeAdminView === 'tenants' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="activeAdminView === 'tenants'"
          @click="selectAdminView('tenants')"
        >
          {{ t("adminConsole.tenantLifecycleControls") }}
        </button>
        <button
          class="ui-pill-nav text-xs"
          :class="activeAdminView === 'monitoring' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="activeAdminView === 'monitoring'"
          @click="selectAdminView('monitoring')"
        >
          {{ t("adminConsole.reservationFollowUpSla") }}
        </button>
        <button
          class="ui-pill-nav text-xs"
          :class="activeAdminView === 'plans' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="activeAdminView === 'plans'"
          @click="selectAdminView('plans')"
        >
          {{ t("adminConsole.planFeatureFlags") }}
        </button>
      </div>
    </div>

    <nav class="ui-segmented hidden md:flex" :aria-label="t('adminConsole.navMobile')">
      <button
        class="ui-segmented-button"
        :data-active="activeAdminView === 'operations'"
        :aria-pressed="activeAdminView === 'operations'"
        @click="selectAdminView('operations')"
      >
        {{ t("adminConsole.provisioningOperations") }}
      </button>
      <button
        class="ui-segmented-button"
        :data-active="activeAdminView === 'tenants'"
        :aria-pressed="activeAdminView === 'tenants'"
        @click="selectAdminView('tenants')"
      >
        {{ t("adminConsole.tenantLifecycleControls") }}
      </button>
      <button
        class="ui-segmented-button"
        :data-active="activeAdminView === 'monitoring'"
        :aria-pressed="activeAdminView === 'monitoring'"
        @click="selectAdminView('monitoring')"
      >
        {{ t("adminConsole.reservationFollowUpSla") }}
      </button>
      <button
        class="ui-segmented-button"
        :data-active="activeAdminView === 'plans'"
        :aria-pressed="activeAdminView === 'plans'"
        @click="selectAdminView('plans')"
      >
        {{ t("adminConsole.planFeatureFlags") }}
      </button>
    </nav>

    <div v-if="error" role="alert" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5">
      <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
      <p class="flex-1 text-sm text-red-300">{{ error }}</p>
    </div>

    <section v-if="activeAdminView === 'operations'" class="ui-workspace-stage p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p class="ui-kicker">{{ t("adminConsole.incomingLeads") }}</p>
          <h2 class="text-xl font-semibold text-white">{{ t("adminConsole.awaitingProvisioning") }}</h2>
        </div>
        <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="leadsLoading" @click="fetchLeads">{{ t("adminConsole.refreshLeads") }}</button>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <label class="flex min-w-0 flex-1 items-center gap-2">
          <span class="sr-only">{{ t("adminConsole.leadSearchPlaceholder") }}</span>
          <input v-model="leadSearch" type="search" class="ui-input min-w-0 flex-1 px-3 py-1.5 text-xs" :placeholder="t('adminConsole.leadSearchPlaceholder')" :aria-label="t('adminConsole.leadSearchPlaceholder')" />
        </label>
        <label class="text-xs text-slate-400">
          {{ t("adminConsole.leadStatusFilterLabel") }}
          <select v-model="leadStatusFilter" class="ui-input ms-2 px-2 py-1.5 text-xs" @change="onLeadStatusFilterChange">
            <option value="actionable">{{ t("adminConsole.leadFilterActionable") }}</option>
            <option value="all">{{ t("adminConsole.leadFilterAll") }}</option>
            <option v-for="st in LEAD_STATUS_OPTIONS" :key="`lead-filter-${st}`" :value="st">{{ leadStatusLabel(st) }}</option>
          </select>
        </label>
        <p class="text-xs text-slate-500">{{ t("adminConsole.leadsShowing", { from: leadsShowingFrom, to: leadsShowingTo, total: filteredLeads.length }) }}</p>
      </div>
      <div v-if="leadTotalPages > 1" class="flex flex-wrap items-center gap-2">
        <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="leadPage <= 1" @click="leadPage -= 1">{{ t("common.previous") }}</button>
        <p class="text-xs text-slate-500">{{ t("adminConsole.pageSummary", { page: leadPage, pages: leadTotalPages, total: filteredLeads.length }) }}</p>
        <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="leadPage >= leadTotalPages" @click="leadPage += 1">{{ t("common.next") }}</button>
      </div>
      <div v-if="leadsLoading" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <article v-for="n in 3" :key="`lead-skeleton-${n}`" class="ui-admin-card space-y-3">
          <div class="flex items-center justify-between gap-3">
            <div class="ui-skeleton h-4 w-32 rounded-full"></div>
            <div class="ui-skeleton h-4 w-16 rounded-full"></div>
          </div>
          <div class="space-y-2">
            <div class="ui-skeleton h-3 w-full rounded-full"></div>
            <div class="ui-skeleton h-3 w-3/4 rounded-full"></div>
          </div>
          <div class="ui-admin-subcard space-y-2">
            <div class="ui-skeleton h-3 w-24 rounded-full"></div>
            <div class="ui-skeleton h-3 w-full rounded-full"></div>
            <div class="ui-skeleton h-3 w-2/3 rounded-full"></div>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div class="ui-skeleton h-10 rounded-full"></div>
            <div class="ui-skeleton h-10 rounded-full"></div>
          </div>
        </article>
      </div>
      <article v-else-if="!filteredLeads.length" class="ui-empty-state">
        <p class="ui-kicker">{{ t("adminConsole.incomingLeads") }}</p>
        <h3 class="text-xl font-semibold text-white">{{ leads.length ? t("adminConsole.noLeadsMatchFilter") : t("adminConsole.noLeadsPending") }}</h3>
        <p class="max-w-2xl text-sm text-slate-400">{{ t("adminConsole.reviewIncomingLeads") }}</p>
      </article>
      <div v-else class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <article
          v-for="(lead, index) in pagedLeads"
          :key="lead.id"
          class="ui-admin-card ui-surface-lift ui-reveal space-y-2"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
        >
          <div class="flex items-center justify-between gap-2">
            <p class="min-w-0 truncate font-semibold text-slate-100">{{ lead.name || t("adminConsole.leadLabel", { id: lead.id }) }}</p>
            <div class="flex shrink-0 items-center gap-1.5">
              <span class="ui-status-pill text-[10px]">{{ leadStatusLabel(lead.status) }}</span>
              <span class="ui-chip text-[10px]">{{ lead.plan_code?.toUpperCase() }}</span>
            </div>
          </div>
          <p class="text-xs text-slate-400">{{ lead.email }} / {{ lead.phone }}</p>
          <p class="text-[11px] text-slate-500">
            {{ t("adminConsole.source") }}: {{ lead.source || "-" }}
            <span v-if="lead.tenant_slug"> | {{ t("adminConsole.tenant") }}: {{ lead.tenant_slug }}</span>
          </p>
          <p class="text-xs text-slate-500 line-clamp-2" :title="lead.notes || undefined">{{ lead.notes }}</p>
          <p v-if="lead.onboarded_at" class="text-xs text-emerald-300">
            {{ t("adminConsole.onboarded") }}: {{ formatDate(lead.onboarded_at) }}
          </p>
          <div class="ui-admin-subcard text-xs space-y-1">
            <p class="text-slate-400">{{ t("adminConsole.tenantUrlPreview") }}</p>
            <p v-if="previewLoading[lead.id]" class="text-slate-500">{{ t("adminConsole.checkingAvailability") }}</p>
            <template v-else-if="previewFor(lead.id)">
              <p class="text-slate-200">{{ previewFor(lead.id).input_domain }}</p>
              <p v-if="previewFor(lead.id).collision" class="text-amber-300">
                {{ t("adminConsole.collisionDetectedWillUse", { domain: previewFor(lead.id).resolved_domain }) }}
              </p>
              <p v-else class="text-emerald-300">{{ t("common.available") }}</p>
            </template>
            <p v-else class="text-slate-500">{{ t("adminConsole.notCheckedYet") }}</p>
          </div>
          <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <button
              class="ui-btn-primary ui-press w-full px-3 py-2 text-sm sm:col-span-2 disabled:opacity-60"
              :disabled="provLoading[lead.id] || lead.status === 'live'"
              :title="lead.status === 'live' ? t('adminConsole.leadAlreadyLive') : undefined"
              @click="provision(lead)"
            >
              {{ provLoading[lead.id] ? t("adminConsole.provisioning") : t("adminConsole.provision") }}
            </button>
            <button
              class="ui-btn-outline ui-press w-full px-3 py-1.5 text-xs disabled:opacity-50"
              :disabled="previewLoading[lead.id]"
              @click="checkPreview(lead, true)"
            >
              {{ t("adminConsole.check") }}
            </button>
            <button
              class="ui-btn-outline ui-press w-full px-3 py-1.5 text-xs disabled:opacity-50"
              :disabled="resendLoading[lead.id] || lead.status !== 'live'"
              @click="resendActivation(lead)"
            >
              {{ resendLoading[lead.id] ? t("adminConsole.sending") : t("adminConsole.resendActivation") }}
            </button>
            <button
              class="ui-btn-outline ui-press w-full px-3 py-1.5 text-xs disabled:opacity-50"
              :disabled="packageLoading[lead.id] || lead.status !== 'live'"
              @click="loadOnboardingPackage(lead, false)"
            >
              {{ packageLoading[lead.id] ? t("common.loading") : t("adminConsole.loadPackage") }}
            </button>
            <button
              class="ui-btn-outline ui-press w-full px-3 py-1.5 text-xs text-rose-300 hover:border-rose-500/50 hover:text-rose-200 disabled:opacity-50 sm:col-span-2"
              :disabled="removeLoading[lead.id]"
              @click="removeLead(lead)"
            >
              {{ removeLoading[lead.id] ? t("adminConsole.archiving") : t("adminConsole.archive") }}
            </button>
          </div>
        </article>
      </div>
    </section>

    <section v-if="activeAdminView === 'tenants'" class="ui-workspace-stage p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p class="ui-kicker">{{ t("adminConsole.tenantLifecycleControls") }}</p>
          <h2 class="text-xl font-semibold text-white">{{ t("adminConsole.suspendReactivateCancel") }}</h2>
        </div>
        <div class="ui-scroll-row">
          <label class="text-xs text-slate-400">
            {{ t("adminConsole.pageSize") }}
            <select v-model.number="tenantPageSize" class="ui-input ms-2 px-2 py-1 text-xs">
              <option :value="10">10</option>
              <option :value="25">25</option>
              <option :value="50">50</option>
            </select>
          </label>
          <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="!tenantHasPrev" @click="changeTenantPage(tenantPage - 1)">
            {{ t("common.previous") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="!tenantHasNext" @click="changeTenantPage(tenantPage + 1)">
            {{ t("common.next") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="tenantsLoading" @click="fetchTenants(tenantPage)">{{ t("adminConsole.refreshTenants") }}</button>
        </div>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <label class="flex min-w-0 flex-1 items-center gap-2">
          <span class="sr-only">{{ t("adminConsole.tenantSearchPlaceholder") }}</span>
          <input v-model="tenantSearch" type="search" class="ui-input min-w-0 flex-1 px-3 py-1.5 text-xs" :placeholder="t('adminConsole.tenantSearchPlaceholder')" :aria-label="t('adminConsole.tenantSearchPlaceholder')" @keyup.enter="applyTenantFilters" />
        </label>
        <label class="text-xs text-slate-400">
          {{ t("adminConsole.tenantStatusFilterLabel") }}
          <select v-model="tenantStatusFilter" class="ui-input ms-2 px-2 py-1.5 text-xs" @change="applyTenantFilters">
            <option value="all">{{ t("adminConsole.tenantFilterAll") }}</option>
            <option value="active">{{ t("adminConsole.statusActive") }}</option>
            <option value="suspended">{{ t("adminConsole.statusSuspended") }}</option>
            <option value="canceled">{{ t("adminConsole.statusCanceled") }}</option>
          </select>
        </label>
        <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="applyTenantFilters">{{ t("adminConsole.tenantSearchApply") }}</button>
        <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="clearTenantFilters">{{ t("adminConsole.tenantSearchClear") }}</button>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <p class="text-xs text-slate-500">{{ t("adminConsole.pageSummary", { page: tenantPage, pages: tenantTotalPages, total: tenantTotal }) }}</p>
        <span
          v-if="tenantsLoading && tenants.length"
          class="text-[11px] text-slate-500 tabular-nums"
          role="status"
          aria-live="polite"
        >{{ t("common.updating") }}</span>
      </div>
      <div v-if="tenantsLoading && !tenants.length" class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        <article v-for="n in tenantPageSize" :key="`tenant-skeleton-${n}`" class="ui-admin-card space-y-3">
          <div class="flex items-center justify-between gap-3">
            <div class="ui-skeleton h-4 w-36 rounded-full"></div>
            <div class="ui-skeleton h-4 w-20 rounded-full"></div>
          </div>
          <div class="space-y-2">
            <div class="ui-skeleton h-3 w-5/6 rounded-full"></div>
            <div class="ui-skeleton h-3 w-3/4 rounded-full"></div>
            <div class="ui-skeleton h-3 w-2/3 rounded-full"></div>
          </div>
          <div class="grid grid-cols-3 gap-2">
            <div class="ui-skeleton h-9 rounded-full"></div>
            <div class="ui-skeleton h-9 rounded-full"></div>
            <div class="ui-skeleton h-9 rounded-full"></div>
          </div>
        </article>
      </div>
      <article v-else-if="!tenants.length" class="ui-empty-state">
        <p class="ui-kicker">{{ t("adminConsole.tenantLifecycleControls") }}</p>
        <h3 class="text-xl font-semibold text-white">{{ t("adminConsole.noTenantRecordsFound") }}</h3>
        <p class="max-w-2xl text-sm text-slate-400">{{ t("adminConsole.suspendReactivateCancel") }}</p>
      </article>
      <div
        v-else
        class="grid gap-3 transition-opacity duration-150 md:grid-cols-2 xl:grid-cols-3"
        :class="tenantsLoading ? 'opacity-60' : ''"
      >
        <article
          v-for="(tenant, index) in tenants"
          :key="`tenant-${tenant.id}`"
          class="ui-admin-card ui-surface-lift ui-reveal space-y-2"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
        >
          <div class="flex items-center justify-between gap-2">
            <p class="min-w-0 truncate font-semibold text-slate-100">{{ tenant.name }}</p>
            <span class="ui-status-pill shrink-0 text-[10px] font-semibold" :class="tenantLifecycleStatusClass(tenant.lifecycle_status)">
              {{ tenantLifecycleStatusLabel(tenant.lifecycle_status) }}
            </span>
          </div>
          <p class="text-xs text-slate-400">{{ t("adminConsole.slug") }}: {{ tenant.slug }} | {{ t("common.plan") }}: {{ tenant.plan_name }}</p>
          <p class="text-xs text-slate-500">{{ t("adminConsole.domain") }}: {{ tenant.primary_domain || "-" }}</p>
          <p class="text-xs text-slate-500">{{ t("adminConsole.owner") }}: {{ tenant.owner_username || "-" }}</p>
          <p class="text-xs text-slate-500">{{ t("adminConsole.renewalDate") }}: {{ tenant.subscription_end_date ? formatDate(tenant.subscription_end_date) : t("adminConsole.noRenewalDate") }}</p>
          <div
            v-if="tenant.payment_overdue_since"
            class="flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md px-2 py-1.5"
            :class="tenantGraceDaysRemaining(tenant) > 0 ? 'bg-amber-500/10' : 'bg-rose-500/10'"
          >
            <span
              class="text-xs font-semibold"
              :class="tenantGraceDaysRemaining(tenant) > 0 ? 'text-amber-300' : 'text-rose-300'"
            >
              {{ tenantGraceDaysRemaining(tenant) > 0
                ? t("adminConsole.tenantGraceWarning", { days: tenantGraceDaysRemaining(tenant) })
                : t("adminConsole.tenantGraceExpired") }}
            </span>
            <span class="text-[10px] text-slate-500">{{ t("adminConsole.paymentOverdueSince") }} {{ formatDate(tenant.payment_overdue_since) }}</span>
          </div>
          <p v-if="tenant.canceled_reason" class="text-xs text-rose-200">{{ t("adminConsole.cancelReason") }}: {{ tenant.canceled_reason }}</p>
          <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <button
              class="ui-btn-outline ui-press px-3 py-1.5 text-xs font-semibold text-amber-200 hover:border-amber-400/50 disabled:opacity-50"
              :disabled="tenant.lifecycle_status !== 'active' || !!tenantLifecycleLoading[tenant.id]"
              @click="applyTenantLifecycle(tenant, 'suspend')"
            >
              {{ t("adminConsole.suspend") }}
            </button>
            <button
              class="ui-btn-outline ui-press px-3 py-1.5 text-xs font-semibold text-emerald-200 hover:border-emerald-400/50 disabled:opacity-50"
              :disabled="tenant.lifecycle_status === 'active' || !!tenantLifecycleLoading[tenant.id]"
              @click="applyTenantLifecycle(tenant, 'reactivate')"
            >
              {{ t("adminConsole.reactivate") }}
            </button>
            <button
              class="ui-btn-outline ui-press px-3 py-1.5 text-xs font-semibold text-rose-300 hover:border-rose-500/50 disabled:opacity-50"
              :disabled="tenant.lifecycle_status === 'canceled' || !!tenantLifecycleLoading[tenant.id]"
              @click="applyTenantLifecycle(tenant, 'cancel')"
            >
              {{ t("adminConsole.cancel") }}
            </button>
          </div>
          <div class="mt-1 space-y-2 border-t border-slate-800 pt-3">
          <button
            class="ui-btn-outline ui-press inline-flex w-full items-center justify-center gap-1.5 px-3 py-1.5 text-xs"
            @click="openLiveOrdersModal(tenant)"
          >
            <AppIcon name="eye" class="h-4 w-4" aria-hidden="true" /> {{ t("adminConsole.liveOrders.button") }}
          </button>
          <button
            class="ui-btn-outline ui-press w-full px-3 py-1.5 text-xs"
            @click="openDeliveryModal(tenant)"
          >
            {{ t("adminConsole.delivery.button") }}
          </button>
          <button
            class="ui-btn-outline ui-press w-full px-3 py-1.5 text-xs"
            :aria-expanded="tenantToolsExpanded(tenant.id)"
            :aria-controls="`tenant-tools-${tenant.id}`"
            @click="toggleTenantTools(tenant.id)"
          >
            {{ tenantToolsExpanded(tenant.id) ? t("adminConsole.hideTools") : t("adminConsole.showTools") }}
          </button>
          <div v-if="tenantToolsExpanded(tenant.id)" :id="`tenant-tools-${tenant.id}`" class="space-y-2">
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <button
                class="ui-btn-outline ui-press px-3 py-1.5 text-xs disabled:opacity-50"
                :disabled="!!tenantExportLoading[tenant.id]"
                @click="exportTenantSettings(tenant)"
              >
                {{ tenantExportLoading[tenant.id] ? t("adminConsole.exporting") : t("adminConsole.exportSettings") }}
              </button>
              <button
                class="ui-btn-outline ui-press px-3 py-1.5 text-xs disabled:opacity-50"
                :disabled="!!tenantImportLoading[tenant.id]"
                @click="openTenantImportPicker(tenant.id)"
              >
                {{ tenantImportLoading[tenant.id] ? t("adminConsole.importing") : t("adminConsole.importSettings") }}
              </button>
              <input
                :ref="(el) => setTenantImportInputRef(tenant.id, el)"
                type="file"
                accept=".json,application/json"
                class="hidden"
                @change="handleTenantImportFile(tenant, $event)"
              />
            </div>
            <div class="ui-admin-subcard space-y-2">
              <div class="flex items-center justify-between gap-2">
                <p class="text-[11px] uppercase tracking-[0.2em] text-slate-500">{{ t("adminConsole.actionHistory") }}</p>
                <button
                  class="ui-press text-xs text-[var(--color-secondary)] underline-offset-2 hover:underline disabled:opacity-50"
                  :disabled="tenantTimelineLoading(tenant.id)"
                  @click="toggleTenantTimeline(tenant)"
                >
                  {{ tenantTimelineExpanded(tenant.id) ? t("adminConsole.hide") : t("adminConsole.show") }}
                </button>
              </div>
              <template v-if="tenantTimelineExpanded(tenant.id)">
                <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <p class="text-[11px] text-slate-500">
                    {{ t("adminConsole.pageSummary", { page: tenantTimelinePage(tenant.id), pages: tenantTimelineTotalPages(tenant.id), total: tenantTimelineTotal(tenant.id) }) }}
                  </p>
                  <div class="flex flex-wrap items-center gap-1">
                    <button
                      class="ui-btn-outline ui-press px-2 py-1 text-[10px] disabled:opacity-50"
                      :disabled="!tenantTimelineHasPrev(tenant.id) || tenantTimelineLoading(tenant.id)"
                      @click="changeTenantTimelinePage(tenant.id, tenantTimelinePage(tenant.id) - 1)"
                    >
                      {{ t("common.previous") }}
                    </button>
                    <button
                      class="ui-btn-outline ui-press px-2 py-1 text-[10px] disabled:opacity-50"
                      :disabled="!tenantTimelineHasNext(tenant.id) || tenantTimelineLoading(tenant.id)"
                      @click="changeTenantTimelinePage(tenant.id, tenantTimelinePage(tenant.id) + 1)"
                    >
                      {{ t("common.next") }}
                    </button>
                    <button
                      class="ui-btn-outline ui-press px-2 py-1 text-[10px] disabled:opacity-50"
                      :disabled="tenantTimelineLoading(tenant.id)"
                      @click="fetchTenantTimeline(tenant.id, tenantTimelinePage(tenant.id))"
                    >
                      {{ t("common.refresh") }}
                    </button>
                  </div>
                </div>
                <p v-if="tenantTimelineLoading(tenant.id)" class="text-xs text-slate-400">{{ t("adminConsole.loadingHistory") }}</p>
                <p v-else-if="!tenantTimelineEntries(tenant.id).length" class="text-xs text-slate-500">
                  {{ t("adminConsole.noAdminActionsRecordedYet") }}
                </p>
                <ul v-else class="space-y-2">
                  <li
                    v-for="entry in tenantTimelineEntries(tenant.id)"
                    :key="`tenant-timeline-${tenant.id}-${entry.id}`"
                    class="rounded-lg border border-slate-800 bg-slate-900/70 px-2 py-1.5"
                  >
                    <div class="flex items-center justify-between gap-2 text-[11px]">
                      <span class="font-semibold text-slate-200">{{ formatAuditAction(entry.action) }}</span>
                      <span class="text-slate-500">{{ formatDate(entry.created_at) }}</span>
                    </div>
                    <p class="text-[11px] text-slate-400">
                      {{ t("adminConsole.by") }} {{ entry.actor_username || t("adminConsole.system") }}
                      <span v-if="entry.metadata?.lifecycle_action">
                        | {{ entry.metadata.lifecycle_action }}
                      </span>
                    </p>
                  </li>
                </ul>
              </template>
            </div>
          </div>
          </div>
        </article>
      </div>
    </section>

    <section v-if="activeAdminView === 'monitoring'" class="ui-workspace-stage p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p class="ui-kicker">{{ t("adminConsole.reservationFollowUpSla") }}</p>
          <h2 class="text-xl font-semibold text-white">{{ t("adminConsole.overdueReservationAlerts") }}</h2>
        </div>
        <div class="ui-scroll-row">
          <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="adminPanels.alerts = !adminPanels.alerts">
            {{ adminPanels.alerts ? t("adminConsole.hide") : t("adminConsole.show") }}
          </button>
          <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="alertsLoading || !adminPanels.alerts" @click="fetchReservationAlerts">{{ t("adminConsole.refreshAlerts") }}</button>
        </div>
      </div>
      <template v-if="adminPanels.alerts">
      <div class="ui-scroll-row">
        <button
          class="ui-pill-nav text-xs"
          :class="alertState === 'all' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="alertState === 'all'"
          @click="setAlertState('all')"
        >
          {{ t("adminConsole.allAlerts") }}
        </button>
        <button
          class="ui-pill-nav text-xs"
          :class="alertState === 'overdue' ? 'border-rose-400 bg-rose-500/10 text-rose-200' : ''"
          :aria-pressed="alertState === 'overdue'"
          @click="setAlertState('overdue')"
        >
          {{ t("adminConsole.overdueOnly") }}
        </button>
        <button
          class="ui-pill-nav text-xs"
          :class="alertState === 'due_soon' ? 'border-amber-400 bg-amber-500/10 text-amber-200' : ''"
          :aria-pressed="alertState === 'due_soon'"
          @click="setAlertState('due_soon')"
        >
          {{ t("adminConsole.dueSoonOnly") }}
        </button>
      </div>
      <div class="grid gap-2 sm:grid-cols-3">
        <article class="ui-stat-tile">
          <p class="ui-stat-label">{{ t("adminConsole.overdue") }}</p>
          <p class="ui-stat-value tabular-nums text-rose-200">{{ alertCounts.overdue }}</p>
        </article>
        <article class="ui-stat-tile">
          <p class="ui-stat-label">{{ t("adminConsole.dueSoon") }}</p>
          <p class="ui-stat-value tabular-nums text-amber-200">{{ alertCounts.due_soon }}</p>
        </article>
        <article class="ui-stat-tile">
          <p class="ui-stat-label">{{ t("adminConsole.totalAlerts") }}</p>
          <p class="ui-stat-value tabular-nums">{{ alertCounts.total_alerts }}</p>
        </article>
      </div>
      <p class="text-xs text-slate-500">
        {{ t("adminConsole.reservationSlaCopy", { overdue: alertThresholds.overdue_minutes, dueSoon: alertThresholds.due_soon_minutes }) }}
      </p>
      <p class="text-xs text-slate-500">{{ t("adminConsole.alertsShowing", { from: alertsShowingFrom, to: alertsShowingTo, total: alertFilteredTotal }) }}</p>
      <p v-if="alertsCapped" class="text-xs text-amber-300">{{ t("adminConsole.alertsCappedNote", { limit: ALERT_FETCH_LIMIT, total: alertFilteredTotal }) }}</p>
      <div v-if="alertsLoading" class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        <article v-for="n in 3" :key="`alert-skeleton-${n}`" class="ui-admin-card space-y-3">
          <div class="flex items-center justify-between gap-3">
            <div class="ui-skeleton h-4 w-28 rounded-full"></div>
            <div class="ui-skeleton h-4 w-16 rounded-full"></div>
          </div>
          <div class="space-y-2">
            <div class="ui-skeleton h-3 w-full rounded-full"></div>
            <div class="ui-skeleton h-3 w-4/5 rounded-full"></div>
            <div class="ui-skeleton h-3 w-3/5 rounded-full"></div>
          </div>
          <div class="ui-skeleton h-8 w-32 rounded-full"></div>
        </article>
      </div>
      <article v-else-if="!reservationAlerts.length" class="ui-empty-state">
        <p class="ui-kicker">{{ t("adminConsole.reservationFollowUpSla") }}</p>
        <h3 class="text-xl font-semibold text-white">{{ t("adminConsole.noReservationAlerts") }}</h3>
        <p class="max-w-2xl text-sm text-slate-400">
          {{ t("adminConsole.reservationSlaCopy", { overdue: alertThresholds.overdue_minutes, dueSoon: alertThresholds.due_soon_minutes }) }}
        </p>
      </article>
      <div v-else class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        <article
          v-for="(lead, index) in pagedAlerts"
          :key="`alert-${lead.id}`"
          class="ui-admin-card ui-surface-lift ui-reveal space-y-2"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
        >
          <div class="flex items-center justify-between gap-2">
            <p class="min-w-0 truncate font-semibold text-slate-100">{{ lead.name || t("adminConsole.leadLabel", { id: lead.id }) }}</p>
            <span class="ui-status-pill shrink-0 text-[10px] font-semibold" :class="slaBadgeClass(lead.sla_state)">
              {{ slaLabel(lead) }}
            </span>
          </div>
          <p class="text-xs text-slate-400">
            {{ t("adminConsole.tenant") }}: <span class="text-slate-200">{{ lead.tenant_slug || "-" }}</span>
          </p>
          <p class="text-xs text-slate-400">{{ lead.phone || "-" }} {{ lead.email ? `| ${lead.email}` : "" }}</p>
          <p class="text-xs text-slate-500">
            {{ t("adminConsole.reminders") }}: {{ lead.reminder_count || 0 }}
            <span v-if="lead.last_reminder_status"> | {{ t("adminConsole.last") }}: {{ lead.last_reminder_status }}</span>
          </p>
          <p class="text-xs text-slate-500">{{ t("adminConsole.created") }}: {{ formatDate(lead.created_at) }}</p>
          <p class="text-xs text-slate-500">{{ t("adminConsole.due") }}: {{ formatDate(lead.follow_up_due_at) }}</p>
          <a
            v-if="lead.tenant_slug"
            :href="ownerReservationUrl(lead)"
            target="_blank"
            rel="noopener noreferrer"
            class="ui-btn-outline ui-press inline-flex px-3 py-1 text-xs"
          >
            {{ t("adminConsole.openOwnerInbox") }}
          </a>
        </article>
      </div>
      <div v-if="alertTotalPages > 1" class="flex flex-wrap items-center gap-2">
        <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="alertPage <= 1" @click="alertPage -= 1">{{ t("common.previous") }}</button>
        <p class="text-xs text-slate-500">{{ t("adminConsole.pageSummary", { page: alertPage, pages: alertTotalPages, total: reservationAlerts.length }) }}</p>
        <button class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50" :disabled="alertPage >= alertTotalPages" @click="alertPage += 1">{{ t("common.next") }}</button>
      </div>
      </template>
    </section>

    <section v-if="activeAdminView === 'operations'" class="ui-workspace-stage p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p class="ui-kicker">{{ t("adminConsole.cashFirstUpgrades") }}</p>
          <h2 class="ui-display text-2xl font-semibold text-white">{{ t("adminConsole.tierUpgradeRequests") }}</h2>
        </div>
        <button class="ui-btn-outline px-4 py-2 text-sm disabled:opacity-50" :disabled="upgradeLoading" @click="fetchUpgradeRequests">
          {{ t("common.refresh") }}
        </button>
      </div>
      <p role="status" class="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">{{ t("adminConsole.upgradeApprovalsHeld") }}</p>
      <div class="flex flex-wrap items-center gap-2">
        <label class="text-xs text-slate-400">
          {{ t("adminConsole.upgradeStatusFilterLabel") }}
          <select v-model="upgradeStatusFilter" class="ui-input ms-2 px-2 py-1.5 text-xs" @change="fetchUpgradeRequests">
            <option value="pending">{{ t("adminConsole.statusPending") }}</option>
            <option value="all">{{ t("adminConsole.upgradeFilterAll") }}</option>
            <option value="approved">{{ t("adminConsole.statusApproved") }}</option>
            <option value="rejected">{{ t("adminConsole.statusRejected") }}</option>
            <option value="canceled">{{ t("adminConsole.statusCanceled") }}</option>
          </select>
        </label>
        <p v-if="upgradeRequestsCapped" class="text-xs text-amber-300">{{ t("adminConsole.upgradeCappedNote", { limit: UPGRADE_FETCH_LIMIT }) }}</p>
      </div>
      <div v-if="upgradeLoading" class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        <article v-for="n in 3" :key="`upgrade-skeleton-${n}`" class="ui-admin-card space-y-3">
          <div class="flex items-center justify-between gap-3">
            <div class="ui-skeleton h-4 w-28 rounded-full"></div>
            <div class="ui-skeleton h-4 w-16 rounded-full"></div>
          </div>
          <div class="space-y-2">
            <div class="ui-skeleton h-3 w-3/4 rounded-full"></div>
            <div class="ui-skeleton h-3 w-full rounded-full"></div>
            <div class="ui-skeleton h-3 w-2/3 rounded-full"></div>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div class="ui-skeleton h-9 rounded-full"></div>
            <div class="ui-skeleton h-9 rounded-full"></div>
          </div>
        </article>
      </div>
      <article v-else-if="!upgradeRequests.length" class="ui-empty-state">
        <p class="ui-kicker">{{ t("adminConsole.cashFirstUpgrades") }}</p>
        <h3 class="text-xl font-semibold text-white">{{ t("adminConsole.noUpgradeRequestsYet") }}</h3>
        <p class="max-w-2xl text-sm text-slate-400">{{ t("adminConsole.planFeatureControlsHint") }}</p>
      </article>
      <div v-else class="space-y-2 md:hidden">
        <article
          v-for="(request, index) in upgradeRequests"
          :key="`upgrade-mobile-${request.id}`"
          class="ui-admin-card ui-surface-lift ui-reveal space-y-2"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
        >
          <div class="flex items-center justify-between gap-2">
            <p class="text-xs tabular-nums text-slate-400">{{ formatDate(request.requested_at) }}</p>
            <span class="ui-status-pill text-[10px] font-semibold" :class="upgradeStatusClass(request.status)">
              {{ upgradeStatusLabel(request.status) }}
            </span>
          </div>
          <p class="font-semibold text-slate-100">{{ request.tenant_slug }}</p>
          <p class="text-xs text-slate-400">{{ request.current_plan_name }} &rarr; {{ request.target_plan_name }}</p>
          <p class="text-xs text-slate-500">
            {{ t("adminConsole.payment") }}: {{ paymentMethodLabel(request.payment_method) }}{{ request.payment_reference ? ` / ${request.payment_reference}` : "" }}
          </p>
          <p v-if="request.target_plan_is_active === false" class="text-xs text-amber-300">{{ t("adminConsole.targetPlanInactive") }}</p>
          <div class="grid grid-cols-2 gap-2">
            <button
              class="ui-btn-primary ui-press px-3 py-1.5 text-xs disabled:opacity-50"
              :disabled="request.status !== 'pending' || !!decisionLoading[request.id]"
              @click="decideUpgradeRequest(request, 'approve')"
            >
              {{ t("adminConsole.approve") }}
            </button>
            <button
              class="ui-btn-outline ui-press px-3 py-1.5 text-xs text-rose-300 hover:border-rose-500/50 disabled:opacity-50"
              :disabled="request.status !== 'pending' || !!decisionLoading[request.id]"
              @click="decideUpgradeRequest(request, 'reject')"
            >
              {{ t("adminConsole.reject") }}
            </button>
          </div>
        </article>
      </div>
      <div v-if="upgradeRequests.length" class="ui-table-wrap hidden md:block">
        <table class="w-full min-w-[860px] text-sm">
          <thead class="bg-slate-900/70 text-slate-300">
            <tr>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.when") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.tenant") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.from") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.to") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.payment") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("common.status") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.actions") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="request in upgradeRequests" :key="request.id" class="border-t border-slate-800">
              <td class="px-4 py-3 text-slate-300">{{ formatDate(request.requested_at) }}</td>
              <td class="px-4 py-3 text-slate-100">{{ request.tenant_slug }}</td>
              <td class="px-4 py-3 text-slate-300">{{ request.current_plan_name }}</td>
              <td class="px-4 py-3 text-slate-300">
                <span>{{ request.target_plan_name }}</span>
                <span v-if="request.target_plan_is_active === false" class="ms-2 text-xs text-amber-300">({{ t("adminConsole.inactive") }})</span>
              </td>
              <td class="px-4 py-3 text-slate-300">{{ paymentMethodLabel(request.payment_method) }}{{ request.payment_reference ? ` / ${request.payment_reference}` : "" }}</td>
              <td class="px-4 py-3">
                <span class="ui-status-pill text-[10px] font-semibold" :class="upgradeStatusClass(request.status)">
                  {{ upgradeStatusLabel(request.status) }}
                </span>
              </td>
              <td class="px-4 py-3">
                <div class="flex items-center gap-2">
                  <button
                    class="ui-btn-primary ui-press px-3 py-1 text-xs disabled:opacity-50"
                    :disabled="request.status !== 'pending' || !!decisionLoading[request.id]"
                    @click="decideUpgradeRequest(request, 'approve')"
                  >
                    {{ t("adminConsole.approve") }}
                  </button>
                  <button
                    class="ui-btn-outline ui-press px-3 py-1 text-xs text-rose-300 hover:border-rose-500/50 disabled:opacity-50"
                    :disabled="request.status !== 'pending' || !!decisionLoading[request.id]"
                    @click="decideUpgradeRequest(request, 'reject')"
                  >
                    {{ t("adminConsole.reject") }}
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="activeAdminView === 'plans'" class="ui-workspace-stage p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p class="ui-kicker">{{ t("adminConsole.planFeatureFlags") }}</p>
          <h2 class="ui-display text-2xl font-semibold text-white">{{ t("adminConsole.planFeatureControls") }}</h2>
          <p class="ui-subtle mt-1">{{ t("adminConsole.planFeatureControlsHint") }}</p>
        </div>
        <div class="ui-scroll-row">
          <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="adminPanels.planFlags = !adminPanels.planFlags">
            {{ adminPanels.planFlags ? t("adminConsole.hide") : t("adminConsole.show") }}
          </button>
          <button
            class="ui-btn-outline px-4 py-2 text-sm disabled:opacity-50"
            :disabled="planFlagsLoading || !adminPanels.planFlags"
            :title="planFlagDirtyKeys.size > 0 ? t('adminConsole.unsavedFlagChanges') : undefined"
            @click="planFlagDirtyKeys.size > 0 ? (planFlagNotice = t('adminConsole.unsavedFlagChanges')) : fetchPlanFeatureFlags()"
          >
            {{ t("common.refresh") }}{{ planFlagDirtyKeys.size > 0 ? ' *' : '' }}
          </button>
        </div>
      </div>
      <p v-if="planFlagNotice" role="status" class="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">{{ planFlagNotice }}</p>
      <template v-if="adminPanels.planFlags">
      <div v-if="planFlagsLoading" class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        <article v-for="n in 3" :key="`plan-skeleton-${n}`" class="ui-admin-card space-y-3">
          <div class="flex items-center justify-between gap-3">
            <div class="ui-skeleton h-4 w-28 rounded-full"></div>
            <div class="ui-skeleton h-4 w-16 rounded-full"></div>
          </div>
          <div class="space-y-2">
            <div class="ui-skeleton h-20 rounded-2xl"></div>
            <div class="ui-skeleton h-20 rounded-2xl"></div>
          </div>
        </article>
      </div>
      <article v-else-if="!planFeatureRows.length" class="ui-empty-state">
        <p class="ui-kicker">{{ t("adminConsole.planFeatureFlags") }}</p>
        <h3 class="text-xl font-semibold text-white">{{ t("adminConsole.noPlanFeatureFlags") }}</h3>
        <p class="max-w-2xl text-sm text-slate-400">{{ t("adminConsole.planFeatureControlsHint") }}</p>
      </article>
      <div v-else class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        <article
          v-for="(plan, index) in planFeatureRows"
          :key="`plan-flag-${plan.plan_code}`"
          class="ui-admin-card ui-surface-lift ui-reveal space-y-3"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
        >
          <div class="flex items-center justify-between gap-2">
            <div>
              <p class="font-semibold text-slate-100">{{ plan.plan_name }}</p>
              <p class="text-[11px] text-slate-500">{{ plan.plan_code?.toUpperCase() }}</p>
            </div>
            <span
              class="ui-status-pill text-[10px] font-semibold"
              :class="plan.plan_is_active ? 'border-emerald-500/30 bg-emerald-500/15 text-emerald-200' : ''"
            >
              {{ plan.plan_is_active ? t("common.available") : t("adminConsole.inactive") }}
            </span>
          </div>
          <div class="space-y-2">
            <div
              v-for="flag in plan.feature_flags"
              :key="`${plan.plan_code}-${flag.key}`"
              class="ui-admin-subcard space-y-2"
            >
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0">
                  <p class="text-xs font-semibold text-slate-100">{{ flag.label || flag.key }}</p>
                  <p class="text-[11px] text-slate-400">{{ flag.description || "-" }}</p>
                </div>
                <label class="inline-flex items-center gap-2 text-xs text-slate-300">
                  <input
                    :checked="flag.enabled"
                    type="checkbox"
                    class="h-4 w-4 rounded border-slate-600 bg-slate-900"
                    @change="flag.enabled = $event.target.checked; planFlagDirtyKeys = new Set([...planFlagDirtyKeys, `${plan.plan_code}:${flag.key}`])"
                  />
                  <span class="sr-only">{{ flag.label || flag.key }}</span>
                </label>
              </div>
              <textarea
                :value="flag.configText"
                rows="3"
                class="ui-input w-full px-2 py-1 text-xs font-mono"
                :aria-label="t('adminConsole.flagConfigPlaceholder')"
                :placeholder="t('adminConsole.flagConfigPlaceholder')"
                @input="flag.configText = $event.target.value; planFlagDirtyKeys = new Set([...planFlagDirtyKeys, `${plan.plan_code}:${flag.key}`])"
              />
              <p
                v-if="planFlagErrors[planFlagStateKey(plan.plan_code, flag.key)]"
                role="alert"
                class="text-[11px] text-red-300"
              >
                {{ planFlagErrors[planFlagStateKey(plan.plan_code, flag.key)] }}
              </p>
              <div class="flex items-center justify-between gap-2">
                <span class="text-[11px]" :class="planFlagDirtyKeys.has(`${plan.plan_code}:${flag.key}`) ? 'text-amber-400' : 'text-slate-500'">
                  {{ flag.key }}{{ planFlagDirtyKeys.has(`${plan.plan_code}:${flag.key}`) ? ' •' : '' }}
                </span>
                <button
                  class="ui-btn-outline ui-press px-3 py-1 text-xs disabled:opacity-50"
                  :disabled="!!planFlagSaving[planFlagStateKey(plan.plan_code, flag.key)]"
                  @click="savePlanFeatureFlag(plan, flag)"
                >
                  {{ planFlagSaving[planFlagStateKey(plan.plan_code, flag.key)] ? t("common.saving") : t("adminConsole.saveFlag") }}
                </button>
              </div>
            </div>
          </div>
        </article>
      </div>
      </template>
    </section>

    <AdminConsoleProvisioningJobs
      v-if="activeAdminView === 'monitoring'"
      :jobs="jobs"
      :total="jobsTotal"
      :loading="loading"
      :expanded="adminPanels.jobs"
      :busy-ids="provLoading"
      @toggle-expanded="adminPanels.jobs = !adminPanels.jobs"
      @refresh="fetchJobs"
      @retry="retryProvisioningJob"
    />

    <section v-if="activeAdminView === 'monitoring'" class="ui-workspace-stage p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p class="ui-kicker">{{ t("adminConsole.reservationFollowUpSla") }}</p>
          <h2 class="ui-display text-2xl font-semibold text-white">{{ t("adminConsole.securityAuditLog") }}</h2>
        </div>
        <div class="ui-scroll-row">
          <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="adminPanels.audit = !adminPanels.audit">
            {{ adminPanels.audit ? t("adminConsole.hide") : t("adminConsole.show") }}
          </button>
          <label class="text-xs text-slate-400">
            {{ t("adminConsole.pageSize") }}
            <select v-model.number="auditPageSize" class="ui-input ms-2 px-2 py-1 text-xs">
              <option :value="25">25</option>
              <option :value="50">50</option>
              <option :value="100">100</option>
            </select>
          </label>
          <button
            class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50"
            :disabled="!auditHasPrev"
            @click="changeAuditPage(auditPage - 1)"
          >
            {{ t("common.previous") }}
          </button>
          <button
            class="ui-btn-outline px-3 py-1.5 text-xs disabled:opacity-50"
            :disabled="!auditHasNext"
            @click="changeAuditPage(auditPage + 1)"
          >
            {{ t("common.next") }}
          </button>
          <button class="ui-btn-outline px-4 py-2 text-sm disabled:opacity-50" :disabled="auditLoading || !adminPanels.audit" @click="fetchAuditLogs(auditPage)">{{ t("common.refresh") }}</button>
        </div>
      </div>
      <div v-if="adminPanels.audit" class="flex flex-wrap items-center gap-2">
        <label class="flex min-w-0 flex-1 items-center gap-2">
          <span class="sr-only">{{ t("adminConsole.auditSearchPlaceholder") }}</span>
          <input v-model="auditSearch" type="search" class="ui-input min-w-0 flex-1 px-3 py-1.5 text-xs" :placeholder="t('adminConsole.auditSearchPlaceholder')" :aria-label="t('adminConsole.auditSearchPlaceholder')" @keyup.enter="applyAuditFilters" />
        </label>
        <input v-model="auditActionFilter" type="text" class="ui-input px-3 py-1.5 text-xs" :placeholder="t('adminConsole.auditActionPlaceholder')" :aria-label="t('adminConsole.auditActionFilter')" @keyup.enter="applyAuditFilters" />
        <input v-model="auditTenantFilter" type="text" class="ui-input px-3 py-1.5 text-xs" :placeholder="t('adminConsole.auditTenantPlaceholder')" :aria-label="t('adminConsole.auditTenantFilter')" @keyup.enter="applyAuditFilters" />
        <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="applyAuditFilters">{{ t("adminConsole.auditApplyFilters") }}</button>
        <button class="ui-btn-outline px-3 py-1.5 text-xs" @click="clearAuditFilters">{{ t("adminConsole.auditClearFilters") }}</button>
      </div>
      <template v-if="adminPanels.audit">
      <p class="text-xs text-slate-500">
        {{ t("adminConsole.pageEntriesSummary", { page: auditPage, pages: auditTotalPages, total: auditTotal }) }}
      </p>
      <div v-if="auditLoading" class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        <article v-for="n in 3" :key="`audit-skeleton-${n}`" class="ui-admin-card space-y-3">
          <div class="flex items-center justify-between gap-3">
            <div class="ui-skeleton h-4 w-28 rounded-full"></div>
            <div class="ui-skeleton h-4 w-20 rounded-full"></div>
          </div>
          <div class="space-y-2">
            <div class="ui-skeleton h-3 w-full rounded-full"></div>
            <div class="ui-skeleton h-3 w-2/3 rounded-full"></div>
            <div class="ui-skeleton h-14 rounded-2xl"></div>
          </div>
        </article>
      </div>
      <article v-else-if="!auditLogs.length" class="ui-empty-state">
        <p class="ui-kicker">{{ t("adminConsole.securityAuditLog") }}</p>
        <h3 class="text-xl font-semibold text-white">{{ t("adminConsole.noAuditEntriesYet") }}</h3>
        <p class="max-w-2xl text-sm text-slate-400">{{ t("adminConsole.pageEntriesSummary", { page: auditPage, pages: auditTotalPages, total: auditTotal }) }}</p>
      </article>
      <div v-else class="space-y-2 md:hidden">
        <article
          v-for="(entry, index) in auditLogs"
          :key="`audit-mobile-${entry.id}`"
          class="ui-admin-card ui-surface-lift ui-reveal space-y-2"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
        >
          <div class="flex items-center justify-between gap-2">
            <p class="text-sm font-semibold text-slate-100">{{ formatAuditAction(entry.action) }}</p>
            <p class="text-[11px] text-slate-500">{{ formatDate(entry.created_at) }}</p>
          </div>
          <p class="text-xs text-slate-400">{{ t("adminConsole.actor") }}: {{ entry.actor_username || t("adminConsole.system") }}</p>
          <p class="text-xs text-slate-400">{{ t("adminConsole.target") }}: {{ entry.target_repr || entry.tenant_slug || entry.lead_name || "-" }}</p>
          <p class="rounded-lg border border-slate-800 bg-slate-950/50 p-2 text-xs text-slate-300 whitespace-pre-wrap break-words">{{ formatAuditMetadata(entry.metadata) }}</p>
        </article>
      </div>
      <div v-if="auditLogs.length" class="ui-table-wrap hidden md:block">
        <table class="w-full min-w-[860px] text-sm">
          <thead class="bg-slate-900/70 text-slate-300">
            <tr>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.when") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.action") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.actor") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.target") }}</th>
              <th scope="col" class="px-4 py-3 text-start">{{ t("adminConsole.details") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="entry in auditLogs" :key="entry.id" class="border-t border-slate-800">
              <td class="px-4 py-3 text-slate-300">{{ formatDate(entry.created_at) }}</td>
              <td class="px-4 py-3 text-slate-100">{{ formatAuditAction(entry.action) }}</td>
              <td class="px-4 py-3 text-slate-300">{{ entry.actor_username || t("adminConsole.system") }}</td>
              <td class="px-4 py-3 text-slate-300">{{ entry.target_repr || entry.tenant_slug || entry.lead_name || "-" }}</td>
              <td class="px-4 py-3 text-slate-400 max-w-[360px] whitespace-pre-wrap text-xs">{{ formatAuditMetadata(entry.metadata) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      </template>
    </section>

    <AdminConsoleOnboardingPackage
      v-if="lastProvision && activeAdminView === 'operations'"
      :last-provision="lastProvision"
      :current-domain-suffix-label="currentDomainSuffixLabel"
      :provisioned-at="lastProvisionAt"
      @clear="clearLastProvision"
    />

    <nav class="ui-bottom-dock md:hidden" :aria-label="t('adminConsole.navMobile')">
      <div class="ui-bottom-dock-grid grid-cols-4">
        <button
          class="ui-pill-nav ui-touch-target justify-center text-center text-[11px]"
          :class="activeAdminView === 'operations' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="activeAdminView === 'operations'"
          @click="selectAdminView('operations')"
        >
          {{ t("adminConsole.provisioningOperations") }}
        </button>
        <button
          class="ui-pill-nav ui-touch-target justify-center text-center text-[11px]"
          :class="activeAdminView === 'tenants' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="activeAdminView === 'tenants'"
          @click="selectAdminView('tenants')"
        >
          {{ t("adminConsole.tenantLifecycleControls") }}
        </button>
        <button
          class="ui-pill-nav ui-touch-target justify-center text-center text-[11px]"
          :class="activeAdminView === 'monitoring' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="activeAdminView === 'monitoring'"
          @click="selectAdminView('monitoring')"
        >
          {{ t("adminConsole.reservationFollowUpSla") }}
        </button>
        <button
          class="ui-pill-nav ui-touch-target justify-center text-center text-[11px]"
          :class="activeAdminView === 'plans' ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : ''"
          :aria-pressed="activeAdminView === 'plans'"
          @click="selectAdminView('plans')"
        >
          {{ t("adminConsole.planFeatureFlags") }}
        </button>
      </div>
    </nav>
  </div>

  <!-- Live orders support modal (read-only) -->
  <AdminConsoleLiveOrdersModal
    :open="liveOrdersModal.open"
    :tenant="liveOrdersModal.tenant"
    :loading="liveOrdersModal.loading"
    :error="liveOrdersModal.error"
    :orders="liveOrders"
    :count="liveOrdersCount"
    :capped="liveOrdersCapped"
    @close="closeLiveOrdersModal"
    @refresh="reloadLiveOrders"
  />

  <!-- Delivery pricing modal (RISK FE-2) -->
  <AdminConsoleDeliveryPricingDrawer
    v-model:form="deliveryForm"
    :open="deliveryModal.open"
    :tenant="deliveryModal.tenant"
    :loading="deliveryModal.loading"
    :saving="deliveryModal.saving"
    :error="deliveryFormError"
    :error-field="deliveryFormErrorField"
    @close="closeDeliveryModal"
    @submit="saveDeliveryPricing"
  />

  <AdminConsoleDryRunImportModal
    :review="dryRunReview"
    :applying="applyingImport"
    @cancel="cancelDryRun"
    @apply="applyTenantImport"
  />
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import adminApi from "../lib/adminApi";
import { extractApiErrorMessage } from "../lib/api";
import AdminConsoleDryRunImportModal from "../components/AdminConsoleDryRunImportModal.vue";
import AdminConsoleLiveOrdersModal from "../components/AdminConsoleLiveOrdersModal.vue";
import AdminConsoleDeliveryPricingDrawer from "../components/AdminConsoleDeliveryPricingDrawer.vue";
import AdminConsoleOnboardingPackage from "../components/AdminConsoleOnboardingPackage.vue";
import AdminConsoleProvisioningJobs from "../components/AdminConsoleProvisioningJobs.vue";
import AppIcon from "../components/AppIcon.vue";
import { useI18n } from "../composables/useI18n";
import { useConfirmModal } from "../composables/useConfirmModal";
import { usePromptModal } from "../composables/usePromptModal";
import { useToastStore } from "../stores/toast";
import { getPrimaryPublicHost } from "../lib/runtimeHost";

const jobs = ref([]);
const jobsTotal = ref(null); // X-Total-Count from /provision-jobs/ (null when the server omits it)
const JOBS_FETCH_LIMIT = 100; // ProvisioningJobViewSet default limit
const leads = ref([]);
const leadStatusFilter = ref("actionable"); // default: actionable only (A2-37)
const leadSearch = ref("");
const leadPage = ref(1);
const LEAD_PAGE_SIZE = 12;
const LEAD_STATUS_OPTIONS = ["new", "contacted", "won", "paid", "provisioning", "live", "lost", "no_show"];
const ACTIONABLE_LEAD_STATUSES = new Set(["new", "contacted", "won", "paid", "provisioning"]);
const loading = ref(false);
const leadsLoading = ref(false);
const auditLoading = ref(false);
const error = ref(null);
const provLoading = ref({});
const resendLoading = ref({});
const packageLoading = ref({});
const removeLoading = ref({});
const previewLoading = ref({});
const previews = ref({});
const inferDomainSuffix = () => {
  if (typeof window === "undefined") return "localhost";
  const configuredPublicHost = getPrimaryPublicHost();
  if (configuredPublicHost) return configuredPublicHost;
  const host = String(window.location.hostname || "").trim().toLowerCase().replace(/^www\./, "");
  if (!host) return "localhost";
  if (host === "localhost" || host === "127.0.0.1" || host.endsWith(".localhost")) return "localhost";
  const parts = host.split(".").filter(Boolean);
  if (parts.length >= 3 && parts[parts.length - 1].length === 2 && parts[parts.length - 2].length <= 3) {
    return parts.slice(-3).join(".");
  }
  if (parts.length >= 2) return parts.slice(-2).join(".");
  return host;
};
const inferredDomainSuffix = inferDomainSuffix();
const domainSuffix = ref("");
const upgradeRequests = ref([]);
const upgradeStatusFilter = ref("pending"); // backend ?status=, default pending (A2-39)
const UPGRADE_FETCH_LIMIT = 200; // AdminTierUpgradeRequestListView rows[:200]
const upgradeRequestsCapped = computed(() => upgradeRequests.value.length >= UPGRADE_FETCH_LIMIT);
const upgradeLoading = ref(false);
const decisionLoading = ref({});
const planFeatureRows = ref([]);
const planFlagsLoading = ref(false);
const planFlagDirtyKeys = ref(new Set()); // tracks "planCode:flagKey" pairs with unsaved changes
const planFlagNotice = ref(""); // A2-49: inline plans-section notice (not the page-top banner)
const planFlagSaving = ref({});
const planFlagErrors = ref({}); // keyed by planFlagStateKey; per-flag validation error text
const adminPanels = ref({
  alerts: false,
  planFlags: false,
  jobs: false,
  audit: false,
});
const tenants = ref([]);
const tenantSearch = ref("");
const tenantStatusFilter = ref("all");
const tenantsLoading = ref(false);
const tenantPage = ref(1);
const tenantPageSize = ref(25);
const tenantTotal = ref(0);
const tenantTotalPages = ref(1);
const tenantHasNext = ref(false);
const tenantHasPrev = ref(false);
const tenantLifecycleLoading = ref({});
const tenantExportLoading = ref({});
const tenantImportLoading = ref({});
const tenantImportInputs = new Map();
const dryRunReview = ref(null); // { tenant, summary, replaceBody } — focus trap lives in AdminConsoleDryRunImportModal
const applyingImport = ref(false);
const tenantTools = ref({});
const tenantTimeline = ref({});
const activeAdminView = ref("operations");
const loadedAdminViews = ref({
  operations: false,
  tenants: false,
  monitoring: false,
  plans: false,
});
const reservationAlerts = ref([]);
const alertsLoading = ref(false);
const alertState = ref("all");
const alertPage = ref(1);
const ALERT_PAGE_SIZE = 30;
const ALERT_FETCH_LIMIT = 200; // AdminReservationAlertsView max limit
const alertFilteredTotal = computed(() => {
  if (alertState.value === "overdue") return alertCounts.value.overdue || 0;
  if (alertState.value === "due_soon") return alertCounts.value.due_soon || 0;
  return alertCounts.value.total_alerts || reservationAlerts.value.length;
});
const alertTotalPages = computed(() => Math.max(1, Math.ceil(reservationAlerts.value.length / ALERT_PAGE_SIZE)));
const pagedAlerts = computed(() => {
  const page = Math.min(Math.max(1, alertPage.value), alertTotalPages.value);
  return reservationAlerts.value.slice((page - 1) * ALERT_PAGE_SIZE, page * ALERT_PAGE_SIZE);
});
const alertsShowingFrom = computed(() => (reservationAlerts.value.length ? (Math.min(alertPage.value, alertTotalPages.value) - 1) * ALERT_PAGE_SIZE + 1 : 0));
const alertsShowingTo = computed(() => Math.min(reservationAlerts.value.length, Math.min(alertPage.value, alertTotalPages.value) * ALERT_PAGE_SIZE));
const alertsCapped = computed(() => alertFilteredTotal.value > ALERT_FETCH_LIMIT);
const alertCounts = ref({
  overdue: 0,
  due_soon: 0,
  total_alerts: 0,
});
const alertThresholds = ref({
  overdue_minutes: 30,
  due_soon_minutes: 10,
});
const toast = useToastStore();
const { t, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const { prompt } = usePromptModal();
const lastProvision = ref(null);
const lastProvisionAt = ref(null); // ms epoch when the package was issued (A2-48)
let lastProvisionClearTimer = null;
const LAST_PROVISION_TTL_MS = 24 * 60 * 60 * 1000; // activation-token lifetime (24 h, single-use)
const scheduleLastProvisionExpiry = () => {
  if (lastProvisionClearTimer) clearTimeout(lastProvisionClearTimer);
  lastProvisionClearTimer = setTimeout(() => {
    lastProvision.value = null;
    lastProvisionAt.value = null;
  }, LAST_PROVISION_TTL_MS);
};
const stampLastProvision = () => {
  lastProvisionAt.value = Date.now();
  scheduleLastProvisionExpiry();
};
const clearLastProvision = () => {
  if (lastProvisionClearTimer) {
    clearTimeout(lastProvisionClearTimer);
    lastProvisionClearTimer = null;
  }
  lastProvision.value = null;
  lastProvisionAt.value = null;
};
const auditLogs = ref([]);
const auditActionFilter = ref("");
const auditTenantFilter = ref("");
const auditSearch = ref("");
const auditPage = ref(1);
const auditPageSize = ref(50);
const auditTotal = ref(0);
const auditTotalPages = ref(1);
const auditHasNext = ref(false);
const auditHasPrev = ref(false);
// heavy52-a: fetch sequence guards — a slow earlier response must not
// overwrite a newer list/modal (tenants/timeline already abort-guarded).
let leadsFetchSeq = 0;
let upgradeFetchSeq = 0;
let auditFetchSeq = 0;
let alertsFetchSeq = 0;
let jobsFetchSeq = 0;
let planFlagsFetchSeq = 0;
let liveOrdersFetchSeq = 0;
let deliveryFetchSeq = 0;
// heavy53-a: discard-confirm single-flight, onboarding-package sequence
// (only the latest-started provision/resend/package writes the package on
// screen), preview generation (suffix change / leads refetch drops stale).
let deliveryCloseConfirming = false;
let lastProvisionSeq = 0;
let previewGeneration = 0;
let tenantsRequestController = null;
const tenantTimelineControllers = new Map();
const parseApiError = extractApiErrorMessage;  // shared canonical extractor (lib/api)
const normalizeSuffix = (value) => String(value || "").trim().replace(/^\.+/, "");
const djangoAdminUrl = computed(() => {
  if (typeof window === "undefined") return "/admin/";
  const host = window.location.hostname;
  const isLocal = host === "localhost" || host.endsWith(".localhost");
  if (isLocal) return `http://${host}:8000/admin/`;
  return `https://${host}/admin/`;
});
const adminViewLabels = computed(() => ({
  operations: t("adminConsole.provisioningOperations"),
  tenants: t("adminConsole.tenantLifecycleControls"),
  monitoring: t("adminConsole.reservationFollowUpSla"),
  plans: t("adminConsole.planFeatureFlags"),
}));
const activeAdminViewLabel = computed(() => adminViewLabels.value[activeAdminView.value] || adminViewLabels.value.operations);
const activeAdminViewTitle = computed(() => {
  if (activeAdminView.value === "tenants") return t("adminConsole.suspendReactivateCancel");
  if (activeAdminView.value === "monitoring") return t("adminConsole.reservationFollowUpSla");
  if (activeAdminView.value === "plans") return t("adminConsole.planFeatureControls");
  return t("adminConsole.provisioningOperations");
});
const currentDomainSuffixLabel = computed(() => `${t("adminConsole.suffixOptional")}: ${normalizeSuffix(domainSuffix.value) || inferredDomainSuffix}`);
const activeAdminViewLoading = computed(() => {
  if (activeAdminView.value === "operations") return leadsLoading.value || upgradeLoading.value;
  if (activeAdminView.value === "tenants") return tenantsLoading.value;
  if (activeAdminView.value === "monitoring") return alertsLoading.value || loading.value || auditLoading.value;
  if (activeAdminView.value === "plans") return planFlagsLoading.value;
  return false;
});
const activeAdminMetrics = computed(() => {
  if (activeAdminView.value === "tenants") {
    const activeCount = tenants.value.filter((tenant) => tenant.lifecycle_status === "active").length;
    const pausedCount = tenants.value.filter((tenant) => tenant.lifecycle_status === "suspended").length;
    return [
      { label: t("adminConsole.tenantLifecycleControls"), value: tenantTotal.value, note: t("adminConsole.pageSummary", { page: tenantPage.value, pages: tenantTotalPages.value, total: tenantTotal.value }), valueClass: "" },
      { label: t("common.available"), value: activeCount, note: t("adminConsole.onThisPage"), valueClass: "text-emerald-300" },
      { label: t("adminConsole.suspend"), value: pausedCount, note: t("adminConsole.onThisPage"), valueClass: "text-amber-300" },
      { label: t("common.status"), value: activeAdminViewLoading.value ? t("common.loading") : t("common.available"), note: currentDomainSuffixLabel.value, valueClass: "text-base md:text-2xl" },
    ];
  }

  if (activeAdminView.value === "monitoring") {
    return [
      { label: t("adminConsole.totalAlerts"), value: alertCounts.value.total_alerts || reservationAlerts.value.length, note: t("adminConsole.reservationFollowUpSla"), valueClass: "text-amber-300" },
      { label: t("adminConsole.provisioningJobs"), value: jobsTotal.value ?? jobs.value.length, note: jobsTotal.value != null && jobsTotal.value > jobs.value.length ? t("adminConsole.jobsCappedNote", { shown: jobs.value.length, total: jobsTotal.value, limit: JOBS_FETCH_LIMIT }) : (adminPanels.value.jobs ? t("common.available") : t("adminConsole.hide")), valueClass: "" },
      { label: t("adminConsole.securityAuditLog"), value: auditTotal.value || auditLogs.value.length, note: adminPanels.value.audit ? t("common.available") : t("adminConsole.hide"), valueClass: "" },
      { label: t("common.status"), value: activeAdminViewLoading.value ? t("common.loading") : t("common.available"), note: currentDomainSuffixLabel.value, valueClass: "text-base md:text-2xl" },
    ];
  }

  if (activeAdminView.value === "plans") {
    const activePlans = planFeatureRows.value.filter((plan) => plan.plan_is_active).length;
    const enabledFlags = planFeatureRows.value.reduce(
      (count, plan) => count + plan.feature_flags.filter((flag) => flag.enabled).length,
      0
    );
    return [
      { label: t("common.plan"), value: planFeatureRows.value.length, note: t("adminConsole.planFeatureFlags"), valueClass: "" },
      { label: t("common.available"), value: activePlans, note: t("adminConsole.planFeatureControls"), valueClass: "text-emerald-300" },
      { label: t("adminConsole.planFeatureFlags"), value: enabledFlags, note: t("adminConsole.saveFlag"), valueClass: "text-brand-secondary" },
      { label: t("common.status"), value: activeAdminViewLoading.value ? t("common.loading") : t("common.available"), note: currentDomainSuffixLabel.value, valueClass: "text-base md:text-2xl" },
    ];
  }

  return [
    { label: t("adminConsole.incomingLeads"), value: leads.value.length, note: t("adminConsole.awaitingProvisioning"), valueClass: "" },
    { label: t("adminConsole.tierUpgradeRequests"), value: upgradeRequests.value.length, note: t("adminConsole.cashFirstUpgrades"), valueClass: "text-brand-secondary" },
    { label: t("adminConsole.latestProvisioningPackage"), value: lastProvision.value ? 1 : 0, note: lastProvision.value?.tenant || t("common.clear"), valueClass: lastProvision.value ? "text-emerald-300" : "text-slate-200" },
    { label: t("common.status"), value: activeAdminViewLoading.value ? t("common.loading") : t("common.available"), note: currentDomainSuffixLabel.value, valueClass: "text-base md:text-2xl" },
  ];
});

// A2-37: client-side lead filtering — the endpoint takes a single ?status=, so the
// multi-status "actionable" default (new/contacted/won/paid/provisioning) and the
// text search run here; a concrete status selection is also sent to the server.
const filteredLeads = computed(() => {
  const q = leadSearch.value.trim().toLowerCase();
  const list = Array.isArray(leads.value) ? leads.value : [];
  return list.filter((lead) => {
    const status = String(lead.status || "").toLowerCase();
    if (leadStatusFilter.value === "actionable" && !ACTIONABLE_LEAD_STATUSES.has(status)) return false;
    if (leadStatusFilter.value !== "actionable" && leadStatusFilter.value !== "all" && status !== leadStatusFilter.value) return false;
    if (!q) return true;
    return [lead.name, lead.email, lead.phone, lead.tenant_slug, String(lead.id)]
      .filter(Boolean)
      .some((v) => String(v).toLowerCase().includes(q));
  });
});
const leadTotalPages = computed(() => Math.max(1, Math.ceil(filteredLeads.value.length / LEAD_PAGE_SIZE)));
const pagedLeads = computed(() => {
  const page = Math.min(Math.max(1, leadPage.value), leadTotalPages.value);
  return filteredLeads.value.slice((page - 1) * LEAD_PAGE_SIZE, page * LEAD_PAGE_SIZE);
});
const leadsShowingFrom = computed(() => (filteredLeads.value.length ? (Math.min(leadPage.value, leadTotalPages.value) - 1) * LEAD_PAGE_SIZE + 1 : 0));
const leadsShowingTo = computed(() => Math.min(filteredLeads.value.length, Math.min(leadPage.value, leadTotalPages.value) * LEAD_PAGE_SIZE));
const onLeadStatusFilterChange = async () => {
  leadPage.value = 1;
  await fetchLeads();
};

// A2-43 / A2-42: filter actions (reset to page 1 and refetch with ?q= / ?status= / ?action= / ?tenant=)
const applyTenantFilters = async () => {
  await fetchTenants(1);
};
const clearTenantFilters = async () => {
  tenantSearch.value = "";
  tenantStatusFilter.value = "all";
  await fetchTenants(1);
};
const applyAuditFilters = async () => {
  await fetchAuditLogs(1);
};
const clearAuditFilters = async () => {
  auditActionFilter.value = "";
  auditTenantFilter.value = "";
  auditSearch.value = "";
  await fetchAuditLogs(1);
};

const parseFlagConfigText = (text) => {
  const raw = String(text || "").trim();
  if (!raw) return null;
  return JSON.parse(raw);
};

const toConfigText = (value) => {
  if (value === null || value === undefined || value === "") return "";
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return "";
  }
};

const normalizePlanFeatureRow = (row) => ({
  ...row,
  feature_flags: Array.isArray(row?.feature_flags)
    ? row.feature_flags.map((flag) => ({
        ...flag,
        configText: toConfigText(flag?.config),
      }))
    : [],
});

const planFlagStateKey = (planCode, key) => `${String(planCode || "").trim().toLowerCase()}:${String(key || "").trim().toLowerCase()}`;
const tenantToolsExpanded = (tenantId) => Boolean(tenantTools.value[String(tenantId || "")]);
const toggleTenantTools = (tenantId) => {
  const key = String(tenantId || "");
  if (!key) return;
  tenantTools.value = {
    ...tenantTools.value,
    [key]: !tenantToolsExpanded(key),
  };
};

const fetchPlanFeatureFlags = async () => {
  const seq = ++planFlagsFetchSeq;
  planFlagsLoading.value = true;
  try {
    const res = await adminApi.get("/admin-plan-feature-flags/");
    if (seq !== planFlagsFetchSeq) return;
    const rows = Array.isArray(res?.data?.plans) ? res.data.plans : [];
    planFeatureRows.value = rows.map((row) => normalizePlanFeatureRow(row));
    planFlagDirtyKeys.value = new Set(); // clear any unsaved state — we just loaded fresh data
    planFlagErrors.value = {};
    planFlagNotice.value = "";
    loadedAdminViews.value = { ...loadedAdminViews.value, plans: true };
  } catch (err) {
    if (seq !== planFlagsFetchSeq) return;
    const msg = parseApiError(err, t("adminConsole.loadPlanFeatureFlagsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    if (seq === planFlagsFetchSeq) planFlagsLoading.value = false;
  }
};

const savePlanFeatureFlag = async (plan, flag) => {
  const planCode = String(plan?.plan_code || "").trim();
  const key = String(flag?.key || "").trim();
  if (!planCode || !key) return;
  const stateKey = planFlagStateKey(planCode, key);
  // heavy52-a: arm the saving lock BEFORE the confirm — a double click
  // opened two confirms and both PUT, re-reading enabled/configText after.
  if (planFlagSaving.value[stateKey]) return;
  const capturedEnabled = Boolean(flag.enabled);
  const capturedConfigText = flag.configText;
  planFlagSaving.value = { ...planFlagSaving.value, [stateKey]: true };
  try {
    // A plan-wide flag change affects every tenant on the plan — confirm before saving.
    const ok = await confirm({
      title: t("adminConsole.savePlanFeatureFlagConfirmTitle", { plan: planCode.toUpperCase() }),
      body: t("adminConsole.savePlanFeatureFlagConfirmBody", { plan: planCode.toUpperCase(), key }),
      confirmLabel: t("adminConsole.saveFlag"),
    });
    if (!ok) return;
    // Clear any previous validation error for this flag before re-attempting.
    if (planFlagErrors.value[stateKey]) {
      const nextErrors = { ...planFlagErrors.value };
      delete nextErrors[stateKey];
      planFlagErrors.value = nextErrors;
    }
    let config = null;
    try {
      config = parseFlagConfigText(capturedConfigText);
    } catch {
      const msg = t("adminConsole.invalidFlagConfig");
      planFlagErrors.value = { ...planFlagErrors.value, [stateKey]: msg };
      return;
    }

    const res = await adminApi.put(`/admin-plan-feature-flags/${planCode}/`, {
      feature_flags: [
        {
          key,
          enabled: capturedEnabled,
          config,
        },
      ],
    });
    // heavy53-a: supersede any flags fetch already in flight — its stale
    // rows would overwrite the row this save just wrote.
    planFlagsFetchSeq++;
    planFlagsLoading.value = false;
    const updatedPlan = res?.data?.plan;
    if (updatedPlan && typeof updatedPlan === "object") {
      planFeatureRows.value = planFeatureRows.value.map((row) =>
        row.plan_code === updatedPlan.plan_code ? normalizePlanFeatureRow(updatedPlan) : row
      );
    } else {
      flag.configText = toConfigText(config);
    }
    // Mark this flag as clean now that it's saved
    const dk = new Set(planFlagDirtyKeys.value);
    dk.delete(`${planCode}:${key}`);
    planFlagDirtyKeys.value = dk;
    toast.show(t("adminConsole.planFeatureFlagSaved", { plan: planCode.toUpperCase(), key }), "success");
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.savePlanFeatureFlagFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    planFlagSaving.value = { ...planFlagSaving.value, [stateKey]: false };
  }
};

const fetchJobs = async () => {
  const seq = ++jobsFetchSeq;
  loading.value = true;
  error.value = null;
  try {
    const res = await adminApi.get("/provision-jobs/");
    if (seq !== jobsFetchSeq) return;
    jobs.value = Array.isArray(res.data) ? res.data : [];
    const totalHeader = res?.headers?.["x-total-count"];
    jobsTotal.value = totalHeader != null && totalHeader !== "" ? Number.parseInt(totalHeader, 10) || null : null;
    loadedAdminViews.value = { ...loadedAdminViews.value, monitoring: true };
  } catch (err) {
    if (seq !== jobsFetchSeq) return;
    error.value = parseApiError(err, t("adminConsole.loadJobsFailed"));
  } finally {
    if (seq === jobsFetchSeq) loading.value = false;
  }
};

// A2-47: retry a failed job by re-running the SAME provision path the lead card
// uses (PUT /lead-provision/{id}/). Idempotent-safe: provision_lead refuses an
// already-live lead (SUCCESS job exists -> 400) and a schema failure deletes the
// half-built tenant row, freeing the slug for the retry. No second endpoint.
const retryProvisioningJob = async (job) => {
  const leadId = job?.lead_id;
  if (!leadId) {
    toast.show(t("adminConsole.jobsRetryFailedNoLead"), "error");
    return;
  }
  await provision({ id: leadId, name: job.lead_name, email: "" });
  await fetchJobs();
};

const fetchUpgradeRequests = async () => {
  const seq = ++upgradeFetchSeq;
  upgradeLoading.value = true;
  try {
    const params = {};
    if (upgradeStatusFilter.value !== "all") params.status = upgradeStatusFilter.value;
    const res = await adminApi.get("/admin-tier-upgrade-requests/", { params });
    if (seq !== upgradeFetchSeq) return;
    upgradeRequests.value = Array.isArray(res.data) ? res.data : [];
    loadedAdminViews.value = { ...loadedAdminViews.value, operations: true };
  } catch (err) {
    if (seq !== upgradeFetchSeq) return;
    const msg = parseApiError(err, t("adminConsole.loadUpgradeRequestsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    if (seq === upgradeFetchSeq) upgradeLoading.value = false;
  }
};

const fetchAuditLogs = async (page = auditPage.value) => {
  const requestedPage = Number.isFinite(Number(page)) ? Math.max(1, Number.parseInt(page, 10)) : 1;
  const seq = ++auditFetchSeq;
  auditLoading.value = true;
  try {
    const auditParams = {
      page: requestedPage,
      page_size: auditPageSize.value,
    };
    if (auditActionFilter.value.trim()) auditParams.action = auditActionFilter.value.trim();
    if (auditTenantFilter.value.trim()) auditParams.tenant = auditTenantFilter.value.trim();
    if (auditSearch.value.trim()) auditParams.q = auditSearch.value.trim();
    const res = await adminApi.get("/admin-audit-logs/", {
      params: auditParams,
    });
    if (seq !== auditFetchSeq) return;
    const payload = res?.data;
    if (Array.isArray(payload)) {
      auditLogs.value = payload.slice(0, auditPageSize.value);
      auditPage.value = 1;
      auditTotal.value = payload.length;
      auditTotalPages.value = 1;
      auditHasNext.value = false;
      auditHasPrev.value = false;
      return;
    }

    auditLogs.value = Array.isArray(payload?.results) ? payload.results : [];
    const pagination = payload?.pagination || {};
    auditPage.value = Number.parseInt(pagination.page, 10) || requestedPage;
    auditTotal.value = Number.parseInt(pagination.total, 10) || 0;
    auditTotalPages.value = Number.parseInt(pagination.total_pages, 10) || 1;
    auditHasNext.value = Boolean(pagination.has_next);
    auditHasPrev.value = Boolean(pagination.has_prev);
    loadedAdminViews.value = { ...loadedAdminViews.value, monitoring: true };
  } catch (err) {
    if (seq !== auditFetchSeq) return;
    const msg = parseApiError(err, t("adminConsole.loadAuditLogsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    if (seq === auditFetchSeq) auditLoading.value = false;
  }
};

const changeAuditPage = async (nextPage) => {
  const page = Number.parseInt(nextPage, 10);
  if (!Number.isFinite(page) || page < 1 || page > auditTotalPages.value) return;
  await fetchAuditLogs(page);
};

const fetchLeads = async () => {
  const seq = ++leadsFetchSeq;
  leadsLoading.value = true;
  try {
    const leadParams = {};
    if (leadStatusFilter.value !== "actionable" && leadStatusFilter.value !== "all") {
      leadParams.status = leadStatusFilter.value;
    }
    const res = await adminApi.get("/leads/", { params: leadParams });
    if (seq !== leadsFetchSeq) return;
    leads.value = Array.isArray(res.data) ? res.data : [];
    previewGeneration++;
    previews.value = {};
    previewLoading.value = {};
    loadedAdminViews.value = { ...loadedAdminViews.value, operations: true };
  } catch (err) {
    if (seq !== leadsFetchSeq) return;
    const msg = parseApiError(err, t("adminConsole.loadLeadsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    if (seq === leadsFetchSeq) leadsLoading.value = false;
  }
};

const fetchTenants = async (page = tenantPage.value) => {
  const requestedPage = Number.isFinite(Number(page)) ? Math.max(1, Number.parseInt(page, 10)) : 1;
  if (tenantsRequestController) {
    tenantsRequestController.abort();
  }
  const controller = new AbortController();
  tenantsRequestController = controller;
  tenantsLoading.value = true;
  try {
    const res = await adminApi.get("/admin-tenants/", {
      signal: controller.signal,
      params: {
        page: requestedPage,
        page_size: tenantPageSize.value,
        ...(tenantSearch.value.trim() ? { q: tenantSearch.value.trim() } : {}),
        ...(tenantStatusFilter.value !== "all" ? { status: tenantStatusFilter.value } : {}),
      },
    });
    const payload = res?.data;
    if (Array.isArray(payload)) {
      tenants.value = payload;
      tenantPage.value = 1;
      tenantTotal.value = payload.length;
      tenantTotalPages.value = 1;
      tenantHasNext.value = false;
      tenantHasPrev.value = false;
      return;
    }
    tenants.value = Array.isArray(payload?.results) ? payload.results : [];
    const pagination = payload?.pagination || {};
    tenantPage.value = Number.parseInt(pagination.page, 10) || requestedPage;
    tenantTotal.value = Number.parseInt(pagination.total, 10) || 0;
    tenantTotalPages.value = Number.parseInt(pagination.total_pages, 10) || 1;
    tenantHasNext.value = Boolean(pagination.has_next);
    tenantHasPrev.value = Boolean(pagination.has_prev);
    loadedAdminViews.value = { ...loadedAdminViews.value, tenants: true };
  } catch (err) {
    if (err?.code === "ERR_CANCELED") return;
    const msg = parseApiError(err, t("adminConsole.loadTenantsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    if (tenantsRequestController === controller) {
      tenantsRequestController = null;
      tenantsLoading.value = false;
    }
  }
};

const changeTenantPage = async (nextPage) => {
  const page = Number.parseInt(nextPage, 10);
  if (!Number.isFinite(page) || page < 1 || page > tenantTotalPages.value) return;
  await fetchTenants(page);
};

const tenantTimelineDefaults = () => ({
  expanded: false,
  loaded: false,
  loading: false,
  items: [],
  page: 1,
  total: 0,
  totalPages: 1,
  hasNext: false,
  hasPrev: false,
});

const getTenantTimelineState = (tenantId) => {
  const key = String(tenantId || "");
  if (!key) return tenantTimelineDefaults();
  return tenantTimeline.value[key] || tenantTimelineDefaults();
};

const ensureTenantTimelineState = (tenantId) => {
  const key = String(tenantId || "");
  if (!key) return tenantTimelineDefaults();
  const existing = tenantTimeline.value[key];
  if (existing) return existing;
  const created = tenantTimelineDefaults();
  tenantTimeline.value = { ...tenantTimeline.value, [key]: created };
  return created;
};

const patchTenantTimelineState = (tenantId, patch) => {
  const key = String(tenantId || "");
  if (!key) return;
  const current = ensureTenantTimelineState(key);
  tenantTimeline.value = {
    ...tenantTimeline.value,
    [key]: {
      ...current,
      ...patch,
    },
  };
};

const tenantTimelineEntries = (tenantId) => getTenantTimelineState(tenantId).items || [];
const tenantTimelineLoading = (tenantId) => Boolean(getTenantTimelineState(tenantId).loading);
const tenantTimelineExpanded = (tenantId) => Boolean(getTenantTimelineState(tenantId).expanded);
const tenantTimelinePage = (tenantId) => getTenantTimelineState(tenantId).page || 1;
const tenantTimelineTotal = (tenantId) => getTenantTimelineState(tenantId).total || 0;
const tenantTimelineTotalPages = (tenantId) => getTenantTimelineState(tenantId).totalPages || 1;
const tenantTimelineHasNext = (tenantId) => Boolean(getTenantTimelineState(tenantId).hasNext);
const tenantTimelineHasPrev = (tenantId) => Boolean(getTenantTimelineState(tenantId).hasPrev);

const fetchTenantTimeline = async (tenantId, page = 1) => {
  const requestedPage = Number.isFinite(Number(page)) ? Math.max(1, Number.parseInt(page, 10)) : 1;
  const key = String(tenantId || "");
  tenantTimelineControllers.get(key)?.abort();
  const controller = new AbortController();
  tenantTimelineControllers.set(key, controller);
  patchTenantTimelineState(tenantId, { loading: true });
  try {
    const res = await adminApi.get(`/admin-tenants/${tenantId}/timeline/`, {
      signal: controller.signal,
      params: {
        page: requestedPage,
        page_size: 10,
      },
    });
    const payload = res?.data;
    if (Array.isArray(payload)) {
      patchTenantTimelineState(tenantId, {
        items: payload.slice(0, 10),
        page: 1,
        total: payload.length,
        totalPages: 1,
        hasNext: false,
        hasPrev: false,
        loaded: true,
      });
      return;
    }
    const pagination = payload?.pagination || {};
    patchTenantTimelineState(tenantId, {
      items: Array.isArray(payload?.results) ? payload.results : [],
      page: Number.parseInt(pagination.page, 10) || requestedPage,
      total: Number.parseInt(pagination.total, 10) || 0,
      totalPages: Number.parseInt(pagination.total_pages, 10) || 1,
      hasNext: Boolean(pagination.has_next),
      hasPrev: Boolean(pagination.has_prev),
      loaded: true,
    });
  } catch (err) {
    if (err?.code === "ERR_CANCELED") return;
    const msg = parseApiError(err, t("adminConsole.loadTenantHistoryFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    if (tenantTimelineControllers.get(key) === controller) {
      tenantTimelineControllers.delete(key);
      patchTenantTimelineState(tenantId, { loading: false });
    }
  }
};

const toggleTenantTimeline = async (tenant) => {
  const tenantId = tenant?.id;
  if (!tenantId) return;
  const state = ensureTenantTimelineState(tenantId);
  const nextExpanded = !state.expanded;
  patchTenantTimelineState(tenantId, { expanded: nextExpanded });
  if (nextExpanded && !state.loaded) {
    await fetchTenantTimeline(tenantId, 1);
  }
};

const changeTenantTimelinePage = async (tenantId, nextPage) => {
  const page = Number.parseInt(nextPage, 10);
  if (!Number.isFinite(page) || page < 1 || page > tenantTimelineTotalPages(tenantId)) return;
  await fetchTenantTimeline(tenantId, page);
};

const setTenantImportInputRef = (tenantId, element) => {
  const key = String(tenantId || "");
  if (!key) return;
  if (element) {
    tenantImportInputs.set(key, element);
    return;
  }
  tenantImportInputs.delete(key);
};

const openTenantImportPicker = (tenantId) => {
  const key = String(tenantId || "");
  const input = tenantImportInputs.get(key);
  if (!input) {
    toast.show(t("adminConsole.importInputNotReady"), "error");
    return;
  }
  input.click();
};

const readFileAsText = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error(t("adminConsole.unableToReadFile")));
    reader.readAsText(file);
  });

const saveJsonFile = (filename, payload) => {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(objectUrl);
};

const MAX_TENANT_IMPORT_FILE_BYTES = 2 * 1024 * 1024; // 2 MB — JSON.parse runs synchronously on the main thread (A2-51)

const exportTenantSettings = async (tenant) => {
  if (!tenant?.id || tenantExportLoading.value[tenant.id]) return;
  tenantExportLoading.value = { ...tenantExportLoading.value, [tenant.id]: true };
  try {
    const res = await adminApi.get(`/admin-tenants/${tenant.id}/settings-export/`);
    const payload = res?.data || {};
    const stamp = new Date().toISOString().replace(/[:.]/g, "-");
    const filename = `${tenant.slug || `tenant-${tenant.id}`}-settings-${stamp}.json`;
    saveJsonFile(filename, payload);
    toast.show(t("adminConsole.settingsExportDownloaded"), "success");
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.exportTenantSettingsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    tenantExportLoading.value = { ...tenantExportLoading.value, [tenant.id]: false };
  }
};

const handleTenantImportFile = async (tenant, event) => {
  const input = event?.target;
  const file = input?.files?.[0];
  if (!file || !tenant?.id) return;
  // heavy53-a: serialize the import flow — a second dry-run landing after
  // the first overwrote the review modal (apply would import the wrong
  // tenant's payload), and a pick during review/apply raced it too.
  if (dryRunReview.value || applyingImport.value || Object.values(tenantImportLoading.value).some(Boolean)) return;
  tenantImportLoading.value = { ...tenantImportLoading.value, [tenant.id]: true };
  try {
    if (file.size > MAX_TENANT_IMPORT_FILE_BYTES) {
      throw new Error(
        t("adminConsole.importFileTooLarge", { sizeMb: (file.size / (1024 * 1024)).toFixed(1), maxMb: 2 })
      );
    }
    const text = await readFileAsText(file);
    let parsed;
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new Error(t("adminConsole.invalidJsonFile"));
    }
    if (!parsed || typeof parsed !== "object") {
      throw new Error(t("adminConsole.importPayloadMustBeObject"));
    }

    const dryRunBody = Object.prototype.hasOwnProperty.call(parsed, "payload")
      ? { ...parsed, mode: "dry_run" }
      : { mode: "dry_run", payload: parsed };
    const dryRunRes = await adminApi.post(`/admin-tenants/${tenant.id}/settings-import/`, dryRunBody);
    const summary = dryRunRes?.data?.summary || {};
    const replaceBody = Object.prototype.hasOwnProperty.call(parsed, "payload")
      ? { ...parsed, mode: "replace" }
      : { mode: "replace", payload: parsed };
    // Show review modal instead of window.confirm
    dryRunReview.value = { tenant, summary, replaceBody };
  } catch (err) {
    const msg = parseApiError(err, err instanceof Error ? err.message : t("adminConsole.importTenantSettingsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    tenantImportLoading.value = { ...tenantImportLoading.value, [tenant.id]: false };
    if (input) input.value = "";
  }
};

const cancelDryRun = () => {
  if (applyingImport.value) return;
  dryRunReview.value = null;
  toast.show(t("adminConsole.dryRunCanceled"), "success");
};

const applyTenantImport = async () => {
  if (!dryRunReview.value || applyingImport.value) return;
  const { tenant, replaceBody } = dryRunReview.value;
  applyingImport.value = true;
  try {
    const res = await adminApi.post(`/admin-tenants/${tenant.id}/settings-import/`, replaceBody);
    const summary = res?.data?.summary || {};
    dryRunReview.value = null;
    toast.show(
      t("adminConsole.importComplete", {
        categories: summary.categories || 0,
        dishes: summary.dishes || 0,
        tables: summary.table_links || 0,
      }),
      "success"
    );
    await fetchTenants(tenantPage.value);
  } catch (err) {
    const msg = parseApiError(err, err instanceof Error ? err.message : t("adminConsole.importTenantSettingsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    applyingImport.value = false;
  }
};

// Lead pipeline status → i18n label (Lead.Status text choices). Colour is inline on the pill.
const LEAD_STATUS_LABELS = {
  new: "adminConsole.statusNew",
  contacted: "adminConsole.statusContacted",
  won: "adminConsole.statusWon",
  lost: "adminConsole.statusLost",
  no_show: "adminConsole.statusNoShow",
  paid: "adminConsole.statusPaid",
  provisioning: "adminConsole.statusProvisioning",
  live: "adminConsole.statusLive",
};
const leadStatusLabel = (status) => t(LEAD_STATUS_LABELS[status] || "adminConsole.statusNew");

// Tenant lifecycle status → i18n label (Tenant.LifecycleStatus). tenantLifecycleStatusClass keeps the colour.
const TENANT_LIFECYCLE_LABELS = {
  active: "adminConsole.statusActive",
  suspended: "adminConsole.statusSuspended",
  canceled: "adminConsole.statusCanceled",
};
const tenantLifecycleStatusLabel = (status) => t(TENANT_LIFECYCLE_LABELS[status] || "adminConsole.statusActive");

const tenantLifecycleStatusClass = (status) => {
  if (status === "active") return "bg-emerald-500/20 text-emerald-200";
  if (status === "suspended") return "bg-amber-500/20 text-amber-200";
  if (status === "canceled") return "bg-rose-500/20 text-rose-200";
  return "bg-slate-700/60 text-slate-300";
};

const _GRACE_PERIOD_MS = 7 * 24 * 60 * 60 * 1000;
const tenantGraceDaysRemaining = (tenant) => {
  if (!tenant.payment_overdue_since) return null;
  const deadline = new Date(new Date(tenant.payment_overdue_since).getTime() + _GRACE_PERIOD_MS);
  return Math.ceil((deadline - Date.now()) / (24 * 60 * 60 * 1000));
};

const applyTenantLifecycle = async (tenant, action) => {
  // heavy52-a: arm before the prompt/confirm — a double click opened two
  // dialogs and both PUT the lifecycle change.
  if (!tenant?.id || !action || tenantLifecycleLoading.value[tenant.id]) return;
  let reason = "";
  tenantLifecycleLoading.value = { ...tenantLifecycleLoading.value, [tenant.id]: true };
  try {
  if (action === "cancel") {
    const value = await prompt({
      title: t("adminConsole.cancellationReasonRequiredPrompt"),
      body: t("adminConsole.tenantCancelConfirmBody", { name: tenant.name || tenant.slug }),
      label: t("adminConsole.cancellationReasonRequired"),
      required: true,
      confirmLabel: t("adminConsole.tenantCancelConfirm"),
      danger: true,
    });
    if (value === null) return;
    reason = value;
  } else if (action === "suspend") {
    const value = await prompt({
      title: t("adminConsole.suspendReasonOptionalPrompt"),
      body: t("adminConsole.tenantSuspendConfirmBody", { name: tenant.name || tenant.slug }),
      confirmLabel: t("adminConsole.suspend"),
      danger: true,
    });
    if (value === null) return;
    reason = value;
  } else if (action === "reactivate") {
    // Reactivate has no reason prompt, but it's still a lifecycle change — confirm it
    // (mirrors the suspend/cancel gates) instead of firing on a single click.
    const ok = await confirm({
      title: t("adminConsole.tenantReactivateConfirmTitle", { name: tenant.name || tenant.slug }),
      body: t("adminConsole.tenantReactivateConfirmBody", { name: tenant.name || tenant.slug }),
      confirmLabel: t("adminConsole.reactivate"),
    });
    if (!ok) return;
  }

    const res = await adminApi.put(`/admin-tenants/${tenant.id}/lifecycle/`, {
      action,
      reason,
    });
    const msg = res?.data?.detail || t("adminConsole.tenantActionDone", { action });
    toast.show(msg, "success");
    await fetchTenants(tenantPage.value);
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.updateTenantLifecycleFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    tenantLifecycleLoading.value = { ...tenantLifecycleLoading.value, [tenant.id]: false };
  }
};

const fetchReservationAlerts = async () => {
  const seq = ++alertsFetchSeq;
  alertsLoading.value = true;
  try {
    const res = await adminApi.get("/admin-reservation-alerts/", {
      params: { state: alertState.value, limit: ALERT_FETCH_LIMIT },
    });
    if (seq !== alertsFetchSeq) return;
    const payload = res?.data || {};
    reservationAlerts.value = Array.isArray(payload.results) ? payload.results : [];
    alertCounts.value = {
      ...alertCounts.value,
      ...(payload.counts || {}),
    };
    alertThresholds.value = {
      ...alertThresholds.value,
      ...(payload.thresholds || {}),
    };
    loadedAdminViews.value = { ...loadedAdminViews.value, monitoring: true };
  } catch (err) {
    if (seq !== alertsFetchSeq) return;
    const msg = parseApiError(err, t("adminConsole.loadReservationAlertsFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    if (seq === alertsFetchSeq) alertsLoading.value = false;
  }
};

const setAlertState = async (state) => {
  if (!["all", "overdue", "due_soon"].includes(state)) return;
  if (alertState.value === state) return;
  alertState.value = state;
  alertPage.value = 1;
  await fetchReservationAlerts();
};

const previewFor = (leadId) => previews.value[leadId] || null;

const checkPreview = async (lead, showToast = true) => {
  if (previewLoading.value[lead.id]) return;
  const generation = previewGeneration;
  previewLoading.value = { ...previewLoading.value, [lead.id]: true };
  try {
    const resolvedSuffix = normalizeSuffix(domainSuffix.value);
    const params = {};
    if (resolvedSuffix) {
      params.domain_suffix = resolvedSuffix;
    }
    const res = await adminApi.get(`/lead-provision-preview/${lead.id}/`, { params });
    if (generation !== previewGeneration) return; // suffix/refetch moved on
    previews.value = { ...previews.value, [lead.id]: res.data };
    if (showToast) {
      if (res.data?.collision) {
        toast.show(t("adminConsole.collisionDetectedProvision", { slug: res.data.resolved_slug }), "error");
      } else {
        toast.show(t("adminConsole.slugDomainAvailable"), "success");
      }
    }
  } catch (err) {
    if (showToast && generation === previewGeneration) {
      toast.show(parseApiError(err, t("adminConsole.previewCheckFailed")), "error");
    }
  } finally {
    if (generation === previewGeneration) {
      previewLoading.value = { ...previewLoading.value, [lead.id]: false };
    }
  }
};

const provision = async (lead) => {
  // A2-12: provisioning creates a tenant + domain + owner + subscription on one
  // click — every sibling destructive action confirms first, so this does too.
  // The confirm names the lead and the resolved domain (falling back to the
  // lead name/email when no preview was run yet).
  // heavy53-a: arm before the confirm — a double click opened two dialogs
  // and both PUT; preview/suffix captured so the payload matches the
  // domain the confirm named.
  if (provLoading.value[lead.id]) return;
  const preview = previewFor(lead.id);
  const resolvedSuffix = normalizeSuffix(domainSuffix.value);
  provLoading.value = { ...provLoading.value, [lead.id]: true };
  try {
  const okProvision = await confirm({
    title: t("adminConsole.provisionConfirmTitle"),
    body: t("adminConsole.provisionConfirmBody", {
      lead: lead.name || lead.email,
      domain: preview?.resolved_domain || lead.name || lead.email,
    }),
    confirmLabel: t("adminConsole.provision"),
    danger: true,
  });
  if (!okProvision) return;
    const payload = {
      requested_slug: preview?.input_slug || undefined,
    };
    if (resolvedSuffix) {
      payload.domain_suffix = resolvedSuffix;
    }
    const provisionSeq = ++lastProvisionSeq;
    const res = await adminApi.put(`/lead-provision/${lead.id}/`, payload);
    const data = res.data || {};
    toast.show(t("adminConsole.provisionedLead", { lead: lead.name || lead.email }), "success");
    // display quick info for copy/paste (heavy53-a: only the latest-started
    // provision/resend/package may write the package on screen)
    if (provisionSeq === lastProvisionSeq) {
    lastProvision.value = {
      tenant_url: data.tenant_url,
      workspace_url: data.workspace_url,
      onboarding_url: data.onboarding_url,
      signin_url: data.signin_url,
      admin_url: data.admin_url,
      django_admin_url: data.django_admin_url,
      activation_url: data.activation_url,
      public_menu_url: data.public_menu_url,
      activation_token: data.activation_token,
      tenant: data.tenant,
      owner_next_steps: Array.isArray(data.owner_next_steps) ? data.owner_next_steps : [],
      whatsapp_link: data.whatsapp_link,
      whatsapp_message_template: data.whatsapp_message_template,
    };
    stampLastProvision();
    }
    await fetchLeads(); // A2-38: the card keeps its old status/buttons until the list refetches
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.provisionFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    provLoading.value = { ...provLoading.value, [lead.id]: false };
  }
};

const resendActivation = async (lead) => {
  if (resendLoading.value[lead.id]) return;
  resendLoading.value = { ...resendLoading.value, [lead.id]: true };
  try {
    const resendSeq = ++lastProvisionSeq;
    const res = await adminApi.post(`/lead-resend-activation/${lead.id}/`);
    const data = res.data || {};
    toast.show(t("adminConsole.activationResent", { lead: lead.name || lead.email }), "success");
    if (resendSeq === lastProvisionSeq) {
    lastProvision.value = {
      tenant_url: data.tenant_url,
      workspace_url: data.workspace_url,
      onboarding_url: data.onboarding_url,
      signin_url: data.signin_url,
      admin_url: data.admin_url,
      django_admin_url: data.django_admin_url,
      activation_url: data.activation_url,
      public_menu_url: data.public_menu_url,
      activation_token: data.activation_token,
      tenant: data.tenant,
      owner_next_steps: Array.isArray(data.owner_next_steps) ? data.owner_next_steps : [],
      whatsapp_link: data.whatsapp_link,
      whatsapp_message_template: data.whatsapp_message_template,
    };
    stampLastProvision();
    }
    await fetchLeads(); // A2-38: same staleness as provision — refresh the row
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.resendFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    resendLoading.value = { ...resendLoading.value, [lead.id]: false };
  }
};

const loadOnboardingPackage = async (lead, refreshToken = false) => {
  if (packageLoading.value[lead.id]) return;
  packageLoading.value = { ...packageLoading.value, [lead.id]: true };
  try {
    const packageSeq = ++lastProvisionSeq;
    const res = await adminApi.get(`/lead-onboarding-package/${lead.id}/`, {
      params: { refresh_token: refreshToken ? "1" : "0" },
    });
    const data = res.data || {};
    if (packageSeq === lastProvisionSeq) {
    lastProvision.value = {
      tenant: data.tenant,
      tenant_url: data.tenant_url,
      workspace_url: data.workspace_url,
      onboarding_url: data.onboarding_url,
      signin_url: data.signin_url,
      admin_url: data.admin_url,
      django_admin_url: data.django_admin_url,
      activation_url: data.activation_url,
      public_menu_url: data.public_menu_url,
      activation_token: data.activation_token,
      owner_next_steps: Array.isArray(data.owner_next_steps) ? data.owner_next_steps : [],
      whatsapp_link: data.whatsapp_link,
      whatsapp_message_template: data.whatsapp_message_template,
    };
    stampLastProvision();
    }
    toast.show(t("adminConsole.packageLoaded", { lead: lead.name || lead.email }), "success");
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.loadOnboardingPackageFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    packageLoading.value = { ...packageLoading.value, [lead.id]: false };
  }
};

const removeLead = async (lead) => {
  // heavy53-a: arm before the confirm — a double click opened two dialogs
  // and both DELETE.
  if (removeLoading.value[lead.id]) return;
  removeLoading.value = { ...removeLoading.value, [lead.id]: true };
  try {
  const ok = await confirm({
    title: t("adminConsole.archiveLeadConfirm", { name: lead.name || lead.email }),
    body: t("confirmModal.defaultBody"),
    confirmLabel: t("adminConsole.archive"),
  });
  if (!ok) return;
    await adminApi.delete(`/leads/${lead.id}/`);
    // heavy53-a: supersede any leads fetch already in flight — its stale
    // list would resurrect the archived lead.
    leadsFetchSeq++;
    leadsLoading.value = false;
    leads.value = leads.value.filter((l) => l.id !== lead.id);
    const nextPreviews = { ...previews.value };
    delete nextPreviews[lead.id];
    previews.value = nextPreviews;
    toast.show(t("adminConsole.archivedLead", { lead: lead.name || lead.email }), "success");
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.archiveLeadFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    removeLoading.value = { ...removeLoading.value, [lead.id]: false };
  }
};

const decideUpgradeRequest = async (requestItem, decision) => {
  // heavy53-a: arm before the prompts — a double click opened two prompt
  // chains and both PUT the decision (approve vs reject could race).
  if (decisionLoading.value[requestItem.id]) return;
  decisionLoading.value = { ...decisionLoading.value, [requestItem.id]: true };
  try {
  let adminNote;
  let invoiceAmount;
  let paymentReference = requestItem.payment_reference || "";
  if (decision === "approve") {
    const ref = await prompt({
      title: t("adminConsole.paymentReferenceOptionalPrompt"),
      initialValue: paymentReference,
      confirmLabel: t("adminConsole.upgradeApproved"),
      danger: false,
    });
    if (ref === null) return;
    paymentReference = ref;
    const note = await prompt({
      title: t("adminConsole.internalAdminNoteOptionalPrompt"),
      confirmLabel: t("adminConsole.upgradeApproved"),
      danger: false,
    });
    if (note === null) return;
    adminNote = note;
    // Prefilled with the live proration quote (arrears base + prorated
    // difference) serialized on the pending request -- the exact total
    // approval requires today, never discovered via a refusal toast.
    const quote = requestItem.proration_quote || null;
    const amountRaw = await prompt({
      title: quote
        ? t("adminConsole.invoiceAmountQuotePrompt", {
            amount: quote.amount,
            currency: quote.currency,
            base: quote.base_amount_due,
            prorated: quote.prorated_amount,
          })
        : t("adminConsole.invoiceAmountOptionalPrompt"),
      initialValue: quote ? String(quote.amount) : "",
      confirmLabel: t("adminConsole.upgradeApproved"),
      danger: false,
    });
    if (amountRaw === null) return;
    const amountText = String(amountRaw).trim();
    if (amountText !== "") {
      const amountValue = Number(amountText);
      if (!Number.isFinite(amountValue) || amountValue < 0) {
        toast.show(t("adminConsole.invalidInvoiceAmount"), "error");
        return;
      }
      invoiceAmount = amountValue;
    }
  } else {
    const note = await prompt({
      title: t("adminConsole.reasonForRejectionOptionalPrompt"),
      confirmLabel: t("adminConsole.upgradeRejected"),
      danger: true,
    });
    if (note === null) return;
    adminNote = note;
  }

    const res = await adminApi.put(`/admin-tier-upgrade-requests/${requestItem.id}/decision/`, {
      decision,
      admin_note: adminNote,
      payment_reference: paymentReference,
      ...(invoiceAmount !== undefined ? { invoice_amount: invoiceAmount } : {}),
    });
    const detail = res?.data?.detail || (decision === "approve" ? t("adminConsole.upgradeApproved") : t("adminConsole.upgradeRejected"));
    toast.show(detail, "success");
    await fetchUpgradeRequests();
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.processUpgradeFailed"));
    error.value = msg;
    toast.show(msg, "error");
  } finally {
    decisionLoading.value = { ...decisionLoading.value, [requestItem.id]: false };
  }
};

const formatAuditMetadata = (meta) => {
  if (!meta || typeof meta !== "object") return "-";
  try {
    return Object.entries(meta)
      .map(([key, value]) => `${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`)
      .join("\n");
  } catch {
    return "-";
  }
};

const formatAuditAction = (action) => {
  const raw = String(action || "").trim();
  if (!raw) return t("adminConsole.defaultActionLabel");
  return raw
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
};

// Tier-upgrade-request payment method → i18n label (validated set: cash, bank_transfer, other).
const PAYMENT_METHOD_LABELS = {
  cash: "adminConsole.paymentMethodCash",
  bank_transfer: "adminConsole.paymentMethodBankTransfer",
  other: "adminConsole.paymentMethodOther",
};
const paymentMethodLabel = (method) =>
  t(PAYMENT_METHOD_LABELS[String(method || "").trim().toLowerCase()] || "adminConsole.paymentMethodOther");

const formatDate = (value) => {
  if (!value) return "-";
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value));
  } catch {
    return String(value);
  }
};

const ownerReservationUrl = (lead) => {
  const slug = String(lead?.tenant_slug || "").trim();
  if (!slug || typeof window === "undefined") return "";
  const protocol = window.location.protocol === "https:" ? "https" : "http";
  const hostname = window.location.hostname;
  if (hostname === "localhost" || hostname.endsWith(".localhost")) {
    return `${protocol}://${slug}.localhost:5173/owner/reservations`;
  }
  const hostParts = hostname.split(".");
  if (hostParts.length >= 2) {
    const baseDomain = hostParts.slice(-2).join(".");
    return `${protocol}://${slug}.${baseDomain}/owner/reservations`;
  }
  return `${protocol}://${hostname}/owner/reservations`;
};

const slaBadgeClass = (state) => {
  if (state === "overdue") return "bg-rose-500/20 text-rose-200";
  if (state === "due_soon") return "bg-amber-500/20 text-amber-200";
  if (state === "on_track") return "bg-emerald-500/20 text-emerald-200";
  return "bg-slate-700/60 text-slate-300";
};

const slaLabel = (lead) => {
  const state = String(lead?.sla_state || "");
  if (state === "overdue") {
    const minutes = Number(lead?.sla_minutes_overdue || 0);
    return minutes > 0 ? t("adminConsole.overdueMinutes", { minutes }) : t("adminConsole.overdue");
  }
  if (state === "due_soon") return t("adminConsole.dueSoon");
  if (state === "on_track") return t("adminConsole.onTrack");
  return t("adminConsole.sla");
};

// Tier-upgrade-request status → i18n label (TierUpgradeRequest.Status). upgradeStatusClass keeps the colour.
const UPGRADE_STATUS_LABELS = {
  pending: "adminConsole.statusPending",
  approved: "adminConsole.statusApproved",
  rejected: "adminConsole.statusRejected",
  canceled: "adminConsole.statusCanceled",
};
const upgradeStatusLabel = (status) => t(UPGRADE_STATUS_LABELS[status] || "adminConsole.statusPending");

const upgradeStatusClass = (status) => {
  if (status === "approved") return "bg-emerald-600/30 text-emerald-200";
  if (status === "rejected") return "bg-rose-500/20 text-rose-200";
  if (status === "canceled") return "bg-slate-600/40 text-slate-300";
  return "bg-amber-500/30 text-amber-200";
};

const refreshCurrentView = async () => {
  if (activeAdminView.value === "operations") {
    await Promise.all([fetchLeads(), fetchUpgradeRequests()]);
    return;
  }
  if (activeAdminView.value === "tenants") {
    await fetchTenants(tenantPage.value);
    return;
  }
  if (activeAdminView.value === "monitoring") {
    // A2-50: refresh the collapsed panels' data anyway — with every panel
    // collapsed the old code fetched nothing and the button looked dead.
    await Promise.all([fetchReservationAlerts(), fetchJobs(), fetchAuditLogs(auditPage.value)]);
    return;
  }
  if (activeAdminView.value === "plans") {
    await fetchPlanFeatureFlags();
  }
};

const selectAdminView = async (view) => {
  activeAdminView.value = view;
  error.value = null; // don't carry a stale error from another view into this one
  if (loadedAdminViews.value[view]) return;
  if (view === "operations") {
    await Promise.all([fetchLeads(), fetchUpgradeRequests()]);
    return;
  }
  if (view === "tenants") {
    await fetchTenants(tenantPage.value);
    return;
  }
  if (view === "plans") {
    await fetchPlanFeatureFlags();
    return;
  }
  if (view === "monitoring") {
    // Open + load the alerts panel and prefetch jobs/audit so the tab is never
    // an empty dead view; the jobs/audit panels then show data when expanded.
    adminPanels.value.alerts = true;
    await Promise.all([fetchReservationAlerts(), fetchJobs(), fetchAuditLogs()]);
  }
};

// ── Live orders support modal (read-only) ──────────────────────────────────
// Data-fetching + open/close state stay here; the modal itself (cards/table,
// focus trap, liveOrderStatusClass/formatAge display helpers) lives in
// AdminConsoleLiveOrdersModal.vue.
const liveOrdersModal = ref({ open: false, tenant: null, loading: false, error: null });
const liveOrders = ref([]);
const liveOrdersCount = ref(0);
const liveOrdersCapped = ref(false);
const LIVE_ORDERS_POLL_MS = 30000; // A2-46: "live" modal polls while open
let liveOrdersPollTimer = null;
const stopLiveOrdersPolling = () => {
  if (liveOrdersPollTimer) {
    clearInterval(liveOrdersPollTimer);
    liveOrdersPollTimer = null;
  }
};
const startLiveOrdersPolling = () => {
  stopLiveOrdersPolling();
  liveOrdersPollTimer = setInterval(() => {
    if (liveOrdersModal.value.open) reloadLiveOrders();
  }, LIVE_ORDERS_POLL_MS);
};

const fetchLiveOrders = async (tenantId) => {
  const seq = ++liveOrdersFetchSeq;
  liveOrdersModal.value.loading = true;
  liveOrdersModal.value.error = null;
  try {
    const res = await adminApi.get(`/admin/tenants/${tenantId}/live-orders/`);
    if (seq !== liveOrdersFetchSeq) return;
    const payload = res?.data || {};
    liveOrders.value = Array.isArray(payload.results) ? payload.results : [];
    liveOrdersCount.value = Number.parseInt(payload.active_order_count, 10) || liveOrders.value.length;
    liveOrdersCapped.value = payload.capped === true || liveOrdersCount.value > liveOrders.value.length;
  } catch (err) {
    if (seq !== liveOrdersFetchSeq) return;
    liveOrders.value = [];
    liveOrdersCount.value = 0;
    liveOrdersCapped.value = false;
    liveOrdersModal.value.error = parseApiError(err, t("adminConsole.liveOrders.loadFailed"));
  } finally {
    if (seq === liveOrdersFetchSeq) liveOrdersModal.value.loading = false;
  }
};

const openLiveOrdersModal = async (tenant) => {
  if (!tenant?.id) return;
  liveOrdersModal.value = { open: true, tenant, loading: true, error: null };
  liveOrders.value = [];
  liveOrdersCount.value = 0;
  await fetchLiveOrders(tenant.id);
  // heavy52-a: only poll if this tenant's modal is still the open one.
  if (liveOrdersModal.value.open && liveOrdersModal.value.tenant?.id === tenant.id) {
    startLiveOrdersPolling();
  }
};

const reloadLiveOrders = async () => {
  const tenantId = liveOrdersModal.value.tenant?.id;
  if (!tenantId || liveOrdersModal.value.loading) return;
  await fetchLiveOrders(tenantId);
};

const closeLiveOrdersModal = () => {
  liveOrdersFetchSeq++; // invalidate any in-flight fetch
  stopLiveOrdersPolling();
  liveOrdersModal.value.open = false;
  liveOrdersModal.value.loading = false;
};
// ──────────────────────────────────────────────────────────────────────────

// ── Delivery pricing modal ─────────────────────────────────────────────────
const deliveryModal = ref({ open: false, tenant: null, loading: false, saving: false });
const deliveryFormError = ref("");
const deliveryFormErrorField = ref(""); // heavy32-A: field the error belongs to
const deliveryFormSnapshot = ref(""); // JSON of the loaded pricing (A2-45 dirty-check)
const isDeliveryFormDirty = computed(
  () => deliveryFormSnapshot.value !== "" && JSON.stringify(deliveryForm.value) !== deliveryFormSnapshot.value
);
const deliveryForm = ref({
  delivery_fee: 0,
  delivery_base_fee: 0,
  delivery_per_km: 0,
  delivery_free_over: 0,
  delivery_minimum_order: 0,
  delivery_radius_km_raw: "",
  delivery_zone_description: "",
  delivery_commission_pct: 0,
  // D-11: the form holds PERCENT (0-100) like delivery_commission_pct; the
  // backend stores marketplace_commission_pct as a FRACTION (0-1) — the
  // load/save sites convert (x100 / /100). Whole percents survive the
  // backend's 0.01 quantize exactly; fractional percents are rounded by it.
  marketplace_commission_pct: 0,
  platform_delivery_enabled: false,
});

// (The delivery modal's a11y focus trap now lives inside AdminConsoleDeliveryPricingDrawer.)

const openDeliveryModal = async (tenant) => {
  // heavy52-a: switching tenant mid-save let the save completion close
  // (or error into) the newly opened tenant's drawer.
  if (deliveryModal.value.saving || deliveryCloseConfirming) return;
  const seq = ++deliveryFetchSeq;
  deliveryModal.value = { open: true, tenant, loading: true, saving: false };
  deliveryFormError.value = "";
  deliveryFormErrorField.value = "";
  deliveryForm.value = {
    delivery_fee: 0,
    delivery_base_fee: 0,
    delivery_per_km: 0,
    delivery_free_over: 0,
    delivery_minimum_order: 0,
    delivery_radius_km_raw: "",
    delivery_zone_description: "",
    delivery_commission_pct: 0,
    // D-11: reset with the rest so the drawer input never binds undefined
    // while the GET is in flight (the load assignment below overwrites it).
    marketplace_commission_pct: 0,
    platform_delivery_enabled: false,
  };
  try {
    const res = await adminApi.get(`/admin-tenants/${tenant.id}/delivery/`);
    if (seq !== deliveryFetchSeq) return;
    const d = res.data.delivery;
    deliveryForm.value = {
      delivery_fee: Number(d.delivery_fee ?? 0),
      delivery_base_fee: Number(d.delivery_base_fee ?? 0),
      delivery_per_km: Number(d.delivery_per_km ?? 0),
      delivery_free_over: Number(d.delivery_free_over ?? 0),
      delivery_minimum_order: Number(d.delivery_minimum_order ?? 0),
      delivery_radius_km_raw: d.delivery_radius_km != null ? String(d.delivery_radius_km) : "",
      delivery_zone_description: d.delivery_zone_description ?? "",
      delivery_commission_pct: Number(d.delivery_commission_pct ?? 0),
      // GET returns the stored fraction ("0.10") — show it as percent.
      marketplace_commission_pct: Math.round(Number(d.marketplace_commission_pct ?? 0) * 10000) / 100,
      platform_delivery_enabled: !!d.platform_delivery_enabled,
    };
    deliveryFormSnapshot.value = JSON.stringify(deliveryForm.value);
  } catch {
    if (seq !== deliveryFetchSeq) return;
    toast.show(t("adminConsole.delivery.loadFailed"), "error");
    deliveryModal.value.open = false;
    return;
  } finally {
    if (seq === deliveryFetchSeq) deliveryModal.value.loading = false;
  }
};

const closeDeliveryModal = async () => {
  // heavy53-a: one discard confirm at a time — a double-click opened two,
  // and opening another tenant mid-confirm let this close land on the new
  // tenant's drawer (openDeliveryModal blocks while confirming).
  if (deliveryModal.value.saving || deliveryCloseConfirming) return;
  const tenantId = deliveryModal.value.tenant?.id;
  if (!deliveryModal.value.loading && isDeliveryFormDirty.value) {
    deliveryCloseConfirming = true;
    let ok;
    try {
      ok = await confirm({
        title: t("adminConsole.delivery.discardTitle"),
        body: t("adminConsole.delivery.discardBody", { tenant: deliveryModal.value.tenant?.name || "" }),
        confirmLabel: t("adminConsole.delivery.discardConfirm"),
        danger: true,
      });
    } finally {
      deliveryCloseConfirming = false;
    }
    if (!ok) return;
    if (deliveryModal.value.saving) return; // save started during the confirm
    if (deliveryModal.value.tenant?.id !== tenantId) return;
  }
  deliveryFetchSeq++; // invalidate any in-flight load
  deliveryModal.value.open = false;
  deliveryModal.value.loading = false;
};

// Clamps out-of-range delivery pricing fields before they ever reach the API.
// Commission is bounded 0-100; monetary fields must be >= 0 (a pasted negative
// or absurd value is rejected rather than silently sent through).
const validateDeliveryForm = (f) => {
  const nonNegativeFields = [
    ["delivery_fee", "adminConsole.delivery.fee"],
    ["delivery_base_fee", "adminConsole.delivery.baseFee"],
    ["delivery_per_km", "adminConsole.delivery.perKm"],
    ["delivery_free_over", "adminConsole.delivery.freeOver"],
    ["delivery_minimum_order", "adminConsole.delivery.minimumOrder"],
  ];
  for (const [field, labelKey] of nonNegativeFields) {
    const value = f[field];
    if (value === "" || value === null || value === undefined || Number.isNaN(Number(value)) || Number(value) < 0) {
      return { field, message: t("adminConsole.delivery.invalidValue", { field: t(labelKey) }) };
    }
  }
  const commission = Number(f.delivery_commission_pct);
  if (Number.isNaN(commission) || commission < 0 || commission > 100) {
    return { field: "delivery_commission_pct", message: t("adminConsole.delivery.invalidValue", { field: t("adminConsole.delivery.commissionPct") }) };
  }
  // D-11: marketplace take-rate, same 0-100 percent range as delivery commission.
  const marketplaceRate = Number(f.marketplace_commission_pct);
  if (Number.isNaN(marketplaceRate) || marketplaceRate < 0 || marketplaceRate > 100) {
    return { field: "marketplace_commission_pct", message: t("adminConsole.delivery.invalidValue", { field: t("adminConsole.delivery.marketplaceRate") }) };
  }
  if (f.delivery_radius_km_raw !== "" && f.delivery_radius_km_raw !== null) {
    const radius = Number(f.delivery_radius_km_raw);
    if (Number.isNaN(radius) || radius < 0) {
      return { field: "delivery_radius_km_raw", message: t("adminConsole.delivery.invalidValue", { field: t("adminConsole.delivery.radiusKm") }) };
    }
  }
  return null;
};

const saveDeliveryPricing = async () => {
  if (deliveryModal.value.saving) return;
  const f = deliveryForm.value;
  const validationError = validateDeliveryForm(f);
  if (validationError) {
    // Heavy32-A: associate the banner with the invalid field.
    deliveryFormErrorField.value = validationError.field;
    deliveryFormError.value = validationError.message;
    return;
  }
  deliveryFormError.value = "";
  deliveryFormErrorField.value = "";
  deliveryModal.value.saving = true;
  const tenantId = deliveryModal.value.tenant.id;
  const payload = {
    delivery_fee: f.delivery_fee,
    delivery_base_fee: f.delivery_base_fee,
    delivery_per_km: f.delivery_per_km,
    delivery_free_over: f.delivery_free_over,
    delivery_minimum_order: f.delivery_minimum_order,
    delivery_radius_km: f.delivery_radius_km_raw !== "" && f.delivery_radius_km_raw !== null
      ? Number(f.delivery_radius_km_raw)
      : null,
    delivery_zone_description: f.delivery_zone_description,
    delivery_commission_pct: f.delivery_commission_pct,
    // Form holds percent; the API takes the 0-1 fraction (D-11).
    marketplace_commission_pct: f.marketplace_commission_pct / 100,
    platform_delivery_enabled: f.platform_delivery_enabled,
  };
  try {
    await adminApi.patch(`/admin-tenants/${tenantId}/delivery/`, payload);
    toast.show(t("adminConsole.delivery.saved"), "success");
    if (deliveryModal.value.tenant?.id === tenantId) deliveryModal.value.open = false;
  } catch (err) {
    const msg = parseApiError(err, t("adminConsole.delivery.saveFailed"));
    if (deliveryModal.value.tenant?.id === tenantId) deliveryFormError.value = msg;
    toast.show(msg, "error");
  } finally {
    deliveryModal.value.saving = false;
  }
};
// ──────────────────────────────────────────────────────────────────────────

onBeforeUnmount(() => {
  stopLiveOrdersPolling();
  if (lastProvisionClearTimer) clearTimeout(lastProvisionClearTimer);
});

onMounted(() => {
  selectAdminView("operations");
});

watch(domainSuffix, () => {
  previewGeneration++;
  previews.value = {};
  previewLoading.value = {};
});

// Lazy-load monitoring panels the first time they are expanded (the Show buttons
// only toggle visibility), so a manually opened panel never shows a false-empty state.
watch(() => adminPanels.value.jobs, (open) => { if (open && !jobs.value.length) fetchJobs(); });
watch(() => adminPanels.value.audit, (open) => { if (open && !auditLogs.value.length) fetchAuditLogs(auditPage.value); });
watch(() => adminPanels.value.alerts, (open) => { if (open && !reservationAlerts.value.length) fetchReservationAlerts(); });

// A2-37: a new search starts from page 1.
watch(leadSearch, () => {
  leadPage.value = 1;
});

// Re-query immediately when a page-size dropdown changes (reset to page 1).
watch(tenantPageSize, () => fetchTenants(1));
watch(auditPageSize, () => fetchAuditLogs(1));

</script>

