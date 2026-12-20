// Uses the installed Chrome with its synthetic microphone: no real audio is captured.
// Needs a local MongoDB replica set (TEST_MONGODB_URI, default port 27017). Ports differ from `npm run dev`.
import { defineConfig } from "@playwright/test";

const NEXT = "node node_modules/next/dist/bin/next dev -H 127.0.0.1";
const quiet = { NEXT_TELEMETRY_DISABLED: "1" }; // tests send nothing outside this machine

export default defineConfig({
  testDir: "tests/browser",
  workers: 1,
  timeout: 45_000,
  globalTimeout: 420_000, // a stuck run fails instead of hanging
  reporter: "list",
  use: { baseURL: "http://localhost:3100", channel: "chrome" },
  // Never reuse a running server: it might be pointed at the development database.
  webServer: [
    {
      command: "node scripts/test-api.mjs",
      url: "http://127.0.0.1:8100/api/v1/health/ready",
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: `node scripts/build-worklets.mjs && ${NEXT} -p 3100`,
      url: "http://localhost:3100/login",
      reuseExistingServer: false,
      env: { ...quiet, API_ORIGIN: "http://127.0.0.1:8100", NEXT_DIST_DIR: ".next-e2e" },
      timeout: 120_000,
    },
    {
      command: `${NEXT} -p 3101`,
      url: "http://localhost:3101/login",
      reuseExistingServer: false,
      env: { ...quiet, FIXTURES: "1", NEXT_DIST_DIR: ".next-fixtures" },
      timeout: 120_000,
    },
  ],
});
