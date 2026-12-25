<template>
  <details
    class="ui-panel group overflow-hidden"
    :open="open"
  >
    <summary
      class="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2.5 text-sm font-semibold text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-500/60 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950 [&::-webkit-details-marker]:hidden"
      @click.prevent="toggle"
    >
      <span class="flex items-center gap-2">
        <AppIcon name="menu" class="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
        {{ t("ownerHome.dishAvailability") }}
      </span>
      <span class="flex items-center gap-2 text-xs font-normal text-slate-400">
        <span
          v-if="soldOutCount > 0"
          class="rounded-full border border-red-500/40 bg-red-500/15 px-2 py-0.5 font-semibold tabular-nums text-red-300"
        >
          {{ soldOutCount }} {{ t("ownerHome.soldOut") }}
        </span>
        <!-- Subtle spinner while lazy-loading the dish list -->
        <svg
          v-if="fetching"
          aria-hidden="true"
          class="h-3 w-3 animate-spin motion-reduce:animate-none text-slate-500"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
        >
          <circle cx="8" cy="8" r="6" stroke-dasharray="28" stroke-dashoffset="10" />
        </svg>
        <AppIcon
          :name="open ? 'chevronUp' : 'chevronDown'"
          class="h-3.5 w-3.5 shrink-0 text-slate-500 transition-transform duration-200 rtl:scale-x-[-1]"
          aria-hidden="true"
        />
      </span>
    </summary>

    <div v-if="open" class="space-y-1 border-t border-slate-800 px-3 pb-3 pt-2" :aria-busy="fetching">
      <!-- Search + morning reset row -->
      <div class="mb-2 flex items-center gap-2">
        <input
          v-model.trim="search"
          type="search"
          class="ui-input flex-1 text-xs"
          enterkeyhint="search"
          :aria-label="t('common.search')"
          :placeholder="t('common.search')"
        />
        <button
          v-if="soldOutCount > 0"
          class="ui-press ui-touch-target shrink-0 truncate rounded-full border border-emerald-500/40 px-2.5 text-[10px] font-semibold text-emerald-300 transition-colors hover:bg-emerald-500/10 disabled:opacity-50 max-w-[10rem]"
          :disabled="resetting"
          :aria-busy="resetting"
          :title="t('ownerHome.resetAvailabilityHint')"
          :aria-label="resetting ? t('common.loading') : t('ownerHome.resetAvailabilityHint')"
          @click="resetAll"
        >
          {{ resetting ? t("common.loading") : t("ownerHome.resetAllAvailable") }}
        </button>
      </div>

      <!-- Skeleton while loading dishes for the first time -->
      <template v-if="fetching">
        <div v-for="i in 5" :key="i" class="flex animate-pulse items-center justify-between gap-2 rounded-xl px-2 py-1.5">
          <div class="space-y-1">
            <div class="h-3 w-32 rounded bg-slate-700/60" />
            <div class="h-2 w-20 rounded bg-slate-800/60" />
          </div>
          <div class="h-6 w-16 rounded-full bg-slate-700/40" />
        </div>
      </template>

      <div v-else-if="!dishes.length" class="ui-empty-state text-center">
        <p class="text-xs font-medium text-slate-300">{{ t("ownerHome.noDishesLoaded") }}</p>
      </div>

      <ul role="list" class="list-none space-y-1">
        <li
          v-for="(dish, index) in filtered"
          :key="dish.id"
          class="ui-reveal flex items-center justify-between gap-2 rounded-xl px-2 py-1.5 transition-colors hover:bg-slate-900/60"
          :class="!dish.is_available ? 'opacity-60' : ''"
          :style="{ '--ui-delay': `${Math.min(index, 9) * 20}ms` }"
        >
          <div class="min-w-0 flex-1">
            <p class="truncate text-xs font-medium text-slate-100">{{ dish.name }}</p>
            <p class="truncate text-[10px] text-slate-500">{{ dish.category_name || dish.category_slug }}</p>
          </div>

          <div class="flex shrink-0 items-center gap-1.5">
            <!-- Stock quantity input -->
            <div class="flex flex-col items-center gap-0.5">
              <label
                :for="`stock-${dish.id}`"
                class="text-[10px] uppercase tracking-wider text-slate-400"
              >{{ t("ownerHome.stockLabel") }}</label>
              <input
                :id="`stock-${dish.id}`"
                type="number"
                min="0"
                step="1"
                :value="dish.stock_qty ?? ''"
                :placeholder="t('ownerHome.stockUnlimited')"
                :disabled="settingStockId === dish.id"
                class="ui-input w-14 py-0.5 text-center text-[10px] tabular-nums placeholder-slate-600 disabled:opacity-40"
                :class="
                  dish.stock_qty === 0
                    ? 'border-red-500/50 text-red-300'
                    : dish.stock_qty !== null
                    ? 'border-amber-500/30 text-amber-200'
                    : ''
                "
                @change="setStock(dish, $event)"
                @keydown.enter="$event.target.blur()"
              />
              <span v-if="dish.stock_qty === 0" class="sr-only">{{ t("ownerHome.lowStockSoldOut") }}</span>
            </div>

            <!-- Available toggle -->
            <button
              role="switch"
              class="ui-press ui-touch-target shrink-0 rounded-full border px-2.5 text-[10px] font-semibold transition-colors disabled:opacity-50"
              :class="
                dish.is_available
                  ? 'border-emerald-500/40 text-emerald-300 hover:border-red-400/50 hover:bg-red-500/10 hover:text-red-300'
                  : 'border-red-500/40 bg-red-500/10 text-red-300 hover:border-emerald-400/50 hover:bg-emerald-500/10 hover:text-emerald-300'
              "
              :disabled="togglingId !== null"
              :aria-checked="dish.is_available"
              :aria-busy="togglingId === dish.id"
              :aria-label="
                togglingId === dish.id
                  ? t('common.loading')
                  : dish.is_available
                  ? `${dish.name} — ${t('ownerHome.dishAvailable')}`
                  : `${dish.name} — ${t('ownerHome.dish86d')}`
              "
              @click="toggleAvailability(dish)"
            >
              {{ togglingId === dish.id ? t("common.loading") : (dish.is_available ? t("ownerHome.dishAvailable") : t("ownerHome.dish86d")) }}
            </button>
          </div>
        </li>
      </ul>
    </div>
  </details>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import AppIcon from "./AppIcon.vue";
