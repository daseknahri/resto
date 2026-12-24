<template>
  <div v-if="dropdown" ref="rootRef" class="relative z-[3000]" @keydown="onKeydown">
    <button
      ref="triggerRef"
      type="button"
      class="ui-press ui-touch-target inline-flex items-center justify-center rounded-full border border-[var(--color-border)] bg-slate-950/70 font-semibold text-slate-100 transition hover:border-[var(--color-secondary)] hover:text-[var(--color-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
      :class="compact ? 'h-11 w-11 text-[11px] font-bold' : 'h-11 w-11 text-xs font-bold'"
      :aria-expanded="open ? 'true' : 'false'"
      aria-haspopup="menu"
      aria-controls="lang-menu"
      :aria-label="t('common.language')"
      @click.stop="toggle"
    >
      <span class="leading-none" aria-hidden="true">{{ currentLocaleLabel }}</span>
    </button>

    <Transition name="ui-fade">
      <ul
        v-if="open"
        id="lang-menu"
        ref="menuRef"
        role="menu"
        class="absolute end-0 top-full z-[3100] mt-1.5 min-w-[5.25rem] list-none overflow-hidden rounded-xl border border-slate-700/80 bg-slate-950/95 p-1 shadow-2xl shadow-black/50 backdrop-blur"
      >
        <li
          v-for="(option, idx) in localeOptions"
          :key="option.code"
          role="none"
        >
          <button
            :ref="el => { if (el) optionRefs[idx] = el }"
            type="button"
            role="menuitemradio"
            :aria-checked="currentLocaleValue === option.code ? 'true' : 'false'"
            class="ui-press flex w-full items-center gap-1.5 whitespace-nowrap rounded-lg px-2 py-1.5 text-start text-[10px] text-slate-200 transition hover:bg-slate-800/80 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/60"
            :class="currentLocaleValue === option.code ? 'bg-slate-800/70 font-semibold text-[var(--color-secondary)]' : ''"
            @click="selectLocale(option.code)"
          >
            <span class="w-7 shrink-0 text-center text-[10px] font-bold leading-none" aria-hidden="true">{{ option.code.toUpperCase() }}</span>
            <span class="truncate">{{ option.nativeLabel }}</span>
          </button>
        </li>
      </ul>
    </Transition>
  </div>

  <div
    v-else
    class="ui-segmented !w-auto shrink-0"
    :aria-label="t('common.language')"
    role="group"
  >
    <button
      v-for="option in localeOptions"
      :key="option.code"
      type="button"
      class="ui-segmented-button ui-press ui-touch-target"
      :data-active="currentLocaleValue === option.code ? 'true' : undefined"
      :aria-pressed="currentLocaleValue === option.code"
      @click="setLocale(option.code)"
    >
      {{ option.nativeLabel }}
    </button>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "../composables/useI18n";
import { useEscapeDismiss } from "../composables/useFocusTrap";

const props = defineProps({
  compact: {
    type: Boolean,
    default: false,
  },
  dropdown: {
    type: Boolean,
    default: false,
  },
  // Override the offered locales (owner layout adds Darija). Null = default
  // customer set from useI18n.
  options: {
    type: Array,
    default: null,
  },
});

const { currentLocale, localeOptions: defaultLocaleOptions, setLocale, t } = useI18n();
const localeOptions = computed(() => props.options || defaultLocaleOptions);
const currentLocaleValue = computed(() => currentLocale.value);
const currentLocaleLabel = computed(() => {
  const opt = localeOptions.value.find((o) => o.code === currentLocale.value);
  return opt ? opt.nativeLabel : String(currentLocale.value || "").toUpperCase();
});
const open = ref(false);
const rootRef = ref(null);
const triggerRef = ref(null);
const menuRef = ref(null);
const optionRefs = ref([]);

const selectLocale = async (code) => {
  await setLocale(code);
  open.value = false;
  nextTick(() => triggerRef.value?.focus());
};

const toggle = () => {
  open.value = !open.value;
  if (open.value) {
    optionRefs.value = [];
    nextTick(() => {
      // Focus the currently selected option, or the first one
      const selectedIdx = localeOptions.value.findIndex(o => o.code === currentLocaleValue.value);
      const focusIdx = selectedIdx >= 0 ? selectedIdx : 0;
      optionRefs.value[focusIdx]?.focus();
    });
  }
};

// Heavy31-A: Escape was root-subtree only, dead once focus tabbed
// out of the open dropdown; shared non-modal stack layer instead.
const closeMenu = () => {
  open.value = false;
  nextTick(() => triggerRef.value?.focus());
};
useEscapeDismiss(open, closeMenu);

const onKeydown = (e) => {
  if (!open.value) return;
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    const focused = document.activeElement;
    const opts = optionRefs.value.filter(Boolean);
    const idx = opts.indexOf(focused);
    const next = e.key === 'ArrowDown'
      ? Math.min(idx + 1, opts.length - 1)
      : Math.max(idx - 1, 0);
    opts[next]?.focus();
  } else if (e.key === 'Home') {
    e.preventDefault();
    const opts = optionRefs.value.filter(Boolean);
    opts[0]?.focus();
  } else if (e.key === 'End') {
    e.preventDefault();
    const opts = optionRefs.value.filter(Boolean);
    opts[opts.length - 1]?.focus();
  }
};

const onDocClick = (event) => {
  if (!props.dropdown || !open.value) return;
  const root = rootRef.value;
  if (!root) return;
  if (!root.contains(event.target)) {
    open.value = false;
  }
};

onMounted(() => {
  document.addEventListener("click", onDocClick);
});

onBeforeUnmount(() => {
  document.removeEventListener("click", onDocClick);
});
</script>
