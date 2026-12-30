<template>
  <div class="space-y-3">
    <!-- Compact toolbar: ONE primary door (the Menu Pro guide)
         + one public preview. The old Modeles / Photo /
         CSV buttons duplicated the guide's import page doors as four equal
         buttons burying the editor (lane A A1, 29 Dec) - deleted, not
         restyled. ONE secondary text link (menu-builder-import) goes
         straight to the import page for EVERY tier: the guide hub has no
         import link and the setup checklist only routes menu-only owners
         there, so without it P2/P3 (and shop/Magic tenants) could not
         reach photo / CSV / template / ZIP / one-item in the UI at all
         (verifier P1 defect, 30 Dec). It is deliberately quieter than
         the guide primary - a text link, not a fourth equal button.
         Preview lives here once as an equal button because the owner checks
         what they just edited; the QR card below keeps its own open-menu
         action as part of the share bundle, not a second toolbar door. -->
    <div class="ui-toolbar-band space-y-2.5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 class="ui-display min-w-0 truncate text-base font-semibold text-white sm:text-lg">{{ activeTabTitle }}</h2>
        <div class="flex flex-wrap items-center gap-2">
          <RouterLink
            :to="{ name: 'owner-menu-pro' }"
            class="ui-btn-primary ui-press ui-touch-target inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
            data-testid="menu-pro-open"
          >
            <AppIcon name="check-circle" class="h-3.5 w-3.5" aria-hidden="true" />
            <span>{{ t("menuPro.openHub") }}</span>
          </RouterLink>
          <RouterLink
            to="/owner/menu-pro/import"
            class="ui-press ui-touch-target inline-flex items-center gap-1.5 px-2 py-1.5 text-xs font-medium text-white/70 underline-offset-2 hover:text-white hover:underline"
            data-testid="menu-builder-import"
          >
            <AppIcon name="upload" class="h-3.5 w-3.5" aria-hidden="true" />
            <span>{{ t("menuProImport.doorsLabel") }}</span>
          </RouterLink>
          <a
            href="/browse"
            target="_blank"
            rel="noopener noreferrer"
            class="ui-btn-outline ui-press ui-touch-target inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
            :aria-label="t('ownerLayout.publicPreview')"
            data-testid="menu-builder-preview"
          >
            <AppIcon name="eye" class="h-3.5 w-3.5" aria-hidden="true" />
            <span>{{ t("ownerLayout.publicPreview") }}</span>
          </a>
        </div>
      </div>
      <nav class="ui-segmented" role="tablist" :aria-label="t('common.sectionsNav')">
        <button
          v-for="tab in tabs"
          :id="'owner-mb-tab-' + tab.key"
          :key="tab.key"
          type="button"
          class="ui-segmented-button flex-1"
          :data-active="activeTab === tab.key"
          role="tab"
          :aria-selected="activeTab === tab.key"
          :aria-controls="'owner-mb-panel-' + tab.key"
          @click="setTab(tab.key)"
        >
          <AppIcon :name="tab.icon" class="me-1.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{{ tab.label }}</span>
          <span v-if="tab.key === 'dishes' && draftDishCount > 0" class="ms-1 inline-flex items-center justify-center rounded-full bg-amber-500/20 px-1.5 py-px text-[10px] font-bold text-amber-300" :aria-label="t('ownerMenuBuilder.draftBadgeLabel', { count: draftDishCount })">{{ draftDishCount }}</span>
        </button>
      </nav>
    </div>

    <!-- Amin 6-step setup checklist on the P1 landing surface (menu-only
         owners never reach OwnerHome, where this card also lives for
         P2/P3). Gated menu-only so P2/P3 builders do not double-fetch
         beside the dashboard card. It stays above the editor: it is the
         first-time owner's one next action, not guidance clutter. -->
    <OwnerDashboardReadiness v-if="tenant.isMenuOnlyMode" />

    <!-- The editor is the daily job: it comes before share/renewal/upgrade
         cards (lane A A1). Those cards keep working below it - QR/share
         for every tier, renewal + upgrade for menu-only - instead of
         pushing dishes ~4 phone screens down on first landing. -->
    <div
      :id="'owner-mb-panel-' + activeTab"
      ref="mbPanelRef"
      role="tabpanel"
      tabindex="-1"
      :aria-labelledby="'owner-mb-tab-' + activeTab"
      class="focus-visible:outline-none"
    >
      <component :is="activeComponent" standalone />
    </div>

    <!-- Public menu QR + link: what a menu-only client prints (door,
         counter, tables) and pastes into Google/Instagram/WhatsApp.
         Same card as the guide hub; here it sits below the editor. -->
    <MenuQrCard />

    <!-- Menu-only renewal proof: scans + WhatsApp orders started (30d). -->
    <MenuOnlyRenewalCard v-if="tenant.isMenuOnlyMode" />

    <!-- P1 -> P2 upgrade prompt: orders in dashboard, delivery, wallet. -->
    <ProductUpgradeCard v-if="tenant.isMenuOnlyMode" />
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import AppIcon from "../components/AppIcon.vue";
import MenuQrCard from "../components/MenuQrCard.vue";
import OwnerDashboardReadiness from "../components/OwnerDashboardReadiness.vue";
import MenuOnlyRenewalCard from "../components/MenuOnlyRenewalCard.vue";
import ProductUpgradeCard from "../components/ProductUpgradeCard.vue";
import { useI18n } from "../composables/useI18n";
import { useVocabulary } from "../composables/useVocabulary";
import { useMenuStore } from "../stores/menu";
import { useTenantStore } from "../stores/tenant";
import StepSuperCategories from "../onboarding/StepSuperCategories.vue";
import StepCategories from "../onboarding/StepCategories.vue";
import StepDishes from "../onboarding/StepDishes.vue";
import OwnerInventory from "../components/OwnerInventory.vue";

