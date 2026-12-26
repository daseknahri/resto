<template>
  <Teleport to="body">
    <div
      class="fixed inset-0 z-50 flex items-end justify-center bg-slate-950/85 p-3 backdrop-blur-sm sm:items-center sm:p-5"
      @click.self="closeModal"
    >
      <div
        ref="dialogRef"
        role="dialog"
        aria-modal="true"
        aria-labelledby="customer-auth-dialog-title"
        :aria-busy="authBusy"
        class="ui-auth-card ui-reveal max-h-[92dvh] w-full overflow-y-auto"
      >
        <!-- Header — negative margins bleed to card edge since ui-auth-card provides p-6 -->
        <div class="-mx-6 -mt-6 mb-2 flex items-center justify-between gap-3 border-b border-slate-800 px-6 py-3">
          <div>
            <p class="ui-kicker">{{ t("customerAuth.kicker") }}</p>
            <h2 id="customer-auth-dialog-title" class="ui-display text-base font-semibold text-white leading-tight">
              {{ t("customerAuth.title") }}
            </h2>
          </div>
          <button
            class="ui-btn-outline ui-press ui-touch-target gap-1.5 px-3 text-xs"
            :disabled="authBusy"
            @click="closeModal"
          >
            <AppIcon name="close" class="h-3.5 w-3.5" aria-hidden="true" />
            {{ t("common.close") }}
          </button>
        </div>

        <div v-if="!showWelcome" class="space-y-4">
          <p class="ui-subtle">{{ t("customerAuth.description") }}</p>

          <!-- Google One-Tap (env-gated) -->
          <div v-if="googleClientId" id="customer-google-signin" class="flex justify-center"></div>
          <div v-if="googleClientId" class="flex items-center gap-3">
            <div class="ui-divider flex-1" />
            <span class="text-xs text-slate-500">{{ t("customerAuth.or") }}</span>
            <div class="ui-divider flex-1" />
          </div>

          <!-- ── Phone entry step ── -->
          <div v-if="step === 'phone'" class="space-y-3">
            <label class="block space-y-1.5">
              <span class="text-xs text-slate-400">{{ t("customerAuth.phoneLabel") }}</span>
              <input
                v-model.trim="phone"
                type="tel"
                inputmode="tel"
                autocomplete="tel"
                maxlength="30"
                class="ui-input ui-touch-target"
                :placeholder="t('customerAuth.phonePlaceholder')"
                :disabled="requesting || googleBusy"
                :aria-invalid="phoneError ? 'true' : undefined"
                :aria-describedby="phoneError ? 'auth-phone-error' : undefined"
                aria-required="true"
                @keydown.enter.prevent="requestOtp"
              />
            </label>
            <p
              v-if="phoneError"
              id="auth-phone-error"
              class="text-xs text-red-300"
              role="alert"
            >
              {{ phoneError }}
            </p>
            <button
              class="ui-btn-primary ui-touch-target w-full gap-1.5"
              :disabled="requesting || googleBusy || !phone"
              @click="requestOtp"
            >
              <AppIcon v-if="!requesting" name="chat" class="h-3.5 w-3.5" aria-hidden="true" />
              {{ requesting ? t("customerAuth.sending") : t("customerAuth.sendCode") }}
            </button>
          </div>

          <!-- ── OTP verify step ── -->
          <div v-else-if="step === 'verify'" class="space-y-3">
            <p class="ui-subtle">{{ t("customerAuth.codeSentTo", { phone }) }}</p>
            <label class="block space-y-1.5">
              <span class="text-xs text-slate-400">{{ t("customerAuth.otpLabel") }}</span>
              <input
                ref="otpInputRef"
                v-model.trim="otpCode"
                type="text"
                inputmode="numeric"
                autocomplete="one-time-code"
                maxlength="6"
                class="ui-input ui-touch-target text-center text-xl font-mono tracking-widest"
                :placeholder="t('customerAuth.otpPlaceholder')"
                :disabled="verifying || googleBusy"
                :aria-invalid="otpError ? 'true' : undefined"
                :aria-describedby="otpError ? 'auth-otp-error' : undefined"
                aria-required="true"
                @keydown.enter.prevent="verifyOtp"
              />
            </label>
            <p
              v-if="otpError"
              id="auth-otp-error"
              class="text-xs text-red-300"
              role="alert"
            >
              {{ otpError }}
            </p>
            <button
              class="ui-btn-primary ui-touch-target w-full"
              :disabled="verifying || otpCode.length !== 6"
              @click="verifyOtp"
            >
              {{ verifying ? t("customerAuth.verifying") : t("customerAuth.verify") }}
            </button>
            <button
              class="ui-btn-outline ui-touch-target w-full text-xs"
              :disabled="requesting || verifying"
              @click="backToPhone"
            >
              {{ t("customerAuth.changePhone") }}
            </button>
            <button
              class="ui-press ui-touch-target w-full text-center text-xs text-slate-400 transition hover:text-slate-200 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="requesting || verifying || resendSeconds > 0"
              @click="requestOtp"
            >
              {{ resendSeconds > 0 ? t("customerAuth.resendIn", { seconds: resendSeconds }) : t("customerAuth.resendCode") }}
            </button>
            <span class="sr-only" aria-live="polite" aria-atomic="true">
              {{ resendSeconds > 0 ? t("customerAuth.resendIn", { seconds: resendSeconds }) : "" }}
            </span>
          </div>

          <!-- ── Name setup step (first sign-up only) ── -->
          <div v-else-if="step === 'setup'" class="space-y-3">
            <label class="block space-y-1.5">
              <div class="space-y-0.5">
                <span class="text-sm font-semibold text-slate-100">{{ t("customerAuth.nameSetupTitle") }}</span>
                <p id="auth-name-hint" class="ui-subtle text-xs">{{ t("customerAuth.nameSetupHint") }}</p>
              </div>
              <input
                ref="nameInputRef"
                v-model.trim="setupName"
                type="text"
                autocomplete="name"
                maxlength="80"
                class="ui-input ui-touch-target"
                aria-describedby="auth-name-hint"
                aria-required="true"
                :placeholder="t('customerAuth.namePlaceholder')"
                :disabled="savingName"
                @keydown.enter.prevent="saveName"
              />
            </label>
            <button
              class="ui-btn-primary ui-touch-target w-full"
              :disabled="savingName || !setupName"
              @click="saveName"
            >
              {{ savingName ? t("customerAuth.saving") : t("customerAuth.nameSetupSave") }}
            </button>
            <button
              class="ui-press ui-touch-target w-full text-center text-xs text-slate-400 transition hover:text-slate-200 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="savingName"
              @click="skipName"
            >
              {{ t("customerAuth.nameSetupSkip") }}
            </button>
          </div>

          <div
            v-if="generalError"
            class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5"
            role="alert"
          >
            <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
            <p class="flex-1 text-sm text-red-300">{{ generalError }}</p>
          </div>
        </div>
        <div v-else class="space-y-4 py-4 text-center">
          <h3 class="ui-display text-lg font-semibold text-white">{{ t("customerAuth.welcomeTitle", { platform: PLATFORM_NAME }) }}</h3>
          <p class="ui-subtle">{{ t("customerAuth.welcomeBody") }}</p>
          <button class="ui-btn-primary ui-press w-full px-4 py-2.5 text-sm" @click="dismissWelcome">
            {{ t("customerAuth.welcomeExplore") }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import AppIcon from "./AppIcon.vue";
import { useI18n } from "../composables/useI18n";
import { useFocusTrap } from "../composables/useFocusTrap";
import { useCustomerStore } from "../stores/customer";
import api, { extractApiErrorMessage } from "../lib/api";
import { PLATFORM_NAME } from "../lib/brand";

const props = defineProps({
  initialTab: { type: String, default: "phone" }, // kept for backward compat, ignored
  // Prefill from the guest checkout phone (QR join flow): the client already
  // typed it for the WhatsApp order, never make them type it twice.
  initialPhone: { type: String, default: "" },
});

const emit = defineEmits(["close", "authenticated"]);

const { t } = useI18n();
const customerStore = useCustomerStore();

const googleClientId = import.meta.env.VITE_GOOGLE_CLIENT_ID || "";

const step        = ref("phone"); // 'phone' | 'verify' | 'setup'
const phone       = ref(props.initialPhone || "");
const otpCode     = ref("");
const setupName   = ref("");
const requesting  = ref(false);
const verifying   = ref(false);
const savingName  = ref(false);
// Heavy56-A: the Google credential callback checked authBusy but
// never set a busy flag of its own — a double callback double-posted
// /customer/auth/google/, close during the POST emitted
// authenticated after cancel, and an OTP request could race it.
const googleBusy  = ref(false);
const phoneError  = ref("");
const otpError    = ref("");
const generalError = ref("");
const resendSeconds = ref(0);
const otpInputRef  = ref(null);
const nameInputRef = ref(null);
const dialogRef    = ref(null);

// First sign-in welcome (one-time). After the FIRST successful auth we show a
// brief super-app welcome instead of closing immediately; a localStorage flag
// makes it appear only once. Auth always completes first (we emit
// "authenticated" before deciding), so the welcome never blocks sign-in. If a
// parent closes the modal on "authenticated", the welcome simply doesn't show.
const WELCOME_KEY = "kepoli.customer.welcomed";
const showWelcome = ref(false);
const _alreadyWelcomed = () => {
  try { return localStorage.getItem(WELCOME_KEY) === "1"; } catch (e) { void e; return true; }
};
// Heavy43-A: no close while an auth request is in flight (backdrop/X/
  // Escape unmounted the modal, then finishAuth emitted authenticated
  // after the user cancelled), and finishAuth fires exactly once (skip
  // during name-save + the save resolving double-emitted it).
const authBusy = computed(() => requesting.value || verifying.value || savingName.value || googleBusy.value);
const closeModal = () => { if (!authBusy.value) emit("close"); };
let _authFinished = false;
const finishAuth = (customer) => {
  if (_authFinished) return;
  _authFinished = true;
  emit("authenticated", customer);
  if (_alreadyWelcomed()) emit("close");
  else showWelcome.value = true;
};
const dismissWelcome = () => {
  try { localStorage.setItem(WELCOME_KEY, "1"); } catch (e) { void e; }
  showWelcome.value = false;
  emit("close");
};

// Heavy29-A: shared stack-aware trap (mounted-open modal). Escape
// closes only this layer; a dialog underneath (Cart map/checkout)
// no longer closes in the same press.
useFocusTrap(dialogRef, () => true, { onEscape: () => closeModal() });

// Holds the verified customer while waiting for name setup
let _pendingCustomer = null;

let resendTimer = null;

const startResendCountdown = () => {
  resendSeconds.value = 60;
  clearInterval(resendTimer);
  resendTimer = setInterval(() => {
    if (--resendSeconds.value <= 0) {
      clearInterval(resendTimer);
      resendTimer = null;
    }
  }, 1000);
};

const requestOtp = async () => {
  // Heavy43-A: Enter re-entered while in flight (button was disabled).
  if (requesting.value || verifying.value || googleBusy.value) return;
  phoneError.value = "";
  otpError.value = "";
  generalError.value = "";
  if (!phone.value) {
    phoneError.value = t("customerAuth.phoneRequired");
    return;
  }
  if (step.value === "verify") otpCode.value = "";
  requesting.value = true;
  try {
    await api.post("/customer/auth/phone/request/", { phone: phone.value });
    step.value = "verify";
    startResendCountdown();
    await nextTick();
    otpInputRef.value?.focus();
  } catch (err) {
    phoneError.value = extractApiErrorMessage(err, t("customerAuth.sendError"));
  } finally {
    requesting.value = false;
  }
};

const verifyOtp = async () => {
  if (verifying.value || googleBusy.value) return;
  otpError.value = "";
  generalError.value = "";
  if (!otpCode.value) {
    otpError.value = t("customerAuth.otpRequired");
    return;
  }
  verifying.value = true;
  try {
    const res = await api.post("/customer/auth/phone/verify/", {
      phone: phone.value,
      code: otpCode.value,
    });
    if (_authFinished) return;
    const customer = res.data.customer;
    customerStore.setCustomer(customer);
    _linkPendingReferral();
    // First-time sign-up: no name yet → go to name setup step
    if (!customer.name) {
      _pendingCustomer = customer;
      step.value = "setup";
      await nextTick();
      nameInputRef.value?.focus();
    } else {
      finishAuth(customer);
    }
  } catch (err) {
    const code = err?.response?.data?.code;
    if (code === "otp_expired" || code === "too_many_attempts") {
      otpError.value = code === "otp_expired" ? t("customerAuth.otpExpired") : t("customerAuth.tooManyAttempts");
      step.value = "phone";
    } else if (code === "invalid_code") {
      otpError.value = t("customerAuth.otpInvalid");
    } else {
      // C-06: never surface the raw backend `detail`; the shared extractor maps
      // a known code (otp_expired / too_many_attempts / invalid_code are handled
      // above with their specific keys) and otherwise shows the localized fallback.
      otpError.value = extractApiErrorMessage(err, t("customerAuth.verifyError"));
    }
  } finally {
    verifying.value = false;
  }
};

// Auto-submit OTP once the customer has typed all 6 digits — no extra tap needed.
// The Verify button stays visible for paste / retry flows.
watch(otpCode, (val) => {
  if (step.value === 'verify' && val.length === 6 && !verifying.value) {
    verifyOtp();
  }
});

const saveName = async () => {
  if (!setupName.value || savingName.value) return;
  savingName.value = true;
  try {
    const res = await api.patch("/customer/profile/", { name: setupName.value });
    if (_authFinished) return;
    customerStore.setCustomer(res.data.customer);
    finishAuth(res.data.customer);
  } catch {
    // Save failed — still close with the original customer
    finishAuth(_pendingCustomer);
  } finally {
    savingName.value = false;
  }
};

const skipName = () => {
  if (savingName.value) return;
  finishAuth(_pendingCustomer);
};

const backToPhone = () => {
  if (requesting.value || verifying.value || googleBusy.value) return;
  step.value    = "phone";
  otpCode.value = "";
  otpError.value = "";
};

// After any successful auth, silently link a pending referral code if one was
// stored by App.vue when the user landed on the site via a referral link.
const _linkPendingReferral = async () => {
  let code;
  try { code = localStorage.getItem("pending_referral_code"); } catch (e) { void e; }
  if (!code) return;
  try {
    await api.post("/customer/link-referral/", { code });
  } catch (e) {
    void e; // Non-fatal — already linked or invalid code; swallow silently.
  } finally {
    try { localStorage.removeItem("pending_referral_code"); } catch (e) { void e; }
  }
};

// ── Google One-Tap ─────────────────────────────────────────────────────────────
let googleScriptEl = null;

const handleGoogleCredential = async (response) => {
  if (authBusy.value || _authFinished) return;
  googleBusy.value = true;
  generalError.value = "";
  try {
    const res = await api.post("/customer/auth/google/", { credential: response.credential });
    if (_authFinished) return;
    customerStore.setCustomer(res.data.customer);
    _linkPendingReferral();
    finishAuth(res.data.customer);
  } catch (err) {
    generalError.value = extractApiErrorMessage(err, t("customerAuth.googleError"));
  } finally {
    googleBusy.value = false;
  }
};

const initGoogleOneTap = () => {
  if (!googleClientId || typeof window === "undefined") return;
  if (!window.google?.accounts?.id) return;
  window.google.accounts.id.initialize({
    client_id: googleClientId,
    callback: handleGoogleCredential,
    context: "signin",
  });
  const container = document.getElementById("customer-google-signin");
  if (container) {
    window.google.accounts.id.renderButton(container, {
      theme: "filled_black",
      size: "large",
      width: container.offsetWidth || 300,
      text: "signin_with",
      shape: "pill",
    });
  }
};

onMounted(async () => {

  if (!googleClientId) return;
  if (!window.google?.accounts?.id) {
    await new Promise((resolve) => {
      googleScriptEl = document.createElement("script");
      googleScriptEl.src = "https://accounts.google.com/gsi/client";
      googleScriptEl.async = true;
      googleScriptEl.defer = true;
      googleScriptEl.onload = resolve;
      googleScriptEl.onerror = resolve;
      document.head.appendChild(googleScriptEl);
    });
  }
  await nextTick();
  initGoogleOneTap();
});

onUnmounted(() => {
  clearInterval(resendTimer);
  try { window.google?.accounts?.id?.cancel(); } catch { /* best-effort: ignore failures */ }
});
</script>
