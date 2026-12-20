"use client";

import { useState, type FormEvent } from "react";
import { ErrorPanel } from "@/components/states";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import { describe, Field } from "@/components/ui/field";
import { Icon } from "@/components/ui/icon";
import type { Failure, Result } from "@/lib/api";
import { createOperation } from "@/lib/idempotency";
import { recordDecision, type DecisionBody } from "@/lib/recruiter";
import { hasGaps, OUTCOMES, type Published, type Report } from "@/lib/report";

type Outcome = DecisionBody["outcome"];
interface Draft {
  outcome: Outcome | null; // never preselected
  reason: string;
  overrides: Record<string, { level: string; reason: string }>;
  acknowledged: boolean;
}
type Errors = Record<string, string>;

const EMPTY: Draft = { outcome: null, reason: "", overrides: {}, acknowledged: false };

function check(draft: Draft, needsAcknowledgement: boolean): Errors {
  const errors: Errors = {};
  if (!draft.outcome) errors.outcome = "Choose Advance, Reject or Request another screen.";
  if (!draft.reason.trim()) errors.reason = "Write a reason, so the next reviewer can see why.";
  for (const [criterionId, override] of Object.entries(draft.overrides)) {
    if (override.level !== "" && !override.reason.trim())
      errors[`override-${criterionId}`] = "Give a reason for this override.";
  }
  if (needsAcknowledgement && !draft.acknowledged) errors.acknowledged = "Confirm that you have read the gaps.";
  return errors;
}

/**
 * The human decision. The draft lives only in this component's memory, so it survives a
 * conflict and a report refresh, and is gone when the page is left.
 */