import { useI18n } from "../composables/useI18n";
import { useConfirmModal } from "../composables/useConfirmModal";
import api from "../lib/api";
import { bustCache } from "../lib/staleCache";
import { useToastStore } from "../stores/toast";

const { t } = useI18n();
const toast = useToastStore();
const { confirm } = useConfirmModal();

// ── Props from parent: initial sold-out count so summary shows before lazy load ─
const props = defineProps({
  /** Pre-computed sold-out count from the parent (shown in summary before panel opens) */
  initialSoldOutCount: { type: Number, default: 0 },
  /**
   * Dishes already fetched by OwnerDashboardReadiness — if provided, the panel
   * uses this data immediately when opened and skips the /dishes/ network call.
   */
  preloadedDishes: { type: Array, default: null },
});

// ── Panel state ───────────────────────────────────────────────────────────────
const open = ref(false);
const fetched = ref(false);   // true after the first successful load
const fetching = ref(false);  // true while the fetch is in flight
const dishes = ref([]);
const search = ref("");
const togglingId = ref(null);
const settingStockId = ref(null);
const resetting = ref(false);

// Use a local sold-out count that starts from the parent hint and updates as
// dishes are loaded and toggled.
const soldOutCount = computed(() => {
  if (!fetched.value) return props.initialSoldOutCount;
  return dishes.value.filter((d) => d.is_published && !d.is_available).length;
});

// Auto-open when sold-out dishes appear (e.g. after first data load).
// Fetch on ANY open (auto-open included) — otherwise the panel showed
// "No dishes loaded" despite sold-out dishes (QA P2).
watch(open, (isOpen) => {
  if (isOpen) fetchDishes();
});
watch(soldOutCount, (n, o) => {
  if (n > 0 && o === 0) open.value = true;
});

const filtered = computed(() => {
  const q = search.value.toLowerCase();
  const list = [...dishes.value]
    .filter((d) => d.is_published)
    .sort((a, b) => {
      // 86'd dishes float to top
      if (!a.is_available && b.is_available) return -1;
      if (a.is_available && !b.is_available) return 1;
      return 0;
    });
  if (!q) return list;
  return list.filter(
    (d) =>
      (d.name || "").toLowerCase().includes(q) ||
      (d.category_name || "").toLowerCase().includes(q) ||
      (d.category_slug || "").toLowerCase().includes(q)
  );
});

// ── Lazy fetch — skipped when the parent provides pre-loaded data ─────────────
const fetchDishes = async () => {
  if (fetched.value || fetching.value) return;

  // Use pre-loaded data from the readiness component if available — avoids
  // a second /dishes/ call on the same page load.
  if (props.preloadedDishes && props.preloadedDishes.length > 0) {
    dishes.value = props.preloadedDishes;
    fetched.value = true;
    return;
  }

  fetching.value = true;
  try {
    const { data } = await api.get("/dishes/", { timeout: 6000 });
    dishes.value = Array.isArray(data) ? data : [];
    fetched.value = true;
  } catch {
    toast.show(t("ownerHome.noDishesLoaded"), "error");
  } finally {
    fetching.value = false;
  }
};

