import { defineStore } from "pinia";
import api from "../lib/api";
import { newIdempotencyKey } from "../lib/idempotency";

// ── Constants ────────────────────────────────────────────────────────────────
const QUEUE_STORAGE_KEY = "kepoli.waiterQueue.v1";
const QUEUE_MAX_SIZE = 50;         // P3: never drop oldest silently; full = block + banner
const FLUSH_BASE_DELAY_MS = 1000;  // 1s → 2s → 4s → 8s → 16s (max)
const FLUSH_MAX_DELAY_MS = 16000;

// HTTP status codes that are permanent (don't retry; drop + toast)
const PERMANENT_4XX = new Set([400, 403, 404, 409, 422]);

// Truthy sentinel returned by advanceStatus when the change was optimistically
// applied AND queued for offline sync — as opposed to `true` for a confirmed
// online write. Callers do `if (!ok) toast('updateFailed', 'error')`, so a
// truthy result suppresses the false-negative error while staying
// distinguishable from an online success (a future caller could show a
// "queued, will sync" hint off `ok.queued`). Frozen: it is a shared singleton.
const QUEUED_OFFLINE = Object.freeze({ queued: true });

// ── Status graph helpers (for nextStatusFor) ─────────────────────────────────
const LINEAR_NEXT = {
  pending: "confirmed",
  confirmed: "preparing",
  preparing: "ready",
};

// Next status is fulfillment-type aware:
//  - pickup:  ready → completed (picked up)
//  - delivery: ready → out_for_delivery → completed (delivered)
//  - dine-in: ready (unpaid) is finished by the Settle action, not a plain
//             advance, so return null; a prepaid dine-in ready → completed.
function nextStatusFor(order) {
  if (!order) return null;
  const s = order.status;
  if (s in LINEAR_NEXT) return LINEAR_NEXT[s];
  if (s === "ready") {
    if (order.fulfillment_type === "delivery") return "out_for_delivery";
    if (order.fulfillment_type === "table" && order.payment_status !== "paid") return null;
    return "completed";
  }
  if (s === "out_for_delivery") return "completed";
  return null;
}

