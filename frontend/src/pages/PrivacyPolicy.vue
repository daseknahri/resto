<template>
  <section aria-labelledby="privacy-title" class="mx-auto max-w-6xl space-y-5 px-4 py-6 text-slate-200 md:space-y-6 md:py-8">
    <header class="ui-hero-ribbon ui-reveal overflow-hidden p-0">
      <div class="grid gap-4 p-5 md:grid-cols-[minmax(0,1fr),260px] md:p-6">
        <div>
          <p class="ui-kicker">{{ t("privacyPolicy.kicker") }}</p>
          <h1 id="privacy-title" class="ui-display mt-2 text-3xl font-semibold text-white md:text-4xl">
            {{ t("privacyPolicy.title") }}
          </h1>
          <p class="mt-2 max-w-2xl text-sm text-slate-400">{{ t("privacyPolicy.lastUpdated") }}</p>
          <p class="mt-3 max-w-2xl rounded-xl border border-amber-500/40 bg-amber-500/8 px-3 py-2 text-xs leading-relaxed text-amber-200" role="note">{{ t("privacyPolicy.placeholderNote") }}</p>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          <span class="ui-chip">{{ t("privacyPolicy.kicker") }}</span>
          <span class="ui-chip">{{ t("common.contact") }}</span>
          <span class="ui-chip">{{ t("common.privacy") }}</span>
        </div>
      </div>
    </header>
    <div class="grid gap-4 lg:grid-cols-[minmax(0,1fr),280px]">
      <div class="space-y-4">
        <article
          v-for="(section, index) in sections"
          :key="section"
          class="ui-panel ui-reveal p-5 text-sm leading-8 text-slate-300 md:text-base"
          :style="{ '--ui-delay': `${index * 60}ms` }"
        >
          <div class="mb-3 flex items-center gap-3">
            <span class="ui-kicker" aria-hidden="true">{{ String(index + 1).padStart(2, "0") }}</span>
          </div>
          <p>{{ section }}</p>
        </article>
      </div>
      <aside
        class="ui-panel-soft ui-reveal h-fit space-y-4 p-5 lg:sticky lg:top-24"
        :style="{ '--ui-delay': '180ms' }"
      >
        <div>
          <p class="ui-kicker">{{ t("common.contact") }}</p>
          <h2 class="mt-2 text-xl font-semibold text-white">{{ t("privacyPolicy.title") }}</h2>
          <p class="mt-2 text-sm text-slate-400">{{ supportEmail }}</p>
        </div>
        <RouterLink to="/contact" class="ui-btn-primary w-full justify-center">
          {{ t("common.contact") }}
        </RouterLink>
      </aside>
    </div>
  </section>
</template>

<script setup>
import { computed } from "vue";
import { RouterLink } from "vue-router";
import { useI18n } from "../composables/useI18n";
import { SUPPORT_EMAIL } from "../lib/brand";

const { t } = useI18n();
const supportEmail = import.meta.env.VITE_CONTACT_EMAIL || SUPPORT_EMAIL;
const sections = computed(() => [t("privacyPolicy.p1"), t("privacyPolicy.p2"), t("privacyPolicy.p3")]);
</script>
