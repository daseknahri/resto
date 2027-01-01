<template>
  <section class="space-y-3" :aria-label="t('confirmCentre.title')">
    <!-- Metrics strip: counts always beside percentages (truth rule) -->
    <div class="ui-panel flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 text-sm">
      <span class="font-semibold text-white">
        {{ t("confirmCentre.waiting", { n: header.waiting_total }) }}
        <span v-if="header.waiting_snoozed" class="font-normal text-slate-400">
          {{ t("confirmCentre.waitingSnoozed", { n: header.waiting_snoozed }) }}
        </span>
      </span>
      <span v-if="metrics" class="text-slate-300">
        {{ t("confirmCentre.rate") }}:
        <template v-if="metrics.rate_sample_floor_met && metrics.confirmation_rate !== null">
          {{ Math.round(metrics.confirmation_rate * 100) }}%
          ({{ metrics.confirmed_n }}/{{ metrics.decided_n }})
        </template>
        <template v-else>
          {{ t("confirmCentre.rateCounts", { confirmed: metrics.confirmed_n, decided: metrics.decided_n }) }}
        </template>
      </span>
      <span v-if="metrics && metrics.avg_confirm_seconds !== null" class="text-slate-300">
        {{ t("confirmCentre.avgTime", { time: durationLabel(metrics.avg_confirm_seconds) }) }}
        <span class="text-slate-500">({{ metrics.confirm_time_sample_n }})</span>
      </span>
      <span class="ms-auto inline-flex gap-1" role="group" :aria-label="t('confirmCentre.period')">
        <button
          v-for="p in periods"
          :key="p"
          type="button"
          class="ui-touch-target rounded-full px-2.5 py-1 text-xs font-semibold"
          :class="period === p ? 'bg-amber-500/20 text-amber-200' : 'text-slate-400 hover:text-slate-200'"
          :aria-pressed="period === p"
          @click="setPeriod(p)"
        >
          {{ t(`confirmCentre.period_${p}`) }}
        </button>
      </span>
    </div>

    <!-- Filter chips -->
    <div class="flex flex-wrap gap-2" role="group" :aria-label="t('confirmCentre.filters')">
      <button
        v-for="f in filters"
        :key="f.key"
        type="button"
        class="ui-touch-target rounded-full border px-3 py-1.5 text-sm font-semibold"
        :class="filter === f.key
          ? 'border-amber-400/60 bg-amber-500/15 text-amber-100'
          : 'border-slate-700 text-slate-300'"
        :aria-pressed="filter === f.key"
        @click="filter = f.key; loadQueue()"
      >
        {{ t(`confirmCentre.filter_${f.key}`) }} ({{ f.count }})
      </button>
    </div>

    <p v-if="loading" class="text-sm text-slate-400">{{ t("common.loading") }}</p>
    <p v-else-if="!orders.length" class="ui-panel px-4 py-6 text-center text-sm text-slate-300">
      {{ emptyLabel }}
    </p>

    <article
      v-for="o in orders"
      :key="o.id"
      class="ui-panel space-y-2 px-4 py-3"
      :class="isSnoozed(o) ? 'opacity-75' : ''"
    >
      <div class="flex flex-wrap items-center gap-2 text-sm">
        <span class="font-mono font-bold text-white">{{ o.order_number }}</span>
        <span class="text-slate-400">{{ ageLabel(o) }}</span>
        <span
          v-if="o.is_new_customer"
          class="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-bold text-emerald-200"
        >{{ t("confirmCentre.newCustomer") }}</span>
        <span
          v-else-if="o.prior_cancelled_count"
          class="rounded-full bg-red-500/15 px-2 py-0.5 text-[11px] font-bold text-red-200"
        >{{ t("confirmCentre.priorCancelled", { n: o.prior_cancelled_count }) }}</span>
        <span class="ms-auto font-semibold text-white">
          <template v-if="o.quote && !o.quote_price">{{ t("confirmCentre.quote") }}</template>
          <template v-else>{{ formatPrice(Number(o.total || 0)) }}</template>
        </span>
      </div>
      <p class="text-sm text-slate-300">
        {{ o.customer_name }}<span v-if="o.customer_phone"> · <span dir="ltr">{{ o.customer_phone }}</span></span>
      </p>
      <p class="text-xs text-slate-400">{{ itemsLabel(o) }}</p>
      <p v-if="addressLabel(o)" class="text-xs text-slate-300">
        {{ addressLabel(o) }}
      </p>
      <p v-if="o.customer_note" class="text-xs italic text-slate-400">
        &laquo; {{ o.customer_note }} &raquo;
      </p>
      <p
        v-if="o.amount_to_collect !== null && o.amount_to_collect !== undefined"
        class="text-xs font-semibold text-slate-200"
        data-testid="collect-line"
      >
        <template v-if="Number(o.amount_to_collect) > 0">
          {{ t("confirmCentre.collect", { amount: formatPrice(Number(o.amount_to_collect)) }) }}
          <span v-if="Number(o.delivery_fee) > 0" class="font-normal text-slate-400">
            {{ t("confirmCentre.inclDeliveryFee", { amount: formatPrice(Number(o.delivery_fee)) }) }}
          </span>
          <span v-if="Number(o.wallet_amount_paid) > 0" class="font-normal text-slate-400">
            {{ t("confirmCentre.alreadyPaidPart", { amount: formatPrice(Number(o.wallet_amount_paid)) }) }}
          </span>
        </template>
        <template v-else>{{ t("confirmCentre.alreadyPaid") }}</template>
      </p>
      <p v-if="o.attempt_count" class="text-xs text-slate-400">
        {{ t("confirmCentre.attempts", { n: o.attempt_count }) }}
        <span v-if="o.next_callback_at">
          · {{ t("confirmCentre.callbackAt", { time: formatDateTime(o.next_callback_at) }) }}
        </span>
      </p>
      <p v-if="scheduledBeforeCallback(o)" class="text-xs font-semibold text-amber-300">
        {{ t("confirmCentre.scheduledBeforeCallback") }}
      </p>

      <!-- P0-5 devis price door: unpriced quote cannot confirm;
           owner answers with a price, then confirms (convert). -->
      <div v-if="o.quote && !o.quote_price" class="flex flex-wrap items-end gap-2 pt-1">
        <label class="flex flex-col gap-1 text-xs font-semibold text-slate-300">
          {{ t("confirmCentre.quotePriceLabel") }}
          <input
            v-model="quotePriceInputs[o.id]"
            data-testid="quote-price-input"
            type="text"
            inputmode="decimal"
            autocomplete="off"
            :placeholder="t('confirmCentre.quotePricePlaceholder')"
            class="ui-touch-target w-36 rounded-full border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white"
          >
        </label>
        <button
          type="button"
          data-testid="quote-price-submit"
          class="ui-touch-target ui-press rounded-full bg-amber-500 px-4 py-2 text-sm font-bold text-slate-950 disabled:opacity-50"
          :disabled="busyId === o.id || !String(quotePriceInputs[o.id] || '').trim()"
          @click="submitQuotePrice(o)"
        >
          {{ t("confirmCentre.quotePriceButton") }}
        </button>
      </div>
      <p v-else-if="o.quote && o.quote_price" class="text-xs font-semibold text-amber-200">
        {{ t("confirmCentre.quotePriced", { amount: formatPrice(Number(o.quote_price)) }) }}
      </p>

      <div class="flex flex-wrap items-center gap-2 pt-1">
        <button
          type="button"
          class="ui-touch-target ui-press rounded-full bg-emerald-600 px-4 py-2 text-sm font-bold text-white disabled:opacity-50"
          :disabled="busyId === o.id || (o.quote && !o.quote_price)"
          @click="confirmOrder(o)"
        >
          {{ t("confirmCentre.confirm") }}
        </button>
        <a
          v-if="o.customer_phone"
          :href="`tel:${o.customer_phone}`"
          class="ui-touch-target ui-btn-outline inline-flex items-center rounded-full px-3 py-2 text-sm font-semibold"
          @click="logContact(o, 'call_started', 'call')"
        >{{ t("confirmCentre.call") }}</a>
        <a
          v-if="o.customer_phone"
          :href="whatsappUrl(o)"
          target="_blank"
          rel="noopener"
          class="ui-touch-target ui-btn-outline inline-flex items-center rounded-full px-3 py-2 text-sm font-semibold"
          @click="logContact(o, 'whatsapp_opened', 'whatsapp')"
        >WhatsApp</a>
        <button
          v-if="isSnoozed(o)"
          type="button"
          class="ui-touch-target ui-btn-outline rounded-full px-3 py-2 text-sm font-semibold disabled:opacity-50"
          :disabled="busyId === o.id"
          @click="postAttempt(o, 'snooze_cleared')"
        >
          {{ t("confirmCentre.callNow") }}
        </button>
        <span class="relative">
          <button
            type="button"
            class="ui-touch-target ui-btn-outline rounded-full px-3 py-2 text-sm font-semibold disabled:opacity-50"
            :disabled="busyId === o.id"
            :aria-expanded="menuFor === o.id"
            @click="menuFor = menuFor === o.id ? null : o.id"
          >
            {{ t("confirmCentre.noAnswer") }} ▾
          </button>
          <span
            v-if="menuFor === o.id"
            class="absolute bottom-full start-0 z-20 mb-1 flex w-56 flex-col rounded-xl border border-slate-700 bg-slate-900 p-1 shadow-xl"
          >
            <input
              v-model="noteInputs[o.id]"
              data-testid="attempt-note-input"
              type="text"
              maxlength="500"
              autocomplete="off"
              :placeholder="t('confirmCentre.notePlaceholder')"
              class="ui-touch-target mb-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            >
            <button
              v-for="s in snoozes"
              :key="`na-${s}`"
              type="button"
              class="ui-touch-target rounded-lg px-3 py-2 text-start text-sm text-slate-100 hover:bg-slate-800"
              @click="postAttempt(o, 'no_answer', s)"
            >
              {{ t(`confirmCentre.snooze_${s}`) }}
            </button>
            <span class="my-1 border-t border-slate-800" />
            <button
              v-for="s in snoozes"
              :key="`cb-${s}`"
              type="button"
              class="ui-touch-target rounded-lg px-3 py-2 text-start text-sm text-slate-300 hover:bg-slate-800"
              @click="postAttempt(o, 'callback_later', s)"
            >
              {{ t("confirmCentre.callbackLater") }} · {{ t(`confirmCentre.snooze_${s}`) }}
            </button>
            <span class="my-1 border-t border-slate-800" />
            <button
              type="button"
              class="ui-touch-target rounded-lg px-3 py-2 text-start text-sm text-slate-100 hover:bg-slate-800"
              @click="toggleHistory(o)"
            >
              {{ t("confirmCentre.history") }}
            </button>
            <button
              type="button"
              class="ui-touch-target rounded-lg px-3 py-2 text-start text-sm text-red-300 hover:bg-slate-800"
              @click="cancelOrder(o, false)"
            >
              {{ t("confirmCentre.cancel") }}
            </button>
            <button
              type="button"
              class="ui-touch-target rounded-lg px-3 py-2 text-start text-sm text-red-300 hover:bg-slate-800"
              @click="cancelOrder(o, true)"
            >
              {{ t("confirmCentre.unreachable") }}
            </button>
          </span>
        </span>
      </div>

      <div v-if="historyFor === o.id" class="space-y-1 border-t border-slate-800 pt-2 text-xs text-slate-300">
        <p v-if="o.prior_orders_count !== null && o.prior_orders_count !== undefined" class="text-slate-400">
          {{ t("confirmCentre.priorOrders", { n: o.prior_orders_count }) }}
          <span v-if="o.customer_since">· {{ t("confirmCentre.customerSince", { date: formatDateTime(o.customer_since) }) }}</span>
        </p>
        <p v-for="a in history" :key="a.id">
          {{ formatDateTime(a.created_at) }} ·
          {{ t(`confirmCentre.outcome_${a.outcome}`) }}
          <span v-if="a.actor_label">· {{ a.actor_label }}</span>
          <span v-if="a.snooze_until">· {{ t("confirmCentre.callbackAt", { time: formatDateTime(a.snooze_until) }) }}</span>
          <span v-if="a.note">· {{ a.note }}</span>
        </p>
        <p v-if="!history.length" class="text-slate-500">{{ t("confirmCentre.noHistory") }}</p>
      </div>
    </article>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import api from "../lib/api";
