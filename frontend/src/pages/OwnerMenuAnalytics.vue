<template>
  <div class="space-y-4">
    <div class="ui-toolbar-band space-y-2.5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="min-w-0">
          <h2 class="ui-display truncate text-base font-semibold text-white sm:text-lg">{{ t("menuAnalytics.title") }}</h2>
          <p class="ui-subtle text-xs">{{ t("menuAnalytics.subtitle") }}</p>
        </div>
        <button
          type="button"
          class="ui-btn-outline ui-press inline-flex shrink-0 items-center gap-1.5 px-3 py-1.5 text-xs ui-touch-target"
          :disabled="exporting"
          @click="exportCsv"
        >
          <AppIcon name="download" class="h-3.5 w-3.5" aria-hidden="true" />
          <span>{{ exporting ? t("menuAnalytics.exporting") : t("ownerAnalytics.exportCsv") }}</span>
        </button>
      </div>
      <div class="ui-segmented" role="group" :aria-label="t('menuAnalytics.periodLabel')">
        <button
          v-for="d in periods"
          :key="d"
          type="button"
          class="ui-segmented-button flex-1 ui-touch-target"
          :data-active="days === d"
          :aria-pressed="days === d"
          @click="setDays(d)"
        >
          {{ t("menuAnalytics.periodDays", { days: d }) }}
        </button>
      </div>
    </div>

    <div v-if="loading" class="grid grid-cols-2 gap-3" aria-busy="true">
      <div v-for="i in 4" :key="i" class="ui-panel animate-pulse space-y-2 p-4">
        <div class="h-3 w-20 rounded bg-slate-700/50" />
        <div class="h-7 w-14 rounded bg-slate-700/60" />
      </div>
    </div>

    <div v-else-if="error" class="ui-panel space-y-3 p-4" role="alert">
      <p class="text-sm text-red-300">{{ t("menuAnalytics.loadFailed") }}</p>
      <button type="button" class="ui-btn-outline ui-press px-3 py-1.5 text-xs ui-touch-target" @click="load">
        {{ t("common.retry") }}
      </button>
    </div>

    <template v-else-if="kpis">
      <!-- Renewal-proof summary: the sentence the owner renews on. -->
      <section class="ui-panel space-y-1.5 p-4" aria-labelledby="menu-analytics-renewal">
        <p id="menu-analytics-renewal" class="ui-kicker">{{ t("menuAnalytics.renewalTitle") }}</p>
        <p class="text-sm leading-relaxed text-slate-200">
          {{ t("menuAnalytics.renewalBody", { days: kpis.days, views: kpis.menuViews, orders: kpis.ordersStarted }) }}
        </p>
        <p class="ui-subtle text-xs">{{ t("menuAnalytics.honestyNote") }}</p>
      </section>

      <div class="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div class="ui-panel space-y-1 p-4">
          <p class="ui-stat-label">{{ t("menuAnalytics.menuViews") }}</p>
          <p class="text-2xl font-bold tabular-nums text-white">{{ kpis.menuViews }}</p>
          <p class="ui-subtle text-[11px]">{{ t("menuAnalytics.menuViewsHint") }}</p>
        </div>
        <div class="ui-panel space-y-1 p-4">
          <p class="ui-stat-label">{{ t("menuAnalytics.ordersStarted") }}</p>
          <p class="text-2xl font-bold tabular-nums text-white">{{ kpis.ordersStarted }}</p>
          <p class="ui-subtle text-[11px]">{{ t("menuAnalytics.ordersStartedHint") }}</p>
        </div>
        <div class="ui-panel space-y-1 p-4">
          <p class="ui-stat-label">{{ t("menuAnalytics.handoffRate") }}</p>
          <p class="text-2xl font-bold tabular-nums text-white">{{ kpis.handoffRatePct === null ? "—" : `${kpis.handoffRatePct}%` }}</p>
          <p class="ui-subtle text-[11px]">{{ t("menuAnalytics.handoffRateHint") }}</p>
        </div>
        <div class="ui-panel space-y-1 p-4">
          <p class="ui-stat-label">{{ t("menuAnalytics.dishViews") }}</p>
          <p class="text-2xl font-bold tabular-nums text-white">{{ kpis.dishViews }}</p>
          <p class="ui-subtle text-[11px]">{{ t("menuAnalytics.dishViewsHint") }}</p>
        </div>
      </div>

      <section class="ui-panel space-y-3 p-4" aria-labelledby="menu-analytics-join">
        <h3 id="menu-analytics-join" class="text-sm font-semibold text-white">{{ t("menuAnalytics.joinTitle") }}</h3>
        <dl class="grid grid-cols-3 gap-3 text-center">
          <div class="space-y-0.5">
            <dt class="ui-subtle text-[11px]">{{ t("menuAnalytics.joinViews") }}</dt>
            <dd class="text-lg font-bold tabular-nums text-white">{{ kpis.joinPromptViews }}</dd>
          </div>
          <div class="space-y-0.5">
            <dt class="ui-subtle text-[11px]">{{ t("menuAnalytics.joinClicks") }}</dt>
            <dd class="text-lg font-bold tabular-nums text-white">{{ kpis.joinPromptClicks }}</dd>
          </div>
          <div class="space-y-0.5">
            <dt class="ui-subtle text-[11px]">{{ t("menuAnalytics.joinCompletes") }}</dt>
            <dd class="text-lg font-bold tabular-nums text-white">{{ kpis.joinCompletes }}</dd>
          </div>
        </dl>
        <p class="ui-subtle text-xs">{{ t("menuAnalytics.joinHint") }}</p>
      </section>

      <section v-if="kpis.topDishes.length" class="ui-panel space-y-3 p-4" aria-labelledby="menu-analytics-top">
        <h3 id="menu-analytics-top" class="text-sm font-semibold text-white">{{ t("menuAnalytics.topDishes") }}</h3>
        <ol class="space-y-2">
          <li v-for="(dish, i) in kpis.topDishes" :key="dish.dish_slug" class="flex items-center justify-between gap-3 text-sm">
            <span class="min-w-0 truncate text-slate-200">{{ i + 1 }}. {{ dish.label || dish.dish_slug }}</span>
            <span class="shrink-0 tabular-nums text-slate-400">{{ dish.count }}</span>
          </li>
        </ol>
      </section>

      <p v-if="!kpis.hasActivity" class="ui-panel p-4 text-sm leading-relaxed text-slate-300">
        {{ t("menuAnalytics.emptyState") }}
      </p>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import AppIcon from "../components/AppIcon.vue";
