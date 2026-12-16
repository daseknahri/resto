<template>
  <div class="ui-page-shell">
  <section class="space-y-6 py-6 md:space-y-8 md:py-8">
    <header class="ui-hero-ribbon ui-reveal overflow-hidden p-0">
      <div class="grid gap-6 p-5 md:grid-cols-[1.15fr,0.85fr] md:p-6">
        <div class="space-y-4">
          <span class="ui-chip-strong w-fit">{{ t("leadCapture.kicker") }}</span>
          <div class="space-y-2">
            <h1 class="ui-display max-w-3xl text-3xl font-semibold text-white md:text-4xl">{{ t("leadCapture.title") }}</h1>
            <p class="ui-subtle max-w-2xl leading-7 md:text-base">{{ t("leadCapture.description") }}</p>
          </div>
          <div class="flex flex-wrap gap-2 text-xs text-slate-300">
            <span class="ui-data-strip">{{ t("leadCapture.planBasic") }}</span>
            <span class="ui-data-strip">{{ t("leadCapture.planGrowth") }}</span>
            <span class="ui-data-strip">{{ t("leadCapture.planPro") }}</span>
          </div>
        </div>

        <div class="grid gap-3 sm:grid-cols-3 md:grid-cols-1">
          <article class="ui-stat-tile">
            <p class="ui-stat-label">{{ t("common.plan") }}</p>
            <p class="ui-stat-value text-2xl">{{ selectedPlanLabel }}</p>
            <p class="ui-stat-note">{{ selectedPlanDescription }}</p>
          </article>
          <article class="ui-stat-tile">
            <p class="ui-stat-label">{{ t("leadCapture.whatHappensNext") }}</p>
            <p class="ui-stat-value text-2xl">4</p>
            <p class="ui-stat-note">{{ t("leadCapture.step4") }}</p>
          </article>
          <article class="ui-stat-tile">
            <p class="ui-stat-label">{{ t("common.workspace") }}</p>
            <p class="ui-stat-value text-2xl">{{ t("common.owner") }}</p>
            <p class="ui-stat-note">{{ t("leadCapture.qualityRule") }}</p>
          </article>
        </div>
      </div>
    </header>

    <div class="grid gap-6 xl:grid-cols-[1.12fr,0.88fr]">
      <form class="ui-command-deck space-y-4 p-5 md:p-6" novalidate @submit.prevent="submit">
        <div class="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-slate-800/80 bg-slate-950/45 px-4 py-3 text-sm text-slate-300">
          <div>
            <p class="font-medium text-white">{{ t("leadCapture.whatHappensNext") }}</p>
            <p class="mt-1 text-xs text-slate-400">{{ t("leadCapture.qualityRule") }}</p>
          </div>
          <span class="ui-chip-strong">{{ t("common.getStarted") }}</span>
        </div>

        <div class="grid gap-3 sm:grid-cols-2">
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("leadCapture.ownerName") }}
            <input
              v-model.trim="form.name"
              type="text"
              class="ui-input mt-1"
              :class="errors.name ? 'border-red-400' : 'border-slate-700'"
              required
              autocomplete="name"
              :aria-invalid="errors.name ? 'true' : undefined"
              :aria-describedby="errors.name ? 'lead-capture-name-error' : undefined"
              @input="clearError('name')"
            />
            <p v-if="errors.name" id="lead-capture-name-error" class="text-xs text-red-300" role="alert">{{ errors.name }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("common.email") }}
            <input
              v-model.trim="form.email"
              type="email"
              class="ui-input mt-1"
              :class="errors.email ? 'border-red-400' : 'border-slate-700'"
              autocomplete="email"
              inputmode="email"
              spellcheck="false"
              :aria-invalid="errors.email ? 'true' : undefined"
              :aria-describedby="errors.email ? 'lead-capture-email-error' : undefined"
              @input="clearError('email')"
            />
            <p v-if="errors.email" id="lead-capture-email-error" class="text-xs text-red-300" role="alert">{{ errors.email }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("leadCapture.phoneWhatsapp") }}
            <input
              v-model.trim="form.phone"
              type="tel"
              class="ui-input mt-1"
              :class="errors.phone ? 'border-red-400' : 'border-slate-700'"
              placeholder="+212..."
              autocomplete="tel"
              inputmode="tel"
              :aria-invalid="errors.phone ? 'true' : undefined"
              :aria-describedby="errors.phone ? 'lead-capture-phone-error' : undefined"
              @input="clearError('phone')"
            />
            <p v-if="errors.phone" id="lead-capture-phone-error" class="text-xs text-red-300" role="alert">{{ errors.phone }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("common.plan") }}
            <select
              v-model="form.plan_code"
              class="ui-input mt-1"
              :class="errors.plan_code ? 'border-red-400' : 'border-slate-700'"
              required
              :aria-invalid="errors.plan_code ? 'true' : undefined"
              :aria-describedby="errors.plan_code ? 'lead-capture-plan-error' : undefined"
              aria-required="true"
              @change="clearError('plan_code')"
            >
              <option value="basic">{{ planOptionLabel("basic", t("leadCapture.basicOption")) }}</option>
              <option value="growth">{{ t("leadCapture.growthOption") }}</option>
              <option value="pro">{{ planOptionLabel("pro", t("leadCapture.proOption")) }}</option>
            </select>
            <p v-if="errors.plan_code" id="lead-capture-plan-error" class="text-xs text-red-300" role="alert">{{ errors.plan_code }}</p>
          </label>
        </div>

        <label class="space-y-1 text-sm text-slate-200">
          {{ t("common.notes") }}
          <textarea
            v-model.trim="form.notes"
            rows="4"
            class="ui-textarea mt-1"
            :class="errors.notes ? 'border-red-400' : 'border-slate-700'"
            :placeholder="t('leadCapture.notesPlaceholder')"
            :aria-invalid="errors.notes ? 'true' : undefined"
            :aria-describedby="errors.notes ? 'lead-capture-notes-error' : undefined"
            @input="clearError('notes')"
          ></textarea>
          <p v-if="errors.notes" id="lead-capture-notes-error" class="text-xs text-red-300" role="alert">{{ errors.notes }}</p>
        </label>

        <input v-model="form.hp" type="text" class="hidden" autocomplete="off" tabindex="-1" aria-hidden="true" />

        <div class="flex flex-wrap items-center justify-between gap-3 text-sm">
          <span class="text-slate-400">{{ t("leadCapture.responseTarget") }}</span>
          <span v-if="lead.success" role="status" class="text-emerald-400">{{ t("leadCapture.submittedOk") }}</span>
          <span v-else-if="lead.error" role="alert" class="text-red-400">{{ lead.error }}</span>
        </div>

        <div class="flex flex-wrap items-center gap-3">
          <button type="submit" :disabled="lead.submitting || lead.success" :aria-busy="lead.submitting" class="ui-btn-primary ui-touch-target inline-flex items-center gap-2 disabled:opacity-60">
            <svg v-if="lead.submitting" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
            {{ lead.submitting ? t("leadCapture.submitting") : lead.success ? t("leadCapture.submitted") : t("leadCapture.submitLead") }}
          </button>
          <span class="text-xs text-slate-500">{{ t("leadCapture.step1") }}</span>
        </div>
      </form>

      <aside class="space-y-4">
        <article class="ui-command-deck ui-reveal p-5" :style="{ '--ui-delay': '60ms' }">
          <p class="ui-kicker">{{ t("common.plan") }}</p>
          <div class="mt-4 grid gap-3">
            <button
              type="button"
              class="ui-selection-card p-4 text-start"
              :data-active="form.plan_code === 'basic'"
              :aria-pressed="form.plan_code === 'basic'"
              @click="form.plan_code = 'basic'"
            >
              <p class="text-sm font-semibold text-white">{{ t("leadCapture.planNameBasic") }}</p>
              <p class="mt-1 text-xs text-slate-400">{{ t("leadCapture.planBasic") }}</p>
            </button>
            <button
              type="button"
              class="ui-selection-card p-4 text-start"
              :data-active="form.plan_code === 'growth'"
              :aria-pressed="form.plan_code === 'growth'"
              @click="form.plan_code = 'growth'"
            >
              <p class="text-sm font-semibold text-white">{{ t("leadCapture.planNameGrowth") }}</p>
              <p class="mt-1 text-xs text-slate-400">{{ t("leadCapture.planGrowth") }}</p>
            </button>
            <button
              type="button"
              class="ui-selection-card p-4 text-start"
              :data-active="form.plan_code === 'pro'"
              :aria-pressed="form.plan_code === 'pro'"
              @click="form.plan_code = 'pro'"
            >
              <p class="text-sm font-semibold text-white">{{ t("leadCapture.planNamePro") }}</p>
              <p class="mt-1 text-xs text-slate-400">{{ t("leadCapture.planPro") }}</p>
            </button>
          </div>
        </article>

        <article class="ui-spotlight-card ui-reveal p-5" :style="{ '--ui-delay': '120ms' }">
          <p class="ui-kicker">{{ t("leadCapture.whatHappensNext") }}</p>
          <ol class="mt-4 space-y-3 text-sm text-slate-200">
            <li class="flex items-start gap-3"><span class="ui-step-badge shrink-0">1</span><span>{{ t("leadCapture.step1") }}</span></li>
            <li class="flex items-start gap-3"><span class="ui-step-badge shrink-0">2</span><span>{{ t("leadCapture.step2") }}</span></li>
            <li class="flex items-start gap-3"><span class="ui-step-badge shrink-0">3</span><span>{{ t("leadCapture.step3") }}</span></li>
            <li class="flex items-start gap-3"><span class="ui-step-badge shrink-0">4</span><span>{{ t("leadCapture.step4") }}</span></li>
          </ol>
        </article>

        <article class="ui-panel-soft ui-reveal p-5" :style="{ '--ui-delay': '180ms' }">
          <p class="ui-kicker">{{ t("leadCapture.planGuidance") }}</p>
          <div class="mt-4 space-y-3 text-sm text-slate-200">
            <div
              class="ui-selection-card p-3"
              :data-active="form.plan_code === 'basic'"
              role="presentation"
            >
              <p class="font-semibold text-white">{{ t("leadCapture.planNameBasic") }}</p>
              <p class="mt-1 text-slate-400">{{ t("leadCapture.planBasic") }}</p>
            </div>
            <div
              class="ui-selection-card p-3"
              :data-active="form.plan_code === 'growth'"
              role="presentation"
            >
              <p class="font-semibold text-white">{{ t("leadCapture.planNameGrowth") }}</p>
              <p class="mt-1 text-slate-400">{{ t("leadCapture.planGrowth") }}</p>
            </div>
            <div
              class="ui-selection-card p-3"
              :data-active="form.plan_code === 'pro'"
              role="presentation"
            >
              <p class="font-semibold text-white">{{ t("leadCapture.planNamePro") }}</p>
              <p class="mt-1 text-slate-400">{{ t("leadCapture.planPro") }}</p>
            </div>
          </div>
        </article>
      </aside>
    </div>
  </section>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { useI18n } from "../composables/useI18n";
