// Two compiler runs: the page and the AudioWorklet have incompatible globals.
// A script rather than "a && b", which fails when npm's shell is Windows PowerShell.
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";

const tsc = createRequire(import.meta.url).resolve("typescript/bin/tsc");
for (const project of ["tsconfig.json", "tsconfig.worklet.json"]) {
  const { status } = spawnSync(process.execPath, [tsc, "--noEmit", "-p", project], { stdio: "inherit" });
  if (status !== 0) process.exit(status ?? 1);
}
