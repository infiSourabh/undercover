import { spawnSync } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const dir = mkdtempSync(path.join(tmpdir(), "undercover-runtime-"));
const result = spawnSync(
  "uv",
  [
    "run",
    "--project",
    root,
    "--isolated",
    "--only-group",
    "runtime",
    "python",
    "-c",
    "import runtime.main; import runtime.copilot",
  ],
  {
    cwd: dir,
    env: { ...process.env, PYTHONPATH: root },
    stdio: "inherit",
  },
);
process.exit(result.status ?? 1);
