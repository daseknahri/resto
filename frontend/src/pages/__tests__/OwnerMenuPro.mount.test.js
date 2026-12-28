/**
 * Mount smoke test for OwnerMenuPro.vue (Menu Pro hub, 28 Dec 2026).
 * The hub is pure composition: readiness checklist + step deep-links + QR
 * card, all reused components (stubbed here). This pins that the page
 * renders all six steps in order with the right hrefs and never links a
 * P1 owner into a blocked/wallet surface.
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
  it("renders the six steps in go-live order with existing-editor hrefs", () => {
    wrapper = mount();
    const hrefs = wrapper
      .findAll("li a")
      .map((a) => a.attributes("href"));
    expect(hrefs).toEqual([
      "/owner/menu-builder?tab=dishes",
      "/owner/profile?tab=theme",
      "/owner/profile",
      "/owner/profile?tab=publish",
      "/browse",
      "/owner/menu-analytics",
    ]);
  });

  it("opens only the public preview in a new tab", () => {
    wrapper = mount();
    const links = wrapper.findAll("li a");
    expect(links.map((a) => a.attributes("target"))).toEqual([
      undefined,
      undefined,
      undefined,
      undefined,
      "_blank",
      undefined,
    ]);
  });

  it("reuses the readiness checklist and QR card instead of rebuilding them", () => {
    wrapper = mount();
    expect(wrapper.findComponent({ name: "OwnerDashboardReadiness" }).exists()).toBe(true);
    expect(wrapper.findComponent({ name: "MenuQrCard" }).exists()).toBe(true);
  });
});
