<template>
  <div class="space-y-3">
    <!-- Call + WhatsApp always visible (Wave D-B): restaurant + customer,
         never behind the collapsed detail panel. Taps log a contact attempt. -->
    <div v-if="contactTargets.length" class="grid grid-cols-2 gap-2">
      <template v-for="target in contactTargets" :key="target.key">
        <a
          v-if="target.tel"
          :href="target.tel"
          class="flex min-h-[48px] items-center justify-center gap-1.5 rounded-xl border border-sky-700/50 bg-sky-900/20 px-2 py-2 text-xs font-semibold text-sky-200"
          :aria-label="target.callLabel"
          @click="emit('contact', { channel: 'call', target: target.key })"
        >
          <AppIcon name="phone" class="h-4 w-4 shrink-0" aria-hidden="true" />{{ target.callLabel }}
        </a>
        <a
          v-if="target.whatsapp"
          :href="target.whatsapp"
          target="_blank"
          rel="noopener"
          class="flex min-h-[48px] items-center justify-center gap-1.5 rounded-xl border border-emerald-700/50 bg-emerald-900/20 px-2 py-2 text-xs font-semibold text-emerald-200"
          :aria-label="target.whatsappLabel"
          @click="emit('contact', { channel: 'whatsapp', target: target.key })"
        >
          <AppIcon name="chat" class="h-4 w-4 shrink-0" aria-hidden="true" />{{ target.whatsappLabel }}
        </a>
      </template>
    </div>

    <!-- Minimum-payout floor applied by dispatch (zero-payout guard). -->
    <p v-if="topup > 0" class="rounded-lg border border-emerald-600/30 bg-emerald-900/15 px-2.5 py-1.5 text-xs font-semibold text-emerald-300">
      {{ t('driver.minPayoutApplied', { amount: fmtMoney(job.driver_payout_effective || job.driver_payout) }) }}
    </p>

    <!-- Handover code at pickup (only when the payload asks for it, or the
         parent re-opens it after a handover_* refusal). -->
    <div v-if="showHandover" class="space-y-2 rounded-xl border border-amber-500/40 bg-amber-900/10 p-3">
      <label class="text-xs font-semibold text-amber-200" for="handover-code-input">{{ t('driver.handoverCodeLabel') }}</label>
      <input
        id="handover-code-input"
        v-model="handoverCode"
        type="text"
        inputmode="numeric"
        pattern="[0-9]*"
        maxlength="6"
        autocomplete="one-time-code"
        class="ui-input text-center text-lg font-bold tracking-[0.3em]"
        :placeholder="t('driver.handoverCodePlaceholder')"
        :aria-label="t('driver.handoverCodeLabel')"
        @keydown.enter="submitHandover"
      />
      <input
        v-if="handoverNeedsOverride"
        v-model="handoverOverride"
        maxlength="500"
        class="ui-input"
        :placeholder="t('driver.handoverOverridePlaceholder')"
        :aria-label="t('driver.handoverOverridePlaceholder')"
      />
      <p v-if="handoverError" class="text-xs text-red-300" role="alert">{{ handoverError }}</p>
      <button
        class="ui-btn-primary ui-touch-target w-full text-sm font-bold disabled:opacity-50"
        style="min-height: 48px"
        :disabled="busy || ![4, 6].includes(handoverCode.trim().length)"
        @click="submitHandover"
      >{{ t('driver.handoverCodeCta') }}</button>
    </div>

    <!-- Arrived at customer + wait timer + no-show evidence (post-pickup). -->
    <template v-if="postPickup && !returning">
      <button
        v-if="!evidence.arrived"
        class="ui-touch-target w-full rounded-xl border border-sky-500/50 bg-sky-900/20 px-4 py-3 text-sm font-bold text-sky-200 disabled:opacity-50"
        style="min-height: 52px"
        :disabled="busy"
        @click="emit('arrived')"
      >{{ t('driver.arrivedCta') }}</button>
      <div v-else class="space-y-2 rounded-xl border border-sky-700/40 bg-sky-900/10 p-3">
        <p class="text-sm font-bold text-sky-200">
          {{ t('driver.waitingAtCustomer', { time: fmtClock(evidence.waitedSeconds) }) }}
        </p>
        <ul class="space-y-1 text-xs">
          <li :class="evidence.waitElapsed ? 'text-emerald-300' : 'text-slate-400'">
            {{ evidence.waitElapsed ? '✓' : '•' }}
            {{ evidence.waitElapsed
              ? t('driver.noShowWaitDone', { minutes: Math.round(evidence.waitSeconds / 60) })
              : t('driver.noShowWaitRemaining', { time: fmtClock(evidence.remainingSeconds) }) }}
          </li>
          <li :class="evidence.attemptsMet ? 'text-emerald-300' : 'text-slate-400'">
            {{ evidence.attemptsMet ? '✓' : '•' }}
            {{ t('driver.noShowAttempts', { count: evidence.contactAttempts, required: evidence.requiredAttempts }) }}
          </li>
        </ul>
        <p v-if="evidence.payout !== null" class="text-xs font-semibold text-amber-200">
          {{ t('driver.noShowPayout', { amount: fmtMoney(evidence.payout) }) }}
        </p>
        <button
          class="ui-touch-target w-full rounded-xl border border-red-500/50 px-4 py-2.5 text-sm font-bold text-red-200 disabled:opacity-40"
          style="min-height: 48px"
          :disabled="busy || !evidence.eligible"
          @click="emit('noShow')"
        >{{ t('driver.noShowDeclare') }}</button>
        <p v-if="!evidence.eligible" class="text-[11px] text-slate-400">{{ t('driver.noShowLockedHint') }}</p>
      </div>
    </template>

    <!-- Release (pre-pickup): instant redispatch, optional reason, confirm step. -->
    <div v-if="prePickup" class="space-y-2">
      <button
        v-if="!releaseOpen"
        class="ui-touch-target w-full rounded-xl border border-slate-600/60 px-4 py-2.5 text-sm font-semibold text-slate-200 disabled:opacity-50"
        style="min-height: 48px"
        :disabled="busy"
        @click="releaseOpen = true"
      >{{ t('driver.releaseCta') }}</button>
      <div v-else class="space-y-2 rounded-xl border border-slate-600/60 bg-slate-900/40 p-3">
        <p class="text-xs font-semibold text-slate-200">{{ t('driver.releaseConfirmTitle') }}</p>
        <input
          v-model="releaseReason"
          maxlength="500"
          class="ui-input"
          :placeholder="t('driver.releaseReasonPlaceholder')"
          :aria-label="t('driver.releaseReasonPlaceholder')"
        />
        <div class="flex gap-2">
          <button
            class="ui-touch-target flex-1 rounded-xl border border-amber-500/50 bg-amber-900/20 px-3 py-2.5 text-sm font-bold text-amber-200 disabled:opacity-50"
            style="min-height: 48px"
            :disabled="busy"
            @click="submitRelease"
          >{{ t('driver.releaseConfirmCta') }}</button>
          <button
            class="ui-touch-target rounded-xl border border-slate-700 px-3 py-2.5 text-sm text-slate-300"
            style="min-height: 48px"
            :disabled="busy"
            @click="releaseOpen = false"
          >{{ t('common.cancel') }}</button>
        </div>
      </div>
    </div>

    <!-- Return to restaurant (post-pickup failure path) / confirm returned. -->
    <div v-if="postPickup || returning" class="space-y-2">
      <p v-if="returnPayout !== null" class="text-xs font-semibold text-amber-200">
        {{ t('driver.returnPayout', { amount: fmtMoney(returnPayout) }) }}
      </p>
      <button
        v-if="returning"
        class="ui-btn-primary ui-touch-target w-full text-sm font-bold disabled:opacity-50"
        style="min-height: 52px"
        :disabled="busy"
        @click="emit('returnConfirm')"
      >{{ t('driver.returnedConfirmCta') }}</button>
      <template v-else>
        <button
          v-if="!returnOpen"
          class="ui-touch-target w-full rounded-xl border border-amber-500/40 px-4 py-2.5 text-sm font-semibold text-amber-200 disabled:opacity-50"
          style="min-height: 48px"
          :disabled="busy"
          @click="returnOpen = true"
        >{{ t('driver.returnCta') }}</button>
        <div v-else class="space-y-2 rounded-xl border border-amber-500/40 bg-amber-900/10 p-3">
          <p class="text-xs font-semibold text-amber-200">{{ t('driver.returnConfirmTitle') }}</p>
          <input
            v-model="returnReason"
            maxlength="500"
            class="ui-input"
            :placeholder="t('driver.returnReasonPlaceholder')"
            :aria-label="t('driver.returnReasonPlaceholder')"
          />
          <div class="flex gap-2">
            <button
              class="ui-touch-target flex-1 rounded-xl border border-amber-500/50 bg-amber-900/20 px-3 py-2.5 text-sm font-bold text-amber-200 disabled:opacity-50"
              style="min-height: 48px"
              :disabled="busy || !returnReason.trim()"
              @click="submitReturn"
            >{{ t('driver.returnConfirmCta') }}</button>
            <button
              class="ui-touch-target rounded-xl border border-slate-700 px-3 py-2.5 text-sm text-slate-300"
              style="min-height: 48px"
              :disabled="busy"
              @click="returnOpen = false"
            >{{ t('common.cancel') }}</button>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup>
