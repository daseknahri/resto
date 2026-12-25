/**
 * Heavy43 C store: shop vocabulary leaks (heavy42 residuals).
 * WhatsApp/contact/call buttons read "restaurant" for shops on the
 * delivery tracker, driver panel and order-status pages even though
 * every payload carries business_type; the global live bar read
 * kitchen "Preparing" for shop orders. Shop types reuse existing
 * neutral copy (ownerCustomers.whatsappLabel / common.contact /
 * common.call); restaurant/cafe/blank unchanged. Body copy variants
 * (awaitingConfirmationBody/scheduledBody) still need native check.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

import {
  whatsappLabelKey, contactLabelKey, callLabelKey,
} from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");
const SHOPS = ["retail", "grocery", "bakery", "pharmacy", "other"];
const FOOD = ["restaurant", "cafe", "", null, undefined];

describe("Heavy43c shop contact vocabulary", () => {
  it("whatsappLabelKey branches shop vs restaurant", () => {
    for (const bt of SHOPS) {
      expect(whatsappLabelKey(bt, "deliveryTracker.whatsappRestaurant"))
        .toBe("ownerCustomers.whatsappLabel");
    }
    for (const bt of FOOD) {
      expect(whatsappLabelKey(bt, "deliveryTracker.whatsappRestaurant"))
        .toBe("deliveryTracker.whatsappRestaurant");
    }
  });

  it("contact/call label keys branch shop vs restaurant", () => {
    for (const bt of SHOPS) {
      expect(contactLabelKey(bt, "orderStatus.contactRestaurant"))
        .toBe("common.contact");
      expect(callLabelKey(bt)).toBe("common.call");
    }
    for (const bt of FOOD) {
      expect(contactLabelKey(bt, "orderStatus.contactRestaurant"))
        .toBe("orderStatus.contactRestaurant");
      expect(callLabelKey(bt)).toBe("driver.callRestaurant");
    }
  });

  it("surfaces pass business_type through the helpers", () => {
    expect(src("../../components/DeliveryTracker.vue")).toContain(
      "whatsappLabelKey(delivery.business_type, 'deliveryTracker.whatsappRestaurant')");
    const panel = src("../../components/DriverJobActionsPanel.vue");
    expect(panel).toContain("callLabel: t(callLabelKey(props.job.business_type))");
    expect(panel).toContain(
      "whatsappLabelKey(props.job.business_type, 'driver.whatsappRestaurant')");
    const status = src("../../pages/OrderStatus.vue");
    expect(status).toContain(
      "whatsappLabelKey(orderData.business_type, 'orderStatus.whatsappRestaurant')");
    expect(status).toContain(
      "contactLabelKey(orderData.business_type, 'orderStatus.contactRestaurant')");
    expect(src("../../pages/MarketplaceOrderStatus.vue")).toContain(
      "contactLabelKey(order.business_type, 'mktOrderStatus.contactRestaurant')");
  });

  it("global live bar packs shop orders", () => {
    const bar = src("../../components/GlobalLiveStatusBar.vue");
    expect(bar).toContain("customerStatusKey(s, order?.business_type)");
    expect(bar).not.toContain('preparing:        "orderStatus.statusPreparing"');
  });
});
