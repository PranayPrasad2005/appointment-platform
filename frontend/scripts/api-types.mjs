// Regenerates the API types from the backend:
//   1. backend/scripts/export_openapi.py writes frontend/openapi.json
//   2. openapi-typescript turns it into src/lib/api/schema.d.ts
// Both files are committed; CI runs this and fails if either changes.
// Python: $PYTHON if set, else the backend venv, else "python" on PATH.
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const backend = resolve(frontend, "../backend");
const venv = join(backend, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const python = process.env.PYTHON ?? (existsSync(venv) ? venv : "python");

function run(command, args, cwd) {
  const result = spawnSync(command, args, { cwd, stdio: "inherit" });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}

run(python, ["scripts/export_openapi.py", join(frontend, "openapi.json")], backend);
// Through package.json: the package's exports map would rewrite bin/cli.js to a missing .mjs.
const pkg = createRequire(import.meta.url).resolve("openapi-typescript/package.json");
const cli = join(dirname(pkg), "bin", "cli.js");
run(process.execPath, [cli, "openapi.json", "--output", "src/lib/api/schema.d.ts"], frontend);
