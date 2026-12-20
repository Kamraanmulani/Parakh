"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { CandidateAttempt } from "../../candidate-attempt";
import LiveRoom from "./live-room";

export default function Room({ id }: { id: string }) {
  const router = useRouter();
  return (
    <CandidateAttempt id={id} heading="Interview">
      {(snapshot) =>
        snapshot.allowedActions.includes("start") || snapshot.allowedActions.includes("resume") ? (
          <LiveRoom snapshot={snapshot} onWithdrawn={() => router.push(`/interview/${id}/complete`)} />
        ) : (
          <>
            <h1 className="h1">Interview</h1>
            <p>There is nothing to join right now.</p>
            <Link className="lnk" href={snapshot.status === "awaiting_consent" ? "/join" : `/interview/${id}/complete`}>
              {snapshot.status === "awaiting_consent" ? "Back to your interview steps" : "See your receipt"}
            </Link>
          </>
        )
      }
    </CandidateAttempt>
  );
}
