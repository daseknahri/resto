<template>
  <div class="space-y-4 pb-6">
    <!-- Page header -->
    <header class="ui-hero-ribbon ui-reveal px-4 py-3.5 md:px-5 md:py-4">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="min-w-0 space-y-0.5">
          <p class="ui-kicker">{{ t('ownerPromotions.kicker') }}</p>
          <h1 class="ui-display text-xl font-bold tracking-tight text-white sm:text-2xl leading-tight">{{ t('ownerPromotions.title') }}</h1>
          <p class="ui-subtle text-xs">{{ t('ownerPromotions.subtitle') }}</p>
        </div>
        <div class="mt-1 flex shrink-0 items-center gap-2">
          <svg v-if="updating" class="h-4 w-4 animate-spin text-slate-500" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
            <path d="M13.5 8a5.5 5.5 0 1 1-1.1-3.3M13.5 2v3.5H10"/>
          </svg>
          <span class="sr-only" aria-live="polite" aria-atomic="true">{{ updating ? t('common.updating') : '' }}</span>
          <button class="ui-btn-primary ui-press" @click="openCreate">{{ t('ownerPromotions.newPromotion') }}</button>
        </div>
      </div>
    </header>

    <!-- Loading: skeleton cards -->
    <div v-if="loading" class="space-y-3" aria-busy="true">
      <div v-for="i in 3" :key="i" class="ui-panel animate-pulse p-4">
        <div class="flex items-start justify-between gap-4">
          <div class="flex-1 space-y-2.5">
            <div class="flex items-center gap-2">
              <div class="h-4 w-36 rounded-full bg-slate-700/60" />
              <div class="h-5 w-16 rounded-full bg-slate-800/60" />
            </div>
            <div class="h-3 w-28 rounded bg-slate-800/50" />
            <div class="h-3 w-52 rounded bg-slate-800/40" />
            <div class="h-3 w-40 rounded bg-slate-800/30" />
          </div>
          <div class="flex shrink-0 gap-2">
            <div class="h-7 w-14 rounded-lg bg-slate-800/60" />
            <div class="h-7 w-16 rounded-lg bg-slate-800/50" />
          </div>
        </div>
      </div>
    </div>

    <!-- Error -->
    <div v-else-if="fetchError" class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3" role="alert">
      <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
        <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
      </svg>
      <p class="flex-1 text-sm text-red-300">{{ t('ownerPromotions.fetchError') }}</p>
      <button
        class="shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10"
        @click="fetchPromotions"
      >{{ t('ownerPromotions.retry') }}</button>
    </div>

    <!-- Empty -->
    <OwnerPromotionsEmptyState v-else-if="!promotions.length" @create="openCreate" />

    <!-- List -->
    <div v-else class="space-y-2">
      <OwnerPromotionCard
        v-for="(promo, index) in promotions"
        :key="promo.id"
        :promo="promo"
        :index="index"
        :promo-label="promoLabel"
        :toggling="togglingId === promo.id"
        :deleting="deletingId === promo.id"
        @toggle="togglePromoActive"
        @clone="clonePromo"
        @edit="openEdit"
        @delete="deletePromo"
      />
    </div>

    <!-- Platform flash sales opt-in ─────────────────────────────────────── -->
    <section v-if="flashSalesLoaded && (flashSales.length || flashSalesError)" class="space-y-2 pb-2">
      <div class="px-1 flex items-center gap-2">
        <p class="ui-kicker">⚡ {{ t('ownerPromotions.flashKicker') }}</p>
      </div>
      <!-- Fetch error -->
      <div v-if="flashSalesError" class="flex items-center gap-2 rounded-xl border border-amber-500/30 bg-amber-500/8 px-4 py-2.5 text-xs text-amber-300">
        <span class="flex-1">{{ t('ownerPromotions.flashFetchError') }}</span>
        <button
          type="button"
          class="shrink-0 rounded-lg border border-amber-500/40 px-2.5 py-1 text-[11px] font-semibold text-amber-300 transition hover:bg-amber-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
          @click="fetchFlashSales"
        >{{ t('ownerPromotions.retry') }}</button>
      </div>
      <!-- Sale cards -->
      <OwnerFlashSaleOptInCard
        v-for="(fs, index) in flashSales"
        :key="fs.id"
        :sale="fs"
        :index="index"
        :fmt-flash-date="fmtFlashDate"
        :busy="flashBusyId === fs.id"
        @toggle="toggleFlashOptIn"
      />
    </section>

    <!-- ── Happy Hours section ─────────────────────────────────────────────── -->
    <section class="space-y-2 pb-2">
      <div class="px-1 flex items-center justify-between gap-3">
        <p class="ui-kicker">{{ t('happyHour.kicker') }}</p>
        <button
          class="ui-btn-outline ui-press shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold"
          :disabled="hhRules.length >= 8"
          @click="openCreateHH"
        >
          <svg aria-hidden="true" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" class="h-3 w-3 shrink-0"><path d="M6 1v10M1 6h10"/></svg>
          {{ t('happyHour.add') }}
        </button>
      </div>
      <!-- Loading -->
      <div v-if="hhLoading" class="space-y-2" aria-busy="true">
        <div v-for="i in 2" :key="i" class="ui-panel animate-pulse p-4">
          <div class="flex items-center justify-between gap-4">
            <div class="flex-1 space-y-2">
              <div class="h-4 w-40 rounded-full bg-slate-700/60" />
              <div class="h-3 w-28 rounded bg-slate-800/50" />
            </div>
            <div class="flex gap-2">
              <div class="h-7 w-14 rounded-lg bg-slate-800/60" />
              <div class="h-7 w-16 rounded-lg bg-slate-800/50" />
            </div>
          </div>
        </div>
      </div>
      <!-- Fetch error -->
      <div v-else-if="hhFetchError" class="flex items-center gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-4 py-2.5 text-xs text-red-300">
        <span class="flex-1">{{ t('happyHour.fetchError') }}</span>
        <button type="button" class="shrink-0 rounded-lg border border-red-500/40 px-2.5 py-1 text-[11px] font-semibold text-red-300 transition hover:bg-red-500/10" @click="fetchHHRules">{{ t('ownerPromotions.retry') }}</button>
      </div>
      <!-- Category-scope fetch error: the drawer picker would render empty with
           no hint why a rule cannot be scoped to a category. -->
      <div v-if="hhCategoriesError" class="flex items-center gap-2 rounded-xl border border-amber-500/30 bg-amber-500/8 px-4 py-2.5 text-xs text-amber-300">
        <span class="flex-1">{{ t('happyHour.categoriesFetchError') }}</span>
        <button type="button" class="shrink-0 rounded-lg border border-amber-500/40 px-2.5 py-1 text-[11px] font-semibold text-amber-300 transition hover:bg-amber-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60" @click="fetchHHCategories">{{ t('ownerPromotions.retry') }}</button>
      </div>
      <!-- Limit notice -->
      <div v-if="hhRules.length >= 8" class="flex items-center gap-2 rounded-xl border border-amber-500/30 bg-amber-500/8 px-4 py-2.5 text-xs text-amber-300">
        {{ t('happyHour.limitReached') }}
      </div>
      <!-- Empty -->
      <div v-if="!hhLoading && !hhFetchError && !hhRules.length" class="ui-panel text-center px-6 py-8 space-y-1">
        <p class="text-sm font-semibold text-slate-100">{{ t('happyHour.noRules') }}</p>
        <p class="text-xs text-slate-400 max-w-xs mx-auto">{{ t('happyHour.noRulesHint') }}</p>
      </div>
      <!-- Rules list -->
      <OwnerHappyHourRuleCard
        v-for="(rule, index) in hhRules"
        :key="rule.id"
        :rule="rule"
        :index="index"
        :is-overnight="isOvernightRule"
        :day-labels="hhDayLabels"
        :deleting="hhDeletingId === rule.id"
        @edit="openEditHH"
        @delete="deleteHHRule"
      />
    </section>

    <!-- ── Win-back automation card (RISK FE-2) ──────────────────────────────── -->
    <OwnerWinbackCard
      v-model:form="winbackForm"
      :saving="winbackSaving"
      :error="winbackSaveError"
      :error-field="winbackErrorField"
      @save="saveWinback"
    />

    <!-- ── Referral programme card (RISK FE-2) ───────────────────────────────── -->
    <OwnerReferralCard
      v-model:form="referralForm"
      :saving="referralSaving"
      :error="referralSaveError"
      :error-field="referralErrorField"
      @save="saveReferral"
    />

    <!-- Happy Hour create/edit drawer (RISK FE-2) -->
    <OwnerHappyHourFormDrawer
      v-model:form="hhForm"
      :open="hhDrawerOpen"
      :is-edit="!!hhEditing"
      :error="hhDrawerError"
      :error-field="hhDrawerErrorField"
      :submitting="hhSubmitting"
      :day-options="HH_DAYS"
      :categories="hhCategories"
      @close="closeHHDrawer"
      @submit="submitHHForm"
    />

    <!-- Create / Edit drawer (RISK FE-2) -->
    <OwnerPromotionFormDrawer
      v-model:form="form"
      :open="drawerOpen"
      :is-edit="!!editingPromo"
      :error="drawerError"
      :error-field="drawerErrorField"
      :submitting="submitting"
      :promo-types="promoTypes"
      :day-options="DAYS"
      @close="closePromoDrawer"
      @submit="submitForm"
    />
  </div>
