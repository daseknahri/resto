<template>
  <section
    class="ui-panel space-y-3 p-4 sm:p-5"
    data-testid="product-upgrade-card"
    :aria-label="t('ownerMenuBuilder.upgradeTitle')"
  >
    <div class="space-y-1">
      <h3 class="ui-display text-base font-semibold text-white">
        {{ t("ownerMenuBuilder.upgradeTitle") }}
      </h3>
      <p class="text-sm leading-relaxed text-slate-400">
        {{ t("ownerMenuBuilder.upgradeBody") }}
      </p>
    </div>
    <ul class="grid gap-1.5 text-sm text-slate-300 sm:grid-cols-2">
      <li v-for="key in benefits" :key="key" class="flex items-start gap-2">
        <AppIcon name="check" class="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" aria-hidden="true" />
        <span>{{ t(key) }}</span>
      </li>
    </ul>
    <div class="flex flex-wrap gap-2 pt-1">
      <a
        :href="whatsappHref"
        target="_blank"
        rel="noopener noreferrer"
        class="ui-touch-target ui-press inline-flex items-center gap-1.5 rounded-full border border-emerald-500/50 bg-emerald-500/15 px-4 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25"
        data-testid="upgrade-whatsapp"
      >
        <AppIcon name="chat" class="h-3.5 w-3.5" aria-hidden="true" />
        {{ t("ownerMenuBuilder.upgradeCtaWhatsapp") }}
      </a>
      <RouterLink
        :to="{ name: 'owner-profile', query: { tab: 'billing' } }"
        class="ui-touch-target ui-btn-outline ui-press inline-flex items-center gap-1.5 px-4 text-xs font-semibold"
      >
        {{ t("ownerMenuBuilder.upgradeCtaBilling") }}
      </RouterLink>
    </div>
    <p class="text-xs leading-relaxed text-slate-500">
      {{ t("ownerMenuBuilder.upgradeNote") }}
    </p>
  </section>
</template>

<script setup>
// Product 1 -> Product 2 upgrade prompt (19 Dec 2026 ruling). P1 is
// menu-only: orders + reservations land on the owner's WhatsApp and the
// dashboard is the menu builder. P2 adds in-dashboard order management,
// delivery with platform drivers. (Shared wallet is NOT marketed here:
// SHARED_WALLET_ENABLED stays OFF until the e-money license + user go.)
// The upgrade is
// assisted (cash/virement subscription, same support WhatsApp), so the
// CTA opens WhatsApp to support with the restaurant named; the billing
// tab stays the self-serve request path. Menu, QR and account carry
// over unchanged -- upgrading never rebuilds the menu.
import { computed } from "vue";
import AppIcon from "./AppIcon.vue";
import { useI18n } from "../composables/useI18n";
import { SUPPORT_WHATSAPP } from "../lib/brand";
import { toWaPhone } from "../lib/phone";
import { useTenantStore } from "../stores/tenant";

const { t } = useI18n();
const tenant = useTenantStore();
const benefits = [
  "ownerMenuBuilder.upgradeBenefitOrders",
  "ownerMenuBuilder.upgradeBenefitDelivery",
  "ownerMenuBuilder.upgradeBenefitDrivers",
];
const whatsappHref = computed(() => {
  const digits = toWaPhone(SUPPORT_WHATSAPP);
  const text = encodeURIComponent(
    t("ownerMenuBuilder.upgradeWhatsappTemplate", {
      tenant: tenant.meta?.name || tenant.meta?.slug || "",
    })
  );
  return digits ? `https://wa.me/${digits}?text=${text}` : "#";
});
</script>
