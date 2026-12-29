<template>
  <section class="space-y-4 ui-safe-bottom" :aria-label="t('ownerLaunchSuccess.pageRegionLabel')">
    <header
      class="ui-workspace-stage ui-reveal overflow-hidden"
      :class="isPublished ? 'border-emerald-500/30' : 'border-amber-500/30'"
    >
      <div class="relative ui-workspace-grid gap-4">
        <!-- ── Left column: title + stat strip ── -->
        <div class="space-y-4">
          <span class="ui-chip-strong w-fit">{{ t("ownerLaunchSuccess.launch") }}</span>
          <div class="space-y-2">
            <h2
              class="ui-display text-3xl font-semibold leading-tight md:text-4xl"
              :class="isPublished ? 'text-emerald-100' : 'text-amber-100'"
            >
              {{ isPublished ? t("ownerLaunchSuccess.liveTitle") : t("ownerLaunchSuccess.draftTitle") }}
            </h2>
            <p
              class="max-w-2xl text-sm md:text-base"
              :class="isPublished ? 'text-emerald-100/80' : 'text-amber-100/80'"
            >
              {{
                isPublished
                  ? t("ownerLaunchSuccess.liveText")
                  : t("ownerLaunchSuccess.draftText")
              }}
            </p>
          </div>

          <div class="grid gap-3">
            <article
              class="ui-stat-tile ui-reveal"
              :style="{ '--ui-delay': '40ms' }"
            >
              <p class="ui-stat-label">{{ t("ownerLaunchSuccess.publicUrl", { catalog }) }}</p>
              <p class="ui-stat-value truncate text-lg md:text-2xl" dir="ltr" :title="menuHost">{{ menuHost }}</p>
              <p class="ui-stat-note truncate" :title="tenantName">{{ tenantName }}</p>
            </article>
          </div>
        </div>

        <!-- ── Right column: URL card + actions ── -->
        <div class="grid gap-3 self-start">
          <article class="ui-command-deck space-y-3">
            <p class="ui-kicker">{{ t("ownerLaunchSuccess.publicUrl", { catalog }) }}</p>
            <p class="break-all text-sm font-semibold text-white md:text-base" dir="ltr" :title="menuUrl">{{ menuUrl }}</p>
            <div class="grid gap-2 sm:grid-cols-2">
              <button
                class="ui-btn-primary ui-touch-target print-keep w-full justify-center px-4 py-2 text-sm"
                @click="copyMenuUrl"
              >
                {{ t("ownerLaunchSuccess.copyUrl") }}
              </button>
              <a
                :href="menuUrl"
                target="_blank"
                rel="noopener noreferrer"
                class="ui-btn-outline ui-touch-target w-full justify-center px-4 py-2 text-sm"
                :aria-label="t('ownerLaunchSuccess.openMenu', { catalog })"
              >
                {{ t("ownerLaunchSuccess.openMenu", { catalog }) }}
              </a>
            </div>
          </article>
          <article class="ui-action-tile space-y-2">
            <p class="ui-kicker">{{ t("ownerLaunchSuccess.nextActions") }}</p>
            <div class="grid gap-2">
              <RouterLink to="/owner" class="ui-btn-primary ui-touch-target w-full justify-center">
                {{ t("ownerLaunchSuccess.goDashboard") }}
              </RouterLink>
              <RouterLink :to="{ name: 'owner-menu-builder' }" class="ui-btn-outline ui-touch-target w-full justify-center">
                {{ t("ownerLaunchSuccess.editMenu", { catalog }) }}
              </RouterLink>
            </div>
          </article>
        </div>
      </div>
    </header>

    <!-- QR to print/share: the post-publish landing is where a menu-only
         owner looks for it; without this they must hunt the menu builder. -->
    <MenuQrCard v-if="isPublished" />

    <article v-if="isPublished" class="ui-action-tile ui-reveal space-y-3 p-4">
      <p class="ui-kicker">{{ t("ownerLaunchSuccess.testOrderTitle") }}</p>
      <p class="text-sm leading-6 text-slate-300">{{ t("ownerLaunchSuccess.testOrderText") }}</p>
      <a :href="menuUrl" target="_blank" rel="noopener noreferrer" class="ui-btn-primary ui-touch-target inline-flex px-4 py-2 text-sm">
        {{ t("ownerLaunchSuccess.testOrderCta") }}
      </a>
    </article>

    <div class="grid gap-4 xl:grid-cols-[minmax(0,1.1fr),420px]">
      <article
        v-if="isPublished"
        class="ui-spotlight-card ui-reveal space-y-3 p-4"
        :style="{ '--ui-delay': '80ms' }"
      >
        <div class="space-y-1">
          <p class="ui-kicker">{{ t("ownerLaunchSuccess.shareMessageTitle") }}</p>
          <h3 class="text-lg font-semibold text-white">{{ tenantName }}</h3>
        </div>
        <pre
          class="overflow-x-auto whitespace-pre-wrap rounded-2xl border border-slate-800 bg-slate-950/70 p-4 text-xs text-slate-200"
        >{{ shareMessage }}</pre>
        <div class="flex flex-wrap gap-2">
          <button
            class="ui-btn-primary ui-touch-target justify-center px-4 py-2 text-sm"
            @click="copyShareMessage"
          >
            {{ t("ownerLaunchSuccess.copyMessage") }}
          </button>
          <a
            :href="menuUrl"
            target="_blank"
            rel="noopener noreferrer"
            class="ui-btn-outline ui-touch-target justify-center px-4 py-2 text-sm"
            :aria-label="t('ownerLaunchSuccess.openMenu', { catalog })"
          >
            {{ t("ownerLaunchSuccess.openMenu", { catalog }) }}
          </a>
        </div>
      </article>

      <article
        class="ui-action-tile ui-reveal space-y-3 p-4"
        :style="{ '--ui-delay': '100ms' }"
      >
        <p class="ui-kicker">{{ t("ownerLaunchSuccess.nextActions") }}</p>
        <div class="space-y-2 text-sm text-slate-300">
          <div class="ui-admin-subcard">
            <p class="font-semibold text-slate-100">{{ t("ownerLaunchSuccess.goDashboard") }}</p>
            <p class="mt-1 text-xs text-slate-400">{{ t("ownerLaunchSuccess.goDashboardHint") }}</p>
          </div>
          <div class="ui-admin-subcard">
            <p class="font-semibold text-slate-100">{{ t("ownerLaunchSuccess.editMenu", { catalog }) }}</p>
            <p class="mt-1 text-xs text-slate-400">{{ t("ownerLaunchSuccess.editMenuHint") }}</p>
          </div>
          <div v-if="isPublished" class="ui-admin-subcard">
            <p class="font-semibold text-slate-100">{{ t("ownerLaunchSuccess.copyUrl") }}</p>
            <p class="mt-1 text-xs text-slate-400">{{ t("ownerLaunchSuccess.copyUrlHint") }}</p>
          </div>
        </div>
      </article>
    </div>
  </section>
