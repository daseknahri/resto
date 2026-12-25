// Heavy53-A UI (25 Dec 2026) — carried residuals from heavy52-A:
// AdminConsole mutations writing local lists without refetch could be
// overwritten by a fetch already in flight (removeLead filter, plan-flag
// save row write); unarmed confirms (provision, removeLead,
// decideUpgradeRequest, close-delivery discard) set busy only after the
// dialog so a double click opened two dialogs / both mutations ran, and
// opening another tenant during the discard confirm let the close land on
// the new tenant's drawer; per-row loading maps (export/import/preview/
// resend/package) had no same-row guard, a stale preview landed after the
// domain suffix changed, and a slow resend overwrote a newer onboarding
// package (wrong tenant's activation package on screen).
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const adminGetQ = [];
const adminMutQ = [];
const defer = (q, url) => new Promise((res, rej) => q.push({ url, res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));
vi.mock("../../lib/adminApi", () => ({
  default: {
    get: vi.fn((url) => defer(adminGetQ, url)),
    post: vi.fn((url) => defer(adminMutQ, url)),
    patch: vi.fn((url) => defer(adminMutQ, url)),
    put: vi.fn((url) => defer(adminMutQ, url)),
    delete: vi.fn((url) => defer(adminMutQ, url)),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatPrice: (n) => `${Number(n).toFixed(2)} MAD`,
    formatNumber: (v) => String(v),
    formatDateTime: () => "",
    currentLocale: { value: "en" },
  }),
}));
const confirmQ = [];
const confirmMock = vi.fn(() => defer(confirmQ, "confirm"));
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
const promptQ = [];
const promptMock = vi.fn(() => defer(promptQ, "prompt"));
vi.mock("../../composables/usePromptModal", () => ({
  usePromptModal: () => ({ prompt: promptMock }),
}));
vi.mock("../../composables/useFocusTrap", () => ({ useFocusTrap: () => {} }));
vi.mock("../../lib/idempotency", () => ({ newIdempotencyKey: () => "test-idem-key" }));
vi.mock("../../lib/qr", () => ({ loadQRCode: vi.fn() }));

import adminApi from "../../lib/adminApi";
import AdminConsole from "../../pages/AdminConsole.vue";

const btns = (w, text) => w.findAll("button").filter((b) => b.text().trim() === text);
const btn = (w, text) => btns(w, text)[0];
let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  RouterLink: { template: "<a><slot /></a>" },
};

beforeEach(() => {
  adminGetQ.length = 0; adminMutQ.length = 0;
  confirmQ.length = 0; promptQ.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
});
afterEach(() => { wrappers.forEach((w) => w.unmount()); wrappers = []; });

const gets = (frag) => adminGetQ.filter((e) => e.url.includes(frag));
const muts = (frag) => adminMutQ.filter((e) => e.url.includes(frag));
const lead = (id, name, status = "new") => ({ id, name, status, email: `${name}@x.io`, phone: "0600", source: "web", notes: "" });
const tenant = (id, name) => ({
  id, name, slug: name.toLowerCase(), lifecycle_status: "active", plan_code: "pro",
  plan_name: "Pro", owner_email: `${name}@x.io`, created_at: "2026-12-01T00:00:00Z",
});
const mountConsole = async ({ leads = [], upgrade = [] } = {}) => {
  const w = track(shallowMount(AdminConsole, { global: { stubs } }));
  await flushPromises();
  gets("/leads/")[0].res({ data: leads });
  gets("/admin-tier-upgrade-requests/")[0].res({ data: upgrade });
  await flushPromises(); await flushPromises();
  return w;
};
const goTenants = async (w, tenants) => {
  await btn(w, "adminConsole.tenantLifecycleControls").trigger("click");
  await flushPromises();
  gets("/admin-tenants/").at(-1).res({
    data: { results: tenants, pagination: { page: 1, total: tenants.length, total_pages: 1, has_next: false, has_prev: false } },
  });
  await flushPromises(); await flushPromises();
};
const rawClick = (el) => el.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
const suffixInput = (w) => w.find('input[aria-label="adminConsole.suffixOptional"]');
const deliveryPayload = (fee) => ({ data: { delivery: { delivery_fee: fee, delivery_base_fee: 0, delivery_per_km: 0, delivery_free_over: 0, delivery_minimum_order: 0, delivery_radius_km: null, delivery_zone_description: "", delivery_commission_pct: 0, marketplace_commission_pct: 0, platform_delivery_enabled: false } } });
const openDeliveryDirty = async (w) => {
  await btns(w, "adminConsole.delivery.button")[0].trigger("click");
  await flushPromises();
  gets("/delivery/")[0].res(deliveryPayload(11));
  await flushPromises(); await flushPromises();
  const drawer = w.findComponent({ name: "AdminConsoleDeliveryPricingDrawer" });
  drawer.vm.$emit("update:form", { ...drawer.props("form"), delivery_fee: 99 });
  await flushPromises();
  return drawer;
};

