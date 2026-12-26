<template>
  <div class="ui-page-shell">
    <section class="space-y-6 py-6 md:space-y-8 md:py-8">
      <header class="ui-hero-ribbon ui-reveal overflow-hidden p-0">
        <div class="grid gap-6 p-5 md:grid-cols-[1.15fr,0.85fr] md:p-6">
          <div class="space-y-4">
            <span class="ui-chip-strong w-fit">{{ t("signup.kicker") }}</span>
            <div class="space-y-2">
              <h1 class="ui-display max-w-3xl text-3xl font-semibold text-white md:text-4xl">{{ t("signup.title") }}</h1>
              <p class="ui-subtle max-w-2xl leading-7 md:text-base">{{ t("signup.description") }}</p>
            </div>
            <p class="text-sm text-emerald-300">{{ t("signup.trialNote", { days: trialDays, grace: graceDays }) }}</p>
          </div>
          <div class="grid gap-3 sm:grid-cols-3 md:grid-cols-1">
            <article class="ui-stat-tile">
              <p class="ui-stat-label">{{ t("common.plan") }}</p>
              <p class="ui-stat-value text-2xl">{{ selectedPlanLabel }}</p>
              <p class="ui-stat-note">{{ selectedPlanDescription }}</p>
            </article>
          </div>
        </div>
      </header>

      <div v-if="created" class="ui-command-deck space-y-4 p-5 md:p-6" role="status">
        <h2 class="ui-display text-2xl font-semibold text-white">{{ t("signup.successTitle") }}</h2>
        <p class="text-sm leading-6 text-slate-300">{{ t("signup.successBody") }}</p>
        <p class="text-sm font-semibold text-slate-100">{{ created.tenant.name }} · {{ created.tenant.domain || created.tenant.slug }}</p>
        <ol class="list-decimal space-y-1 ps-5 text-sm leading-6 text-slate-300">
          <li>{{ t("signup.successStep1") }}</li>
          <li>{{ t("signup.successStep2") }}</li>
          <li>{{ t("signup.successStep3") }}</li>
          <li>{{ t("signup.successStep4") }}</li>
        </ol>
        <p v-if="successTrialEnd" class="text-sm text-emerald-300">{{ t("signup.successTrial", { date: successTrialEnd, amount: successAmount, currency: successCurrency }) }}</p>
        <p class="text-xs text-slate-400">{{ t("signup.successKeep", { days: trialDays }) }}</p>
        <a :href="signinUrl" class="ui-btn-primary ui-touch-target inline-flex px-5 py-2 text-sm">{{ t("signup.goSignin") }}</a>
      </div>

      <form v-else class="ui-command-deck space-y-4 p-5 md:p-6" novalidate @submit.prevent="submit">
        <div class="grid gap-3 sm:grid-cols-2">
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("signup.restaurantName") }}
            <input v-model.trim="form.restaurant_name" type="text" class="ui-input mt-1" :disabled="submitting" required autocomplete="organization" :aria-invalid="errors.restaurant_name ? 'true' : undefined" :aria-describedby="errors.restaurant_name ? 'signup-restaurant-error' : undefined" @input="clearError('restaurant_name')" />
            <p v-if="errors.restaurant_name" id="signup-restaurant-error" class="text-xs text-red-300" role="alert">{{ errors.restaurant_name }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("signup.ownerName") }}
            <input v-model.trim="form.owner_name" type="text" class="ui-input mt-1" :disabled="submitting" autocomplete="name" :aria-invalid="errors.owner_name ? 'true' : undefined" :aria-describedby="errors.owner_name ? 'signup-owner-error' : undefined" @input="clearError('owner_name')" />
            <p v-if="errors.owner_name" id="signup-owner-error" class="text-xs text-red-300" role="alert">{{ errors.owner_name }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("common.email") }}
            <input v-model.trim="form.email" type="email" class="ui-input mt-1" :disabled="submitting" autocomplete="email" inputmode="email" spellcheck="false" :aria-invalid="errors.email ? 'true' : undefined" :aria-describedby="errors.email ? 'signup-email-error' : undefined" @input="clearError('email')" />
            <p v-if="errors.email" id="signup-email-error" class="text-xs text-red-300" role="alert">{{ errors.email }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("leadCapture.phoneWhatsapp") }}
            <input v-model.trim="form.phone" type="tel" class="ui-input mt-1" :disabled="submitting" placeholder="+212..." autocomplete="tel" inputmode="tel" :aria-invalid="errors.phone ? 'true' : undefined" :aria-describedby="errors.phone ? 'signup-phone-error' : undefined" @input="clearError('phone')" />
            <p v-if="errors.phone" id="signup-phone-error" class="text-xs text-red-300" role="alert">{{ errors.phone }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("signup.password") }}
            <input v-model="form.password" type="password" class="ui-input mt-1" :disabled="submitting" autocomplete="new-password" :aria-invalid="errors.password ? 'true' : undefined" :aria-describedby="errors.password ? 'signup-password-error signup-password-hint' : 'signup-password-hint'" @input="clearError('password')" />
            <span id="signup-password-hint" class="text-xs text-slate-500">{{ t("signup.passwordHint") }}</span>
            <p v-if="errors.password" id="signup-password-error" class="text-xs text-red-300" role="alert">{{ errors.password }}</p>
          </label>
          <label class="space-y-1 text-sm text-slate-200">
            {{ t("signup.slug") }}
            <input v-model.trim="form.slug" type="text" class="ui-input mt-1" :disabled="submitting" autocomplete="off" spellcheck="false" :aria-invalid="errors.slug ? 'true' : undefined" :aria-describedby="errors.slug ? 'signup-slug-error signup-slug-hint' : 'signup-slug-hint'" @input="clearError('slug')" />
            <span id="signup-slug-hint" class="text-xs text-slate-500">{{ t("signup.slugHint") }}</span>
            <p v-if="errors.slug" id="signup-slug-error" class="text-xs text-red-300" role="alert">{{ errors.slug }}</p>
          </label>
        </div>

        <!-- Business type first: a shop must start as a shop (catalogue
             wording, no tables/reservations/kitchen), not as a restaurant
             corrected later in onboarding. -->
        <label class="block space-y-1 text-sm text-slate-200">
          {{ t("stepPublish.businessTypeLabel") }}
          <select id="signup-business-type" v-model="form.business_type" class="ui-input mt-1" :disabled="submitting" :aria-invalid="errors.business_type ? 'true' : undefined" :aria-describedby="errors.business_type ? 'signup-business-type-error' : undefined" @change="clearError('business_type')">
          <option value="restaurant">{{ t("stepPublish.businessTypeRestaurant") }}</option>
          <option value="cafe">{{ t("stepPublish.businessTypeCafe") }}</option>
          <option value="bakery">{{ t("stepPublish.businessTypeBakery") }}</option>
          <option value="grocery">{{ t("stepPublish.businessTypeGrocery") }}</option>
          <option value="retail">{{ t("stepPublish.businessTypeRetail") }}</option>
          <option value="pharmacy">{{ t("stepPublish.businessTypePharmacy") }}</option>
          <option value="other">{{ t("stepPublish.businessTypeOther") }}</option>
          </select>
          <span class="block text-xs text-slate-500">{{ t("stepPublish.businessTypeHint") }}</span>
          <p v-if="form.business_type === 'pharmacy'" class="text-xs text-sky-300">{{ t("stepPublish.pharmacyParapharmacieHint") }}</p>
          <p v-if="errors.business_type" id="signup-business-type-error" class="text-xs text-red-300" role="alert">{{ errors.business_type }}</p>
        </label>

        <fieldset class="grid gap-3 sm:grid-cols-3">
          <legend class="mb-2 text-sm text-slate-200">{{ t("common.plan") }}</legend>
          <button type="button" class="ui-selection-card p-4 text-start disabled:cursor-not-allowed disabled:opacity-50" :data-active="form.plan_code === 'basic'" :aria-pressed="form.plan_code === 'basic'" :disabled="submitting || !planSellable('basic')" :aria-disabled="submitting || !planSellable('basic')" @click="form.plan_code = 'basic'">
            <p class="text-sm font-semibold text-white">{{ planOptionLabel("basic", t("leadCapture.planNameBasic")) }}</p>
            <p class="mt-1 text-xs text-slate-400">{{ t("leadCapture.planBasic") }}</p>
            <span v-if="planBadge('basic')" class="mt-2 inline-block rounded-full bg-slate-700 px-2.5 py-0.5 text-[11px] font-semibold text-slate-200">{{ planBadge('basic') }}</span>
          </button>
          <button type="button" class="ui-selection-card p-4 text-start disabled:cursor-not-allowed disabled:opacity-50" :data-active="form.plan_code === 'growth'" :aria-pressed="form.plan_code === 'growth'" :disabled="submitting || !planSellable('growth')" :aria-disabled="submitting || !planSellable('growth')" @click="form.plan_code = 'growth'">
            <p class="text-sm font-semibold text-white">{{ planOptionLabel("growth", t("leadCapture.planNameGrowth")) }}</p>
            <p class="mt-1 text-xs text-slate-400">{{ t("leadCapture.planGrowth") }}</p>
            <span v-if="planBadge('growth')" class="mt-2 inline-block rounded-full bg-slate-700 px-2.5 py-0.5 text-[11px] font-semibold text-slate-200">{{ planBadge('growth') }}</span>
          </button>
          <button type="button" class="ui-selection-card p-4 text-start disabled:cursor-not-allowed disabled:opacity-50" :data-active="form.plan_code === 'pro'" :aria-pressed="form.plan_code === 'pro'" :disabled="submitting || !planSellable('pro')" :aria-disabled="submitting || !planSellable('pro')" @click="form.plan_code = 'pro'">
            <p class="text-sm font-semibold text-white">{{ planOptionLabel("pro", t("leadCapture.planNamePro")) }}</p>
            <p class="mt-1 text-xs text-slate-400">{{ t("leadCapture.planPro") }}</p>
            <span v-if="planBadge('pro')" class="mt-2 inline-block rounded-full bg-slate-700 px-2.5 py-0.5 text-[11px] font-semibold text-slate-200">{{ planBadge('pro') }}</span>
          </button>
        </fieldset>
        <p v-if="errors.plan_code" id="signup-plan-error" class="text-xs text-red-300" role="alert">{{ errors.plan_code }}</p>

        <input v-model="form.hp" type="text" class="hidden" autocomplete="off" tabindex="-1" aria-hidden="true" />
        <div v-if="captchaSiteKey" class="space-y-1">
          <div ref="captchaEl"></div>
          <p v-if="errors.captcha" class="text-xs text-red-300" role="alert">{{ errors.captcha }}</p>
        </div>
        <div v-if="pricingLoaded && !anySellable" role="alert" class="flex flex-wrap items-center gap-3 rounded-xl border border-amber-500/30 bg-amber-500/8 px-3 py-2.5">
          <p class="flex-1 text-sm text-amber-200">{{ t("signup.pricingUnavailable") }}</p>
          <button type="button" data-testid="pricing-retry" class="ui-btn-outline px-3 py-1.5 text-xs" :disabled="submitting" @click="loadPricing()">{{ t("common.retry") }}</button>
        </div>
        <p v-if="submitError" role="alert" class="text-sm text-red-300">{{ submitError }}</p>
        <button type="submit" :disabled="submitting || !planSellable(form.plan_code)" :aria-busy="submitting" class="ui-btn-primary ui-touch-target inline-flex items-center gap-2 disabled:opacity-60">
          {{ submitting ? t("signup.creating") : t("signup.submit") }}
        </button>
      </form>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute } from "vue-router";
