<template>
  <div class="mx-auto w-full max-w-6xl space-y-5 px-3 py-5 sm:px-4">
    <header class="space-y-1">
      <h1 class="ui-display text-2xl font-semibold text-white">{{ t("adminBilling.title") }}</h1>
      <p class="ui-subtle text-sm">{{ t("adminBilling.subtitle") }}</p>
    </header>

    <form class="flex flex-wrap gap-2" @submit.prevent="setSearch">
      <input
        v-model.trim="searchInput"
        type="search"
        class="ui-input max-w-xs text-sm"
        :placeholder="t('adminBilling.searchPlaceholder')"
        :aria-label="t('adminBilling.searchPlaceholder')"
      />
      <button type="submit" class="ui-btn-outline ui-touch-target px-4 py-2 text-sm">
        {{ t("adminBilling.search") }}
      </button>
    </form>

    <div class="flex flex-wrap gap-2">
      <button
        v-for="f in filters"
        :key="f"
        type="button"
        class="ui-pill-nav"
        :data-active="filter === f"
        :aria-pressed="filter === f"
        @click="setFilter(f)"
      >
        {{ statusLabel(f) }}
      </button>
    </div>

    <p v-if="message" role="status" class="text-sm text-emerald-300">{{ message }}</p>
    <div v-if="error" class="flex flex-wrap items-center gap-3">
      <p role="alert" class="text-sm text-red-300">{{ error }}</p>
      <button type="button" class="ui-btn-outline ui-touch-target px-4 py-2 text-sm" @click="load()">
        {{ t("common.retry") }}
      </button>
    </div>
    <p v-if="loading && !invoices.length" role="status" aria-busy="true" class="text-sm text-slate-400">{{ t("common.loading") }}</p>
    <p v-if="!loading && !invoices.length" class="text-sm text-slate-400">{{ t("adminBilling.empty") }}</p>
    <p v-if="hasMore" class="text-xs text-slate-400">{{ t("adminBilling.showingTruncated", { shown: invoices.length, total }) }}</p>
    <button
      v-if="hasMore"
      type="button"
      class="ui-btn-outline ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
      :disabled="loading"
      @click="loadMore"
    >
      {{ t("adminBilling.loadMore") }}
    </button>

    <div class="space-y-3">
      <article v-for="inv in invoices" :key="inv.id" class="ui-panel-soft space-y-3 p-4">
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
            <span class="ui-status-pill">{{ statusLabel(inv.status) }}</span>
            <span v-if="inv.period_invalid" class="ui-status-pill">{{ t("adminBilling.periodInvalid") }}</span>
            <span v-if="inv.amount_invalid" class="ui-status-pill">{{ t("adminBilling.amountInvalid") }}</span>
            <span v-if="inv.due_date_invalid" class="ui-status-pill">{{ t("adminBilling.dueDateInvalid") }}</span>
          </div>
        </div>
        <p v-if="inv.period_invalid" role="alert" class="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-200">
          {{ t("adminBilling.periodInvalid") }}
        </p>
        <div v-if="inv.status !== 'paid' && inv.status !== 'void'" class="flex flex-wrap items-center gap-2">
          <select
            v-if="!inv.period_invalid && !inv.amount_invalid"
            v-model="methods[inv.id]"
            class="ui-input max-w-[12rem] text-sm"
            :aria-label="t('adminBilling.method')"
          >
            <option value="cash">{{ t("adminBilling.methodCash") }}</option>
            <option value="bank_transfer">{{ t("adminBilling.methodWire") }}</option>
          </select>
          <input
            v-if="!inv.period_invalid && !inv.amount_invalid"
            v-model.trim="notes[inv.id]"
            type="text"
            class="ui-input max-w-xs text-sm"
            :placeholder="t('adminBilling.note')"
            :aria-label="t('adminBilling.note')"
          />
          <button
            v-if="!inv.period_invalid && !inv.amount_invalid"
            type="button"
            class="ui-btn-primary ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="_actionBusy"
            @click="recordCash(inv)"
          >
            {{ recordingId === inv.id ? t("adminBilling.recording") : t("adminBilling.recordPayment") }}
          </button>
          <!-- Next28 A carried: a due_date_invalid row (valid
               period, drifted due date) had no heal door either. -->
          <button
            v-if="inv.period_invalid || inv.due_date_invalid"
            type="button"
            class="ui-btn-primary ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="_actionBusy"
            @click="healInvoice(inv)"
          >
            {{ healingId === inv.id ? t("adminBilling.healing") : t("adminBilling.healPeriod") }}
          </button>
          <!-- Next27 A fresh: an amount_invalid row only offered
               Record, which the backend always refuses until the
               amount is healed -- and no heal-amount door existed. -->
          <button
            v-if="inv.amount_invalid"
            type="button"
            class="ui-btn-primary ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="_actionBusy"
            @click="healAmount(inv)"
          >
            {{ healingAmountId === inv.id ? t("adminBilling.healingAmount") : t("adminBilling.healAmount") }}
          </button>
          <button
            type="button"
            class="ui-btn-outline ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="_actionBusy"
            @click="voidInvoice(inv)"
          >
            {{ voidingId === inv.id ? t("adminBilling.voiding") : t("adminBilling.voidInvoice") }}
          </button>
        </div>
        <div v-if="inv.status === 'void'" class="flex flex-wrap items-center gap-2">
          <!-- Next26 A fresh: a void + period_invalid row only offered
               Reissue, which the backend always refuses until the
               period is healed -- and heal only existed on non-void
               rows, so the row was a dead end here. Heal first;
               reissue appears once the period is valid. -->
          <button
            v-if="inv.period_invalid || inv.due_date_invalid"
            type="button"
            class="ui-btn-primary ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="_actionBusy"
            @click="healInvoice(inv)"
          >
            {{ healingId === inv.id ? t("adminBilling.healing") : t("adminBilling.healPeriod") }}
          </button>
          <button
            v-if="inv.amount_invalid"
            type="button"
            class="ui-btn-primary ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="_actionBusy"
            @click="healAmount(inv)"
          >
            {{ healingAmountId === inv.id ? t("adminBilling.healingAmount") : t("adminBilling.healAmount") }}
          </button>
          <button
            v-if="!inv.period_invalid && !inv.amount_invalid"
            type="button"
            class="ui-btn-outline ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="_actionBusy"
            @click="reissueInvoice(inv)"
          >
            {{ reissuingId === inv.id ? t("adminBilling.reissuing") : t("adminBilling.reissueInvoice") }}
          </button>
        </div>
        <div v-if="inv.status === 'paid'" class="flex flex-wrap items-center gap-2">
          <!-- Next26 A carried: the reverse-payment API exists since
               next18 but paid rows had no door back from this page,
               so a payment recorded on the wrong invoice could not
               be undone here. -->
          <button
            type="button"
            class="ui-btn-outline ui-touch-target px-4 py-2 text-sm disabled:opacity-60"
            :disabled="_actionBusy"
            @click="reversePayment(inv)"
          >
            {{ reversingId === inv.id ? t("adminBilling.reversing") : t("adminBilling.reversePayment") }}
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
import { useConfirmModal } from "../composables/useConfirmModal";
import { usePromptModal } from "../composables/usePromptModal";