</template>

<script setup>
import { onMounted, reactive, ref, computed, watch } from 'vue';
import OwnerFlashSaleOptInCard from '../components/OwnerFlashSaleOptInCard.vue';
import OwnerHappyHourFormDrawer from '../components/OwnerHappyHourFormDrawer.vue';
import OwnerPromotionFormDrawer from '../components/OwnerPromotionFormDrawer.vue';
import OwnerWinbackCard from '../components/OwnerWinbackCard.vue';
import OwnerHappyHourRuleCard from '../components/OwnerHappyHourRuleCard.vue';
import OwnerPromotionCard from '../components/OwnerPromotionCard.vue';
import OwnerPromotionsEmptyState from '../components/OwnerPromotionsEmptyState.vue';
import OwnerReferralCard from '../components/OwnerReferralCard.vue';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useI18n } from '../composables/useI18n';
import { useToastStore } from '../stores/toast';
import { useTenantStore } from '../stores/tenant';
import api from '../lib/api';
import { isFresh, readCache, writeCache } from '../lib/staleCache';

// Explicit name so <KeepAlive :exclude> in OwnerLayout reliably skips this page
// (has event-listener cleanup that must run on unmount).
defineOptions({ name: "OwnerPromotions" });

const { t, currentLocale } = useI18n();
const toast = useToastStore();
const tenant = useTenantStore();

