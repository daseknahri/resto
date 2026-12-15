import { describe, expect, it } from "vitest";
import { csvSafeCell } from "../escape";

describe("csvSafeCell (gap 15 Dec formula injection)", () => {
  it("prefixes formula triggers", () => {
    for (const v of ["=2+2", "+cmd", "-cmd", "@cmd", "\t=x"]) {
      expect(csvSafeCell(v)).toBe(`"'${v}"`);
    }
  });
  it("leaves normal labels and quotes embedded quotes", () => {
    expect(csvSafeCell("Terrasse été")).toBe('"Terrasse été"');
    expect(csvSafeCell('a"b')).toBe('"a""b"');
    expect(csvSafeCell(null)).toBe('""');
  });
});
