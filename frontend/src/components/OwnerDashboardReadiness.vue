<template>
  <!-- Readiness skeleton while loading -->
  <div v-if="loading" role="status" class="ui-section-band animate-pulse space-y-3 p-3 sm:space-y-4 sm:p-4" aria-busy="true" :aria-label="t('ownerHome.launchProgress')">
    <div class="flex items-center justify-between gap-3">
      <div class="h-3.5 w-28 rounded bg-slate-700/60" />
      <div class="h-3.5 w-10 rounded bg-slate-700/60" />
    </div>
    <div class="h-2 rounded-full bg-slate-800" />
    <div class="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      <div v-for="i in hub ? 7 : 6" :key="i" class="ui-readiness-item flex items-center justify-between gap-3">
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

  <!-- Setup progress (amin 7-step): hidden once complete OR once the core
       (published + product + WhatsApp + first order) is done, so an
       established tenant is not nagged forever for polish steps. The
       component stays mounted to keep feeding dish data upward. -->
  <article
    v-else-if="!setupSettled || hub"
    class="ui-section-band ui-reveal space-y-3 p-3 sm:space-y-4 sm:p-4"
    aria-labelledby="readiness-heading"
    aria-live="polite"
  >
    <div class="flex items-center justify-between gap-3">
      <div class="min-w-0">
        <p class="ui-kicker">{{ t("ownerHome.launchChecklist") }}</p>
        <h2 id="readiness-heading" class="mt-0.5 text-base font-semibold text-white">{{ t("ownerHome.launchProgress") }}</h2>
      </div>
      <span class="shrink-0 text-end">
        <span
          class="tabular-nums text-sm font-semibold text-[var(--color-secondary)]"
          aria-hidden="true"
        >
          {{ readinessScore }}%
        </span>
        <span class="block text-[11px] text-slate-400">
          {{ t(stepsLeft === 1 ? "ownerHome.setupStepsLeft_one" : "ownerHome.setupStepsLeft_other", { count: stepsLeft }) }}
        </span>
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

    <ul v-if="!hub" role="list" class="grid list-none gap-2 p-0 sm:grid-cols-2 lg:grid-cols-3">
      <li
        v-for="(item, index) in readinessItems"
        :key="item.key"
        class="ui-readiness-item ui-reveal flex items-start justify-between gap-3"
        :class="item.isNext ? 'ring-1 ring-[var(--color-secondary)]' : ''"
        :data-complete="item.ready"
        :data-warning="!item.ready"
        :data-next-step="item.isNext ? 'true' : undefined"
        :aria-current="item.isNext ? 'step' : undefined"
        :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
      >
        <div class="flex min-w-0 items-start gap-3">
          <span class="ui-readiness-dot mt-1 shrink-0" aria-hidden="true" />
          <div class="min-w-0">
            <!-- Deterministic next step: exactly one card is marked and its
                 action is the primary CTA. No separate banner — the header
                 already shows steps-left and every card already deep-links,
                 so a banner would only repeat this card. -->
            <p
              v-if="item.isNext"
              class="text-[10px] font-semibold uppercase tracking-wide text-[var(--color-secondary)]"
            >
              {{ t("ownerHome.setupNextStep") }}
            </p>
            <p class="text-[13px] font-medium text-slate-100 sm:text-sm">{{ item.label }}</p>
            <RouterLink
              v-if="item.to"
              :to="item.to"
              :aria-label="item.isNext ? `${t('ownerHome.setupNextStep')}: ${item.actionLabel} — ${item.label}` : `${item.actionLabel} — ${item.label}`"
              class="mt-1.5 inline-flex min-h-[44px] items-center text-[11px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)] sm:text-xs"
              :class="item.isNext
                ? 'rounded-full bg-[var(--color-secondary)] px-3 font-semibold text-black hover:opacity-90'
                : 'text-brand-secondary hover:underline'"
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

    <!-- Hub variant (MenuPro, 29 Dec): ONE list, not checklist + a second
         static step list with a different mapping. Same derivation as the
         card, rendered as go-live rows: done / next / missing per row,
         one primary CTA on the next step, text links elsewhere. The hub
         keeps showing it when settled — it is the permanent map, and the
         QR card below it is the share surface (firstOrder row anchors
         there; analytics stays a secondary link on that row). -->
    <ol
      v-if="hub"
      role="list"
      class="list-none space-y-2 p-0"
      :aria-label="t('menuPro.stepsLabel')"
    >
      <li
        v-for="(item, index) in readinessItems"
        :key="item.key"
        class="flex flex-col gap-3 rounded-2xl border border-slate-700/60 bg-slate-900/40 p-3 sm:flex-row sm:items-center sm:p-4"
        :class="item.isNext ? 'ring-1 ring-[var(--color-secondary)]' : ''"
        :data-testid="`menu-pro-step-${item.key}`"
        :data-complete="item.ready"
        :data-next-step="item.isNext ? 'true' : undefined"
        :aria-current="item.isNext ? 'step' : undefined"
      >
        <span
          class="grid h-8 w-8 shrink-0 place-items-center rounded-full text-sm font-bold"
          :class="item.ready
            ? 'bg-emerald-500/20 text-emerald-300'
            : 'bg-[var(--color-secondary)] text-black'"
          aria-hidden="true"
        >{{ item.ready ? "\u2713" : index + 1 }}</span>
        <div class="min-w-0 flex-1">
          <h3 class="text-sm font-semibold" :class="item.ready ? 'text-slate-300' : 'text-white'">
            {{ item.label }}
          </h3>
          <p class="mt-0.5 text-[13px] leading-relaxed text-slate-400">{{ item.body }}</p>
          <div class="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1">
            <a
              v-if="item.anchor"
              :href="item.anchor"
              :aria-label="item.isNext ? `${t('ownerHome.setupNextStep')}: ${item.actionLabel} \u2014 ${item.label}` : `${item.actionLabel} \u2014 ${item.label}`"
              class="inline-flex min-h-[44px] items-center text-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]"
              :class="item.isNext
                ? 'rounded-full bg-[var(--color-secondary)] px-3 font-semibold text-black hover:opacity-90'
                : 'font-semibold text-brand-secondary hover:underline'"
            >{{ item.actionLabel }}</a>
            <RouterLink
              v-else
              :to="item.to"
              :aria-label="item.isNext ? `${t('ownerHome.setupNextStep')}: ${item.actionLabel} \u2014 ${item.label}` : `${item.actionLabel} \u2014 ${item.label}`"
              class="inline-flex min-h-[44px] items-center text-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]"
              :class="item.isNext
                ? 'rounded-full bg-[var(--color-secondary)] px-3 font-semibold text-black hover:opacity-90'
                : 'font-semibold text-brand-secondary hover:underline'"
            >{{ item.actionLabel }}</RouterLink>
            <RouterLink
              v-if="item.secondaryTo"
              :to="item.secondaryTo"
              class="inline-flex min-h-[44px] items-center text-xs font-semibold text-slate-300 underline"
            >{{ item.secondaryLabel }}</RouterLink>
          </div>
        </div>
        <span
          class="ui-status-pill shrink-0 self-start sm:self-center"
          :class="item.ready
            ? 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300'
            : item.isNext
              ? 'border-[var(--color-secondary)]/50 bg-[var(--color-secondary)]/15 text-[var(--color-secondary)]'
              : 'border-amber-500/30 bg-amber-500/15 text-amber-300'"
        >
          {{ item.ready ? t("ownerHome.ready") : item.isNext ? t("ownerHome.setupNextStep") : t("ownerHome.missing") }}
        </span>
      </li>
    </ol>
  </article>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "../composables/useI18n";
