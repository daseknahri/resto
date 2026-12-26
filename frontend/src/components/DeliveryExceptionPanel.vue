<template>
  <!-- Daily-readiness exception closure: returned (P0) + frozen (P1-2).
       Shared by OwnerOrders (mode=owner) and AdminDeliveryJobs (mode=admin).
       Contracts (fix-be-record.md #2/#3):
         owner POST /owner/orders/<id>/delivery-action/
           {action:"confirm_return", outcome:"refund_cancel"|"redispatch"}
           {action:"resolve_frozen_reassign", driver_id, food_transfer_note}
           {action:"resolve_frozen_fail", reason}
         admin POST /admin/delivery-jobs/<id>/action/ same frozen actions.
       Admin returned closure is not in the BE contract yet: buttons emit
       confirm_return/refund_cancel to the parent, which posts them to the
       admin action endpoint and surfaces the backend error gracefully. -->
  <div
    v-if="job && ((job.status === 'returned' && !returnResolved) || job.status === 'frozen')"
    class="space-y-2 rounded-lg border p-2"
    :class="age.level === 'critical'
      ? 'border-red-500/50 bg-red-900/25'
      : 'border-amber-500/40 bg-amber-900/15'"
    role="group"
    :aria-label="job.status === 'returned' ? t('dailyReady.returnedTitle') : t('dailyReady.frozenTitle')"
  >
    <p class="flex flex-wrap items-center gap-2 text-[11px] font-semibold" :class="age.level === 'critical' ? 'text-red-200' : 'text-amber-200'">
      <span>{{ job.status === 'returned' ? t('dailyReady.returnedTitle') : t('dailyReady.frozenTitle') }}</span>
      <span v-if="age.minutes !== null" class="rounded-full border border-current/40 px-1.5 py-px text-[10px] tabular-nums">
        {{ t('dailyReady.exceptionAge', { min: age.minutes }) }}
      </span>
      <span v-if="age.level === 'critical'" class="text-[10px] font-bold uppercase tracking-wide">
        {{ t('dailyReady.exceptionEscalated') }}
      </span>
    </p>
    <p class="text-[11px] leading-relaxed text-slate-300">
      {{ job.status === 'returned' ? t('dailyReady.returnedHint') : t('dailyReady.frozenHint') }}
    </p>
    <p v-if="job.failure_reason" class="text-[11px] text-slate-400">
      {{ job.failure_reason }}<template v-if="job.failure_note"> · “{{ job.failure_note }}”</template>
    </p>
    <p v-if="job.status === 'returned' && order" class="text-[11px] tabular-nums text-slate-300">
      {{ t('dailyReady.returnedRefundState', {
        amount: fmtMoney(order.amount_paid ?? order.wallet_amount_paid ?? 0),
        state: order.payment_status || '-',
      }) }}
    </p>

    <!-- Returned: confirm return (pay driver) + refund or redispatch -->
    <div v-if="job.status === 'returned'" class="flex flex-wrap gap-2">
      <button
        type="button"
        class="ui-touch-target min-h-[44px] rounded-full border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-[11px] font-semibold text-emerald-200 disabled:opacity-50"
        :disabled="acting"
        @click="confirmReturn('refund_cancel')"
      >{{ t('dailyReady.returnedConfirmRefund') }}</button>
      <button
        type="button"
        class="ui-touch-target min-h-[44px] rounded-full border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-[11px] font-semibold text-sky-200 disabled:opacity-50"
        :disabled="acting"
        @click="confirmReturn('redispatch')"
      >{{ t('dailyReady.returnedConfirmRedispatch') }}</button>
    </div>

    <!-- Frozen: reassign (picker + food-transfer note) or fail with reason -->
    <div v-else class="space-y-2">
      <DriverAssignPicker
        :disabled="acting"
        :load-url="mode === 'admin' ? '/admin/drivers/' : '/owner/drivers/'"
        :assign-url="assignUrl"
        :assign-body="{ action: 'resolve_frozen_reassign' }"
        note-body-field="food_transfer_note"
        :note-placeholder="t('driverAssign.foodTransferPlaceholder')"
        :current-driver-id="job.driver?.id ?? job.driver_id ?? null"
        :fmt-money="fmtMoney"
        @assigned="emit('assigned')"
      />
      <button
        type="button"
        class="ui-touch-target min-h-[44px] rounded-full border border-red-500/40 bg-red-500/15 px-3 py-1.5 text-[11px] font-semibold text-red-200 disabled:opacity-50"
        :disabled="acting"
        @click="failFrozen"
      >{{ t('dailyReady.frozenFail') }}</button>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from '../composables/useI18n';
import { usePromptModal } from '../composables/usePromptModal';
import DriverAssignPicker from './DriverAssignPicker.vue';
import { exceptionAge } from '../lib/dailyReadiness';

const props = defineProps({
  job: { type: Object, default: null },
  /** 'owner' | 'admin' */
  mode: { type: String, default: 'owner' },
  /** Owner order id (delivery-action URL); admin uses job.id. */
  orderId: { type: [String, Number], default: null },
  /** Owner order (refund-state line); optional for admin. */
  order: { type: Object, default: null },
  fmtMoney: { type: Function, required: true },
  acting: { type: Boolean, default: false },
});

const emit = defineEmits(['action', 'assigned']);
const { t } = useI18n();
const { prompt } = usePromptModal();

const age = computed(() => exceptionAge(props.job));
// Returned job status stays 'returned' after closure (resolution carries
// the outcome): hide the panel once resolved, else it reappears forever
// in history after a successful confirm (verified live 13 Dec).
const returnResolved = computed(() =>
  Boolean(props.job?.return_confirmed_at) ||
  ['returned_refunded', 'returned_redispatched'].includes(props.job?.resolution));
const assignUrl = computed(() =>
  props.mode === 'admin'
    ? `/admin/delivery-jobs/${props.job?.id}/action/`
    : `/owner/orders/${props.orderId}/delivery-action/`,
);

// Heavy57-A: handler-level acting guard (a queued double-tap can
// land after `acting` flips, past the disabled attribute).
const confirmReturn = (outcome) => {
  if (props.acting || props.job?.status !== 'returned' || returnResolved.value) return;
  emit('action', 'confirm_return', { outcome });
};

let _prompting = false;
const failFrozen = async () => {
  // Heavy57-A: one prompt only, and the confirmed reason is dropped
  // if a parent action started or the job switched while the prompt
  // was open (it would otherwise fail the wrong/new job).
  if (props.acting || _prompting) return;
  _prompting = true;
  const jobId = props.job?.id;
  let reason;
  try {
    reason = await prompt({
    title: t('dailyReady.frozenFailReasonTitle'),
    required: true,
    danger: true,
      confirmLabel: t('dailyReady.frozenFail'),
    });
  } finally {
    _prompting = false;
  }
  if (reason === null || !String(reason).trim()) return;
  if (props.acting || props.job?.id !== jobId || props.job?.status !== 'frozen') return;
  emit('action', 'resolve_frozen_fail', { reason: String(reason).trim() });
};
</script>
