<template>
  <!-- overflow-x-clip: defensive mobile-overflow containment. The e2e mobile
       breakpoint spec measured a 390px horizontal overflow on this page in CI that
       is NOT reproducible locally across any step/data/timing (the shell, journey
       nav, and step content all clip correctly) — so it comes from a stray,
       data-dependent element in the real backend. `clip` contains any such stray
       horizontal overflow without creating a scroll container or forcing overflow-y
       (unlike `hidden`), and does not affect the nav's own overflow-x-auto scroll. -->
  <div class="ui-shell ui-safe-bottom overflow-x-clip">
    <div class="mx-auto max-w-6xl space-y-6 px-4 py-6">
      <!-- Page header -->
      <header class="ui-hero-ribbon ui-reveal px-4 py-3.5 md:px-5 md:py-4">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="min-w-0">
            <p class="ui-kicker">{{ t("onboardingWizard.kicker") }}</p>
            <h1 class="ui-display text-2xl font-semibold leading-tight text-white md:text-3xl">
              {{ t("onboardingWizard.title", { catalog }) }}
            </h1>
          </div>
          <div class="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
            <span class="ui-data-strip tabular-nums">
              {{ t("onboardingWizard.stepProgress", { current, total: steps.length, pct: progressPct }) }}
            </span>
            <span class="ui-data-strip">
              {{ published ? t("onboardingWizard.published") : t("onboardingWizard.draft") }}
            </span>
            <!-- Escape hatch: saveAndExit persists the active step's edits first
                 (then the step index), so this leaves to the dashboard without
                 the unsaved-changes prompt. -->
            <button
              type="button"
              class="ui-btn-outline ui-touch-target px-3 py-1.5 text-xs"
              :disabled="savingExit"
              @click="saveAndExit"
            >
              {{ t("onboardingWizard.saveAndExit") }}
            </button>
          </div>
        </div>
        <!-- Progress bar -->
        <div class="ui-journey-progress mt-3" role="progressbar" :aria-valuenow="progressPct" aria-valuemin="0" aria-valuemax="100" :aria-label="t('onboardingWizard.stepProgress', { current, total: steps.length, pct: progressPct })">
          <span :style="{ width: `${progressPct}%` }" />
        </div>
      </header>

      <!-- Resume banner: shown when a saved session restored a step past the first. -->
      <div
        v-if="resumedStep > 1 && current === resumedStep"
        class="ui-reveal flex flex-wrap items-center justify-between gap-3 rounded-xl border border-sky-500/40 bg-sky-500/10 px-4 py-2.5 text-sm text-sky-100"
        role="status"
      >
        <span>{{ t("onboardingWizard.resumedFromStep", { current: resumedStep }) }}</span>
        <button
          type="button"
          class="ui-btn-outline ui-touch-target shrink-0 px-3 py-1.5 text-xs"
          @click="startFromStepOne"
        >
          {{ t("onboardingWizard.startFromStepOne") }}
        </button>
      </div>

      <div class="grid min-w-0 gap-6 lg:grid-cols-[320px,1fr]">
        <!-- Step navigation -->
        <aside class="min-w-0">
          <nav class="ui-journey-rail" :aria-label="t('onboardingWizard.kicker')">
            <!-- Mobile: horizontal scroll; desktop: vertical flex -->
            <div ref="stepRailRef" class="ui-scroll-row max-w-full lg:flex lg:flex-col lg:gap-2.5 lg:overflow-visible lg:pb-0">
              <button
                v-for="(step, index) in steps"
                :key="step.id"
                type="button"
                class="ui-journey-step ui-reveal shrink-0 flex min-w-[200px] items-start gap-3 lg:min-w-0 disabled:cursor-not-allowed disabled:opacity-50"
                :data-active="current === step.id ? 'true' : undefined"
                :data-complete="(step.id < current || (published && step.id === steps.length)) ? 'true' : undefined"
                :data-locked="!canNavigateTo(step.id) ? 'true' : undefined"
                :aria-current="current === step.id ? 'step' : undefined"
                :aria-disabled="!canNavigateTo(step.id) ? 'true' : undefined"
                :disabled="!canNavigateTo(step.id)"
                :aria-label="`${step.id}. ${stepTitle(step)}`"
                :title="!canNavigateTo(step.id) ? t('onboardingWizard.stepLockedHint') : undefined"
                :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
                @click="goToStep(step.id)"
              >
                <!-- Step number badge -->
                <span
                  class="ui-step-badge shrink-0"
                  :data-complete="(step.id < current || (published && step.id === steps.length)) ? 'true' : undefined"
                  aria-hidden="true"
                >
                  {{ step.id }}
                </span>
                <!-- Step label + description -->
                <div class="min-w-0 space-y-0.5 text-start">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <p
                      class="truncate font-semibold"
                      :class="current === step.id ? 'text-white' : 'text-slate-300'"
                    >
                      {{ stepTitle(step) }}
                    </p>
                    <span
                      v-if="step.id < current || (published && step.id === steps.length)"
                      class="ui-chip shrink-0 text-emerald-300"
                    >
                      {{ t("common.saved") }}
                    </span>
                  </div>
                  <p class="truncate text-xs text-slate-500">{{ stepDescription(step) }}</p>
                </div>
              </button>
            </div>
          </nav>
        </aside>

        <!-- Active step content -->
        <section class="min-w-0 space-y-3">
          <!-- Terse SR announcement on step change; the broad aria-live was
               removed so the whole step isn't re-read on every navigation. -->
          <span class="sr-only" role="status" aria-live="polite" aria-atomic="true">{{ stepAnnouncement }}</span>
          <!-- A3-34: input/change inside the step panel marks the wizard dirty, so the
               leave guards only fire after a real edit (not on a fresh mount). -->
          <div ref="stepPanelRef" tabindex="-1" class="ui-panel p-4 focus:outline-none" @input="markDirty" @change="markDirty">
            <KeepAlive>
              <component :is="currentComponent" ref="stepRef" @next="next" @back="back" @publish="publish" @can-publish="onCanPublish" />
            </KeepAlive>
          </div>
          <!-- Footer hint -->
          <p class="ui-subtle px-1 text-xs text-slate-500">
            {{ t("onboardingWizard.footerHint") }}
          </p>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { onBeforeRouteLeave, useRouter } from "vue-router";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useI18n } from "../composables/useI18n";
