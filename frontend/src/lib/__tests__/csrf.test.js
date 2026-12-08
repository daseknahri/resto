/**
 * Unit tests for the CSRF double-submit defence (H-8).
 *
 * Pins that the API client attaches X-CSRFToken from the `csrftoken` cookie
 * on unsafe methods only, that a 403 carrying a CSRF detail is recognised
 * as a mismatch, and that such a mismatch triggers the refresh-and-retry
 * path (re-fetch /session/ for a fresh cookie, then replay the request
 * with the new token). The retry.test.js harness covers the transient-5xx
 * retry policy in ../retry, not this interceptor — no duplication.
 */
import { describe, it, expect, beforeEach, afterEach } from "vitest";
import {
  applyRequestHeaders,
  isCsrfMismatchError,
  createApiClient,
} from "../api";

const setCsrfCookie = (value) => {
  document.cookie = `csrftoken=${value}`;
};

const clearCsrfCookie = () => {
  document.cookie =
    "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
};

describe("applyRequestHeaders", () => {
  beforeEach(clearCsrfCookie);
  afterEach(clearCsrfCookie);

  it("attaches X-CSRFToken from the csrftoken cookie on POST", () => {
    setCsrfCookie("abc123");
    const config = applyRequestHeaders({ method: "post", headers: {} });
    expect(config.headers["X-CSRFToken"]).toBe("abc123");
  });

  it("attaches the token on PUT, PATCH and DELETE", () => {
    setCsrfCookie("tok");
    for (const method of ["put", "PUT", "patch", "delete"]) {
      const config = applyRequestHeaders({ method, headers: {} });
      expect(config.headers["X-CSRFToken"]).toBe("tok");
    }
  });

  it("does NOT attach the token on GET, HEAD or OPTIONS", () => {
    setCsrfCookie("tok");
    for (const method of ["get", "head", "options"]) {
      const config = applyRequestHeaders({ method, headers: {} });
      expect(config.headers["X-CSRFToken"]).toBeUndefined();
    }
  });

  it("does NOT attach the token when there is no cookie", () => {
    const config = applyRequestHeaders({ method: "post", headers: {} });
    expect(config.headers["X-CSRFToken"]).toBeUndefined();
  });

  it("preserves a pre-set X-CSRFToken instead of overwriting it", () => {
    setCsrfCookie("cookie-token");
    const config = applyRequestHeaders({
      method: "post",
      headers: { "X-CSRFToken": "explicit-token" },
    });
    expect(config.headers["X-CSRFToken"]).toBe("explicit-token");
  });
});

describe("isCsrfMismatchError", () => {
  const err = (status, data) => ({ response: { status, data } });

  it("matches a 403 whose detail mentions CSRF", () => {
    expect(
      isCsrfMismatchError(
        err(403, { detail: "CSRF Failed: CSRF token missing or incorrect." }),
      ),
    ).toBe(true);
  });

  it("matches a 403 with a string CSRF body", () => {
    expect(isCsrfMismatchError(err(403, "CSRF Failed: bad token"))).toBe(true);
  });

  it("does NOT match a 403 without CSRF in the detail", () => {
    expect(isCsrfMismatchError(err(403, { detail: "Forbidden." }))).toBe(false);
  });

  it("does NOT match a non-403 even with CSRF in the detail", () => {
    expect(
      isCsrfMismatchError(
        err(401, { detail: "CSRF Failed: CSRF token missing." }),
      ),
    ).toBe(false);
  });

  it("does NOT match an error with no response", () => {
    expect(isCsrfMismatchError(new Error("network down"))).toBe(false);
  });
});

describe("CSRF refresh-and-retry interceptor", () => {
  beforeEach(clearCsrfCookie);
  afterEach(clearCsrfCookie);

  it("retries a 403 CSRF failure after refreshing the cookie", async () => {
    setCsrfCookie("old-token");
    const client = createApiClient({ baseURL: "http://test.invalid" });
    const calls = [];
    const readToken = (headers) =>
      typeof headers?.get === "function"
        ? headers.get("X-CSRFToken")
        : headers?.["X-CSRFToken"];
    client.defaults.adapter = async (config) => {
      const url = String(config.url || "");
      calls.push({
        method: config.method,
        url,
        token: readToken(config.headers),
      });
      if (config.method === "get" && url.endsWith("/session/")) {
        // The refresh: the server sets a fresh csrftoken cookie.
        setCsrfCookie("new-token-456");
        return { data: {}, status: 200, statusText: "OK", headers: {}, config };
      }
      if (config.method === "post") {
        const posts = calls.filter((c) => c.method === "post");
        if (posts.length === 1) {
          const error = new Error("Request failed with status code 403");
          error.config = config;
          error.response = {
            status: 403,
            data: { detail: "CSRF Failed: CSRF token missing or incorrect." },
            headers: {},
          };
          throw error;
        }
        return {
          data: { subscribed: true },
          status: 201,
          statusText: "Created",
          headers: {},
          config,
        };
      }
      throw new Error(`unexpected ${config.method} ${config.url}`);
    };

    const resp = await client.post("/api/customer/push-subscribe/", {
      endpoint: "https://example.com/p",
      p256dh: "x",
      auth: "y",
    });
    expect(resp.status).toBe(201);
    expect(resp.data).toEqual({ subscribed: true });
    // The refresh GET ran between the two POST attempts.
    expect(calls.some((c) => c.method === "get" && c.url.endsWith("/session/"))).toBe(true);
    const posts = calls.filter((c) => c.method === "post");
    expect(posts).toHaveLength(2);
    expect(posts[0].token).toBe("old-token");
    // The replay carries the refreshed cookie's token, not the stale one.
    expect(posts[1].token).toBe("new-token-456");
  });

  it("does NOT retry a 403 without a CSRF detail", async () => {
    setCsrfCookie("tok");
    const client = createApiClient({ baseURL: "http://test.invalid" });
    let attempts = 0;
    client.defaults.adapter = async (config) => {
      attempts += 1;
      const error = new Error("Request failed with status code 403");
      error.config = config;
      error.response = { status: 403, data: { detail: "Forbidden." }, headers: {} };
      throw error;
    };
    await expect(
      client.post("/api/customer/push-subscribe/", {
        endpoint: "https://example.com/p",
        p256dh: "x",
        auth: "y",
      }),
    ).rejects.toMatchObject({ response: { status: 403 } });
    expect(attempts).toBe(1);
  });
});
