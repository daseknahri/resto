<template>
  <div class="space-y-4">
    <!-- Fitting-lite (next147-B): three skippable questions preselect a
         pack + doors; blank answers leave the full gallery untouched. -->
    <div class="space-y-2 rounded-xl border border-slate-800 bg-slate-900/60 px-3 py-2.5">
      <p class="text-xs font-semibold text-slate-200">{{ t("ownerTemplates.fittingTitle") }}</p>
      <div class="grid gap-2 sm:grid-cols-3">
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-400">{{ t("ownerTemplates.fittingWhat") }}</span>
          <select v-model="fitWhat" class="w-full rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-100" @change="onFitWhat">
            <option value="">{{ t("ownerTemplates.fittingSkip") }}</option>
            <option value="store">{{ t("ownerTemplates.fittingWhatStore") }}</option>
            <option value="cafe">{{ t("ownerTemplates.fittingWhatCafe") }}</option>
            <option value="restaurant">{{ t("ownerTemplates.fittingWhatRestaurant") }}</option>
            <option value="bakery">{{ t("ownerTemplates.fittingWhatBakery") }}</option>
            <option value="pharmacy">{{ t("ownerTemplates.fittingWhatPharmacy") }}</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-400">{{ t("ownerTemplates.fittingWhere") }}</span>
          <select v-model="fitWhere" class="w-full rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-100">
            <option value="">{{ t("ownerTemplates.fittingSkip") }}</option>
            <option value="whatsapp">{{ t("ownerTemplates.fittingWhereWhatsapp") }}</option>
            <option value="in_store">{{ t("ownerTemplates.fittingWhereInStore") }}</option>
            <option value="delivery">{{ t("ownerTemplates.fittingWhereDelivery") }}</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-400">{{ t("ownerTemplates.fittingHow") }}</span>
          <select v-model="fitHow" class="w-full rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-100">
            <option value="">{{ t("ownerTemplates.fittingSkip") }}</option>
            <option value="cash">{{ t("ownerTemplates.fittingHowCash") }}</option>
            <option value="transfer">{{ t("ownerTemplates.fittingHowTransfer") }}</option>
            <option value="card">{{ t("ownerTemplates.fittingHowCard") }}</option>
          </select>
        </label>
      </div>
      <p v-if="fit.packKey" class="text-[11px] text-slate-400">
        {{ t("ownerTemplates.fittingDoors", { doors: fit.doors.map((d) => t("ownerTemplates.door." + d)).join(" · ") }) }}
      </p>
    </div>

    <!-- Business-type filter chips — only shown when >= 2 distinct types exist -->
    <div v-if="visibleChipTypes.length >= 2" class="flex flex-wrap gap-2">
      <button
        type="button"
        class="ui-touch-target ui-press inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-secondary)]"
        :class="activeFilter === null ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
        :aria-pressed="activeFilter === null"
        :disabled="!!applyingKey"
        @click="activeFilter = null"
      >
        {{ t("ownerTemplates.filterAll") }}
      </button>
      <button
        v-for="type in visibleChipTypes"
        :key="type"
        type="button"
        class="ui-touch-target ui-press inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-secondary)]"
        :class="activeFilter === type ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
        :aria-pressed="activeFilter === type"
        :disabled="!!applyingKey"
        @click="activeFilter = type"
      >
        {{ { restaurant: t("stepPublish.businessTypeRestaurant"), cafe: t("stepPublish.businessTypeCafe"), bakery: t("stepPublish.businessTypeBakery"), grocery: t("stepPublish.businessTypeGrocery"), retail: t("stepPublish.businessTypeRetail"), pharmacy: t("stepPublish.businessTypePharmacy"), other: t("stepPublish.businessTypeOther") }[type] ?? type }}
      </button>
    </div>

    <!-- Sample-content checkbox -->
    <label v-if="showSampleToggle" class="flex items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 px-3 py-2.5">
      <span class="text-xs text-slate-300">{{ t("ownerTemplates.withSample") }}</span>
      <input v-model="withSampleContent" type="checkbox" :disabled="!!applyingKey" class="h-4 w-4 shrink-0 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
    </label>

    <!-- Skeleton placeholders while loading -->
    <div v-if="loading" class="grid gap-3 sm:grid-cols-2" aria-busy="true">
      <div v-for="i in 4" :key="i" class="ui-skeleton h-24" />
    </div>

    <!-- Load failure: inline message + retry (A3-36) — the grid must not stay
         silently empty with only a toast. -->
    <div v-else-if="loadError" class="ui-empty-state space-y-2 text-center" role="alert">
      <p class="text-sm font-semibold text-slate-100">{{ t("ownerTemplates.loadFailed") }}</p>
      <button
        type="button"
        class="ui-btn-outline ui-touch-target px-3 py-1.5 text-xs"
        @click="loadTemplates"
      >
        {{ t("common.retry") }}
      </button>
    </div>

    <!-- Template card grid -->
    <div v-else class="grid gap-3 sm:grid-cols-2">
      <button
        v-for="tpl in filteredTemplates"
        :key="tpl.key"
        type="button"
        class="group/card flex items-center gap-3 rounded-2xl border border-slate-700/60 bg-slate-900/40 p-3 text-start transition hover:border-[var(--color-secondary)]/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/40 disabled:opacity-50"
        :disabled="!!applyingKey"
        @click="applyTemplate(tpl)"
      >
        <span class="flex h-12 w-12 shrink-0 overflow-hidden rounded-xl border border-slate-700/60" aria-hidden="true">
          <span class="h-full w-1/2" :style="{ background: tpl.theme.primary_color }" />
          <span class="h-full w-1/2" :style="{ background: tpl.theme.secondary_color }" />
        </span>
        <div class="min-w-0 flex-1">
          <p class="text-sm font-semibold text-slate-100">
            {{ t("ownerTemplates.kinds." + tpl.key) }}
            <span v-if="fit.packKey === tpl.key" class="ms-1 rounded-full bg-brand-secondary/15 px-1.5 py-0.5 text-[10px] font-bold text-brand-secondary">{{ t("ownerTemplates.fittingRecommended") }}</span>
          </p>
          <p class="truncate text-[11px] text-slate-500">{{ localizedCategories(tpl).join(" · ") }}</p>
          <p class="text-[11px] text-slate-500">{{ t("ownerTemplates.itemCount", { n: tpl.dish_count }) }}</p>
          <p v-if="tpl.sample_photos === false" class="text-[11px] text-slate-500">{{ t("ownerTemplates.noSamplePhotos") }}</p>
        </div>
        <span v-if="applyingKey === tpl.key" class="shrink-0 text-xs text-slate-400" aria-hidden="true">…</span>
        <AppIcon
          v-else
          name="chevronRight"
          class="h-4 w-4 shrink-0 text-slate-600 transition rtl:scale-x-[-1] group-hover/card:text-[var(--color-secondary)]"
          aria-hidden="true"
        />
      </button>
    </div>
  </div>