describe("heavy53-a AdminConsole armed confirms", () => {
  it("provision: double click opens one confirm, one PUT", async () => {
    const w = await mountConsole({ leads: [lead(1, "LeadA")] });
    await btn(w, "adminConsole.provision").trigger("click");
    const again = btn(w, "adminConsole.provision") || btn(w, "adminConsole.provisioning");
    await again.trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmQ[0].res(true);
    await flushPromises();
    expect(adminApi.put).toHaveBeenCalledTimes(1);
    muts("/lead-provision/")[0].res({ data: {} });
    await flushPromises();
    gets("/leads/").at(-1).res({ data: [] });
    await flushPromises();
  });

  it("provision: suffix captured before the confirm, not re-read after", async () => {
    const w = await mountConsole({ leads: [lead(1, "LeadA")] });
    await suffixInput(w).setValue("old.example.com");
    await flushPromises();
    await btn(w, "adminConsole.provision").trigger("click");
    await flushPromises();
    await suffixInput(w).setValue("new.example.com");
    await flushPromises();
    confirmQ[0].res(true);
    await flushPromises();
    expect(adminApi.put).toHaveBeenCalledTimes(1);
    expect(adminApi.put.mock.calls[0][1].domain_suffix).toBe("old.example.com");
    muts("/lead-provision/")[0].res({ data: {} });
    await flushPromises();
    gets("/leads/").at(-1).res({ data: [] });
    await flushPromises();
  });

  it("removeLead: double click opens one confirm, one DELETE", async () => {
    const w = await mountConsole({ leads: [lead(1, "LeadA")] });
    await btn(w, "adminConsole.archive").trigger("click");
    const again = btn(w, "adminConsole.archive") || btn(w, "adminConsole.archiving");
    await again.trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmQ[0].res(true);
    await flushPromises();
    expect(adminApi.delete).toHaveBeenCalledTimes(1);
    muts("/leads/")[0].res({ data: {} });
    await flushPromises(); await flushPromises();
    expect(w.text()).not.toContain("LeadA");
  });

  it("decideUpgradeRequest: double click reject opens one prompt, one PUT", async () => {
    const req = { id: 7, tenant_slug: "upgrade-a", status: "pending", current_plan_name: "A", target_plan_name: "B", payment_method: "cash", requested_at: "2026-12-01T00:00:00Z" };
    const w = await mountConsole({ upgrade: [req] });
    await btns(w, "adminConsole.reject")[0].trigger("click");
    await btns(w, "adminConsole.reject")[0].trigger("click");
    await flushPromises();
    expect(promptMock).toHaveBeenCalledTimes(1);
    promptQ[0].res("reason");
    await flushPromises();
    expect(adminApi.put).toHaveBeenCalledTimes(1);
    muts("/decision/")[0].res({ data: { detail: "ok" } });
    await flushPromises();
    gets("/admin-tier-upgrade-requests/").at(-1).res({ data: [] });
    await flushPromises();
  });

  it("close delivery: discard double-click opens one confirm", async () => {
    const w = await mountConsole();
    await goTenants(w, [tenant(1, "TenantA")]);
    const drawer = await openDeliveryDirty(w);
    drawer.vm.$emit("close");
    drawer.vm.$emit("close");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmQ[0].res(true);
    await flushPromises(); await flushPromises();
    expect(w.findComponent({ name: "AdminConsoleDeliveryPricingDrawer" }).props("open")).toBe(false);
  });

  it("close delivery: opening another tenant during discard confirm is blocked", async () => {
    const w = await mountConsole();
    await goTenants(w, [tenant(1, "TenantA"), tenant(2, "TenantB")]);
    const drawer = await openDeliveryDirty(w);
    drawer.vm.$emit("close");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    await btns(w, "adminConsole.delivery.button")[1].trigger("click");
    await flushPromises();
    // No tenant B delivery GET while tenant A's discard confirm is open,
    // so resolving it cannot close tenant B's drawer.
    expect(gets("/delivery/")).toHaveLength(1);
    confirmQ[0].res(true);
    await flushPromises(); await flushPromises();
    const after = w.findComponent({ name: "AdminConsoleDeliveryPricingDrawer" });
    expect(after.props("open")).toBe(false);
    expect(after.props("tenant").id).toBe(1);
  });

  it("retryProvisioningJob: double emit opens one provision confirm", async () => {
    const w = await mountConsole();
    await btn(w, "adminConsole.reservationFollowUpSla").trigger("click");
    await flushPromises();
    gets("/admin-reservation-alerts/")[0].res({ data: { results: [], counts: {}, thresholds: {} } });
    gets("/admin-audit-logs/")[0].res({ data: { results: [], pagination: { page: 1, total: 0, total_pages: 1 } } });
    gets("/provision-jobs/")[0].res({ data: [{ id: 9, lead_id: 5, lead_name: "RetryLead" }], headers: {} });
    await flushPromises(); await flushPromises();
    const jobsStub = w.findComponent({ name: "AdminConsoleProvisioningJobs" });
    jobsStub.vm.$emit("retry", { id: 9, lead_id: 5, lead_name: "RetryLead" });
    jobsStub.vm.$emit("retry", { id: 9, lead_id: 5, lead_name: "RetryLead" });
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmQ[0].res(false);
    await flushPromises();
    gets("/provision-jobs/").at(-1).res({ data: [], headers: {} });
    await flushPromises();
  });
});

