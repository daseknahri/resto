import { defineStore } from "pinia";
import api from "../lib/api";
import { newIdempotencyKey } from "../lib/idempotency";

// ── Driver offline action queue (Wave D-A, P0 #4) ─────────────────────────────
// Port of the waiter app's persisted queue (stores/waiter.js) to the driver
// actions that happen in the worst connectivity: accept / decline / status
// advances (at_restaurant, picked_up, failed) and the delivery close
// (code + cash_collected, or proof photo + cash_collected).
//
// Differences from the waiter queue, on purpose:
//  • A permanently-failed entry is KEPT and surfaced (state "failed"), never
//    silently dropped — it may carry the delivery code / cash amount / proof
//    photo taken at the customer's door. The driver retries or dismisses it.
//  • Replay is idempotent: every entry carries a stable idempotency_key from
//    enqueue to final sync, and an "already applied" answer from the backend
//    (409 with an already_* code, or a body showing the job already in the
//    target state) counts as success, not failure.
//  • Entries for the same job replay in order; a transient failure stops the
//    flush (later entries for that job depend on the earlier one landing).
//  • Proof photos persist as a size-guarded data URL so an app kill at the
//    door cannot lose them (see prepareProofPhoto).

export const DRIVER_QUEUE_STORAGE_KEY = "kepoli.driverQueue.v1";
export const DRIVER_QUEUE_MAX_SIZE = 50;
// Raw photo bytes we are willing to persist. Base64 inflates by ~4/3, so a
// 900 KB photo is ~1.2 MB of localStorage — under the common 5 MB quota even
// with a second queued close, and prepareProofPhoto downscales larger shots.
export const DRIVER_PHOTO_MAX_BYTES = 900 * 1024;
const FLUSH_BASE_DELAY_MS = 2000; // 2s → 4s → 8s → 16s → 30s (max)
const FLUSH_MAX_DELAY_MS = 30000;
// A queued close must survive a long dead-zone shift; only prune truly stale
// entries (a week) so a forgotten queue cannot replay ancient intent forever.
const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

const PERMANENT_4XX = new Set([400, 403, 404, 409, 422]);
const ALREADY_APPLIED_CODES = new Set([
  "already_applied",
  "already_accepted",
  "already_delivered",
  "already_in_status",
  "already_declined",
  "idempotent_replay",
]);

export const DRIVER_QUEUE_KINDS = new Set([
  "accept", "decline", "status", "delivered",
  // Wave D-B: release / arrived / return / contact-attempt queue offline too.
  "release", "arrived", "return", "contact",
]);

// Queue kind -> POST /driver/jobs/{id}/<segment>/ for the D-B actions that
// have dedicated BE endpoints. Arrived/return have none: they are status
// PATCHes (arrived_at_customer / returning + return_reason).
export const DRIVER_QUEUE_ACTION_SEGMENTS = {
  release: "release",
  contact: "contact-attempt",
};

// Queue kind -> status PATCH body for arrived/return.
export const DRIVER_QUEUE_STATUS_KINDS = {
  arrived: (payload) => ({ status: "arrived_at_customer", ...payload }),
  return: (payload) => ({
    status: "returning",
    return_reason: payload?.return_reason || payload?.reason || "",
  }),
};

// ── localStorage helpers (guard parse + quota), waiter pattern ───────────────
function _isValidEntry(e) {
  return (
    e &&
    typeof e.id === "string" &&
    DRIVER_QUEUE_KINDS.has(e.kind) &&
    typeof e.jobId !== "undefined" &&
    e.jobId !== null &&
    typeof e.queuedAt === "number"
  );
}

