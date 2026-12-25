<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import api from "../lib/api";
import { afterFailedCheckout, keyForCheckoutSnapshot } from "../lib/checkoutIdempotency";
import { useI18n } from "../composables/useI18n";
import { useCartStore } from "../stores/cart";

// Guest table bill (21 Dec 2026 P1): the product surface for the
// 19 Dec guest-privacy backend. Renders ONLY when this phone proves
// session membership (participant-token header or signed guest on the
// session) -- the slug-only payload has no bill and renders nothing.
// Own rounds/share, pending-confirm state, ask-bill, wallet pay of
// the own share (signed only; wallet licence-off surfaces as the
// pay-the-waiter fallback), never other seats' items.
const props = defineProps({
  tableSlug: { type: String, default: "" },
});
const { t, formatPrice } = useI18n();
const cart = useCartStore();

const session = ref(null);
const busy = ref(false);
const errorKey = ref("");
let timer = null;

const bill = computed(() => session.value?.bill || null);
const rounds = computed(() => session.value?.rounds || []);
const pendingRounds = computed(() =>
  rounds.value.filter((r) => r.confirm_state === "pending_confirm"),
);
const balance = computed(() => Number(bill.value?.balance || 0));
const ownShare = computed(() => Number(bill.value?.own_share || 0));
const payAmount = computed(() =>
  Math.max(0, Math.min(ownShare.value || balance.value, balance.value)),
);
const canAskBill = computed(() =>
  ["open", "dining"].includes(session.value?.status),
);
const canPayWallet = computed(() =>
  Boolean(session.value?.own?.signed) && payAmount.value > 0
  && session.value?.status !== "paid",
);

const headers = (slug) => {
  const token = cart.participantTokenFor(slug);
  return token ? { "X-Participant-Token": token } : {};
};

// Heavy47-A: load sequence guard. load() runs on mount, on slug
// change and on a 20s poll with no ordering: a slow load for table A
// landed after the slug moved to B and showed A's bill under B (pay
// amount from A, slug B), and a poll started before ask-bill
// overwrote the fresh billing state with stale dining state. Only
// the latest load for the current slug may apply; act() invalidates
// in-flight loads and its own result is slug-guarded the same way.
let _loadSeq = 0;
async function load() {
  const slug = props.tableSlug;
  const seq = ++_loadSeq;
  if (!slug) { session.value = null; return; }
  try {
    const { data } = await api.get(
      `/table-session/${encodeURIComponent(slug)}/`,
      { headers: headers(slug) },
    );
    if (seq !== _loadSeq || slug !== props.tableSlug) return;
    // Slug-only payload (no participant proof / no live session):
    // keep the panel hidden rather than showing an empty bill.
    session.value = data?.bill ? data : null;
  } catch {
    // Uiux23C: a transient poll failure (lift wifi, tunnel) must not
    // make the guest's bill vanish mid-meal; keep the last payload.
    // First-load failure still renders nothing (session stays null).
  }
}

async function act(action, body = {}, hooks = {}) {
  if (busy.value || !props.tableSlug) return;
  const slug = props.tableSlug;
  _loadSeq += 1; // a poll already in flight must not overwrite this
  busy.value = true;
  errorKey.value = "";
  try {
    const { data } = await api.post(
      `/table-session/${encodeURIComponent(slug)}/${action}/`,
      body,
      { headers: headers(slug) },
    );
    if (slug === props.tableSlug) {
      if (data?.bill) session.value = data;
      else await load();
    }
    hooks.onSuccess?.();
  } catch (err) {
    hooks.onError?.(err);
    if (slug === props.tableSlug) {
      const code = err?.response?.data?.code || "";
      errorKey.value = code === "sign_in_required"
        ? "tableSession.guestSignInToPay"
        : code === "round_pending_confirm"
          ? "tableSession.guestPendingBody"
          : "tableSession.guestPayWaiter";
      await load();
    }
  } finally {
    busy.value = false;
  }
}

const askBill = () => act("ask-bill");
// Stable wallet-pay idempotency (next11 B, carried checkout
// fingerprint): a fresh key per tap double-debited on a timeout
// retry. Same amount+table retry reuses the key, an unknown outcome
// stays sticky, success clears it (lib/checkoutIdempotency rules).
let payIdem = null;
const payWallet = () => {
  const snapshot = {
    table_slug: props.tableSlug,
    amount: payAmount.value.toFixed(2),
  };
  payIdem = keyForCheckoutSnapshot(payIdem, snapshot);
  return act(
    "pay-wallet",
    { amount: snapshot.amount, idempotency_key: payIdem.key },
    {
      onSuccess: () => { payIdem = null; },
      onError: (err) => { payIdem = afterFailedCheckout(payIdem, err); },
    },
  );
};

