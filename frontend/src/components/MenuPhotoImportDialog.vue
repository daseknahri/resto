<template>
  <Teleport to="body">
    <Transition name="ui-fade">
      <div
        v-if="open"
        class="fixed inset-0 z-[2100] flex items-end justify-center bg-black/60 px-4 pb-4 backdrop-blur-sm sm:items-center sm:pb-0"
        @click.self="close"
      >
        <div
          ref="dialogRef"
          role="dialog"
          aria-modal="true"
          aria-labelledby="menu-photo-import-title"
          :aria-busy="extracting || confirming"
          class="ui-panel max-h-[92dvh] w-full max-w-2xl space-y-4 overflow-y-auto p-5 sm:p-6"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <p class="ui-kicker">{{ t("photoImport.kicker") }}</p>
              <h2 id="menu-photo-import-title" class="mt-0.5 text-base font-bold leading-tight text-white">
                {{ t("photoImport.title") }}
              </h2>
              <p class="ui-subtle mt-0.5 text-xs">{{ t("photoImport.subtitle") }}</p>
            </div>
            <button
              class="ui-press ui-touch-target flex shrink-0 items-center justify-center rounded-xl border border-slate-700/60 bg-slate-800/50 text-slate-400 transition hover:border-slate-600 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
              :aria-label="t('common.close')"
              :disabled="extracting || confirming"
              @click="close"
            >
              <AppIcon name="close" class="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          <!-- Step 1: pick a photo -->
          <div v-if="stage === 'pick'" class="space-y-3">
            <label class="block space-y-2 rounded-xl focus-within:ring-2 focus-within:ring-[var(--color-secondary)]/60">
              <span class="text-xs font-medium text-slate-400">{{ t("photoImport.choosePhoto") }}</span>
              <div
                class="flex cursor-pointer items-center justify-center rounded-xl border-2 border-dashed border-slate-700/70 bg-slate-950/40 px-4 py-8 transition hover:border-[var(--color-secondary)]/50"
                @dragover.prevent
                @drop.prevent="onDrop"
                @click="fileInputRef?.click()"
              >
                <div class="space-y-1.5 text-center">
                  <AppIcon name="upload" class="mx-auto h-7 w-7 text-slate-500" aria-hidden="true" />
                  <p v-if="selectedFile" class="break-all px-2 text-xs font-semibold text-[var(--color-secondary)]">
                    {{ selectedFile.name }}
                  </p>
                  <p v-else class="text-xs text-slate-400">{{ t("photoImport.dragDrop") }}</p>
                  <p class="text-[11px] text-slate-500">{{ t("photoImport.photoHint") }}</p>
                </div>
              </div>
              <input
                ref="fileInputRef"
                type="file"
                accept="image/*"
                capture="environment"
                class="sr-only"
                :disabled="extracting"
                @change="onFileChange"
              />
            </label>
            <img
              v-if="previewUrl"
              :src="previewUrl"
              :alt="t('photoImport.previewAlt')"
              class="max-h-56 w-full rounded-xl object-contain"
            />
            <p v-if="error" class="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2.5 text-xs text-red-300" role="alert">
              {{ error }}
            </p>
            <!-- next145: vision unconfigured (503 not_configured) is not
                 a dead end. Name it honestly and route to the working
                 doors: ZIP batch, one item, bulk photo attach (only
                 when items already exist). The parent page lands the
                 owner in that mode; retry stays secondary. -->
            <div
              v-if="notConfigured"
              class="space-y-2.5 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-3"
              role="alert"
              data-testid="photo-import-not-configured"
            >
              <p class="text-sm font-semibold text-amber-100">{{ t("photoImport.routeTitle") }}</p>
              <p class="text-xs leading-relaxed text-slate-300">{{ t("photoImport.routeBody") }}</p>
              <p class="text-xs leading-relaxed text-slate-400">{{ t("photoImport.routePhotoKept") }}</p>
              <div class="flex flex-col gap-2">
                <button
                  type="button"
                  class="ui-btn-primary ui-touch-target w-full justify-center"
                  data-testid="photo-import-route-zip"
                  @click="routeTo('zip')"
                >
                  {{ t("photoImport.routeZip") }}
                </button>
                <button
                  type="button"
                  class="ui-btn-outline ui-touch-target w-full justify-center"
                  data-testid="photo-import-route-one"
                  @click="routeTo('one')"
                >
                  {{ t("photoImport.routeOne") }}
                </button>
                <button
                  v-if="hasItems"
                  type="button"
                  class="ui-btn-outline ui-touch-target w-full justify-center"
                  data-testid="photo-import-route-bulk"
                  @click="routeTo('bulk')"
                >
                  {{ t("photoImport.routeBulk") }}
                </button>
              </div>
            </div>
            <button
              v-if="!notConfigured"
              class="ui-btn-primary w-full justify-center"
              :disabled="!selectedFile || extracting"
              :aria-busy="extracting"
              @click="extract"
            >
              <AppIcon v-if="extracting" name="refresh" class="me-1.5 h-4 w-4 animate-spin" aria-hidden="true" />
              {{ extracting ? t("photoImport.reading") : t("photoImport.readPhoto") }}
            </button>
            <button
              v-else
              type="button"
              class="ui-touch-target w-full justify-center text-xs font-semibold text-slate-400 underline"
              :disabled="!selectedFile || extracting"
              :aria-busy="extracting"
              data-testid="photo-import-retry"
              @click="extract"
            >
              {{ extracting ? t("photoImport.reading") : t("photoImport.routeRetry") }}
            </button>
          </div>

          <!-- Step 2: owner reviews/edits drafts — nothing saved yet -->
          <!-- Heavy41 A: review edits/removes lock while confirming --
               the payload is snapshotted at confirm start, so mid-flight
               edits were silently lost when the done stage landed. -->
          <fieldset v-else-if="stage === 'review'" class="m-0 min-w-0 space-y-4 border-0 p-0" :disabled="confirming">
            <p class="rounded-xl border border-sky-500/30 bg-sky-500/10 px-3 py-2.5 text-xs text-sky-200">
              {{ t("photoImport.reviewHint", { count: dishCount }) }}
              <span v-if="missingPriceCount" class="font-semibold text-amber-300">
                {{ t("photoImport.missingPrices", { count: missingPriceCount }) }}
              </span>
            </p>
            <div v-for="(cat, ci) in categories" :key="ci" class="space-y-2">
              <input
                v-model="cat.name"
                type="text"
                maxlength="150"
                class="ui-input w-full font-semibold"
                :aria-label="t('photoImport.categoryName')"
              />
              <div
                v-for="(dish, di) in cat.dishes"
                :key="di"
                class="grid grid-cols-[1fr_6.5rem_auto] items-start gap-2"
              >
                <div class="min-w-0 space-y-1">
                  <input
                    v-model="dish.name"
                    type="text"
                    maxlength="200"
                    class="ui-input w-full"
                    :aria-label="t('photoImport.dishName')"
                  />
                  <p v-if="dish.already_exists" class="text-[11px] text-amber-300">
                    {{ t("photoImport.alreadyExists") }}
                  </p>
                </div>
                <div class="space-y-1">
                  <input
                    v-model="dish.price"
                    type="number"
                    min="0"
                    step="0.01"
                    inputmode="decimal"
                    class="ui-input w-full"
                    :class="dish.price === null || dish.price === '' ? 'border-amber-400/70' : ''"
                    :placeholder="t('photoImport.pricePlaceholder')"
                    :aria-label="t('photoImport.price')"
                    :aria-invalid="dish.price === null || dish.price === '' ? 'true' : undefined"
                    :aria-describedby="dish.price === null || dish.price === '' ? `photo-import-price-error-${ci}-${di}` : undefined"
                  />
                  <p v-if="dish.price === null || dish.price === ''" :id="`photo-import-price-error-${ci}-${di}`" class="text-[11px] text-amber-300">
                    {{ t("photoImport.priceMissing") }}
                  </p>
                </div>
                <button
                  type="button"
                  class="ui-press ui-touch-target flex items-center justify-center rounded-xl border border-slate-700/60 bg-slate-800/50 px-2 text-slate-400 hover:text-red-300"
                  :aria-label="t('photoImport.removeDish', { name: dish.name })"
                  @click="removeDish(ci, di)"
                >
                  <AppIcon name="close" class="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </div>
            <p v-if="error" class="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2.5 text-xs text-red-300" role="alert">
              {{ error }}
            </p>
            <div class="flex flex-wrap gap-2">
              <button
                class="ui-btn-primary flex-1 justify-center"
                :disabled="confirming || dishCount === 0"
                :aria-busy="confirming"
                @click="confirmImport"
              >
                {{ confirming ? t("common.saving") : t("photoImport.confirmDrafts", { count: dishCount }) }}
              </button>
              <button class="ui-btn-outline justify-center" :disabled="confirming" @click="reset">
                {{ t("photoImport.otherPhoto") }}
              </button>
            </div>
          </fieldset>

          <!-- Step 3: done -->
          <div v-else class="space-y-3">
            <p class="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3 py-2.5 text-sm text-emerald-200" role="status">
              {{ t("photoImport.done", { dishes: result.created_dishes, categories: result.created_categories }) }}
            </p>
            <p v-if="result.skipped" class="text-xs text-slate-400">
              {{ t("photoImport.doneSkipped", { count: result.skipped }) }}
            </p>
            <p class="text-xs text-slate-400">{{ t("photoImport.doneHint") }}</p>
            <button class="ui-btn-primary w-full justify-center" @click="close">
              {{ t("common.done") }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import AppIcon from "./AppIcon.vue";
import api from "../lib/api";
import { useI18n } from "../composables/useI18n";
import { useFocusTrap } from "../composables/useFocusTrap";

const props = defineProps({
  open: { type: Boolean, default: false },
  // Bulk photo attach only makes sense once items exist; the parent
  // page owns that count.
  hasItems: { type: Boolean, default: false },
});
const emit = defineEmits(["close", "imported", "route"]);

const { t } = useI18n();
const dialogRef = ref(null);
useFocusTrap(dialogRef, () => props.open, { onEscape: () => close() });

const stage = ref("pick");
const selectedFile = ref(null);
const previewUrl = ref("");
const extracting = ref(false);
const confirming = ref(false);
const error = ref("");
const notConfigured = ref(false);
const categories = ref([]);
const result = ref({ created_dishes: 0, created_categories: 0, skipped: 0 });
const fileInputRef = ref(null);

const dishCount = computed(() =>
  categories.value.reduce((n, c) => n + c.dishes.length, 0)
);
const missingPriceCount = computed(() =>
  categories.value.reduce(
    (n, c) => n + c.dishes.filter((d) => d.price === null || d.price === "").length,
    0
  )
);

const reset = () => {
  if (extracting.value || confirming.value) return;
  stage.value = "pick";
  selectedFile.value = null;
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value);
  previewUrl.value = "";
  categories.value = [];
  error.value = "";
  notConfigured.value = false;
};

