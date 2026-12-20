"use client";

import { Icon } from "@/components/ui/icon";
import { CandidateAttempt } from "../../../candidate-attempt";

interface Kind {
  icon: string;
  color: string;
  title: string;
  lead: string;
  next: string[];
}

const RECEIPTS: Record<string, Kind> = {
  completed: {
    icon: "check-circle",
    color: "var(--ok)",
    title: "Your interview is complete",
    lead: "Thank you. Your saved answers will be reviewed.",
    next: [
      "A person reviews your interview. A computer does not decide.",
      "The hiring team contacts you about the result.",
      "You can still withdraw until the transcript is deleted.",
    ],
  },
  declined: {
    icon: "ban",
    color: "var(--muted)",
    title: "You declined the interview",
    lead: "No interview took place and no audio was used.",
    next: ["This link no longer works for an interview.", "You do not need to do anything else."],
  },
  withdrawn: {
    icon: "eye-off",
    color: "var(--warn)",
    title: "You withdrew from the interview",
    lead: "Your interview is hidden from reviewers and will be deleted.",
    next: ["Your answers will not be assessed.", "This cannot be undone. To try again, ask for a new link."],
  },
};

const when = (iso: string) => new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });

export default function Receipt({ id }: { id: string }) {
  return (
    <CandidateAttempt id={id} heading="Interview receipt">
      {(snapshot) => {
        const kind = RECEIPTS[snapshot.status];
        if (!kind) {
          return (
            <>
              <h1 className="h1">Interview receipt</h1>
              <p>This interview has not finished</p>
            </>
          );
        }
        const rows = [
          ["Reference", snapshot.attemptId],
          ["Role", snapshot.role.title],
          ...(snapshot.endedAt ? [["Ended", when(snapshot.endedAt)]] : []),
          ["Audio", snapshot.status === "declined" ? "Never used" : "Not stored"],
        ];
        return (
          <>
            <div className="f g3 as">
              <span style={{ color: kind.color }}>
                <Icon name={kind.icon} size="lg" />
              </span>
              <div>
                <h1 className="h1">{kind.title}</h1>
                <p className="tagline">Speak your skill.</p>
                <p className="muted">{kind.lead}</p>
              </div>
            </div>
            <section className="card f fc g1" aria-labelledby="receipt">
              <h2 id="receipt" className="h3">
                Receipt
              </h2>
              {rows.map(([key, value]) => (
                <div className="kv" key={key}>
                  <span>{key}</span>
                  <span>{value}</span>
                </div>
              ))}
            </section>
            <section className="card f fc g3" aria-labelledby="next">
              <h2 id="next" className="h3">
                What happens next
              </h2>
              <ol className="f fc g2" style={{ margin: 0, paddingLeft: 20, listStyle: "decimal" }}>
                {kind.next.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </section>
            <p className="sm muted">
              No score or evaluation is shown here. Questions: {snapshot.notice.supportContact}.
            </p>
          </>
        );
      }}
    </CandidateAttempt>
  );
}