export function loadDriverQueue() {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return [];
  try {
    const raw = localStorage.getItem(DRIVER_QUEUE_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const now = Date.now();
    return parsed
      .filter((e) => _isValidEntry(e) && now - e.queuedAt < MAX_AGE_MS)
      .map((e) => ({
        payload: {},
        photo: null,
        attempts: 0,
        lastErrorCode: null,
        lastStatus: null,
        ...e,
        // An entry persisted mid-flush ("syncing") must come back as queued:
        // the app may have been killed before the answer arrived, and replay
        // is idempotent, so re-sending is the safe move.
        state: e.state === "failed" ? "failed" : "queued",
      }));
  } catch (err) {
    console.warn("[driverQueue] Failed to load queue from localStorage:", err);
    return [];
  }
}

function _saveQueue(queue) {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return true;
  try {
    localStorage.setItem(DRIVER_QUEUE_STORAGE_KEY, JSON.stringify(queue));
    return true;
  } catch (err) {
    // QuotaExceededError — most likely a persisted proof photo. Never drop a
    // delivered close to make room: shed oldest non-delivered entries first,
    // then retry once. If it still does not fit, report failure so the UI
    // can tell the driver instead of pretending the action is safe.
    console.warn("[driverQueue] localStorage quota exceeded; shedding oldest entries.", err);
    try {
      const kept = queue.filter((e) => e.kind === "delivered");
      const rest = queue.filter((e) => e.kind !== "delivered");
      const trimmed = [...rest.slice(-Math.floor(DRIVER_QUEUE_MAX_SIZE / 4)), ...kept];
      localStorage.setItem(DRIVER_QUEUE_STORAGE_KEY, JSON.stringify(trimmed));
      return true;
    } catch {
      return false;
    }
  }
}

// ── Proof-photo persistence ──────────────────────────────────────────────────
function _readAsDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error || new Error("photo_read_failed"));
    reader.readAsDataURL(blob);
  });
}

async function _downscalePhoto(file, maxBytes) {
  // Browser-only path (canvas + Image). Any failure returns null and the
  // caller surfaces "photo too large" — the photo is never silently dropped.
  if (typeof document === "undefined" || typeof Image === "undefined") return null;
  let url = null;
  try {
    url = URL.createObjectURL(file);
    const img = await new Promise((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = reject;
      el.src = url;
    });
    const scale = Math.min(1, 1280 / Math.max(img.naturalWidth || 1, img.naturalHeight || 1));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round((img.naturalWidth || 1) * scale));
    canvas.height = Math.max(1, Math.round((img.naturalHeight || 1) * scale));
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    for (const quality of [0.8, 0.6, 0.45]) {
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
      if (blob && blob.size <= maxBytes) return blob;
    }
    return null;
  } catch {
    return null;
  } finally {
    if (url) URL.revokeObjectURL(url);
  }
}

/**
 * Turn a camera File into a persistable { name, type, dataUrl, size }.
 * Throws an Error with code "photo_too_large" when even the downscaled image
 * exceeds the guard — callers must keep the modal open and tell the driver.
 */
export async function prepareProofPhoto(file, { maxBytes = DRIVER_PHOTO_MAX_BYTES } = {}) {
  if (!file) return null;
  let blob = file;
  if (file.size > maxBytes) {
    blob = await _downscalePhoto(file, maxBytes);
    if (!blob) {
      const err = new Error("photo_too_large");
      err.code = "photo_too_large";
      throw err;
    }
  }
  const dataUrl = await _readAsDataUrl(blob);
  return {
    name: file.name || "proof.jpg",
    type: blob.type || file.type || "image/jpeg",
    size: blob.size,
    dataUrl,
  };
}

export function dataUrlToBlob(photo) {
  const [head, body] = String(photo?.dataUrl || "").split(",");
  const type = /data:([^;]+)/.exec(head || "")?.[1] || photo?.type || "image/jpeg";
  const binary = atob(body || "");
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type });
}

// ── Error classification ─────────────────────────────────────────────────────
export function isTransientDriverError(err) {
  const status = err?.response?.status;
  if (!status) return true; // network drop / timeout / DNS — the dead-zone case
  return status === 408 || status === 429 || status >= 500;
}

export function isAlreadyApplied(err, entry) {
  const data = err?.response?.data || {};
  if (ALREADY_APPLIED_CODES.has(data.code)) return true;
  // A 409 whose body shows the job already in the state this entry wanted is
  // a replay of an action that landed before the response was lost.
  const current = data.current_status || data.status;
  if (err?.response?.status === 409 && current) {
    if (entry.kind === "accept" && ["assigned", "at_restaurant", "picked_up"].includes(current)) {
      // Only ours if the backend says so; another driver holding the job is a
      // real conflict the driver must see.
      return data.assigned_to_me === true || data.offered_to_me === true;
    }
    if ((entry.kind === "status" || entry.kind === "delivered") && current === entry.payload?.status) {
      return true;
    }
    // Wave D-B replays: the job already moved past the queued action.
    if (entry.kind === "release" && ["searching", "assigned"].includes(current)) return data.assigned_to_me !== true;
    if (entry.kind === "arrived" && ["arrived_at_customer", "returning", "returned", "delivered", "failed"].includes(current)) return true;
    if (entry.kind === "return" && ["returning", "returned", "failed", "cancelled"].includes(current)) return true;
  }
  return false;
}

