"use client";

import { useEffect, useRef, useState } from "react";
import { ErrorPanel, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import type { Failure } from "@/lib/api";
import {
  citationProblem,
  clock,
  fetchTurns,
  flagText,
  highlight,
  reasonText,
  type Action,
  type Evidence,
  type Turn,
} from "@/lib/report";

interface Props {
  attemptId: string;
  snapshotId: string;
  /** The turn to open. With `evidence` its quote is checked and highlighted. */
  turnId: string;
  evidence?: Evidence;
  claim?: string;
  criterion: string;
  actions: Action[];
  onInvalid: () => void;
  onClose: () => void;
}

type State =
  | { status: "loading" }
  | { status: "error"; failure: Failure }
  | { status: "invalid"; problem: string }
  | { status: "ready"; turns: Turn[]; cursor: string | null };

/** Transcript context for one citation or question. Give it a new `key` per selection. */
export function Inspector(props: Props) {
  const { attemptId, snapshotId, turnId, evidence, onInvalid } = props;
  const [state, setState] = useState<State>({ status: "loading" });
  const [round, setRound] = useState(0);
  const [busy, setBusy] = useState(false);
  const [moreError, setMoreError] = useState<Failure | null>(null);
  const target = useRef<HTMLLIElement>(null);
  const report = useRef(onInvalid);
  useEffect(() => {
    report.current = onInvalid;
  });

  useEffect(() => {
    const controller = new AbortController();
    fetchTurns(attemptId, { snapshotId, aroundTurnId: turnId }, controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return; // a later selection replaced this one
        const problem = result.ok
          ? evidence
            ? citationProblem(result.data.items, evidence)
            : null
          : result.status === 404
            ? "The cited turn is not in this transcript."
            : null;
        if (problem) {
          setState({ status: "invalid", problem });
          report.current();
        } else if (result.ok) {
          setState({ status: "ready", turns: result.data.items, cursor: result.data.nextCursor });
        } else setState({ status: "error", failure: result });
      },
      () => {}, // aborted
    );
    return () => controller.abort();
  }, [attemptId, snapshotId, turnId, evidence, round]);

  const settled = state.status !== "loading";
  useEffect(() => {
    if (!settled) return;
    target.current?.focus({ preventScroll: true });
    target.current?.scrollIntoView({ block: "center" });
  }, [settled]);

  async function more(cursor: string) {
    setBusy(true);
    setMoreError(null);
    const result = await fetchTurns(attemptId, { snapshotId, cursor });
    setBusy(false);
    if (!result.ok) return setMoreError(result);
    setState((old) =>
      old.status === "ready"
        ? { status: "ready", turns: [...old.turns, ...result.data.items], cursor: result.data.nextCursor }
        : old,
    );
  }

  const back = (
    <Button size="sm" onClick={props.onClose}>
      <Icon name="arrow-l" size="sm" />
      {evidence ? "Back to claim" : "Close transcript"}
    </Button>
  );

  return (
    <section className="card f fc g3" aria-label={`Transcript for ${props.criterion}`}>
      <div className="f jb ac fw g2">
        <div>
          <div className="eyebrow">{evidence ? "Evidence" : "Transcript"} · {props.criterion}</div>
          {props.claim && (
            <p className="sm">
              <b>Claim:</b> {props.claim}
            </p>
          )}
        </div>
        {back}
      </div>
      {state.status === "loading" && <Loading label="Loading the transcript…" />}
      {state.status === "error" && (
        <ErrorPanel
          failure={state.failure}
          onRetry={() => {
            setState({ status: "loading" });
            setRound((n) => n + 1);
          }}
        />
      )}
      {state.status === "invalid" && (
        <Banner kind="bad" title="This quote could not be verified">
          {state.problem} The claim is withheld. Reload the report before deciding.
        </Banner>
      )}
      {state.status === "ready" && (
        <>
          <ol className="plain f fc g2">
            {state.turns.map((turn) => (
              <TurnRow
                key={turn.turnId}
                turn={turn}
                evidence={evidence?.turnId === turn.turnId ? evidence : undefined}
                actions={props.actions.filter((a) => a.turnId === turn.turnId)}
                turns={state.turns}
                ref={turn.turnId === turnId ? target : undefined}
              />
            ))}
          </ol>
          {moreError && <ErrorPanel failure={moreError} />}
          <div className="f g2 fw">
            {state.cursor && (
              <Button size="sm" disabled={busy} onClick={() => more(state.cursor!)}>
                {busy ? "Loading…" : "Show later turns"}
              </Button>
            )}
            {back}
          </div>
        </>
      )}
    </section>
  );
}

function TurnRow({
  turn,
  evidence,
  actions,
  turns,
  ref,
}: {
  turn: Turn;
  evidence?: Evidence;
  actions: Action[];
  turns: Turn[];
  ref?: React.Ref<HTMLLIElement>;
}) {
  const candidate = turn.speaker === "candidate";
  const parts = evidence ? highlight(turn.text, evidence) : null;
  const correctedBy = turns.find((t) => t.supersedesId === turn.turnId);
  return (
    <li
      ref={ref}
      id={`turn-${turn.turnId}`}
      tabIndex={-1}
      className={candidate ? "cap cap-you" : "cap cap-ai"}
      style={{ maxWidth: "100%" }}
    >
      <div className="cap-h f fw g2">
        <span className={candidate ? "chip chip-you" : "chip chip-ai"}>
          <Icon name={candidate ? "user" : "bot"} size="sm" />
          {candidate ? "Candidate" : "AI interviewer"}
        </span>
        <span className="xs muted">
          {turn.kind} · {clock(turn.startMs)}
        </span>
        {turn.delivery && turn.delivery !== "complete" && <Badge tone="warn">Playback {turn.delivery}</Badge>}
        {turn.flags.map((flag) => (
          <Badge key={flag} tone={flag === "approximate_times" ? "" : "warn"}>
            {flagText(flag)}
          </Badge>
        ))}
      </div>
      {/* Plain React text: nothing a candidate or model said is ever treated as markup. */}
      <p className="cap-t">
        {parts ? (
          <>
            {parts.before}
            <mark>{parts.quote}</mark>
            {parts.after}
          </>
        ) : (
          turn.text
        )}
      </p>
      {turn.supersedesId && (
        <p className="sm">
          This corrects <a className="lnk" href={`#turn-${turn.supersedesId}`}>an earlier answer</a>.
        </p>
      )}
      {correctedBy && (
        <p className="sm">
          Corrected in <a className="lnk" href={`#turn-${correctedBy.turnId}`}>a later answer</a>.
        </p>
      )}
      {actions.map((action) => (
        <p className="sm muted" key={`${action.turnId}-${action.reasonCode}`}>
          Why asked: {reasonText(action.reasonCode)}
        </p>
      ))}
    </li>
  );
}
