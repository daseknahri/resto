/**
 * next147-A1 tier-matrix proof, frontend half (1 Jan 2027) -- proof only.
 *
 * Router blocked-route sets + OwnerLayout doors per tier, source-scanned
 * (no app boot). Backend half:
 * backend/tests/test_next147_a1_tier_matrix.py (all cells green there,
 * incl. P2 staff-manage API bucket and P2 staff confirm permission).
 *
 * Exactly 2 cells are RED on current truth and marked it.fails
 * (expected-fail: recount stays green; when A2 fixes a cell the
 * assertion starts passing and it.fails turns the suite red, forcing
 * the marker to be flipped to a normal it). Opening the doors is
 * next147-A2, gated on jyoti YES -- not built here.
 *
 * RED cell 1: P2 staff-manage FE door (router blocks owner-staff on
 *   P2, OwnerLayout hides the staff link on P2) vs BE p2 bucket.
 * RED cell 2: P2 staff confirm surface (tenant staff confined to the
 *   waiter app, which P2 blocks; no owner-orders confirm exception
 *   for canManageOrders staff) -- invited P2 confirmer reaches nothing.
 * A2: flip both it.fails to it, adapting cell 2's scan to the exact
 * exception shape you ship; keep P1 blocks and P2 tables/kitchen/
 * z-report/waiter/chat blocks exactly as asserted green below.
 */
import { describe, it, expect } from "vitest";

import routerSrc from "../index.js?raw";
import ownerLayoutSrc from "../../layouts/OwnerLayout.vue?raw";

function blockedRoutes(setName) {
  const match = routerSrc.match(
    new RegExp(`${setName} = new Set\\(\\[([\\s\\S]*?)\\]\\)`),
  );
  expect(match, `${setName} not found in router source`).toBeTruthy();
  return new Set([...match[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]));
}

const p1Blocked = blockedRoutes("MENU_ONLY_BLOCKED_ROUTES");
const p2Blocked = blockedRoutes("ONLINE_ORDERING_BLOCKED_ROUTES");

function layoutLineFor(routeName) {
  const line = ownerLayoutSrc
    .split("\n")
    .find((l) => l.includes(`name: '${routeName}'`));
  expect(line, `OwnerLayout link for ${routeName} not found`).toBeTruthy();
  return line;
}

describe("next147-A1 tier matrix (FE doors)", () => {
  it("P1 menu-only: POS/orders/staff doors blocked, menu never walled", () => {
    for (const name of [
      "owner-orders", "owner-staff", "owner-tables", "owner-kitchen",
      "owner-z-report", "owner-wallet", "waiter", "waiter-join",
    ]) {
      expect(p1Blocked.has(name), `P1 must block ${name}`).toBe(true);
    }
    for (const name of [
      "owner-home", "owner-menu-builder", "owner-menu-pro", "owner-profile",
    ]) {
      expect(p1Blocked.has(name), `P1 must not wall ${name}`).toBe(false);
    }
  });

  it("P2 online ordering: POS doors blocked, orders/menu open", () => {
    for (const name of [
      "owner-tables", "owner-kitchen", "owner-z-report",
      "waiter", "waiter-join",
    ]) {
      expect(p2Blocked.has(name), `P2 must block ${name}`).toBe(true);
    }
    for (const name of [
      "owner-home", "owner-menu-builder", "owner-menu-pro",
      "owner-orders", "owner-reservations", "owner-customers",
    ]) {
      expect(p2Blocked.has(name), `P2 must not block ${name}`).toBe(false);
    }
  });

  it("P3 staff surface exists: kitchen exception for tenant staff", () => {
    expect(routerSrc).toMatch(
      /isTenantStaff && to\.name === "owner-kitchen" && session\.canKitchen/,
    );
  });

  it("OwnerLayout P2-hidden doors that must stay hidden: z-report, staff chat", () => {
    expect(layoutLineFor("owner-z-report")).toContain("!tenant.isOnlineOrdering");
    const chatLine = ownerLayoutSrc
      .split("\n")
      .find((l) => l.includes("<OwnerStaffChat"));
    expect(chatLine, "OwnerStaffChat mount not found").toBeTruthy();
    expect(chatLine).toContain("!tenant.isOnlineOrdering");
  });

  // RED cell 1 (expected-fail until A2 on jyoti YES): P2 owner must
  // reach staff invite/manage in the FE, matching the BE p2 bucket
  // for /api/owner/staff/. Today both the router and the layout hide it.
  it.fails("RED cell 1: P2 staff-manage FE door open (router + layout)", () => {
    expect(p2Blocked.has("owner-staff")).toBe(false);
    expect(layoutLineFor("owner-staff")).not.toContain("isOnlineOrdering");
  });

  // RED cell 2 (expected-fail until A2 on jyoti YES): P2 tenant staff
  // with manage_orders must land on the owner-orders confirm surface
  // (BE _can_manage_orders already accepts them). Today staff are
  // confined to the waiter app, which P2 blocks -- a dead end.
  it.fails("RED cell 2: P2 staff confirm surface (canManageOrders exception)", () => {
    expect(routerSrc).toMatch(
      /isTenantStaff[\s\S]{0,240}canManageOrders[\s\S]{0,240}owner-orders/,
    );
  });
});