import api from "../lib/api";
import { useI18n } from "../composables/useI18n";
import { fetchPlanPricing, formatPlanPrice, graceDaysFromPricing, resolvePlanPricing, trialDaysFromPricing } from "../lib/pricing";
import { renderTurnstile, resetTurnstile, turnstileSiteKey } from "../lib/turnstile";
import { BUSINESS_TYPES } from "../lib/verticals";

const route = useRoute();
const { t } = useI18n();

const form = reactive({
  restaurant_name: "",
  owner_name: "",
  email: "",
  phone: "",
  password: "",
  slug: "",
  business_type: "restaurant",
  plan_code: "basic",
  hp: "",
});
const errors = reactive({ restaurant_name: "", owner_name: "", email: "", phone: "", password: "", slug: "", business_type: "", plan_code: "", captcha: "" });

// Backend signup refusal codes (sales/billing_views.py) -> localised
// copy (heavy24 D x F union): field-owned codes land on their field,
// the rest on the submit error; raw BE detail is English-only and is
// never shown. F's signup.error* catalog keys remain as duplicates
// for the native-copy cleanup; D's keys are the rendered ones.
const SIGNUP_ERROR_KEYS = {
  email_exists: { field: "email", key: "signup.emailExists" },
  phone_exists: { field: "phone", key: "signup.phoneExists" },
  slug_taken: { field: "slug", key: "signup.slugTaken" },
  captcha_failed: { field: "captcha", key: "signup.captchaFailed" },
  plan_unavailable: { key: "signup.planUnavailable" },
  tenant_canceled: { key: "signup.tenantCanceled" },
  provisioning_failed: { key: "signup.provisioningFailed" },
  rate_limited: { key: "signup.rateLimited" },
};
const captchaSiteKey = turnstileSiteKey();
const captchaEl = ref(null);
const captchaToken = ref("");
let captchaWidgetId = null;
const submitting = ref(false);
const submitError = ref("");
const created = ref(null);
const livePricing = ref({});

