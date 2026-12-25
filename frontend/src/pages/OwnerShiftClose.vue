<template>
  <div class="ui-page-shell space-y-4 ui-safe-bottom">
    <!-- Header -->
    <header class="ui-hero-ribbon ui-reveal space-y-3 px-4 py-4 sm:px-5">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="min-w-0 space-y-1">
          <p class="ui-kicker">{{ t("shiftClose.kicker") }}</p>
          <h1 class="ui-display text-2xl font-bold tracking-tight text-white sm:text-3xl">
            {{ t("shiftClose.title") }}
          </h1>
          <p class="ui-subtle">{{ t("shiftClose.description") }}</p>
        </div>
        <RouterLink
          :to="{ name: 'owner-home' }"
          class="ui-btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 text-sm"
        >
          <AppIcon name="arrowLeft" class="h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
          {{ t("shiftClose.backToHome") }}
        </RouterLink>
      </div>
    </header>

    <!-- Error -->
    <div v-if="error" role="alert" class="mx-4 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300">
      <p>{{ error }}</p>
      <button type="button" class="mt-3 ui-btn-outline ui-press inline-flex items-center gap-1.5 px-4 py-2 text-sm" @click="loadData">
        <AppIcon name="refresh" class="h-3.5 w-3.5" aria-hidden="true" />
        {{ t("common.retry") }}
      </button>
    </div>

    <!-- Loading skeleton -->
    <div v-if="loading && !report && !drawer" class="space-y-3 px-4" aria-busy="true">
      <div class="ui-skeleton h-32 rounded-xl" />
      <div class="ui-skeleton h-28 rounded-xl" />
    </div>

    <div
      v-else
      id="shift-close-print-target"
      class="space-y-4 px-4"
    >

      <!-- ── Cash drawer reconciliation ─────────────────────────────────────── -->
      <section class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 p-4 space-y-4 print:border-slate-300 print:bg-white">
        <h2 class="text-sm font-semibold text-slate-200 print:text-black">{{ t("shiftClose.cashSection") }}</h2>

        <!-- Closed session summary -->
        <template v-if="closedDrawer">
          <div class="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <div>
              <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("cashDrawer.openingFloat") }}</p>
              <p class="text-lg font-bold tabular-nums text-slate-200 print:text-black">{{ fmtMoney(closedDrawer.opening_float) }}</p>
            </div>
            <div>
              <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("cashDrawer.expectedTotal") }}</p>
              <p class="text-lg font-bold tabular-nums text-slate-200 print:text-black">{{ fmtMoney(closedDrawer.expected_total) }}</p>
            </div>
            <div>
              <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("cashDrawer.countedTotal") }}</p>
              <p class="text-lg font-bold tabular-nums text-slate-200 print:text-black">{{ fmtMoney(closedDrawer.counted_total) }}</p>
            </div>
          </div>
          <!-- R7-05: cash held by drivers is excluded from the expected total —
               show it so the owner sees why the till does not hold it. -->
          <p v-if="closedDrawer.cash_with_drivers && Number(closedDrawer.cash_with_drivers) > 0" class="text-xs text-slate-400">
            {{ t("cashDrawer.cashWithDrivers") }}: <span class="font-semibold tabular-nums text-slate-200">{{ fmtMoney(closedDrawer.cash_with_drivers) }}</span>
          </p>
          <!-- Over / short badge -->
          <div
            class="flex items-center gap-3 rounded-xl border px-4 py-3"
            :class="overShortClass"
          >
            <span class="text-xl font-bold tabular-nums">{{ overShortLabel }}</span>
            <span class="text-sm font-semibold">{{ t("shiftClose.overShortLabel") }}</span>
          </div>
        </template>

        <!-- Open session — prompt close first -->
        <template v-else-if="openDrawer">
          <div class="rounded-xl border border-amber-500/30 bg-amber-500/8 px-4 py-3 space-y-3">
            <p class="text-sm font-semibold text-amber-200">{{ t("cashDrawer.statusOpen") }}</p>
            <p class="text-xs text-slate-400">{{ t("cashDrawer.blindCountHint") }}</p>
            <div class="flex items-end gap-3">
              <div class="flex-1">
                <label class="mb-1 block text-xs text-slate-400">{{ t("cashDrawer.countedTotal") }}</label>
                <input
                  v-model="countedInput"
                  type="number"
                  min="0"
                  step="0.01"
                  class="ui-input w-full text-sm"
                  :aria-label="t('cashDrawer.countedTotal')"
                  :placeholder="`0.00`"
                  :disabled="closing"
                  @input="countedError = ''"
                />
              </div>
              <button
                type="button"
                class="ui-btn-primary shrink-0 px-4 py-2 text-sm"
                :disabled="closing || !countedInput"
                @click="closeDrawerNow"
              >
                <svg v-if="closing" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin inline me-1"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                {{ closing ? t("common.loading") : t("cashDrawer.submitClose") }}
              </button>
            </div>
            <!-- B-44: invalid counted total explains itself inline instead of the
                 close button silently doing nothing. -->
            <p v-if="countedError" role="alert" class="text-xs text-red-400">{{ countedError }}</p>
          </div>
        </template>

        <!-- Drawer fetch failed — surfaced distinctly so a failed fetch is never
             mistaken for "no drawer session" (which would hide the close-shift prompt). -->
        <div
          v-else-if="drawerError"
          role="alert"
          class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300"
        >
          <span>{{ t("zReport.drawerLoadFailed") }}</span>
          <button
            type="button"
            class="ui-btn-outline ui-press inline-flex shrink-0 items-center gap-1.5 px-3 py-1.5 text-xs"
            @click="loadData"
          >
            <AppIcon name="refresh" class="h-3.5 w-3.5" aria-hidden="true" />
            {{ t("common.retry") }}
          </button>
        </div>

        <!-- No drawer session -->
        <p v-else class="text-sm text-slate-500">{{ t("shiftClose.noDrawer") }}</p>
      </section>

      <!-- ── Pay-in / pay-out movements ───────────────────────────────────────── -->
      <section
        v-if="drawerTransactions.length"
        class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 p-4 print:border-slate-300 print:bg-white"
      >
        <h2 class="mb-2 text-sm font-semibold text-slate-200 print:text-black">{{ t("cashDrawer.transactions") }}</h2>
        <table class="w-full text-xs">
          <thead>
            <tr class="border-b border-slate-800 text-start text-slate-500 print:border-slate-300">
              <th scope="col" class="py-1.5 pe-2 font-medium">{{ t("cashDrawer.amount") }}</th>
              <th scope="col" class="py-1.5 pe-2 font-medium">{{ t("cashDrawer.reason") }}</th>
              <th scope="col" class="py-1.5 font-medium text-end">{{ t("cashDrawer.time") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="tx in drawerTransactions"
              :key="tx.id"
              class="border-b border-slate-800/50 last:border-0 print:border-slate-200"
            >
              <td
                class="py-1.5 pe-2 font-semibold tabular-nums"
                :class="tx.kind === 'pay_in' ? 'text-emerald-300 print:text-emerald-700' : 'text-red-400 print:text-red-700'"
              >
                {{ tx.kind === 'pay_in' ? '+' : '-' }}{{ fmtMoney(tx.amount) }}
                <span class="ms-1 text-[10px] font-normal text-slate-500">{{ tx.kind === 'pay_in' ? t('cashDrawer.payIn') : t('cashDrawer.payOut') }}</span>
              </td>
              <td class="py-1.5 pe-2 text-slate-400 italic print:text-slate-600">{{ tx.reason || '—' }}</td>
              <td class="py-1.5 text-end tabular-nums text-slate-500">{{ fmtTime(tx.at) }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- ── Z-report summary card ─────────────────────────────────────────────── -->
      <section v-if="report" class="ui-workspace-stage ui-reveal rounded-xl border border-slate-700/50 p-4 space-y-3 print:border-slate-300 print:bg-white">
        <h2 class="text-sm font-semibold text-slate-200 print:text-black">{{ t("shiftClose.summarySection") }}</h2>
        <div class="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <div>
            <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("shiftClose.ordersLabel") }}</p>
            <p class="text-lg font-bold tabular-nums text-slate-200 print:text-black">{{ report.collected?.count ?? report.collected_count ?? '—' }}</p>
          </div>
          <div>
            <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("shiftClose.revenueLabel") }}</p>
            <p class="text-lg font-bold tabular-nums text-[var(--color-secondary)] print:text-slate-800">{{ fmtMoney(report.collected?.total) }}</p>
          </div>
          <div>
            <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("shiftClose.tipsTotalLabel") }}</p>
            <p class="text-lg font-bold tabular-nums text-amber-300 print:text-amber-700">{{ fmtMoney(report.tips?.total) }}</p>
          </div>
          <div>
            <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("shiftClose.collectedCashLabel") }}</p>
            <p class="text-lg font-bold tabular-nums text-emerald-300 print:text-emerald-700">{{ fmtMoney(report.collected?.cash) }}</p>
          </div>
          <div>
            <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("shiftClose.collectedWalletLabel") }}</p>
            <p class="text-lg font-bold tabular-nums text-sky-300 print:text-sky-700">{{ fmtMoney(report.collected?.wallet) }}</p>
          </div>
          <div>
            <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("shiftClose.voidsCountLabel") }}</p>
            <p class="text-lg font-bold tabular-nums text-slate-200 print:text-black">{{ report.voids?.count ?? 0 }}</p>
          </div>
          <div>
            <p class="text-[10px] uppercase tracking-wider text-slate-500">{{ t("shiftClose.voidsTotalLabel") }}</p>
            <p class="text-lg font-bold tabular-nums text-red-400 print:text-red-700">{{ fmtMoney(report.voids?.total) }}</p>
          </div>
        </div>
      </section>

      <!-- ── Actions ───────────────────────────────────────────────────────────── -->
      <div class="flex flex-wrap gap-3 print:hidden">
        <button
          type="button"
          class="ui-btn-outline ui-press inline-flex items-center gap-1.5 px-4 py-2 text-sm"
          @click="printHandover"
        >
          <AppIcon name="print" class="h-3.5 w-3.5" aria-hidden="true" />
          {{ t("shiftClose.printHandover") }}
        </button>
        <RouterLink
          :to="{ name: 'owner-home' }"
          class="ui-btn-primary ui-press inline-flex items-center gap-1.5 px-4 py-2 text-sm"
        >
          <AppIcon name="check" class="h-3.5 w-3.5" aria-hidden="true" />
          {{ t("shiftClose.done") }}
        </RouterLink>
      </div>

    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from "vue";
