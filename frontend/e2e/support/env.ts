/**
 * Where the end-to-end stack runs. Read by the runner (scripts/e2e.mjs),
 * playwright.config.ts and the fixtures, so they cannot disagree.
 *
 * Everything differs from development: other ports, another database, another
 * Redis database. The tests can run next to a running dev stack.
 */
import { existsSync } from "node:fs";
import path from "node:path";

// Playwright and the runner both start in frontend/.
export const BACKEND_DIR = path.resolve(process.cwd(), "../backend");

export const WEB_URL = "http://localhost:3100";
export const API_URL = "http://localhost:8100";

export const OWNER_DATABASE_URL =
  process.env.E2E_OWNER_URL ?? "postgresql+psycopg://owner:owner_password@localhost:5432/platform_e2e";
export const APP_DATABASE_URL =
  process.env.E2E_APP_URL ?? "postgresql+psycopg://app_user:app_password@localhost:5432/platform_e2e";
export const REDIS_URL = process.env.E2E_REDIS_URL ?? "redis://localhost:6379/14";

/** E2E_PYTHON, else the venv from SETUP.md, else whatever `python` is (CI). */
export function pythonPath(): string {
  if (process.env.E2E_PYTHON) return process.env.E2E_PYTHON;
  const venv = path.join(BACKEND_DIR, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  return existsSync(venv) ? venv : "python";
}

/** Settings for the API and the worker. ENVIRONMENT=test is what allows the outbox and http://localhost. */
export function backendEnv(secret: string): Record<string, string> {
  return {
    ENVIRONMENT: "test",
    EMAIL_PROVIDER: "test",
    JWT_SECRET: secret,
    UNSUBSCRIBE_SECRET: `unsubscribe-${secret}`,
    API_PUBLIC_URL: API_URL,
    OPERATOR_EMAIL: "operator@e2e.example",
    DATABASE_URL: APP_DATABASE_URL,
    MIGRATE_DATABASE_URL: OWNER_DATABASE_URL,
    REDIS_URL,
    APP_BASE_URL: WEB_URL,
    CORS_ORIGINS: JSON.stringify([WEB_URL]),
  };
}

/** NEXT_PUBLIC_ values are inlined by `next build`, so the build needs them too. */
export const WEB_ENV = { NEXT_PUBLIC_API_URL: API_URL, NEXT_PUBLIC_APP_URL: WEB_URL };
