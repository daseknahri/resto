<template>
  <div
    class="fixed inset-0 z-[3000] flex items-end justify-center bg-black/60 sm:items-center"
    role="dialog"
    aria-modal="true"
    :aria-busy="charging || awaiting || resolving"
    :aria-labelledby="'wallet-charge-title'"
    @click.self="requestClose"
  >
    <div ref="panelEl" class="ui-panel-soft ui-reveal w-full max-w-md space-y-4 rounded-t-3xl p-5 pb-[calc(1.25rem+var(--safe-bottom))] sm:rounded-3xl sm:pb-5">
      <!-- Header -->
      <div class="flex items-center justify-between gap-3">
        <div>
          <p class="ui-kicker">{{ t('walletCharge.kicker') }}</p>
          <h2 id="wallet-charge-title" class="text-base font-semibold text-white">
            {{ t('walletCharge.title') }}
          </h2>
        </div>
        <button
          class="ui-btn-outline ui-press ui-touch-target flex shrink-0 items-center justify-center rounded-full p-0"
          :aria-label="t('common.close')"
          :disabled="charging || awaiting || resolving"
          @click="requestClose"
        >
          <AppIcon name="close" class="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <!-- Step 1: resolve a customer by pay code -->
      <template v-if="!customer">
        <p class="ui-subtle text-xs">{{ t('walletCharge.scanHint') }}</p>

        <!-- Scan / cancel row -->
        <div class="flex items-center gap-2">
          <button
            v-if="!scanning"
            class="ui-btn-outline ui-press ui-touch-target inline-flex items-center gap-1.5 px-4 text-sm font-semibold text-[var(--color-secondary)]"
            @click="beginScan"
          >
            <AppIcon name="qr" class="h-4 w-4" aria-hidden="true" />
            {{ t('walletCharge.scan') }}
          </button>
          <button
            v-else
            class="ui-btn-outline ui-press ui-touch-target px-4 text-sm"
            @click="stop"
          >
            {{ t('common.cancel') }}
          </button>
        </div>

        <!-- Camera viewfinder -->
        <div v-if="scanning" class="ui-reveal overflow-hidden rounded-2xl border border-slate-700/70 bg-black">
          <video ref="videoEl" class="h-56 w-full object-cover" muted playsinline aria-hidden="true" />
        </div>

        <!-- Manual token row -->
        <div class="flex gap-2">
          <label class="flex-1">
            <span class="sr-only">{{ t('walletCharge.manualLabel') }}</span>
            <input
              v-model="manualToken"
              type="text"
              class="ui-input w-full text-sm"
              :placeholder="t('walletCharge.manualPlaceholder')"
              :aria-invalid="errorField === 'manual' ? 'true' : undefined"
              :aria-describedby="errorField === 'manual' ? 'wallet-charge-error' : undefined"
              :disabled="resolving"
              @keyup.enter="resolve(manualToken)"
            />
          </label>
          <button
            class="ui-btn-outline ui-press ui-touch-target shrink-0 px-4 text-sm disabled:opacity-50"
            :disabled="!manualToken.trim() || resolving"
            @click="resolve(manualToken)"
          >
            {{ t('walletCharge.find') }}
          </button>
        </div>

        <!-- Error -->
        <div
          v-if="error"
          id="wallet-charge-error"
          class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5"
          role="alert"
        >
          <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
          <p class="flex-1 text-sm text-red-300">{{ error }}</p>
        </div>
      </template>

      <!-- Steps 2a / 2b: once a customer is resolved, keep a persistent live
           region in the DOM so the "awaiting approval" status is announced by
           screen readers the instant it appears (aria-live must be present
           *before* text changes for the announcement to fire). -->
      <template v-else-if="customer">
        <!-- Persistent status live region (always in DOM when customer is set) -->
        <div
          role="status"
          aria-live="polite"
          aria-atomic="true"
          :class="awaiting ? 'ui-panel space-y-3 p-4 text-center' : 'sr-only'"
        >
          <template v-if="awaiting">
            <!-- Pulse indicator (reduced-motion safe) -->
            <div
              class="mx-auto h-8 w-8 animate-pulse rounded-full bg-slate-600"
              aria-hidden="true"
            />
            <p class="text-sm font-semibold text-slate-100 tabular-nums">
              {{ t('walletCharge.awaitingTitle', { amount: fmtMoney(awaiting.amount) }) }}
            </p>
            <p class="ui-subtle text-xs">
              {{ t('walletCharge.awaitingHint', { name: customer.name || customer.phone }) }}
            </p>
          </template>
        </div>

        <!-- Cancel button only shown while awaiting approval -->
        <button
          v-if="awaiting"
          class="ui-btn-outline ui-press ui-touch-target w-full text-sm"
          :aria-label="t('walletCharge.cancelRequest')"
          @click="cancelAwaiting"
        >
          {{ t('common.cancel') }}
        </button>

        <!-- Step 2b: charge the resolved customer (no pending approval) -->
        <template v-if="!awaiting">
          <!-- Customer info card -->
          <div class="ui-panel flex items-center gap-3 p-3">
            <div class="min-w-0 flex-1">
              <p class="truncate text-sm font-semibold text-slate-100">{{ customer.name || customer.phone }}</p>
              <p class="text-xs text-slate-400">
                {{ t('walletCharge.balance') }}:
                <span class="font-semibold tabular-nums text-emerald-400">{{ fmtMoney(customer.wallet_balance) }}</span>
              </p>
            </div>
          </div>

          <!-- Amount field -->
          <label class="block space-y-1" :for="'wc-amount'">
            <span class="ui-kicker">{{ t('walletCharge.amount') }}</span>
            <input
              id="wc-amount"
              v-model="amount"
              type="number"
              step="0.01"
              min="0.01"
              class="ui-input w-full text-sm tabular-nums"
              :class="locked ? 'opacity-70' : ''"
              :readonly="locked"
              :aria-readonly="locked ? 'true' : undefined"
              :aria-invalid="errorField === 'amount' ? 'true' : undefined"
              :aria-describedby="errorField === 'amount' ? 'wallet-charge-error' : undefined"
              :disabled="charging"
              :placeholder="t('walletCharge.amountPlaceholder')"
            />
            <span v-if="locked" class="ui-subtle block text-[11px]">{{ t('walletCharge.settleLockedHint') }}</span>
          </label>

          <!-- Error -->
          <div
            v-if="error"
            id="wallet-charge-error"
            class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5"
            role="alert"
          >
            <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
            <p class="flex-1 text-sm text-red-300">{{ error }}</p>
          </div>

          <!-- Actions -->
          <div class="flex gap-2">
            <button
              class="ui-btn-outline ui-press ui-touch-target px-4 text-sm disabled:opacity-50"
              :disabled="charging || awaiting"
              @click="reset"
            >
              {{ t('walletCharge.back') }}
            </button>
            <button
              class="ui-btn-primary ui-press ui-touch-target flex-1 text-sm disabled:opacity-50"
              :disabled="charging || !amount"
              @click="charge"
            >
              {{ charging ? t('common.loading') : t('walletCharge.charge') }}
            </button>
          </div>
        </template>
      </template>
    </div>
  </div>