// Sellability (P0-3): only a live active + priced tier can be picked.
// Inactive/unpriced/unavailable cards are disabled and badged; there
// is no founding-price fallback for a cleared price.
const pricingLoaded = ref(false);
const planSellable = (code) => resolvePlanPricing(livePricing.value, code).isSellable;
const planBadge = (code) => {
  if (!pricingLoaded.value) return "";
  const resolved = resolvePlanPricing(livePricing.value, code);
  if (resolved.isSellable) return "";
  return resolved.notSellableReason === "plan_unpriced"
    ? t("pricing.priceTodo")
    : t("common.soon");
};
// Newwork23 B: trial/grace are server truth (public plans payload),
// never hardcoded copy -- TRIAL_DAYS is env-configurable. Heavy24 D:
// after signup the response's own trial_days wins over the pricing
// row (pricing may have failed while signup still succeeded).
const trialDays = computed(() =>
  Number(created.value?.trial_days) > 0
    ? Number(created.value.trial_days)
    : trialDaysFromPricing(livePricing.value));
const graceDays = computed(() => graceDaysFromPricing(livePricing.value));
const anySellable = computed(() =>
  ["basic", "growth", "pro"].some((code) => planSellable(code)));
const successTrialEnd = computed(() =>
  created.value?.billing?.trial_ends_at?.slice(0, 10) || "");
