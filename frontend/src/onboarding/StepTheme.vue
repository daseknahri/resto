<template>
  <div class="space-y-4">
    <!-- Heavy39 A: fieldset locks colours/presets/uploads/back while saving;
         snapshotTheme() after save would mark mid-flight edits as saved.
         Heavy40 A: also locked while a logo/hero upload is in flight
         (colours/presets/picker/clear/drop racing the upload). -->
    <fieldset class="space-y-4 m-0 min-w-0 border-0 p-0" :disabled="saving || uploadingLogo || uploadingHero" :aria-busy="saving || uploadingLogo || uploadingHero">
    <section v-if="!standalone" class="ui-panel space-y-3 p-5 ui-reveal">
      <h2 class="text-xl font-semibold text-white">{{ t("stepTheme.title") }}</h2>
      <p class="ui-subtle">{{ t("stepTheme.description") }}</p>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '28ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepTheme.title") }}</p>
        <component :is="standalone ? 'h2' : 'h3'" class="text-lg font-semibold text-white">{{ t("stepTheme.appearanceSection") }}</component>
      </div>

      <div class="flex flex-wrap gap-1.5">
        <span class="ui-chip">
          <span class="inline-block h-2.5 w-2.5 shrink-0 rounded-full border border-white/10" :style="{ background: form.primary_color }" aria-hidden="true"></span>
          {{ t("stepTheme.primaryColor") }}
        </span>
        <span class="ui-chip">
          <span class="inline-block h-2.5 w-2.5 shrink-0 rounded-full border border-white/10" :style="{ background: form.secondary_color }" aria-hidden="true"></span>
          {{ t("stepTheme.secondaryColor") }}
        </span>
        <span class="ui-chip">
          {{ form.logo_url ? t("stepTheme.logoUploaded") : t("stepTheme.uploadLogo") }}
        </span>
        <span class="ui-chip">
          {{ form.hero_url ? t("stepTheme.heroUploaded") : t("stepTheme.uploadHeroImage") }}
        </span>
      </div>

      <div class="grid gap-4 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)]">
        <div class="space-y-4 rounded-2xl border border-slate-800 bg-slate-950/45 p-4">
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="space-y-2 text-sm text-slate-200">
              <span>{{ t("stepTheme.primaryColor") }}</span>
              <div class="flex items-center gap-3 rounded-xl border border-slate-700 bg-slate-900/80 px-3 py-2">
                <input
                  v-model="form.primary_color"
                  type="color"
                  class="ui-touch-target h-10 w-12 rounded-lg border border-slate-700 bg-slate-900 p-1"
                  :aria-invalid="errors.primary_color ? 'true' : undefined"
                  :aria-describedby="errors.primary_color ? 'step-theme-primary-error' : undefined"
                  @input="clearField('primary_color')"
                />
                <span class="text-xs font-semibold uppercase tracking-[0.2em] tabular-nums text-slate-400">{{ form.primary_color }}</span>
              </div>
              <p v-if="errors.primary_color" id="step-theme-primary-error" role="alert" class="text-xs text-red-300">{{ errors.primary_color }}</p>
            </label>

            <label class="space-y-2 text-sm text-slate-200">
              <span>{{ t("stepTheme.secondaryColor") }}</span>
              <div class="flex items-center gap-3 rounded-xl border border-slate-700 bg-slate-900/80 px-3 py-2">
                <input
                  v-model="form.secondary_color"
                  type="color"
                  class="ui-touch-target h-10 w-12 rounded-lg border border-slate-700 bg-slate-900 p-1"
                  :aria-invalid="errors.secondary_color ? 'true' : undefined"
                  :aria-describedby="errors.secondary_color ? 'step-theme-secondary-error' : undefined"
                  @input="clearField('secondary_color')"
                />
                <span class="text-xs font-semibold uppercase tracking-[0.2em] tabular-nums text-slate-400">{{ form.secondary_color }}</span>
              </div>
              <p v-if="errors.secondary_color" id="step-theme-secondary-error" role="alert" class="text-xs text-red-300">{{ errors.secondary_color }}</p>
            </label>
          </div>

          <div class="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
            <div class="space-y-1">
              <p class="text-sm font-semibold text-slate-100">{{ t("stepTheme.themePresets") }}</p>
              <p class="text-xs text-slate-500">{{ t("stepTheme.presetsFromTemplates") }}</p>
            </div>
            <div class="flex flex-wrap gap-2">
              <button
                v-for="preset in themePresets"
                :key="preset.id"
                type="button"
                class="ui-touch-target ui-press inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-secondary)]"
                :class="isPresetActive(preset) ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                :aria-pressed="isPresetActive(preset)"
                @click="applyThemePreset(preset)"
              >
                <span class="inline-block h-2 w-2 shrink-0 rounded-full border border-white/10" :style="{ background: preset.primary }" aria-hidden="true"></span>
                <span class="inline-block h-2 w-2 shrink-0 rounded-full border border-white/10" :style="{ background: preset.secondary }" aria-hidden="true"></span>
                {{ preset.labelKey ? t(preset.labelKey) : preset.label }}
              </button>
            </div>
          </div>

          <div class="flex items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/60 px-4 py-3">
            <div class="space-y-0.5">
              <p class="text-sm font-semibold text-slate-100">{{ t("stepTheme.fullTemplatesTitle") }}</p>
              <p class="text-xs text-slate-500">{{ t("stepTheme.fullTemplatesHint") }}</p>
            </div>
            <button type="button" class="ui-btn-outline ui-touch-target shrink-0 px-3 py-1.5 text-xs" @click="showTemplatePicker = true">
              {{ t("stepTheme.fullTemplatesCta") }}
            </button>
          </div>
        </div>

        <div class="rounded-2xl border border-slate-800 bg-slate-900/80 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]" :style="previewStyle">
          <div class="space-y-5">
            <div class="space-y-1">
              <p class="ui-section-kicker text-slate-300">{{ t("stepTheme.preview") }}</p>
              <h4 class="text-xl font-semibold text-white">{{ previewTitle }}</h4>
            </div>

            <div class="flex flex-wrap items-center gap-2">
              <img
                v-if="form.logo_url"
                :src="form.logo_url"
                :alt="t('stepTheme.logoPreviewAlt')"
                loading="eager"
                decoding="async"
                class="h-14 w-14 rounded-2xl border border-white/10 object-cover shadow-lg"
                @error="$event.target.style.display='none'"
              />
              <span class="ui-chip inline-flex items-center gap-1.5">
                <span class="inline-block h-2.5 w-2.5 shrink-0 rounded-full border border-white/10" :style="{ background: form.primary_color }" aria-hidden="true"></span>
                <span class="tabular-nums">{{ form.primary_color }}</span>
              </span>
              <span class="ui-chip inline-flex items-center gap-1.5">
                <span class="inline-block h-2.5 w-2.5 shrink-0 rounded-full border border-white/10" :style="{ background: form.secondary_color }" aria-hidden="true"></span>
                <span class="tabular-nums">{{ form.secondary_color }}</span>
              </span>
            </div>

            <div aria-hidden="true" class="rounded-xl overflow-hidden border border-white/10 bg-slate-950/70">
              <div class="flex items-center gap-2 px-3 py-2" :style="{ background: form.primary_color }">
                <img
                  v-if="form.logo_url"
                  :src="form.logo_url"
                  class="h-6 w-6 rounded-md object-cover"
                  alt=""
                  @error="$event.target.style.display='none'"
                />
                <span class="text-xs font-semibold text-white/90">{{ t("stepTheme.previewSampleCategory") }}</span>
              </div>
              <div class="flex items-center justify-between gap-2 px-3 py-2.5">
                <div>
                  <p class="text-sm font-medium text-slate-100">{{ t("stepTheme.previewSampleDish") }}</p>
                  <p class="text-[11px] text-slate-400">{{ t("stepTheme.previewSampleDesc") }}</p>
                </div>
                <div class="flex shrink-0 items-center gap-1.5">
                  <span class="rounded-full px-2 py-0.5 text-[11px] font-bold" :style="{ background: form.secondary_color, color: previewBadgeTextColor }">{{ t("stepTheme.previewSamplePrice") }}</span>
                  <button type="button" tabindex="-1" aria-hidden="true" class="rounded-full border px-2.5 py-1 text-[11px] font-semibold" :style="{ borderColor: form.secondary_color, color: form.secondary_color }">{{ t("stepTheme.previewAddCta") }}</button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '56ms' }">
      <div class="space-y-1">
        <p class="ui-section-kicker">{{ t("stepTheme.mediaSection") }}</p>
        <component :is="standalone ? 'h2' : 'h3'" class="text-lg font-semibold text-white">{{ t("stepTheme.mediaSectionTitle") }}</component>
      </div>

      <div class="grid gap-4 lg:grid-cols-2">
        <div class="space-y-2 text-sm text-slate-200">
          <span>{{ t("stepTheme.logoUrl") }}</span>
          <div
            class="space-y-3 rounded-2xl border border-dashed p-4 transition-colors"
            :class="draggingLogo ? 'border-brand-secondary bg-brand-secondary/10' : 'border-slate-700 bg-slate-900/40'"
            aria-describedby="step-theme-logo-hint"
            @dragenter="draggingLogo = true"
            @dragleave="draggingLogo = false"
            @dragover="preventDropDefaults"
            @drop="dropLogo"
          >
            <div class="flex flex-wrap items-center gap-2">
              <label class="ui-touch-target cursor-pointer rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 transition-colors hover:border-brand-secondary focus-within:border-brand-secondary focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-[var(--color-secondary)]">
                {{ uploadingLogo ? t("stepTheme.uploadingProgress", { progress: logoProgress }) : t("stepTheme.uploadLogo") }}
                <input
                  type="file"
                  accept="image/*"
                  class="hidden"
                  :disabled="uploadingLogo"
                  :aria-invalid="errors.logo_url ? 'true' : undefined"
                  :aria-describedby="errors.logo_url ? 'step-theme-logo-error' : undefined"
                  @change="uploadLogo"
                />
              </label>
              <button
                v-if="form.logo_url"
                class="ui-touch-target ui-press rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 transition-colors hover:border-red-400 hover:text-red-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-400"
                type="button"
                @click="clearLogo"
              >
                {{ t("stepTheme.removeLogo") }}
              </button>
            </div>

            <div class="flex items-center gap-3">
              <img
                v-if="form.logo_url"
                :src="form.logo_url"
                :alt="t('stepTheme.logoPreviewAlt')"
                loading="eager"
                decoding="async"
                class="h-14 w-14 rounded-2xl border border-slate-700 object-cover"
                @error="$event.target.style.display='none'"
              />
              <div class="space-y-1">
                <p id="step-theme-logo-hint" class="text-xs text-slate-300">{{ t("stepTheme.logoDropHint") }}</p>
                <p class="text-[11px] text-slate-500">{{ t("stepTheme.acceptedFormats") }}</p>
              </div>
            </div>

            <div
              v-if="uploadingLogo"
              class="h-1.5 w-full overflow-hidden rounded bg-slate-800"
              role="progressbar"
              :aria-valuenow="logoProgress"
              aria-valuemin="0"
              aria-valuemax="100"
              :aria-label="t('stepTheme.uploadingProgress', { progress: logoProgress })"
            >
              <div class="h-full bg-emerald-400 transition-all duration-150" :style="{ width: `${logoProgress}%` }"></div>
            </div>
          </div>
          <p v-if="errors.logo_url" id="step-theme-logo-error" role="alert" class="text-xs text-red-300">{{ errors.logo_url }}</p>
        </div>

        <div class="space-y-2 text-sm text-slate-200">
          <span>{{ t("stepTheme.heroImageUrl") }}</span>
          <div
            class="space-y-3 rounded-2xl border border-dashed p-4 transition-colors"
            :class="draggingHero ? 'border-brand-secondary bg-brand-secondary/10' : 'border-slate-700 bg-slate-900/40'"
            aria-describedby="step-theme-hero-hint"
            @dragenter="draggingHero = true"
            @dragleave="draggingHero = false"
            @dragover="preventDropDefaults"
            @drop="dropHero"
          >
            <div class="flex flex-wrap items-center gap-2">
              <label class="ui-touch-target cursor-pointer rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 transition-colors hover:border-brand-secondary focus-within:border-brand-secondary focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-[var(--color-secondary)]">
                {{ uploadingHero ? t("stepTheme.uploadingProgress", { progress: heroProgress }) : t("stepTheme.uploadHeroImage") }}
                <input
                  type="file"
                  accept="image/*"
                  class="hidden"
                  :disabled="uploadingHero"
                  :aria-invalid="errors.hero_url ? 'true' : undefined"
                  :aria-describedby="errors.hero_url ? 'step-theme-hero-error' : undefined"
                  @change="uploadHero"
                />
              </label>
              <button
                v-if="form.hero_url"
                class="ui-touch-target ui-press rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 transition-colors hover:border-red-400 hover:text-red-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-400"
                type="button"
                @click="clearHero"
              >
                {{ t("stepTheme.removeHero") }}
              </button>
            </div>

            <div class="space-y-2">
              <div v-if="form.hero_url" class="overflow-hidden rounded-2xl border border-slate-700">
                <img :src="form.hero_url" :alt="t('stepTheme.heroPreviewAlt')" loading="lazy" decoding="async" class="h-40 w-full object-cover" @error="$event.target.style.display='none'" />
              </div>
              <p id="step-theme-hero-hint" class="text-xs text-slate-300">{{ t("stepTheme.heroDropHint") }}</p>
              <p class="text-[11px] text-slate-500">{{ t("stepTheme.acceptedFormats") }}</p>
            </div>

            <div
              v-if="uploadingHero"
              class="h-1.5 w-full overflow-hidden rounded bg-slate-800"
              role="progressbar"
              :aria-valuenow="heroProgress"
              aria-valuemin="0"
              aria-valuemax="100"
              :aria-label="t('stepTheme.uploadingProgress', { progress: heroProgress })"
            >
              <div class="h-full bg-emerald-400 transition-all duration-150" :style="{ width: `${heroProgress}%` }"></div>
            </div>
          </div>
          <p v-if="errors.hero_url" id="step-theme-hero-error" role="alert" class="text-xs text-red-300">{{ errors.hero_url }}</p>
        </div>
      </div>
    </section>

    <section :class="sectionPanelClass" class="ui-reveal" :style="{ '--ui-delay': '84ms' }">
      <div v-if="errors.non_field_errors" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
        <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
        <p class="flex-1 text-sm text-red-300">{{ errors.non_field_errors }}</p>
      </div>

      <div class="flex flex-wrap items-center gap-3">
        <button class="ui-btn-primary ui-touch-target px-5 py-2.5 text-sm" :disabled="saving || uploadingHero || uploadingLogo || !profileLoaded" @click="saveAndNext">
          {{ saving ? t("common.saving") : standalone ? t("common.save") : t("common.saveAndNext") }}
        </button>
        <button v-if="loadFailed" type="button" class="ui-btn-outline ui-touch-target px-5 py-2.5 text-sm" @click="load">{{ t("common.retry") }}</button>
        <button v-if="!standalone" class="ui-btn-outline ui-touch-target px-5 py-2.5 text-sm" @click="$emit('back')">{{ t("common.previous") }}</button>
        <p class="text-sm text-slate-400">{{ status }}</p>
      </div>
    </section>

    <TemplatePickerModal :open="showTemplatePicker" :disabled="saving || uploadingLogo || uploadingHero" @close="showTemplatePicker = false" @applied="onTemplateApplied" />
    </fieldset>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from "vue";
