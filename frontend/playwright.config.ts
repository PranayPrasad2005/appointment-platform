import { randomBytes } from "node:crypto";

import { defineConfig, devices } from "@playwright/test";

import { API_URL, BACKEND_DIR, backendEnv, pythonPath, WEB_ENV, WEB_URL } from "./e2e/support/env";

const ci = Boolean(process.env.CI);
const python = `"${pythonPath()}"`;
const backend = { cwd: BACKEND_DIR, env: backendEnv(randomBytes(32).toString("hex")), reuseExistingServer: false };
// Server output goes to the job log in CI; locally only errors and the worker's lines show.
const output = { stdout: ci ? "pipe" : "ignore", stderr: "pipe" } as const;

/** Run through `npm run e2e` (scripts/e2e.mjs), which prepares the database and the build first. */
export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  // Every request comes from one address, so the tests share the per-IP rate
  // limits, and each test clears the counters first. One at a time, then: a
  // parallel test would clear another's counters in the middle.
  workers: 1,
  fullyParallel: false,
  // A flaky test is a bug, in the test or in the app. Retrying would hide it.
  retries: 0,
  forbidOnly: ci,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: ci ? [["list"], ["github"], ["html", { open: "never" }]] : [["list"], ["html", { open: "never" }]],
  use: {
    ...devices["Desktop Chrome"],
    baseURL: WEB_URL,
    actionTimeout: 15_000, // a missing button fails here, by name, not at the test's timeout
    locale: "en-IN",
    timezoneId: "Asia/Kolkata",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  // Never reuseExistingServer: a leftover server could be an old build or your
  // development stack. A taken port is an error instead.
  webServer: [
    {
      name: "api",
      command: `${python} -m uvicorn app.main:app --host localhost --port ${new URL(API_URL).port}`,
      url: `${API_URL}/health/ready`,
      ...backend,
      ...output,
    },
    {
      name: "worker",
      command: `${python} -m app.email.worker`,
      wait: { stderr: /email worker started with provider test/ },
      ...backend,
      ...output,
    },
    {
      name: "publisher",
      command: `${python} -m app.publisher`,
      wait: { stderr: /outbox publisher started/ },
      ...backend,
      ...output,
    },
    {
      name: "web",
      command: `npx next start --hostname localhost --port ${new URL(WEB_URL).port}`,
      url: `${WEB_URL}/login`,
      env: WEB_ENV,
      reuseExistingServer: false,
      ...output,
    },
  ],
});
