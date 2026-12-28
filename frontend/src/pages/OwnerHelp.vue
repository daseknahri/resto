<template>
  <div class="space-y-4">
    <div class="ui-toolbar-band space-y-1.5">
      <h2 class="ui-display text-base font-semibold text-white sm:text-lg">{{ t("ownerHelp.title") }}</h2>
      <p class="ui-subtle text-xs leading-relaxed">{{ t("ownerHelp.subtitle") }}</p>
    </div>

    <section
      v-for="topic in topics"
      :key="topic.key"
      class="ui-panel space-y-2 p-4"
      :aria-labelledby="'owner-help-' + topic.key"
    >
      <div class="flex items-start gap-3">
        <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-slate-700/60 bg-slate-800/50 text-slate-300" aria-hidden="true">
          <AppIcon :name="topic.icon" class="h-4 w-4" />
        </span>
        <div class="min-w-0 space-y-1">
          <h3 :id="'owner-help-' + topic.key" class="text-sm font-semibold text-white">
            {{ t("ownerHelp." + topic.key + "Title") }}
          </h3>
          <p class="text-sm leading-relaxed text-slate-300">{{ t("ownerHelp." + topic.key + "Body") }}</p>
        </div>
      </div>
      <RouterLink
        :to="topic.to"
        class="ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3 py-1.5 text-xs ui-touch-target"
      >
        <span>{{ t("ownerHelp." + topic.key + "Cta") }}</span>
        <AppIcon name="arrowRight" class="h-3.5 w-3.5 rtl:scale-x-[-1]" aria-hidden="true" />
      </RouterLink>
    </section>

    <section class="ui-panel space-y-3 p-4" aria-labelledby="owner-help-support">
      <h3 id="owner-help-support" class="text-sm font-semibold text-white">{{ t("ownerHelp.supportTitle") }}</h3>
      <p class="ui-subtle text-xs leading-relaxed">{{ t("ownerHelp.supportNote") }}</p>
      <div class="flex flex-wrap gap-2">
        <a
          v-if="supportWhatsappUrl"
          :href="supportWhatsappUrl"
          target="_blank"
          rel="noopener"
          class="ui-btn-primary ui-press inline-flex items-center gap-1.5 px-3 py-1.5 text-xs ui-touch-target"
        >{{ t("ownerHelp.supportWhatsappCta") }}</a>
        <RouterLink
          :to="{ name: 'contact' }"
          class="ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3 py-1.5 text-xs ui-touch-target"
        >{{ t("ownerHelp.supportContactCta") }}</RouterLink>
        <RouterLink
          :to="{ name: 'owner-profile', query: { tab: 'billing' } }"
          class="ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3 py-1.5 text-xs ui-touch-target"
        >{{ t("ownerHelp.supportBillingCta") }}</RouterLink>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed } from "vue";
import { RouterLink } from "vue-router";
import AppIcon from "../components/AppIcon.vue";
import { useI18n } from "../composables/useI18n";
import { useTenantStore } from "../stores/tenant";

const { t } = useI18n();
const tenant = useTenantStore();
// Owner-tier meta billing carries the support WhatsApp (staff/public
// redacted server-side); absent = contact/billing links only.
const supportWhatsappUrl = computed(
  () => tenant.meta?.billing?.support_whatsapp_url || "",
);

// Menu-only basics first (the 99 MAD owner's first week): edit a dish or
// price, availability, publish, QR print, WhatsApp number, analytics.
// Full-POS owners see the same basics; their analytics link goes to the
// full analytics page instead of the menu-only summary.
const topics = computed(() => [
  { key: "editDish", icon: "menu", to: { name: "owner-menu-builder", query: { tab: "dishes" } } },
  { key: "availability", icon: "check", to: { name: "owner-menu-builder", query: { tab: "dishes" } } },
  // Publish/QR land on the exact surface that does the job (publish tab /
  // Menu Pro hub QR card), not the generic builder the owner must re-scan.
  { key: "publish", icon: "eye", to: { name: "owner-profile", query: { tab: "publish" } } },
  { key: "qrPrint", icon: "qr", to: { name: "owner-menu-pro" } },
  { key: "whatsapp", icon: "phone", to: { name: "owner-profile" } },
  {
    key: "analytics",
    icon: "chart",
    to: { name: tenant.isMenuOnlyMode ? "owner-menu-analytics" : "owner-analytics" },
  },
]);
</script>