// Explicit name so <KeepAlive :exclude> in OwnerLayout reliably skips this page
// (editing surface - keep its data fresh and its cleanup running on unmount).
defineOptions({ name: "OwnerMenuBuilder" });

const route = useRoute();
const router = useRouter();
const { t } = useI18n();
const { itemPlural, groupPlural } = useVocabulary();
const menuStore = useMenuStore();
const tenant = useTenantStore();
const draftDishCount = computed(() =>
  Object.values(menuStore.dishes).flat().filter((d) => !d.is_published).length
);

// Tabs: category/dish labels flex by business_type (shops read
// "Sections"/"Products" - Magic catalogue uses this same builder).
const tabs = computed(() => [
  {
    key: "super-categories",
    label: t("stepSuperCategories.heading"),
    description: t("stepSuperCategories.description"),
    icon: "filter",
    component: StepSuperCategories,
  },
  {
    key: "categories",
    label: groupPlural.value,
    description: t("onboardingWizard.steps.categories.description"),
    icon: "menu",
    component: StepCategories,
  },
  {
    key: "dishes",
    label: itemPlural.value,
    description: t("onboardingWizard.steps.dishes.description"),
    icon: "cart",
    component: StepDishes,
  },
  // Menu-only: inventory/recipes are POS surfaces (backend 403) - hide the tab.
  ...(tenant.isMenuOnlyMode ? [] : [{
    key: "inventory",
    label: t("inventory.tab"),
    description: t("inventory.tab"),
    icon: "chart",
    component: OwnerInventory,
  }]),
]);

const validTabKeys = computed(() => tabs.value.map((tab) => tab.key));
const activeTab = computed(() => {
  const tab = String(route.query.tab || "dishes").toLowerCase();
  return validTabKeys.value.includes(tab) ? tab : "dishes";
});
const activeTabConfig = computed(() => tabs.value.find((tab) => tab.key === activeTab.value) || tabs.value[0]);
const activeComponent = computed(() => activeTabConfig.value.component);
const activeTabTitle = computed(() => activeTabConfig.value.label);

const mbPanelRef = ref(null);
// Move focus to the panel wrapper after each tab switch (WCAG 2.4.3).
watch(activeTab, () => { nextTick(() => mbPanelRef.value?.focus()); });

const setTab = (tab) => {
  if (tab === activeTab.value) return;
  router.replace({ name: "owner-menu-builder", query: { ...route.query, tab } });
};
</script>
