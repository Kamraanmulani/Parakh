"use client";

import { useCallback } from "react";
import type { z } from "zod";
import { ResourceView } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { useResource } from "@/hooks/useResource";
import { api, call } from "@/lib/api";
import { Report as ReportSchema, responses } from "@/lib/schemas/http";

export default function Report({ attemptId }: { attemptId: string }) {
  const load = useCallback(
    (signal: AbortSignal) =>
      call(responses.getReport, () =>
        api.GET("/api/v1/attempts/{id}/report", { params: { path: { id: attemptId } }, signal }),
      ),
    [attemptId],
  );
  const { state, retry } = useResource(load);
  return (
    <>
      <div>
        <h1 className="h1">Report</h1>
        <p className="tagline">Every score, backed by their words.</p>
      </div>
      <ResourceView state={state} retry={retry}>
        {(report) => <Summary report={report} />}
      </ResourceView>
    </>
  );
}

// Status, totals and anchors only. Quotes, citations and decisions are not built yet.
function Summary({ report }: { report: z.infer<typeof ReportSchema> }) {
  if (report.status === "pending") {
    return (
      <Banner icon="loader" title="Evaluation in progress">
        The transcript is being matched to the rubric.
      </Banner>
    );
  }
  if (report.status === "failed") {
    return (
      <Banner kind="bad" title="Evaluation failed">
        {report.message}
      </Banner>
    );
  }
  const coverage = report.coverageBp / 100;
  return (
    <>
      <section className="card f fw g5" aria-label="Summary">
        <div style={{ flex: "1 1 180px" }}>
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
        <div style={{ flex: "1 1 180px" }}>
          <div className="eyebrow">Evidence coverage</div>
          <div className="big">{coverage}%</div>
          <div className="bar" role="img" aria-label={`Coverage ${coverage} percent`}>
            <i style={{ width: `${coverage}%` }} />
          </div>
        </div>
      </section>
      {report.ratings.map((rating) => (
        <section className="sk" key={rating.criterionId} aria-label={rating.name}>
          <div className="f jb as fw g3">
            <div>
              <div className="eyebrow">Weight {rating.weightBp / 100}%</div>
              <h2 className="h2">{rating.name}</h2>
            </div>
            {rating.level === null ? (
              <Badge tone="warn" icon="alert">
                Insufficient evidence
              </Badge>
            ) : (
              <Badge tone="ok" icon="check-circle">
                Level {rating.level} of 3
              </Badge>
            )}
          </div>
          <div className="f fc g1">
            {rating.anchors.map((anchor, level) => (
              <div key={level} className={level === rating.level ? "anch on" : "anch"}>
                <span className="lv">{level}</span>
                <span>{anchor}</span>
              </div>
            ))}
          </div>
        </section>
      ))}
    </>
  );
}
