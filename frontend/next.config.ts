import path from "node:path";
import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

export default function config(phase: string): NextConfig {
  const local = phase === PHASE_DEVELOPMENT_SERVER;
  const fixtures = local && process.env.FIXTURES === "1";
  // Server-side only: the browser always calls its own origin. Hosted deployments route
  // /api/v1 at the HTTPS proxy, so a build rewrites only when API_ORIGIN is set.
  const api = process.env.API_ORIGIN ?? (local ? "http://127.0.0.1:8000" : "");
  return {
    // Diagnostic routes use "*.dev.tsx", so production builds never see them.
    pageExtensions: local ? ["dev.tsx", "tsx", "ts"] : ["tsx", "ts"],
    poweredByHeader: false,
    // The container image ships only the traced server (see Dockerfile).
    output: process.env.NEXT_STANDALONE === "1" ? "standalone" : undefined,
    distDir: process.env.NEXT_DIST_DIR ?? ".next",
    turbopack: {
      root: path.resolve(".."), // fixture mode imports from ../contracts
      resolveAlias: { "@transport": `./lib/transport/${fixtures ? "fixture" : "live"}.ts` },
    },
    async rewrites() {
      return api ? [{ source: "/api/v1/:path*", destination: `${api}/api/v1/:path*` }] : [];
    },
    async headers() {
      return [
        {
          source: "/:path*",
          headers: [
            { key: "Referrer-Policy", value: "no-referrer" },
            { key: "X-Content-Type-Options", value: "nosniff" },
          ],
        },
      ];
    },
  };
}
