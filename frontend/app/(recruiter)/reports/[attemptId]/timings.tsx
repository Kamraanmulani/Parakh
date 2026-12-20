"use client";

import { useCallback, useState } from "react";
import { ErrorPanel, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useResource } from "@/hooks/useResource";
import { duration, failed, fetchTimings, outcomeText, slowest, STAGES, type Timing, type Timings } from "@/lib/metrics";
import type { Action } from "@/lib/report";
import { Inspector } from "./evidence";

interface Props {
  attemptId: string;
  /** Known once a report is published; without it a turn cannot be opened in the transcript. */
  snapshotId?: string;
  actions?: Action[];
}

/** How long each reply took, stage by stage (S8). */
export function TurnTimings(props: Props) {
  const { attemptId } = props;
  const load = useCallback((signal: AbortSignal) => fetchTimings(attemptId, signal), [attemptId]);
  const { state, retry } = useResource(load);
  return (
    <section aria-label="Turn timings">
      <details className="card dt">
        <summary>
          <h2 className="h2">Turn timings</h2>
          <span className="sm muted">
            {state.status === "ready" ? headline(state.data) : state.status === "error" ? "Could not load" : "Loading…"}
          </span>
        </summary>
        <div className="f fc g3">
          {state.status === "loading" && <Loading label="Loading timings…" />}
          {state.status === "error" && <ErrorPanel failure={state.failure} onRetry={retry} />}
          {state.status === "ready" && <Turns data={state.data} {...props} />}
          <div>
            <Button size="sm" onClick={retry}>
              Refresh
            </Button>
          </div>
        </div>
      </details>
    </section>
  );
}

function headline({ turns }: Timings): string {
  const count = `${turns.length} ${turns.length === 1 ? "turn" : "turns"}`;
  const worst = slowest(turns);
  return worst < 0
    ? `${count}, no audible wait measured`
    : `${count}, slowest audible wait ${duration(turns[worst]!.audibleMs)} (turn ${worst + 1})`;
}

/** The table compares these; every stage is in the chosen turn's bars below it. */
const COLUMNS = (["audibleMs", "decisionMs", "ttsFirstAudioMs"] as const).map(
  (key) => STAGES.find((s) => s.key === key)!,
);

const keyOf = (turn: Timing, index: number) => turn.turnId ?? `${turn.traceId}:${index}`;

function Turns({ data, attemptId, snapshotId, actions = [] }: Props & { data: Timings }) {
  const [chosen, setChosen] = useState<string | null>(null);
  const [opened, setOpened] = useState<string | null>(null);
  const worst = slowest(data.turns);
  if (data.turns.length === 0) return <p className="sm muted">No timed turns were recorded for this interview.</p>;

  const found = data.turns.findIndex((t, i) => keyOf(t, i) === chosen);
  const index = found >= 0 ? found : Math.max(worst, 0);
  const turn = data.turns[index]!;
  const longest = Math.max(0, ...STAGES.map((s) => turn[s.key] ?? 0));

  return (
    <>
      <p className="sm muted">
        {data.providerMode === "live" ? "Live providers" : "Fixture providers (scripted, not real speech)"}. Select a
        turn to see all its stages.
      </p>
      <div className="scroll-x" tabIndex={0} role="group" aria-label="Timing table">
        <table className="timing">
          <caption className="sr">Each interviewer turn and its measured stages</caption>
          <thead>
            <tr>
              <th scope="col">Turn</th>
              <th scope="col">Outcome</th>
              {COLUMNS.map((s) => (
                <th key={s.key} scope="col" title={s.where}>
                  {s.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.turns.map((t, i) => (
              <tr key={keyOf(t, i)} className={i === worst ? "slowest" : undefined} aria-selected={i === index}>
                <th scope="row">
                  <button
                    type="button"
                    className="lnk"
                    onClick={() => {
                      setChosen(keyOf(t, i));
                      setOpened(null); // the transcript belongs to the turn it was opened from
                    }}
                  >
                    Turn {i + 1}
                  </button>
                  {i === worst && <Badge tone="warn">Slowest</Badge>}
                </th>
                <td className={failed(t.outcome) ? "over" : undefined}>{outcomeText(t.outcome)}</td>
                {COLUMNS.map((s) => (
                  <td key={s.key} className={t[s.key] === null ? "muted" : undefined}>
                    {duration(t[s.key])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="f fc g2" role="group" aria-label={`Stages of turn ${index + 1}`}>
        <h3 className="h3">
          Turn {index + 1}: {outcomeText(turn.outcome)}
        </h3>
        <p className="xs muted">
          Each bar is its own interval, measured where it says. They overlap and are not added together. First model
          token is not measured, because replies are not streamed.
        </p>
        <ul className="plain f fc g1">
          {STAGES.map((s) => (
            <li key={s.key} className="stage">
              <span className="sm">
                <b>{s.label}</b> <span className="xs muted">{s.where}</span>
              </span>
              <span className="bar" aria-hidden="true">
                {turn[s.key] !== null && longest > 0 && <i style={{ width: `${(turn[s.key]! / longest) * 100}%` }} />}
              </span>
              <span className="sm">{duration(turn[s.key])}</span>
            </li>
          ))}
        </ul>
        {turn.turnId === null ? (
          <p className="sm muted">No reply was produced, so there is no turn to open.</p>
        ) : !snapshotId ? (
          <p className="sm muted">The transcript opens once a report is published.</p>
        ) : (
          <div>
            <Button size="sm" onClick={() => setOpened(turn.turnId)}>
              Show turn {index + 1} in transcript
            </Button>
          </div>
        )}
      </div>
      {opened && snapshotId && (
        <Inspector
          key={opened}
          attemptId={attemptId}
          snapshotId={snapshotId}
          turnId={opened}
          criterion="timed turn"
          actions={actions}
          onInvalid={() => {}}
          onClose={() => setOpened(null)}
        />
      )}
    </>
  );
}
