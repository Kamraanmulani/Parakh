"use client";

import { useState } from "react";
import { ErrorPanel, Loading } from "@/components/states";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import { useReport } from "@/hooks/useReport";
import type { Result } from "@/lib/api";
import { isPublished, type Published, type Report as ReportData } from "@/lib/report";
import { DecisionPanel, History } from "./decision";
import { Findings } from "./findings";

export default function Report({ attemptId }: { attemptId: string }) {
  const { report, failure, retry, refresh } = useReport(attemptId);
  return (
    <>
      <div>
        <h1 className="h1">Report</h1>
        <p className="tagline">Every score, backed by their words.</p>
      </div>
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
    <div className="f fw g5 as">
      <div style={{ flex: "999 1 520px", minWidth: 0 }}>
        <Findings
          key={`${version}:${round}`}
          report={report}
          disputed={claims}
          onDisputed={(key) => setDisputed({ report: version, claims: new Set([...claims, key]) })}
          onReload={reload}
        />
      </div>
      {/* Outside the keyed findings: a refreshed report must not discard a draft. */}
      <aside className="f fc g4" style={{ flex: "1 1 320px", minWidth: 0 }} aria-label="Decision">
        <DecisionPanel report={report} disputed={claims.size > 0} refresh={refresh} />
        <History report={report} />
      </aside>
    </div>
  );
}
