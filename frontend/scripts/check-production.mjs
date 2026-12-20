// Run after `npm run build`: fails if a diagnostic, the fixture transport or server
// configuration reached the output.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

// Our route and its copy. Next.js itself uses the word "diagnostics", so match precisely.
const localOnly = [/diagnostics[\\/]+audio/i, /Audio diagnostic/i, /consent to a local microphone/i, /Fixture data\. Nothing/];
// Server configuration must never appear in anything the browser can download.
const serverOnly = [/MONGODB_URI|MONGODB_DB/, /mongodb(\+srv)?:\/\//, /(OPENAI|GNANI)_API_KEY/, /BOOTSTRAP_REVIEWER/, /\bsk-[A-Za-z0-9_-]{24,}/];

const files = (dir) =>
  readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? files(join(dir, e.name)) : [join(dir, e.name)],
  );
const matching = (list, markers) =>
  list.filter((file) => {
    const text = readFileSync(file, "utf8");
    return markers.some((m) => m.test(file) || m.test(text));
  });

if (!["capture", "playback"].every((name) => existsSync(`public/worklets/${name}.js`))) {
  console.error("A worklet was not built.");
  process.exit(1);
}
const dist = process.env.NEXT_DIST_DIR ?? ".next";
const browser = [...files(`${dist}/static`), ...files("public")];
const all = [...browser, ...files(`${dist}/server`)];
const hits = [...matching(all, localOnly), ...matching(browser, serverOnly)];
if (hits.length) {
  console.error("Content that must not ship:\n" + hits.join("\n"));
  process.exit(1);
}
console.log(`Clean: ${all.length} production files, ${browser.length} of them browser-visible.`);
