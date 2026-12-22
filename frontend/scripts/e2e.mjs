/**
 * npm run e2e [-- options for `playwright test`]
 *
 * Prepares what Playwright cannot: an empty migrated database and a production
 * build that points at the end-to-end API. Then `playwright test` starts the
 * servers (playwright.config.ts) and runs the journeys. Locally and in CI.
 *
 *     npm run e2e -- booking.spec.ts     one file
 *     npm run e2e -- --skip-build        reuse the last build (only test files changed)
 */
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
process.chdir(frontend);
const { BACKEND_DIR, backendEnv, pythonPath, WEB_ENV } = await import("../e2e/support/env.ts");

const args = process.argv.slice(2);
const skipBuild = args.includes("--skip-build");
const playwrightArgs = args.filter((arg) => arg !== "--skip-build");

function run(title, command, commandArgs, options = {}) {
  console.log(`\n> ${title}`);
  const result = spawnSync(command, commandArgs, { stdio: "inherit", ...options });
  if (result.error) console.error(result.error.message);
  if (result.status !== 0) {
    console.error(`\n${title}: failed`);
    process.exit(result.status || 1);
  }
}

const { resolve } = createRequire(import.meta.url);
const nextBin = path.join(path.dirname(resolve("next/package.json")), "dist/bin/next");
const playwrightCli = path.join(path.dirname(resolve("@playwright/test/package.json")), "cli.js");

run("Recreate the end-to-end database", pythonPath(), ["scripts/e2e_database.py"], {
  cwd: BACKEND_DIR,
  env: { ...process.env, ...backendEnv(randomBytes(32).toString("hex")) },
});

if (skipBuild && !existsSync(".next/BUILD_ID")) {
  console.error("--skip-build: there is no build yet. Run npm run e2e once without it.");
  process.exit(1);
}
if (!skipBuild) run("Build the web app", process.execPath, [nextBin, "build"], { env: { ...process.env, ...WEB_ENV } });

run("End-to-end tests", process.execPath, [playwrightCli, "test", ...playwrightArgs]);
