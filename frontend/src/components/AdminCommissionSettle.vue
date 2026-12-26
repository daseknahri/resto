<template>
  <!-- Daily-readiness P1-7: admin commission settlement / cash top-up.
       Existing backend endpoints, previously no frontend:
         POST /admin/wallet/settle-commission/ {tenant_id, amount?,
           reference, idempotency_key} (amount omitted = settle all)
         POST /admin/wallet/cash-topup/ {tenant_id, amount,
           receipt_reference, received_at, idempotency_key} -->
  <section class="ui-panel ui-reveal space-y-3 p-4 md:p-5">
    <div class="space-y-0.5">
      <p class="ui-kicker">{{ t('dailyReady.adminSettleTitle') }}</p>
      <p class="ui-subtle text-xs">{{ t('dailyReady.adminSettleHint') }}</p>
    </div>

    <div class="flex gap-2" role="radiogroup" :aria-label="t('dailyReady.adminSettleTitle')">
      <button
        type="button"
        role="radio"
        :aria-checked="mode === 'settle'"
        class="ui-press ui-touch-target flex-1 rounded-lg border px-3 py-2 text-xs font-semibold"
        :class="mode === 'settle' ? 'border-emerald-500/60 bg-emerald-500/15 text-emerald-200' : 'border-slate-700 text-slate-300'"
        :disabled="busy"
        @click="mode = 'settle'"
      >{{ t('dailyReady.adminSettleModeSettle') }}</button>
      <button
        type="button"
        role="radio"
        :aria-checked="mode === 'topup'"
        class="ui-press ui-touch-target flex-1 rounded-lg border px-3 py-2 text-xs font-semibold"
        :class="mode === 'topup' ? 'border-amber-500/60 bg-amber-500/15 text-amber-200' : 'border-slate-700 text-slate-300'"
        :disabled="busy"
        @click="mode = 'topup'"
      >{{ t('dailyReady.adminSettleModeTopup') }}</button>
    </div>

    <div class="grid gap-3 sm:grid-cols-2">
      <label class="block space-y-1">
        <span class="text-xs font-medium text-slate-400">{{ t('dailyReady.adminSettleTenant') }}</span>
        <select v-model="tenantId" class="ui-input w-full text-sm" :disabled="busy">
          <option value="">{{ t('dailyReady.adminSettleSelectTenant') }}</option>
          <option v-for="tn in tenants" :key="tn.id" :value="String(tn.id)">
            {{ tn.name || tn.slug || ('#' + tn.id) }} (#{{ tn.id }})
          </option>
        </select>
      </label>
      <label class="block space-y-1">
        <span class="text-xs font-medium text-slate-400">{{ t('dailyReady.adminSettleAmount') }}</span>
        <input v-model.trim="amount" type="number" step="0.01" min="0" inputmode="decimal" class="ui-input w-full text-sm" :disabled="busy" :aria-invalid="errorField === 'amount' ? 'true' : undefined" :aria-describedby="errorField === 'amount' ? 'admin-settle-error' : undefined" @input="clearFieldError('amount')" />
        <span v-if="mode === 'settle'" class="block text-[11px] text-slate-500">{{ t('dailyReady.adminSettleAmountHint') }}</span>
      </label>
      <label class="block space-y-1">
        <span class="text-xs font-medium text-slate-400">
          {{ mode === 'topup' ? t('dailyReady.adminTopupReceipt') : t('dailyReady.adminSettleReference') }}
        </span>
        <input v-model.trim="reference" type="text" maxlength="120" class="ui-input w-full text-sm" :disabled="busy" />
      </label>
      <label v-if="mode === 'topup'" class="block space-y-1">
        <span class="text-xs font-medium text-slate-400">{{ t('dailyReady.adminTopupReceivedAt') }}</span>
        <input v-model="receivedAt" type="datetime-local" class="ui-input w-full text-sm" :disabled="busy" :aria-invalid="errorField === 'receivedAt' ? 'true' : undefined" :aria-describedby="errorField === 'receivedAt' ? 'admin-settle-error' : undefined" @input="clearFieldError('receivedAt')" />
      </label>
    </div>

    <div v-if="error" id="admin-settle-error" class="rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
      <p class="text-xs text-red-300">{{ error }}</p>
    </div>

    <button
      type="button"
      class="ui-btn-primary ui-press ui-touch-target px-4 py-2 text-sm disabled:opacity-50"
      :disabled="busy || !tenantId || !reference || (mode === 'topup' && (!amount || !receivedAt))"
      @click="submit"
    >{{ busy ? t('common.saving') : t('dailyReady.adminSettleCta') }}</button>
  </section>
</template>

<script setup>
import { ref } from 'vue';
import { useI18n } from '../composables/useI18n';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useToastStore } from '../stores/toast';
import api from '../lib/api';
import { formatCurrencyString } from '../lib/intlFormatters';
import { newIdempotencyKey } from '../lib/idempotency';

