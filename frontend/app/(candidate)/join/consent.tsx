"use client";

import { useState, type FormEvent } from "react";
import type { z } from "zod";
import { ErrorPanel } from "@/components/states";
import { Steps } from "@/components/steps";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import type { Failure } from "@/lib/api";
import { recordConsent } from "@/lib/candidate";
import { createOperation } from "@/lib/idempotency";
import type { CandidateSnapshot } from "@/lib/schemas/http";

type Choice = "accept" | "decline";

export default function Consent({
  snapshot,
  changed,
  onRecorded,
  onStale,
}: {
  snapshot: z.infer<typeof CandidateSnapshot>;
  changed: boolean;
  onRecorded: () => void;
  onStale: () => void;
}) {
  const { notice, role, attemptId } = snapshot;
  const [choice, setChoice] = useState<Choice | null>(null); // never preselected
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [operation] = useState(() => createOperation<Choice>());

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!choice) return;
    setBusy(true);
    setFailure(null);
    const result = await operation.run(
      `${notice.noticeVersion}:${choice}`,
      () => choice,
      (body, key) => recordConsent(attemptId, notice.noticeVersion, body, key),
    );
    if (!result) return;
    setBusy(false);
    if (result.ok) return onRecorded();
    if (result.code === "STALE_NOTICE") {
      setChoice(null); // the decision was about the old notice
      return onStale();
    }
    setFailure(result);
  }

  const option = (value: Choice, title: string, text: string) => (
    <label className={choice === value ? "rad sel" : "rad"}>
      <input type="radio" name="choice" checked={choice === value} onChange={() => setChoice(value)} />
      <span>
        <b className="b">{title}</b>
        <br />
        <span className="sm muted">{text}</span>
      </span>
    </label>
  );

  return (
    <>
      <Steps current={1} />
      <div className="page-title">
        <div className="eyebrow">Invitation · {role.title}</div>
        <h1 className="h1">Read this before you decide</h1>
        <p className="muted">
          First-round AI interview · {Math.round(role.budgetS / 60)} minutes · English (India) · one sitting
        </p>
      </div>
      {changed && (
        <Banner kind="warn" role="alert" title="The notice changed">
          Please read it and decide again to continue.
        </Banner>
      )}
      <div className="cols cols-notice">
      <section className="notice f fc g3" aria-label={`Interview notice, version ${notice.noticeVersion}`}>
        <p>{notice.text}</p>
        <dl className="pairs">
          {[
            ["Interviewer", "An AI, not a person"],
            ["Purpose", "First-round screening for this role"],
            ["Who decides", "A person, never the computer"],
            ["Processors", notice.processors.join(", ")],
            ["Audio", "Used live, not kept"],
            ["Transcript kept", `${notice.retentionDays} days`],
            ["Timer", "Starts with the interview and does not pause"],
            ["Another format", notice.supportContact],
          ].map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>
      <form className="f fc g3" onSubmit={submit}>
        <fieldset className="plain">
          <legend className="h3">Your decision</legend>
          <div className="choices">
            {option("accept", "Accept", "I have read the notice. Continue to the device check.")}
            {option("decline", "Decline", "I do not want an AI interview. Nothing is recorded.")}
          </div>
        </fieldset>
        <p className="hint">Nothing is selected until you choose. You can still withdraw later.</p>
        {failure && <ErrorPanel failure={failure} />}
        <div className="f fw g3 ac">
          <Button type="submit" variant="primary" disabled={!choice || busy}>
            {busy ? "Saving…" : "Confirm my choice"}
          </Button>
          {!choice && <span className="sm muted">Choose Accept or Decline first.</span>}
        </div>
      </form>
      </div>
    </>
  );
}