</template>

<script setup>
/**
 * TemplateGallery — shared starter-template picker used inline during onboarding
 * (StepStart), and inside a modal from OwnerMenuBuilder and StepTheme. Fetches
 * the available templates from /owner/apply-template/, renders filterable cards,
 * applies the chosen template, and emits "applied" with the server response data.
 */
import { ref, computed, onMounted } from "vue";
import AppIcon from "./AppIcon.vue";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useI18n } from "../composables/useI18n";
import { useToastStore } from "../stores/toast";
import { useTenantStore } from "../stores/tenant";
import api from "../lib/api";
import { fetchTemplateSummaries } from "../lib/templateCatalog";
import { fittingLite } from "../lib/menuProImport";

const props = defineProps({
  showSampleToggle: { type: Boolean, default: true },
  initialWithSample: { type: Boolean, default: true },
});

const emit = defineEmits(["applied", "update:applying"]);

const { t, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const toast = useToastStore();
const tenant = useTenantStore();

const templates = ref([]);
const loading = ref(false);
// A3-36: inline load-error state — a failed catalog fetch must not leave a
// silently empty grid.
const loadError = ref(false);
const applyingKey = ref("");
const confirming = ref(false);
const withSampleContent = ref(props.initialWithSample);
const activeFilter = ref(null);

// Fitting-lite answers (all optional/skippable).
const fitWhat = ref("");
const fitWhere = ref("");
const fitHow = ref("");
const fit = computed(() =>
  fittingLite({ what: fitWhat.value, where: fitWhere.value, how: fitHow.value }),
);
const onFitWhat = () => {
  // Preselect the matching type filter; clearing the answer restores all.
  activeFilter.value = fit.value.businessType;
};

// Pack-card category line in the owner's language (FR/AR from the
// backend summaries; EN and unknown locales keep the English names,
// Darija falls back to Arabic copy — no Darija strings are invented).
const localizedCategories = (tpl) => {
  const loc = currentLocale?.value || "fr";
  const key = loc === "ary" ? "ar" : loc;
  return tpl.categories_i18n?.[key] || tpl.categories || [];
};

// Canonical order for business-type chips
const CHIP_ORDER = ["restaurant", "cafe", "bakery", "grocery", "retail", "pharmacy", "other"];

/** Distinct business_type values present in fetched templates, in canonical order. */
const visibleChipTypes = computed(() => {
  const present = new Set(templates.value.map((t) => t.business_type).filter(Boolean));
  return CHIP_ORDER.filter((type) => present.has(type));
});

/** Templates filtered by the active chip (null = All). */
const filteredTemplates = computed(() => {
  const list =
    activeFilter.value === null
      ? templates.value
      : templates.value.filter((tpl) => tpl.business_type === activeFilter.value);
  const recommended = fit.value.packKey;
  if (!recommended) return list;
  return [...list].sort((a, b) =>
    a.key === recommended ? -1 : b.key === recommended ? 1 : 0,
  );
});

const loadTemplates = async () => {
  loading.value = true;
  loadError.value = false;
  try {
    // Cached module-level fetch — the gallery may be remounted on every modal
    // open, but the catalog request only goes out once per page load.
    templates.value = await fetchTemplateSummaries();
  } catch {
    loadError.value = true;
    toast.show(t("ownerTemplates.loadFailed"), "error");
  } finally {
    loading.value = false;
  }
};

onMounted(loadTemplates);

const TYPE_LABEL_KEYS = {
  restaurant: "stepPublish.businessTypeRestaurant",
  cafe: "stepPublish.businessTypeCafe",
  bakery: "stepPublish.businessTypeBakery",
  grocery: "stepPublish.businessTypeGrocery",
  retail: "stepPublish.businessTypeRetail",
  pharmacy: "stepPublish.businessTypePharmacy",
  other: "stepPublish.businessTypeOther",
};
const typeLabel = (bt) => (TYPE_LABEL_KEYS[bt] ? t(TYPE_LABEL_KEYS[bt]) : bt);

const applyTemplate = async (tpl) => {
  const key = tpl.key;
  // Heavy41 A: applyingKey is only set after the confirm await, so a
  // second activation during the confirm could queue a second apply.
  if (applyingKey.value || confirming.value) return;
  confirming.value = true;
  // A3-36 + newwork23a: applying overwrites theme + business_type and seeds
  // a sample menu — confirm before the POST, naming the type change when
  // the template reclassifies the business (the backend refuses an
  // unconfirmed type change with 409).
  const currentType = tenant.businessType;
  const typeChange = Boolean(
    tpl.business_type && currentType && tpl.business_type !== currentType,
  );
  let ok;
  try {
    ok = await confirm({
    title: t("ownerTemplates.applyConfirmTitle"),
    body: typeChange
      ? t("ownerTemplates.applyConfirmTypeChange", {
          name: t("ownerTemplates.kinds." + key),
          from: typeLabel(currentType),
          to: typeLabel(tpl.business_type),
        })
      : t("ownerTemplates.applyConfirmBody", { name: t("ownerTemplates.kinds." + key) }),
    confirmLabel: t("ownerTemplates.applyConfirmCta"),
      danger: true,
    });
  } finally {
    confirming.value = false;
  }
  if (!ok) return;
  applyingKey.value = key;
  emit("update:applying", true);
  try {
    const { data } = await api.post("/owner/apply-template/", {
      template: key,
      with_sample_content: withSampleContent.value,
      ...(typeChange ? { confirm_business_type_change: true } : {}),
    });
    // force: the template just rewrote the theme + business_type, so a still-"fresh"
    // cached meta is stale — bypass the SWR freshness short-circuit.
    await tenant.fetchMeta({ force: true });
    toast.show(
      t("ownerTemplates.applied", { dishes: data.created_dishes, categories: data.created_categories }),
      "success",
    );
    // Sample content is seeded as draft so it can never go live untouched —
    // tell the owner it needs review + deliberate publishing.
    if (data.sample_content_draft && data.created_dishes > 0) {
      toast.show(t("ownerTemplates.appliedDraftNote"), "info");
    }
    emit("applied", data);
  } catch {
    // A3-36 / C-06: never surface the raw backend detail — translated generic.
    toast.show(t("ownerTemplates.applyFailed"), "error");
  } finally {
    applyingKey.value = "";
    emit("update:applying", false);
  }
};
</script>