import { toWaPhone } from "../lib/phone";
import { useI18n } from "../composables/useI18n";
import { useToastStore } from "../stores/toast";

const emit = defineEmits(["due-count", "changed"]);
const { t, formatDateTime, formatPrice } = useI18n();
const toast = useToastStore();

const periods = ["today", "7d", "30d"];
const snoozes = ["1h", "3h", "tomorrow"];
const period = ref("today");
const filter = ref("due");
const loading = ref(false);
const busyId = ref(null);
const menuFor = ref(null);
const historyFor = ref(null);
const history = ref([]);
const orders = ref([]);
const quotePriceInputs = ref({});
const noteInputs = ref({});
const metrics = ref(null);
const header = ref({ waiting_total: 0, waiting_due: 0, waiting_snoozed: 0 });

const filters = computed(() => [
  { key: "due", count: header.value.waiting_due },
  { key: "snoozed", count: header.value.waiting_snoozed },
  { key: "all", count: header.value.waiting_total },
]);

const emptyLabel = computed(() => {
  if (filter.value === "due" && header.value.waiting_snoozed > 0) {
    return t("confirmCentre.emptyDueSnoozed", { n: header.value.waiting_snoozed });
  }
  if (filter.value === "snoozed") return t("confirmCentre.emptySnoozed");
  return t("confirmCentre.emptyAll");
});