import { profileApi, uploadApi } from "../lib/onboardingApi";
import { THEME_PRESETS } from "./starterTemplates";
import { useI18n } from "../composables/useI18n";
import { useThemeStore } from "../stores/theme";
import { useToastStore } from "../stores/toast";
import { fetchTemplateSummaries } from "../lib/templateCatalog";
import TemplatePickerModal from "../components/TemplatePickerModal.vue";

const form = reactive({
  primary_color: "#0F766E",
  secondary_color: "#F59E0B",
  logo_url: "",
  hero_url: "",
});
const saving = ref(false);
// A3-01: the profile GET runs on mount; until it succeeds the form still holds
// its defaults (#0F766E / #F59E0B, no logo/hero), so Save stays disabled —
// saving now would PUT those defaults over the stored theme.
const profileLoaded = ref(false);
const loadFailed = ref(false);
const uploadingHero = ref(false);
const uploadingLogo = ref(false);
const heroProgress = ref(0);
const logoProgress = ref(0);
const draggingHero = ref(false);
const draggingLogo = ref(false);
const pendingCleanup = ref([]);
// A3-28: last SAVED theme — the dirty baseline. load() and a successful save
// refresh it; anything the owner changed since then is unsaved work that a
// template apply must not silently discard.
const savedTheme = ref({
  primary_color: "#0F766E",
  secondary_color: "#F59E0B",
  logo_url: "",
  hero_url: "",
});
const snapshotTheme = () => {
  savedTheme.value = {
    primary_color: form.primary_color,
    secondary_color: form.secondary_color,
    logo_url: form.logo_url,
    hero_url: form.hero_url,
  };
};
const isThemeDirty = computed(
  () =>
    form.primary_color !== savedTheme.value.primary_color ||
    form.secondary_color !== savedTheme.value.secondary_color ||
    form.logo_url !== savedTheme.value.logo_url ||
    form.hero_url !== savedTheme.value.hero_url
);
const status = ref("");
const errors = reactive({});
const theme = useThemeStore();
const toast = useToastStore();
const { t } = useI18n();
const props = defineProps({
  standalone: {
    type: Boolean,
    default: false,
  },
});
const emit = defineEmits(["next", "back"]);
const showTemplatePicker = ref(false);
const templatePaletteList = ref([]);