// ── Constants ─────────────────────────────────────────────────────────────────
// Day keys — labels resolved via i18n (reuses stepDishes.weekday_* keys)
const DAY_KEYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
const DAYS = computed(() => DAY_KEYS.map((key) => ({ key, label: t(`stepDishes.weekday_${key}`) })));

const promoTypes = computed(() => [
  { value: 'percentage', label: t('ownerPromotions.typePercentage') },
  { value: 'fixed', label: t('ownerPromotions.typeFixed') },
  { value: 'free_delivery', label: t('ownerPromotions.typeFreeDelivery') },
]);

const PROMOS_CACHE_KEY = 'owner.promotions';
const PROMOS_TTL_MS = 5 * 60 * 1000; // 5 min

// ── State ─────────────────────────────────────────────────────────────────────
const loading = ref(false);
const updating = ref(false);
const fetchError = ref(false);
const promotions = ref([]);
const drawerOpen = ref(false);
const editingPromo = ref(null);
const submitting = ref(false);
const deletingId = ref(null);
const togglingId = ref(null);
const drawerError = ref('');
const drawerErrorField = ref(''); // heavy31-A: field the error belongs to
const { confirm } = useConfirmModal();

const form = reactive({
  name: '',
  description: '',
  code: '',
  promo_type: 'percentage',
  discount_value: '',
  min_order_amount: '0',
  days: [],
  time_start: '',
  time_end: '',
  active_from: '',
  active_until: '',
  max_uses: '',
  is_active: true,
});

const resetForm = () => {
  form.name = '';
  form.description = '';
  form.code = '';
  form.promo_type = 'percentage';
  form.discount_value = '';
  form.min_order_amount = '0';
  form.days = [];
  form.time_start = '';
  form.time_end = '';
  form.active_from = '';
  form.active_until = '';
  form.max_uses = '';
  form.is_active = true;
};

