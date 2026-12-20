// The role form's draft, the two presets and the checks the server also makes
// (backend/app/domain/role_policy.py). The server stays authoritative.
import type { z } from "zod";
import type { RoleBody } from "@/lib/recruiter";
import type { RoleDetail } from "@/lib/schemas/http";

export interface Problem {
  path: string;
  message: string;
}

export interface CriterionDraft {
  key: string;
  name: string;
  weight: string; // percent
  anchors: string[];
  coreQuestion: string;
  probeLimit: number;
  probes: { gapCode: string; text: string }[];
}

export interface RoleDraft {
  title: string;
  level: string;
  description: string;
  minutes: string;
  criteria: CriterionDraft[];
}

export const LEVELS = ["Junior", "Mid-senior", "Senior", "Staff"];
export const MAX_CRITERIA = 10;
const GAP_CODE = /^[A-Z][A-Z0-9_]{2,63}$/;

let serial = 0;
const nextKey = () => `c${++serial}`;

export function emptyCriterion(weight = ""): CriterionDraft {
  return { key: nextKey(), name: "", weight, anchors: ["", "", "", ""], coreQuestion: "", probeLimit: 1, probes: [] };
}

export function emptyRole(): RoleDraft {
  return { title: "", level: "Mid-senior", description: "", minutes: "10", criteria: [emptyCriterion("100")] };
}

const criterion = (
  name: string,
  weight: string,
  anchors: string[],
  coreQuestion: string,
  probeLimit: number,
  probes: [string, string][],
): CriterionDraft => ({
  key: nextKey(),
  name,
  weight,
  anchors: [...anchors],
  coreQuestion,
  probeLimit,
  probes: probes.map(([gapCode, text]) => ({ gapCode, text })),
});

const CACHE_ANCHORS = [
  "Claims a TTL guarantees fresh data.",
  "Names expiry only; no stale-window reasoning.",
  "Explains the stale window a TTL leaves open.",
  "Explains the stale window, invalidation, its failure mode and a mitigation with its trade-off.",
];
const CACHE_QUESTION =
  "A cache entry has a five-minute TTL. What can a reader see that is wrong, and how would you handle it?";
const CACHE_PROBE: [string, string] = [
  "STALE_READ_WINDOW",
  "If the price changes during those five minutes, what do buyers see?",
];

export function cachePreset(): RoleDraft {
  return {
    title: "Cache correctness (2 min demo)",
    level: "Mid-senior",
    description: "Short demo screen on cache correctness.",
    minutes: "2",
    criteria: [criterion("Cache correctness", "100", CACHE_ANCHORS, CACHE_QUESTION, 1, [CACHE_PROBE])],
  };
}

export function fullStackPreset(): RoleDraft {
  return {
    title: "Full-stack Engineer",
    level: "Senior",
    description: "Screen across cache correctness, API reliability and frontend state.",
    minutes: "20",
    criteria: [
      criterion("Cache correctness", "40", CACHE_ANCHORS, CACHE_QUESTION, 2, [CACHE_PROBE]),
      criterion(
        "API reliability",
        "35",
        [
          "No retry behaviour described.",
          "Retries, without limits or duplicates in mind.",
          "Retries with backoff and a limit.",
          "Backoff, jitter and idempotency so retries are safe.",
        ],
        "How do you make a failed API call safe to retry?",
        1,
        [["RETRY_DUPLICATE", "What if the retry arrives after the first request succeeded?"]],
      ),
      criterion(
        "Frontend state",
        "25",
        [
          "No state described.",
          "Local component state only.",
          "Local and server state, with a sync plan.",
          "Sync, failure handling and optimistic updates.",
        ],
        "Where would the list of saved filters live in the page?",
        1,
        [["FAILED_SAVE", "How would the screen change after a failed save?"]],
      ),
    ],
  };
}