import api from "../lib/api";
import { deriveMenuAnalytics } from "../lib/menuAnalytics";
import { countCustomerVisible } from "../lib/menuVisibility";
import { buildSetupChecklist, isSetupSettled, nextSetupStep } from "../lib/setupChecklist";
import { useOrderStore } from "../stores/order";
import { useTenantStore } from "../stores/tenant";

// hub=true renders the single-list MenuPro hub variant (see template):
// same derivation, go-live rows, never hides when settled.
const props = defineProps({ hub: { type: Boolean, default: false } });
const hub = props.hub;

const { t } = useI18n();
const tenant = useTenantStore();
const order = useOrderStore();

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
// Published, non-demo dishes — the checklist fallback when the sections
// fetch fails. Demo rows are seeded sample content, never the owner's
// first product, so they must not tick the product step.
const publishedOwnDishesCount = ref(0);
// First-order signals, both fail-soft (a failed probe leaves the step
// unticked, never errors the card): P1 WhatsApp orders started (30d) from
// the analytics summary; P2/P3 any in-system order (history probe below,
// plus the layout-polled order store read reactively in hasOrder).
const ordersStarted30d = ref(0);
// All-time handoffs for the first-order tick (never unticks); stays 0
// when an older backend does not send it — checklist falls back to 30d.
const ordersStartedEver = ref(0);
const historyHasOrder = ref(false);

