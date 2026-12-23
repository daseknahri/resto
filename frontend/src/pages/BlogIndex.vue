<template>
  <div class="ui-page-shell">
    <section class="space-y-6 py-6 md:py-8">
      <header class="space-y-2">
        <span class="ui-chip-strong w-fit">{{ t("blog.kicker") }}</span>
        <h1 class="ui-display text-3xl font-semibold text-white md:text-4xl">{{ t("blog.title") }}</h1>
        <p class="ui-subtle max-w-2xl leading-7">{{ t("blog.subtitle") }}</p>
      </header>

      <nav class="flex flex-wrap gap-2" :aria-label="t('blog.allCategories')">
        <button
          type="button"
          class="ui-pill-nav"
          :data-active="activeCategory === ''"
          @click="activeCategory = ''"
        >
          {{ t("blog.allCategories") }}
        </button>
        <button
          v-for="cat in categories"
          :key="cat.slug"
          type="button"
          class="ui-pill-nav"
          :data-active="activeCategory === cat.slug"
          @click="activeCategory = cat.slug"
        >
          {{ cat.label }}
        </button>
      </nav>

      <div class="grid gap-4 md:grid-cols-2">
        <article v-for="article in visible" :key="article.slug" class="ui-panel-soft space-y-3 p-5">
          <p class="ui-kicker">{{ categoryLabel(article.category) }}</p>
          <h2 class="ui-display text-xl font-semibold text-white">
            <RouterLink :to="{ name: 'blog-article', params: { slug: article.slug } }" class="hover:underline">
              {{ article.title }}
            </RouterLink>
          </h2>
          <p class="text-sm leading-6 text-slate-300">{{ article.excerpt }}</p>
          <p class="text-xs text-slate-500">
            {{ t("blog.byAuthor", { author: article.author }) }} · {{ article.publishedAt }} ·
            {{ t("blog.minutes", { count: article.readingMinutes }) }}
          </p>
          <RouterLink
            :to="{ name: 'blog-article', params: { slug: article.slug } }"
            class="ui-top-link inline-flex text-sm font-semibold"
          >
            {{ t("blog.readArticle") }}
          </RouterLink>
        </article>
      </div>
      <aside class="ui-command-deck space-y-3 p-5">
        <h2 class="ui-display text-lg font-semibold text-white">{{ t("blog.ctaTitle") }}</h2>
        <p class="text-sm leading-6 text-slate-300">{{ t("blog.ctaBody", { days: trialDays }) }}</p>
        <div class="flex flex-wrap gap-2">
          <RouterLink :to="{ name: 'signup' }" class="ui-btn-primary ui-touch-target inline-flex px-4 py-2 text-sm">{{ t("blog.ctaSignup", { days: trialDays }) }}</RouterLink>
          <RouterLink :to="{ name: 'business' }" class="ui-btn-outline ui-touch-target inline-flex px-4 py-2 text-sm">{{ t("blog.ctaBusiness") }}</RouterLink>
        </div>
      </aside>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { useI18n } from "../composables/useI18n";
import { BLOG_ARTICLES, BLOG_CATEGORIES, blogCategoryLabel } from "../lib/blogContent";
import { fetchPlanPricing, trialDaysFromPricing } from "../lib/pricing";

const { t } = useI18n();
// Heavy24 D: CTA trial length from public plans, never hardcoded 14.
const livePricing = ref({});
const trialDays = computed(() => trialDaysFromPricing(livePricing.value));
onMounted(async () => { livePricing.value = await fetchPlanPricing(); });
const categories = BLOG_CATEGORIES;
const activeCategory = ref("");
const visible = computed(() =>
  activeCategory.value
    ? BLOG_ARTICLES.filter((a) => a.category === activeCategory.value)
    : BLOG_ARTICLES,
);
const categoryLabel = (slug) => blogCategoryLabel(slug);
</script>
