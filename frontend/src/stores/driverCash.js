import { defineStore } from "pinia";
import api from "../lib/api";
import { newIdempotencyKey } from "../lib/idempotency";

// ── Driver cash-in-hand (Wave D-A, P0 #1) ───────────────────────────────────
// COD cash the driver physically holds and owes the platform/restaurant.
// Until Wave D-A this was invisible: no running total, no cap, no hand-in.
//
// Backend contract (authority — accounts.views.DriverCashHandInView;
// api baseURL already carries /api):
//   GET  /driver/cash-handin/
//        -> { cash_held, cash_cap, cash_at_cap, cash_overdue,
//             cash_deadline: "end_of_day", cash_oldest_outstanding_at,
//             cash_oldest_age_hours, cash_pending_handin_total,
//             cash_by_tenant: [{ tenant_id, cash_held, pending_handin }],
//             handins: [...], pending: [{ id, amount, code, status, ... }] }
//   POST /driver/cash-handin/ { amount, tenant_id?, idempotency_key?, note? }
//        -> 201 { handin: { id, amount, code, status, ... }, duplicate,
//                 ...cash block }; replay of the same key -> 200 duplicate.
//           Partial hand-in allowed. The driver shows the code; admin or
//           restaurant owner confirms the physical cash.
//   POST /driver/cash-handin/{id}/cancel/ -> { handin }
//   The same cash block (cash_held/cash_cap/...) rides on GET
//   /driver/status/, /driver/jobs/ and /driver/earnings/ — applyCashPayload
//   consumes it so the panel stays live between hand-in fetches. Those
//   payloads carry no pending list, so they never clear a known hand-in.
//   Admin: GET /admin/driver-cash/ + POST
//          /admin/driver-cash/handins/{id}/action/ { action } (board).
//
// A 404 means the backend half is not there: the panel degrades to an
// honest "unavailable" state instead of erroring or inventing a balance.

export const DRIVER_CASH_DEFAULT_CAP = 1000; // MAD, spec reversible default

const _num = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

export function normalizeCashHeld(data) {
  if (!data || typeof data !== "object") return null;
  const cashHeld = _num(data.cash_held ?? data.cashHeld ?? data.amount_held ?? data.held);
  if (cashHeld === null) return null;
  const cap = _num(data.cash_cap ?? data.cap ?? data.cashCap);
  // Pending hand-ins: BE `pending` array (or `handins` filtered), the POST
  // response's `handin`, or a legacy singular field.
  let pendingList = null;
  if (Array.isArray(data.pending)) pendingList = data.pending;
  else if (Array.isArray(data.handins)) {
    pendingList = data.handins.filter((h) => h && h.status === "pending");
  } else if (data.handin && typeof data.handin === "object") {
    pendingList = data.handin.status === "pending" ? [data.handin] : [];
  } else if (data.pending_hand_in ?? data.pendingHandIn ?? data.hand_in) {
    const one = data.pending_hand_in ?? data.pendingHandIn ?? data.hand_in;
    pendingList = one && typeof one === "object" ? [one] : [];
  }
  return {
    cashHeld,
    cap: cap !== null && cap > 0 ? cap : DRIVER_CASH_DEFAULT_CAP,
    atCap: typeof data.cash_at_cap === "boolean" ? data.cash_at_cap : null,
    // P1-next C: cap OR overdue hand-in blocks new COD jobs.
    codBlocked: Boolean(data.cash_cod_blocked ?? data.cod_blocked),
    codBlockReason: data.cash_cod_block_reason ?? data.cod_block_reason ?? "",
    overdue: Boolean(data.cash_overdue ?? data.overdue),
    // BE sends the symbolic "end_of_day", not an ISO instant.
    deadline: data.cash_deadline ?? data.deadline ?? data.hand_in_deadline ?? null,
    agedSince:
      data.cash_oldest_outstanding_at ?? data.aged_since ?? data.agedSince ??
      data.oldest_collected_at ?? data.aged ?? null,
    oldestAgeHours: _num(data.cash_oldest_age_hours ?? data.oldest_age_hours),
    pendingTotal: _num(data.cash_pending_handin_total ?? data.pending_handin_total),
    byTenant: Array.isArray(data.cash_by_tenant ?? data.by_tenant)
      ? (data.cash_by_tenant ?? data.by_tenant)
      : [],
    // null = payload carried no pending information (status/jobs/earnings
    // cash block): keep whatever hand-in we already know about.
    pendingHandIns: pendingList,
    pendingHandIn: pendingList && pendingList.length ? pendingList[0] : null,
    currency: data.currency || "MAD",
  };
}