describe("heavy53-a AdminConsole mutation vs in-flight fetch", () => {
  it("removeLead: in-flight leads fetch does not resurrect the archived lead", async () => {
    const w = await mountConsole({ leads: [lead(1, "LeadA"), lead(2, "LeadB")] });
    await btns(w, "adminConsole.archive")[0].trigger("click");
    await flushPromises();
    confirmQ[0].res(true);
    await flushPromises();
    // Refresh fetch starts while the DELETE is in flight; its snapshot can
    // predate the archive.
    await btn(w, "common.refresh").trigger("click");
    await flushPromises();
    expect(gets("/leads/")).toHaveLength(2);
    muts("/leads/")[0].res({ data: {} });
    await flushPromises(); await flushPromises();
    expect(w.text()).not.toContain("LeadA");
    // The refresh fetch started before the DELETE lands with the old list.
    gets("/leads/")[1].res({ data: [lead(1, "LeadA"), lead(2, "LeadB")] });
    gets("/admin-tier-upgrade-requests/").at(-1).res({ data: [] });
    await flushPromises(); await flushPromises();
    expect(w.text()).not.toContain("LeadA");
    expect(w.text()).toContain("LeadB");
  });

  it("plan flag save: in-flight flags fetch does not overwrite the saved row", async () => {
    const w = await mountConsole();
    await btn(w, "adminConsole.planFeatureFlags").trigger("click");
    await flushPromises();
    const rows = (key) => ({ data: { plans: [{ plan_code: "pro", plan_name: "Pro", plan_is_active: true, feature_flags: [{ key, label: key, enabled: true, config: null }] }] } });
    gets("/admin-plan-feature-flags/")[0].res(rows("flag-a"));
    await flushPromises(); await flushPromises();
    for (const b of btns(w, "adminConsole.show")) await b.trigger("click");
    await flushPromises();
    await btn(w, "adminConsole.saveFlag").trigger("click");
    await flushPromises();
    confirmQ[0].res(true);
    await flushPromises();
    expect(adminApi.put).toHaveBeenCalledTimes(1);
    // Refresh fetch starts while the save PUT is in flight.
    await btn(w, "common.refresh").trigger("click");
    await flushPromises();
    expect(gets("/admin-plan-feature-flags/")).toHaveLength(2);
    muts("/admin-plan-feature-flags/")[0].res({
      data: { plan: { plan_code: "pro", plan_name: "Pro", plan_is_active: true, feature_flags: [{ key: "flag-saved", label: "flag-saved", enabled: true, config: null }] } },
    });
    await flushPromises(); await flushPromises();
    gets("/admin-plan-feature-flags/")[1].res(rows("flag-old"));
    await flushPromises(); await flushPromises();
    expect(w.text()).toContain("flag-saved");
    expect(w.text()).not.toContain("flag-old");
  });
});

