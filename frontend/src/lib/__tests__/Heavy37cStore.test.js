// Heavy37 C store: P2 owner delivery-pricing editor (24 Dec 2026).
// StepPublish showed fee+minimum only to menu-only owners and an
// "admin manages pricing" note to everyone else, so a P2 store owner
// with their own rider had no editor at all. The editor now shows
// for own/undeclared carriers (all pricing fields, existing i18n
// keys) and the admin note only for platform-carried delivery.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const src = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const step = src("../../onboarding/StepPublish.vue");

describe("Heavy37c owner delivery-pricing editor", () => {
  it("editor is gated on non-platform carrier, not menu-only mode", () => {
    expect(step).toContain("showsOwnerDeliveryPricing");
    expect(step).not.toContain("form.delivery_enabled && isMenuOnlyMode");
    expect(step).toMatch(
      /showsOwnerDeliveryPricing\s*=\s*computed\(\(\)\s*=>\s*form\.delivery_enabled && form\.delivery_provider !== "platform"\)/,
    );
  });

  it("all pricing inputs render with stable ids", () => {
    for (const id of [
      "sp-delivery-fee",
      "sp-delivery-minimum",
      "sp-delivery-base-fee",
      "sp-delivery-per-km",
      "sp-delivery-free-over",
      "sp-delivery-radius",
      "sp-delivery-zone",
    ]) {
      expect(step, id).toContain(`id="${id}"`);
    }
    for (const field of [
      "form.delivery_base_fee",
      "form.delivery_per_km",
      "form.delivery_free_over",
      "form.delivery_radius_km",
      "form.delivery_zone_description",
    ]) {
      expect(step, field).toContain(`v-model`);
      expect(step, field).toContain(field);
    }
  });

  it("admin note only for platform carrier", () => {
    expect(step).toContain(
      "form.delivery_enabled && form.delivery_provider === 'platform'",
    );
    expect(step).toContain("stepPublish.deliveryPricingAdminNote");
  });

  it("pricing keys exist in en/fr/ar (i18n parity surface)", () => {
    for (const rel of [
      "../../i18n/messages-en.js",
      "../../i18n/messages-fr.js",
      "../../i18n/messages-ar.js",
    ]) {
      const text = src(rel);
      for (const key of [
        "deliveryPricingOwnHint",
        "deliveryBaseFee",
        "deliveryPerKm",
        "deliveryFreeOver",
        "deliveryRadiusKm",
        "deliveryZoneDescription",
      ]) {
        expect(text, `${rel} ${key}`).toContain(key);
      }
    }
  });
});
