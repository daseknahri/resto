// Heavy30-D security/privacy (24 Dec 2026) — owner PII and guest
// tracking bearer tokens persisted in localStorage after sign-out on
// a shared device: owner.* staleCache entries (reservations with
// guest phone/email, staff list, ratings, tables/QR, billing) were
// never cleared by session.signOut(), and trackingToken:* entries
// survived customer logout. Public menu/meta caches must survive.
import { describe, expect, it, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { clearPrivateCaches } from "../staleCache.js";
import {
  clearTrackingTokens,
  readTrackingToken,
  storeTrackingToken,
} from "../trackingToken.js";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

describe("heavy30d private cache purge", () => {
  beforeEach(() => localStorage.clear());

  it("clearPrivateCaches removes owner.* entries, keeps public ones", () => {
    localStorage.setItem(
      "resto.cache:chez.example.com:en:owner.reservations",
      JSON.stringify({ ts: 1, data: [{ guest_phone: "+212600029110" }] }),
    );
    localStorage.setItem(
      "resto.cache:chez.example.com:fr:owner.staff",
      JSON.stringify({ ts: 1, data: [{ email: "staff@example.com" }] }),
    );
    localStorage.setItem(
      "resto.cache:chez.example.com:en:owner.insights.7d",
      JSON.stringify({ ts: 1, data: { revenue: 123 } }),
    );
    localStorage.setItem(
      "resto.cache:chez.example.com:en:meta",
      JSON.stringify({ ts: 1, data: { name: "Chez Hassan" } }),
    );
    localStorage.setItem(
      "resto.cache:chez.example.com:en:menu.categories",
      JSON.stringify({ ts: 1, data: [] }),
    );
    localStorage.setItem("resto.locale", "en");

    clearPrivateCaches();

    expect(
      localStorage.getItem("resto.cache:chez.example.com:en:owner.reservations"),
    ).toBeNull();
    expect(
      localStorage.getItem("resto.cache:chez.example.com:fr:owner.staff"),
    ).toBeNull();
    expect(
      localStorage.getItem("resto.cache:chez.example.com:en:owner.insights.7d"),
    ).toBeNull();
    expect(
      localStorage.getItem("resto.cache:chez.example.com:en:meta"),
    ).not.toBeNull();
    expect(
      localStorage.getItem("resto.cache:chez.example.com:en:menu.categories"),
    ).not.toBeNull();
    expect(localStorage.getItem("resto.locale")).toBe("en");
  });

  it("clearTrackingTokens removes every tracking bearer token only", () => {
    storeTrackingToken("ORD-1", "tok-1");
    storeTrackingToken("ORD-2", "tok-2");
    localStorage.setItem("resto.locale", "fr");

    clearTrackingTokens();

    expect(readTrackingToken("ORD-1")).toBe("");
    expect(readTrackingToken("ORD-2")).toBe("");
    expect(localStorage.getItem("resto.locale")).toBe("fr");
  });

  it("sign-out paths purge private local data", () => {
    expect(read("stores/session.js")).toContain("clearPrivateCaches");
    expect(read("stores/customer.js")).toContain("clearTrackingTokens");
  });
});