const themePresets = computed(() => {
  if (templatePaletteList.value.length) return templatePaletteList.value;
  return THEME_PRESETS;
});

// Dark or light text on the preview price badge, by YIQ luminance of the
// secondary colour — keeps the mockup legible for very dark brand palettes.
const previewBadgeTextColor = computed(() => {
  const hex = String(form.secondary_color || "").replace("#", "");
  if (hex.length !== 6) return "#0B1120";
  const r = parseInt(hex.slice(0, 2), 16);
  const g = parseInt(hex.slice(2, 4), 16);
  const b = parseInt(hex.slice(4, 6), 16);
  return (r * 299 + g * 587 + b * 114) / 1000 >= 140 ? "#0B1120" : "#FFFFFF";
});

const previewStyle = computed(() => ({
  backgroundImage: form.hero_url ? `linear-gradient(180deg, rgba(0,0,0,0.6), rgba(0,0,0,0.9)), url(${form.hero_url})` : undefined,
  backgroundSize: "cover",
  backgroundPosition: "center",
  borderColor: form.primary_color,
}));
const sectionPanelClass = computed(() => "ui-panel space-y-4 p-5");

const previewTitle = computed(() => t("stepTheme.previewTitle"));
const isManagedUpload = (value = "") => /\/uploads\//.test(String(value));
const cleanupManagedUpload = async (value) => {
  if (!isManagedUpload(value)) return;
  try {
    await uploadApi.removeImage(value);
  } catch {
    // Non-blocking cleanup.
  }
};

