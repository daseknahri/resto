/**
 * Unit tests for WaiterFloorTileGrid — the floor table-tile grid extracted from
 * WaiterPage.vue's floor view (RISK FE-2). It renders the tappable tiles and
 * emits `toggle(tile)`; the floor data, the expanded-tile state and the actions
 * stay in the parent (tiles + expandedKey + display helpers passed as props).
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k),
  }),
}));

import WaiterFloorTileGrid from "../WaiterFloorTileGrid.vue";

const tile = (overrides = {}) => ({
  tableKey: "t1",
  tableLabel: "Table 1",
  tableStatus: "occupied",
  tableCapacity: 4,
  orders: [{ status: "preparing", currency: "MAD" }],
  totalOutstanding: "120",
  longestElapsedLabel: "18m",
  longestElapsedClass: "text-amber-300",
  ...overrides,
});

const mountGrid = (props = {}) =>
  mount(WaiterFloorTileGrid, {
    props: {
      tiles: [tile()],
      expandedKey: null,
      floorTileClass: () => "tile-x",
      floorDotClass: () => "dot-x",
      tableStatusBadgeClass: () => "badge-x",
      fmtOrderPrice: (a) => `$${a}`,
      ...props,
    },
  });

describe("WaiterFloorTileGrid", () => {
  it("renders a tile per entry with label, status and order count", () => {
    const w = mountGrid();
    expect(w.text()).toContain("Table 1");
    expect(w.text()).toContain("waiterPage.tableStatus_occupied");
    expect(w.text()).toContain("1"); // order-count badge
    expect(w.text()).toContain('waiterPage.floorCapacity_other:{"n":4}');
  });

  it("shows the outstanding total and longest-elapsed badge when occupied", () => {
    const w = mountGrid({ tiles: [tile({ totalOutstanding: "120", longestElapsedLabel: "18m" })] });
    expect(w.text()).toContain("$120");
    expect(w.text()).toContain("18m");
  });

  it("shows the no-orders hint for an empty tile", () => {
    const w = mountGrid({ tiles: [tile({ orders: [], totalOutstanding: "0" })] });
    expect(w.text()).toContain("waiterPage.floorNoOrders");
  });

  it("shows the ready pulse when a tile has a ready order", () => {
    const readyPulse = (t) => t.find(".animate-ping").exists();
    expect(readyPulse(mountGrid({ tiles: [tile({ orders: [{ status: "ready", currency: "MAD" }] })] }))).toBe(true);
    expect(readyPulse(mountGrid({ tiles: [tile({ orders: [{ status: "preparing", currency: "MAD" }] })] }))).toBe(false);
  });

  it("reflects the expanded tile via aria-expanded (Uiux23C) and the rotated indicator", () => {
    const w = mountGrid({ expandedKey: "t1" });
    const btn = w.find("button");
    expect(btn.attributes("aria-expanded")).toBe("true");
    expect(w.find(".rotate-180").exists()).toBe(true);
    // not expanded
    expect(mountGrid({ expandedKey: null }).find("button").attributes("aria-expanded")).toBe("false");
  });

  it("emits toggle with the tile when a tile is clicked", async () => {
    const t = tile();
    const w = mountGrid({ tiles: [t] });
    await w.find("button").trigger("click");
    expect(w.emitted("toggle")[0]).toEqual([t]);
  });

  it("renders one button per tile", () => {
    const w = mountGrid({ tiles: [tile({ tableKey: "a" }), tile({ tableKey: "b" }), tile({ tableKey: "c" })] });
    expect(w.findAll("button").length).toBe(3);
  });

  // ── R10-06: reserved hint ─────────────────────────────────────────────────
  // A tile with today's bookings shows the first reservation's time + party
  // size (the mock t echoes "key:params"); without bookings there is no hint.

  it("shows the reserved hint with time and party size when a table has a booking", () => {
    const w = mountGrid({
      tiles: [tile({
        orders: [],
        totalOutstanding: "0",
        reservations: [{ id: 5, booked_for: "2026-12-01T19:00:00+00:00", party_size: 2, name: "Guest" }],
      })],
    });
    expect(w.text()).toContain("waiterPage.floorReservedAt");
    expect(w.text()).toContain('waiterPage.floorReservedParty:{"count":2}');
  });

  it("shows only the time when the booking has no party size", () => {
    const w = mountGrid({
      tiles: [tile({
        orders: [],
        totalOutstanding: "0",
        reservations: [{ id: 5, booked_for: "2026-12-01T19:00:00+00:00", party_size: null, name: "Guest" }],
      })],
    });
    expect(w.text()).toContain("waiterPage.floorReservedAt");
    expect(w.text()).not.toContain("waiterPage.floorReservedParty");
  });

  it("hides the reserved hint when there are no bookings", () => {
    const w = mountGrid({ tiles: [tile({ reservations: [] })] });
    expect(w.text()).not.toContain("waiterPage.floorReservedAt");
    expect(w.text()).not.toContain("waiterPage.floorReservedParty");
  });

  it("hides the reserved hint when the tile carries no reservations field", () => {
    const w = mountGrid();
    expect(w.text()).not.toContain("waiterPage.floorReservedAt");
  });

  // ── U3 (R10-J) control: the tile itself already met the 44px gate ─────────
  // (ui-touch-target + min-h-[120px]); this guards the shared class on the tile
  // while the header-action fixes live in WaiterPage.mount.test.js.
  it("U3: the tile button carries ui-touch-target (44px min-height)", () => {
    const w = mountGrid();
    expect(w.find("button").classes()).toContain("ui-touch-target");
  });
});
