<template>
  <!-- Happy Hour create/edit drawer -->
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/60 backdrop-blur-sm px-3 pb-3 sm:pb-0" @click.self="requestClose">
      <div ref="dialogRef" role="dialog" aria-modal="true" aria-labelledby="owner-hh-form-dialog-title" :aria-describedby="error ? 'owner-hh-form-error' : undefined" :aria-busy="submitting" class="ui-panel-soft w-full max-w-md max-h-[92dvh] overflow-y-auto">

        <!-- Dialog header -->
        <div class="sticky top-0 z-10 flex items-center justify-between border-b border-slate-700/50 bg-[var(--color-elevated)] px-5 py-4">
          <h2 id="owner-hh-form-dialog-title" class="text-base font-bold tracking-tight text-white">
            {{ isEdit ? t('happyHour.edit') : t('happyHour.add') }}
          </h2>
          <button
            class="ui-press rounded-lg border border-slate-700/50 bg-slate-800/50 p-1.5 text-slate-400 hover:border-slate-600 hover:text-white transition-colors ui-touch-target"
            :aria-label="t('common.close')"
            :disabled="submitting"
            @click="requestClose"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" class="h-4 w-4" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
          </button>
        </div>

        <!-- Form body -->
        <!-- Heavy38 A: fieldset locks fields + toggles while submitting
             (success closes directly; mid-POST edits were lost). -->
        <fieldset class="space-y-5 px-5 py-5 m-0 min-w-0 border-0" :disabled="submitting" :aria-busy="submitting">
          <!-- Name -->
          <div class="space-y-1.5">
            <label for="hh-name" class="block text-xs font-semibold text-slate-300">{{ t('happyHour.nameLabel') }}</label>
            <input
              id="hh-name"
              v-model="form.name"
              type="text"
              :placeholder="t('happyHour.namePlaceholder')"
              class="ui-input w-full"
              :aria-invalid="errorField === 'name' ? 'true' : undefined"
              :aria-describedby="errorField === 'name' ? 'owner-hh-form-error' : undefined"
            />
          </div>

          <div class="border-t border-slate-700/40" />

          <!-- Percent off -->
          <div class="space-y-1.5">
            <label for="hh-pct" class="block text-xs font-semibold text-slate-300">{{ t('happyHour.percentOffLabel') }}</label>
            <input
              id="hh-pct"
              v-model.number="form.percent_off"
              type="number"
              min="1"
              max="90"
              step="1"
              class="ui-input w-full"
              :aria-invalid="errorField === 'percent' ? 'true' : undefined"
              :aria-describedby="errorField === 'percent' ? 'owner-hh-form-error' : undefined"
            />
            <p class="text-[11px] text-slate-500">{{ t('happyHour.percentOffHint') }}</p>
          </div>

          <div class="border-t border-slate-700/40" />

          <!-- Time window -->
          <div class="space-y-1.5">
            <p id="hh-time-label" class="block text-xs font-semibold text-slate-300">{{ t('ownerPromotions.timeLabel') }}</p>
            <div role="group" aria-labelledby="hh-time-label" class="flex items-center gap-2">
              <input id="hh-start-time" v-model="form.start_time" type="time" class="ui-input flex-1" :aria-label="t('happyHour.startTimeLabel')" :aria-invalid="errorField === 'time' ? 'true' : undefined" :aria-describedby="errorField === 'time' ? 'owner-hh-form-error' : undefined" />
              <span class="text-slate-500 shrink-0" aria-hidden="true">—</span>
              <input id="hh-end-time" v-model="form.end_time" type="time" class="ui-input flex-1" :aria-label="t('happyHour.endTimeLabel')" :aria-invalid="errorField === 'time' ? 'true' : undefined" :aria-describedby="errorField === 'time' ? 'owner-hh-form-error' : undefined" />
            </div>
            <p v-if="form.start_time && form.end_time && form.start_time > form.end_time" class="text-[11px] text-amber-400">{{ t('happyHour.overnightHint') }}</p>
          </div>

          <div class="border-t border-slate-700/40" />

          <!-- Active days (0=Mon…6=Sun) -->
          <div class="space-y-1.5">
            <p id="hh-days-label" class="block text-xs font-semibold text-slate-300">{{ t('happyHour.daysLabel') }}</p>
            <div
              id="hh-days"
              role="group"
              aria-labelledby="hh-days-label"
              tabindex="-1"
              class="flex flex-wrap gap-1.5"
              :aria-invalid="errorField === 'days' ? 'true' : undefined"
              :aria-describedby="errorField === 'days' ? 'owner-hh-form-error' : undefined"
            >
              <button
                v-for="d in dayOptions"
                :key="d.value"
                type="button"
                :aria-pressed="form.days.includes(d.value)"
                class="inline-flex min-h-[36px] items-center rounded-full border px-2.5 py-1.5 text-[11px] font-medium transition-colors"
                :class="form.days.includes(d.value)
                  ? 'border-[var(--color-secondary)]/60 bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]'
                  : 'border-slate-700 text-slate-400 hover:border-slate-500'"
                @click="toggleDay(d.value)"
              >{{ d.label }}</button>
            </div>
            <p class="text-[11px] text-slate-500">{{ t('happyHour.daysHint') }}</p>
          </div>

          <div class="border-t border-slate-700/40" />

          <!-- Category scope -->
          <div class="space-y-1.5">
            <p id="hh-cat-label" class="block text-xs font-semibold text-slate-300">{{ t('happyHour.categoryLabel') }}</p>
            <div role="group" aria-labelledby="hh-cat-label" class="flex flex-wrap gap-1.5">
              <button
                v-for="cat in categories"
                :key="cat.id"
                type="button"
                :aria-pressed="form.category_ids.includes(cat.id)"
                class="inline-flex min-h-[36px] items-center rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors"
                :class="form.category_ids.includes(cat.id)
                  ? 'border-[var(--color-secondary)]/60 bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]'
                  : 'border-slate-700 text-slate-400 hover:border-slate-500'"
                @click="toggleCategory(cat.id)"
              >{{ cat.name }}</button>
            </div>
            <p class="text-[11px] text-slate-500">{{ t('happyHour.categoryHint') }}</p>
          </div>

          <div class="border-t border-slate-700/40" />

          <!-- Active toggle -->
          <label class="flex items-center gap-3 cursor-pointer rounded-xl border border-slate-700/50 bg-slate-800/40 px-4 py-3 ui-touch-target transition-colors hover:border-slate-600/60">
            <input v-model="form.is_active" type="checkbox" class="rounded" />
            <span class="text-sm font-medium text-slate-300">{{ t('happyHour.isActiveLabel') }}</span>
          </label>

          <!-- Error -->
          <div v-if="error" id="owner-hh-form-error" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
            <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
            <p class="flex-1 text-sm text-red-300">{{ error }}</p>
          </div>

          <!-- Submit -->
          <button
            class="ui-btn-primary w-full justify-center"
            :disabled="submitting"
            @click="emit('submit')"
          >
            {{ submitting
              ? (isEdit ? t('happyHour.saving') : t('happyHour.creating'))
              : (isEdit ? t('happyHour.save') : t('happyHour.create'))
            }}
          </button>
        </fieldset>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