const queueCleanup = (value) => {
  if (!isManagedUpload(value)) return;
  if (pendingCleanup.value.includes(value)) return;
  pendingCleanup.value.push(value);
};

const flushPendingCleanup = async () => {
  if (!pendingCleanup.value.length) return;
  const stillReferenced = new Set([form.logo_url, form.hero_url].filter(Boolean));
  const queue = [...pendingCleanup.value];
  pendingCleanup.value = [];
  for (const value of queue) {
    if (stillReferenced.has(value)) continue;
    await cleanupManagedUpload(value);
  }
};

const clearField = (field) => {
  if (errors[field]) delete errors[field];
};

const applyThemePreset = (preset) => {
  if (!preset || saving.value || uploadingLogo.value || uploadingHero.value) return;
  form.primary_color = preset.primary;
  form.secondary_color = preset.secondary;
  clearField("primary_color");
  clearField("secondary_color");
  status.value = t("stepTheme.presetSelected", { preset: preset.labelKey ? t(preset.labelKey) : preset.label });
};

const isPresetActive = (preset) =>
  preset &&
  String(form.primary_color || "").toUpperCase() === String(preset.primary || "").toUpperCase() &&
  String(form.secondary_color || "").toUpperCase() === String(preset.secondary || "").toUpperCase();