</template>

<script setup>
import { computed } from "vue";
import { useI18n } from "../composables/useI18n";
import { useVocabulary } from "../composables/useVocabulary";
import { useTenantStore } from "../stores/tenant";
import { useToastStore } from "../stores/toast";
import { BRAND_DOMAIN } from "../lib/brand";
import MenuQrCard from "../components/MenuQrCard.vue";

const tenant = useTenantStore();
const toast = useToastStore();
const { t } = useI18n();
const { catalog } = useVocabulary();
const isPublished = computed(() => tenant.meta?.profile?.is_menu_published === true);
const tenantName = computed(() => tenant.meta?.profile?.restaurant_name || tenant.meta?.name || t("ownerLaunchSuccess.defaultRestaurantName"));

// /browse = dishes; /menu is the Infos/lead page — the share message a
// new owner copies must land scanners on food.
const menuUrl = computed(() => (typeof window === "undefined" ? "/browse" : `${window.location.origin}/browse`));
const menuHost = computed(() => {
  try {
    return new URL(menuUrl.value, typeof window === "undefined" ? `https://${BRAND_DOMAIN}` : window.location.origin).host;
  } catch {
    return BRAND_DOMAIN;
  }
});
const shareMessage = computed(() => {
  return t("ownerLaunchSuccess.shareTemplate", { name: tenantName.value, url: menuUrl.value });
});

const copyMenuUrl = async () => {
  try {
    await navigator.clipboard.writeText(menuUrl.value);
    toast.show(t("ownerLaunchSuccess.menuUrlCopied"), "success");
  } catch {
    toast.show(t("ownerLaunchSuccess.copyFailed"), "error");
  }
};

const copyShareMessage = async () => {
  try {
    await navigator.clipboard.writeText(shareMessage.value);
    toast.show(t("ownerLaunchSuccess.shareCopied"), "success");
  } catch {
    toast.show(t("ownerLaunchSuccess.copyFailed"), "error");
  }
};
</script>