// ── Helpers ───────────────────────────────────────────────────────────────────
const promoLabel = (promo) => {
  if (promo.promo_type === 'percentage') return t('ownerPromotions.labelPercentage', { value: promo.discount_value });
  if (promo.promo_type === 'fixed') return t('ownerPromotions.labelFixed', { value: promo.discount_value });
  return t('ownerPromotions.typeFreeDelivery');
};

// ── Drawer ────────────────────────────────────────────────────────────────────
// Heavy32-A: drawer close/open/submit all guard on the in-flight POST
// (success below closes drawerOpen directly, bypassing the guard).
const closePromoDrawer = () => { if (submitting.value) return; drawerOpen.value = false; };
const closeHHDrawer = () => { if (hhSubmitting.value) return; hhDrawerOpen.value = false; };

const openCreate = () => {
  if (submitting.value) return;
  editingPromo.value = null;
  resetForm();
  drawerError.value = '';
  drawerOpen.value = true;
};

const togglePromoActive = async (promo) => {
  // Heavy42-A: serialize (single lock overwritten/cleared cross-toggle;
  // optimistic flip + out-of-order PATCHes could leave server != UI).
  if (togglingId.value !== null) return;
  togglingId.value = promo.id;
  // Optimistic update
  promo.is_active = !promo.is_active;
  try {
    await api.patch(`/owner/promotions/${promo.id}/`, { is_active: promo.is_active });
    writeCache(PROMOS_CACHE_KEY, promotions.value); // keep the SWR cache in sync so it doesn't appear to revert
  } catch {
    // Revert on error
    promo.is_active = !promo.is_active;
    toast.show(t('ownerPromotions.toggleActiveFailed'), 'error');
  } finally {
    if (togglingId.value === promo.id) togglingId.value = null;
  }
};

const openEdit = (promo) => {
  if (submitting.value) return;
  editingPromo.value = promo;
  form.name = promo.name;
  form.description = promo.description || '';
  form.promo_type = promo.promo_type;
  form.discount_value = promo.discount_value;
  form.min_order_amount = promo.min_order_amount;
  form.days = [...(promo.days || [])];
  form.time_start = promo.time_start || '';
  form.time_end = promo.time_end || '';
  form.active_from = promo.active_from || '';
  form.active_until = promo.active_until || '';
  form.max_uses = promo.max_uses != null ? String(promo.max_uses) : '';
  form.is_active = promo.is_active;
  form.code = promo.code || '';
  drawerError.value = '';
  drawerOpen.value = true;
};

/** Open the create drawer pre-seeded with a copy of `promo`.
 *  The clone starts inactive (draft) so the owner can review before enabling.
 *  The promo code is cleared — a code must be unique; the owner sets one if needed.
 */
const clonePromo = (promo) => {
  if (submitting.value) return;
  editingPromo.value = null;
  form.name = t('ownerPromotions.clonedName', { name: promo.name });
  form.description = promo.description || '';
  form.promo_type = promo.promo_type;
  form.discount_value = promo.discount_value;
  form.min_order_amount = promo.min_order_amount;
  form.days = [...(promo.days || [])];
  form.time_start = promo.time_start || '';
  form.time_end = promo.time_end || '';
  // Do not copy date range — the user almost certainly needs new dates for the clone.
  form.active_from = '';
  form.active_until = '';
  form.max_uses = promo.max_uses != null ? String(promo.max_uses) : '';
  // Start inactive so the owner reviews before it goes live.
  form.is_active = false;
  // Clear code — promo codes must be unique; let the owner set a new one if needed.
  form.code = '';
  drawerError.value = '';
  drawerOpen.value = true;
};

// ── API ───────────────────────────────────────────────────────────────────────
const fetchPromotions = async () => {
  const cached = readCache(PROMOS_CACHE_KEY);
  if (cached) {
    promotions.value = cached;
    if (isFresh(PROMOS_CACHE_KEY, PROMOS_TTL_MS)) return;
    updating.value = true;
  } else {
    loading.value = true;
  }
  fetchError.value = false;
  try {
    const res = await api.get('/owner/promotions/');
    promotions.value = res.data;
    writeCache(PROMOS_CACHE_KEY, res.data);
  } catch {
    if (!cached) fetchError.value = true;
  } finally {
    loading.value = false;
    updating.value = false;
  }
};

