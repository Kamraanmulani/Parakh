"use client";

import { useCallback, useState } from "react";
import { ErrorPanel, Loading } from "@/components/states";
import { Button } from "@/components/ui/button";
import { useResource } from "@/hooks/useResource";
import {
  duration,
  fetchAnalytics,
  SMALL_SAMPLE,
  TARGETS,
  WINDOWS,
  type Aggregate,
  type Analytics,
} from "@/lib/metrics";

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

const REASONS: Record<string, string> = {
  disconnected: "time ran out while disconnected",
  declined: "declined consent",
  withdrawn: "withdrew",
};

/** Operational figures for the window. They describe the service, never a candidate's ability. */
export default function Quality() {
  const [hours, setHours] = useState<number>(WINDOWS[0].hours);
  const load = useCallback((signal: AbortSignal) => fetchAnalytics(hours, signal), [hours]);
  const { state, retry } = useResource(load);
  return (
    <section aria-labelledby="quality" className="f fc g3">
      <div className="f jb ac fw g2">
        <h2 id="quality" className="h2">
          Interview quality
        </h2>
        <div className="f g2 ac">
          <label>
            Window{" "}
            <select className="sel" value={hours} onChange={(e) => setHours(Number(e.target.value))}>
              {WINDOWS.map((w) => (
                <option key={w.hours} value={w.hours}>
                  {w.label}
                </option>
              ))}
            </select>
          </label>
          <Button size="sm" onClick={retry}>
            Refresh
          </Button>
        </div>
      </div>
      {state.status === "loading" && <Loading label="Loading measurements…" />}
      {state.status === "error" && <ErrorPanel failure={state.failure} onRetry={retry} />}
      {state.status === "ready" && <Figures data={state.data} />}
    </section>
  );
}

function Figures({ data }: { data: Analytics }) {
  const reasons = Object.entries(data.abandonmentReasons)
    .map(([code, n]) => `${n} ${REASONS[code] ?? code}`)
    .join(", ");
  return (
    <div className="f fc g3">
      <p className="sm muted">
        {data.providerMode === "live" ? "Live providers" : "Fixture providers (scripted, not real speech)"} ·{" "}
        {when(data.from)} to {when(data.to)}
      </p>

      <h3 className="h3">Responsiveness</h3>
      <div className="scroll-x" tabIndex={0} role="group" aria-label="Response times">
        <table className="timing">
          <caption className="sr">Measured response times in this window</caption>
          <thead>
            <tr>
              {["Measure", "Median (p50)", "p95", "Target (p95)", "Samples"].map((h) => (
                <th key={h} scope="col">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <Times name="Audible wait" value={data.audibleMs} target={TARGETS.audibleMs} />
            <Times name="Interruption to silence" value={data.interruptMs} target={TARGETS.interruptMs} />
            <Times name="Resume after reconnect" value={data.resumeMs} target={TARGETS.resumeMs} />
          </tbody>
        </table>
      </div>
      <p className="sm muted">
        Times are measured in the candidate’s browser. With fewer than {SMALL_SAMPLE} samples, p95 is close to the
        single worst one.
      </p>

      <h3 className="h3">Conversation quality</h3>
      <dl className="metrics">
        <Figure
          label="Completed"
          value={data.completed}
          note={`${data.active} active, ${data.abandoned} abandoned${reasons ? ` (${reasons})` : ""}`}
        />
        <Figure
          label="Core questions answered"
          value={data.coverageBp === null ? "Unavailable" : `${data.coverageBp / 100}%`}
          note="Across completed interviews. Not a report’s evidence coverage."
        />
        <Figure
          label="Interruptions"
          value={data.interruptCount}
          note={`${data.falseInterruptCount} false: stopped, then no words`}
        />
        <Figure
          label="Reconnects"
          value={data.reconnectAttempts === 0 ? 0 : `${data.reconnectSuccesses} of ${data.reconnectAttempts}`}
          note={data.reconnectAttempts === 0 ? "None attempted" : "Succeeded"}
        />
        <Figure label="Early end of turn" value={data.endpointErrors} note="The candidate kept talking" />
      </dl>

      <details className="card dt">
        <summary>System health</summary>
        <dl className="metrics">
          <Figure label="Repeat requests" value={data.repeatCount} />
          <Figure label="Provider throttles" value={data.throttles} />
          <Figure
            label="Evaluation backlog"
            value={data.queueAgeMs === null ? "None waiting" : duration(data.queueAgeMs)}
            note={data.queueAgeMs === null ? undefined : "Age of the oldest waiting job"}
          />
          <Figure label="Failed evaluations" value={data.failedJobs} />
        </dl>
      </details>
    </div>
  );
}

function Figure({ label, value, note }: { label: string; value: number | string; note?: string }) {
  return (
    <div>
      <dt className="eyebrow">{label}</dt>
      <dd>
        <span className="num">{value}</span>
        {note && <span className="xs muted">{note}</span>}
      </dd>
    </div>
  );
}

function Times({ name, value, target }: { name: string; value: Aggregate; target: number }) {
  const over = value.p95 !== null && value.p95 > target;
  const gaps = [value.missing && `${value.missing} not measured`, value.timeouts && `${value.timeouts} timed out`]
    .filter(Boolean)
    .join(", ");
  return (
    <tr>
      <th scope="row">{name}</th>
      <td>{duration(value.p50)}</td>
      <td className={over ? "over" : undefined}>
        {duration(value.p95)}
        {over && " · over target"}
      </td>
      <td>under {duration(target)}</td>
      <td>
        {value.count}
        {value.count > 0 && value.count < SMALL_SAMPLE && <span className="xs muted"> (small)</span>}
        {gaps && <span className="xs muted"> · {gaps}</span>}
      </td>
    </tr>
  );
}
