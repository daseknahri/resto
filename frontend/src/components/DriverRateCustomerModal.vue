<template>
  <!-- Wave D-C: deferrable rating CARD (was a modal). Never gates the next
       job: the driver can rate, tap Later, or just go online — the card
       sits in the dashboard flow and blocks nothing. -->
  <section
    v-if="job"
    class="ui-panel space-y-3 p-4 ui-reveal"
    :aria-label="t('driver.rateCustomerTitle')"
    :aria-busy="busy"
    data-testid="driver-rating-card"
  >
    <div>
      <p class="text-sm font-semibold text-white">{{ t('driver.rateCustomerTitle') }}</p>
      <p class="mt-0.5 text-xs text-slate-400">{{ t('driver.order') }} #{{ job.order_number }}</p>
      <p class="mt-1 text-[11px] text-slate-500">{{ t('driver.rateDeferHint') }}</p>
    </div>
    <div class="flex items-center gap-2" role="group" :aria-label="t('driver.rateCustomerTitle')">
      <button
        v-for="n in 5" :key="n" type="button"
        class="ui-press flex min-h-[48px] min-w-[48px] items-center justify-center text-3xl leading-none transition-transform hover:scale-110 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-400"
        :class="n <= score ? 'text-amber-400' : 'text-slate-600'"
        :aria-label="t('common.rateNStars', { n })"
        :aria-pressed="n <= score"
        :disabled="busy"
        @click="score = n"
      >★</button>
    </div>
    <input
      v-model="note" type="text" maxlength="200"
      :disabled="busy"
      class="ui-input"
      :aria-label="t('driver.rateCustomerNote')"
      :placeholder="t('driver.rateCustomerNote')"
    />
    <div class="flex items-center justify-end gap-2 pt-1">
      <button class="ui-btn-outline ui-press min-h-[48px] px-4 text-sm disabled:opacity-50" :disabled="busy" @click="emit('close')">
        {{ t('driver.rateLater') }}
      </button>
      <button
        class="ui-btn-primary ui-press inline-flex min-h-[48px] items-center gap-2 px-4 text-sm disabled:opacity-50"
        :disabled="!score || busy"
        :aria-busy="busy"
        @click="emit('submit')"
      >
        <svg v-if="busy" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3.5 w-3.5 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
        {{ busy ? t('common.loading') : t('driver.rateSubmit') }}
      </button>
    </div>
  </section>
</template>

<script setup>
// Driver -> customer post-delivery rating, Wave D-C deferrable card.
// Parent keeps rating state + submit; score/note are two-way models,
// close (= Later) / submit are emits. No modal, no focus trap.
import { useI18n } from '../composables/useI18n';

defineProps({
  /** The delivery job being rated (ratingJob) — supplies #order_number. */
  job: { type: Object, default: null },
  /** True while the rating submit is in flight (submittingRating). */
  busy: { type: Boolean, default: false },
});

const score = defineModel('score', { type: Number, default: 0 });
const note = defineModel('note', { type: String, default: '' });

const emit = defineEmits(['close', 'submit']);
const { t } = useI18n();
</script>