const submitForm = async () => {
  if (submitting.value) return;
  drawerError.value = '';
  drawerErrorField.value = '';
  if (!form.name.trim()) {
    drawerErrorField.value = 'name';
    drawerError.value = t('ownerPromotions.nameRequired');
    return;
  }
  // Discount value required for non-free_delivery types
  if (form.promo_type !== 'free_delivery') {
    const dv = parseFloat(form.discount_value);
    if (!(dv > 0)) {
      drawerErrorField.value = 'discount';
      drawerError.value = t('ownerPromotions.discountRequired');
      return;
    }
    if (form.promo_type === 'percentage' && dv > 100) {
      drawerErrorField.value = 'discount';
      drawerError.value = t('ownerPromotions.discountMaxPercent');
      return;
    }
  }
  // Time window: both start and end must be provided together
  if ((form.time_start && !form.time_end) || (!form.time_start && form.time_end)) {
    drawerErrorField.value = 'time';
    drawerError.value = t('ownerPromotions.timeRangeIncomplete');
    return;
  }
  // Date range: end must not be before start
  if (form.active_from && form.active_until && form.active_until < form.active_from) {
    drawerErrorField.value = 'date';
    drawerError.value = t('ownerPromotions.dateRangeInvalid');
    return;
  }
  // max_uses must be ≥ 1 if provided (HTML min="1" is advisory only when typed directly)
  if (form.max_uses !== '' && form.max_uses !== null) {
    const mu = parseInt(form.max_uses);
    if (Number.isNaN(mu) || mu < 1) {
      drawerErrorField.value = 'maxUses';
      drawerError.value = t('ownerPromotions.maxUsesInvalid');
      return;
    }
  }
  submitting.value = true;
  const payload = {
    name: form.name.trim(),
    description: form.description.trim(),
    promo_type: form.promo_type,
    discount_value: form.discount_value || '0',
    min_order_amount: form.min_order_amount || '0',
    days: form.days,
    time_start: form.time_start || '',
    time_end: form.time_end || '',
    active_from: form.active_from || null,
    active_until: form.active_until || null,
    max_uses: form.max_uses ? parseInt(form.max_uses) : null,
    is_active: form.is_active,
    code: form.code.trim().toUpperCase(),
  };
  try {
    if (editingPromo.value) {
      const res = await api.patch(`/owner/promotions/${editingPromo.value.id}/`, payload);
      const idx = promotions.value.findIndex((p) => p.id === editingPromo.value.id);
      if (idx >= 0) promotions.value[idx] = res.data;
      writeCache(PROMOS_CACHE_KEY, promotions.value); // keep cache in sync
      toast.show(t('ownerPromotions.save'), 'success');
    } else {
      const res = await api.post('/owner/promotions/', payload);
      promotions.value.unshift(res.data);
      writeCache(PROMOS_CACHE_KEY, promotions.value);
      toast.show(t('ownerPromotions.create'), 'success');
    }
    drawerOpen.value = false;
  } catch (err) {
    const detail = err?.response?.data?.detail || err?.response?.data?.non_field_errors?.[0];
    drawerError.value = editingPromo.value
      ? (detail || t('ownerPromotions.saveFailed'))
      : (detail || t('ownerPromotions.createFailed'));
  } finally {
    submitting.value = false;
  }
};

const deletePromo = async (promo) => {
  if (deletingId.value === promo.id) return;
  const ok = await confirm({
    title: t('ownerPromotions.deleteConfirm'),
    body: t('confirmModal.defaultBody'),
    confirmLabel: t('common.delete'),
    danger: true,
  });
  if (!ok) return;
  deletingId.value = promo.id;
  try {
    await api.delete(`/owner/promotions/${promo.id}/`);
    promotions.value = promotions.value.filter((p) => p.id !== promo.id);
    writeCache(PROMOS_CACHE_KEY, promotions.value);
    toast.show(t('ownerPromotions.deleted'), 'success');
  } catch {
    toast.show(t('ownerPromotions.deleteFailed'), 'error');
  } finally {
    deletingId.value = null;
  }
};

