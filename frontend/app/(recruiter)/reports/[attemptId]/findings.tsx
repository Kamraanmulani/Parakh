"use client";

import { useRef, useState } from "react";
import { LevelMeter } from "@/components/level-meter";
import { Badge } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import { clock, reasonText, type Action, type Evidence, type Published, type Rating } from "@/lib/report";
import { Inspector } from "./evidence";

interface Selection {
  id: string;
  criterionId: string;
  turnId: string;
  evidence?: Evidence;
  claimKey?: string;
  claim?: string;
}

/** The machine assessment, read only. Give it a `key` of the report and snapshot. */
export function Findings({
  report,
  disputed,
  onDisputed,
  onReload,
}: {
  report: Published;
  disputed: ReadonlySet<string>;
  onDisputed: (claimKey: string) => void;
  onReload: () => void;
}) {
  const [selected, setSelected] = useState<Selection | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);

  function open(selection: Selection, button: HTMLButtonElement) {
    opener.current = button;
    setSelected(selection);
  }
  function close() {
    setSelected(null);
    // The button is gone when its claim was just withheld.
    if (opener.current?.isConnected) opener.current.focus();
    else document.getElementById("findings")?.focus();
  }

  const coverage = report.coverageBp / 100;
  const missing = report.ratings.filter((r) => r.status !== "supported");
  return (
    <div className="f fc g5" id="findings" tabIndex={-1}>
      <section className="card scores" aria-label="Summary">
        <div>
          <div className="eyebrow">Overall score</div>
          {report.overall === null ? (
            <>
              <div className="big" style={{ color: "var(--warn)" }}>
                No score
              </div>
              <p className="sm muted">Insufficient evidence. A score needs evidence for every skill.</p>
            </>
          ) : (
            <div className="big">
              {report.overall.toFixed(2)}
              <span className="sm muted"> / 100</span>
            </div>
          )}
        </div>
        <div>
          <div className="eyebrow">Evidence coverage</div>
          <div className="big">{coverage}%</div>
          <div className="bar" role="img" aria-label={`Coverage ${coverage} percent`}>
            <i style={{ width: `${coverage}%` }} />
          </div>
        </div>
        <div>
          <div className="eyebrow">Levels (out of 3)</div>
          <ul className="plain levels f fc g1">
            {report.ratings.map((r) => (
              <li key={r.criterionId} className="sm">
                <span>{r.name}</span>
                <LevelMeter level={r.level} />
                <b>{r.level === null ? "Insufficient evidence" : `${r.level} of 3`}</b>
              </li>
            ))}
          </ul>
        </div>
      </section>

      {report.overall === null && (
        <Banner kind="warn" title={`Needs review: coverage is ${coverage}%`}>
          No level was guessed for {missing.map((r) => r.name).join(", ")}. Read the gaps below.
        </Banner>
      )}
      {disputed.size > 0 && (
        <Banner
          kind="bad"
          title="A cited quote failed verification"
          action={
            <Button size="sm" onClick={onReload}>
              Reload report
            </Button>
          }
        >
          Do not rely on this report until a reload shows valid evidence.
        </Banner>
      )}

      {report.ratings.map((rating) => (
        <Skill
          key={rating.criterionId}
          rating={rating}
          actions={report.actions.filter((a) => a.criterionId === rating.criterionId && a.reasonCode !== "OPENING")}
          disputed={disputed}
          selected={selected?.criterionId === rating.criterionId ? selected : null}
          onOpen={open}
          inspector={
            selected?.criterionId === rating.criterionId && (
              <Inspector
                key={selected.id}
                attemptId={report.attemptId}
                snapshotId={report.snapshotId}
                turnId={selected.turnId}
                evidence={selected.evidence}
                claim={selected.claimKey && disputed.has(selected.claimKey) ? undefined : selected.claim}
                criterion={rating.name}
                actions={report.actions}
                onInvalid={() => selected.claimKey && onDisputed(selected.claimKey)}
                onClose={close}
              />
            )
          }
        />
      ))}

      <details className="card dt">
        <summary>How this was assessed</summary>
        <p className="sm">
          A grader read the saved transcript against the published anchors. A separate verifier checked that each
          quote supports its claim. Code calculated coverage and score. It is evidence for your decision, not a
          decision.
        </p>
        <dl className="sm">
          <Version label="Model" value={report.modelId === "none" ? "No model ran (fixture mode)" : report.modelId} />
          <Version label="Prompt version" value={report.promptVersion} />
          <Version label="Transcript version" value={report.transcriptVersion} />
          <Version label="Role version" value={report.roleVersionId} />
          <Version label="Report" value={report.reportId} />
        </dl>
      </details>
    </div>
  );
}

