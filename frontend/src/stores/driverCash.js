import { defineStore } from "pinia";
import api from "../lib/api";
import { newIdempotencyKey } from "../lib/idempotency";

// ── Driver cash-in-hand (Wave D-A, P0 #1 frontend half) ──────────────────────
// COD cash the driver physically holds and owes the platform/restaurant.
// Until Wave D-A this was invisible: no running total, no cap, no hand-in.
//
// Backend contract (built in parallel — see the Wave D-A report):
//   GET  /driver/cash-held/
//        -> { cash_held, cap, deadline, aged_since, pending_hand_in }
//           cash_held: amount owed (string/number, MAD)
//           cap: per-driver cash cap (default 1000 MAD); at/over cap the
//                backend stops offering new COD jobs until hand-in
//           deadline: ISO hand-in deadline (end of shift/day) or null
//           aged_since: ISO time the oldest unremitted cash was collected
//           pending_hand_in: { id, amount, code, status, expires_at } | null
//   POST /driver/cash-hand-in/ { amount, idempotency_key }
//        -> the pending hand-in { id, amount, code, status, expires_at,
//           cash_held } — the driver shows the code, admin/restaurant
//           confirms the physical cash (admin board), wallet is topped up
//           per the decided settlement model. Partial hand-in is allowed.
//   Admin: GET /admin/driver-cash/ + POST
//          /admin/driver-cash/hand-ins/{id}/confirm/ (AdminDriverCashBoard)
//
// A 404 means the backend half has not landed yet: the panel degrades to an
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
  const cap = _num(data.cap ?? data.cash_cap ?? data.cashCap);
  const pending = data.pending_hand_in ?? data.pendingHandIn ?? data.hand_in ?? null;
  return {
    cashHeld,
    cap: cap !== null && cap > 0 ? cap : DRIVER_CASH_DEFAULT_CAP,
    deadline: data.deadline ?? data.hand_in_deadline ?? null,
    agedSince: data.aged_since ?? data.agedSince ?? data.oldest_collected_at ?? data.aged ?? null,
    pendingHandIn: pending && typeof pending === "object" ? pending : null,
    currency: data.currency || "MAD",
  };
}

export const useDriverCashStore = defineStore("driverCash", {
  state: () => ({
    // null = unknown (never loaded / backend unavailable); 0 is a real,
    // confirmed "you hold no cash" and renders differently.
    cashHeld: null,
    cap: DRIVER_CASH_DEFAULT_CAP,
    deadline: null,
    agedSince: null,
    pendingHandIn: null,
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
    overCap: (state) => state.cashHeld !== null && state.cashHeld >= state.cap,
    capRatio: (state) =>
      state.cashHeld === null || !state.cap ? 0 : Math.min(1, Math.max(0, state.cashHeld / state.cap)),
    agedHours: (state) => {
      if (!state.agedSince) return null;
      const ms = Date.now() - Date.parse(state.agedSince);
      return Number.isNaN(ms) ? null : Math.max(0, Math.floor(ms / 3600000));
    },
  },

  actions: {
    _apply(normalized) {
      this.cashHeld = normalized.cashHeld;
      this.cap = normalized.cap;
      this.deadline = normalized.deadline;
      this.agedSince = normalized.agedSince;
      this.pendingHandIn = normalized.pendingHandIn;
      this.currency = normalized.currency;
      this.unavailable = false;
      this.loadError = false;
      this.lastSyncedAt = new Date().toISOString();
    },

    async fetchCashHeld() {
      this.loading = true;
      try {
        const { data } = await api.get("/driver/cash-held/");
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
    async initiateHandIn(amount) {
      const value = Number(amount);
      if (!Number.isFinite(value) || value <= 0) {
        this.handInError = "bad_amount";
        return null;
      }
      if (this.cashHeld !== null && value > this.cashHeld) {
        this.handInError = "exceeds_held";
        return null;
      }
      if (this._handInKeyAmount !== value || !this._handInKey) {
        this._handInKey = newIdempotencyKey();
        this._handInKeyAmount = value;
      }
      this.handInBusy = true;
      this.handInError = null;
      try {
        const { data } = await api.post("/driver/cash-hand-in/", {
          amount: value.toFixed(2),
          idempotency_key: this._handInKey,
        });
        this._handInKey = null;
        this._handInKeyAmount = null;
        const normalized = normalizeCashHeld(data);
        if (normalized) {
          this._apply(normalized);
          // The response may be the bare hand-in plus cash_held (no
          // pending_hand_in wrapper) — keep the code either way.
          if (!this.pendingHandIn && (data?.code || data?.id)) {
            this.pendingHandIn = data;
          }
        } else {
          // Bare hand-in response: { id, amount, code, status, expires_at }
          this.pendingHandIn = data?.pending_hand_in || data || null;
          const held = _num(data?.cash_held);
          if (held !== null) this.cashHeld = held;
          this.unavailable = false;
        }
        return this.pendingHandIn;
      } catch (err) {
        if (err?.response?.status === 404) {
          this.unavailable = true;
          this.handInError = "unavailable";
        } else {
          this.handInError = err?.response?.data?.code || "hand_in_failed";
        }
        return null;
      } finally {
        this.handInBusy = false;
      }
    },
  },
});