const isSnoozed = (o) =>
  Boolean(o.next_callback_at) && new Date(o.next_callback_at) > new Date();

const scheduledBeforeCallback = (o) =>
  Boolean(o.scheduled_for && o.next_callback_at)
  && new Date(o.scheduled_for) < new Date(o.next_callback_at);

const itemsLabel = (o) =>
  (o.items_summary || []).map((i) => `${i.qty}× ${i.name}`).join(" · ");

const addressLabel = (o) =>
  [o.delivery_quarter, o.delivery_address, o.delivery_landmark,
   o.delivery_instructions]
    .map((v) => String(v || "").trim()).filter(Boolean).join(" \u00b7 ");

const ageLabel = (o) => {
  const mins = Math.max(0, Math.round((o.age_seconds || 0) / 60));
  if (mins < 60) return t("confirmCentre.ageMinutes", { n: mins });
  return t("confirmCentre.ageHours", { n: Math.round(mins / 60) });
};

const durationLabel = (seconds) => {
  const mins = Math.round(seconds / 60);
  if (mins < 60) return t("confirmCentre.ageMinutes", { n: mins });
  return t("confirmCentre.ageHours", { n: Math.round(mins / 60) });
};

const whatsappUrl = (o) => {
  // Priced devis: the prefilled reply carries the answered amount.
  const text = encodeURIComponent(o.quote && o.quote_price
    ? t("confirmCentre.whatsappQuoteText", {
        name: o.customer_name || "", number: o.order_number,
        amount: formatPrice(Number(o.quote_price)) })
    : t("confirmCentre.whatsappText", { name: o.customer_name || "", number: o.order_number }));
  return `https://wa.me/${toWaPhone(o.customer_phone)}?text=${text}`;
};