const props = defineProps({
  tenants: { type: Array, default: () => [] },
});
const emit = defineEmits(['settled']);
const { t, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const toast = useToastStore();

const mode = ref('settle');
const tenantId = ref('');
const amount = ref('');
const reference = ref('');
const receivedAt = ref('');
const busy = ref(false);
const error = ref('');
// Heavy28-A: which field the current error belongs to ('amount' |
// 'receivedAt' | null for server/generic), so aria-invalid/describedby
// point at the real field instead of a banner-only announcement.
const errorField = ref(null);
const clearFieldError = (field) => {
  if (errorField.value === field) { error.value = ''; errorField.value = null; }
};
let idemKey = null;
let idemFingerprint = null; // payload the key was minted for

const fmtMoney = (v) => formatCurrencyString(currentLocale.value, v ?? 0, 'MAD', { maximumFractionDigits: 2 });

const submit = async () => {
  if (busy.value) return;
  error.value = '';
  errorField.value = null;
  // Strict 2dp: Number()+toFixed silently rounded 10.999 to 11.00.
  const amountRaw = String(amount.value ?? '').trim();
  const amountNum = amountRaw === '' ? null
    : (/^\d+(\.\d{1,2})?$/.test(amountRaw) ? Number(amountRaw) : NaN);
  if (amountNum !== null && (!Number.isFinite(amountNum) || amountNum <= 0)) {
    error.value = t('dailyReady.adminSettleFailed');
    errorField.value = 'amount';
    return;
  }
  // Heavy55-A: capture the whole payload the confirm names and arm
  // busy BEFORE the dialog — a double click opened two dialogs and
  // both POSTed, and edits while the dialog was open silently
  // changed the tenant/mode/reference actually submitted.
  const modeSnap = mode.value;
  const tenantSnap = tenantId.value;
  const referenceSnap = reference.value;
  const receivedAtSnap = receivedAt.value;
  if (modeSnap === 'topup' && receivedAtSnap && new Date(receivedAtSnap) > new Date()) {
    error.value = t('dailyReady.adminTopupFuture');
    errorField.value = 'receivedAt';
    return;
  }
  const tenantName = props.tenants.find((tn) => String(tn.id) === tenantSnap)?.name
    || props.tenants.find((tn) => String(tn.id) === tenantSnap)?.slug
    || `#${tenantSnap}`;
  busy.value = true;
  try {
  const ok = await confirm({
    title: t('dailyReady.adminSettleConfirmTitle'),
    body: t('dailyReady.adminSettleConfirmBody', {
      mode: modeSnap === 'topup' ? t('dailyReady.adminSettleModeTopup') : t('dailyReady.adminSettleModeSettle'),
      tenant: tenantName,
      amount: amountNum === null ? t('dailyReady.adminSettleAmountHint') : fmtMoney(amountNum),
    }),
    confirmLabel: t('dailyReady.adminSettleCta'),
    danger: true,
  });
  if (!ok) return;
  // Bind the key to this exact payload: an exact retry reuses it, but
  // editing mode/tenant/amount/reference/date after a failure is a NEW
  // money movement and must not replay under the old key.
  const fingerprint = JSON.stringify([modeSnap, tenantSnap, amountNum, referenceSnap, receivedAtSnap]);
  if (!idemKey || fingerprint !== idemFingerprint) {
    idemKey = newIdempotencyKey();
    idemFingerprint = fingerprint;
  }
    if (modeSnap === 'topup') {
      await api.post('/admin/wallet/cash-topup/', {
        tenant_id: Number(tenantSnap),
        amount: amountNum.toFixed(2),
        currency: 'MAD',
        receipt_reference: referenceSnap,
        received_at: new Date(receivedAtSnap).toISOString(),
        idempotency_key: idemKey,
      });
    } else {
      await api.post('/admin/wallet/settle-commission/', {
        tenant_id: Number(tenantSnap),
        ...(amountNum !== null ? { amount: amountNum.toFixed(2) } : {}),
        reference: referenceSnap,
        idempotency_key: idemKey,
      });
    }
    idemKey = null;
    idemFingerprint = null;
    // Only clear fields still holding the submitted values — a next
    // settlement typed during the POST must not be wiped.
    if (String(amount.value ?? '').trim() === amountRaw) amount.value = '';
    if (reference.value === referenceSnap) reference.value = '';
    toast.show(t('dailyReady.adminSettleDone'), 'success');
    emit('settled');
  } catch (err) {
    error.value = err?.response?.data?.detail || t('dailyReady.adminSettleFailed');
  } finally {
    busy.value = false;
  }
};
</script>