import { RouterLink } from "vue-router";
import AppIcon from "../components/AppIcon.vue";
import { useI18n } from "../composables/useI18n";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useToastStore } from "../stores/toast";
import api from "../lib/api";
import { boundIdempotencyKey } from "../lib/idempotency";
import { formatCurrencyString } from "../lib/intlFormatters";

defineOptions({ name: "OwnerShiftClose" });

const { t, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const toast = useToastStore();

const report = ref(null);
const drawer = ref(null);
const drawerTransactions = ref([]);
// True only when the drawer-state fetch itself threw (distinct from a 200
// {session: null} genuine-empty), so a transient failure while a drawer IS open
// is never mistaken for "no drawer session" — which would block closing the shift.
const drawerError = ref(false);
const loading = ref(false);
const error = ref("");
const closing = ref(false);
// Heavy31 B: close key bound to session + counted total, retained
// across a failed attempt so a lost-response retry replays the
// closed session instead of closing a newer one; cleared on success.
let drawerCloseKey = null;
const countedInput = ref("");
// B-44: inline validation error for the counted total — a typed negative enables
// the close button (it is only disabled while the field is empty), so an invalid
// value must explain itself instead of the handler returning silently.
const countedError = ref("");
// Heavy54-A: sequence guard so a slow earlier loadData (double-tapped
// retry) cannot overwrite a newer load, and a successful close can
// supersede a load already in flight.
let loadSeq = 0;

// B-16: Profile has no currency field server-side (ProfileSerializer never sends
// one), so the profile?.currency read was dead and always fell back to MAD —
// drawer / Z-report aggregates use the MAD tenant default explicitly.
const currency = computed(() => "MAD");

const fmtMoney = (val) =>
  formatCurrencyString(currentLocale.value, val, currency.value, { minimumFractionDigits: 2 });

const fmtTime = (iso) => {
  if (!iso) return "";
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { timeStyle: "short" }).format(new Date(iso));
  } catch {
    return iso;
  }
};