// ── localStorage helpers (guard parse + quota) ───────────────────────────────
function _loadQueue() {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return [];
  try {
    const raw = localStorage.getItem(QUEUE_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const MAX_AGE_MS = 8 * 60 * 60 * 1000;
    const now = Date.now();
    return parsed.filter((e) => {
      if (!e || typeof e.idempotency_key !== "string") return false;
      // Session ops (cash pay / confirm / clean) carry action, not
      // newStatus: the old filter silently deleted queued cash payments
      // on refresh. Money ops never expire silently either -- a stale
      // cash record must surface on sync, not vanish after 8h.
      if (e.kind === "session") {
        return typeof e.action === "string" && e.action.length > 0;
      }
      return (
        typeof e.orderId !== "undefined" &&
        typeof e.newStatus === "string" &&
        (typeof e.queuedAt !== "number" || now - e.queuedAt < MAX_AGE_MS)
      );
    });
  } catch (err) {
    console.warn("[waiterQueue] Failed to load queue from localStorage:", err);
    return [];
  }
}

function _saveQueue(queue) {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return;
  try {
    localStorage.setItem(QUEUE_STORAGE_KEY, JSON.stringify(queue));
  } catch (err) {
    // QuotaExceededError: NEVER trim queued money ops silently. Keep the
    // in-memory queue whole; caller surfaces queueFull / sync warning.
    console.warn("[waiterQueue] localStorage quota exceeded; queue kept in memory.", err);
  }
}

// ── Staff identity binding (hardening loop 17 Dec) ─────────────────────────
// The queue persists across sessions on a shared tablet, and PIN
// quick-switch changes the signed-in staff member in place. Entries are
// stamped with the staff id that queued them and only flush under that
// same identity — waiter A's offline advance must never replay under
// waiter B (wrong audit attribution; B's clock-in would satisfy the
// guard for A's op). Mirrors the driver queue's P1-8 binding. Legacy
// unstamped entries keep flushing (pre-binding queue on the device).
function _isOwnEntry(entry, staffId) {
  if (entry.staffId == null || entry.staffId === "") return true;
  return staffId != null && String(entry.staffId) === String(staffId);
}

// ── Store ────────────────────────────────────────────────────────────────────
export const useWaiterStore = defineStore("waiter", {
  state: () => ({
    orders: [],
    recentOrders: [],       // recently finished orders (for the waiter's history view)
    recentLoading: false,
    recentError: false,     // recent-orders fetch failed → show an error, not "no recent orders"
    loading: false,
    error: null,
    lastSyncAt: null,          // ISO string of last successful full fetch (silent or not); drives the kitchen "board not updating" staleness alarm — untouched on failure so its age grows during an outage
    offlineQueue: _loadQueue(), // persisted across refreshes via localStorage
    // Signed-in staff id, wired by WaiterLayout/OwnerKitchen from the
    // session store (driver-queue setDriverId pattern; importing the
    // session store here would couple every waiter consumer/test mock).
    staffId: null,
    isSyncing: false,
    isOnline: typeof navigator !== "undefined" ? navigator.onLine : true,
    updatingOrderIds: new Set(),
    togglingItemIds: new Set(),
    lastMarkPaidError: null,   // { detail, code, collected, total } from the last failed markPaid() call
    lastAdvanceError: null,    // { detail, code } from the last failed advanceStatus() call (R10-07)
    shiftSummary: null,        // { orders_handled, total_revenue, currency, average_prep_time_minutes, since, period_hours }
    shiftSummaryLoading: false,
    shiftSummaryError: null,
    // Exponential-backoff state (not persisted — resets on page load is fine)
    _flushDelay: FLUSH_BASE_DELAY_MS,
    _flushTimer: null,
    // Optional callbacks set by the page (WaiterPage.vue) so the store can
    // surface permanent errors as toasts without coupling to the UI layer.
    // Shape: { onPermError: (entry, err) => void, onConflict: (entry) => void,
    //          onClockInRequired: (entry, err) => void } (R10-07: the last
    //          fires when a queued op hits a clock-in 409 -- the op is KEPT,
    //          not dropped, so the page must tell the waiter to clock in
    //          rather than report a conflict).
    _flushCallbacks: null,
    queueFull: false, // P3: offline queue at cap; new offline ops are refused, none dropped
  }),

  getters: {
    activeOrders: (state) => state.orders,

    pendingCount: (state) => state.orders.filter((o) => o.status === "pending").length,

    byStatus: (state) => {
      const groups = { pending: [], confirmed: [], preparing: [], ready: [] };
      for (const o of state.orders) {
        if (groups[o.status]) groups[o.status].push(o);
      }
      return groups;
    },

    queueLength: (state) => state.offlineQueue.length,

    // Entries queued by another staff member (shared tablet): held, not
    // flushed, until that member signs back in. Counted in queueLength
    // so the pending indicator never hides them.
    foreignEntries: (state) =>
      state.offlineQueue.filter((e) => !_isOwnEntry(e, state.staffId)),

    nextStatus: () => (order) => nextStatusFor(order),

    unpaidOrders: (state) => state.orders.filter((o) => o.payment_status !== "paid"),
  },

  actions: {
    // -------------------------------------------------------
    // Connectivity tracking — call from the layout once
    // -------------------------------------------------------
    setupConnectivityListeners() {
      if (typeof window === "undefined") return;
      window.addEventListener("online", this._onOnline);
      window.addEventListener("offline", this._onOffline);
      // Resume flushing on init (in case we're already online with a persisted queue)
      if (this.isOnline && this.offlineQueue.length) {
        const cbs = this._flushCallbacks || {};
        this.flushQueue({ onPermError: cbs.onPermError, onConflict: cbs.onConflict, onClockInRequired: cbs.onClockInRequired });
      }
    },

    teardownConnectivityListeners() {
      if (typeof window === "undefined") return;
      window.removeEventListener("online", this._onOnline);
      window.removeEventListener("offline", this._onOffline);
      if (this._flushTimer) {
        clearTimeout(this._flushTimer);
        this._flushTimer = null;
      }
    },

    _onOnline() {
      this.isOnline = true;
      this._flushDelay = FLUSH_BASE_DELAY_MS; // reset backoff on reconnect
      const cbs = this._flushCallbacks || {};
      this.flushQueue({ onPermError: cbs.onPermError, onConflict: cbs.onConflict, onClockInRequired: cbs.onClockInRequired });
    },

    // Register UI-layer callbacks so the store can surface errors as toasts.
    // Call once from WaiterPage.vue (or any consumer) after store init.
    setFlushCallbacks({ onPermError = null, onConflict = null, onClockInRequired = null } = {}) {
      this._flushCallbacks = { onPermError, onConflict, onClockInRequired };
    },

    // Identity wiring: called by the layout/kitchen whenever the session
    // user changes (sign-in, PIN quick-switch, sign-out). When a known
    // identity arrives, that member's held ops flush promptly.
    setStaffId(staffId) {
      const next = staffId == null ? null : String(staffId);
      if (next === this.staffId) return;
      this.staffId = next;
      if (next != null && this.isOnline && this.offlineQueue.length) {
        const cbs = this._flushCallbacks || {};
        this.flushQueue({
          onPermError: cbs.onPermError,
          onConflict: cbs.onConflict,
          onClockInRequired: cbs.onClockInRequired,
        });
      }
    },

    _onOffline() {
      this.isOnline = false;
    },

    // -------------------------------------------------------
    // Persist queue to localStorage (call after every mutation)
    // -------------------------------------------------------
    _persistQueue() {
      _saveQueue(this.offlineQueue);
    },

    // -------------------------------------------------------
    // Fetch active orders
    // -------------------------------------------------------
    async fetchOrders({ silent = false } = {}) {
      if (!silent) this.loading = true;
      // Was an error already surfaced before this fetch cleared it? The KDS
      // error-banner Retry button re-polls SILENTLY (doPoll → fetchOrders({
      // silent: true })). Capturing this lets a silent retry re-surface the
      // error if it ALSO fails — without it, the optimistic clear below would
      // leave error=null forever and the UI would fall through to a false
      // "All caught up" empty state instead of the error.
      const hadPriorError = this.error !== null;
      this.error = null;
      try {
        const res = await api.get("/staff/orders/");
        this.orders = Array.isArray(res.data?.results) ? res.data.results : [];
        this.lastSyncAt = new Date().toISOString();
        return this.orders;
      } catch {
        // Surface the error on any non-silent load, AND on a silent poll that
        // fails while there is nothing good to show (orders empty) or while an
        // error was already surfaced. A silent background poll that fails while
        // orders ARE already populated stays quiet — a transient hiccup must not
        // wipe a good board over an error banner.
        if (!silent || hadPriorError || this.orders.length === 0) {
          this.error = "Failed to load orders.";
        }
      } finally {
        if (!silent) this.loading = false;
      }
    },

    // -------------------------------------------------------
    // Recently finished orders (last 24h) — the waiter's history view
    // -------------------------------------------------------
    async fetchRecent() {
      this.recentLoading = true;
      this.recentError = false;
      try {
        const res = await api.get("/staff/orders/", { params: { recent: 1 } });
        this.recentOrders = Array.isArray(res.data?.results) ? res.data.results : [];
        return this.recentOrders;
      } catch {
        this.recentError = true; // surface it — the tab must not silently read as "no recent orders"
      } finally {
        this.recentLoading = false;
      }
    },

    // -------------------------------------------------------
    // Update order status — optimistic, offline-safe.
    // Return contract (callers do `if (!ok) toast('updateFailed', 'error')`):
    //   • online success        → true            (confirmed write)
    //   • online failure         → false           (reverted + queued; surface error)
    //   • offline (queued)       → QUEUED_OFFLINE  (truthy sentinel; NOT an error)
    //   • nothing to do (no order / no next status) → undefined
    // -------------------------------------------------------
    async advanceStatus(orderId) {
      // Re-entry guard: the optimistic status below means a second call
      // would compute the NEXT-next status and PATCH a skip. Buttons are
      // disabled while updating, but the store must not rely on that.
      // Truthy no-op so callers do not toast a false failure.
      if (this.updatingOrderIds.has(orderId)) return QUEUED_OFFLINE;
      const order = this.orders.find((o) => o.id === orderId);
      if (!order) return;

      const next = nextStatusFor(order);
      if (!next) return;

      const prev = order.status;
      // Optimistic update
      order.status = next;
      this.updatingOrderIds = new Set([...this.updatingOrderIds, orderId]);

      if (!this.isOnline) {
        if (!this._enqueue(orderId, next)) {
          order.status = prev;
          this.updatingOrderIds = new Set([...this.updatingOrderIds].filter((id) => id !== orderId));
          return false;
        }
        this.updatingOrderIds = new Set([...this.updatingOrderIds].filter((id) => id !== orderId));
        // Optimistically applied + queued for sync — NOT a failure. Return a
        // truthy sentinel so `if (!ok)` in callers does not fire a false
        // "update failed" error and make staff distrust the working queue.
        return QUEUED_OFFLINE;
      }

      let success = false;
      try {
        const entry = this.offlineQueue.find(
          (e) => e.orderId === orderId && e.newStatus === next && _isOwnEntry(e, this.staffId)
        );
        const idemKey = entry?.idempotency_key || newIdempotencyKey();
        await api.patch(`/owner/orders/${orderId}/status/`, {
          status: next,
          idempotency_key: idemKey,
        });
        // On success, remove from active list if completed
        if (next === "completed") {
          this.orders = this.orders.filter((o) => o.id !== orderId);
        }
        success = true;
        this.lastAdvanceError = null;
      } catch (err) {
        // R10-07: a 409 not_clocked_in is NOT a retryable failure -- the
        // waiter is off-shift, so queueing it would only replay a 409 on
        // flush and drop it as a "conflict". Revert the optimistic update,
        // stash the error so the caller (WaiterPage) can toast "clock in
        // first" instead of a generic failure, and do NOT enqueue. Every
        // other failure keeps the old behaviour (revert + queue for retry).
        this.lastAdvanceError = err?.response?.data ?? null;
        order.status = prev;
        // Permanent 4xx verdicts (403/404/409/422...) will only
        // replay the same refusal on flush and drop with a delayed
        // toast (harden24-D) -- surface now, do not queue. Network
        // and 5xx/429 stay queued for retry.
        const _st = err?.response?.status;
        if (err?.response?.data?.code !== "not_clocked_in"
            && !(_st && PERMANENT_4XX.has(_st))) {
          this._enqueue(orderId, next);
        }
      } finally {
        this.updatingOrderIds = new Set([...this.updatingOrderIds].filter((id) => id !== orderId));
      }
      return success;
    },

    // -------------------------------------------------------
    // Offline queue management
    // -------------------------------------------------------
    _enqueue(orderId, newStatus) {
      const replacing = this.offlineQueue.some(
        (e) => e.orderId === orderId && _isOwnEntry(e, this.staffId)
      );
      if (!replacing && this.offlineQueue.length >= QUEUE_MAX_SIZE) {
        this.queueFull = true;
        console.warn("[waiterQueue] Queue full; refusing new offline op (none dropped).");
        return false;
      }
      // Replace any existing queued update for the same order by the SAME
      // staff member (newest intent wins). Another member's queued op for
      // the same order is theirs: never deleted, never key-reused.
      const staffId = this.staffId;
      const existing = this.offlineQueue.find(
        (e) => e.orderId === orderId && _isOwnEntry(e, staffId)
      );
      const idempotency_key = existing?.idempotency_key || newIdempotencyKey();

      this.offlineQueue = [
        ...this.offlineQueue.filter(
          (e) => !(e.orderId === orderId && _isOwnEntry(e, staffId))
        ),
        { orderId, newStatus, queuedAt: Date.now(), idempotency_key, staffId },
      ];

      this.queueFull = this.offlineQueue.length >= QUEUE_MAX_SIZE;
      this._persistQueue();
      return true;
    },

    // P3 session ops (confirm round / clean / cash pay) queue offline with
    // the same staff-identity binding. Wallet is NEVER queued (server
    // ledger; double-spend risk) -- caller must refuse it offline.
    enqueueSessionOp(op) {
      // Case-insensitive (harden23-B): the BE lowercases method, so a
      // "Wallet"/"WALLET" tender queued here would replay into a 403
      // and drop -- wallet must be refused offline in any case.
      const _method = String(op?.method ?? op?.body?.method ?? "").toLowerCase();
      if (!op || _method === "wallet") return false;
      // Dedup: same intent key, or same non-pay action on same target
      // (double-tap confirm/clean must not queue a second 409).
      const dup = this.offlineQueue.some((e) =>
        e.kind === "session" && _isOwnEntry(e, this.staffId) && (
          (op.idempotency_key && e.idempotency_key === op.idempotency_key) ||
          (op.action !== "pay" && e.action === op.action &&
            String(e.sessionId ?? "") === String(op.sessionId ?? "") &&
            String(e.orderId ?? "") === String(op.orderId ?? ""))
        ));
      if (dup) return true;
      if (this.offlineQueue.length >= QUEUE_MAX_SIZE) {
        this.queueFull = true;
        return false;
      }
      this.offlineQueue = [
        ...this.offlineQueue,
        {
          kind: "session",
          sessionId: op.sessionId ?? null,
          orderId: op.orderId ?? null,
          action: op.action,
          body: op.body || {},
          queuedAt: Date.now(),
          idempotency_key: op.idempotency_key || newIdempotencyKey(),
          staffId: this.staffId,
        },
      ];
      this.queueFull = this.offlineQueue.length >= QUEUE_MAX_SIZE;
      this._persistQueue();
      return true;
    },

    // -------------------------------------------------------
    // Shift summary
    // -------------------------------------------------------
    async fetchShiftSummary(since = null) {
      this.shiftSummaryLoading = true;
      this.shiftSummaryError = null;
      try {
        const params = since ? { since } : {};
        const res = await api.get("/staff/shift-summary/", { params });
        this.shiftSummary = res.data;
        return res.data;
      } catch {
        // Code, not prose (harden24-D): panel localizes it; English
        // prose here showed untranslated on FR/AR tablets.
        this.shiftSummaryError = "shift_summary_failed";
      } finally {
        this.shiftSummaryLoading = false;
      }
    },

    // -------------------------------------------------------
    // Settle / mark paid — record cash/card collected. On a READY
    // dine-in order this completes it too (settle & close).
    // Accepts an optional idempotency_key (minted by the caller at button-press
    // time and cleared on confirmed success so the next settle gets a fresh key).
    // -------------------------------------------------------
    // Returns the response payload on success, or null on failure. On failure,
    // the backend `code` (e.g. "payment_short") and detail are stashed on
    // this.lastMarkPaidError so the caller can surface a specific toast —
    // existing callers that only check truthiness of the return value are
    // unaffected.
    async markPaid(orderId, idempotency_key = null) {
      const order = this.orders.find((o) => o.id === orderId);
      if (!order) return null;
      this.updatingOrderIds = new Set([...this.updatingOrderIds, orderId]);
      this.lastMarkPaidError = null;
      try {
        const body = { complete: order.status === "ready" };
        if (idempotency_key) body.idempotency_key = idempotency_key;
        const res = await api.post(`/owner/orders/${orderId}/mark-paid/`, body);
        order.payment_status = res.data.payment_status;
        if (res.data.completed) {
          // Settled & closed — drop from the active list.
          this.orders = this.orders.filter((o) => o.id !== orderId);
        }
        return res.data; // { payment_status, completed, status, ... }
      } catch (err) {
        this.lastMarkPaidError = err?.response?.data ?? null;
        return null;
      } finally {
        this.updatingOrderIds = new Set([...this.updatingOrderIds].filter((id) => id !== orderId));
      }
    },

    // -------------------------------------------------------
    // Partial / full payment via the new payments ledger endpoint.
    // Returns { data, errorCode } — errorCode is the 409 `code` string or null.
    // intentKey: caller-provided idempotency key (minted when the chooser opens so
    // that retries of the same settle attempt reuse the same key and cannot
    // double-record). Falls back to per-call generation when not provided.
    // -------------------------------------------------------
    async postPayment(orderId, method, amount, intentKey = null) {
      this.updatingOrderIds = new Set([...this.updatingOrderIds, orderId]);
      try {
        const body = { method };
        if (amount !== null && amount !== undefined) body.amount = amount;
        // Use caller-supplied key (one-per-settle-intent) when available; otherwise
        // generate a fresh key per call as before.
        body.idempotency_key = intentKey || newIdempotencyKey();
        const res = await api.post(`/staff/orders/${orderId}/payments/`, body);
        // Patch the in-memory order with the updated fields from the response.
        const order = this.orders.find((o) => o.id === orderId);
        if (order && res.data) {
          order.payment_status = res.data.payment_status ?? order.payment_status;
          order.amount_paid = res.data.amount_paid;
          order.outstanding = res.data.outstanding;
          // R8-27: the payload carries table_slug — keep the in-memory
          // order's slug in sync so slug-keyed auto-dirty (R7-20) survives
          // a wholesale order swap from a payment response.
          if (res.data.table_slug !== undefined) order.table_slug = res.data.table_slug;
          if (res.data.payments) order.payments = res.data.payments;
          if (res.data.completed) {
            this.orders = this.orders.filter((o) => o.id !== orderId);
          }
        }
        return { data: res.data, errorCode: null };
      } catch (err) {
        const code = err?.response?.data?.code ?? null;
        // R7-02: also return the error payload — the overpay_cash 409 carries
        // the excess figure the toast needs to show.
        return { data: null, errorCode: code, errorData: err?.response?.data ?? null };
      } finally {
        this.updatingOrderIds = new Set([...this.updatingOrderIds].filter((id) => id !== orderId));
      }
    },

    // -------------------------------------------------------
    // Auto-dirty on settle-and-close (Wave 4 — TouchBistro table-turn parity).
    //
    // After a dine-in order settles & closes (drops out of `this.orders`), if no
    // other ACTIVE order remains for the same table_label, PATCH the table to
    // 'dirty' so the floor view tracks the turn without a manual tap. Reuses the
    // existing StaffTableStatusView endpoint (PATCH /staff/tables/<id>/status/).
    //
    // BEHAVIOR-PRESERVING: this is a no-op unless the caller passes both
    //   enabled === true   (owner default; overridable) AND
    //   tableId            (the table is tracked in the table-state feature).
    // Tenants not using the table-state feature have no tableId for the label,
    // so nothing happens and today's behavior is preserved.
    //
    // Returns true only when it actually PATCHed the table to dirty.
    // Never throws — a failed auto-transition must not break the settle flow.
    // -------------------------------------------------------
    async autoDirtyTableIfEmpty(order, { tableId = null, enabled = true, tableSlug = null } = {}) {
      if (!enabled || !tableId) return false;
      // R7-20: the still-busy check keys on the same identifier as the floor
      // grouping (table_slug first, label fallback — B-33). Two sections can
      // share a label ("T1"), so a label-keyed scan sees the other section's
      // order as "still busy" and never dirties this table. The caller passes
      // the settling order's slug (maybeAutoDirtyTable threads it through);
      // the order itself carries it too (staff list payload).
      const slug = (tableSlug || order?.table_slug || "").trim().toLowerCase();
      if (!order || order.fulfillment_type !== "table" || (!order.table_label && !slug)) return false;

      // Any remaining active dine-in order for the SAME table keeps it occupied.
      const stillBusy = slug
        ? this.orders.some(
            (o) =>
              o.fulfillment_type === "table" &&
              (o.table_slug || "").trim().toLowerCase() === slug
          )
        : this.orders.some(
            (o) =>
              o.fulfillment_type === "table" &&
              o.table_label &&
              o.table_label.trim().toLowerCase() === order.table_label.trim().toLowerCase()
          );
      if (stillBusy) return false;

      try {
        await api.patch(`/staff/tables/${tableId}/status/`, { status: "dirty" });
        return true;
      } catch {
        // Best-effort only — the order is already settled; swallow the error.
        return false;
      }
    },

    // -------------------------------------------------------
    // Rate the customer — only the server who handled the order
    // (the backend enforces this via handled_by).
    // -------------------------------------------------------
    async rateCustomer(orderId, score, note = "") {
      await api.post(`/owner/orders/${orderId}/customer-rating/`, { score, note });
      const order = this.orders.find((o) => o.id === orderId);
      if (order) order.my_customer_rating = { score, note };
    },

    // -------------------------------------------------------
    // Item-level kitchen readiness — tick a single line item ready (optimistic).
    // -------------------------------------------------------
    async toggleItemReady(orderId, itemId, ready) {
      if (this.togglingItemIds.has(itemId)) return true; // in flight: no-op
      const order = this.orders.find((o) => o.id === orderId);
      const item = order?.items?.find((it) => it.id === itemId);
      if (item) item.is_ready = ready; // optimistic
      this.togglingItemIds = new Set([...this.togglingItemIds, itemId]);
      try {
        await api.patch(`/staff/order-items/${itemId}/ready/`, { ready });
        return true;
      } catch {
        if (item) item.is_ready = !ready; // revert on failure
        return false;
      } finally {
        this.togglingItemIds = new Set([...this.togglingItemIds].filter((id) => id !== itemId));
      }
    },

    // -------------------------------------------------------
    // Bulk-ready — mark ALL items on an order ready in one call.
    // Route: POST /api/staff/orders/<id>/items/ready-all/
    // Optimistic: flip every non-voided item to is_ready=true; revert on failure.
    // -------------------------------------------------------
    async bulkItemsReady(orderId) {
      const order = this.orders.find((o) => o.id === orderId);
      if (!order) return false;
      // Optimistic — save previous states so we can revert
      const prev = (order.items || []).map((it) => ({ id: it.id, was: it.is_ready }));
      for (const it of order.items || []) {
        if (!it.is_voided) it.is_ready = true;
      }
      try {
        await api.post(`/staff/orders/${orderId}/items/ready-all/`);
        return true;
      } catch {
        // Revert optimistic changes
        for (const p of prev) {
          const it = order.items?.find((i) => i.id === p.id);
          if (it) it.is_ready = p.was;
        }
        return false;
      }
    },

    // -------------------------------------------------------
    // Flush the offline queue with exponential backoff + error classification.
    //
    // Error classification:
    //   permanent 4xx (400/403/404/409/422) → drop op + call onPermError(entry, err)
    //   409 specifically → also refetch orders (self-heal on conflict)
    //   409 not_clocked_in (R10-07) → KEEP the op + call onClockInRequired,
    //     do NOT drop, do NOT refetch, do NOT schedule a backoff retry. The
    //     waiter is off-shift: every further op would 409 the same way, so
    //     the flush stops here and the kept ops retry after clock-in
    //     (WaiterPage re-runs flushQueue from doClock). Classified by error
    //     CODE, not status -- a bare 409 is still a genuine sync conflict.
    //   transient (network/5xx/429) → re-queue + schedule retry with backoff
    //
    // Callers may pass callbacks:
    //   onPermError(entry, err) — called when an op is permanently dropped
    //   onConflict(entry)       — called on 409 (before refetch)
    //   onClockInRequired(entry, err) — called on a clock-in 409 (op kept)
    // -------------------------------------------------------
    async flushQueue({ onPermError = null, onConflict = null, onClockInRequired = null } = {}) {
      if (this.isSyncing || !this.offlineQueue.length) return;
      // Foreign entries (another staff member's, or stamped while the
      // current identity is still unknown) stay queued untouched.
      const staffId = this.staffId;
      const toFlush = this.offlineQueue.filter((e) => _isOwnEntry(e, staffId));
      if (!toFlush.length) return;
      this.isSyncing = true;
      // Crash-safe (harden24-D): entries stay in the persisted queue
      // until the server confirms (or permanently refuses) each one.
      // The old code removed+persisted the whole batch up front, so
      // a crash/reload mid-flush silently lost queued cash pays.
      const _dropEntry = (entry) => {
        this.offlineQueue = this.offlineQueue.filter((e) => e !== entry);
        this._persistQueue();
      };

      let hadTransient = false;
      let hadClockOut = false;

      try {
        for (const entry of toFlush) {
          try {
            if (entry.kind === "session") {
              const url =
                entry.action === "confirm-round" || entry.action === "reject-round"
                  ? `/staff/orders/${entry.orderId}/${entry.action}/`
                  : entry.action === "pay"
                    ? `/staff/table-sessions/${entry.sessionId}/pay/`
                    : `/staff/table-sessions/${entry.sessionId}/${entry.action}/`;
              await api.post(url, {
                ...entry.body,
                idempotency_key: entry.idempotency_key,
              });
            } else {
              await api.patch(`/owner/orders/${entry.orderId}/status/`, {
                status: entry.newStatus,
                idempotency_key: entry.idempotency_key,
              });
            }
            _dropEntry(entry);
            // Success — update in-memory order
            if (entry.newStatus === "completed") {
              this.orders = this.orders.filter((o) => o.id !== entry.orderId);
            } else {
              const order = this.orders.find((o) => o.id === entry.orderId);
              if (order) order.status = entry.newStatus;
            }
          } catch (err) {
            const status = err?.response?.status;
            const code = err?.response?.data?.code;

            if (status === 409 && code === "not_clocked_in") {
              // Clocked out mid-queue: this op and every later op stay
              // queued untouched (they would all 409 while off-shift).
              // No refetch, no drop, no backoff retry.
              hadClockOut = true;
              if (onClockInRequired) onClockInRequired(entry, err);
              break;
            }

            const isPermanent = status && PERMANENT_4XX.has(status);

            if (isPermanent) {
              // Permanent error — drop this op; notify caller to show a toast
              console.warn(
                `[waiterQueue] Permanently dropping queued op (HTTP ${status}):`,
                `order=${entry.orderId} status=${entry.newStatus}`
              );
              if (status === 409) {
                // Conflict: another device already advanced — refetch to self-heal
                if (onConflict) onConflict(entry);
                this.fetchOrders({ silent: true }).catch(() => {});
              }
              if (onPermError) onPermError(entry, err);
              _dropEntry(entry);
            } else {
              // Transient: entry stays queued in place (order and
              // idempotency key preserved); stop here so later ops
              // cannot overtake it (pay must not replay before the
              // confirm-round queued ahead of it).
              hadTransient = true;
              break;
            }
          }
        }
      } finally {
        this.queueFull = this.offlineQueue.length >= QUEUE_MAX_SIZE;
        this._persistQueue();
        this.isSyncing = false;

        // Schedule a retry with exponential backoff if there are transient failures
        if (hadTransient && this.offlineQueue.length && this.isOnline) {
          const delay = this._flushDelay;
          this._flushDelay = Math.min(this._flushDelay * 2, FLUSH_MAX_DELAY_MS);
          if (this._flushTimer) clearTimeout(this._flushTimer);
          this._flushTimer = setTimeout(() => {
            this._flushTimer = null;
            this.flushQueue({ onPermError, onConflict, onClockInRequired });
          }, delay);
        } else if (!hadTransient && !hadClockOut) {
          // All succeeded or permanently dropped — reset backoff
          this._flushDelay = FLUSH_BASE_DELAY_MS;
        }
        // hadClockOut: no backoff retry -- the retry is clock-in driven.
      }
    },
  },
});
