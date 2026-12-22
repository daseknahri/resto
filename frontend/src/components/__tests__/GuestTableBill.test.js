/**
 * GuestTableBill (21 Dec 2026 P1): participant-token proof renders the
 * redacted own bill (pending state, ask-bill, wallet own-share);
 * slug-only payload renders nothing; token travels as header only.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const get = vi.fn();
const post = vi.fn();
vi.mock("../../lib/api", () => ({
  default: { get: (...a) => get(...a), post: (...a) => post(...a) },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, params) => (params?.amount ? `${k}:${params.amount}` : k),
    formatPrice: (n) => `${Number(n).toFixed(2)} MAD`,
  }),
}));

import GuestTableBill from "../GuestTableBill.vue";
import { useCartStore } from "../../stores/cart";

const payload = {
  table_label: "Table 7",
  table_slug: "t7",
  status: "dining",
  own: { label: "Guest 1", seat: 0, signed: true },
  bill: { total: "50.00", balance: "90.00", own_share: "50.00", own_pending_total: "80.00" },
  rounds: [
    {
      order_id: 1, round_number: 1, status: "pending",
      confirm_state: "pending_confirm", total: "80.00",
      items: [{ id: 11, dish_name: "Tagine", qty: 1, amount: "80.00", is_voided: false, is_comped: false }],
    },
  ],
};

describe("GuestTableBill", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    get.mockReset();
    post.mockReset();
  });

  it("renders own bill + pending state and sends token as header only", async () => {
    const cart = useCartStore();
    cart.setTableContext("Table 7", "t7");
    const token = cart.ensureParticipantToken("t7");
    expect(token.length).toBeGreaterThanOrEqual(32);
    get.mockResolvedValue({ data: payload });
    const w = mount(GuestTableBill, { props: { tableSlug: "t7" } });
    await flushPromises();
    expect(get).toHaveBeenCalledWith("/table-session/t7/", {
      headers: { "X-Participant-Token": token },
    });
    expect(w.find('[data-testid="guest-table-bill"]').exists()).toBe(true);
    expect(w.find('[data-testid="guest-pending-confirm"]').exists()).toBe(true);
    expect(w.text()).toContain("Tagine");
    expect(w.text()).toContain("tableSession.guestOwnShare");
  });

  it("slug-only payload renders nothing", async () => {
    get.mockResolvedValue({
      data: { table_label: "Table 7", table_slug: "t7", floor_state: "dining", signed: false },
    });
    const w = mount(GuestTableBill, { props: { tableSlug: "t7" } });
    await flushPromises();
    expect(w.find('[data-testid="guest-table-bill"]').exists()).toBe(false);
  });

  it("ask-bill and pay-wallet post with header; wallet pays own share", async () => {
    const cart = useCartStore();
    cart.setTableContext("Table 7", "t7");
    const token = cart.ensureParticipantToken("t7");
    get.mockResolvedValue({ data: payload });
    post.mockResolvedValue({ data: { ...payload, status: "billing" } });
    const w = mount(GuestTableBill, { props: { tableSlug: "t7" } });
    await flushPromises();
    await w.find('[data-testid="guest-ask-bill"]').trigger("click");
    await flushPromises();
    expect(post).toHaveBeenCalledWith(
      "/table-session/t7/ask-bill/", {},
      { headers: { "X-Participant-Token": token } },
    );
    await w.find('[data-testid="guest-pay-wallet"]').trigger("click");
    await flushPromises();
    const payCall = post.mock.calls.find(([url]) => url.includes("pay-wallet"));
    expect(payCall[1].amount).toBe("50.00");
    expect(payCall[1].idempotency_key).toBeTruthy();
    expect(payCall[2]).toEqual({ headers: { "X-Participant-Token": token } });
  });
});

describe("GuestTableBill wallet-pay idempotency (next11 B)", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    get.mockReset();
    post.mockReset();
  });

  it("timeout retry reuses the key; success mints a fresh one", async () => {
    get.mockResolvedValue({ data: payload });
    post
      .mockRejectedValueOnce(new Error("network down"))
      .mockResolvedValue({ data: { ...payload, status: "billing" } });
    const w = mount(GuestTableBill, { props: { tableSlug: "t7" } });
    await flushPromises();
    await w.find('[data-testid="guest-pay-wallet"]').trigger("click");
    await flushPromises();
    await w.find('[data-testid="guest-pay-wallet"]').trigger("click");
    await flushPromises();
    await w.find('[data-testid="guest-pay-wallet"]').trigger("click");
    await flushPromises();
    const keys = post.mock.calls.map(([, body]) => body.idempotency_key);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
  });
});

describe("cart participant token lifecycle", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it("mints once per table, clears on table change and clear", () => {
    const cart = useCartStore();
    cart.setTableContext("Table 7", "t7");
    const a = cart.ensureParticipantToken("t7");
    expect(cart.ensureParticipantToken("t7")).toBe(a);
    expect(cart.participantTokenFor("t8")).toBe("");
    cart.setTableContext("Table 8", "t8");
    expect(cart.participantToken).toBe("");
    const b = cart.ensureParticipantToken("t8");
    expect(b).not.toBe(a);
    cart.clearTableContext();
    expect(cart.participantToken).toBe("");
    expect(localStorage.getItem(`cart:participant:${window.location.hostname}`)).toBeNull();
  });

  it("stored token for another table is dropped on load", () => {
    localStorage.setItem(`cart:table:${window.location.hostname}`, "Table 7");
    localStorage.setItem(`cart:table-slug:${window.location.hostname}`, "t7");
    localStorage.setItem(`cart:table-at:${window.location.hostname}`, String(Date.now()));
    localStorage.setItem(
      `cart:participant:${window.location.hostname}`,
      JSON.stringify({ slug: "t8", token: "deadbeef".repeat(8) }),
    );
    setActivePinia(createPinia());
    const cart = useCartStore();
    expect(cart.participantToken).toBe("");
  });
});
