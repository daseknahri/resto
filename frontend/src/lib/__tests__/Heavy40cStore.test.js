// Heavy40 C store (25 Dec 2026): customer shop vocabulary.
// OrderStatus / FindMyOrder / MarketplaceOrderStatus read
// "Preparing" for shops; payloads now carry business_type and the
// FE reuses the existing ownerOrders.statusPacking key (en/fr/ar,
// ary falls back to FR) -- no new copy invented.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { customerStatusKey } from "../orderStatusMeta";

const src = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const orderStatus = src("../../pages/OrderStatus.vue");
const findMyOrder = src("../../pages/FindMyOrder.vue");
const mktStatus = src("../../pages/MarketplaceOrderStatus.vue");

describe("Heavy40c customer status vocab", () => {
  it("shop preparing reads packing, restaurant/cafe/blank unchanged", () => {
    for (const bt of ["retail", "grocery", "bakery", "pharmacy", "other"]) {
      expect(customerStatusKey("preparing", bt))
        .toBe("ownerOrders.statusPacking");
    }
    for (const bt of ["restaurant", "cafe", "", null, undefined]) {
      expect(customerStatusKey("preparing", bt))
        .toBe("orderStatus.statusPreparing");
    }
    // Other statuses keep their customer keys for every type.
    expect(customerStatusKey("ready", "retail"))
      .toBe("orderStatus.statusReady");
    expect(customerStatusKey("pending", "pharmacy"))
      .toBe("orderStatus.statusPending");
    expect(customerStatusKey("mystery", "retail"))
      .toBe("orderStatus.statusPending");
  });

  it("OrderStatus wires business_type into steps, pill and hint", () => {
    expect(orderStatus).toContain(
      "customerStatusKey(\"preparing\", orderData.value?.business_type)");
    expect(orderStatus).toContain(
      "customerStatusKey(s, orderData.value?.business_type)");
    // Shop hint reuses deliveryVocab preparingStore/Pharmacy.
    expect(orderStatus).toContain(
      "pickupLabelKey(orderData.value?.business_type, \"preparing\")");
  });

  it("FindMyOrder labels each row by its business_type", () => {
    expect(findMyOrder).toContain("statusLabel(order)");
    expect(findMyOrder).toContain(
      "customerStatusKey(order.status, order.business_type)");
    // Ready delivery row must not read "Ready for pickup".
    expect(findMyOrder).toContain("orderStatus.stepReadyDispatch");
  });

  it("MarketplaceOrderStatus preparing step reads packing for shops", () => {
    expect(mktStatus).toContain(
      "customerStatusKey(\"preparing\", order.value?.business_type)");
  });
});
