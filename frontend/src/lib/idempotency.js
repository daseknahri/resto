/**
 * Generate a unique idempotency key for a money-moving request.
 *
 * The caller should keep one key for a given logical action and reuse it on retries
 * (e.g. a lost-response resubmit) so the server dedups instead of double-charging,
 * then discard it after a confirmed success so the next action gets a fresh key.
 */
export function newIdempotencyKey() {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
  } catch {
    /* fall through */
  }
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

/**
 * Payload-bound idempotency key (heavy24 B).
 *
 * Keep the returned object between attempts: an exact retry (same
 * fingerprint parts) reuses the key so the server replays instead of
 * moving money twice, while editing the amount/target/etc. after a
 * failure mints a FRESH key -- the changed payload is a new money
 * movement and must never replay under the old key (the server now
 * refuses that as idempotency_mismatch). Discard (null) on success.
 */
export function boundIdempotencyKey(current, fingerprintParts) {
  const fingerprint = JSON.stringify(fingerprintParts);
  if (current && current.key && current.fingerprint === fingerprint) {
    return current;
  }
  return { key: newIdempotencyKey(), fingerprint };
}