import { useVocabulary } from "../composables/useVocabulary";
import { steps } from "../onboarding/steps";
import StepStart from "./StepStart.vue";
import StepBrand from "./StepBrand.vue";
import StepCategories from "./StepCategories.vue";
import StepDishes from "./StepDishes.vue";
import StepTheme from "./StepTheme.vue";
import StepPublish from "./StepPublish.vue";
import { useTenantStore } from "../stores/tenant";

const current = ref(1);
// Ref to the active step component (inside KeepAlive) — "Save & exit" calls the
// step's own saver through it before leaving (A3-07).
const stepRef = ref(null);
// In-flight "Save & exit" — the button is disabled while the step save runs so
// a double-click cannot navigate away twice.
const savingExit = ref(false);
// Highest step the user has legitimately reached (advanced into via `next` or a
// restored session). Forward jumps past `highestCompleted + 1` are blocked; going
// back to any already-reached step stays free.
const highestCompleted = ref(1);
// Mirrors StepPublish's canPublish (menu non-empty + brand/profile essentials);
// gates the final Publish step so an unfinished setup can't be reached via the nav.
const canPublishStep = ref(false);
const published = ref(false);
// Set to the restored step (>1) when a saved session resumes past the first step,
// so a small banner can offer to start over from step 1.
const resumedStep = ref(0);
const tenant = useTenantStore();
const router = useRouter();
const { t } = useI18n();
const { confirm } = useConfirmModal();
const { catalog, groupSingular, groupPlural, itemSingular, itemPlural } = useVocabulary();
// Set while intentionally leaving via "Save & exit"; lets the route guard skip
// the confirm since the step is already persisted.
const exitingToDashboard = ref(false);
// A3-34: dirty tracking for the leave guards. Set by input/change events inside
// the active step panel; cleared whenever the step changes (a new step starts
// clean) and once the tenant is published. Steps expose no isDirty flag, so
// this is the shell-level proxy — button-only mutations (e.g. a theme-preset
// pick) do not mark dirty; see REPORT.md remainder.
const isDirty = ref(false);
const markDirty = () => {
  isDirty.value = true;
};
const mapping = {
  1: StepStart,
  2: StepBrand,
  3: StepCategories,
  4: StepDishes,
  5: StepTheme,
  6: StepPublish,
};
const currentComponent = computed(() => mapping[current.value]);
const progressPct = computed(() => Math.round((current.value / steps.length) * 100));

