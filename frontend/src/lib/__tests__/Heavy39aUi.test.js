// Heavy39-A UI (25 Dec 2026) — busy-editable residuals from heavy38:
// forms whose payload is snapshotted at submit (or whose success path
// overwrites local state / navigates away) kept every field editable
// while the save was in flight, so mid-flight edits were silently
// lost or the failure error landed against changed fields:
// StepCategories/StepSuperCategories/StepTheme save, OwnerLoyalty,
// OwnerProfile (order-handling + schedule), ReservationPage (+waitlist),
// SignIn/WaiterJoin (main + MFA), CustomerAccountReviews cards.
// Plus banner/toast-only errors -> field-associated (OwnerProfile
// auto-cancel + hours range, WaiterJoin field errors) and re-entry
// guards on the submit handlers.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k) => k,
    formatPrice: (v) => `$${Number(v).toFixed(2)}`,
    formatCurrency: (n, c) => `${c || "MAD"} ${n}`,
    currentLocale: { value: "en" },
  }),
}));

import CustomerAccountReviews from "../../components/CustomerAccountReviews.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

describe("heavy39a CustomerAccountReviews card locked while submitting (mounted)", () => {
  beforeEach(() => { document.body.innerHTML = ""; });

  it("star buttons + comment textarea disable for the submitting order only", () => {
    const order = { order_number: "1001", created_at: "2026-07-01T12:00:00Z", total: 42.5, has_rating: false };
    const other = { order_number: "1002", created_at: "2026-07-01T12:00:00Z", total: 10, has_rating: false };
    const w = mount(CustomerAccountReviews, {
      props: {
        loading: false,
        completedOrders: [order, other],
        pendingReviews: [order, other],
        submittedReviews: [],
        reviewsAvgScore: 0,
        reviewHover: {},
        reviewDrafts: { 1001: { score: 4, comment: "x" }, 1002: { score: 5, comment: "y" } },
        submittingReview: new Set(["1001"]),
        reviewScoreLabels: ["", "Poor", "Fair", "Good", "Great", "Excellent!"],
      },
      global: {
        stubs: {
          RouterLink: { props: ["to"], template: '<a><slot /></a>' },
          AppIcon: { template: "<i />" },
        },
      },
      attachTo: document.body,
    });
    const areas = w.findAll("textarea");
    expect(areas.length).toBe(2);
    expect(areas[0].element.matches(":disabled")).toBe(true);
    expect(areas[1].element.matches(":disabled")).toBe(false);
    const stars = w.findAll("button").filter((b) => b.text() === "★");
    expect(stars.length).toBe(10);
    stars.slice(0, 5).forEach((b) => expect(b.element.matches(":disabled")).toBe(true));
    stars.slice(5).forEach((b) => expect(b.element.matches(":disabled")).toBe(false));
    w.unmount();
  });
});