const toggle = () => {
  open.value = !open.value;
  if (open.value) fetchDishes();
};

// ── Dish operations ───────────────────────────────────────────────────────────
const toggleAvailability = async (dish) => {
  // Heavy42-A: serialize (single lock overwritten/cleared cross-toggle).
  if (togglingId.value !== null) return;
  togglingId.value = dish.id;
  const newValue = !dish.is_available;
  try {
    await api.patch(`/dishes/${dish.id}/`, { is_available: newValue });
    dish.is_available = newValue;
    bustCache("menu.categories");
    toast.show(
      newValue
        ? t("ownerHome.dishRestored", { name: dish.name })
        : t("ownerHome.dish86dToast", { name: dish.name }),
      newValue ? "success" : "info"
    );
  } catch {
    toast.show(t("ownerHome.dish86Failed"), "error");
  } finally {
    if (togglingId.value === dish.id) togglingId.value = null;
  }
};

const setStock = async (dish, event) => {
  if (settingStockId.value === dish.id) return;
  const target = event?.target ?? null;
  const trimmed = String(target?.value ?? "").trim();
  const newQty = trimmed === "" ? null : parseInt(trimmed, 10);
  if (newQty !== null && (isNaN(newQty) || newQty < 0)) {
    // B-28: the input is :value-bound (not v-model), so a rejected value would
    // otherwise stay displayed with no message — toast and revert to the
    // stored value.
    toast.show(t("ownerHome.stockInvalid"), "error");
    if (target) target.value = dish.stock_qty ?? "";
    return;
  }
  if (newQty === dish.stock_qty) return;
  settingStockId.value = dish.id;
  try {
    const payload = { stock_qty: newQty };
    if (newQty !== null && newQty > 0 && !dish.is_available) payload.is_available = true;
    await api.patch(`/dishes/${dish.id}/`, payload);
    dish.stock_qty = newQty;
    if (payload.is_available !== undefined) dish.is_available = payload.is_available;
    bustCache("menu.categories");
    toast.show(
      newQty === null
        ? t("ownerHome.stockUnlimitedSet", { name: dish.name })
        : t("ownerHome.stockSet", { name: dish.name, qty: newQty }),
      "success"
    );
  } catch {
    toast.show(t("ownerHome.stockSetFailed"), "error");
  } finally {
    settingStockId.value = null;
  }
};

const resetAll = async () => {
  if (resetting.value) return;
  // Count pre-check: only the sold-out dishes actually loaded in this panel are
  // in scope — nothing to do (and nothing to confirm) when the count is zero.
  const affected = dishes.value.filter((d) => d.is_published && !d.is_available);
  if (!affected.length) return;
  // Bulk, customer-visible action — gate behind a confirm with the count in the
  // title, like the sibling mark-all-unavailable. B-04: this used to call the bare
  // reset-availability endpoint (whole menu, no scope) with no confirmation.
  const ok = await confirm({
    title: t("ownerHome.resetAvailabilityConfirm", { count: affected.length }),
    body: t("ownerHome.resetAvailabilityConfirmBody"),
    confirmLabel: t("ownerHome.alertResetAll"),
    danger: false,
  });
  if (!ok) return;
  resetting.value = true;
  try {
    // Scoped reset: send the explicit ids of the visible sold-out dishes to the
    // dedicated bulk endpoint instead of the bare whole-menu endpoint.
    const { data } = await api.post("/owner/dishes/bulk-reset-availability/", {
      dish_ids: affected.map((d) => d.id),
    });
    const restoredIds = new Set(affected.map((d) => d.id));
    dishes.value.forEach((d) => {
      if (!restoredIds.has(d.id)) return;
      if (d.is_published && !d.is_available) d.is_available = true;
      if (d.stock_qty === 0) d.stock_qty = null;
    });
    bustCache("menu.categories");
    const count = data?.restored ?? 0;
    toast.show(
      count > 0
        ? t("ownerHome.resetAvailabilityDone", { count })
        : t("ownerHome.resetAvailabilityNone"),
      "success"
    );
  } catch {
    toast.show(t("ownerHome.resetAvailabilityFailed"), "error");
  } finally {
    resetting.value = false;
  }
};

// Exposed so OwnerHome can open + scroll to this panel via a template ref
const openAndScroll = () => {
  if (!open.value) {
    open.value = true;
    fetchDishes();
  }
};
defineExpose({ openAndScroll });
</script>
