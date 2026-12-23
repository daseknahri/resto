<template>
  <!-- Readiness skeleton while loading -->
  <div v-if="loading" role="status" class="ui-section-band animate-pulse space-y-3 p-3 sm:space-y-4 sm:p-4" aria-busy="true" :aria-label="t('ownerHome.launchProgress')">
    <div class="flex items-center justify-between gap-3">
      <div class="h-3.5 w-28 rounded bg-slate-700/60" />
      <div class="h-3.5 w-10 rounded bg-slate-700/60" />
    </div>
    <div class="h-2 rounded-full bg-slate-800" />
    <div class="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
      <div v-for="i in 5" :key="i" class="ui-readiness-item flex items-center justify-between gap-3">
        <div class="h-3 flex-1 rounded bg-slate-700/50" />
        <div class="h-5 w-14 shrink-0 rounded-full bg-slate-700/40" />
      </div>
    </div>
  </div>

  <!-- Load failure — show an error + Retry, never a false "0% / everything
       missing" checklist (B-38). A network failure must not make an established
       restaurant look unlaunched. -->
  <div
    v-else-if="loadError"
    role="alert"
    class="ui-section-band ui-reveal space-y-2 p-3 sm:p-4"
  >
    <p class="text-sm text-red-300">{{ t("ownerHome.readinessLoadError") }}</p>
    <button
      class="ui-btn-outline ui-press px-3 py-1.5 text-xs"
      @click="load"
    >
      {{ t("common.retry") }}
    </button>
  </div>

  <!-- Setup progress: hidden once complete (100%) so an established restaurant gets a
       cleaner dashboard. The component stays mounted to keep feeding dish data upward. -->
  <article
    v-else-if="readinessScore < 100"
    class="ui-section-band ui-reveal space-y-3 p-3 sm:space-y-4 sm:p-4"
    aria-labelledby="readiness-heading"
    aria-live="polite"
  >
    <div class="flex items-center justify-between gap-3">
      <div class="min-w-0">
        <p class="ui-kicker">{{ t("ownerHome.launchChecklist") }}</p>
        <h2 id="readiness-heading" class="mt-0.5 text-base font-semibold text-white">{{ t("ownerHome.launchProgress") }}</h2>
      </div>
      <span
        class="tabular-nums text-sm font-semibold text-[var(--color-secondary)]"
        aria-hidden="true"
      >
        {{ readinessScore }}%
      </span>
    </div>

    <div
      class="h-2 overflow-hidden rounded-full bg-slate-800"
      role="progressbar"
      :aria-valuenow="readinessScore"
      aria-valuemin="0"
      aria-valuemax="100"
      :aria-label="t('ownerHome.launchProgress')"
    >
      <div
        class="h-full rounded-full bg-[var(--color-secondary)] transition-all duration-[var(--motion-slow)]"
        :style="{ width: `${readinessScore}%` }"
      />
    </div>

    <ul role="list" class="grid list-none gap-2 p-0 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
      <li
        v-for="(item, index) in readinessItems"
        :key="item.label"
        class="ui-readiness-item ui-reveal flex items-start justify-between gap-3"
        :data-complete="item.ready"
        :data-warning="!item.ready"
        :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
      >
        <div class="flex min-w-0 items-start gap-3">
          <span class="ui-readiness-dot mt-1 shrink-0" aria-hidden="true" />
          <div class="min-w-0">
            <p class="text-[13px] font-medium text-slate-100 sm:text-sm">{{ item.label }}</p>
            <RouterLink
              v-if="item.to"
              :to="item.to"
              :aria-label="`${item.actionLabel} — ${item.label}`"
              class="mt-1.5 inline-flex min-h-[44px] items-center text-[11px] text-brand-secondary hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)] sm:text-xs"
            >
              {{ item.actionLabel }}
            </RouterLink>
          </div>
        </div>
        <span
          class="ui-status-pill shrink-0"
          :class="item.ready ? 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300' : 'border-amber-500/30 bg-amber-500/15 text-amber-300'"
        >
          {{ item.ready ? t("ownerHome.ready") : t("ownerHome.missing") }}
        </span>
      </li>
    </ul>
  </article>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "../composables/useI18n";
import api from "../lib/api";
import { countCustomerVisible } from "../lib/menuVisibility";
import { toWaPhone } from "../lib/phone";
import { useTenantStore } from "../stores/tenant";

const { t } = useI18n();
const tenant = useTenantStore();

// ── Own loading state — independent of the parent page ───────────────────────
const loading = ref(true);
// True only when the categories/dishes fetch itself failed (distinct from a
// legitimately empty menu) — see the catch in load().
const loadError = ref(false);
const categoriesCount = ref(0);
const dishesCount = ref(0);
// Customer-visible counts for the checklist (paused section/category rows
// are published but invisible — StepPublish/publish gate count visible).
// Null until loaded / when the sections fetch fails: fall back to published.
const visibleCategoriesCount = ref(null);
const visibleDishesCount = ref(null);

// Expose counts so the parent can pass them to the dish availability panel
// without that panel having to fetch again.
const emit = defineEmits(["loaded", "error"]);

// ── Readiness derived from local data + tenant profile ────────────────────────
const profile = computed(() => tenant.meta?.profile || {});
const published = computed(() => profile.value?.is_menu_published === true);

