import { describe, it, expect } from "vitest";
import { isAdminRoutePath, shouldNormalizeDevHost } from "../runtimeHost";
import { resolveBaseURL } from "../api";
import { DRIVER_LOCALE_OPTIONS, DRIVER_DEFAULT_LOCALE } from "../../i18n/config";

describe("admin dev-host routing", () => {
  it("keeps admin routes on bare localhost", () => {
    expect(isAdminRoutePath("/admin-console")).toBe(true);
    expect(isAdminRoutePath("/admin-delivery-jobs")).toBe(true);
    expect(isAdminRoutePath("/signin", "?next=/admin-console")).toBe(true);
    expect(isAdminRoutePath("/signin", "?next=/owner")).toBe(false);
    expect(shouldNormalizeDevHost({ hostname: "localhost", pathname: "/admin-console" })).toBe(false);
    expect(shouldNormalizeDevHost({ hostname: "localhost", pathname: "/menu" })).toBe(true);
  });
  it("preserves env port and cookie host for local API bases", () => {
    expect(resolveBaseURL("http://localhost:8004/api", { currentHost: "test.localhost" }))
      .toBe("http://test.localhost:8004/api");
    expect(resolveBaseURL("http://localhost:8004/api", {
      currentHost: "localhost", pathname: "/admin-console",
    })).toBe("http://localhost:8004/api");
    expect(resolveBaseURL("http://test.localhost:8004/api", {
      currentHost: "localhost", pathname: "/signin", search: "?next=/admin-console",
    })).toBe("http://localhost:8004/api");
    expect(resolveBaseURL("http://test.localhost:8004/api", {
      currentHost: "localhost", pathname: "/menu",
    })).toBe("http://test.localhost:8004/api");
  });
  it("driver language is French-first, Darija one tap", () => {
    expect(DRIVER_DEFAULT_LOCALE).toBe("fr");
    expect(DRIVER_LOCALE_OPTIONS.map((o) => o.code)).toEqual(["fr", "ary", "ar", "en"]);
  });
});