export const useDriverCashStore = defineStore("driverCash", {
  state: () => ({
    // null = unknown (never loaded / backend unavailable); 0 is a real,
    // confirmed "you hold no cash" and renders differently.
    cashHeld: null,
    cap: DRIVER_CASH_DEFAULT_CAP,
    atCap: null, // server flag; null = derive from cashHeld >= cap
    codBlocked: false,
    codBlockReason: "",
    overdue: false,
    deadline: null,
    agedSince: null,
    oldestAgeHours: null,
    pendingTotal: null,
    byTenant: [],
    pendingHandIn: null,
    pendingHandIns: [],
    currency: "MAD",
    loading: false,
    loadError: false,
    unavailable: false, // backend endpoint not there yet (404)
    handInBusy: false,
    handInError: null, // backend error code, mapped to copy by the panel
    lastSyncedAt: null,
    // Stable across retries of the same hand-in intent (same amount), so a
    // lost response cannot create two hand-in codes for one pile of cash.
    _handInKey: null,
    _handInKeyAmount: null,
  }),

  getters: {
    known: (state) => state.cashHeld !== null,
    hasCash: (state) => (state.cashHeld ?? 0) > 0,
    overCap: (state) =>
      state.atCap !== null
        ? state.atCap
        : state.cashHeld !== null && state.cashHeld >= state.cap,
    capRatio: (state) =>
      state.cashHeld === null || !state.cap ? 0 : Math.min(1, Math.max(0, state.cashHeld / state.cap)),
    agedHours: (state) => {
      if (state.oldestAgeHours !== null) return Math.floor(state.oldestAgeHours);
      if (!state.agedSince) return null;
      const ms = Date.now() - Date.parse(state.agedSince);
      return Number.isNaN(ms) ? null : Math.max(0, Math.floor(ms / 3600000));
    },
  },

  actions: {
    _apply(normalized) {
      this.cashHeld = normalized.cashHeld;
      this.cap = normalized.cap;
      this.atCap = normalized.atCap;
      this.codBlocked = normalized.codBlocked;
      this.codBlockReason = normalized.codBlockReason;
      this.overdue = normalized.overdue;
      this.deadline = normalized.deadline;
      this.agedSince = normalized.agedSince;
      this.oldestAgeHours = normalized.oldestAgeHours;
      this.pendingTotal = normalized.pendingTotal;
      this.byTenant = normalized.byTenant;
      if (normalized.pendingHandIns !== null) {
        this.pendingHandIns = normalized.pendingHandIns;
        this.pendingHandIn = normalized.pendingHandIn;
      }
      this.currency = normalized.currency;
      this.unavailable = false;
      this.loadError = false;
      this.lastSyncedAt = new Date().toISOString();
    },

    // Consume the cash block embedded in /driver/status/, /driver/jobs/
    // and /driver/earnings/ payloads. No-op when the block is absent.
    applyCashPayload(data) {
      const normalized = normalizeCashHeld(data);
      if (normalized) this._apply(normalized);
      return normalized;
    },

    async fetchCashHeld() {
      this.loading = true;
      try {
        const { data } = await api.get("/driver/cash-handin/");
        const normalized = normalizeCashHeld(data);
        if (normalized) this._apply(normalized);
        else this.loadError = true;
        return normalized;
      } catch (err) {
        if (err?.response?.status === 404) {
          // Backend half not landed: say so, keep any last-known figures.
          this.unavailable = true;
          this.loadError = false;
        } else {
          // Transient: keep last-known cash figures — a blip must not make
          // the driver think the cash they hold stopped existing.
          this.loadError = true;
        }
        return null;
      } finally {
        this.loading = false;
      }
    },

    /**
     * Start a hand-in for `amount` (partial allowed). Returns the pending
     * hand-in (with the code to show) or null on failure, with handInError
     * holding the backend code for the panel to localize.
     */
    async initiateHandIn(amount, tenantId = null) {
      const value = Number(amount);
      if (!Number.isFinite(value) || value <= 0) {
        this.handInError = "bad_amount";
        return null;
      }
      if (this.cashHeld !== null && value > this.cashHeld) {
        this.handInError = "exceeds_held";
        return null;
      }
      // BE requires tenant_id when cash spans restaurants; with a single
      // tenant in byTenant we can attribute it unambiguously.
      const tenant = tenantId ?? (this.byTenant.length === 1 ? this.byTenant[0].tenant_id : null);
      if (this._handInKeyAmount !== value || !this._handInKey) {
        this._handInKey = newIdempotencyKey();
        this._handInKeyAmount = value;
      }
      this.handInBusy = true;
      this.handInError = null;
      try {
        const { data } = await api.post("/driver/cash-handin/", {
          amount: value.toFixed(2),
          idempotency_key: this._handInKey,
          ...(tenant !== null && tenant !== undefined ? { tenant_id: tenant } : {}),
        });
        this._handInKey = null;
        this._handInKeyAmount = null;
        const normalized = normalizeCashHeld(data);
        if (normalized) this._apply(normalized);
        // POST returns { handin, duplicate, ...cash block }.
        const handin = data?.handin || this.pendingHandIn || null;
        if (handin) {
          this.pendingHandIn = handin;
          if (!this.pendingHandIns.some((h) => h.id === handin.id)) {
            this.pendingHandIns = [handin, ...this.pendingHandIns];
          }
          this.unavailable = false;
        }
        return handin;
      } catch (err) {
        if (err?.response?.status === 404) {
          this.unavailable = true;
          this.handInError = "unavailable";
        } else {
          this.handInError = err?.response?.data?.code || "hand_in_failed";
          // Error body carries the fresh cash block — stay truthful.
          this.applyCashPayload(err?.response?.data);
        }
        return null;
      } finally {
        this.handInBusy = false;
      }
    },

    /** Driver cancels their own pending hand-in. Returns true on success. */
    async cancelHandIn(handInId = null) {
      const id = handInId ?? this.pendingHandIn?.id;
      if (!id || this.handInBusy) return false;
      this.handInBusy = true;
      this.handInError = null;
      try {
        await api.post(`/driver/cash-handin/${id}/cancel/`, {});
        this.pendingHandIns = this.pendingHandIns.filter((h) => h.id !== id);
        this.pendingHandIn = this.pendingHandIns[0] || null;
        await this.fetchCashHeld();
        return true;
      } catch (err) {
        if (err?.response?.status === 404) this.unavailable = true;
        this.handInError = err?.response?.data?.code || "hand_in_failed";
        return false;
      } finally {
        this.handInBusy = false;
      }
    },
  },
});
