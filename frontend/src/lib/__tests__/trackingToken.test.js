import { describe, it, expect, beforeEach } from "vitest";
import {
  storeTrackingToken,
  readTrackingToken,
  trackingQuery,
} from "../trackingToken";

describe("trackingToken (audit A1 guest tracking credential)", () => {
  beforeEach(() => localStorage.clear());

  it("stores and reads back per order number", () => {
    storeTrackingToken("ORD-1", "tok-1");
    storeTrackingToken("ORD-2", "tok-2");
    expect(readTrackingToken("ORD-1")).toBe("tok-1");
    expect(readTrackingToken("ORD-2")).toBe("tok-2");
    expect(readTrackingToken("ORD-3")).toBe("");
  });

  it("ignores empty order/token", () => {
    storeTrackingToken("", "tok");
    storeTrackingToken("ORD-1", "");
    expect(readTrackingToken("ORD-1")).toBe("");
    expect(readTrackingToken("")).toBe("");
  });

  it("trackingQuery prefers the explicit token, falls back to stored", () => {
    storeTrackingToken("ORD-1", "stored");
    expect(trackingQuery("ORD-1", "fresh")).toEqual({ t: "fresh" });
    expect(trackingQuery("ORD-1")).toEqual({ t: "stored" });
    expect(trackingQuery("ORD-9")).toEqual({});
  });
});