// ── Platform flash sales opt-in ──────────────────────────────────────────────
const flashSales = ref([]);
const flashSalesLoaded = ref(false);
const flashSalesError = ref(false);
const flashBusyId = ref(null);

const fmtFlashDate = (iso) => {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat(currentLocale.value, {
      month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
    }).format(new Date(iso));
  } catch {
    return iso.slice(0, 16);
  }
};

const fetchFlashSales = async () => {
  flashSalesError.value = false;
  try {
    const res = await api.get('/owner/flash-sales/');
    flashSales.value = Array.isArray(res.data) ? res.data : [];
  } catch {
    flashSalesError.value = true;
  } finally {
    flashSalesLoaded.value = true;
  }
};

const toggleFlashOptIn = async (fs) => {
  // Heavy45-A: serialize like togglePromoActive (heavy42-A) — the single
  // flashBusyId lock was overwritten by a second sale's toggle and
  // cleared by the first toggle's finally, so the second sale could be
  // re-toggled mid-POST from stale opted_in (duplicate opt-in/opt-out).
  if (flashBusyId.value !== null) return;
  flashBusyId.value = fs.id;
  try {
    if (fs.opted_in) {
      await api.delete(`/owner/flash-sales/${fs.id}/opt-in/`);
      const idx = flashSales.value.findIndex((s) => s.id === fs.id);
      if (idx >= 0) flashSales.value[idx] = { ...fs, opted_in: false };
      toast.show(t('ownerPromotions.flashOptedOut'), 'info');
    } else {
      await api.post(`/owner/flash-sales/${fs.id}/opt-in/`);
      const idx = flashSales.value.findIndex((s) => s.id === fs.id);
      if (idx >= 0) flashSales.value[idx] = { ...fs, opted_in: true };
      toast.show(t('ownerPromotions.flashOptedIn'), 'success');
    }
  } catch {
    toast.show(t('ownerPromotions.flashToggleFailed'), 'error');
  } finally {
    if (flashBusyId.value === fs.id) flashBusyId.value = null;
  }
};

// ── Win-back automation ───────────────────────────────────────────────────────

const winbackForm = reactive({
  enabled: tenant.meta?.profile?.winback_enabled ?? false,
  inactive_weeks: tenant.meta?.profile?.winback_inactive_weeks ?? 4,
  message: tenant.meta?.profile?.winback_message ?? '',
});
const winbackSaving = ref(false);
const winbackSaveError = ref('');
const winbackErrorField = ref(''); // heavy32-A: field the error belongs to

const saveWinback = async () => {
  winbackSaveError.value = '';
  winbackErrorField.value = '';
  const weeks = Number(winbackForm.inactive_weeks);
  if (!Number.isInteger(weeks) || weeks < 1 || weeks > 52) {
    winbackErrorField.value = 'weeks';
    winbackSaveError.value = t('winback.weeksInvalid');
    return;
  }
  winbackSaving.value = true;
  try {
    await api.patch('/profile/', {
      winback_enabled: winbackForm.enabled,
      winback_inactive_weeks: weeks,
      winback_message: winbackForm.message.trim(),
    });
    tenant.mergeProfile({
      winback_enabled: winbackForm.enabled,
      winback_inactive_weeks: weeks,
      winback_message: winbackForm.message.trim(),
    });
    toast.show(t('winback.saved'), 'success');
  } catch {
    winbackSaveError.value = t('winback.saveFailed');
  } finally {
    winbackSaving.value = false;
  }
};

// ── Referral programme ─────────────────────────────────────────────────────────

const referralForm = reactive({
  enabled: tenant.meta?.profile?.referral_enabled ?? false,
  reward_points: tenant.meta?.profile?.referral_reward_points ?? 100,
});
const referralSaving = ref(false);
const referralSaveError = ref('');
const referralErrorField = ref(''); // heavy32-A: field the error belongs to