const successAmount = computed(() =>
  created.value?.billing?.current_invoice?.amount
  || created.value?.billing?.amount_due || "");
const successCurrency = computed(() =>
  created.value?.billing?.current_invoice?.currency
  || created.value?.billing?.currency || "MAD");
// Heavy57-A: sequence-guarded pricing load — a slow first load
// (mount) resolving after a retry overwrote the newer sellability,
// and a load landing mid-signup reselected the plan under the
// submitted payload. Only the latest load applies, and reselection
// is skipped while submitting unless the caller forces it (the
// plan_unavailable refresh after a refused signup).
let _pricingSeq = 0;
const loadPricing = async (forceReselect = false) => {
  const seq = ++_pricingSeq;
  const pricing = await fetchPlanPricing();
  if (seq !== _pricingSeq) return;
  livePricing.value = pricing;
  pricingLoaded.value = true;
  if (!submitting.value || forceReselect) ensureSellableSelection();
};
const ensureSellableSelection = () => {
  if (!pricingLoaded.value || planSellable(form.plan_code)) return;
  const firstSellable = ["basic", "growth", "pro"].find((code) => planSellable(code));
  if (firstSellable) form.plan_code = firstSellable;
};
const planOptionLabel = (code, label) => {
  const resolved = resolvePlanPricing(livePricing.value, code);
  const price = formatPlanPrice(resolved.price);
  if (!price) return label;
  const base = `${label} - ${price} ${resolved.currency}/${t("pricing.period." + resolved.period)}`;
  return resolved.priceStatus === "tbd_placeholder" ? `${base} (${t("pricing.priceTodo")})` : base;
};
const selectedPlanLabel = computed(() =>
  form.plan_code === "pro" ? t("leadCapture.planNamePro")
    : form.plan_code === "growth" ? t("leadCapture.planNameGrowth")
    : t("leadCapture.planNameBasic"),
);
const selectedPlanDescription = computed(() =>
  form.plan_code === "pro" ? t("leadCapture.planPro")
    : form.plan_code === "growth" ? t("leadCapture.planGrowth")
    : t("leadCapture.planBasic"),
);
const signinUrl = computed(() => {
  if (!created.value) return "/signin";
  const domain = created.value.tenant.domain || `${created.value.tenant.slug}.localhost`;
  if (typeof window === "undefined") return `https://${domain}/signin?next=/owner/onboarding`;
  const { protocol, port, hostname } = window.location;
  const local = hostname === "localhost" || hostname.endsWith(".localhost");
  const portPart = local && port ? `:${port}` : "";
  return `${protocol}//${domain}${portPart}/signin?next=/owner/onboarding`;
});