describe("heavy39a onboarding steps locked while saving", () => {
  it.each([
    "onboarding/StepCategories.vue",
    "onboarding/StepSuperCategories.vue",
  ])("%s body is a fieldset disabled while saving + saveAll re-entry guard", (rel) => {
    const s = read(rel);
    expect(s).toMatch(/<fieldset class="space-y-5 m-0 min-w-0 border-0 p-0" :disabled="saving" :aria-busy="saving">/);
    expect(s).toMatch(/const saveAll = async \(\) => \{\s*if \(saving\.value\) return false;/);
  });

  it("StepTheme body is a fieldset disabled while saving + re-entry guard", () => {
    const s = read("onboarding/StepTheme.vue");
    // Heavy40 A pin flip: lock strengthened to saving||uploading.
    expect(s).toMatch(/<fieldset class="space-y-4 m-0 min-w-0 border-0 p-0" :disabled="saving \|\| uploadingLogo \|\| uploadingHero" :aria-busy="saving \|\| uploadingLogo \|\| uploadingHero">/);
    expect(s).toMatch(/if \(saving\.value \|\| uploadingLogo\.value \|\| uploadingHero\.value \|\| !profileLoaded\.value\) return;/);
  });
});

describe("heavy39a OwnerLoyalty / OwnerProfile locked while saving", () => {
  it("OwnerLoyalty settings fieldset + save re-entry guard", () => {
    const s = read("pages/OwnerLoyalty.vue");
    expect(s).toMatch(/<fieldset class="space-y-5 m-0 min-w-0 border-0 p-0" :disabled="saving" :aria-busy="saving">/);
    expect(s).toMatch(/const save = async \(\) => \{\s*if \(saving\.value\) return;/);
  });

  it("OwnerProfile order-handling + schedule fieldsets + guards", () => {
    const s = read("pages/OwnerProfile.vue");
    expect(s).toMatch(/<fieldset class="space-y-4 m-0 min-w-0 border-0 p-0" :disabled="ohSaving" :aria-busy="ohSaving">/);
    expect(s).toMatch(/<fieldset class="space-y-4 m-0 min-w-0 border-0 p-0" :disabled="scheduleSaving" :aria-busy="scheduleSaving">/);
    expect(s).toMatch(/const saveOrderHandling = async \(\) => \{\s*if \(ohSaving\.value\) return;/);
    expect(s).toMatch(/const saveSchedule = async \(\) => \{\s*if \(scheduleSaving\.value\) return;/);
  });

  it("OwnerProfile auto-cancel error is field-associated, not status-only", () => {
    const s = read("pages/OwnerProfile.vue");
    expect(s).toMatch(/id="oh-sla"[\s\S]{0,420}?:aria-describedby="ohInvalidAutoCancel \? 'oh-status' : undefined"/);
    expect(s).toMatch(/id="oh-autocancel"[\s\S]{0,420}?:aria-describedby="ohInvalidAutoCancel \? 'oh-status' : undefined"/);
    expect(s).toMatch(/id="oh-status"[^>]*:role="ohInvalidAutoCancel \? 'alert' : 'status'"/);
    expect(s).toMatch(/ohInvalidAutoCancel\.value = true;/);
  });

  it("OwnerProfile hours-range error is field-associated, not toast-only", () => {
    const s = read("pages/OwnerProfile.vue");
    expect(s).toMatch(/:aria-invalid="scheduleInvalidKey === day\.key \? 'true' : undefined"/);
    expect(s).toMatch(/:aria-describedby="scheduleInvalidKey === day\.key \? 'schedule-status' : undefined"/);
    expect(s).toMatch(/id="schedule-status"[^>]*:role="scheduleInvalidKey \? 'alert' : 'status'"/);
    expect(s).toMatch(/scheduleInvalidKey\.value = invalidDay\.key;/);
  });
});

describe("heavy39a ReservationPage locked while submitting", () => {
  const s = read("pages/ReservationPage.vue");
  it("form fieldset disabled while submitting or after success + guard", () => {
    expect(s).toMatch(/<fieldset class="m-0 min-w-0 border-0 p-0" :disabled="lead\.submitting \|\| submitted" :aria-busy="lead\.submitting">/);
    expect(s).toMatch(/if \(submitted\.value \|\| lead\.submitting\) return;/);
  });
  it("waitlist form fieldset disabled while joining (cancel locked too)", () => {
    expect(s).toMatch(/<fieldset v-else class="space-y-3 m-0 min-w-0 border-0 p-0" :disabled="joiningWaitlist" :aria-busy="joiningWaitlist">/);
  });
});

describe("heavy39a SignIn / WaiterJoin locked while loading", () => {
  it("SignIn main + MFA fieldsets disabled while session.loading + guards", () => {
    const s = read("pages/SignIn.vue");
    const locks = s.match(/<fieldset class="space-y-5 m-0 min-w-0 border-0 p-0" :disabled="session\.loading" :aria-busy="session\.loading">/g) || [];
    expect(locks.length).toBe(2);
    expect(s).toMatch(/const submit = async \(\) => \{\s*if \(session\.loading\) return;/);
    expect(s).toMatch(/const submitMfa = async \(\) => \{\s*if \(session\.loading\) return;/);
  });

  it("WaiterJoin main + MFA fieldsets disabled while loading/success + guards", () => {
    const s = read("pages/WaiterJoin.vue");
    const locks = s.match(/<fieldset class="space-y-4 m-0 min-w-0 border-0 p-0" :disabled="loading \|\| success" :aria-busy="loading">/g) || [];
    expect(locks.length).toBe(2);
    expect(s).toMatch(/const submit = async \(\) => \{\s*if \(loading\.value \|\| success\.value\) return;/);
    expect(s).toMatch(/const submitMfa = async \(\) => \{\s*if \(loading\.value \|\| success\.value\) return;/);
  });

  it("WaiterJoin field errors are named by their inputs", () => {
    const s = read("pages/WaiterJoin.vue");
    expect(s).toMatch(/:aria-describedby="fieldErrors\.email \? 'waiter-email-error' : undefined"/);
    expect(s).toMatch(/id="waiter-email-error"[^>]*role="alert"/);
    expect(s).toMatch(/:aria-describedby="fieldErrors\.password \? 'waiter-password-error' : undefined"/);
    expect(s).toMatch(/id="waiter-password-error"[^>]*role="alert"/);
    expect(s).toMatch(/:aria-describedby="mfaError \? 'waiter-mfa-error' : undefined"/);
    expect(s).toMatch(/id="waiter-mfa-error"[^>]*role="alert"/);
  });
});
