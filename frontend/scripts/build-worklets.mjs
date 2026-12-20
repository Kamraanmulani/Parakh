import { build } from "esbuild";

await build({
  entryPoints: ["worklets/capture.ts", "worklets/playback.ts"],
  outdir: "public/worklets",
  bundle: true,
  format: "esm",
  target: "es2022",
  logLevel: "warning",
});