</template>

<script setup>
import { ref, onBeforeUnmount } from 'vue';
import AppIcon from './AppIcon.vue';
import { useI18n } from '../composables/useI18n';
import { useToastStore } from '../stores/toast';
import { usePayCodeScanner } from '../composables/usePayCodeScanner';
import { useFocusTrap } from '../composables/useFocusTrap';
import { boundIdempotencyKey } from '../lib/idempotency';
import api from '../lib/api';
import { formatCurrencyString } from '../lib/intlFormatters';

const props = defineProps({
  prefillAmount: { type: [String, Number], default: '' },
  orderNumber: { type: String, default: '' },
  // When true, the amount is a full-order settle and must be locked to
  // prefillAmount (the order's outstanding balance) — the waiter cannot
  // edit it. Only set this for the settle flow; the general (non-settle)
  // wallet-charge use must keep the amount editable.
  locked: { type: Boolean, default: false },
});
const emit = defineEmits(['close', 'charged']);
const { t, currentLocale } = useI18n();
const toast = useToastStore();
const { scanning, videoEl, start, stop } = usePayCodeScanner();

const manualToken = ref('');
const resolving = ref(false);
const customer = ref(null);
const amount = ref(props.prefillAmount ? String(props.prefillAmount) : '');
const charging = ref(false);
const error = ref('');
const errorField = ref(''); // Heavy33-A: field error names (manual|amount|'')
const awaiting = ref(null); // { request_id, amount } while waiting for customer approval
let chargeKey = null;
let pollTimer = null;
const POLL_MS = 2500;