import api from "../lib/api";
import { deriveMenuAnalytics } from "../lib/menuAnalytics";
import { useI18n } from "../composables/useI18n";
import { useToastStore } from "../stores/toast";

const { t } = useI18n();
const toast = useToastStore();

const periods = [7, 30, 90];
const days = ref(30);
const summary = ref(null);
const loading = ref(true);
const error = ref(false);
const exporting = ref(false);
// Heavy54-A: sequence guard so a slow earlier period load cannot
// overwrite the period the owner switched to.
let loadSeq = 0;

const kpis = computed(() => (summary.value ? deriveMenuAnalytics(summary.value) : null));

const load = async () => {
  const seq = ++loadSeq;
  const daysValue = days.value;
  loading.value = true;
  error.value = false;
  try {
    const { data } = await api.get("/analytics/summary/", { params: { days: daysValue } });
    if (seq !== loadSeq) return;
    summary.value = data;
  } catch {
    if (seq === loadSeq) error.value = true;
  } finally {
    if (seq === loadSeq) loading.value = false;
  }
};

const setDays = (d) => {
  if (days.value === d) return;
  days.value = d;
  load();
};

const exportCsv = async () => {
  if (exporting.value) return;
  exporting.value = true;
  // Heavy54-A: capture the period up front — the filename was re-read
  // at completion, so a period switch mid-export misnamed the CSV.
  const daysValue = days.value;
  try {
    const resp = await api.get("/owner/analytics/export/", {
      params: { days: daysValue },
      responseType: "blob",
    });
    const url = URL.createObjectURL(new Blob([resp.data], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `menu-analytics-${daysValue}d.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    toast.show(t("ownerAnalytics.exportDone"), "success", 3000);
  } catch {
    toast.show(t("ownerAnalytics.exportFailed"), "error");
  } finally {
    exporting.value = false;
  }
};

onMounted(load);
</script>