const loadTemplatePalettes = async () => {
  try {
    // Shared cached catalog — same request the TemplatePickerModal gallery
    // uses, so opening the picker later costs no extra fetch.
    const templates = await fetchTemplateSummaries();
    const seen = new Set();
    const palettes = [];
    for (const tpl of templates) {
      const key = `${String(tpl.theme?.primary_color || "").toUpperCase()}|${String(tpl.theme?.secondary_color || "").toUpperCase()}`;
      if (seen.has(key)) continue;
      seen.add(key);
      palettes.push({
        id: tpl.key,
        label: t("ownerTemplates.kinds." + tpl.key),
        primary: tpl.theme.primary_color,
        secondary: tpl.theme.secondary_color,
      });
    }
    if (palettes.length) templatePaletteList.value = palettes;
  } catch {
    // Fall back to THEME_PRESETS (templatePaletteList stays empty).
  }
};

const load = async () => {
  loadFailed.value = false;
  status.value = "";
  try {
    const data = await profileApi.get();
    if (data) Object.assign(form, data);
    snapshotTheme();
    profileLoaded.value = true;
  } catch {
    profileLoaded.value = false;
    loadFailed.value = true;
    status.value = t("common.loadFailed");
  }
};

const saveAndNext = async () => {
  // A3-01: never save the untouched default form — the profile GET must have
  // succeeded first (the button is disabled until then; this guards programmatic
  // calls too).
  if (saving.value || uploadingLogo.value || uploadingHero.value || !profileLoaded.value) return;
  saving.value = true;
  status.value = "";
  Object.keys(errors).forEach((k) => delete errors[k]);
  try {
    await profileApi.save(form);
    snapshotTheme();
    await flushPendingCleanup();
    theme.apply(form);
    status.value = t("common.saved");
    toast.show(t("stepTheme.toastSaved"), "success");
    if (!props.standalone) emit("next");
  } catch (e) {
    status.value = t("common.saveFailed");
    Object.assign(errors, e?.fieldErrors || {});
    toast.show(e?.message || t("stepTheme.toastSaveFailed"), "error");
  } finally {
    saving.value = false;
  }
};

