import { describe, expect, it } from "vitest";
import { BLOG_ARTICLES, BLOG_CATEGORIES, blogArticleBySlug } from "../blogContent";
import { BRAND, DRIVER_BRAND_NAME, PLATFORM_NAME, VERTICAL_NAME } from "../brand";

describe("Kepoli brand architecture", () => {
  it("Kepoli is the only brand; driver is Rihla by Kepoli (19 Dec 2026)", () => {
    expect(PLATFORM_NAME).toBe("Kepoli");
    expect(VERTICAL_NAME).toBe("Kepoli");
    expect(BRAND.platform.name).toBe("Kepoli");
    expect(BRAND.verticals.restaurant.name).toBe("Kepoli");
    expect(DRIVER_BRAND_NAME).toBe("Rihla by Kepoli");
    expect(BRAND.driver.name).toBe("Rihla by Kepoli");
  });
});

describe("Kepoli blog content", () => {
  it("has at least 6 original articles with unique slugs and categories", () => {
    expect(BLOG_ARTICLES.length).toBeGreaterThanOrEqual(6);
    const slugs = BLOG_ARTICLES.map((a) => a.slug);
    expect(new Set(slugs).size).toBe(slugs.length);
    const cats = new Set(BLOG_CATEGORIES.map((c) => c.slug));
    for (const a of BLOG_ARTICLES) {
      expect(cats.has(a.category)).toBe(true);
      expect(a.title.length).toBeGreaterThan(10);
      expect(a.excerpt.length).toBeGreaterThan(40);
      expect(a.sections.length).toBeGreaterThanOrEqual(2);
      const words = a.sections
        .flatMap((s) => s.paragraphs)
        .join(" ")
        .split(/\s+/).length;
      expect(words).toBeGreaterThan(150);
    }
  });

  it("resolves by slug and returns null for unknown", () => {
    expect(blogArticleBySlug(BLOG_ARTICLES[0].slug)?.slug).toBe(BLOG_ARTICLES[0].slug);
    expect(blogArticleBySlug("nope")).toBeNull();
  });
});
