import { describe, it, expect, beforeEach } from "vitest";
import { bustMetaCaches, clearPrivateCaches } from "../staleCache";

// Integrator 29 Dec: meta is tiered by caller (public profile has no
// is_menu_published, owner profile does) but cached per host+locale.
// The auth boundary must drop every locale bucket so owner surfaces
// never read a pre-login public payload as "unpublished".
describe("bustMetaCaches", () => {
  beforeEach(() => localStorage.clear());

  it("removes meta across locales/hosts, keeps other caches", () => {
    localStorage.setItem("resto.cache:menu-only-demo.localhost:en:meta", "{}");
    localStorage.setItem("resto.cache:menu-only-demo.localhost:fr:meta", "{}");
    localStorage.setItem("resto.cache:test.localhost:ar:meta", "{}");
    localStorage.setItem("resto.cache:menu-only-demo.localhost:fr:menu.categories", "{}");
    localStorage.setItem("resto.cache:menu-only-demo.localhost:fr:owner.orders", "{}");
    localStorage.setItem("unrelated", "1");
    bustMetaCaches();
    expect(localStorage.getItem("resto.cache:menu-only-demo.localhost:en:meta")).toBeNull();
    expect(localStorage.getItem("resto.cache:menu-only-demo.localhost:fr:meta")).toBeNull();
    expect(localStorage.getItem("resto.cache:test.localhost:ar:meta")).toBeNull();
    expect(localStorage.getItem("resto.cache:menu-only-demo.localhost:fr:menu.categories")).toBe("{}");
    expect(localStorage.getItem("resto.cache:menu-only-demo.localhost:fr:owner.orders")).toBe("{}");
    expect(localStorage.getItem("unrelated")).toBe("1");
  });

  it("clearPrivateCaches still keeps meta (public paint), bust is explicit", () => {
    localStorage.setItem("resto.cache:h:fr:meta", "{}");
    localStorage.setItem("resto.cache:h:fr:owner.orders", "{}");
    clearPrivateCaches();
    expect(localStorage.getItem("resto.cache:h:fr:meta")).toBe("{}");
    expect(localStorage.getItem("resto.cache:h:fr:owner.orders")).toBeNull();
  });
});