// Heavy28-A: shared stack-aware trap (mounted-open sheet). Escape now
// closes too — it previously had no Escape path at all, unlike the
// backdrop click. Same close emit, so polling cleanup is unchanged.
const panelEl = ref(null);
// Heavy33-A: close is guarded while charging/awaiting/resolving — closing
// stopped the approval poll and the charged emit never reached the parent.
const requestClose = () => { if (charging.value || awaiting.value || resolving.value) return; emit('close'); };
useFocusTrap(panelEl, () => true, { onEscape: requestClose });

const stopPolling = () => {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
};

onBeforeUnmount(() => {
  stopPolling();
});

const startPolling = (requestId) => {
  stopPolling();
  pollTimer = setInterval(async () => {
    try {
      const { data } = await api.get(`/owner/wallet/charge-request/${requestId}/`);
      if (data.status === 'charged') {
        stopPolling();
        awaiting.value = null;
        toast.show(t('walletCharge.charged', { amount: fmtMoney(data.amount) }), 'success');
        emit('charged', data);
        emit('close');
      } else if (data.status === 'declined') {
        stopPolling();
        awaiting.value = null;
        error.value = t('walletCharge.declined');
        errorField.value = '';
      } else if (data.status === 'expired') {
        stopPolling();
        awaiting.value = null;
        error.value = t('walletCharge.requestExpired');
        errorField.value = '';
      }
      // pending → keep polling
    } catch {
      // transient error — keep polling until charged/declined/expired or cancelled
    }
  }, POLL_MS);
};

const cancelAwaiting = () => {
  stopPolling();
  awaiting.value = null; // back to the amount step; the request expires on its own TTL
};

const fmtMoney = (v) =>
  formatCurrencyString(currentLocale.value, v, 'MAD', { maximumFractionDigits: 2 });

const beginScan = async () => {
  if (scanning.value || resolving.value) return;
  error.value = '';
  errorField.value = '';
  const code = await start((token) => resolve(token));
  if (code === 'unsupported') error.value = t('walletCharge.scanUnsupported');
  else if (code === 'camera_failed') error.value = t('walletCharge.cameraFailed');
};

const resolve = async (token) => {
  const value = String(token || '').trim();
  if (!value || resolving.value) return;
  error.value = '';
  errorField.value = '';
  resolving.value = true;
  try {
    const { data } = await api.post('/owner/wallet/resolve-token/', { token: value });
    customer.value = data;
    customer.value.token = value; // reuse the same token for the charge
    manualToken.value = '';
    chargeKey = null;
  } catch (err) {
    error.value = err?.response?.data?.detail || t('walletCharge.resolveFailed');
    errorField.value = 'manual';
  } finally {
    resolving.value = false;
  }
};

const reset = () => {
  if (charging.value || awaiting.value) return;
  stopPolling();
  awaiting.value = null;
  customer.value = null;
  amount.value = props.prefillAmount ? String(props.prefillAmount) : '';
  error.value = '';
  errorField.value = '';
};

const charge = async () => {
  if (charging.value) return; // double-tap guard
  error.value = '';
  errorField.value = '';
  const value = parseFloat(amount.value);
  if (!Number.isFinite(value) || value <= 0) { error.value = t('walletCharge.invalidAmount'); errorField.value = 'amount'; return; }
  charging.value = true;
  // Payload-bound: editing amount/order after a failure mints a fresh
  // key instead of replaying the old charge.
  chargeKey = boundIdempotencyKey(chargeKey, [
    customer.value?.customer_id || customer.value?.id || '',
    value.toFixed(2), props.orderNumber || '',
  ]);
  try {
    const { data } = await api.post('/owner/wallet/charge/', {
      token: customer.value.token,
      amount: value.toFixed(2),
      order_number: props.orderNumber || '',
      idempotency_key: chargeKey.key,
    });
    if (data.status === 'pending') {
      // Above the approval threshold — wait for the customer to approve on their phone.
      awaiting.value = { request_id: data.request_id, amount: data.amount };
      charging.value = false;
      startPolling(data.request_id);
      return;
    }
    toast.show(t('walletCharge.charged', { amount: fmtMoney(data.amount) }), 'success');
    emit('charged', data);
    emit('close');
  } catch (err) {
    const d = err?.response?.data;
    if (d?.code === 'insufficient') {
      error.value = t('walletCharge.insufficient', { balance: fmtMoney(d.balance) });
      errorField.value = 'amount';
    } else if (d?.code === 'expired') {
      error.value = t('walletCharge.expired');
      errorField.value = 'manual';
      customer.value = null; // force a re-scan with a fresh code
    } else {
      error.value = d?.detail || t('walletCharge.chargeFailed');
      errorField.value = '';
    }
  } finally {
    charging.value = false;
  }
};
</script>
