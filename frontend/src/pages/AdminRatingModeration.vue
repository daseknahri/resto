<template>
  <div class="mx-auto w-full max-w-3xl space-y-4 px-4 py-6">
    <header class="space-y-1">
      <h1 class="text-2xl font-bold text-slate-100">{{ t("adminRatings.title") }}</h1>
      <p class="text-sm text-slate-400">{{ t("adminRatings.subtitle") }}</p>
    </header>

    <p v-if="loading" class="text-sm text-slate-400">{{ t("common.loading") }}</p>
    <p v-else-if="error" class="text-sm text-red-300" role="alert">{{ t("adminRatings.error") }}</p>
    <p v-else-if="!reports.length" class="text-sm text-slate-400">{{ t("adminRatings.empty") }}</p>

    <article
      v-for="r in reports"
      :key="r.id"
      class="space-y-2 rounded-2xl border border-slate-700/60 bg-slate-900/60 p-4"
    >
      <div class="flex flex-wrap items-center gap-2 text-sm">
        <span class="font-semibold text-slate-100">{{ r.tenant_name || r.tenant_slug }}</span>
        <span class="text-amber-400">{{ "★".repeat(r.score) }}<span class="text-slate-700">{{ "★".repeat(5 - r.score) }}</span></span>
        <span class="rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[11px] font-semibold text-amber-300">{{ reasonLabel(r.reason) }}</span>
        <span class="font-mono text-xs text-slate-500">#{{ r.order_number }}</span>
      </div>
      <p v-if="r.comment" class="rounded-lg bg-slate-950/60 px-3 py-2 text-sm italic text-slate-300">{{ r.comment }}</p>
      <p class="text-xs text-slate-500">{{ t("adminRatings.reportedBy", { email: r.reported_by || "—" }) }} · {{ formatDate(r.created_at) }}</p>
      <div class="flex flex-wrap gap-2 pt-1">
        <button
          type="button"
          class="ui-btn-outline ui-touch-target px-3 py-1.5 text-xs font-semibold disabled:opacity-40"
          :disabled="actingId === r.id"
          data-testid="admin-rating-restore"
          @click="act(r, 'restore')"
        >{{ t("adminRatings.restore") }}</button>
        <button
          type="button"
          class="ui-touch-target rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-1.5 text-xs font-semibold text-red-300 disabled:opacity-40"
          :disabled="actingId === r.id"
          data-testid="admin-rating-hide"
          @click="act(r, 'confirm_hide')"
        >{{ t("adminRatings.confirmHide") }}</button>
      </div>
    </article>
  </div>
</template>

<script setup>
import { onMounted, ref } from "vue";
import { useI18n } from "../composables/useI18n";
import api from "../lib/api";
import { useToastStore } from "../stores/toast";

const { t, currentLocale } = useI18n();
const toast = useToastStore();
const reports = ref([]);
const loading = ref(false);
const error = ref(false);
const actingId = ref(null);

const reasonLabel = (reason) =>
  t(`adminRatings.reason${reason ? reason[0].toUpperCase() + reason.slice(1) : "Other"}`);

const formatDate = (iso) => {
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
  } catch { return iso || ""; }
};

const load = async () => {
  loading.value = true;
  error.value = false;
  try {
    const res = await api.get("/admin/rating-moderation/");
    reports.value = res.data?.results ?? [];
  } catch {
    error.value = true;
  } finally {
    loading.value = false;
  }
};

const act = async (r, action) => {
  actingId.value = r.id;
  try {
    await api.post(`/admin/rating-moderation/${r.id}/action/`, { action });
    reports.value = reports.value.filter((x) => x.id !== r.id);
    toast.show(t("adminRatings.done"), "success");
  } catch {
    toast.show(t("adminRatings.error"), "error");
    load();
  } finally {
    actingId.value = null;
  }
};

onMounted(load);
</script>
