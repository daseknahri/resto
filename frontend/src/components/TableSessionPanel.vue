<script setup>
import { computed, ref, watch } from "vue";
import { useI18n } from "../composables/useI18n";
import { useTableSessionStore } from "../stores/tableSession";

// P3 session panel: rounds on one bill, waiter confirm for unsigned rounds,
// split seat/item/equal, cash/card/wallet settle, clean. Eye-gated UI.
// Uiux23C: the waiter confirms EVERY guest round at the table, so a
// pending round shows its items before Confirm/Reject (never blind);
// money is formatted with currency; pay errors are translated (never
// raw backend codes); split pay cannot fire with nothing picked, an
// invalid share count, or before the split preview is fetched; a split
// preview fetched for another session/mode never renders here.
const props = defineProps({
  session: { type: Object, required: true },
});
const emit = defineEmits(["changed"]);
const { t, formatPrice } = useI18n();
const store = useTableSessionStore();
const splitMode = ref("full");
const shares = ref(2);
const busy = ref(false);
const pickedItems = ref([]);
const payError = ref(null);
const queuedNotice = ref(false);

const money = (v) => formatPrice(Number(v || 0));
const pending = computed(() =>
  (props.session.rounds || []).filter(
    (r) => r.confirm_state === "pending_confirm"
  )
);
const canClean = computed(() =>
  ["paid", "dirty"].includes(props.session.status)
);
const balance = computed(() => Number(props.session.bill?.balance || 0));

// Split preview is only current when it was fetched for THIS session
// and mode (store stamps _sessionId/_mode; unstamped legacy payloads
// are treated as stale rather than trusted).
const currentSplit = computed(() => {
  const s = store.split;
  if (!s || s._sessionId !== props.session.id || s._mode !== splitMode.value) {
    return null;
  }
  return s;
});
const sharesValid = computed(
  () => Number.isInteger(Number(shares.value)) && Number(shares.value) >= 2 && Number(shares.value) <= 50
);
const payBlockedHint = computed(() => {
  if (splitMode.value === "item" && pickedItems.value.length === 0) {
    return "tableSession.pickItemsFirst";
  }
  if (splitMode.value === "equal" && !sharesValid.value) {
    return "tableSession.sharesInvalid";
  }
  if ((splitMode.value === "seat" || splitMode.value === "equal") && !currentSplit.value) {
    return "tableSession.showSplitFirst";
  }
  if (splitMode.value === "seat") return "tableSession.pickSeatToPay";
  return "";
});
const payDisabled = computed(() => busy.value || Boolean(payBlockedHint.value));
// The amount on the pay button is what THIS tap charges: full balance,
// picked items total, or the next unpaid equal share -- never the whole
// balance on a split tap.
const payAmount = computed(() => {
  if (splitMode.value === "item") {
    return billableItems.value
      .filter((i) => pickedItems.value.includes(i.id))
      .reduce((sum, i) => sum + Number(i.amount || 0), 0);
  }
  if (splitMode.value === "equal") {
    const next = (currentSplit.value?.shares || []).find((sh) => !sh.paid);
    return Number(next?.remaining ?? next?.amount ?? 0);
  }
  return balance.value;
});

// Never carry item picks across tables.
watch(() => props.session.id, () => { pickedItems.value = []; });

const ERROR_KEYS = {
  queued_offline: null, // success-shaped notice, handled separately
  queue_full: "tableSession.queueFull",
  wallet_offline_refused: "tableSession.walletOnlineOnly",
  round_pending_confirm: "tableSession.guestPendingTitle",
  already_paid: "tableSession.alreadyPaid",
};
async function run(fn) {
  if (busy.value) return; // double-tap guard: one tender at a time
  busy.value = true;
  payError.value = null;
  queuedNotice.value = false;
  try {
    const out = await fn();
    if (out?.queued || out?.errorCode === "queued_offline") {
      queuedNotice.value = true;
    } else if (out && out.errorCode) {
      payError.value = ERROR_KEYS[out.errorCode] || "tableSession.actionFailed";
    }
    emit("changed");
  } catch (err) {
    const code = err?.response?.data?.code || "";
    payError.value = ERROR_KEYS[code] || "tableSession.actionFailed";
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
      shares: splitMode.value === "equal" ? Number(shares.value) : null,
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
      shares: Number(shares.value),
    })
  );