const { t } = useI18n();
const { confirm } = useConfirmModal();
const { prompt } = usePromptModal();
const invoices = ref([]);
const loading = ref(true);
const filter = ref("");
const filters = ["", "due", "overdue", "grace", "suspended", "paid", "void"];
const notes = reactive({});
const methods = reactive({});
const recordingId = ref(null);
const voidingId = ref(null);
const healingId = ref(null);
const healingAmountId = ref(null);
const reissuingId = ref(null);
const reversingId = ref(null);
// Heavy47-A: the six per-action locks let record/void/heal/reissue/
// reverse run concurrently across invoices (and same-invoice combos
// the disabled matrix missed, e.g. reverse while heal-amount ran).
// Serialize every ledger action on any lock being held; the prompt
// phase re-checks because a dialog can settle after another action
// started. Buttons disable on the same computed.
const _actionBusy = computed(() =>
  [recordingId, voidingId, healingId, healingAmountId, reissuingId,
    reversingId].some((v) => v.value !== null));

// Raw status codes are English; label them through i18n (uiux23-d).
const STATUS_KEYS = {
  "": "adminBilling.filterAll",
  due: "adminBilling.statusDue",
  overdue: "adminBilling.statusOverdue",
  grace: "adminBilling.statusGrace",
  suspended: "adminBilling.statusSuspended",
  paid: "adminBilling.statusPaid",
  void: "adminBilling.statusVoid",
};
const statusLabel = (status) => t(STATUS_KEYS[status] || "adminBilling.statusDue");
const message = ref("");
const error = ref("");

const total = ref(0);
const hasMore = ref(false);
const nextCursor = ref(null);
const searchInput = ref("");
const search = ref("");
const PAGE_LIMIT = 500;