// Re-hydrate the win-back + referral forms once tenant.meta finishes loading.
// This page is excluded from <KeepAlive> and the `owner-promotions` route carries
// no capability/order-features meta, so its router guard never awaits fetchMeta():
// setup() can run before App.vue's un-awaited tenant.fetchMeta() populates
// tenant.meta. In that window the synchronous seeds above fall back to defaults,
// and a save would overwrite live win-back/referral config with those defaults.
// Hydrate from the profile the first time it becomes available (immediate covers a
// warm cache); the one-shot guard means a later background revalidation can't
// clobber the owner's unsaved edits.
let promoFormsHydrated = false;
watch(
  () => tenant.meta,
  (m) => {
    const profile = m?.profile;
    if (!profile || promoFormsHydrated) return;
    promoFormsHydrated = true;
    winbackForm.enabled = profile.winback_enabled ?? false;
    winbackForm.inactive_weeks = profile.winback_inactive_weeks ?? 4;
    winbackForm.message = profile.winback_message ?? '';
    referralForm.enabled = profile.referral_enabled ?? false;
    referralForm.reward_points = profile.referral_reward_points ?? 100;
  },
  { immediate: true },
);

const saveReferral = async () => {
  referralSaveError.value = '';
  referralErrorField.value = '';
  const pts = Number(referralForm.reward_points);
  if (!Number.isInteger(pts) || pts < 1 || pts > 9999) {
    referralErrorField.value = 'points';
    referralSaveError.value = t('referral.pointsInvalid');
    return;
  }
  referralSaving.value = true;
  try {
    await api.patch('/profile/', {
      referral_enabled: referralForm.enabled,
      referral_reward_points: pts,
    });
    tenant.mergeProfile({
      referral_enabled: referralForm.enabled,
      referral_reward_points: pts,
    });
    toast.show(t('referral.saved'), 'success');
  } catch {
    referralSaveError.value = t('referral.saveFailed');
  } finally {
    referralSaving.value = false;
  }
};

onMounted(() => {
  fetchPromotions();
  fetchFlashSales();
  fetchHHRules();
  fetchHHCategories();
});

// ── Happy Hours ───────────────────────────────────────────────────────────────

// Day definitions: 0=Monday…6=Sunday (Python weekday() convention)
const HH_DAY_KEYS = [0, 1, 2, 3, 4, 5, 6];
const HH_DAY_I18N = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
const HH_DAYS = computed(() =>
  HH_DAY_KEYS.map((v, i) => ({ value: v, label: t(`stepDishes.weekday_${HH_DAY_I18N[i]}`) }))
);

const hhRules = ref([]);
const hhLoading = ref(false);
const hhFetchError = ref(false);
const hhDrawerOpen = ref(false);
const hhEditing = ref(null);
const hhSubmitting = ref(false);
const hhDeletingId = ref(null);
const hhDrawerError = ref('');
const hhDrawerErrorField = ref(''); // heavy31-A: field the error belongs to
const hhCategories = ref([]);
const hhCategoriesError = ref(false);

const hhForm = reactive({
  name: '',
  percent_off: 20,
  start_time: '',
  end_time: '',
  days: [],
  category_ids: [],
  is_active: true,
});

const resetHHForm = () => {
  hhForm.name = '';
  hhForm.percent_off = 20;
  hhForm.start_time = '';
  hhForm.end_time = '';
  hhForm.days = [];
  hhForm.category_ids = [];
  hhForm.is_active = true;
};

const isOvernightRule = (rule) =>
  rule.start_time && rule.end_time && rule.start_time > rule.end_time;

const hhDayLabels = (days) => {
  if (!days?.length) return '';
  return days
    .map((d) => HH_DAYS.value.find((x) => x.value === d)?.label || String(d))
    .join(', ');
};

const openCreateHH = () => {
  if (hhSubmitting.value) return;
  hhEditing.value = null;
  resetHHForm();
  hhDrawerError.value = hhCategoriesError.value ? t('happyHour.categoriesFetchError') : '';
  hhDrawerOpen.value = true;
};

const openEditHH = (rule) => {
  if (hhSubmitting.value) return;
  hhEditing.value = rule;
  hhForm.name = rule.name;
  hhForm.percent_off = rule.percent_off;
  hhForm.start_time = rule.start_time;
  hhForm.end_time = rule.end_time;
  hhForm.days = [...(rule.days || [])];
  hhForm.category_ids = [...(rule.category_ids || [])];
  hhForm.is_active = rule.is_active;
  hhDrawerError.value = hhCategoriesError.value ? t('happyHour.categoriesFetchError') : '';
  hhDrawerOpen.value = true;
};