export function DecisionPanel({
  report,
  disputed,
  refresh,
}: {
  report: Published;
  /** A cited quote failed verification on this page. */
  disputed: boolean;
  refresh: () => Promise<Result<Report>>;
}) {
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [errors, setErrors] = useState<Errors>({});
  const [failure, setFailure] = useState<Failure | null>(null);
  const [saved, setSaved] = useState<number | null>(null);
  const [conflict, setConflict] = useState(false);
  const [busy, setBusy] = useState(false);
  const [operation] = useState(() => createOperation<DecisionBody>());
  const needsAcknowledgement = hasGaps(report);
  const latest = report.decisions.at(-1);
  // A decided report opens on what was saved; the empty form appears only when asked for.
  const [editing, setEditing] = useState(!latest);

  const set = (change: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...change }));
    setSaved(null);
  };
  const setOverride = (criterionId: string, change: Partial<{ level: string; reason: string }>) =>
    set({ overrides: { ...draft.overrides, [criterionId]: { level: "", reason: "", ...draft.overrides[criterionId], ...change } } });

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || conflict || disputed) return;
    setFailure(null);
    setSaved(null);
    const found = check(draft, needsAcknowledgement);
    setErrors(found);
    const first = Object.keys(found)[0];
    if (first) return document.getElementById(`decision-${first}`)?.focus();
    const body: DecisionBody = {
      outcome: draft.outcome!,
      reason: draft.reason.trim(),
      overrides: report.ratings.flatMap((r) => {
        const o = draft.overrides[r.criterionId];
        return o && o.level !== ""
          ? [{ criterionId: r.criterionId, level: Number(o.level), reason: o.reason.trim() }]
          : [];
      }),
      expectedRevision: report.revision,
      acknowledgeGaps: needsAcknowledgement && draft.acknowledged,
    };
    setBusy(true);
    // The same report and body keep one key, so an unconfirmed save can be repeated safely.
    const result = await operation.run(
      JSON.stringify([report.reportId, body]),
      () => body,
      (held, key) => recordDecision(report.reportId, held, key),
    );
    if (!result) return;
    if (result.ok) {
      await refresh();
      setDraft(EMPTY);
      setSaved(result.data.revision);
      setEditing(false);
    } else if (result.code === "REVISION_CONFLICT") {
      await refresh(); // show what was saved first; this draft stays
      setConflict(true);
    } else {
      setFailure(result);
      // Signed out or no longer allowed: the refresh takes the report off the page.
      if (result.status === 401 || result.status === 404) await refresh();
    }
    setBusy(false);
  }

  function cancel() {
    setDraft(EMPTY);
    setErrors({});
    setFailure(null);
    setConflict(false);
    setEditing(false);
  }

  return (
    <section className="card f fc g3" aria-labelledby="decision-h">
      <div>
        <h2 id="decision-h" className="h2">
          Your decision
        </h2>
        <p className="sm muted">
          {editing
            ? "Nothing is chosen for you."
            : "A change is added to the history."}
        </p>
      </div>

      {saved !== null && (
        <Banner kind="ok" title="Decision saved">
          Saved as revision {saved}. It is in the history. A later decision is added beside it.
        </Banner>
      )}
      {conflict && (
        <Banner
          kind="warn"
          role="alert"
          title="Someone else saved first"
          action={
            <Button size="sm" onClick={() => setConflict(false)}>
              I have read it, keep my draft
            </Button>
          }
        >
          Nothing of yours was saved. Read the newer decision in the history, then confirm to continue.
        </Banner>
      )}
      {disputed && (
        <Banner kind="bad" title="Decision unavailable">
          A cited quote failed verification. Reload the report first.
        </Banner>
      )}

      {!editing && latest ? (
        <div className="f fc g3">
          <div className="saved">
            <p>
              <b>{OUTCOMES[latest.outcome].label}</b>: {latest.reason}
            </p>
            <p className="xs muted">
              Revision {latest.revision} · {new Date(latest.createdAt).toLocaleString()}
            </p>
          </div>
          <Button
            onClick={() => {
              setSaved(null);
              setEditing(true);
            }}
          >
            Change decision
          </Button>
        </div>
      ) : (
        <form className="f fc g3" noValidate onSubmit={save}>
          <fieldset className="plain f fc g2" aria-describedby={errors.outcome ? "decision-outcome-error" : undefined}>
            <legend className="lab">Outcome (required)</legend>
            {Object.entries(OUTCOMES).map(([value, { label, help }], n) => (
              <label key={value} className={draft.outcome === value ? "rad sel" : "rad"}>
                <input
                  id={n === 0 ? "decision-outcome" : undefined}
                  type="radio"
                  name="outcome"
                  value={value}
                  checked={draft.outcome === value}
                  onChange={() => set({ outcome: value as Outcome })}
                />
                <span>
                  <b>{label}</b>
                  {/* Shown for the chosen outcome only, to keep the form short; always read out. */}
                  <span className={draft.outcome === value ? "help sm muted" : "sr"}> {help}</span>
                </span>
              </label>
            ))}
            {errors.outcome && <Problem id="decision-outcome-error">{errors.outcome}</Problem>}
          </fieldset>

          <Field id="decision-reason" label="Reason (required)" error={errors.reason}>
            <textarea
              className="inp"
              maxLength={10000}
              value={draft.reason}
              onChange={(e) => set({ reason: e.target.value })}
              {...describe("decision-reason", undefined, errors.reason)}
            />
          </Field>

          <details className="dt">
            <summary>Override a skill level (optional)</summary>
            <p className="hint">An override needs a reason. The machine’s level stays visible and unchanged.</p>
            <div className="f fc g3">
              {report.ratings.map((r) => {
                const override = draft.overrides[r.criterionId];
                const id = `decision-override-${r.criterionId}`;
                const error = errors[`override-${r.criterionId}`];
                return (
                  <div key={r.criterionId} className="f fc g2">
                    <label className="f g2 ac jb sm">
                      <span className="grow">{r.name}</span>
                      <select
                        className="inp"
                        style={{ width: 150, flex: "none" }}
                        aria-label={`Override level for ${r.name}`}
                        value={override?.level ?? ""}
                        onChange={(e) => setOverride(r.criterionId, { level: e.target.value })}
                      >
                        <option value="">No override</option>
                        {[0, 1, 2, 3].map((level) => (
                          <option key={level} value={level}>
                            Level {level}
                          </option>
                        ))}
                      </select>
                    </label>
                    {override && override.level !== "" && (
                      <Field id={id} label={`Reason for the ${r.name} override`} error={error}>
                        <textarea
                          className="inp"
                          maxLength={10000}
                          value={override.reason}
                          onChange={(e) => setOverride(r.criterionId, { reason: e.target.value })}
                          {...describe(id, undefined, error)}
                        />
                      </Field>
                    )}
                  </div>
                );
              })}
            </div>
          </details>

          {needsAcknowledgement && (
            <div className="f fc g1">
              <label className="f g3 as sm">
                <input
                  id="decision-acknowledged"
                  type="checkbox"
                  className="check"
                  checked={draft.acknowledged}
                  aria-invalid={errors.acknowledged ? true : undefined}
                  onChange={(e) => set({ acknowledged: e.target.checked })}
                />
                <span>I have read the unresolved gaps listed in this report.</span>
              </label>
              {errors.acknowledged && <Problem id="decision-acknowledged-error">{errors.acknowledged}</Problem>}
            </div>
          )}

          {failure && (
            <>
              <ErrorPanel failure={failure} />
              {failure.retryable && <p className="sm">Not confirmed. Save again: it will not be recorded twice.</p>}
            </>
          )}
          <Button type="submit" variant="primary" disabled={busy || conflict || disputed}>
            {busy ? "Saving…" : "Save decision"}
          </Button>
          {latest && (
            <Button variant="quiet" disabled={busy} onClick={cancel}>
              Cancel
            </Button>
          )}
        </form>
      )}
    </section>
  );
}

function Problem({ id, children }: { id: string; children: string }) {
  return (
    <p className="err" id={id}>
      <Icon name="alert" size="sm" />
      {children}
    </p>
  );
}

/** Appended human decisions, newest first. The machine findings are never rewritten by them. */
export function History({ report }: { report: Published }) {
  const criteria = new Map(report.ratings.map((r) => [r.criterionId, r]));
  return (
    <section className="card f fc g2" aria-labelledby="history-h">
      <h2 id="history-h" className="h3">
        Decision history
      </h2>
      {report.decisions.length === 0 ? (
        <p className="sm muted">No decision yet.</p>
      ) : (
        <ol className="plain timeline f fc g3" reversed>
          {[...report.decisions].reverse().map((d) => (
            <li key={d.revision} className="f fc g1 sm">
              <span className="muted xs">
                Revision {d.revision} · {new Date(d.createdAt).toLocaleString()} · Reviewer {d.reviewerId.slice(0, 8)}
              </span>
              <span>
                <b>{OUTCOMES[d.outcome].label}</b>: {d.reason}
              </span>
              {d.overrides.map((o) => {
                const rating = criteria.get(o.criterionId);
                return (
                  <span key={o.criterionId}>
                    Override, {rating?.name ?? "unknown skill"}: level {o.level} (machine:{" "}
                    {rating?.level ?? "insufficient evidence"}). {o.reason}
                  </span>
                );
              })}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
