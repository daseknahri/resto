<template>
  <div class="ui-page-shell">
    <section class="mx-auto max-w-3xl space-y-5 py-6 md:py-8">
      <span class="ui-chip-strong w-fit">{{ t("blog.kicker") }}</span>
      <h1 class="ui-display text-3xl font-semibold text-white md:text-4xl">{{ t("blog.aboutTitle") }}</h1>
      <p class="leading-7 text-slate-200">{{ t("blog.aboutBody") }}</p>
      <div class="flex flex-wrap gap-3">
        <RouterLink :to="{ name: 'blog' }" class="ui-btn-primary inline-flex px-5 py-2 text-sm">
          {{ t("blog.nav") }}
        </RouterLink>
        <RouterLink to="/contact" class="ui-btn-outline inline-flex px-5 py-2 text-sm">
          {{ t("blog.aboutContact") }}
        </RouterLink>
        <RouterLink to="/business" class="ui-btn-outline inline-flex px-5 py-2 text-sm">
          Kepoli for restaurants
        </RouterLink>
      </div>
    </section>
  </div>
</template>

<script setup>
import { useI18n } from "../composables/useI18n";

const { t } = useI18n();
</script>
