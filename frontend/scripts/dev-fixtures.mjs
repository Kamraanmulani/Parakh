// `next dev` with the labelled fixture transport. A script, so it works in any shell.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";

const next = createRequire(import.meta.url).resolve("next/dist/bin/next");
spawn(process.execPath, [next, "dev", "-H", "127.0.0.1", "-p", "3000"], {
  stdio: "inherit",
  env: { ...process.env, FIXTURES: "1" },
}).on("exit", (code) => process.exit(code ?? 1));
