/**
 * Heavy31 B — FE cash-drawer open/close idempotency-key wiring.
 *
 * BE drawer open/close replay is durable and payload-bound
 * (heavy29 B), but the FE posted keyless: a lost-response close
 * retry could close a NEWER session with the old counted total,
 * and an open retry 409'd as already_open. Every drawer open/close
 * surface must send a payload-bound key (session-bound for close),
 * retain it across a failed attempt so the exact retry replays
 * server-side, mint fresh when the payload/session changes, and
 * clear it on confirmed success.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { boundIdempotencyKey } from "../../lib/idempotency";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("drawer close key is bound to session + counted total", () => {
  it("exact retry reuses, newer session or edited count mints fresh", () => {
    const first = boundIdempotencyKey(null, [41, "345.00"]);
    expect(boundIdempotencyKey(first, [41, "345.00"])).toBe(first);
    // A newer session must never be closed by the old attempt's key.
    expect(boundIdempotencyKey(first, [42, "345.00"]).key).not.toBe(first.key);
    expect(boundIdempotencyKey(first, [41, "346.00"]).key).not.toBe(first.key);
    // Cleared on success: the next close gets a fresh key.
    expect(boundIdempotencyKey(null, [41, "345.00"]).key).not.toBe(first.key);
  });
});

describe("drawer open/close surfaces send payload-bound keys", () => {
  it("OwnerHome open binds the float and clears on success", () => {
    const src = read("../OwnerHome.vue");
    expect(src).toContain("drawerOpenKey = boundIdempotencyKey(drawerOpenKey, [");
    expect(src).toContain("idempotency_key: drawerOpenKey.key");
    expect(src).toContain("drawerOpenKey = null");
  });

  it("OwnerShiftClose close binds session id + counted, clears on success", () => {
    const src = read("../OwnerShiftClose.vue");
    expect(src).toContain(
      'import { boundIdempotencyKey } from "../lib/idempotency"',
    );
    expect(src).toContain("drawerCloseKey = boundIdempotencyKey(drawerCloseKey, [");
    expect(src).toContain("drawer.value?.id ?? null");
    expect(src).toContain("idempotency_key: drawerCloseKey.key");
    expect(src).toContain("drawerCloseKey = null");
  });

  it("OwnerZReport close binds open session id + counted, clears on success", () => {
    const src = read("../OwnerZReport.vue");
    expect(src).toContain(
      'import { boundIdempotencyKey } from "../lib/idempotency"',
    );
    expect(src).toContain("drawerCloseKey = boundIdempotencyKey(drawerCloseKey, [");
    expect(src).toContain("openDrawerSession.value?.id ?? null");
    expect(src).toContain("idempotency_key: drawerCloseKey.key");
    expect(src).toContain("drawerCloseKey = null");
  });

  it("no drawer open/close POST is keyless", () => {
    for (const rel of ["../OwnerHome.vue", "../OwnerShiftClose.vue", "../OwnerZReport.vue"]) {
      const src = read(rel);
      for (const match of src.matchAll(/api\.post\("\/owner\/drawer\/(?:open|close)\/", \{([^}]*)\}\)/g)) {
        expect(match[1], rel).toContain("idempotency_key:");
      }
    }
  });
});
