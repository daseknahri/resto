<script setup>
import { computed, ref } from "vue";
import { useI18n } from "../composables/useI18n";
import { useTableSessionStore } from "../stores/tableSession";

// P3 session panel: rounds on one bill, waiter confirm for unsigned rounds,
// split seat/item/equal, cash/card/wallet settle, clean. Eye-gated UI.
const props = defineProps({
  session: { type: Object, required: true },
});
const emit = defineEmits(["changed"]);
const { t } = useI18n();
const store = useTableSessionStore();
const splitMode = ref("full");
const shares = ref(2);
const busy = ref(false);
const pickedItems = ref([]);
const payError = ref(null);

const pending = computed(() =>
  (props.session.rounds || []).filter(
    (r) => r.confirm_state === "pending_confirm"
  )
);
const canClean = computed(() =>
  ["paid", "dirty"].includes(props.session.status)
);

async function run(fn) {
  if (busy.value) return; // double-tap guard: one tender at a time
  busy.value = true;
  payError.value = null;
  try {
    const out = await fn();
    if (out && out.errorCode && !out.queued) payError.value = out.errorCode;
    else if (out?.queued) payError.value = "queued_offline";
    emit("changed");
  } catch (err) {
    payError.value = err?.response?.data?.code || "action_failed";
  } finally {
    busy.value = false;
  }
}
const confirm = (orderId) => run(() => store.confirmRound(orderId));
const reject = (orderId) => run(() => store.rejectRound(orderId));
const askBill = () => run(() => store.action(props.session.id, "ask-bill"));
const clean = () => run(() => store.action(props.session.id, "clean"));
const payCash = (extra = {}) =>
  run(() =>
    store.pay(props.session.id, {
      method: "cash",
      splitMode: splitMode.value,
      shares: splitMode.value === "equal" ? shares.value : null,
      itemIds: splitMode.value === "item" ? pickedItems.value : null,
      ...extra,
    })
  );
const billableItems = computed(() =>
  (props.session.rounds || [])
    .filter((r) => r.confirm_state !== "pending_confirm")
    .flatMap((r) => (r.items || []).filter((i) => !i.is_voided && !i.is_comped))
);
const showSplit = () =>
  run(() =>
    store.fetchSplit(props.session.id, splitMode.value, {
      shares: shares.value,
    })
  );
</script>

<template>
  <section class="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-3 space-y-3">
    <header class="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h3 class="text-sm font-bold text-slate-100">
          {{ session.table_label }} ·
          {{ t(`tableSession.state_${session.status}`) }}
        </h3>
        <p class="text-xs text-slate-400">
          {{ t("tableSession.bill") }}: {{ session.bill.total }} ·
          {{ t("tableSession.paid") }}: {{ session.bill.paid }} ·
          {{ t("tableSession.balance") }}: {{ session.bill.balance }}
        </p>
      </div>
      <div class="flex gap-1.5">
        <button
          v-if="session.status === 'dining'"
          class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white"
          :disabled="busy"
          @click="askBill"
        >
          {{ t("tableSession.askBill") }}
        </button>
        <button
          v-if="canClean"
          class="ui-touch-target rounded-lg bg-emerald-600 px-3 text-xs font-semibold text-white"
          :disabled="busy"
          @click="clean"
        >
          {{ t("tableSession.clean") }}
        </button>
      </div>
    </header>

    <div
      v-for="round in pending"
      :key="round.order_id"
      class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-2"
    >
      <span class="text-xs text-amber-100">
        {{ t("tableSession.pendingConfirm", { guest: round.participant_label || t("tableSession.guest") }) }}
        · {{ round.total }}
      </span>
      <span class="flex gap-1.5">
        <button
          class="ui-touch-target rounded-lg bg-emerald-600 px-3 text-xs font-semibold text-white"
          :disabled="busy"
          @click="confirm(round.order_id)"
        >
          {{ t("tableSession.confirm") }}
        </button>
        <button
          class="ui-touch-target rounded-lg bg-rose-600 px-3 text-xs font-semibold text-white"
          :disabled="busy"
          @click="reject(round.order_id)"
        >
          {{ t("tableSession.reject") }}
        </button>
      </span>
    </div>

    <ol class="space-y-1.5">
      <li
        v-for="round in session.rounds || []"
        :key="round.order_id"
        class="flex justify-between text-xs text-slate-300"
      >
        <span>
          {{ t("tableSession.round", { n: round.round_number }) }} ·
          {{ round.participant_label || (round.signed ? t("tableSession.signed") : t("tableSession.guest")) }}
          · {{ round.status }}
        </span>
        <span>{{ round.total }}</span>
      </li>
    </ol>

    <div v-if="session.bill.balance !== '0.00'" class="flex flex-wrap items-center gap-2">
      <label class="text-xs text-slate-300">
        {{ t("tableSession.split") }}
        <select v-model="splitMode" class="ml-1 rounded bg-slate-800 px-2 py-1">
          <option value="full">{{ t("tableSession.splitFull") }}</option>
          <option value="seat">{{ t("tableSession.splitSeat") }}</option>
          <option value="item">{{ t("tableSession.splitItem") }}</option>
          <option value="equal">{{ t("tableSession.splitEqual") }}</option>
        </select>
      </label>
      <input
        v-if="splitMode === 'equal'"
        v-model.number="shares"
        type="number"
        min="2"
        max="50"
        class="w-16 rounded bg-slate-800 px-2 py-1 text-xs text-white"
        :aria-label="t('tableSession.shares')"
      />
      <button
        v-if="splitMode !== 'full'"
        class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white"
        :disabled="busy"
        @click="showSplit"
      >
        {{ t("tableSession.showSplit") }}
      </button>
      <button
        class="ui-touch-target rounded-lg bg-emerald-600 px-3 text-xs font-semibold text-white"
        :disabled="busy"
        @click="payCash"
      >
        {{ t("tableSession.payCash") }}
      </button>
      <span class="text-[11px] text-slate-500">
        {{ t("tableSession.walletOnlineOnly") }}
      </span>
      <p v-if="payError" class="w-full text-xs text-rose-300">{{ payError }}</p>
      <div v-if="splitMode === 'item'" class="w-full space-y-1">
        <label v-for="it in billableItems" :key="it.id" class="flex gap-2 text-xs text-slate-300">
          <input v-model="pickedItems" type="checkbox" :value="it.id" />
          {{ it.dish_name }} · {{ it.amount }}
        </label>
      </div>
      <div v-if="store.split?.seats" class="flex w-full flex-wrap gap-1.5">
        <button
          v-for="seat in store.split.seats" :key="seat.split_key"
          class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white disabled:opacity-40"
          :disabled="busy || seat.paid"
          @click="payCash({ splitKey: seat.split_key })">
          {{ seat.seat }} · {{ seat.amount }}
        </button>
      </div>
      <div v-if="store.split?.shares" class="flex w-full flex-wrap gap-1.5">
        <button
          v-for="share in store.split.shares" :key="share.split_key"
          class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white disabled:opacity-40"
          :disabled="busy || share.paid"
          @click="payCash({ splitKey: share.split_key })">
          {{ share.index }} · {{ share.amount }}
        </button>
      </div>
    </div>
  </section>
</template>