// Vocabulary-aware step title: categories step uses groupSingular, dishes step uses itemSingular.
const stepTitle = (step) => {
  if (step.titleKey === "onboardingWizard.steps.categories.title") {
    return t(step.titleKey, { group: groupSingular.value });
  }
  if (step.titleKey === "onboardingWizard.steps.dishes.title") {
    return t(step.titleKey, { item: itemSingular.value });
  }
  return t(step.titleKey);
};

// Heavy28 C: descriptions carry the same vocabulary (shop sees
// Products/Sections, not dishes/categories).
const stepDescription = (step) =>
  t(step.descriptionKey, { group: groupPlural.value, item: itemPlural.value });

// ── Step-change a11y: terse SR announcement + move focus to the new step ──────
// Replaces the old broad aria-live on the step <main>, which re-read the entire
// step (heading + every field) on each navigation.
const stepPanelRef = ref(null);
const stepAnnouncement = computed(() => {
  const step = steps[current.value - 1];
  if (!step) return "";
  return t("onboardingWizard.stepAnnounce", { n: current.value, total: steps.length, title: stepTitle(step) });
});
const stepStorageKey = computed(() => {
  const slug = tenant.meta?.slug || "tenant";
  return `resto:onboarding-step:v2:${slug}`;
});

// A step is reachable if it has already been completed, is the next one in line,
// or is an earlier (backward) step. The final Publish step additionally requires
// the menu to be publish-ready so an empty setup can't be jumped to via the nav.
const canNavigateTo = (stepId) => {
  // The Publish step must stay gated on canPublishStep even once highestCompleted
  // has reached it — otherwise a prerequisite invalidated later (e.g. menu emptied
  // out) would leave a stale, still-navigable nav item.
  if (stepId === steps.length && !canPublishStep.value) return false;
  if (stepId <= highestCompleted.value) return true;
  if (stepId > highestCompleted.value + 1) return false;
  return true;
};

const goToStep = (stepId) => {
  if (!canNavigateTo(stepId)) return;
  current.value = stepId;
};

const next = () => {
  if (current.value < steps.length) {
    current.value += 1;
    if (current.value > highestCompleted.value) highestCompleted.value = current.value;
  }
};
const back = () => {
  if (current.value > 1) current.value -= 1;
};

const onCanPublish = (value) => {
  canPublishStep.value = value === true;
};

const publish = async () => {
  published.value = true;
  current.value = steps.length;
  highestCompleted.value = steps.length;
  persistStep();
  await router.push({ name: "owner-launch" });
};

const restoreStep = () => {
  if (typeof window === "undefined") return;
  // Heavy35-A: blocked storage degrades to starting at step 1, never a crash.
  let raw;
  try { raw = window.localStorage.getItem(stepStorageKey.value); } catch { return; }
  const parsed = Number.parseInt(raw || "1", 10);
  if (!Number.isFinite(parsed)) return;
  if (parsed >= 1 && parsed <= steps.length) {
    current.value = parsed;
    // A previously-reached step is legitimately reachable again on resume.
    if (parsed > highestCompleted.value) highestCompleted.value = parsed;
    // Surface a resume banner only when we landed past the first step.
    resumedStep.value = parsed > 1 ? parsed : 0;
  }
};

// Reset the wizard to the first step and dismiss the resume banner. Behaviour is
// just moving the step index; the persistStep watcher records the new position.
const startFromStepOne = () => {
  current.value = 1;
  resumedStep.value = 0;
};

const persistStep = () => {
  if (typeof window === "undefined") return;
  try { window.localStorage.setItem(stepStorageKey.value, String(current.value)); } catch { /* best-effort */ }
};

// Friendly exit to the owner dashboard. The active step's edits are saved FIRST
// (A3-07): persistStep() only writes the step number to localStorage, so the
// old saveAndExit lost every unsaved edit when the wizard unmounted even though
// the label promised a save. Steps expose their saver for this — saveAll / save
// (boolean: false = validation/API failure, stay put) or saveAndNext (which
// signals success by emitting "next" and advancing the step; a validation
// failure returns early without advancing). Steps that expose no saver
// (StepStart has nothing to save) keep the old persist-and-leave behaviour.
// The route-leave guard is skipped through `exitingToDashboard` only once the
// save has succeeded.
const saveCurrentStep = async () => {
  const step = stepRef.value;
  if (!step) return true;
  const saver = step.saveAll || step.save;
  if (typeof saver === "function") {
    const result = await saver();
    return result !== false;
  }
  const advancer = step.saveAndNext;
  if (typeof advancer === "function") {
    const before = current.value;
    await advancer();
    return current.value !== before;
  }
  return true;
};