const preventDropDefaults = (event) => {
  event.preventDefault();
  event.stopPropagation();
};

const fileFromEvent = (event) => {
  if (!event) return null;
  if (event.dataTransfer?.files?.length) return event.dataTransfer.files[0];
  if (event.target?.files?.length) return event.target.files[0];
  return null;
};

const uploadLogoFile = async (file) => {
  if (!file || saving.value || uploadingLogo.value || uploadingHero.value) return;
  uploadingLogo.value = true;
  logoProgress.value = 0;
  clearField("logo_url");
  const old = form.logo_url;
  try {
    const result = await uploadApi.image(file, {
      variant: "logo",
      onProgress: (pct) => {
        logoProgress.value = pct;
      },
    });
    form.logo_url = result.url || "";
    queueCleanup(old);
    toast.show(t("stepTheme.logoUploaded"), "success");
  } catch (e) {
    Object.assign(errors, e?.fieldErrors || {});
    toast.show(e?.message || t("stepTheme.logoUploadFailed"), "error");
  } finally {
    uploadingLogo.value = false;
    draggingLogo.value = false;
  }
};

const uploadHeroFile = async (file) => {
  if (!file || saving.value || uploadingLogo.value || uploadingHero.value) return;
  uploadingHero.value = true;
  heroProgress.value = 0;
  clearField("hero_url");
  const old = form.hero_url;
  try {
    const result = await uploadApi.image(file, {
      variant: "hero",
      onProgress: (pct) => {
        heroProgress.value = pct;
      },
    });
    form.hero_url = result.url || "";
    queueCleanup(old);
    toast.show(t("stepTheme.heroUploaded"), "success");
  } catch (e) {
    Object.assign(errors, e?.fieldErrors || {});
    toast.show(e?.message || t("stepTheme.heroUploadFailed"), "error");
  } finally {
    uploadingHero.value = false;
    draggingHero.value = false;
  }
};