// Happy Hour create/edit form drawer of OwnerPromotions.vue, extracted as a
// standalone child (RISK FE-2 — the first supervised v-model slice).
//
// The form STATE stays owned by the parent: `hhForm` is a reactive object the
// parent keeps and passes here via `v-model:form` (defineModel). Because the
// object is passed by reference, the field bindings below mutate the SAME object
// the parent holds — behaviour-identical to the original inline drawer, and
// (unlike v-model on a plain prop) lint-clean because `form` is a model, not a
// prop. The parent also keeps open/edit state, the category fetch, validation +
// the save API call (submitHHForm), and the error/submitting flags — the drawer
// forwards close/submit intent via emits and reflects `error`/`submitting` back.
//
// The two array-toggles (day / category) only mutate the form arrays, so they
// live here. The a11y focus trap moved in self-contained (own dialog ref +
// keydown listener + open watch + onBeforeUnmount cleanup), mirroring the other
// extracted modals. `dayOptions` (the i18n-labelled weekday list, also used by
// the parent's rule cards) and `categories` are passed down as props so they
// stay single-sourced in the parent.
import { nextTick, ref, watch } from 'vue';
import { useI18n } from '../composables/useI18n';
import { useFocusTrap } from '../composables/useFocusTrap';

const { t } = useI18n();

const form = defineModel('form', { type: Object, required: true });

const props = defineProps({
  /** Whether the drawer is open (parent-owned). */
  open: { type: Boolean, default: false },
  /** True when editing an existing rule (drives the title + button labels). */
  isEdit: { type: Boolean, default: false },
  /** Validation / save error message from the parent, or empty. */
  error: { type: String, default: '' },
  /** Heavy31-A: field the validation error belongs to ('' = banner-only,
   *  e.g. a server error). Drives aria-invalid/describedby + focus. */
  errorField: { type: String, default: '' },
  /** True while the parent's save request is in flight. */
  submitting: { type: Boolean, default: false },
  /** Weekday option list ({ value, label }) — the parent's HH_DAYS. */
  dayOptions: { type: Array, default: () => [] },
  /** Category options ({ id, name }) for the scope picker. */
  categories: { type: Array, default: () => [] },
});

const emit = defineEmits(['close', 'submit']);

// Heavy32-A: no close path (backdrop/X/Escape) while the save POST is in
// flight — the error would land in a closed drawer and a reopened drawer
// would inherit submitting/error (parent success closes directly).
const requestClose = () => { if (props.submitting) return; emit('close'); };

// Day / category toggles mutate the shared form arrays (same object the parent
// owns), matching the original inline handlers.
const toggleDay = (val) => {
  const idx = form.value.days.indexOf(val);
  if (idx >= 0) form.value.days.splice(idx, 1);
  else form.value.days.push(val);
};

const toggleCategory = (id) => {
  const idx = form.value.category_ids.indexOf(id);
  if (idx >= 0) form.value.category_ids.splice(idx, 1);
  else form.value.category_ids.push(id);
};

// Heavy28-A: shared stack-aware trap; Escape closes only this layer
// (was backdrop @keydown.esc + wrap-at-ends Tab, no focus return).
const dialogRef = ref(null);
useFocusTrap(dialogRef, () => props.open, { onEscape: requestClose });

// Heavy31-A: move focus to the first invalid field/group — the banner
// sits under the submit button, far from the field in this drawer.
const ERROR_FIELD_IDS = {
  name: 'hh-name',
  percent: 'hh-pct',
  time: 'hh-start-time',
  days: 'hh-days',
};
watch(() => props.errorField, (field) => {
  const id = ERROR_FIELD_IDS[field];
  if (id) nextTick(() => document.getElementById(id)?.focus());
});
</script>