function _dedupeKey(input) {
  // Contact attempts are evidence: every tap counts, never dedupe them.
  if (input.kind === "contact") return `contact:${input.id || Math.random()}`;
  return `${input.kind}:${input.jobId}:${input.payload?.status || ""}`;
}

// ── Store ────────────────────────────────────────────────────────────────────
export const useDriverQueueStore = defineStore("driverQueue", {
  state: () => ({
    entries: loadDriverQueue(),
    // P1-8: queue is bound to a driver identity. Entries stamped with
    // another driver (shared phone / account switch) never flush under
    // the signed-in driver; they stay visible as foreign entries.
    driverId: null,
    isSyncing: false,
    isOnline: typeof navigator !== "undefined" ? navigator.onLine !== false : true,
    lastSyncedAt: null,
    persistFailed: false,
    _flushDelay: FLUSH_BASE_DELAY_MS,
    _flushTimer: null,
    // { onSynced(entry, data), onFailed(entry, err) } set by DriverPage.
    _callbacks: null,
    _listening: false,
  }),

  getters: {
    queuedEntries: (state) => state.entries.filter((e) => e.state === "queued"),
    failedEntries: (state) => state.entries.filter((e) => e.state === "failed"),
    queueLength: (state) => state.entries.length,
    hasPending: (state) => state.entries.length > 0,
    entriesForJob: (state) => (jobId) => state.entries.filter((e) => String(e.jobId) === String(jobId)),
    foreignEntries: (state) => (state.driverId == null
      ? []
      : state.entries.filter((e) => String(e.driverId ?? "") !== String(state.driverId))),
  },

  actions: {
    setCallbacks(callbacks = {}) {
      this._callbacks = callbacks;
    },

    setDriverId(driverId) {
      this.driverId = driverId == null ? null : String(driverId);
    },

    _isOwnEntry(entry) {
      // Gap hunt C: an entry stamped with a driver must not flush while
      // identity is still unknown (setupConnectivityListeners can fire
      // before fetchStatus sets driverId — a shared phone would replay
      // the previous driver's close under the new session). Legacy
      // unstamped entries keep flushing.
      if (entry.driverId == null || entry.driverId === "") return true;
      return this.driverId != null
        && String(entry.driverId) === String(this.driverId);
    },

    setupConnectivityListeners() {
      if (typeof window === "undefined" || this._listening) return;
      this._listening = true;
      window.addEventListener("online", this._onOnline);
      window.addEventListener("offline", this._onOffline);
      if (this.isOnline && this.queuedEntries.length) this.flushQueue();
    },

    teardownConnectivityListeners() {
      if (this._flushTimer) {
        clearTimeout(this._flushTimer);
        this._flushTimer = null;
      }
      if (typeof window === "undefined" || !this._listening) return;
      this._listening = false;
      window.removeEventListener("online", this._onOnline);
      window.removeEventListener("offline", this._onOffline);
    },

    _onOnline() {
      this.isOnline = true;
      this._flushDelay = FLUSH_BASE_DELAY_MS;
      this.flushQueue();
    },

    _onOffline() {
      this.isOnline = false;
    },

    _persist() {
      this.persistFailed = !_saveQueue(this.entries);
      return !this.persistFailed;
    },

    /**
     * Add (or refresh) an entry. Re-queueing the same logical action (same
     * kind + job + target status) updates payload/photo in place and keeps
     * the original idempotency key — the newest code/cash the driver typed
     * wins, but the server still sees one logical action.
     */
    enqueue(input) {
      const key = _dedupeKey(input);
      const ownerId = input.driverId ?? this.driverId;
      const existing = this.entries.find(
        (e) => _dedupeKey(e) === key
          && String(e.driverId ?? "") === String(ownerId ?? ""));
      if (existing) {
        existing.payload = { ...(input.payload || {}) };
        if (input.photo !== undefined) existing.photo = input.photo;
        existing.state = "queued";
        existing.lastErrorCode = null;
        existing.lastStatus = null;
        this.entries = [...this.entries];
        this._persist();
        return existing;
      }
      const entry = {
        id: input.id || newIdempotencyKey(),
        driverId: ownerId == null ? null : String(ownerId),
        kind: input.kind,
        jobId: input.jobId,
        payload: { ...(input.payload || {}) },
        photo: input.photo || null,
        queuedAt: Date.now(),
        attempts: 0,
        state: "queued",
        lastErrorCode: null,
        lastStatus: null,
      };
      this.entries = [...this.entries, entry];
      if (this.entries.length > DRIVER_QUEUE_MAX_SIZE) {
        // Shed oldest non-delivered first; a queued close carries money/proof.
        const overflow = this.entries.length - DRIVER_QUEUE_MAX_SIZE;
        let shed = 0;
        this.entries = this.entries.filter((e) => {
          if (shed < overflow && e.kind !== "delivered") {
            shed += 1;
            return false;
          }
          return true;
        });
        console.warn(`[driverQueue] Queue exceeded ${DRIVER_QUEUE_MAX_SIZE}; shed ${shed} oldest non-delivered ops.`);
      }
      this._persist();
      return entry;
    },

    removeEntry(id) {
      this.entries = this.entries.filter((e) => e.id !== id);
      this._persist();
    },

    // Driver explicitly gives up on a permanently-failed entry (visible in
    // the UI with its code/cash/photo summary before they tap this).
    dismissFailed(id) {
      this.entries = this.entries.filter((e) => !(e.id === id && e.state === "failed"));
      this._persist();
    },

    async retryFailed() {
      this.entries = this.entries.map((e) =>
        e.state === "failed" && this._isOwnEntry(e)
          ? { ...e, state: "queued", lastErrorCode: null, lastStatus: null } : e,
      );
      this._persist();
      this._flushDelay = FLUSH_BASE_DELAY_MS;
      return this.flushQueue();
    },

    // One send attempt for an entry. photoFile (a live File, only on the
    // first online attempt) wins over the persisted data URL.
    async _send(entry, photoFile = null) {
      const { kind, jobId, payload } = entry;
      if (kind === "accept" || kind === "decline") {
        const { data } = await api.post(`/driver/jobs/${jobId}/${kind}/`, {
          idempotency_key: entry.id,
        });
        return data;
      }
      if (DRIVER_QUEUE_STATUS_KINDS[kind]) {
        const { data } = await api.patch(`/driver/jobs/${jobId}/status/`, {
          ...DRIVER_QUEUE_STATUS_KINDS[kind](payload),
          idempotency_key: entry.id,
        });
        return data;
      }
      if (DRIVER_QUEUE_ACTION_SEGMENTS[kind]) {
        const { data } = await api.post(
          `/driver/jobs/${jobId}/${DRIVER_QUEUE_ACTION_SEGMENTS[kind]}/`,
          { ...payload, idempotency_key: entry.id },
        );
        return data;
      }
      if (kind === "delivered" && (photoFile || entry.photo)) {
        const fd = new FormData();
        fd.append("status", "delivered");
        fd.append("idempotency_key", entry.id);
        if (payload.cash_collected !== undefined && payload.cash_collected !== "") fd.append("cash_collected", payload.cash_collected);
        if (payload.confirm_cash_collected_full) fd.append("confirm_cash_collected_full", "true");
        if (payload.cash_short_reason) fd.append("cash_short_reason", payload.cash_short_reason);
        if (payload.lat !== undefined && payload.lat !== null) fd.append("lat", String(payload.lat));
        if (payload.lng !== undefined && payload.lng !== null) fd.append("lng", String(payload.lng));
        if (payload.code) fd.append("code", payload.code);
        const blob = photoFile || dataUrlToBlob(entry.photo);
        fd.append("proof_photo", blob, entry.photo?.name || photoFile?.name || "proof.jpg");
        const { data } = await api.patch(`/driver/jobs/${jobId}/status/`, fd, {
          headers: { "Content-Type": "multipart/form-data" },
        });
        return data;
      }
      const { data } = await api.patch(`/driver/jobs/${jobId}/status/`, {
        ...payload,
        idempotency_key: entry.id,
      });
      return data;
    },

    /**
     * The DriverPage entry point: try now when online, queue when offline or
     * on a transient failure. Returns { data } on a confirmed write,
     * { queued: true, entry } when persisted for sync. Permanent errors
     * (wrong delivery code, job taken by someone else, …) are thrown so the
     * page can surface them immediately — queueing those would only replay
     * the same refusal later while the driver has already left the door.
     */
    async submit(input, { photoFile = null } = {}) {
      const draft = {
        id: input.id || newIdempotencyKey(),
        driverId: input.driverId ?? this.driverId,
        kind: input.kind,
        jobId: input.jobId,
        payload: { ...(input.payload || {}) },
        photo: input.photo || null,
        queuedAt: Date.now(),
        attempts: 0,
        state: "queued",
      };
      if (!this.isOnline) {
        const photo = photoFile ? await prepareProofPhoto(photoFile) : draft.photo;
        const entry = this.enqueue({ ...draft, photo });
        return { queued: true, entry };
      }
      try {
        const data = await this._send(draft, photoFile);
        return { data };
      } catch (err) {
        if (isAlreadyApplied(err, draft)) return { data: err?.response?.data || {}, alreadyApplied: true };
        if (!isTransientDriverError(err)) throw err;
        // Transient: persist everything needed to replay, photo included.
        // prepareProofPhoto may throw photo_too_large — that propagates so
        // the page keeps the modal (and the photo) in front of the driver.
        const photo = photoFile ? await prepareProofPhoto(photoFile) : draft.photo;
        const entry = this.enqueue({ ...draft, photo });
        this._scheduleFlush();
        return { queued: true, entry };
      }
    },

    _scheduleFlush() {
      if (!this.isOnline || this._flushTimer) return;
      const delay = this._flushDelay;
      this._flushDelay = Math.min(this._flushDelay * 2, FLUSH_MAX_DELAY_MS);
      this._flushTimer = setTimeout(() => {
        this._flushTimer = null;
        this.flushQueue();
      }, delay);
    },

    /**
     * Replay queued entries in order. Transient failure stops the flush and
     * schedules a backoff retry; permanent failure marks the entry failed
     * (kept, visible) and skips later entries for the same job this round.
     */
    async flushQueue() {
      if (this.isSyncing || !this.queuedEntries.some((e) => this._isOwnEntry(e))) {
        return { synced: 0, failed: 0, foreign: this.foreignEntries.length };
      }
      this.isSyncing = true;
      let synced = 0;
      let failed = 0;
      const blockedJobs = new Set();
      try {
        // Snapshot ids: entries mutate as we go (removals / state flips).
        for (const id of this.queuedEntries.map((e) => e.id)) {
          const entry = this.entries.find((e) => e.id === id);
          if (!entry || entry.state !== "queued") continue;
          if (!this._isOwnEntry(entry)) continue; // P1-8 foreign entry
          if (blockedJobs.has(String(entry.jobId))) continue;
          entry.attempts += 1;
          try {
            const data = await this._send(entry);
            this.removeEntry(entry.id);
            synced += 1;
            this.lastSyncedAt = new Date().toISOString();
            this._callbacks?.onSynced?.(entry, data);
          } catch (err) {
            if (isAlreadyApplied(err, entry)) {
              this.removeEntry(entry.id);
              synced += 1;
              this.lastSyncedAt = new Date().toISOString();
              this._callbacks?.onSynced?.(entry, err?.response?.data || {});
              continue;
            }
            const status = err?.response?.status;
            if (status === 401) {
              // Session expired: keep everything queued for after re-login;
              // retrying now would just bounce off auth repeatedly.
              blockedJobs.add(String(entry.jobId));
              this._persist();
              break;
            }
            if (isTransientDriverError(err)) {
              entry.lastStatus = status || null;
              entry.lastErrorCode = err?.response?.data?.code || "network";
              this.entries = [...this.entries];
              this._persist();
              this._scheduleFlush();
              break; // preserve order — later entries may depend on this one
            }
            if (entry.kind === "contact" && status && PERMANENT_4XX.has(status)) {
              // Best-effort evidence log: a pre-BE 404 must not strand a
              // permanent-failure panel in front of the driver.
              this.removeEntry(entry.id);
              continue;
            }
            if (status && PERMANENT_4XX.has(status)) {
              entry.state = "failed";
              entry.lastStatus = status;
              entry.lastErrorCode = err?.response?.data?.code || null;
              this.entries = [...this.entries];
              this._persist();
              failed += 1;
              blockedJobs.add(String(entry.jobId));
              this._callbacks?.onFailed?.(entry, err);
              continue;
            }
            // Unknown shape: treat as transient rather than losing the action.
            this._persist();
            this._scheduleFlush();
            break;
          }
        }
      } finally {
        this.isSyncing = false;
        if (!this.queuedEntries.length) this._flushDelay = FLUSH_BASE_DELAY_MS;
      }
      return { synced, failed };
    },
  },
});
