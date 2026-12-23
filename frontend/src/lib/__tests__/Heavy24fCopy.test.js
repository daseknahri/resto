// Heavy24 track F (23 Dec 2026) — Darija/AR/FR copy audit guards.
// Proven leaks: landing/blog hardcoded "14 days" trial + 99/249 prices
// (TRIAL_DAYS/Plan rows are server truth), restaurant wording on
// shop-visible surfaces (tenant-not-found, router guard, apiClient
// errors, landing journey/plans, blog CTA, owner help), AR signup
// title mistranslation, signup backend English detail shown raw.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import en from "../../i18n/messages-en.js";
import fr from "../../i18n/messages-fr.js";
import ar from "../../i18n/messages-ar.js";
import ary from "../../i18n/messages-ary.js";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const get = (obj, path) => path.split(".").reduce((o, k) => o?.[k], obj);

describe("heavy24f landing trial/pricing truth", () => {
  it("home journey trial copy is parameterised, no hardcoded 14/99/249", () => {
    for (const loc of [en, fr, ar]) {
      expect(get(loc, "home.journeyStep2Title")).toContain("{days}");
      expect(get(loc, "home.journeyCta")).toContain("{days}");
      expect(get(loc, "home.journeyStep2Text")).not.toMatch(/14|99|249/);
    }
    const home = read("pages/Home.vue");
    expect(home).toContain('t("home.journeyStep2Title", { days: trialDays.value })');
    expect(home).toContain('t("home.journeyCta", { days: trialDays })');
  });

  it("blog CTA carries no hardcoded trial length or restaurant-only pitch", () => {
    for (const loc of [en, fr, ar]) {
      expect(get(loc, "blog.ctaBody")).not.toMatch(/14/);
      expect(get(loc, "blog.ctaSignup")).not.toMatch(/14/);
    }
    expect(en.blog.ctaTitle.toLowerCase()).not.toContain("restaurant");
    expect(fr.blog.ctaTitle.toLowerCase()).not.toContain("restaurant");
    expect(ar.blog.ctaTitle).not.toContain("مطعم");
  });
});

describe("heavy24f shop-visible copy is business-neutral", () => {
  const neutralKeys = [
    "tenantStore.notFoundTitle",
    "tenantStore.notFoundText",
    "tenantStore.notFoundCta",
    "router.ownerRequired",
    "apiClient.contactMissing",
    "apiClient.deliveryUnavailable",
    "apiClient.noTenant",
    "apiClient.notConfigured",
    "apiClient.restaurantClosed",
    "apiClient.publishNeedsContent",
    "home.journeyStep1Text",
    "home.journeyStep3Title",
    "home.plans.basic.description",
    "home.plans.growth.description",
    "leadCapture.title",
    "leadCapture.ownerName",
    "ownerHelp.supportNote",
    "privacyPolicy.p2",
  ];
  it("en/fr carry no restaurant/dish wording on neutral keys", () => {
    for (const key of neutralKeys) {
      expect(get(en, key), key).not.toMatch(/\b(restaurant|dish|dishes)\b/i);
      expect(get(fr, key), key).not.toMatch(/\b(restaurant|plat|plats)\b/i);
    }
  });
  it("ar carries no restaurant/dish wording on neutral keys", () => {
    for (const key of neutralKeys) {
      expect(get(ar, key), key).not.toMatch(/مطعم|طبق|أطباق/);
    }
  });
  it("ary owner-help support note is business-neutral too", () => {
    expect(get(ary, "ownerHelp.supportNote")).not.toContain("المطعم");
  });
  it("ar signup title is not the old order-your-menu mistranslation", () => {
    expect(ar.leadCapture.title).not.toContain("اطلب قائمتك");
  });
});

describe("heavy24f signup backend errors are localised", () => {
  it("signup error-code keys exist in en/fr/ar", () => {
    for (const code of [
      "errorPlanUnavailable",
      "errorEmailExists",
      "errorPhoneExists",
      "errorSlugTaken",
      "errorRateLimited",
      "errorCaptchaFailed",
      "errorTenantCanceled",
      "errorProvisioningFailed",
    ]) {
      for (const loc of [en, fr, ar]) {
        expect(get(loc, `signup.${code}`), code).toBeTruthy();
      }
    }
  });
  it("LeadCapture maps backend code instead of showing raw English detail", () => {
    const src = read("pages/LeadCapture.vue");
    expect(src).toContain("SIGNUP_ERROR_KEYS");
    expect(src).not.toContain("submitError.value = data.detail");
  });
});