export function fromRole(role: z.infer<typeof RoleDetail>): RoleDraft {
  return {
    title: `${role.title} (copy)`,
    level: role.level,
    description: role.description,
    minutes: String(role.budgetS / 60),
    criteria: role.criteria.map((c) =>
      criterion(
        c.name,
        String(c.weightBp / 100),
        c.anchors,
        c.coreQuestion,
        c.probeLimit,
        (c.probes ?? []).map((p): [string, string] => [p.gapCode, p.text]),
      ),
    ),
  };
}

export const basisPoints = (percent: string) => Math.round(Number(percent) * 100);
export const budgetSeconds = (minutes: string) => Math.round(Number(minutes) * 60);
export const isShort = (draft: RoleDraft) => budgetSeconds(draft.minutes) < 300;
export const totalBasisPoints = (draft: RoleDraft) =>
  draft.criteria.reduce((sum, c) => sum + (basisPoints(c.weight) || 0), 0);

/** Opening, closing and one core question per skill, in seconds. */
export function neededSeconds(draft: RoleDraft): number {
  const [ends, core] = isShort(draft) ? [10, 45] : [20, 90];
  return 2 * ends + core * draft.criteria.length;
}

export function toBody(draft: RoleDraft): RoleBody {
  return {
    title: draft.title.trim(),
    level: draft.level,
    locale: "en-IN",
    description: draft.description.trim(),
    budgetS: budgetSeconds(draft.minutes),
    criteria: draft.criteria.map((c) => ({
      name: c.name.trim(),
      weightBp: basisPoints(c.weight),
      anchors: c.anchors.map((a) => a.trim()),
      probeLimit: isShort(draft) ? Math.min(c.probeLimit, 1) : c.probeLimit,
      coreQuestion: c.coreQuestion.trim(),
      probes: c.probes.map((p) => ({ gapCode: p.gapCode.trim(), text: p.text.trim() })),
    })),
  };
}

/** Problems in the order the controls appear; paths match the server's `fields[].path`. */
export function check(draft: RoleDraft): Problem[] {
  const problems: Problem[] = [];
  const bad = (path: string, message: string) => problems.push({ path, message });
  const required = (path: string, value: string, message: string) => {
    if (!value.trim()) bad(path, message);
  };

  required("title", draft.title, "Enter a role title.");
  const seconds = budgetSeconds(draft.minutes);
  if (!(seconds >= 120 && seconds <= 1200)) bad("budgetS", "Choose 2 to 20 minutes.");
  else if (seconds < neededSeconds(draft)) {
    bad("budgetS", `These skills need at least ${neededSeconds(draft)} seconds. Add minutes or remove skills.`);
  }
  required("description", draft.description, "Describe the role in a sentence or two.");

  draft.criteria.forEach((c, i) => {
    const at = `criteria.${i}`;
    const skill = `Skill ${i + 1}`;
    required(`${at}.name`, c.name, `${skill}: name this skill.`);
    const points = Number(c.weight) * 100;
    if (!(points >= 1 && points <= 10000 && Math.abs(points - Math.round(points)) < 1e-6)) {
      bad(`${at}.weightBp`, `${skill}: enter a weight above 0, with at most two decimals.`);
    }
    c.anchors.forEach((a, j) => required(`${at}.anchors.${j}`, a, `${skill}: write the level ${j} anchor.`));
    required(`${at}.coreQuestion`, c.coreQuestion, `${skill}: add the core question.`);
    const codes = new Set<string>();
    c.probes.forEach((p, j) => {
      const code = p.gapCode.trim();
      if (!GAP_CODE.test(code)) bad(`${at}.probes.${j}.gapCode`, `${skill}: use a code such as STALE_READ_WINDOW.`);
      else if (codes.has(code)) bad(`${at}.probes.${j}.gapCode`, `${skill}: gap codes must differ.`);
      codes.add(code);
      required(`${at}.probes.${j}.text`, p.text, `${skill}: write the probe question.`);
    });
  });

  const total = totalBasisPoints(draft);
  if (total !== 10000) bad("criteria.0.weightBp", `Weights total ${total / 100}%. They must total 100%.`);
  return problems;
}

/** DOM id of the control for a field path, from either `check` or the server. */
export const controlId = (path: string) => `f-${path.replace(/^body\./, "").replaceAll(".", "-")}`;