// Expose counts so the parent can pass them to the dish availability panel
// without that panel having to fetch again.
const emit = defineEmits(["loaded", "error", "checklist"]);

// ── Amin 6-step checklist derived from local data + tenant profile ───────────
const profile = computed(() => tenant.meta?.profile || {});
const checklistCategories = computed(() => visibleCategoriesCount.value ?? categoriesCount.value);
const checklistDishes = computed(() => visibleDishesCount.value ?? publishedOwnDishesCount.value);
const hasOrder = computed(
  () => historyHasOrder.value || order.orders.length > 0 || order.historyOrders.length > 0
);

const checklist = computed(() =>
  buildSetupChecklist({
    profile: profile.value,
    visibleDishes: checklistDishes.value,
    visibleCategories: checklistCategories.value,
    isMenuOnly: tenant.isMenuOnlyMode,
    ordersStarted30d: ordersStarted30d.value,
    ordersStartedEver: ordersStartedEver.value,
    hasOrder: hasOrder.value,
  })
);
const readinessScore = computed(() => checklist.value.score);
const stepsLeft = computed(() => checklist.value.stepsLeft);
const setupSettled = computed(() => isSetupSettled(checklist.value));

// Literal t() calls per step (i18n usage verifier reads literals); the lib
// owns ready/to, this map owns wording. firstOrder wording differs by
// product: P1 shares the menu to start a WhatsApp order, P2/P3 view orders.
const stepCopy = computed(() => ({
  product: { label: t("ownerHome.setupStepProduct"), actionLabel: t("ownerHome.setupActionProduct"), body: t("menuPro.stepProductsBody") },
  logo: { label: t("ownerHome.setupStepLogo"), actionLabel: t("ownerHome.setupActionLogo"), body: t("menuPro.stepDesignBody") },
  design: { label: t("ownerHome.setupStepDesign"), actionLabel: t("ownerHome.setupActionDesign"), body: t("menuPro.stepDesignBody") },
  about: { label: t("ownerHome.setupStepAbout"), actionLabel: t("ownerHome.setupActionAbout"), body: t("menuPro.stepAboutWhatsappBody") },
  whatsapp: { label: t("ownerHome.setupStepWhatsapp"), actionLabel: t("ownerHome.setupActionWhatsapp"), body: t("menuPro.stepAboutWhatsappBody") },
  publish: { label: t("ownerHome.setupStepPublish"), actionLabel: t("ownerHome.setupActionPublish"), body: t("menuPro.stepPublishBody") },
  firstOrder: {
    label: t("ownerHome.setupStepFirstOrder"),
    actionLabel: tenant.isMenuOnlyMode
      ? t("ownerHome.setupActionFirstOrderShare")
      : t("ownerHome.setupActionFirstOrderOrders"),
    body: t("menuPro.stepShareBody"),
  },
}));