// Determine which drawer state to show
const openDrawer = computed(() => drawer.value?.status === "open" ? drawer.value : null);
const closedDrawer = computed(() => drawer.value?.status === "closed" ? drawer.value : null);

const overShortValue = computed(() => {
  if (!closedDrawer.value) return null;
  return Number(closedDrawer.value.over_short) || 0;
});

const overShortLabel = computed(() => {
  if (overShortValue.value === null) return "—";
  const n = overShortValue.value;
  const formatted = fmtMoney(Math.abs(n));
  if (n > 0) return `+${formatted}`;
  if (n < 0) return `-${formatted}`;
  return formatted;
});

const overShortClass = computed(() => {
  const n = overShortValue.value;
  if (n === null) return "border-slate-700 bg-slate-900/40";
  if (n > 0) return "border-emerald-500/40 bg-emerald-500/8 text-emerald-300";
  if (n < 0) return "border-red-500/40 bg-red-500/8 text-red-300";
  return "border-sky-500/30 bg-sky-500/8 text-sky-300";
});

const loadData = async () => {
  const seq = ++loadSeq;
  loading.value = true;
  error.value = "";
  drawerError.value = false;
  try {
    // Track a drawer-fetch throw distinctly from a 200 {session: null}: the
    // /drawer/current/ endpoint returns 200 with a null session when genuinely
    // empty, but THROWS on a transient failure. Conflating the two would render
    // "no drawer session" during an outage and hide the close-shift prompt.
    let drawerFailed = false;
    const [drawerResp, reportResp] = await Promise.all([
      api.get("/owner/drawer/current/").catch(() => { drawerFailed = true; return null; }),
      api.get("/owner/z-report/").catch(() => null),
    ]);
    if (seq !== loadSeq) return;

    if (!drawerResp && !reportResp) {
      error.value = t("shiftClose.loadError");
      return;
    }

    if (drawerResp?.data?.session) {
      drawer.value = drawerResp.data.session;
      drawerTransactions.value = drawerResp.data.transactions ?? [];
    } else if (drawerFailed) {
      // The fetch threw (not a genuine 200 empty) — surface it distinctly so a
      // live open shift is never rendered as "no drawer session".
      drawerError.value = true;
    } else {
      // Genuine empty (no OPEN session) — show the most recent CLOSED session.
      const histResp = await api.get("/owner/drawer/history/").catch(() => null);
      if (seq !== loadSeq) return;
      if (histResp?.data?.sessions?.length) {
        drawer.value = histResp.data.sessions[0];
        drawerTransactions.value = histResp.data.sessions[0].transactions ?? [];
      } else if (!histResp) {
        // History threw too — we still can't confirm the drawer state, so don't
        // paint "no drawer": surface the same distinct error + Retry.
        drawerError.value = true;
      }
    }

    if (reportResp?.data) {
      report.value = reportResp.data;
    }
  } catch {
    if (seq === loadSeq) error.value = t("shiftClose.loadError");
  } finally {
    if (seq === loadSeq) loading.value = false;
  }
};