const newKey = () =>
  (globalThis.crypto?.randomUUID
    ? globalThis.crypto.randomUUID()
    : `cc-${Date.now()}-${Math.random().toString(16).slice(2)}`);

async function loadQueue() {
  loading.value = true;
  try {
    const { data } = await api.get("/owner/orders/confirmation-queue/", {
      params: { state: filter.value, page_size: 50 },
    });
    orders.value = data.results || [];
    header.value = data.header || header.value;
    emit("due-count", header.value.waiting_due);
  } catch {
    // Keep last known state; the orders list below stays usable.
  } finally {
    loading.value = false;
  }
}

async function loadMetrics() {
  try {
    const { data } = await api.get("/owner/orders/confirmation-metrics/", {
      params: { period: period.value },
    });
    metrics.value = data;
    if (data.header) {
      header.value = data.header;
      emit("due-count", header.value.waiting_due);
    }
  } catch {
    metrics.value = null;
  }
}

function setPeriod(p) {
  period.value = p;
  loadMetrics();
}

async function refresh() {
  await Promise.all([loadQueue(), loadMetrics()]);
  emit("changed");
}

function removeCard(id) {
  orders.value = orders.value.filter((o) => o.id !== id);
}

async function postAttempt(o, outcome, snooze = null) {
  menuFor.value = null;
  busyId.value = o.id;
  try {
    const note = String(noteInputs.value[o.id] || "").trim();
    const { data } = await api.post(
      `/owner/orders/${o.id}/confirmation-attempts/`,
      { outcome, snooze, channel: "call", idempotency_key: newKey(),
        ...(note ? { note } : {}) });
    if (note) noteInputs.value[o.id] = "";
    if (data.header) {
      header.value = data.header;
      emit("due-count", header.value.waiting_due);
    }
    if (outcome === "snooze_cleared") {
      toast.show(t("confirmCentre.toastCleared"), "success");
    } else if (data.order?.next_callback_at) {
      toast.show(t("confirmCentre.toastSnoozed", {
        time: formatDateTime(data.order.next_callback_at) }), "success");
    }
    await refresh();
  } catch (err) {
    if (err?.response?.status === 409) {
      removeCard(o.id);
      toast.show(t("confirmCentre.toastAlreadyDecided"), "info");
      await refresh();
    } else {
      toast.show(t("confirmCentre.actionFailed"), "error");
    }
  } finally {
    busyId.value = null;
  }
}