import { useLeadStore } from "../stores/lead";
import { fetchPlanPricing, formatPlanPrice, resolvePlanPricing } from "../lib/pricing";

const lead = useLeadStore();
const route = useRoute();
const { t } = useI18n();

const form = reactive({
  name: "",
  email: "",
  phone: "",
  plan_code: "basic",
  notes: "",
  hp: "",
});

const errors = reactive({
  name: "",
  email: "",
  phone: "",
  plan_code: "",
  notes: "",
});

// Founding prices (99 menu-only / 249 full POS) on the plan picker:
// live API price wins, lib/pricing founding fallback covers offline/unseeded.
const livePricing = ref({});
const planOptionLabel = (code, label) => {
  const resolved = resolvePlanPricing(livePricing.value, code);
  const price = formatPlanPrice(resolved.price);
  if (!price) return label;
  return `${label} - ${price} ${resolved.currency}/${t("pricing.period." + resolved.period)}`;
};

const selectedPlanLabel = computed(() => {
  if (form.plan_code === "growth") return t("leadCapture.planNameGrowth");
  if (form.plan_code === "pro") return t("leadCapture.planNamePro");
  return t("leadCapture.planNameBasic");
});

const selectedPlanDescription = computed(() => {
  if (form.plan_code === "growth") return t("leadCapture.planGrowth");
  if (form.plan_code === "pro") return t("leadCapture.planPro");
  return t("leadCapture.planBasic");
});

