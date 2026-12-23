<template>
  <!-- Papers checklist (21 Dec 2026 P0): all four required documents for
       every vehicle type, shown on the pending-approval screen and in
       dashboard settings. Uploads go through the parent's uploadDoc. -->
  <div class="space-y-3 text-start" data-testid="driver-papers-checklist">
    <div class="space-y-1">
      <p class="text-sm font-semibold text-slate-100">{{ t('driverDocs.papersTitle') }}</p>
      <p class="text-xs text-slate-400">{{ t('driverDocs.papersHint') }}</p>
    </div>
    <div
      v-for="doc in DOCS"
      :key="doc.kind"
      class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5"
      :data-paper="doc.kind"
    >
      <span class="text-sm text-slate-300">{{ t(doc.label) }}</span>
      <div class="flex flex-wrap items-center justify-end gap-2">
        <span
          v-if="papers[doc.kind]"
          class="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-amber-300"
        >{{ t('driverDocs.submitted') }}</span>
        <span
          v-else
          class="rounded-full bg-slate-700/60 px-2.5 py-0.5 text-[11px] text-slate-400"
        >—</span>
        <label class="ui-btn-outline ui-press ui-touch-target min-h-[44px] cursor-pointer px-3 py-1.5 text-xs" :aria-busy="uploading && uploadingKind === doc.kind">
          {{ uploading && uploadingKind === doc.kind ? t('common.loading') : (papers[doc.kind] ? t('driverDocs.replace') : t('driverDocs.upload')) }}
          <input
            type="file"
            accept="image/*"
            class="sr-only"
            :disabled="uploading"
            :aria-label="t(doc.label)"
            @change="$emit('upload', doc.kind, $event)"
          />
        </label>
      </div>
    </div>
  </div>
</template>

<script setup>
import { useI18n } from '../composables/useI18n';

const { t } = useI18n();

defineProps({
  /** Per-doc submitted flags: { id, licence, insurance, registration }. */
  papers: { type: Object, default: () => ({}) },
  uploading: { type: Boolean, default: false },
  /** Which document is uploading, so only its row shows busy. */
  uploadingKind: { type: String, default: '' },
});
defineEmits(['upload']);

const DOCS = [
  { kind: 'id', label: 'driverDocs.id' },
  { kind: 'licence', label: 'driverDocs.licence' },
  { kind: 'insurance', label: 'driverDocs.insurance' },
  { kind: 'registration', label: 'driverDocs.registration' },
];
</script>
