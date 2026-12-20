// Local development only (`npm run dev:fixtures`): answers from the committed contract fixtures.
// next.config.ts never resolves "@transport" to this file in a production build.
import attempts from "../../../contracts/fixtures/http/listAttempts.response.json";
import report from "../../../contracts/fixtures/http/getReport.response.json";
import roles from "../../../contracts/fixtures/http/listRoles.response.json";
import snapshot from "../../../contracts/fixtures/http/getCandidateSnapshot.response.json";
import candidate from "../../../contracts/fixtures/http/getSession.candidate.json";
import recruiter from "../../../contracts/fixtures/http/getSession.recruiter.json";

export const transportLabel: string | null = "Fixture data. Nothing on this screen is live.";

const routes: [RegExp, (url: URL) => unknown][] = [
  [/^\/api\/v1\/session$/, (url) => (url.searchParams.get("audience") === "candidate" ? candidate : recruiter)],
  [/^\/api\/v1\/roles$/, () => roles],
  [/^\/api\/v1\/attempts$/, () => attempts],
  [/^\/api\/v1\/attempts\/[^/]+\/report$/, () => report],
  [/^\/api\/v1\/attempts\/[^/]+$/, () => snapshot],
];

export const transport: typeof fetch = async (input, init) => {
  const request = new Request(input, init);
  const url = new URL(request.url);
  const route = request.method === "GET" && routes.find(([pattern]) => pattern.test(url.pathname));
  if (route) return Response.json(route[1](url));
  return Response.json(
    { code: "NOT_IMPLEMENTED", message: "Fixture mode cannot do this.", retryable: false, requestId: "fixture" },
    { status: 503 },
  );
};