const applyPlanFromQuery = () => {
  const requested = String(route.query.plan || "").toLowerCase();
  if (requested === "starter") {
    form.plan_code = "basic";
    return;
  }
  if (["basic", "growth", "pro"].includes(requested)) {
    form.plan_code = requested;
  }
};

const clearError = (field) => {
  if (errors[field]) errors[field] = "";
};

const validate = () => {
  Object.keys(errors).forEach((k) => {
    errors[k] = "";
  });

  let valid = true;
  if (!form.name || form.name.length < 2) {
    errors.name = t("leadCapture.nameError");
    valid = false;
  }

  if (!form.email && !form.phone) {
    errors.email = t("leadCapture.contactRequired");
    errors.phone = t("leadCapture.contactRequired");
    valid = false;
  }

  if (form.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email)) {
    errors.email = t("leadCapture.invalidEmail");
    valid = false;
  }

  if (!["basic", "growth", "pro"].includes(form.plan_code)) {
    errors.plan_code = t("leadCapture.invalidPlan");
    valid = false;
  }

  return valid;
};

const submit = async () => {
  if (!validate()) return;
  await lead.submitLead({ ...form, source: "landing" });
  if (lead.success) {
    Object.assign(form, { name: "", email: "", phone: "", notes: "", hp: "" });
    Object.keys(errors).forEach((k) => { errors[k] = ""; });
  }
};

onMounted(async () => {
  applyPlanFromQuery();
  livePricing.value = await fetchPlanPricing();
});
watch(() => route.query.plan, applyPlanFromQuery);
</script>