const nextStepKey = computed(() => nextSetupStep(checklist.value)?.key || null);

const readinessItems = computed(() =>
  checklist.value.steps.map((step) => ({
    key: step.key,
    label: stepCopy.value[step.key].label,
    body: stepCopy.value[step.key].body,
    ready: step.ready,
    isNext: step.key === nextStepKey.value,
    // Deep-link every step (done steps too — the owner may still want to
    // revisit the exact place, e.g. swap the logo). On the hub the
    // first-order/share action anchors to the QR card on the same page
    // instead of leaving for the launch page; analytics (the old hub
    // step 6) stays reachable as a secondary link on that row.
    to: step.to,
    anchor: hub && step.key === "firstOrder" && tenant.isMenuOnlyMode ? "#menu-pro-qr" : null,
    secondaryTo:
      hub && step.key === "firstOrder" && tenant.isMenuOnlyMode
        ? "/owner/menu-analytics"
        : null,
    secondaryLabel: t("menuPro.stepFirstOrdersCta"),
    actionLabel: stepCopy.value[step.key].actionLabel,
  }))
);

// ── First-order probe (fail-soft, never blocks the checklist) ────────────────
const probeFirstOrder = async () => {
  try {
    if (tenant.isMenuOnlyMode) {
      const { data } = await api.get("/analytics/summary/", {
        params: { days: 30 },
        timeout: 5000,
      });
      const derived = deriveMenuAnalytics(data);
      ordersStarted30d.value = derived.ordersStarted;
      ordersStartedEver.value = derived.ordersStartedEver ?? 0;
    } else if (!hasOrder.value) {
      // Store first (layout poll / orders page may already hold orders);
      // only probe history when the store is empty. limit=1: existence only.
      const { data } = await api.get("/owner/orders/", {
        params: { mode: "history", limit: 1, offset: 0 },
        timeout: 5000,
      });
      const results = Array.isArray(data?.results) ? data.results : [];
      historyHasOrder.value = results.length > 0 || Number(data?.total) > 0;
    }
  } catch {
    // Silent: the step simply stays unticked until a later load succeeds.
  }
};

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
      probeFirstOrder(),
    ]);
    const catList = Array.isArray(cats.data) ? cats.data : [];
    const dishList = Array.isArray(dishes.data) ? dishes.data : [];
    // B-38: count PUBLISHED items only — unpublished drafts are not "added"
    // yet, so a menu of drafts must not score as ready.
    categoriesCount.value = catList.filter((c) => c.is_published).length;
    dishesCount.value = dishList.filter((d) => d.is_published).length;
    publishedOwnDishesCount.value = dishList.filter(
      (d) => d.is_published && d.is_demo !== true
    ).length;
    if (sections && Array.isArray(sections.data)) {
      const visible = countCustomerVisible({
        superCategories: sections.data,
        categories: catList,
        // Demo dishes are customer-visible sample rows; exclude them from
        // the checklist count only — the emitted counts below stay as-is.
        dishes: dishList.filter((d) => d.is_demo !== true),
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

// Simple-home summary (29 Dec 2026): OwnerHome shows ONE next action —
// this checklist's next step while unsettled. Emit only after a real
// load (never from the empty pre-load counts, which would flash a
// false "add products" step at an established tenant), and re-emit
// when the derivation moves (e.g. first order lands via the store).
watch(
  [checklist, loading, loadError],
  () => {
    if (loading.value || loadError.value) return;
    const next = readinessItems.value.find((item) => item.isNext) || null;
    emit("checklist", {
      settled: setupSettled.value,
      stepsLeft: stepsLeft.value,
      score: readinessScore.value,
      next: next
        ? {
            key: next.key,
            to: next.to,
            label: next.label,
            body: next.body,
            actionLabel: next.actionLabel,
          }
        : null,
    });
  },
  { immediate: true }
);

onMounted(load);

// Expose load() so the parent's manual-refresh button can re-fetch readiness
// data (counts, sold-out count, name maps) along with everything else.
defineExpose({ load });
</script>