// Server-side status filter + explicit limit (21 Dec next2 A): the
// ledger endpoint returns unpaid-oldest-first and pages; filtering a
// flat latest-200 client-side hid the oldest suspended arrears once
// the ledger grew past one page.
// Heavy47-A: load sequence guard — a slow filter/search response
// overwrote the newer filter's ledger, and a slow load-more append
// grafted old-filter rows + cursor onto the new filter. Only the
// latest load may apply rows/total/cursor/error/loading.
let _loadSeq = 0;
const load = async (append = false) => {
  const seq = ++_loadSeq;
  loading.value = true;
  error.value = "";
  try {
    // Keyset cursor load-more (next11 A): offset dup/skipped rows
    // when the ledger changed between pages. Offset stays as the
    // first-page / fallback shape.
    const params = { limit: PAGE_LIMIT };
    if (append && nextCursor.value) params.cursor = nextCursor.value;
    else params.offset = append ? invoices.value.length : 0;
    if (filter.value) params.status = filter.value;
    if (search.value) params.q = search.value;
    const { data } = await api.get("/admin/billing/invoices/", { params });
    if (seq !== _loadSeq) return;
    const rows = data.invoices || [];
    invoices.value = append ? [...invoices.value, ...rows] : rows;
    total.value = data.total ?? invoices.value.length;
    hasMore.value = Boolean(data.has_more);
    nextCursor.value = data.next_cursor || null;
  } catch {
    if (seq === _loadSeq) error.value = t("adminBilling.failed");
  } finally {
    if (seq === _loadSeq) loading.value = false;
  }
};

const loadMore = () => load(true);

const setFilter = (f) => {
  filter.value = f;
  load();
};

const setSearch = () => {
  search.value = searchInput.value;
  load();
};

const recordCash = async (inv) => {
  if (_actionBusy.value) return;
  // A misclick must not become a ledger entry (undoing one takes
  // an audited reverse): confirm tenant + amount + method first.
  const method = methods[inv.id] || "cash";
  const ok = await confirm({
    title: t("adminBilling.recordPayment"),
    body: `${inv.tenant_name} (${inv.tenant_slug}) - ${inv.amount} ${inv.currency} - ${
      method === "bank_transfer" ? t("adminBilling.methodWire") : t("adminBilling.methodCash")
    }`,
    confirmLabel: t("adminBilling.recordPayment"),
    danger: false,
  });
  if (!ok || _actionBusy.value) return;
  recordingId.value = inv.id;
  message.value = "";
  error.value = "";
  try {
    await api.post(`/admin/billing/invoices/${inv.id}/record-cash/`, {
      amount: inv.amount,
      note: notes[inv.id] || "",
      method,
    });
    message.value = t("adminBilling.recordedPayment");
    await load();
  } catch (err) {
    // Surface the backend refusal (e.g. already recorded by another
    // method) instead of a generic failure the admin cannot act on.
    error.value = err?.response?.data?.detail || t("adminBilling.failed");
  } finally {
    if (recordingId.value === inv.id) recordingId.value = null;
  }
};

const voidInvoice = async (inv) => {
  if (_actionBusy.value) return;
  // Voiding writes off the period (audited, reason required by the
  // backend): prompt for the reason, which doubles as confirmation.
  const reason = await prompt({
    title: t("adminBilling.voidInvoice"),
    body: `${inv.tenant_name} (${inv.tenant_slug}) - ${inv.amount} ${inv.currency}`,
    label: t("adminBilling.voidPrompt"),
    required: true,
    confirmLabel: t("adminBilling.voidInvoice"),
    danger: true,
  });
  if (!reason || !reason.trim() || _actionBusy.value) return;
  voidingId.value = inv.id;
  message.value = "";
  error.value = "";
  try {
    await api.post(`/admin/billing/invoices/${inv.id}/void/`, {
      reason: reason.trim(),
    });
    message.value = t("adminBilling.voided");
    await load();
  } catch (err) {
    error.value = err?.response?.data?.detail || t("adminBilling.failed");
  } finally {
    if (voidingId.value === inv.id) voidingId.value = null;
  }
};

const healInvoice = async (inv) => {
  if (_actionBusy.value) return;
  // next24 heal surface: next25 A added the flag/banner + heal door
  // with an explicit corrected period end; uiux23-d moved admin
  // dialogs onto the app PromptModal. Integrator union: ask the
  // corrected period end, then the audited reason, both in-app.
  const periodEnd = await prompt({
    title: t("adminBilling.healPeriod"),
    body: `${inv.tenant_name} (${inv.tenant_slug}) - ${inv.period_start} \u2192 ${inv.period_end}`,
    label: t("adminBilling.healPromptEnd"),
    // Next28 A carried: due-date-only heal keeps the period,
    // so default the prompt to the current period end.
    initialValue:
      inv.due_date_invalid && !inv.period_invalid ? inv.period_end : "",
    required: true,
    confirmLabel: t("adminBilling.healPeriod"),
    danger: false,
  });
  if (!periodEnd || !/^\d{4}-\d{2}-\d{2}$/.test(periodEnd.trim())) return;
  const reason = await prompt({
    title: t("adminBilling.healPeriod"),
    body: `${inv.tenant_name} (${inv.tenant_slug}) - ${inv.period_start} \u2192 ${periodEnd.trim()}`,
    label: t("adminBilling.healPromptReason"),
    required: true,
    confirmLabel: t("adminBilling.healPeriod"),
    danger: false,
  });
  if (!reason || !reason.trim() || _actionBusy.value) return;
  healingId.value = inv.id;
  message.value = "";
  error.value = "";
  try {
    await api.post(`/admin/billing/invoices/${inv.id}/heal-period/`, {
      period_end: periodEnd.trim(),
      reason: reason.trim(),
    });
    message.value = t("adminBilling.healed");
    await load();
  } catch (err) {
    error.value = err?.response?.data?.detail || t("adminBilling.failed");
  } finally {
    if (healingId.value === inv.id) healingId.value = null;
  }
};

