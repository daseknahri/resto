<template>
  <div class="space-y-3">
    <!-- Menu Pro hub (P1 guided path, 28 Dec 2026): one page that walks the
         owner through the editors that already exist, in go-live order.
         No new editor/backend here — the checklist (amin 6-step + next
         step), the step deep-links and the QR card are all reuse. -->
    <section class="ui-toolbar-band space-y-1.5 p-4 sm:p-5" aria-labelledby="menu-pro-heading">
      <p class="ui-kicker">{{ t("menuPro.kicker") }}</p>
      <h2 id="menu-pro-heading" class="ui-display text-lg font-semibold text-white sm:text-xl">
        {{ t("menuPro.title") }}
      </h2>
      <p class="max-w-2xl text-sm leading-relaxed text-slate-400">{{ t("menuPro.body") }}</p>
    </section>

    <!-- Amin checklist + deterministic next step (hides itself once the
         core is settled; the step flow below stays as the permanent map). -->
    <OwnerDashboardReadiness />

    <ol class="list-none space-y-2 p-0" :aria-label="t('menuPro.stepsLabel')">
      <li
        v-for="(step, index) in steps"
        :key="step.key"
        class="ui-panel flex flex-col gap-3 p-4 sm:flex-row sm:items-center"
        :data-testid="`menu-pro-step-${step.key}`"
      >
        <span
          class="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-[var(--color-secondary)] text-sm font-bold text-black"
          aria-hidden="true"
        >{{ index + 1 }}</span>
        <div class="min-w-0 flex-1">
          <h3 class="text-sm font-semibold text-white">{{ step.title }}</h3>
          <p class="mt-0.5 text-[13px] leading-relaxed text-slate-400">{{ step.body }}</p>
        </div>
        <a
          v-if="step.external"
          :href="step.to"
          target="_blank"
          rel="noopener noreferrer"
          class="ui-touch-target ui-btn-outline ui-press inline-flex shrink-0 items-center justify-center px-4 text-xs font-semibold"
        >{{ step.cta }}</a>
        <RouterLink
          v-else
          :to="step.to"
          class="ui-touch-target ui-btn-outline ui-press inline-flex shrink-0 items-center justify-center px-4 text-xs font-semibold"
        >{{ step.cta }}</RouterLink>
      </li>
    </ol>

    <!-- Share step, in place: the same QR card as the menu builder
         (copy link / download PNG / print sheet / open menu). -->
    <div id="menu-pro-qr">
      <MenuQrCard />
    </div>
  </div>
</template>

<script setup>
import { computed } from "vue";
import { RouterLink } from "vue-router";
import MenuQrCard from "../components/MenuQrCard.vue";
import OwnerDashboardReadiness from "../components/OwnerDashboardReadiness.vue";
import { useI18n } from "../composables/useI18n";
import { MENU_PRO_STEPS } from "../lib/menuProSteps";

const { t } = useI18n();

// Literal t() calls per step (i18n usage verifier reads literals); the lib
// owns order/routes, this map owns wording — same split as the checklist.
const stepCopy = computed(() => ({
  products: {
    title: t("menuPro.stepProductsTitle"),
    body: t("menuPro.stepProductsBody"),
    cta: t("menuPro.stepProductsCta"),
  },
  design: {
    title: t("menuPro.stepDesignTitle"),
    body: t("menuPro.stepDesignBody"),
    cta: t("menuPro.stepDesignCta"),
  },
  aboutWhatsapp: {
    title: t("menuPro.stepAboutWhatsappTitle"),
    body: t("menuPro.stepAboutWhatsappBody"),
    cta: t("menuPro.stepAboutWhatsappCta"),
  },
  publish: {
    title: t("menuPro.stepPublishTitle"),
    body: t("menuPro.stepPublishBody"),
    cta: t("menuPro.stepPublishCta"),
  },
  share: {
    title: t("menuPro.stepShareTitle"),
    body: t("menuPro.stepShareBody"),
    cta: t("menuPro.stepShareCta"),
  },
  firstOrders: {
    title: t("menuPro.stepFirstOrdersTitle"),
    body: t("menuPro.stepFirstOrdersBody"),
    cta: t("menuPro.stepFirstOrdersCta"),
  },
}));

const steps = computed(() =>
  MENU_PRO_STEPS.map((step) => ({ ...step, ...stepCopy.value[step.key] }))
);
</script>
