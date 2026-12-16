/**
 * Agent-skills audit P0 guards (16 Dec 2026). These read the committed
 * config files so the three silent traps cannot regress unnoticed:
 *  1. stock `npm run dev` proxying to a production tenant / LAN-exposed,
 *  2. CI + security scans never running on gap-hunt branches,
 *  3. frontend Sentry dead under the CSP when a DSN is set.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const root = resolve(__dirname, "../../../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

describe("P0 guards", () => {
  it("vite dev defaults to a local backend on loopback only", () => {
    const vite = read("frontend/vite.config.js");
    expect(vite).toContain("http://127.0.0.1:8000");
    expect(vite).toContain("VITE_DEV_API_TARGET");
    expect(vite).toContain('process.env.VITE_DEV_HOST || "127.0.0.1"');
    // No hard-coded production tenant as a proxy target.
    expect(vite).not.toMatch(/target:\s*['"]https:\/\//);
    expect(vite).not.toContain('host: "0.0.0.0"');
    // Local dev must preserve <tenant>.localhost Host for tenant routing.
    expect(vite).toContain("changeOrigin: Boolean(process.env.VITE_DEV_API_TARGET)");
  });

  it("CI and security scans run on gap-hunt branches", () => {
    for (const wf of [".github/workflows/ci.yml", ".github/workflows/security-scan.yml"]) {
      const text = read(wf);
      expect(text, wf).toContain("gap-hunt/**");
      expect(text, wf).toContain("workflow_dispatch");
    }
  });

  it("CSP allows Sentry ingest in every block", () => {
    const nginx = read("frontend/nginx.conf");
    const cspLines = nginx.split("\n").filter((l) => l.includes("add_header Content-Security-Policy") && l.includes("connect-src"));
    expect(cspLines.length).toBeGreaterThan(0);
    for (const line of cspLines) {
      expect(line).toContain("https://*.ingest.sentry.io");
    }
  });
});