// Same definitions as StepPublish readiness (A3-46/A3-09): brand needs a
// tagline AND a contact that resolves (menu-only: a wa.me number), theme
// needs a real logo/hero — default colours made it always-ready here.
const hasContact = computed(() => {
  const p = profile.value || {};
  const contact = tenant.isMenuOnlyMode
    ? Boolean(toWaPhone(p.whatsapp || "") || toWaPhone(p.phone || ""))
    : Boolean((p.phone || "").trim() || (p.whatsapp || "").trim());
  return Boolean((p.tagline || "").trim() && contact);
});
const hasTheme = computed(() =>
  Boolean(
    (profile.value?.logo_url || "").trim() ||
    (profile.value?.hero_url || "").trim()
  )
);
const checklistCategories = computed(() => visibleCategoriesCount.value ?? categoriesCount.value);
const checklistDishes = computed(() => visibleDishesCount.value ?? dishesCount.value);

// Free-delivery trap: delivery on with no fee set quotes/charges 0
// (backend delivery_pricing_configured: flat, base, or per-km > 0).
const deliveryOk = computed(() => {
  const p = profile.value || {};
  return (
    p.delivery_enabled === false ||
    Number(p.delivery_fee) > 0 ||
    Number(p.delivery_base_fee) > 0 ||
    Number(p.delivery_per_km) > 0
  );
});

const readinessScore = computed(() => {
  const checks = [
    hasContact.value,
    hasTheme.value,
    checklistCategories.value > 0,
    checklistDishes.value > 0,
    deliveryOk.value,
    published.value,
  ];
  return Math.round((checks.filter(Boolean).length / checks.length) * 100);
});

const readinessItems = computed(() => [
  {
    label: t("ownerHome.brandContactPresent"),
    ready: hasContact.value,
    to: hasContact.value ? "" : "/owner/profile",
    actionLabel: t("ownerHome.readinessActionContact"),
  },
  {
    label: t("ownerHome.themeConfigured"),
    ready: hasTheme.value,
    to: hasTheme.value ? "" : "/owner/profile?tab=theme",
    actionLabel: t("ownerHome.readinessActionTheme"),
  },
  {
    label: t("ownerHome.categoriesAdded"),
    ready: checklistCategories.value > 0,
    to: checklistCategories.value > 0 ? "" : "/owner/menu-builder?tab=categories",
    actionLabel: t("ownerHome.readinessActionCategories"),
  },
  {
    label: t("ownerHome.dishesAdded"),
    ready: checklistDishes.value > 0,
    to: checklistDishes.value > 0 ? "" : "/owner/menu-builder?tab=dishes",
    actionLabel: t("ownerHome.readinessActionDishes"),
  },
  {
    label: t("ownerHome.deliveryConfigured"),
    ready: deliveryOk.value,
    to: deliveryOk.value ? "" : "/owner/profile?tab=publish",
    actionLabel: t("ownerHome.readinessActionDelivery"),
  },
  {
    label: t("ownerHome.menuPublished"),
    ready: published.value,
    to: published.value ? "/browse" : "/owner/profile?tab=publish",
    actionLabel: published.value ? t("ownerLayout.publicPreview") : t("ownerHome.readinessActionPublish"),
  },
]);

// ── Fetch categories + dishes counts independently ────────────────────────────
const load = async () => {
  loading.value = true;
  loadError.value = false;
  try {
    // Fetch enough dish fields to compute sold-out count — needed by the
    // alerts strip in the parent without triggering a second dishes fetch.
    const [cats, dishes, sections] = await Promise.all([
      api.get("/categories/", { timeout: 5000 }),
      api.get("/dishes/", { timeout: 5000 }),
      // Sections only refine the checklist counts; their failure must not
      // fail the whole readiness load (fall back to published counts).
      api.get("/super-categories/", { timeout: 5000 }).catch(() => null),
    ]);
    const catList = Array.isArray(cats.data) ? cats.data : [];
    const dishList = Array.isArray(dishes.data) ? dishes.data : [];
    // B-38: count PUBLISHED items only — unpublished drafts are not "added"
    // yet, so a menu of drafts must not score as ready.
    categoriesCount.value = catList.filter((c) => c.is_published).length;
    dishesCount.value = dishList.filter((d) => d.is_published).length;
    if (sections && Array.isArray(sections.data)) {
      const visible = countCustomerVisible({
        superCategories: sections.data,
        categories: catList,
        dishes: dishList,
      });
      visibleCategoriesCount.value = visible.categories;
      visibleDishesCount.value = visible.dishes;
    } else {
      visibleCategoriesCount.value = null;
      visibleDishesCount.value = null;
    }
    const soldOutCount = dishList.filter((d) => d.is_published && !d.is_available).length;

    // Build slug → name maps so siblings can resolve analytics slugs to labels
    const categoryNameBySlug = Object.fromEntries(
      catList.map((c) => [c.slug, c.name]).filter(([s]) => s)
    );
    const dishNameBySlug = Object.fromEntries(
      dishList.map((d) => [d.slug, d.name]).filter(([s]) => s)
    );

    emit("loaded", {
      categoriesCount: categoriesCount.value,
      dishesCount: dishesCount.value,
      soldOutCount,
      categoryNameBySlug,
      dishNameBySlug,
      // Pass the raw dish list so the dish panel can use it as initial data
      // without triggering a second /dishes/ fetch when the user opens the panel.
      dishesData: dishList,
    });
  } catch {
    // B-38: a fetch failure is NOT an empty restaurant. Do not emit "loaded"
    // with all-zero counts — that rendered a false 0% with every item
    // "missing". Emit an error instead; the parent keeps its previous counts
    // (initially 0 with no checklist shown) and this component shows Retry.
    loadError.value = true;
    emit("error");
  } finally {
    loading.value = false;
  }
};

onMounted(load);

// Expose load() so the parent's manual-refresh button can re-fetch readiness
// data (counts, sold-out count, name maps) along with everything else.
defineExpose({ load });
</script>
