import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";

// Heavy31-D: PIN quick-switch changes the signed-in staff member in
// place on a shared tablet. Owner.* staleCache entries (reservations
// with guest phone/email, staff list, ratings, billing) from the
// previous user must be purged on a successful switch -- heavy30-D
// purged them on sign-out, but a PIN switch never signs out, so a
// lower-permission staffer inherited the previous user's caches.
// A FAILED switch keeps the same user, so caches must survive it.

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k) }),
}));
vi.mock("vue-router", () => ({
  useRouter: () => ({ push: vi.fn().mockResolvedValue(), currentRoute: { value: { name: "waiter" } } }),
}));
vi.mock("../../stores/session", () => ({
  useSessionStore: () => ({ fetchSession: vi.fn().mockResolvedValue() }),
}));
vi.mock("../../stores/toast", () => ({
  useToastStore: () => ({ show: vi.fn() }),
}));
vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn() },
}));

import api from "../../lib/api";
import StaffPinSwitch from "../StaffPinSwitch.vue";

const OWNER_KEY = "resto.cache:host.example:en:owner.reservations";
const PUBLIC_KEY = "resto.cache:host.example:en:menu.categories";

const seedCaches = () => {
  localStorage.clear();
  localStorage.setItem(OWNER_KEY, JSON.stringify({ data: [{ phone: "+212600000000" }] }));
  localStorage.setItem(PUBLIC_KEY, JSON.stringify({ data: [] }));
};

const driveSwitch = async () => {
  const w = mount(StaffPinSwitch, { attachTo: document.body });
  await w.find('[data-testid="pin-switch-open"]').trigger("click");
  await flushPromises();
  document.body.querySelector('[data-testid="pin-switch-candidate"]').click();
  await flushPromises();
  for (const d of ["2", "5", "8", "0"]) {
    [...document.body.querySelectorAll("button")].find((b) => b.textContent.trim() === d).click();
  }
  await flushPromises();
  document.body.querySelector('[data-testid="pin-switch-submit"]').click();
  await flushPromises();
  return w;
};

describe("Heavy31d PIN switch cache purge", () => {
  beforeEach(() => vi.clearAllMocks());

  it("successful switch purges owner.* caches, keeps public ones", async () => {
    seedCaches();
    api.get.mockResolvedValue({ data: { results: [{ id: 21, name: "Sara B" }] } });
    api.post.mockResolvedValue({ data: { user: { permissions: { manage_orders: true } } } });
    const w = await driveSwitch();
    expect(localStorage.getItem(OWNER_KEY)).toBeNull();
    expect(localStorage.getItem(PUBLIC_KEY)).not.toBeNull();
    w.unmount();
  });

  it("failed switch keeps the current user's caches", async () => {
    seedCaches();
    api.get.mockResolvedValue({ data: { results: [{ id: 21, name: "Sara B" }] } });
    api.post.mockRejectedValue({ response: { data: { code: "pin_invalid" } } });
    const w = await driveSwitch();
    expect(localStorage.getItem(OWNER_KEY)).not.toBeNull();
    w.unmount();
  });
});
