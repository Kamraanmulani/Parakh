"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useState, type FormEvent } from "react";
import { ErrorPanel, ResourceView } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import { describe, Field } from "@/components/ui/field";
import { Icon } from "@/components/ui/icon";
import { useResource } from "@/hooks/useResource";
import { api, call, type Failure } from "@/lib/api";
import { createOperation } from "@/lib/idempotency";
import { publishRole, type RoleBody } from "@/lib/recruiter";
import * as roles from "@/lib/roles";
import { responses } from "@/lib/schemas/http";

export default function RoleEditor({ copyOf }: { copyOf: string | null }) {
  return copyOf ? <CopiedRole roleId={copyOf} /> : <Form heading="Create role" initial={roles.emptyRole} />;
}

function CopiedRole({ roleId }: { roleId: string }) {
  const load = useCallback(
    (signal: AbortSignal) =>
      call(responses.getRole, () => api.GET("/api/v1/roles/{id}", { params: { path: { id: roleId } }, signal })),
    [roleId],
  );
  const { state, retry } = useResource(load);
  return (
    <ResourceView state={state} retry={retry}>
      {(role) => <Form heading="New role (copied)" initial={() => roles.fromRole(role)} />}
    </ResourceView>
  );
}

function Form({ heading, initial }: { heading: string; initial: () => roles.RoleDraft }) {
  const router = useRouter();
  const [draft, setDraft] = useState(initial);
  const [problems, setProblems] = useState<roles.Problem[]>([]);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [busy, setBusy] = useState(false);
  const [operation] = useState(() => createOperation<RoleBody>());

  const short = roles.isShort(draft);
  const total = roles.totalBasisPoints(draft);
  const error = (path: string) => problems.find((p) => p.path === path)?.message;
  const control = (path: string, hint?: string) => describe(roles.controlId(path), hint, error(path));
  const set = (change: Partial<roles.RoleDraft>) => setDraft((d) => ({ ...d, ...change }));
  const setSkill = (index: number, change: Partial<roles.CriterionDraft>) =>
    setDraft((d) => ({ ...d, criteria: d.criteria.map((c, i) => (i === index ? { ...c, ...change } : c)) }));

  function load(next: roles.RoleDraft) {
    setDraft(next);
    setProblems([]);
    setFailure(null);
  }

  function show(found: roles.Problem[]) {
    setProblems(found);
    // The first control with a problem; a path with no control leaves focus where it is.
    found
      .map((p) => document.getElementById(roles.controlId(p.path)))
      .find(Boolean)
      ?.focus();
  }

  async function publish(event: FormEvent) {
    event.preventDefault();
    setFailure(null);
    const found = roles.check(draft);
    show(found);
    if (found.length) return;
    const body = roles.toBody(draft);
    setBusy(true);
    const result = await operation.run(JSON.stringify(body), () => body, publishRole);
    if (!result) return;
    if (result.ok) return router.replace(`/dashboard?role=${result.data.roleId}`);
    setBusy(false);
    setFailure(result);
    if (result.fields.length) {
      show(result.fields.map((f) => ({ path: f.path.replace(/^body\./, ""), message: f.message })));
    }
  }

  const count = problems.length === 1 ? "1 thing" : `${problems.length} things`;

  return (
    <>
      <div>
        <Link className="lnk sm" href="/dashboard">
          <Icon name="arrow-l" size="sm" /> Dashboard
        </Link>
        <h1 className="h1">{heading}</h1>
      </div>

      <div className="f fw g3 ac" role="group" aria-label="Start from a preset">
        <span className="sm muted">Start from:</span>
        <Button size="sm" onClick={() => load(roles.cachePreset())}>
          Cache demo · 2 min
        </Button>
        <Button size="sm" onClick={() => load(roles.fullStackPreset())}>
          Full-stack · 20 min
        </Button>
      </div>

      {problems.length > 0 && (
        <Banner kind="bad" title={`Fix ${count} before publishing`}>
          <ul style={{ margin: "4px 0 0", paddingLeft: 20, listStyle: "disc" }}>
            {problems.map((p) => (
              <li key={`${p.path}:${p.message}`}>{p.message}</li>
            ))}
          </ul>
        </Banner>
      )}
      {failure && !failure.fields.length && <ErrorPanel failure={failure} />}

      <form noValidate onSubmit={publish} className="f fw g5 as" aria-label="Role">
        <div className="f fc g5" style={{ flex: "999 1 560px", minWidth: 0 }}>
          <section className="card f fc g4" aria-labelledby="role-h">
            <h2 id="role-h" className="h2">
              Role
            </h2>
            <Field id={roles.controlId("title")} label="Title" error={error("title")}>
              <input
                {...control("title")}
                className="inp"
                value={draft.title}
                onChange={(e) => set({ title: e.target.value })}
              />
            </Field>
            <div className="f fw g4">
              <Field id="level" label="Level" className="grow">
                <select id="level" className="inp" value={draft.level} onChange={(e) => set({ level: e.target.value })}>
                  {(roles.LEVELS.includes(draft.level) ? roles.LEVELS : [...roles.LEVELS, draft.level]).map((level) => (
                    <option key={level}>{level}</option>
                  ))}
                </select>
              </Field>
              <Field id="language" label="Language" hint="The only language in this version." className="grow">
                <select {...describe("language", true)} className="inp">
                  <option>English (India)</option>
                </select>
              </Field>
              <Field
                id={roles.controlId("budgetS")}
                label="Minutes"
                hint="2 to 20 minutes."
                error={error("budgetS")}
                className="grow"
              >
                <input
                  {...control("budgetS", "hint")}
                  className="inp"
                  type="number"
                  min={2}
                  max={20}
                  value={draft.minutes}
                  onChange={(e) => set({ minutes: e.target.value })}
                />
              </Field>
            </div>
            <Field id={roles.controlId("description")} label="Description" error={error("description")}>
              <textarea
                {...control("description")}
                className="inp"
                value={draft.description}
                onChange={(e) => set({ description: e.target.value })}
              />
            </Field>
          </section>

          {draft.criteria.map((skill, i) => {
            const at = `criteria.${i}`;
            return (
              <section className="sk" key={skill.key} aria-label={`Skill ${i + 1}`}>
                <div className="f jb ac fw g3">
                  <h2 className="h2">Skill {i + 1}</h2>
                  {draft.criteria.length > 1 && (
                    <Button
                      variant="outlineDanger"
                      size="sm"
                      onClick={() => {
                        set({ criteria: draft.criteria.filter((c) => c.key !== skill.key) });
                        setProblems([]);
                      }}
                    >
                      <Icon name="trash" size="sm" />
                      Remove skill {i + 1}
                    </Button>
                  )}
                </div>
                <div className="f fw g4">
                  <Field
                    id={roles.controlId(`${at}.name`)}
                    label="Skill name"
                    error={error(`${at}.name`)}
                    className="grow"
                  >
                    <input
                      {...control(`${at}.name`)}
                      className="inp"
                      value={skill.name}
                      onChange={(e) => setSkill(i, { name: e.target.value })}
                    />
                  </Field>
                  <Field id={roles.controlId(`${at}.weightBp`)} label="Weight (%)" error={error(`${at}.weightBp`)}>
                    <input
                      {...control(`${at}.weightBp`)}
                      className="inp"
                      type="number"
                      min={0}
                      max={100}
                      step="any"
                      value={skill.weight}
                      onChange={(e) => setSkill(i, { weight: e.target.value })}
                    />
                  </Field>
                </div>

                <fieldset className="plain f fc g2">
                  <legend className="lab">Four ordered anchors</legend>
                  <p className="hint">
                    Level 0 is the weakest evidence, level 3 the strongest. Reviewers see these. Candidates never do.
                  </p>
                  {skill.anchors.map((anchor, level) => {
                    const path = `${at}.anchors.${level}`;
                    return (
                      <div className="f ac g3" key={level}>
                        <label className="lv nos" htmlFor={roles.controlId(path)} style={{ width: 76 }}>
                          Level {level}
                        </label>
                        <input
                          {...control(path)}
                          className="inp grow"
                          value={anchor}
                          onChange={(e) =>
                            setSkill(i, { anchors: skill.anchors.map((a, j) => (j === level ? e.target.value : a)) })
                          }
                        />
                      </div>
                    );
                  })}
                </fieldset>

                <Field
                  id={roles.controlId(`${at}.coreQuestion`)}
                  label="Core question"
                  error={error(`${at}.coreQuestion`)}
                >
                  <textarea
                    {...control(`${at}.coreQuestion`)}
                    className="inp"
                    value={skill.coreQuestion}
                    onChange={(e) => setSkill(i, { coreQuestion: e.target.value })}
                  />
                </Field>

                <Field
                  id={roles.controlId(`${at}.probeLimit`)}
                  label="Probe limit"
                  hint={
                    short
                      ? "Under 5 minutes: at most 1 probe per skill."
                      : "Up to 2 follow-ups if the answer lacks evidence."
                  }
                  error={error(`${at}.probeLimit`)}
                >
                  <select
                    {...control(`${at}.probeLimit`, "hint")}
                    className="inp"
                    value={short ? Math.min(skill.probeLimit, 1) : skill.probeLimit}
                    onChange={(e) => setSkill(i, { probeLimit: Number(e.target.value) })}
                  >
                    <option value={0}>0 probes</option>
                    <option value={1}>1 probe</option>
                    <option value={2} disabled={short}>
                      2 probes
                    </option>
                  </select>
                </Field>

                <div className="f fc g2">
                  <h3 className="h3">
                    Probe questions <span className="muted">(optional)</span>
                  </h3>
                  {skill.probes.map((probe, j) => {
                    const code = `${at}.probes.${j}.gapCode`;
                    const text = `${at}.probes.${j}.text`;
                    const change = (next: Partial<typeof probe>) =>
                      setSkill(i, { probes: skill.probes.map((p, k) => (k === j ? { ...p, ...next } : p)) });
                    return (
                      <div className="f fw g3 as" key={j}>
                        <Field id={roles.controlId(code)} label="Gap code" error={error(code)} className="grow">
                          <input
                            {...control(code)}
                            className="inp mono"
                            value={probe.gapCode}
                            onChange={(e) => change({ gapCode: e.target.value })}
                          />
                        </Field>
                        <Field id={roles.controlId(text)} label="Probe question" error={error(text)} className="grow">
                          <input
                            {...control(text)}
                            className="inp"
                            value={probe.text}
                            onChange={(e) => change({ text: e.target.value })}
                          />
                        </Field>
                        <Button
                          size="sm"
                          aria-label={`Remove probe ${j + 1} of skill ${i + 1}`}
                          onClick={() => setSkill(i, { probes: skill.probes.filter((_, k) => k !== j) })}
                        >
                          <Icon name="trash" size="sm" />
                        </Button>
                      </div>
                    );
                  })}
                  <div>
                    <Button
                      size="sm"
                      disabled={skill.probes.length >= 20}
                      onClick={() => setSkill(i, { probes: [...skill.probes, { gapCode: "", text: "" }] })}
                    >
                      <Icon name="plus" size="sm" />
                      Add probe question
                    </Button>
                  </div>
                </div>
              </section>
            );
          })}

          <div className="f fw g3 ac">
            <Button
              disabled={draft.criteria.length >= roles.MAX_CRITERIA}
              onClick={() => set({ criteria: [...draft.criteria, roles.emptyCriterion()] })}
            >
              <Icon name="plus" size="sm" />
              Add skill
            </Button>
            <span className="sm muted">
              {draft.criteria.length} of {roles.MAX_CRITERIA} skills
            </span>
          </div>
        </div>

        <aside className="sum f fc g4" style={{ flex: "1 1 300px", minWidth: 0 }} aria-label="Summary">
          <section className="card f fc g3">
            <h2 className="h3">Weights</h2>
            <div className="f ac jb fw g2">
              <span className="num">{total / 100}%</span>
              <Badge tone={total === 10000 ? "ok" : "bad"} icon={total === 10000 ? "check-circle" : "alert"}>
                {total === 10000
                  ? "Total is 100%"
                  : total > 10000
                    ? `Over by ${(total - 10000) / 100}%`
                    : `Short by ${(10000 - total) / 100}%`}
              </Badge>
            </div>
            <div className="bar" role="img" aria-label={`Weights total ${total / 100} percent`}>
              <i
                style={{
                  width: `${Math.min(100, total / 100)}%`,
                  background: total === 10000 ? "var(--ok)" : "var(--bad)",
                }}
              />
            </div>
            {draft.criteria.map((skill) => (
              <div className="kv" key={skill.key}>
                <span>{skill.name || "Unnamed skill"}</span>
                <span>{skill.weight || 0}%</span>
              </div>
            ))}
          </section>
          <section className="card f fc g2">
            <h2 className="h3">Time</h2>
            <div className="kv">
              <span>Interview length</span>
              <span>{draft.minutes || 0} min</span>
            </div>
            <div className="kv">
              <span>Needed at least</span>
              <span>{roles.neededSeconds(draft)} s</span>
            </div>
          </section>
          <div className="f fc g2">
            <Button type="submit" variant="primary" disabled={busy}>
              <Icon name={busy ? "loader" : "check"} size="sm" />
              {busy ? "Publishing…" : "Publish role"}
            </Button>
            <p className="hint">Publishing locks the role. You can still copy it later.</p>
          </div>
        </aside>
      </form>
    </>
  );
}