describe("heavy53-a AdminConsole per-row loading maps", () => {
  it("export: double click same tenant exports once", async () => {
    const w = await mountConsole();
    await goTenants(w, [tenant(1, "TenantA")]);
    await btn(w, "adminConsole.showTools").trigger("click");
    await flushPromises();
    const exportBtn = btn(w, "adminConsole.exportSettings");
    await exportBtn.trigger("click");
    rawClick(exportBtn.element);
    await flushPromises();
    await flushPromises();
    expect(gets("/settings-export/")).toHaveLength(1);
  });

  it("import: second file same tenant while dry-run in flight is blocked", async () => {
    const w = await mountConsole();
    await goTenants(w, [tenant(1, "TenantA")]);
    await btn(w, "adminConsole.showTools").trigger("click");
    await flushPromises();
    const input = w.find('input[type="file"]');
    const pick = async () => {
      const file = new File(['{"a":1}'], "settings.json", { type: "application/json" });
      Object.defineProperty(input.element, "files", { value: [file], configurable: true });
      await input.trigger("change");
      await new Promise((r) => setTimeout(r, 20));
      await flushPromises();
    };
    await pick();
    expect(muts("/settings-import/")).toHaveLength(1);
    await pick();
    expect(muts("/settings-import/")).toHaveLength(1);
  });

  it("preview: double click same lead checks once", async () => {
    const w = await mountConsole({ leads: [lead(1, "LeadA")] });
    const checkBtn = btn(w, "adminConsole.check");
    await checkBtn.trigger("click");
    rawClick(checkBtn.element);
    await flushPromises();
    expect(gets("/lead-provision-preview/")).toHaveLength(1);
    gets("/lead-provision-preview/")[0].res({ data: { input_domain: "leada.example.com", collision: false, resolved_slug: "leada" } });
    await flushPromises();
  });

  it("preview: stale preview does not land after the domain suffix changes", async () => {
    const w = await mountConsole({ leads: [lead(1, "LeadA")] });
    await btn(w, "adminConsole.check").trigger("click");
    await flushPromises();
    await suffixInput(w).setValue("other.example.com");
    await flushPromises();
    gets("/lead-provision-preview/")[0].res({ data: { input_domain: "stale-domain.example.com", collision: false, resolved_slug: "leada" } });
    await flushPromises(); await flushPromises();
    expect(w.text()).not.toContain("stale-domain.example.com");
  });

  const mountLiveLeads = async () => {
    const leads = [lead(1, "LeadA", "live"), lead(2, "LeadB", "live")];
    const w = await mountConsole({ leads });
    const select = w.findAll("select").find((s) => s.html().includes("leadFilterActionable"));
    await select.setValue("all");
    await flushPromises();
    gets("/leads/").at(-1).res({ data: leads });
    await flushPromises(); await flushPromises();
    return w;
  };

  it("resend: double click same lead posts once", async () => {
    const w = await mountLiveLeads();
    const resendBtn = btns(w, "adminConsole.resendActivation")[0];
    await resendBtn.trigger("click");
    rawClick(resendBtn.element);
    await flushPromises();
    expect(muts("/lead-resend-activation/")).toHaveLength(1);
  });

  it("package: double click same lead loads once", async () => {
    const w = await mountLiveLeads();
    const packageBtn = btns(w, "adminConsole.loadPackage")[0];
    await packageBtn.trigger("click");
    rawClick(packageBtn.element);
    await flushPromises();
    expect(gets("/lead-onboarding-package/")).toHaveLength(1);
  });

  it("slow resend does not overwrite the newer onboarding package", async () => {
    const w = await mountLiveLeads();
    await btns(w, "adminConsole.resendActivation")[0].trigger("click");
    await btns(w, "adminConsole.loadPackage")[1].trigger("click");
    await flushPromises();
    gets("/lead-onboarding-package/")[0].res({ data: { tenant: { name: "TenantB" }, tenant_url: "https://b.example.com" } });
    await flushPromises(); await flushPromises();
    muts("/lead-resend-activation/")[0].res({ data: { tenant: { name: "TenantA" }, tenant_url: "https://a.example.com" } });
    await flushPromises(); await flushPromises();
    gets("/leads/").at(-1).res({ data: [lead(1, "LeadA", "live"), lead(2, "LeadB", "live")] });
    await flushPromises(); await flushPromises();
    const pkg = w.findComponent({ name: "AdminConsoleOnboardingPackage" });
    expect(pkg.exists()).toBe(true);
    expect(pkg.props("lastProvision").tenant.name).toBe("TenantB");
  });
});