const reissueInvoice = async (inv) => {
  if (_actionBusy.value) return;
  // Next25 A fresh: the reissue API exists since next19 but void
  // rows had no door back from this page, so an admin void was
  // final here. Prompt for the audited reason (app modal, uiux23-d).
  const reason = await prompt({
    title: t("adminBilling.reissueInvoice"),
    body: `${inv.tenant_name} (${inv.tenant_slug}) - ${inv.amount} ${inv.currency}`,
    label: t("adminBilling.reissuePrompt"),
    required: true,
    confirmLabel: t("adminBilling.reissueInvoice"),
    danger: false,
  });
  if (!reason || !reason.trim() || _actionBusy.value) return;
  reissuingId.value = inv.id;
  message.value = "";
  error.value = "";
  try {
    await api.post(`/admin/billing/invoices/${inv.id}/reissue/`, {
      reason: reason.trim(),
    });
    message.value = t("adminBilling.reissued");
    await load();
  } catch (err) {
    error.value = err?.response?.data?.detail || t("adminBilling.failed");
  } finally {
    if (reissuingId.value === inv.id) reissuingId.value = null;
  }
};

const reversePayment = async (inv) => {
  if (_actionBusy.value) return;
  // Next26 A carried: prompt for the audited reason, like void.
  // Integrator union (uiux23-d): app PromptModal, not window.prompt.
  const reason = await prompt({
    title: t("adminBilling.reversePayment"),
    body: `${inv.tenant_name} (${inv.tenant_slug}) - ${inv.amount} ${inv.currency}`,
    label: t("adminBilling.reversePrompt"),
    required: true,
    confirmLabel: t("adminBilling.reversePayment"),
    danger: true,
  });
  if (!reason || !reason.trim() || _actionBusy.value) return;
  reversingId.value = inv.id;
  message.value = "";
  error.value = "";
  try {
    await api.post(`/admin/billing/invoices/${inv.id}/reverse-payment/`, {
      reason: reason.trim(),
    });
    message.value = t("adminBilling.reversed");
    await load();
  } catch (err) {
    error.value = err?.response?.data?.detail || t("adminBilling.failed");
  } finally {
    if (reversingId.value === inv.id) reversingId.value = null;
  }
};

const healAmount = async (inv) => {
  if (_actionBusy.value) return;
  // Next27 A fresh: prompt for the corrected amount, then the
  // audited reason, like heal-period. Integrator union (uiux23-d):
  // app PromptModal, not window.prompt.
  const amount = await prompt({
    title: t("adminBilling.healAmount"),
    body: `${inv.tenant_name} (${inv.tenant_slug}) - ${inv.currency}`,
    label: t("adminBilling.healAmountPrompt"),
    required: true,
    confirmLabel: t("adminBilling.healAmount"),
    danger: false,
  });
  if (!amount || !/^\d+(\.\d{1,2})?$/.test(amount.trim())) return;
  const reason = await prompt({
    title: t("adminBilling.healAmount"),
    body: `${inv.tenant_name} (${inv.tenant_slug})`,
    label: t("adminBilling.healAmountReasonPrompt"),
    required: true,
    confirmLabel: t("adminBilling.healAmount"),
    danger: false,
  });
  if (!reason || !reason.trim() || _actionBusy.value) return;
  healingAmountId.value = inv.id;
  message.value = "";
  error.value = "";
  try {
    await api.post(`/admin/billing/invoices/${inv.id}/heal-amount/`, {
      amount: amount.trim(),
      reason: reason.trim(),
    });
    message.value = t("adminBilling.amountHealed");
    await load();
  } catch (err) {
    error.value = err?.response?.data?.detail || t("adminBilling.failed");
  } finally {
    if (healingAmountId.value === inv.id) healingAmountId.value = null;
  }
};

onMounted(load);
</script>
