// WEB-T11 criterion 9: regenerate src/api-types.gen.ts from the API's OpenAPI schema.
// Needs the API's Python environment: services/api/.venv, or set FROOP_API_PYTHON.
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const web = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const api = resolve(web, "..", "services", "api");
const venvPython = join(api, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const python = process.env.FROOP_API_PYTHON ?? (existsSync(venvPython) ? venvPython : "python3");

const work = mkdtempSync(join(tmpdir(), "froop-openapi-"));
try {
  const schema = execFileSync(python, ["dump_openapi.py"], { cwd: api, encoding: "utf8" });
  const schemaFile = join(work, "openapi.json");
  writeFileSync(schemaFile, schema);
  const bin = join(web, "node_modules", ".bin", process.platform === "win32" ? "openapi-typescript.cmd" : "openapi-typescript");
  execFileSync(bin, [schemaFile, "-o", join(web, "src", "api-types.gen.ts")], { cwd: web, stdio: "inherit" });
} finally {
  rmSync(work, { recursive: true, force: true });
}
