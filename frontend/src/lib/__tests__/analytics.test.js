import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("../api", () => ({ default: { post: vi.fn(() => Promise.resolve({})) } }));
vi.mock("../runtimeHost", () => ({ isPublicDemoHost: () => false }));

import api from "../api";
import { trackEvent } from "../analytics";

describe("trackEvent slug sanitizing", () => {
  beforeEach(() => { api.post.mockClear(); });

  it("drops a slug the backend SlugField would reject, keeps the event", () => {
    trackEvent("dish_view", { dish_slug: "bad slug!", category_slug: "ok-cat" }, { once: false });
    expect(api.post).toHaveBeenCalledTimes(1);
    const body = api.post.mock.calls[0][1];
    expect(body.event_type).toBe("dish_view");
    expect(body.dish_slug).toBe("");
    expect(body.category_slug).toBe("ok-cat");
  });

  it("keeps a valid slug untouched", () => {
    trackEvent("dish_view", { dish_slug: "couscous-poulet_2" }, { once: false });
    expect(api.post.mock.calls[0][1].dish_slug).toBe("couscous-poulet_2");
  });
});