// Heavy46-A: force-close/reopen session guard. The close path itself
// is busy-guarded, but a parent can still flip `open` false->true
// mid-extract/confirm; reset() then no-opped while busy, trapping the
// reopened dialog in the old session and landing its result there.
// Reopening while busy starts a new session: the in-flight request is
// epoch-invalidated (its stage/error/busy-clear no longer land here;
// a confirm that already reached the server still emits `imported`
// once so the parent refreshes). A second import from the new session
// is a fresh explicit action, never a duplicate of the old payload.
let _session = 0;
watch(
  () => props.open,
  (open) => {
    if (!open) return;
    if (extracting.value || confirming.value) {
      _session += 1;
      extracting.value = false;
      confirming.value = false;
    }
    reset();
  }
);

// Heavy32-A: no close while extract/confirm is in flight — reopening
// resets the dialog, then the old request would land its stage/error/
// imported emit in the new session.
const close = () => { if (extracting.value || confirming.value) return; emit("close"); };

const pickFile = (file) => {
  // Heavy41 A: no photo swap mid-extract -- the extract result for
  // the old photo landed under the new preview.
  if (!file || extracting.value || confirming.value) return;
  selectedFile.value = file;
  error.value = "";
  notConfigured.value = false;
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value);
  previewUrl.value = URL.createObjectURL(file);
};
const onFileChange = (e) => pickFile(e.target.files?.[0]);
const onDrop = (e) => pickFile(e.dataTransfer?.files?.[0]);

