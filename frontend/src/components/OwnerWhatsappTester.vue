<template>
  <!-- WhatsApp tester (next141 C, gap hunt P1-3): the owner proves the
       number that receives every order and sees the exact message a
       customer sends, before the first real order depends on it. -->
  <section class="ui-toolbar-band space-y-2 p-4 sm:p-5" aria-labelledby="wa-test-heading">
    <h3 id="wa-test-heading" class="text-base font-semibold text-white">
      {{ t("menuPro.waTestTitle") }}
    </h3>
    <p class="max-w-2xl text-sm leading-relaxed text-slate-400">
      {{ t("menuPro.waTestBody") }}
    </p>
    <template v-if="digits">
      <p class="text-sm text-slate-300">
        {{ t("menuPro.waTestNumber", { number: `+${digits}` }) }}
      </p>
      <div class="max-w-md rounded-2xl rounded-ss-sm bg-emerald-900/40 px-3 py-2 text-sm text-emerald-50">
        <p class="text-[11px] uppercase tracking-wide text-emerald-300/80">
          {{ t("menuPro.waTestPreviewLabel") }}
        </p>
        <p data-test="wa-test-message">{{ message }}</p>
      </div>
      <a
        data-test="wa-test-cta"
        class="ui-btn-outline ui-press inline-flex"
        :href="href"
        target="_blank"
        rel="noopener noreferrer"
      >
        {{ t("menuPro.waTestCta") }}
      </a>
    </template>
    <template v-else>
      <p data-test="wa-test-missing" class="text-sm font-medium text-amber-300">
        {{ t("menuPro.waTestMissing") }}
      </p>
      <RouterLink class="ui-btn-outline ui-press inline-flex" :to="{ name: 'owner-profile' }">
        {{ t("menuPro.waTestFixCta") }}
      </RouterLink>
    </template>
  </section>
</template>

<script setup>
import { computed } from "vue";
import { useI18n } from "../composables/useI18n";
import { toWaPhone } from "../lib/phone";
import { useTenantStore } from "../stores/tenant";

const { t } = useI18n();
const tenant = useTenantStore();

const profile = computed(() => tenant.meta?.profile || {});
// Same resolution order as the customer reservation door: the explicit
// WhatsApp number first, the shop phone only as a fallback. toWaPhone
// refuses to guess, so an unresolvable number shows the fix door
// instead of a dead wa.me link.
const digits = computed(
  () => toWaPhone(profile.value.whatsapp || "") || toWaPhone(profile.value.phone || ""),
);
const tenantName = computed(() => tenant.meta?.name || "");
const message = computed(() => t("menuPro.waTestMessage", { name: tenantName.value }));
const href = computed(
  () => `https://wa.me/${digits.value}?text=${encodeURIComponent(message.value)}`,
);
</script>
