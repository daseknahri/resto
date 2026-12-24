// Heavy32-D: sign-in after session expiry inherited the previous
// user's owner.* staleCache entries (reservations with guest
// phone/email, staff list, billing) on a shared device. Heavy30-D
// purged on sign-out and heavy31-D on PIN switch, but expiry has
// neither: the next sign-in (password or MFA completion) must purge
// before the new user's pages render, and fetchSession discovering
// an expired/anonymous session must purge too. A failed sign-in or
// an MFA-required 202 (not signed in yet) keeps caches until the
// authentication actually completes. Public caches survive.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn() },
  extractApiErrorMessage: (err, fallback) => fallback,
}));
vi.mock("../../i18n/translate", () => ({ translate: (k) => k }));

import api from "../../lib/api";
import { useSessionStore } from "../../stores/session";

const OWNER_KEY = "resto.cache:host.example:en:owner.reservations";
const PUBLIC_KEY = "resto.cache:host.example:en:menu.categories";

const seed = () => {
  localStorage.clear();
  localStorage.setItem(OWNER_KEY, JSON.stringify({ data: [{ phone: "+212600000000" }] }));
  localStorage.setItem(PUBLIC_KEY, JSON.stringify({ data: [] }));
};

describe("Heavy32d sign-in cache purge", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
    seed();
  });

  it("successful signIn purges owner.* caches, keeps public ones", async () => {
    api.post.mockResolvedValue({ status: 200, data: { user: { id: 9 } } });
    await useSessionStore().signIn("owner@example.com", "secret");
    expect(localStorage.getItem(OWNER_KEY)).toBeNull();
    expect(localStorage.getItem(PUBLIC_KEY)).not.toBeNull();
  });

  it("MFA-required 202 keeps caches until verifyMfa succeeds", async () => {
    api.post.mockResolvedValueOnce({ status: 202, data: { mfa_required: true } });
    const store = useSessionStore();
    const res = await store.signIn("owner@example.com", "secret");
    expect(res.mfaRequired).toBe(true);
    expect(localStorage.getItem(OWNER_KEY)).not.toBeNull();
    api.post.mockResolvedValueOnce({ status: 200, data: { user: { id: 9 } } });
    await store.verifyMfa({ code: "123456" });
    expect(localStorage.getItem(OWNER_KEY)).toBeNull();
    expect(localStorage.getItem(PUBLIC_KEY)).not.toBeNull();
  });

  it("failed signIn keeps caches", async () => {
    api.post.mockRejectedValue({ response: { status: 401 } });
    await expect(useSessionStore().signIn("a@b.c", "wrong")).rejects.toBeTruthy();
    expect(localStorage.getItem(OWNER_KEY)).not.toBeNull();
  });

  it("fetchSession finding an expired session purges owner.* caches", async () => {
    api.get.mockResolvedValue({ data: { authenticated: false, user: null } });
    await useSessionStore().fetchSession(true);
    expect(localStorage.getItem(OWNER_KEY)).toBeNull();
    expect(localStorage.getItem(PUBLIC_KEY)).not.toBeNull();
  });

  it("fetchSession with a live session keeps caches", async () => {
    api.get.mockResolvedValue({
      data: { authenticated: true, user: { id: 9, role: "tenant_owner", tenant: 3 } },
    });
    await useSessionStore().fetchSession(true);
    expect(localStorage.getItem(OWNER_KEY)).not.toBeNull();
  });
});
