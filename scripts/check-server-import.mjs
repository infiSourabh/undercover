import { spawnSync } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const dir = mkdtempSync(path.join(tmpdir(), "undercover-import-"));
const result = spawnSync(
  "uv",
  [
    "run",
    "--project",
    root,
    "--isolated",
    "--only-group",
    "server",
    "python",
    "-c",
    "import backend.main",
  ],
  {
    cwd: dir,
    env: { ...process.env, PYTHONPATH: root },
    stdio: "inherit",
  },
);
process.exit(result.status ?? 1);
