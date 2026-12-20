"use client";

import Link from "next/link";
import { Hero, Steps } from "@/components/steps";
import { CandidateAttempt } from "../../../candidate-attempt";

interface Kind {
  icon: string;
  tone: "ok" | "warn" | "muted";
  title: string;
  lead: string;
  next: string[];
}

const RECEIPTS: Record<string, Kind> = {
  completed: {
    icon: "check-circle",
    tone: "ok",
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
    tone: "muted",
    title: "You declined the interview",
    lead: "No interview took place and no audio was used.",
    next: ["This link no longer works for an interview.", "You do not need to do anything else."],
  },
  withdrawn: {
    icon: "eye-off",
    tone: "warn",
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
              <Hero icon="clock" tone="muted" title="Interview receipt">
                <p>This interview has not finished</p>
                <Link className="lnk" href={`/interview/${id}`}>
                  Back to the interview
                </Link>
              </Hero>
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
            <Steps current={4} />
            <Hero icon={kind.icon} tone={kind.tone} title={kind.title}>
              <p className="muted">{kind.lead}</p>
            </Hero>
            <div className="cols cols-receipt">
            <section className="card f fc g2" aria-labelledby="receipt">
              <h2 id="receipt" className="h3">
                Receipt
              </h2>
              <dl className="pairs">
                {rows.map(([key, value]) => (
                  <div key={key}>
                    <dt>{key}</dt>
                    <dd>{value}</dd>
                  </div>
                ))}
              </dl>
            </section>
            <section className="card f fc g3" aria-labelledby="next">
              <h2 id="next" className="h3">
                What happens next
              </h2>
              <ol className="nexts">
                {kind.next.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </section>
            </div>
            <p className="foot">No score or evaluation is shown here. Questions: {snapshot.notice.supportContact}.</p>
          </>
        );
      }}
    </CandidateAttempt>
  );
}
