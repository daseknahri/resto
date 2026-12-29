/**
 * Mount smoke test for OwnerMenuPro.vue (Menu Pro hub, 28 Dec; single-list
 * hardening 29 Dec 2026). The hub is pure composition: ONE derived list
 * (readiness checklist, hub variant) + QR card. The old static six-step
 * list duplicated the checklist with a different mapping and no done
 * state — this pins that it stays deleted: no step <li> links of its own,
 * readiness receives hub=true, QR card anchored for the share row.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { shallowMount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k }),
}));

import OwnerMenuPro from "../OwnerMenuPro.vue";

let wrapper;
afterEach(() => wrapper?.unmount());

const mount = () =>
  shallowMount(OwnerMenuPro, {
    global: {
      stubs: {
        RouterLink: {
          props: ["to"],
          template: '<a :href="to"><slot /></a>',
        },
      },
    },
  });

describe("OwnerMenuPro hub", () => {
  it("renders one derived list (hub variant), no duplicate static steps", () => {
    wrapper = mount();
    const readiness = wrapper.findComponent({ name: "OwnerDashboardReadiness" });
    expect(readiness.exists()).toBe(true);
    expect(readiness.props("hub")).toBe(true);
    // No hub-owned step list competing with the checklist derivation.
    expect(wrapper.findAll("li")).toHaveLength(0);
    expect(wrapper.findAll("ol")).toHaveLength(0);
  });

  it("keeps the QR card anchored as the share surface", () => {
    wrapper = mount();
    expect(wrapper.findComponent({ name: "MenuQrCard" }).exists()).toBe(true);
    expect(wrapper.find("#menu-pro-qr").exists()).toBe(true);
  });
});