const clearError = (field) => {
  if (errors[field]) errors[field] = "";
};
const applyPlanFromQuery = () => {
  // Heavy57-A: a route-query change during signup must not flip the
  // plan/business type under the submitted payload.
  if (submitting.value) return;
  const requested = String(route.query.plan || "").toLowerCase();
  if (requested === "starter" || requested === "basic") form.plan_code = "basic";
  if (requested === "growth" || requested === "online_ordering") form.plan_code = "growth";
  if (requested === "pro" || requested === "full_pos") form.plan_code = "pro";
  // Deep link from a shop landing (?type=retail / ?business_type=other)
  // preselects the picker; unknown values never coerce to a type.
  const requestedType = String(route.query.business_type || route.query.type || "").toLowerCase();
  if (BUSINESS_TYPES.includes(requestedType)) form.business_type = requestedType;
  // A deep link to a paused/unpriced tier lands on the first sellable
  // tier instead of a disabled selection (once pricing is known).
  ensureSellableSelection();
};
const validate = () => {
  Object.keys(errors).forEach((k) => { errors[k] = ""; });
  submitError.value = "";
  let valid = true;
  if (!planSellable(form.plan_code)) {
    submitError.value = t("common.soon");
    valid = false;
  }
  if (form.restaurant_name.length < 2) { errors.restaurant_name = t("signup.nameError"); valid = false; }
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email)) { errors.email = t("signup.emailError"); valid = false; }
  if (form.phone.replace(/\D/g, "").length < 9) { errors.phone = t("signup.phoneError"); valid = false; }
  if (form.password.length < 8) { errors.password = t("signup.passwordError"); valid = false; }
  if (captchaSiteKey && !captchaToken.value) { errors.captcha = t("signup.captchaRequired"); valid = false; }
  return valid;
};
const submit = async () => {
  // Heavy57-A: refuse re-entry before validate() — Enter-repeat
  // during the POST re-validated the (possibly autofill-cleared)
  // form and painted fresh field errors over the in-flight signup.
  if (submitting.value || created.value) return;
  if (!validate()) return;
  submitting.value = true;
  submitError.value = "";
  try {
    const domainSuffix =
      typeof window !== "undefined" &&
      (window.location.hostname === "localhost" || window.location.hostname.endsWith(".localhost"))
        ? "localhost"
        : undefined;
    const { data } = await api.post("/public/signup/", {
      ...form,
      domain_suffix: domainSuffix,
      ...(captchaSiteKey ? { captcha_token: captchaToken.value } : {}),
    });
    created.value = data;
  } catch (err) {
    const data = err?.response?.data || {};
    if (data.errors) {
      for (const [field, message] of Object.entries(data.errors)) {
        if (field in errors) {
          errors[field] = Array.isArray(message) ? message.join(" ") : String(message);
        }
      }
    }
    // Heavy24 D x F: coded refusals map to localized copy on the
    // field that owns them; a stale-cache plan_unavailable must
    // refresh pricing/selection instead of inviting a retry on the
    // same dead tier; unknown codes never show raw English detail.
    const mapped = SIGNUP_ERROR_KEYS[data.code];
    if (mapped?.field) {
      errors[mapped.field] = t(mapped.key);
    } else if (mapped) {
      submitError.value = t(mapped.key);
      if (data.code === "plan_unavailable") await loadPricing(true);
    } else if (!data.errors) {
      submitError.value = t("signup.failed");
    }
    captchaToken.value = "";
    resetTurnstile(captchaWidgetId);
  } finally {
    submitting.value = false;
  }
};

onMounted(async () => {
  applyPlanFromQuery();
  if (captchaSiteKey && captchaEl.value) {
    try {
      captchaWidgetId = await renderTurnstile(captchaEl.value, {
        siteKey: captchaSiteKey,
        onToken: (token) => { captchaToken.value = token; errors.captcha = ""; },
        onExpire: () => { captchaToken.value = ""; },
      });
    } catch {
      errors.captcha = t("signup.captchaRequired");
    }
  }
  await loadPricing();
});
watch(() => [route.query.plan, route.query.type, route.query.business_type], applyPlanFromQuery);
</script>
