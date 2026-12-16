<template>
  <section v-if="kpis" class="ui-panel space-y-2 p-4" aria-labelledby="menu-only-renewal-title">
    <div class="flex flex-wrap items-start justify-between gap-2">
      <div class="min-w-0 space-y-1">
        <p id="menu-only-renewal-title" class="ui-kicker">{{ t("menuAnalytics.renewalTitle") }}</p>
        <p class="text-sm leading-relaxed text-slate-200">
          {{ t("menuAnalytics.renewalBody", { days: kpis.days, views: kpis.menuViews, orders: kpis.ordersStarted }) }}
        </p>
      </div>
      <RouterLink
        :to="{ name: 'owner-menu-analytics' }"
        class="ui-btn-outline ui-press inline-flex shrink-0 items-center gap-1.5 px-3 py-1.5 text-xs ui-touch-target"
      >
        <AppIcon name="chart" class="h-3.5 w-3.5" aria-hidden="true" />
        <span>{{ t("menuAnalytics.viewAll") }}</span>
      </RouterLink>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { RouterLink } from "vue-router";
import AppIcon from "./AppIcon.vue";
import api from "../lib/api";
import { deriveMenuAnalytics } from "../lib/menuAnalytics";
import { useI18n } from "../composables/useI18n";

const { t } = useI18n();
const summary = ref(null);
const kpis = computed(() => (summary.value ? deriveMenuAnalytics(summary.value) : null));

// Best-effort card: a failed fetch hides the card instead of erroring the
// menu builder (the full analytics page owns the error/retry state).
onMounted(async () => {
  try {
    const { data } = await api.get("/analytics/summary/", { params: { days: 30 } });
    summary.value = data;
  } catch {
    summary.value = null;
  }
});
</script>