function Version({ label, value }: { label: string; value: string }) {
  return (
    <div className="kv">
      <dt>{label}</dt>
      <dd className="mono" style={{ margin: 0, overflowWrap: "anywhere" }}>
        {value}
      </dd>
    </div>
  );
}

function Skill({
  rating,
  actions,
  disputed,
  selected,
  onOpen,
  inspector,
}: {
  rating: Rating;
  actions: Action[];
  disputed: ReadonlySet<string>;
  selected: Selection | null;
  onOpen: (selection: Selection, button: HTMLButtonElement) => void;
  inspector: React.ReactNode;
}) {
  const { criterionId, level } = rating;
  return (
    <section className="sk" aria-label={rating.name}>
      <div className="f jb as fw g3">
        <div>
          <div className="eyebrow">Weight {rating.weightBp / 100}%</div>
          <h2 className="h2">{rating.name}</h2>
        </div>
        {level === null ? (
          <Badge tone="warn" icon="alert">
            Insufficient evidence
          </Badge>
        ) : (
          <Badge tone={level === 0 ? "bad" : "ok"} icon={level === 0 ? "alert" : "check-circle"}>
            Level {level} of 3
          </Badge>
        )}
      </div>

      <ol className="plain f fc g1" aria-label="Rubric anchors">
        {rating.anchors.map((anchor, n) => (
          <li key={n} className={n === level ? "anch on" : "anch"} aria-current={n === level ? "true" : undefined}>
            <span className="lv">{n}</span>
            <span className="grow">{anchor}</span>
            {n === level && <Badge tone="ok">Matched</Badge>}
          </li>
        ))}
      </ol>

      {rating.claims.length > 0 && (
        <div className="sub ruled">
          <h3 className="h3">Claims, each tied to the candidate’s words</h3>
          <ul className="plain f fc g4">
            {rating.claims.map((claim) =>
              disputed.has(claim.key) ? (
                <li key={claim.key} className="sm muted">
                  A claim was withheld: its quote does not match the transcript.
                </li>
              ) : (
                <li key={claim.key} className="f fc g2">
                  <span>{claim.text}</span>
                  {claim.evidence.map((evidence, n) => {
                    const id = `${claim.key}#${n}`;
                    return (
                      <div className="qrow" key={id}>
                        <button
                          type="button"
                          className="quote"
                          aria-expanded={selected?.id === id}
                          onClick={(event) =>
                            onOpen(
                              { id, criterionId, turnId: evidence.turnId, evidence, claimKey: claim.key, claim: claim.text },
                              event.currentTarget,
                            )
                          }
                        >
                          “{evidence.quote}”<span className="sr"> — {rating.name}, {clock(evidence.startMs)}. Open the full answer</span>
                        </button>
                        <span className="when">
                          {clock(evidence.startMs)}
                          {evidence.flags.includes("superseded") && " · corrected later"}
                        </span>
                      </div>
                    );
                  })}
                </li>
              ),
            )}
          </ul>
        </div>
      )}
      {selected?.evidence && inspector}

      <div className="sub ruled">
        <h3 className="h3">Gaps</h3>
        {rating.gaps.length === 0 ? (
          <p className="sm muted">No gaps recorded.</p>
        ) : (
          <ul className="bullets">
            {rating.gaps.map((gap) => (
              <li key={gap}>{gap}</li>
            ))}
          </ul>
        )}
      </div>
      {rating.followUp && (
        <div className="follow">
          <h3 className="h3">Suggested follow-up</h3>
          <p>{rating.followUp}</p>
        </div>
      )}

      {actions.length > 0 && (
        <details className="dt">
          <summary>Why each question was asked</summary>
          <ul className="plain f fc g2">
            {actions.map((action, n) => {
              const id = `action:${criterionId}:${n}`;
              return (
                <li key={id} className="sm">
                  <span>{reasonText(action.reasonCode)} </span>
                  <span className="mono muted">
                    {action.reasonCode}
                    {action.gapCode && ` · ${action.gapCode}`} · {action.remainingS} s left
                  </span>{" "}
                  <Button
                    size="sm"
                    variant="quiet"
                    onClick={(event) => onOpen({ id, criterionId, turnId: action.turnId }, event.currentTarget)}
                  >
                    Show in transcript
                  </Button>
                </li>
              );
            })}
          </ul>
        </details>
      )}
      {selected && !selected.evidence && inspector}
    </section>
  );
}
