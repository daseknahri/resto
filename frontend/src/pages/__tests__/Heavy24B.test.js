/**
 * Heavy24 B — payload-bound idempotency keys (FE proof).
 *
 * Exact retry reuses the key (server replays, no double money);
 * editing the payload after a failure mints a fresh key (the server
 * refuses a changed payload under the old key). Every residual money
 * surface must route through boundIdempotencyKey and send `.key`.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { boundIdempotencyKey } from "../../lib/idempotency";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("boundIdempotencyKey", () => {
  it("exact retry reuses the same key object", () => {
    const first = boundIdempotencyKey(null, [101, "25.00", "note"]);
    const retry = boundIdempotencyKey(first, [101, "25.00", "note"]);
    expect(retry).toBe(first);
    expect(retry.key).toBeTruthy();
  });

  it("editing amount/target/reason mints a fresh key", () => {
    const first = boundIdempotencyKey(null, [101, "25.00", "note"]);
    for (const changed of [
      [102, "25.00", "note"],
      [101, "26.00", "note"],
      [101, "25.00", "other"],
    ]) {
      const next = boundIdempotencyKey(first, changed);
      expect(next.key).not.toBe(first.key);
      expect(next.fingerprint).not.toBe(first.fingerprint);
    }
  });

  it("cleared (null) state mints fresh, never replays", () => {
    const first = boundIdempotencyKey(null, ["10.00"]);
    const afterSuccess = boundIdempotencyKey(null, ["10.00"]);
    expect(afterSuccess.key).not.toBe(first.key);
  });
});

describe("money surfaces send payload-bound keys", () => {
  const surfaces = [
    ["../AdminWallet.vue", 3], // voucher + fund + bonus
    ["../AdminDrivers.vue", 1], // payout
    ["../AdminCustomers.vue", 1], // credit
    ["../CustomerAccount.vue", 2], // redeem + P2P send
    ["../OwnerWallet.vue", 2], // counter + float top-up
    ["../OwnerCustomers.vue", 1], // loyalty grant (new key)
    ["../DriverPage.vue", 1], // cash-out create (new key)
    ["../../components/WalletChargeSheet.vue", 1], // wallet charge
  ];
  for (const [rel, minUses] of surfaces) {
    it(`${rel} binds ${minUses} money action(s)`, () => {
      const src = read(rel);
      const uses = src.split("boundIdempotencyKey(").length - 1;
      expect(uses).toBeGreaterThanOrEqual(minUses);
      expect(src).toContain("idempotency_key:");
      expect(src).toMatch(/idempotency_key: \w+Key\.key/);
    });
  }

  it("grant and cash-out no longer post without a key", () => {
    expect(read("../OwnerCustomers.vue")).toContain(
      "idempotency_key: grantKey.key",
    );
    expect(read("../DriverPage.vue")).toContain(
      "idempotency_key: cashoutKey.key",
    );
  });
});