// Wave D-B active-job actions: always-visible call/WhatsApp, handover code,
// release (pre-pickup), arrived + wait timer + evidence-gated no-show,
// return-to-restaurant. Intent only — DriverPage owns the API/queue writes.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import AppIcon from './AppIcon.vue';
import { useI18n } from '../composables/useI18n';
import {
  handoverRequired,
  isPostPickup,
  isPrePickup,
  isReturning,
  noShowEvidence,
  payoutTopup,
  returnPayout as returnPayoutOf,
  telLink,
  whatsappLink,
} from '../lib/deliveryWaveDb';
import { callLabelKey, whatsappLabelKey } from '../lib/deliveryVocab';

const { t } = useI18n();

const props = defineProps({
  job: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  fmtMoney: { type: Function, required: true },
  /** Optimistic local contact-attempt count for this job (parent-owned). */
  localContactAttempts: { type: Number, default: 0 },
  /** Parent forces the handover entry open after a handover_* refusal. */
  handoverForced: { type: Boolean, default: false },
  handoverNeedsOverride: { type: Boolean, default: false },
  handoverError: { type: String, default: '' },
});

const emit = defineEmits([
  'contact', 'release', 'arrived', 'noShow', 'returnJob', 'returnConfirm', 'handover',
]);

const prePickup = computed(() => isPrePickup(props.job));
const postPickup = computed(() => isPostPickup(props.job));
const returning = computed(() => isReturning(props.job));
const showHandover = computed(
  () => props.job.status === 'at_restaurant' && (handoverRequired(props.job) || props.handoverForced),
);
const returnPayout = computed(() => returnPayoutOf(props.job));
const topup = computed(() => payoutTopup(props.job));