function logContact(o, outcome, channel) {
  // Fire-and-forget history tap: never block the tel:/wa.me
  // navigation, never toast on failure (the call matters more).
  api.post(`/owner/orders/${o.id}/confirmation-attempts/`, {
    outcome, channel, idempotency_key: newKey(),
  }).catch(() => {});
}

async function submitQuotePrice(o) {
  menuFor.value = null;
  busyId.value = o.id;
  try {
    await api.post(`/owner/orders/${o.id}/quote-price/`, {
      amount: String(quotePriceInputs.value[o.id] || "").trim(),
      idempotency_key: newKey(),
    });
    toast.show(t("confirmCentre.toastQuotePriced", { number: o.order_number }), "success");
    await refresh();
  } catch (err) {
    if (err?.response?.data?.code === "quote_price_required") {
      toast.show(t("confirmCentre.quotePriceRequired"), "error");
    } else {
      toast.show(t("confirmCentre.actionFailed"), "error");
    }
    await refresh();
  } finally {
    busyId.value = null;
  }
}

async function confirmOrder(o) {
  menuFor.value = null;
  busyId.value = o.id;
  try {
    await api.patch(`/owner/orders/${o.id}/status/`, {
      status: "confirmed",
      confirmation_call: true,
      channel: "call",
      idempotency_key: newKey(),
    });
    removeCard(o.id);
    toast.show(t("confirmCentre.toastConfirmed", { number: o.order_number }), "success");
    await refresh();
  } catch {
    toast.show(t("confirmCentre.actionFailed"), "error");
    await refresh();
  } finally {
    busyId.value = null;
  }
}

async function cancelOrder(o, unreachable) {
  menuFor.value = null;
  busyId.value = o.id;
  try {
    await api.patch(`/owner/orders/${o.id}/status/`, {
      status: "cancelled",
      channel: "call",
      ...(unreachable ? { confirmation_outcome: "unreachable" } : {}),
      idempotency_key: newKey(),
    });
    removeCard(o.id);
    toast.show(t("confirmCentre.toastCancelled", { number: o.order_number }), "info");
    await refresh();
  } catch {
    toast.show(t("confirmCentre.actionFailed"), "error");
    await refresh();
  } finally {
    busyId.value = null;
  }
}

async function toggleHistory(o) {
  menuFor.value = null;
  if (historyFor.value === o.id) {
    historyFor.value = null;
    return;
  }
  try {
    const { data } = await api.get(`/owner/orders/${o.id}/confirmation-attempts/`);
    history.value = data.results || [];
    historyFor.value = o.id;
  } catch {
    toast.show(t("confirmCentre.actionFailed"), "error");
  }
}

onMounted(refresh);
</script>
