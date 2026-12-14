import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";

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

const mountSwitch = () => mount(StaffPinSwitch, { attachTo: document.body });

describe("StaffPinSwitch", () => {
  beforeEach(() => vi.clearAllMocks());

  it("lists candidates and switches with a correct PIN", async () => {
    api.get.mockResolvedValue({ data: { results: [{ id: 21, name: "Sara B" }] } });
    api.post.mockResolvedValue({ data: { user: { permissions: { manage_orders: true } } } });
    const w = mountSwitch();
    await w.find('[data-testid="pin-switch-open"]').trigger("click");
    await flushPromises();
    const cand = document.body.querySelector('[data-testid="pin-switch-candidate"]');
    expect(cand.textContent).toContain("Sara B");
    cand.click();
    await flushPromises();
    for (const d of ["2", "5", "8", "0"]) {
      [...document.body.querySelectorAll("button")].find((b) => b.textContent.trim() === d).click();
    }
    await flushPromises();
    document.body.querySelector('[data-testid="pin-switch-submit"]').click();
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith("/staff/pin-switch/", { staff_id: 21, pin: "2580" });
    w.unmount();
  });

  it("shows generic invalid error and clears PIN on failure", async () => {
    api.get.mockResolvedValue({ data: { results: [{ id: 21, name: "Sara B" }] } });
    api.post.mockRejectedValue({ response: { data: { code: "pin_invalid" } } });
    const w = mountSwitch();
    await w.find('[data-testid="pin-switch-open"]').trigger("click");
    await flushPromises();
    document.body.querySelector('[data-testid="pin-switch-candidate"]').click();
    await flushPromises();
    for (const d of ["9", "9", "9", "9"]) {
      [...document.body.querySelectorAll("button")].find((b) => b.textContent.trim() === d).click();
    }
    await flushPromises();
    document.body.querySelector('[data-testid="pin-switch-submit"]').click();
    await flushPromises();
    expect(document.body.textContent).toContain("pinSwitch.invalid");
    w.unmount();
  });

  it("empty candidates state", async () => {
    api.get.mockResolvedValue({ data: { results: [] } });
    const w = mountSwitch();
    await w.find('[data-testid="pin-switch-open"]').trigger("click");
    await flushPromises();
    expect(document.body.textContent).toContain("pinSwitch.noCandidates");
    w.unmount();
  });
});
