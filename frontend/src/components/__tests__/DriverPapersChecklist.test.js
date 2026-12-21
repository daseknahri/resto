/**
 * DriverPapersChecklist (21 Dec 2026 P0): all four required papers for
 * every vehicle type — moto drivers previously had no upload UI at all.
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k }),
}));

import DriverPapersChecklist from "../DriverPapersChecklist.vue";

describe("DriverPapersChecklist", () => {
  it("renders all four document slots", () => {
    const w = mount(DriverPapersChecklist, { props: { papers: {} } });
    for (const kind of ["id", "licence", "insurance", "registration"]) {
      expect(w.find(`[data-paper="${kind}"]`).exists()).toBe(true);
      expect(w.text()).toContain(`driverDocs.${kind}`);
    }
    expect(w.findAll('input[type="file"]')).toHaveLength(4);
  });

  it("shows submitted state and replace label for uploaded docs", () => {
    const w = mount(DriverPapersChecklist, {
      props: { papers: { id: true, licence: false, insurance: false, registration: false } },
    });
    const idRow = w.find('[data-paper="id"]');
    expect(idRow.text()).toContain("driverDocs.submitted");
    expect(idRow.text()).toContain("driverDocs.replace");
    expect(w.find('[data-paper="licence"]').text()).toContain("driverDocs.upload");
  });

  it("emits upload with the doc kind on file change", async () => {
    const w = mount(DriverPapersChecklist, { props: { papers: {} } });
    const input = w.find('[data-paper="registration"] input[type="file"]');
    await input.trigger("change");
    const emitted = w.emitted("upload");
    expect(emitted).toBeTruthy();
    expect(emitted[0][0]).toBe("registration");
  });

  it("disables inputs while uploading", () => {
    const w = mount(DriverPapersChecklist, {
      props: { papers: {}, uploading: true },
    });
    for (const input of w.findAll('input[type="file"]')) {
      expect(input.element.disabled).toBe(true);
    }
  });
});