const uploadLogo = async (event) => {
  const file = fileFromEvent(event);
  if (event?.target) event.target.value = "";
  await uploadLogoFile(file);
};

const uploadHero = async (event) => {
  const file = fileFromEvent(event);
  if (event?.target) event.target.value = "";
  await uploadHeroFile(file);
};

const dropLogo = async (event) => {
  preventDropDefaults(event);
  draggingLogo.value = false;
  await uploadLogoFile(fileFromEvent(event));
};

const dropHero = async (event) => {
  preventDropDefaults(event);
  draggingHero.value = false;
  await uploadHeroFile(fileFromEvent(event));
};

const clearHero = async () => {
  if (saving.value || uploadingHero.value) return;
  const old = form.hero_url;
  form.hero_url = "";
  queueCleanup(old);
};

const clearLogo = async () => {
  if (saving.value || uploadingLogo.value) return;
  const old = form.logo_url;
  form.logo_url = "";
  queueCleanup(old);
};

const onTemplateApplied = async () => {
  showTemplatePicker.value = false;
  // A3-28: the template was already applied on the server by the picker, but
  // load() would re-assign the form from the server and discard any unsaved
  // colour/logo/hero edits made since the last save. When the form is dirty,
  // keep the local edits and say so — the next save overwrites the template
  // theme with them; reloading the step takes the template colours instead.
  if (isThemeDirty.value || saving.value || uploadingLogo.value || uploadingHero.value) {
    status.value = t("stepTheme.templateAppliedKeptEdits");
    return;
  }
  await load();
  theme.apply(form);
};

onMounted(() => {
  load();
  loadTemplatePalettes();
});

// A3-29: replaced logo/hero uploads queue in pendingCleanup and were only
// flushed inside saveAndNext — leaving the step (or wizard) without saving
// orphaned the files in storage. Flush on unmount too; flushPendingCleanup
// skips anything still referenced by the form, and cleanup failures are
// already swallowed inside cleanupManagedUpload, so this is best-effort.
// (Inside the wizard the steps are KeepAlive'd, so step-to-step moves do not
// unmount — the flush runs when the wizard / standalone page unmounts.)
onUnmounted(() => {
  void flushPendingCleanup();
});

const standalone = computed(() => props.standalone);

// Run 8 S1 (A3-07): expose the saver so Wizard.saveAndExit can save first.
defineExpose({ saveAndNext, onTemplateApplied });
</script>

