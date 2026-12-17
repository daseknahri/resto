<template>
  <div class="mx-auto w-full max-w-6xl space-y-5 px-3 py-5 sm:px-4">
    <header class="space-y-1">
      <h1 class="ui-display text-2xl font-semibold text-white">{{ t("adminBilling.title") }}</h1>
      <p class="ui-subtle text-sm">{{ t("adminBilling.subtitle") }}</p>
    </header>

    <div class="flex flex-wrap gap-2">
      <button
        v-for="f in filters"
        :key="f"
        type="button"
        class="ui-pill-nav"
        :data-active="filter === f"
        @click="filter = f"
      >
        {{ f === "" ? t("adminBilling.filterAll") : f }}
      </button>
    </div>

    <p v-if="message" role="status" class="text-sm text-emerald-300">{{ message }}</p>
    <p v-if="error" role="alert" class="text-sm text-red-300">{{ error }}</p>
    <p v-if="!loading && !visible.length" class="text-sm text-slate-400">{{ t("adminBilling.empty") }}</p>

    <div class="space-y-3">
      <article v-for="inv in visible" :key="inv.id" class="ui-panel-soft space-y-3 p-4">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p class="font-semibold text-white">{{ inv.tenant_name }} <span class="text-slate-400">({{ inv.tenant_slug }})</span></p>
            <p class="text-xs text-slate-400">
              {{ t("adminBilling.period") }}: {{ inv.period_start }} → {{ inv.period_end }} ·
              {{ t("adminBilling.due") }}: {{ inv.due_date }} · {{ inv.plan_code }}
            </p>
            <p v-if="inv.recorded_by" class="text-xs text-slate-500">
              {{ t("adminBilling.recordedBy") }}: {{ inv.recorded_by }} · {{ inv.paid_at }} ·
              {{ inv.payment_method === "bank_transfer" ? t("adminBilling.methodWire") : t("adminBilling.methodCash") }}
            </p>
          </div>
          <div class="text-end">
            <p class="text-lg font-bold tabular-nums text-white">{{ inv.amount }} {{ inv.currency }}</p>
            <span class="ui-status-pill">{{ inv.status }}</span>
          </div>
        </div>
        <div v-if="inv.status !== 'paid'" class="flex flex-wrap items-center gap-2">
          <select
            v-model="methods[inv.id]"
            class="ui-input max-w-[12rem] text-sm"
            :aria-label="t('adminBilling.method')"
          >
            <option value="cash">{{ t("adminBilling.methodCash") }}</option>
            <option value="bank_transfer">{{ t("adminBilling.methodWire") }}</option>
          </select>
          <input
            v-model.trim="notes[inv.id]"
            type="text"
            class="ui-input max-w-xs text-sm"
            :placeholder="t('adminBilling.note')"
            :aria-label="t('adminBilling.note')"
          />
          <button
            type="button"
            class="ui-btn-primary ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="recordingId === inv.id"
            @click="recordCash(inv)"
          >
            {{ recordingId === inv.id ? t("adminBilling.recording") : t("adminBilling.recordPayment") }}
          </button>
        </div>
      </article>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import api from "../lib/api";
import { useI18n } from "../composables/useI18n";

const { t } = useI18n();
const invoices = ref([]);
const loading = ref(true);
const filter = ref("");
const filters = ["", "due", "overdue", "suspended", "paid"];
const notes = reactive({});
const methods = reactive({});
const recordingId = ref(null);
const message = ref("");
const error = ref("");

const visible = computed(() =>
  filter.value ? invoices.value.filter((i) => i.status === filter.value) : invoices.value,
);

const load = async () => {
  loading.value = true;
  error.value = "";
  try {
    const { data } = await api.get("/admin/billing/invoices/");
    invoices.value = data.invoices || [];
  } catch {
    error.value = t("adminBilling.failed");
  } finally {
    loading.value = false;
  }
};

const recordCash = async (inv) => {
  recordingId.value = inv.id;
  message.value = "";
  error.value = "";
  try {
    await api.post(`/admin/billing/invoices/${inv.id}/record-cash/`, {
      amount: inv.amount,
      note: notes[inv.id] || "",
      method: methods[inv.id] || "cash",
    });
    message.value = t("adminBilling.recordedPayment");
    await load();
  } catch {
    error.value = t("adminBilling.failed");
  } finally {
    recordingId.value = null;
  }
};

onMounted(load);
</script>