</script>

<template>
  <section class="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-3 space-y-3" :aria-busy="busy">
    <header class="flex flex-wrap items-center justify-between gap-2">
      <div class="min-w-0">
        <h3 class="text-sm font-bold text-slate-100 break-words">
          {{ session.table_label }} ·
          {{ t(`tableSession.state_${session.status}`) }}
        </h3>
        <p class="text-xs text-slate-400 tabular-nums">
          {{ t("tableSession.bill") }}: {{ money(session.bill.total) }} ·
          {{ t("tableSession.paid") }}: {{ money(session.bill.paid) }} ·
          <span class="font-semibold text-slate-200">{{ t("tableSession.balance") }}: {{ money(session.bill.balance) }}</span>
        </p>
      </div>
      <div class="flex gap-1.5">
        <button
          v-if="session.status === 'dining'"
          type="button"
          class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40"
          :disabled="busy"
          @click="askBill"
        >
          {{ t("tableSession.askBill") }}
        </button>
        <button
          v-if="canClean"
          type="button"
          class="ui-touch-target rounded-lg bg-emerald-600 px-3 text-xs font-semibold text-white disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/60"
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
      :data-testid="`pending-round-${round.order_id}`"
      class="rounded-xl border border-amber-500/40 bg-amber-500/10 p-2.5 space-y-2"
      role="status"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="min-w-0 text-xs font-semibold text-amber-100 break-words">
          {{ t("tableSession.pendingConfirm", { guest: round.participant_label || t("tableSession.guest") }) }}
        </span>
        <span class="shrink-0 text-xs font-bold text-amber-100 tabular-nums">{{ money(round.total) }}</span>
      </div>
      <ul v-if="round.items?.length" class="space-y-0.5">
        <li
          v-for="item in round.items"
          :key="item.id"
          class="flex items-center justify-between gap-2 text-xs text-amber-100/90"
          :class="{ 'line-through opacity-60': item.is_voided || item.is_comped }"
        >
          <span class="min-w-0 truncate">{{ item.qty }} × {{ item.dish_name }}</span>
          <span class="shrink-0 tabular-nums">{{ money(item.amount) }}</span>
        </li>
      </ul>
      <span class="flex flex-wrap gap-1.5">
        <button
          type="button"
          class="ui-touch-target flex-1 rounded-lg bg-emerald-600 px-3 text-xs font-semibold text-white disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/60"
          :disabled="busy"
          @click="confirm(round.order_id)"
        >
          {{ t("tableSession.confirm") }}
        </button>
        <button
          type="button"
          class="ui-touch-target flex-1 rounded-lg bg-rose-600 px-3 text-xs font-semibold text-white disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300/60"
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
        class="flex items-center justify-between gap-2 text-xs text-slate-300"
      >
        <span class="min-w-0 truncate">
          {{ t("tableSession.round", { n: round.round_number }) }} ·
          {{ round.participant_label || (round.signed ? t("tableSession.signed") : t("tableSession.guest")) }}
          <span
            v-if="round.confirm_state === 'pending_confirm'"
            class="ms-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-200"
          >{{ t("tableSession.guestPendingBadge") }}</span>
          <span
            v-else-if="round.confirm_state === 'rejected'"
            class="ms-1 rounded-full border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[10px] font-semibold text-rose-200"
          >{{ t("tableSession.roundRejected") }}</span>
        </span>
        <span class="shrink-0 tabular-nums">{{ money(round.total) }}</span>
      </li>
    </ol>

    <div v-if="balance > 0" class="flex flex-wrap items-center gap-2">
      <label class="flex items-center gap-1.5 text-xs text-slate-300">
        {{ t("tableSession.split") }}
        <select
          v-model="splitMode"
          class="ui-touch-target rounded-lg bg-slate-800 px-2 text-xs text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40"
          :disabled="busy"
        >
          <option value="full">{{ t("tableSession.splitFull") }}</option>
          <option value="seat">{{ t("tableSession.splitSeat") }}</option>
          <option value="item">{{ t("tableSession.splitItem") }}</option>
          <option value="equal">{{ t("tableSession.splitEqual") }}</option>
        </select>
      </label>
      <label v-if="splitMode === 'equal'" class="flex items-center gap-1.5 text-xs text-slate-300">
        {{ t("tableSession.shares") }}
        <input
          v-model.number="shares"
          type="number"
          inputmode="numeric"
          min="2"
          max="50"
          class="ui-touch-target w-16 rounded-lg bg-slate-800 px-2 text-xs text-white tabular-nums focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40"
          :aria-invalid="!sharesValid"
          :disabled="busy"
        />
      </label>
      <button
        v-if="splitMode === 'seat' || splitMode === 'equal'"
        type="button"
        class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40"
        :disabled="busy || (splitMode === 'equal' && !sharesValid)"
        @click="showSplit"
      >
        {{ t("tableSession.showSplit") }}
      </button>
      <button
        type="button"
        class="ui-touch-target rounded-lg bg-emerald-600 px-3 text-xs font-semibold text-white disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/60"
        :disabled="payDisabled"
        @click="payCash()"
      >
        {{ t("tableSession.payCash") }}<template v-if="payAmount > 0"> · {{ money(payAmount) }}</template>
      </button>
      <span class="text-[11px] leading-relaxed text-slate-400">
        {{ t("tableSession.walletOnlineOnly") }}
      </span>
      <p v-if="payBlockedHint" class="w-full text-xs text-amber-200" role="status">
        {{ t(payBlockedHint) }}
      </p>
      <p v-if="queuedNotice" class="w-full text-xs text-amber-200" role="status">
        {{ t("tableSession.queuedOffline") }}
      </p>
      <p v-if="payError" class="w-full text-xs text-rose-300" role="alert">{{ t(payError) }}</p>
      <div v-if="splitMode === 'item'" class="w-full space-y-1">
        <label
          v-for="it in billableItems"
          :key="it.id"
          class="ui-touch-target flex cursor-pointer items-center gap-2 rounded-lg px-2 text-xs text-slate-300 hover:bg-slate-800/60"
        >
          <input v-model="pickedItems" type="checkbox" class="h-5 w-5 shrink-0" :value="it.id" :disabled="busy" />
          <span class="min-w-0 flex-1 truncate">{{ it.qty }} × {{ it.dish_name }}</span>
          <span class="shrink-0 tabular-nums">{{ money(it.amount) }}</span>
        </label>
        <p v-if="!billableItems.length" class="px-2 text-xs text-slate-500">
          {{ t("tableSession.noBillableItems") }}
        </p>
      </div>
      <div v-if="currentSplit?.seats" class="flex w-full flex-wrap gap-1.5">
        <button
          v-for="seat in currentSplit.seats" :key="seat.split_key"
          type="button"
          class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white tabular-nums disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40"
          :disabled="busy || seat.paid"
          @click="payCash({ splitKey: seat.split_key })">
          {{ t("tableSession.seatLabel", { n: seat.seat }) }} · {{ money(seat.remaining ?? seat.amount) }}<template v-if="seat.paid"> · {{ t("tableSession.paid") }}</template>
        </button>
      </div>
      <div v-if="currentSplit?.shares" class="flex w-full flex-wrap gap-1.5">
        <button
          v-for="share in currentSplit.shares" :key="share.split_key"
          type="button"
          class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white tabular-nums disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40"
          :disabled="busy || share.paid"
          @click="payCash({ splitKey: share.split_key })">
          {{ t("tableSession.shareLabel", { n: share.index }) }} · {{ money(share.remaining ?? share.amount) }}<template v-if="share.paid"> · {{ t("tableSession.paid") }}</template>
        </button>
      </div>
    </div>
  </section>
</template>