const saveAndExit = async () => {
  if (savingExit.value) return;
  savingExit.value = true;
  try {
    let saved = true;
    try {
      saved = await saveCurrentStep();
    } catch {
      saved = false;
    }
    if (!saved) return;
    persistStep();
    exitingToDashboard.value = true;
    try {
      await router.push({ name: "owner-home" });
    } finally {
      exitingToDashboard.value = false;
    }
  } finally {
    savingExit.value = false;
  }
};

onMounted(async () => {
  if (!tenant.meta) await tenant.fetchMeta();
  published.value = tenant.meta?.profile?.is_menu_published === true;
  // An already-published tenant has legitimately completed every step.
  if (published.value) {
    highestCompleted.value = steps.length;
    canPublishStep.value = true;
    // Re-entry guard: redirect a published tenant away from the wizard so
    // they land on the owner dashboard instead of re-running setup.
    // Only redirect when we can positively confirm published state; if the
    // meta fetch failed (tenant.meta is null) we fall through and allow the
    // wizard — conservative / non-breaking.
    if (tenant.meta) {
      await router.replace({ name: "owner-home" });
      return;
    }
  }
  restoreStep();
});

watch(current, persistStep);
// A3-34: entering a step starts it clean — edits inside the new step re-mark
// dirty via the panel's input/change listeners above.
watch(current, () => {
  isDirty.value = false;
});
// Move keyboard/SR focus to the new step's panel so navigation lands the user
// at the start of the new content (WCAG 2.4.3) instead of leaving focus behind.
watch(current, () => {
  nextTick(() => stepPanelRef.value?.focus());
});
// Mobile step rail is a horizontal scroll row of 200px steps: on resume or
// Next, the active step can sit off-screen with no visual cue which step is
// current. Scroll it into view (instant under reduced motion; jsdom-safe).
const stepRailRef = ref(null);
const scrollActiveStepIntoView = () => {
  const rail = stepRailRef.value;
  const active = rail?.querySelector?.('[aria-current="step"]');
  if (!active || typeof active.scrollIntoView !== "function") return;
  const reduced =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  active.scrollIntoView({ block: "nearest", inline: "center", behavior: reduced ? "auto" : "smooth" });
};
watch(current, () => nextTick(scrollActiveStepIntoView));
onMounted(() => nextTick(scrollActiveStepIntoView));
watch(stepStorageKey, () => {
  restoreStep();
  persistStep();
});

// ── Unsaved-changes guard ────────────────────────────────────────────────────
// Warn before browser tab close / hard navigation — only when there are unsaved
// edits (A3-34: the old guard warned on every close while unpublished, even
// with zero edits).
const beforeUnloadHandler = (e) => {
  if (published.value || !isDirty.value) return; // wizard completed, or nothing edited — no need to warn
  e.preventDefault();
  e.returnValue = ""; // required for Chrome
};

onMounted(() => window.addEventListener("beforeunload", beforeUnloadHandler));
onUnmounted(() => window.removeEventListener("beforeunload", beforeUnloadHandler));

// Warn before in-app (Vue Router) navigation away from the wizard. Uses the app's
// confirm modal (async guard) instead of a raw window.confirm for a consistent,
// less alarming prompt. "Save & exit" bypasses this via exitingToDashboard.
onBeforeRouteLeave(async (to) => {
  if (published.value || exitingToDashboard.value) return true;
  // A3-34: Preview (/menu) and Launch (/owner/launch) are in-wizard links from
  // StepPublish — leaving through them needs no prompt.
  const destPath = to?.path || "";
  if (to?.name === "owner-launch" || destPath === "/menu" || destPath === "/owner/launch") return true;
  // A3-34: no edits, no prompt — the old guard confirmed on ANY route leave.
  if (!isDirty.value) return true;
  return await confirm({
    title: t("onboardingWizard.leaveConfirmTitle"),
    body: t("onboardingWizard.leaveConfirm"),
    confirmLabel: t("onboardingWizard.leaveConfirmCta"),
    danger: false,
  });
});
</script>