const extract = async () => {
  if (!selectedFile.value || extracting.value) return;
  const session = _session;
  extracting.value = true;
  error.value = "";
  notConfigured.value = false;
  try {
    const formData = new FormData();
    formData.append("image", selectedFile.value);
    const { data } = await api.post("/owner/menu/photo-import/extract/", formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 90000,
    });
    if (session !== _session) return;
    categories.value = data.categories || [];
    stage.value = "review";
  } catch (e) {
    if (session !== _session) return;
    const code = e?.response?.data?.code;
    // next145: unconfigured vision gets the routed panel, not a
    // generic error line. Match the machine code, not HTTP status.
    if (code === "not_configured") notConfigured.value = true;
    else if (code === "no_dishes") error.value = t("photoImport.noDishes");
    else if (code === "throttled") error.value = t("photoImport.throttled");
    else error.value = e?.response?.data?.detail || t("photoImport.readFailed");
  } finally {
    if (session === _session) extracting.value = false;
  }
};

// Routed panel action: parent closes the dialog and lands the owner
// in the chosen working door (zip / one / bulk).
const routeTo = (target) => {
  if (extracting.value || confirming.value) return;
  emit("route", target);
};

const removeDish = (ci, di) => {
  if (confirming.value) return;
  categories.value[ci].dishes.splice(di, 1);
  if (!categories.value[ci].dishes.length) categories.value.splice(ci, 1);
};

const confirmImport = async () => {
  if (confirming.value) return;
  const session = _session;
  confirming.value = true;
  error.value = "";
  try {
    const payload = {
      categories: categories.value.map((c) => ({
        name: c.name,
        dishes: c.dishes.map((d) => ({
          name: d.name,
          description: d.description || "",
          price: d.price === "" ? null : d.price,
        })),
      })),
    };
    const { data } = await api.post("/owner/menu/photo-import/confirm/", payload);
    emit("imported", data);
    if (session !== _session) return;
    result.value = data;
    stage.value = "done";
  } catch (e) {
    if (session !== _session) return;
    error.value = e?.response?.data?.detail || t("photoImport.confirmFailed");
  } finally {
    if (session === _session) confirming.value = false;
  }
};
</script>
