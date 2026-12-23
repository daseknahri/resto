import { defineStore } from "pinia";
import api from "../lib/api";
import { newIdempotencyKey } from "../lib/idempotency";

// P3 table-session store: floor state, one session bill, split + pay.
// Wallet payments are ONLINE-ONLY (server ledger); cash/card may be queued
// offline by the waiter store -- never queue a wallet debit.
export const SESSION_STATES = [
  "empty", "open", "dining", "billing", "paid", "dirty", "closed",
];

export function nextSessionAction(status) {
  return {
    empty: "open",
    open: "ask-bill",
    dining: "ask-bill",
    billing: "pay",
    paid: "clean",
    dirty: "clean",
    closed: null,
  }[status] ?? null;
}

export const useTableSessionStore = defineStore("tableSession", {
  state: () => ({
    floor: [],
    session: null,
    split: null,
    loading: false,
    error: null,
    lastErrorCode: null,
  }),
  getters: {
    liveTables: (s) => s.floor.filter((t) => t.floor_state !== "empty"),
    pendingRounds: (s) =>
      (s.session?.rounds || []).filter(
        (r) => r.confirm_state === "pending_confirm"
      ),
    balance: (s) => s.session?.bill?.balance ?? "0.00",
  },
  actions: {
    async fetchFloor() {
      this.loading = true;
      try {
        const res = await api.get("/staff/table-sessions/");
        this.floor = Array.isArray(res.data) ? res.data : [];
        this.error = null;
        return this.floor;
      } catch (err) {
        this.error = "floor_load_failed";
        this.lastErrorCode = err?.response?.data?.code ?? null;
        return [];
      } finally {
        this.loading = false;
      }
    },
    async openTable(tableId, covers = 0) {
      const res = await api.post(`/staff/tables/${tableId}/session/open/`, {
        covers,
      });
      this.session = res.data;
      return res.data;
    },
    async fetchSession(sessionId) {
      const res = await api.get(`/staff/table-sessions/${sessionId}/`);
      this.session = res.data;
      return res.data;
    },
    async confirmRound(orderId) {
      const res = await api.post(`/staff/orders/${orderId}/confirm-round/`, {});
      if (this.session) await this.fetchSession(this.session.id);
      return res.data;
    },
    async rejectRound(orderId, reason = "") {
      const res = await api.post(`/staff/orders/${orderId}/reject-round/`, {
        reason,
      });
      if (this.session) await this.fetchSession(this.session.id);
      return res.data;
    },
    async action(sessionId, action, body = {}) {
      const res = await api.post(
        `/staff/table-sessions/${sessionId}/${action}/`,
        body
      );
      this.session = res.data;
      return res.data;
    },
    async fetchSplit(sessionId, mode, params = {}) {
      const res =
        mode === "item"
          ? await api.post(`/staff/table-sessions/${sessionId}/split/`, {
              mode,
              ...params,
            })
          : await api.get(`/staff/table-sessions/${sessionId}/split/`, {
              params: { mode, ...params },
            });
      // Uiux23C: stamp the preview so the panel can refuse a stale
      // split fetched for another table/mode (amounts would lie).
      this.split = { ...res.data, _sessionId: sessionId, _mode: mode };
      return this.split;
    },
    async pay(sessionId, { method, amount = null, splitMode = "full",
      splitKey = "", itemIds = null, shares = null, customerId = null,
      intentKey = null } = {}) {
      method = String(method || "").toLowerCase();
      const body = {
        method,
        split_mode: splitMode,
        split_key: splitKey,
        idempotency_key: intentKey || newIdempotencyKey(),
      };
      if (amount !== null) body.amount = amount;
      if (itemIds) body.item_ids = itemIds;
      if (shares) body.shares = shares;
      if (customerId) body.customer_id = customerId;
      // Offline cash/card queues with the SAME idempotency key (wallet
      // never queues). Network failure queues too; a server 4xx verdict
      // does not (it would only replay the same refusal).
      const queueOffline = async () => {
        if (method === "wallet") return false;
        const { useWaiterStore } = await import("./waiter");
        return useWaiterStore().enqueueSessionOp({
          action: "pay", sessionId, body,
          idempotency_key: body.idempotency_key,
        });
      };
      if (typeof navigator !== "undefined" && navigator.onLine === false) {
        const queued = await queueOffline();
        // Wallet offline is a refusal, not a full queue (harden23-B):
        // naming it queue_full sends the waiter chasing the queue
        // instead of taking cash/card or the guest's phone payment.
        this.lastErrorCode = queued
          ? "queued_offline"
          : method === "wallet" ? "wallet_offline_refused" : "queue_full";
        return { data: null, errorCode: this.lastErrorCode, queued };
      }
      try {
        const res = await api.post(
          `/staff/table-sessions/${sessionId}/pay/`,
          body
        );
        this.session = res.data;
        this.lastErrorCode = null;
        return { data: res.data, errorCode: null };
      } catch (err) {
        if (!err?.response) {
          const queued = await queueOffline();
          this.lastErrorCode = queued
            ? "queued_offline"
            : method === "wallet" ? "wallet_offline_refused" : "queue_full";
          return { data: null, errorCode: this.lastErrorCode, queued };
        }
        this.lastErrorCode = err?.response?.data?.code ?? null;
        return { data: null, errorCode: this.lastErrorCode };
      }
    },
  },
});