const closeDrawerNow = async () => {
  if (closing.value) return;
  const counted = parseFloat(countedInput.value);
  if (isNaN(counted) || counted < 0) {
    // B-44: show the error inline (same key family as cashDrawer.openFloatInvalid).
    countedError.value = t("cashDrawer.countedInvalid");
    return;
  }
  countedError.value = "";
  // Heavy54-A: arm the busy lock BEFORE the confirm (a double click
  // opened two dialogs and both POSTed) and capture the session id the
  // confirm names, not whatever a refresh lands during the dialog.
  const sessionId = drawer.value?.id ?? null;
  closing.value = true;
  try {
    const ok = await confirm({
      title: t("cashDrawer.closeConfirmTitle"),
      body: t("cashDrawer.closeConfirmBody", { total: fmtMoney(counted) }),
      confirmLabel: t("cashDrawer.submitClose"),
      danger: true,
    });
    if (!ok) return;
    drawerCloseKey = boundIdempotencyKey(drawerCloseKey, [
      sessionId, counted.toFixed(2),
    ]);
    const { data } = await api.post("/owner/drawer/close/", {
      counted_total: counted.toFixed(2),
      idempotency_key: drawerCloseKey.key,
    });
    drawerCloseKey = null;
    // Supersede any load already in flight so its stale snapshot cannot
    // resurrect the open drawer after the close lands.
    loadSeq += 1;
    loading.value = false;
    drawer.value = data;
    drawerTransactions.value = drawer.value?.transactions ?? drawerTransactions.value;
    toast.show(t("cashDrawer.closeSuccess"), "success");
    // Refresh Z-report after close (dropped if a newer load started).
    const seq = loadSeq;
    const r = await api.get("/owner/z-report/").catch(() => null);
    if (r?.data && seq === loadSeq) report.value = r.data;
  } catch (err) {
    toast.show(err?.response?.data?.detail || t("cashDrawer.closeError"), "error");
  } finally {
    closing.value = false;
  }
};

const printHandover = () => window.print();

onMounted(loadData);
</script>

<style></style>
