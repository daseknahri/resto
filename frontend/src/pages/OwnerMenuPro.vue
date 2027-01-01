<template>
  <div class="space-y-3">
    <!-- Menu Pro hub (P1 guided path, 28 Dec; single-list hardening
         29 Dec 2026): ONE derived list (checklist hub variant: done /
         next / missing per row, publish is a real step) + the QR card.
         The old static six-step list duplicated the checklist with a
         different mapping and no done state — deleted, not restyled.
         No new editor/backend here; every row deep-links to the editor
         that already exists. -->
    <section class="ui-toolbar-band space-y-1.5 p-4 sm:p-5" aria-labelledby="menu-pro-heading">
      <p class="ui-kicker">{{ t("menuPro.kicker") }}</p>
      <h2 id="menu-pro-heading" class="ui-display text-lg font-semibold text-white sm:text-xl">
        {{ t("menuPro.title") }}
      </h2>
      <p class="max-w-2xl text-sm leading-relaxed text-slate-400">{{ t("menuPro.body") }}</p>
    </section>

    <OwnerDashboardReadiness hub />

    <OwnerWhatsappTester />

    <!-- Share surface, in place: the same QR card as the menu builder
         (copy link / download PNG / print sheet / open menu). The
         first-order row above anchors here. scroll-mt keeps the card
         clear of the sticky header when jumped to. -->
    <div id="menu-pro-qr" class="scroll-mt-24">
      <MenuQrCard />
    </div>
  </div>
</template>

<script setup>
import MenuQrCard from "../components/MenuQrCard.vue";
import OwnerDashboardReadiness from "../components/OwnerDashboardReadiness.vue";
import OwnerWhatsappTester from "../components/OwnerWhatsappTester.vue";
import { useI18n } from "../composables/useI18n";

const { t } = useI18n();
</script>
