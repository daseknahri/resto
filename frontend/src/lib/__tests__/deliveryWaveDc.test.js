import { describe, it, expect, beforeEach } from "vitest";
import {
  offerFeeRows, offerPaymentType, dropoffDetailLines,
  driverInitials, guestTrackingUrl,
} from "../deliveryWaveDc";
import {
  navigationUrl, getNavApp, setNavApp,
  getLowBandwidth, setLowBandwidth, lowBandwidthPollMs,
  getDriverLang, setDriverLang,
} from "../driverPrefs";

describe("deliveryWaveDc offer card", () => {
  it("fee rows from fee_breakdown + tip, tip omitted at zero", () => {
    const job = {
      fee_breakdown: { delivery_fee: "20.00", driver_payout: "14.00", platform_cut: "6.00" },
      tip_amount: "10.00",
    };
    expect(offerFeeRows(job)).toEqual([
      { key: "feeDelivery", amount: 20 },
      { key: "feeTip", amount: 10 },
      { key: "feePlatformCut", amount: 6 },
      { key: "feeYourPayout", amount: 14 },
    ]);
    expect(offerFeeRows({ ...job, tip_amount: "0.00" }).map((r) => r.key))
      .not.toContain("feeTip");
    expect(offerFeeRows(null)).toEqual([]);
  });

  it("payment type prefers explicit payment_type", () => {
    expect(offerPaymentType({ payment_type: "cash" })).toBe("cash");
    expect(offerPaymentType({ collect_cash: true })).toBe("cash");
    expect(offerPaymentType({ order_total: "100" })).toBe("prepaid");
    expect(offerPaymentType({})).toBeNull();
  });

  it("dropoff detail lines from job snapshot or order summary", () => {
    expect(dropoffDetailLines({
      dropoff_quarter: "Hay Mohammadi", dropoff_landmark: "Pharmacie",
      delivery_floor: "3", customer_note: "Call me",
    })).toEqual([
      { key: "quarterLabel", value: "Hay Mohammadi" },
      { key: "landmarkLabel", value: "Pharmacie" },
      { key: "floorLabel", value: "3" },
      { key: "customerNoteLabel", value: "Call me" },
    ]);
    expect(dropoffDetailLines({})).toEqual([]);
  });

  it("initials + guest link", () => {
    expect(driverInitials("Youssef Amrani")).toBe("YA");
    expect(driverInitials("")).toBe("?");
    expect(guestTrackingUrl(
      { guest_tracking_token: "tok", order_number: "ORD-1", restaurant_slug: "chez" },
      "https://x.test",
    )).toBe("https://x.test/orders/ORD-1?restaurant=chez&t=tok");
    expect(guestTrackingUrl({ order_number: "ORD-1" }, "https://x.test")).toBe("");
  });
});

describe("driverPrefs", () => {
  beforeEach(() => localStorage.clear());

  it("navigation urls: google default, waze remembered, coords win", () => {
    expect(getNavApp()).toBe("google");
    expect(navigationUrl("google", 33.6, -7.6, "Rue B"))
      .toBe("https://www.google.com/maps/dir/?api=1&destination=33.6,-7.6");
    expect(navigationUrl("waze", 33.6, -7.6, "Rue B"))
      .toBe("https://waze.com/ul?ll=33.6,-7.6&navigate=yes");
    expect(navigationUrl("waze", null, null, "Rue B, Casa"))
      .toBe("https://waze.com/ul?q=Rue%20B%2C%20Casa&navigate=yes");
    setNavApp("waze");
    expect(getNavApp()).toBe("waze");
    setNavApp("bogus");
    expect(getNavApp()).toBe("google");
  });

  it("low-bandwidth persistence + poll stretch", () => {
    expect(getLowBandwidth()).toBe(false);
    setLowBandwidth(true);
    expect(getLowBandwidth()).toBe(true);
    expect(lowBandwidthPollMs(5000, { active: true })).toBe(15000);
    expect(lowBandwidthPollMs(15000, { active: false })).toBe(60000);
    expect(lowBandwidthPollMs(60000, { active: false })).toBe(240000);
  });

  it("driver language persistence", () => {
    expect(getDriverLang()).toBe("");
    setDriverLang("ary");
    expect(getDriverLang()).toBe("ary");
  });
});
