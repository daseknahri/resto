<template>
  <div class="ui-page-shell">
    <article v-if="article" class="mx-auto max-w-3xl space-y-6 py-6 md:py-8">
      <RouterLink :to="{ name: 'blog' }" class="ui-top-link text-sm">{{ t("blog.backToBlog") }}</RouterLink>
      <header class="space-y-3">
        <p class="ui-kicker">{{ categoryLabel(article.category) }}</p>
        <h1 class="ui-display text-3xl font-semibold leading-tight text-white md:text-4xl">{{ article.title }}</h1>
        <p class="ui-subtle leading-7">{{ article.excerpt }}</p>
        <p class="text-xs text-slate-500">
          {{ t("blog.byAuthor", { author: article.author }) }} · {{ article.publishedAt }} ·
          {{ t("blog.minutes", { count: article.readingMinutes }) }}
        </p>
      </header>
      <section v-for="section in article.sections" :key="section.heading" class="space-y-3">
        <h2 class="ui-display text-xl font-semibold text-white">{{ section.heading }}</h2>
        <p v-for="(para, i) in section.paragraphs" :key="i" class="leading-7 text-slate-200">{{ para }}</p>
      </section>
      <aside class="ui-command-deck space-y-3 p-5">
        <h2 class="ui-display text-lg font-semibold text-white">{{ t("blog.ctaTitle") }}</h2>
        <p class="text-sm leading-6 text-slate-300">{{ t("blog.ctaBody", { days: trialDays }) }}</p>
        <div class="flex flex-wrap gap-2">
          <RouterLink :to="{ name: 'signup' }" class="ui-btn-primary ui-touch-target inline-flex px-4 py-2 text-sm">{{ t("blog.ctaSignup", { days: trialDays }) }}</RouterLink>
          <RouterLink :to="{ name: 'business' }" class="ui-btn-outline ui-touch-target inline-flex px-4 py-2 text-sm">{{ t("blog.ctaBusiness") }}</RouterLink>
        </div>
      </aside>
      <footer class="space-y-3 border-t border-slate-800 pt-5">
        <h2 class="ui-display text-lg font-semibold text-white">{{ t("blog.moreArticles") }}</h2>
        <ul class="space-y-2 text-sm">
          <li v-for="other in others" :key="other.slug">
            <RouterLink :to="{ name: 'blog-article', params: { slug: other.slug } }" class="ui-top-link">
              {{ other.title }}
            </RouterLink>
          </li>
        </ul>
      </footer>
    </article>
    <section v-else class="space-y-4 py-10 text-center">
      <p class="text-slate-300">{{ t("blog.notFound") }}</p>
      <RouterLink :to="{ name: 'blog' }" class="ui-btn-primary inline-flex px-5 py-2 text-sm">
        {{ t("blog.backToBlog") }}
      </RouterLink>
    </section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { useI18n } from "../composables/useI18n";
import { BLOG_ARTICLES, blogArticleBySlug, blogCategoryLabel } from "../lib/blogContent";
import { PLATFORM_NAME } from "../lib/brand";
import { fetchPlanPricing, trialDaysFromPricing } from "../lib/pricing";

const route = useRoute();
const { t } = useI18n();
const article = computed(() => blogArticleBySlug(String(route.params.slug || "")));
const others = computed(() =>
  BLOG_ARTICLES.filter((a) => a.slug !== article.value?.slug).slice(0, 3),
);
const categoryLabel = (slug) => blogCategoryLabel(slug);
// Heavy24 D: CTA trial length from public plans, never hardcoded 14.
const livePricing = ref({});
const trialDays = computed(() => trialDaysFromPricing(livePricing.value));

// Article meta/OG/schema for crawlers + AdSense review. No ad code here:
// ads only after Kepoli's own AdSense approval (see docs checklist).
const applyMeta = () => {
  if (typeof document === "undefined" || !article.value) return;
  const a = article.value;
  document.title = `${a.title} — ${PLATFORM_NAME}`;
  const setMeta = (attr, key, value) => {
    let node = document.head.querySelector(`meta[${attr}="${key}"]`);
    if (!node) {
      node = document.createElement("meta");
      node.setAttribute(attr, key);
      document.head.appendChild(node);
    }
    node.setAttribute("content", value);
  };
  setMeta("name", "description", a.excerpt);
  setMeta("property", "og:type", "article");
  setMeta("property", "og:site_name", PLATFORM_NAME);
  setMeta("property", "og:title", a.title);
  setMeta("property", "og:description", a.excerpt);
  let script = document.getElementById("kepoli-article-schema");
  if (!script) {
    script = document.createElement("script");
    script.id = "kepoli-article-schema";
    script.type = "application/ld+json";
    document.head.appendChild(script);
  }
  script.textContent = JSON.stringify({
    "@context": "https://schema.org",
    "@type": "Article",
    headline: a.title,
    description: a.excerpt,
    author: { "@type": "Organization", name: a.author },
    publisher: { "@type": "Organization", name: PLATFORM_NAME },
    datePublished: a.publishedAt,
    articleSection: categoryLabel(a.category),
    inLanguage: "fr",
  });
};
onMounted(async () => {
  applyMeta();
  livePricing.value = await fetchPlanPricing();
});
watch(article, applyMeta);
onBeforeUnmount(() => {
  document.getElementById("kepoli-article-schema")?.remove();
});
</script>
