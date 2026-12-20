// The FastAPI service for browser tests: local MongoDB, the disposable test database and
// fixture providers. Every setting is explicit so backend/.env cannot redirect it.
import { spawn, spawnSync } from "node:child_process";
import { TEST_LOGIN, TEST_PASSWORD } from "../tests/browser/test-account.mjs";

const options = {
  cwd: new URL("../../backend/", import.meta.url),
  stdio: "inherit",
  env: {
    ...process.env,
    APP_ENV: "test",
    PROVIDER_MODE: "fixture",
    // Same override as the backend tests. The API refuses anything but a local test database.
    MONGODB_URI: process.env.TEST_MONGODB_URI ?? "mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true",
    MONGODB_DB: "gnani_interviewer_test",
    PUBLIC_ORIGIN: "http://localhost:3100",
    MONGODB_TIMEOUT_MS: "10000",
    OPENAI_API_KEY: "",
    GNANI_API_KEY: "",
    BOOTSTRAP_REVIEWER_LOGIN: TEST_LOGIN,
    BOOTSTRAP_REVIEWER_PASSWORD: TEST_PASSWORD,
  },
};

const boot = spawnSync("uv", ["run", "python", "-m", "app.db.bootstrap"], options);
if (boot.status !== 0) process.exit(boot.status ?? 1);
spawn("uv", ["run", "uvicorn", "tests.browser_api:app", "--host", "127.0.0.1", "--port", "8100"], options).on(
  "exit",
  (code) => process.exit(code ?? 1),
);