const contactTargets = computed(() =>
  [
    {
      key: 'customer',
      tel: telLink(props.job, 'customer'),
      whatsapp: whatsappLink(props.job, 'customer'),
      callLabel: t('driver.callCustomer'),
      whatsappLabel: t('driver.whatsappCustomer'),
    },
    {
      key: 'restaurant',
      tel: telLink(props.job, 'restaurant'),
      whatsapp: whatsappLink(props.job, 'restaurant'),
      callLabel: t(callLabelKey(props.job.business_type)),
      whatsappLabel: t(whatsappLabelKey(props.job.business_type, 'driver.whatsappRestaurant')),
    },
  ].filter((x) => x.tel || x.whatsapp),
);

// 1s tick only while arrived (wait timer / eligibility flip live).
const now = ref(Date.now());
let timer = null;
onMounted(() => { timer = setInterval(() => { now.value = Date.now(); }, 1000); });
onBeforeUnmount(() => { if (timer) clearInterval(timer); });

const evidence = computed(() =>
  noShowEvidence(props.job, { now: now.value, localAttempts: props.localContactAttempts }),
);
const fmtClock = (secs) => {
  const s = Math.max(0, Math.floor(secs || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
};

const releaseOpen = ref(false);
const releaseReason = ref('');
const submitRelease = () => {
  releaseOpen.value = false;
  emit('release', { reason: releaseReason.value.trim() });
  releaseReason.value = '';
};

const returnOpen = ref(false);
const returnReason = ref('');
const submitReturn = () => {
  if (!returnReason.value.trim()) return;
  returnOpen.value = false;
  emit('returnJob', { reason: returnReason.value.trim() });
  returnReason.value = '';
};

const handoverCode = ref('');
const handoverOverride = ref('');
const submitHandover = () => {
  if (![4, 6].includes(handoverCode.value.trim().length)) return;
  emit('handover', {
    code: handoverCode.value.trim(),
    overrideReason: handoverOverride.value.trim(),
  });
};
</script>