const fetchHHRules = async () => {
  hhLoading.value = true;
  hhFetchError.value = false;
  try {
    const res = await api.get('/happy-hours/');
    hhRules.value = Array.isArray(res.data) ? res.data : (res.data?.results ?? []);
  } catch {
    hhFetchError.value = true;
  } finally {
    hhLoading.value = false;
  }
};

const fetchHHCategories = async () => {
  hhCategoriesError.value = false;
  try {
    const res = await api.get('/categories/');
    const rows = Array.isArray(res.data) ? res.data : (res.data?.results ?? []);
    hhCategories.value = rows.map((c) => ({ id: c.id, name: c.name }));
  } catch {
    // Category scope is optional, but a failed load must not fail silently:
    // the picker in the happy-hour drawer would render empty with no hint
    // why the owner cannot scope a rule. Surfaced inline in the section
    // (with Retry) and in the drawer error when it is opened.
    hhCategoriesError.value = true;
  }
};

const submitHHForm = async () => {
  if (hhSubmitting.value) return;
  hhDrawerError.value = '';
  hhDrawerErrorField.value = '';
  if (!hhForm.name.trim()) {
    hhDrawerErrorField.value = 'name';
    hhDrawerError.value = t('happyHour.nameRequired');
    return;
  }
  const pct = Number(hhForm.percent_off);
  if (!Number.isInteger(pct) || pct < 1 || pct > 90) {
    hhDrawerErrorField.value = 'percent';
    hhDrawerError.value = t('happyHour.percentRequired');
    return;
  }
  if (!hhForm.start_time || !hhForm.end_time) {
    hhDrawerErrorField.value = 'time';
    hhDrawerError.value = t('happyHour.timeRequired');
    return;
  }
  // A zero-length window (start == end) is ambiguous — closed all day or open
  // 24h? — so it is rejected, mirroring OwnerProfile's business-hours editor.
  // end < start is NOT invalid: it is an overnight window (see isOvernightRule).
  if (hhForm.start_time === hhForm.end_time) {
    hhDrawerErrorField.value = 'time';
    hhDrawerError.value = t('happyHour.timeWindowInvalid');
    return;
  }
  // The server rejects an empty day list (a rule with no days never applies).
  if (!hhForm.days.length) {
    hhDrawerErrorField.value = 'days';
    hhDrawerError.value = t('happyHour.daysRequired');
    return;
  }
  hhSubmitting.value = true;
  const payload = {
    name: hhForm.name.trim(),
    percent_off: pct,
    start_time: hhForm.start_time,
    end_time: hhForm.end_time,
    days: [...hhForm.days],
    category_ids: [...hhForm.category_ids],
    is_active: hhForm.is_active,
  };
  try {
    if (hhEditing.value) {
      const res = await api.patch(`/happy-hours/${hhEditing.value.id}/`, payload);
      const idx = hhRules.value.findIndex((r) => r.id === hhEditing.value.id);
      if (idx >= 0) hhRules.value[idx] = res.data;
      toast.show(t('happyHour.save'), 'success');
    } else {
      const res = await api.post('/happy-hours/', payload);
      hhRules.value.unshift(res.data);
      toast.show(t('happyHour.create'), 'success');
    }
    hhDrawerOpen.value = false;
  } catch (err) {
    const detail = err?.response?.data?.detail || err?.response?.data?.non_field_errors?.[0];
    hhDrawerError.value = hhEditing.value
      ? (detail || t('happyHour.saveFailed'))
      : (detail || t('happyHour.createFailed'));
  } finally {
    hhSubmitting.value = false;
  }
};

const deleteHHRule = async (rule) => {
  if (hhDeletingId.value === rule.id) return;
  const ok = await confirm({
    title: t('happyHour.deleteConfirm'),
    body: t('confirmModal.defaultBody'),
    confirmLabel: t('common.delete'),
    danger: true,
  });
  if (!ok) return;
  hhDeletingId.value = rule.id;
  try {
    await api.delete(`/happy-hours/${rule.id}/`);
    hhRules.value = hhRules.value.filter((r) => r.id !== rule.id);
    toast.show(t('happyHour.deleted'), 'success');
  } catch {
    toast.show(t('happyHour.deleteFailed'), 'error');
  } finally {
    hhDeletingId.value = null;
  }
};

</script>