onMounted(() => {
  load();
  timer = setInterval(load, 20000);
});
onUnmounted(() => clearInterval(timer));
watch(() => props.tableSlug, load);
</script>

<template>
  <section
    v-if="session && bill"
    class="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-4 space-y-3"
    data-testid="guest-table-bill"
  >
    <header class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="min-w-0 text-sm font-bold text-slate-100 break-words">
        {{ session.table_label }} ·
        {{ t(`tableSession.state_${session.status}`) }}
      </h3>
      <button
        type="button"
        class="ui-touch-target rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40"
        :disabled="busy"
        :aria-busy="busy"
        @click="load"
      >
        {{ t("common.refresh") }}
      </button>
    </header>

    <div
      v-if="pendingRounds.length"
      class="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3"
      role="status"
      data-testid="guest-pending-confirm"
    >
      <p class="text-sm font-semibold text-amber-100">
        {{ t("tableSession.guestPendingTitle") }}
      </p>
      <p class="mt-0.5 text-xs leading-relaxed text-amber-100/80">
        {{ t("tableSession.guestPendingBody") }}
      </p>
    </div>

    <ul v-if="rounds.length" class="space-y-2">
      <li
        v-for="round in rounds"
        :key="round.order_id"
        class="rounded-xl border border-slate-800 bg-slate-950/40 p-3"
      >
        <p class="flex items-center justify-between text-xs font-semibold text-slate-300">
          <span class="min-w-0 truncate">
            {{ t("tableSession.round", { n: round.round_number }) }}
            <span
              v-if="round.confirm_state === 'pending_confirm'"
              class="ms-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-200"
            >{{ t("tableSession.guestPendingBadge") }}</span>
          </span>
          <span class="shrink-0 tabular-nums">{{ formatPrice(Number(round.total)) }}</span>
        </p>
        <ul class="mt-1.5 space-y-0.5">
          <li
            v-for="item in round.items"
            :key="item.id"
            class="flex items-center justify-between gap-2 text-xs text-slate-400"
            :class="{ 'line-through opacity-60': item.is_voided || item.is_comped }"
          >
            <span class="min-w-0 truncate">{{ item.qty }} × {{ item.dish_name }}</span>
            <span class="shrink-0 tabular-nums">{{ formatPrice(Number(item.amount)) }}</span>
          </li>
        </ul>
      </li>
    </ul>

    <dl class="space-y-1 border-t border-slate-800 pt-3 text-sm" aria-live="polite">
      <div class="flex justify-between text-slate-300">
        <dt>{{ t("tableSession.bill") }}</dt>
        <dd class="tabular-nums">{{ formatPrice(Number(bill.total)) }}</dd>
      </div>
      <div class="flex justify-between text-slate-300">
        <dt>{{ t("tableSession.guestOwnShare") }}</dt>
        <dd class="tabular-nums">{{ formatPrice(ownShare) }}</dd>
      </div>
      <div
        v-if="Number(bill.own_pending_total) > 0"
        class="flex justify-between text-amber-200"
      >
        <dt>{{ t("tableSession.guestPendingTotal") }}</dt>
        <dd class="tabular-nums">{{ formatPrice(Number(bill.own_pending_total)) }}</dd>
      </div>
      <div class="flex justify-between font-bold text-white">
        <dt>{{ t("tableSession.balance") }}</dt>
        <dd class="tabular-nums">{{ formatPrice(balance) }}</dd>
      </div>
    </dl>

    <p v-if="errorKey" class="text-xs leading-relaxed text-amber-200" role="alert">
      {{ t(errorKey) }}
    </p>

    <div class="flex flex-wrap gap-2">
      <button
        v-if="canAskBill"
        type="button"
        class="ui-touch-target rounded-xl bg-slate-700 px-4 text-xs font-semibold text-white disabled:opacity-50"
        :disabled="busy"
        data-testid="guest-ask-bill"
        @click="askBill"
      >
        {{ t("tableSession.askBill") }}
      </button>
      <button
        v-if="canPayWallet"
        type="button"
        class="ui-touch-target rounded-xl bg-emerald-600 px-4 text-xs font-semibold text-white disabled:opacity-50"
        :disabled="busy"
        data-testid="guest-pay-wallet"
        @click="payWallet"
      >
        {{ t("tableSession.guestPayWallet", { amount: formatPrice(payAmount) }) }}
      </button>
    </div>
    <p class="text-[11px] leading-relaxed text-slate-500">
      {{ session.own?.signed
        ? t("tableSession.guestPayWaiter")
        : t("tableSession.guestSignInToPay") }}
    </p>
  </section>
</template>
