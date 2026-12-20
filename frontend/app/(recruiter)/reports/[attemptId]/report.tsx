"use client";

import { useState } from "react";
import { PageHeader } from "@/components/page-header";
import { ErrorPanel, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import { useReport } from "@/hooks/useReport";
import type { Result } from "@/lib/api";
import { isPublished, type Published, type Report as ReportData } from "@/lib/report";
import { DecisionPanel, History } from "./decision";
import { Findings } from "./findings";
import { TurnTimings } from "./timings";

export default function Report({ attemptId }: { attemptId: string }) {
  const { report, failure, retry, refresh } = useReport(attemptId);
  return (
    <>
      <PageHeader title="Report" subtitle="Every score, backed by their words." back>
        {report && isPublished(report) && (
          <Badge
            tone={report.status === "ready" ? "ok" : "warn"}
            icon={report.status === "ready" ? "check-circle" : "alert"}
          >
            {report.status === "ready" ? "Ready" : "Needs review"}
          </Badge>
        )}
      </PageHeader>
      {failure && <ErrorPanel failure={failure} onRetry={retry} />}
      {!report ? (
        !failure && <Loading />
      ) : report.status === "pending" ? (
        <Banner icon="loader" title="Evaluation in progress">
          The transcript is being matched to the rubric. This page updates by itself.
        </Banner>
      ) : report.status === "failed" ? (
        <Banner
          kind="bad"
          title="Evaluation failed"
          action={
            <Button size="sm" onClick={retry}>
              Check again
            </Button>
          }
        >
          {report.message} No score or level exists, so no decision can be recorded on this page.
        </Banner>
      ) : (
        isPublished(report) && <Review report={report} refresh={refresh} />
      )}
      {report && (
        <TurnTimings
          key={attemptId}
          attemptId={attemptId}
          {...(isPublished(report) ? { snapshotId: report.snapshotId, actions: report.actions } : {})}
        />
      )}
    </>
  );
}

function Review({ report, refresh }: { report: Published; refresh: () => Promise<Result<ReportData>> }) {
  // Quotes that failed verification, for this report only.
  const [disputed, setDisputed] = useState<{ report: string; claims: ReadonlySet<string> }>({
    report: "",
    claims: new Set(),
  });
  const [round, setRound] = useState(0);
  const version = `${report.reportId}:${report.snapshotId}`;
  const claims = disputed.report === version ? disputed.claims : new Set<string>();

  async function reload() {
    await refresh();
    setDisputed({ report: "", claims: new Set() });
    setRound((n) => n + 1);
  }

  return (
    <div className="split report-split">
      <div>
        <Findings
          key={`${version}:${round}`}
          report={report}
          disputed={claims}
          onDisputed={(key) => setDisputed({ report: version, claims: new Set([...claims, key]) })}
          onReload={reload}
        />
      </div>
      {/* Outside the keyed findings: a refreshed report must not discard a draft. */}
      <aside className="side" aria-label="Decision">
        <DecisionPanel report={report} disputed={claims.size > 0} refresh={refresh} />
      </aside>
      <div className="past">
        <History report={report} />
      </div>
    </div>
  );
}
