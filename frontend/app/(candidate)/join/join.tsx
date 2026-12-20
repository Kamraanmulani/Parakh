"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import type { z } from "zod";
import { ErrorPanel, Loading } from "@/components/states";
import { Hero, Steps } from "@/components/steps";
import { Banner } from "@/components/ui/banner";
import { Button, buttonVariants } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { failure, type Failure } from "@/lib/api";
import { boundAttempt, exchange, getSnapshot, inviteSecret } from "@/lib/candidate";
import type { CandidateSnapshot } from "@/lib/schemas/http";
import { WithdrawButton } from "../withdraw-button";
import Consent from "./consent";
import DeviceSetup from "./device-setup";

type Snapshot = z.infer<typeof CandidateSnapshot>;
type View =
  | { name: "loading" }
  | { name: "no-link" }
  | { name: "ready" } // a link is held, nothing has been sent
  | { name: "other"; current: string } // another interview is open in this browser
  | { name: "unavailable" }
  | { name: "error"; failure: Failure }
  | { name: "attempt"; snapshot: Snapshot; changed: boolean };

const CLOSED = ["completed", "declined", "withdrawn"];

export default function Join() {
  const [view, setView] = useState<View>({ name: "loading" });
  const [busy, setBusy] = useState(false);
  // Held in memory only. `key` is reused for every retry of the same link.
  const invite = useRef<{ secret: string; key: string; previous: string | null } | null>(null);

  const open = useCallback(async (id: string, changed = false) => {
    const result = await getSnapshot(id);
    if (!result.ok) return setView({ name: "error", failure: result });
    if (result.data.attemptId !== id) {
      return setView({
        name: "error",
        failure: failure("invalid", "INVALID_RESPONSE", "The service answered about another interview."),
      });
    }
    setView({ name: "attempt", snapshot: result.data, changed });
  }, []);

  const resume = useCallback(async () => {
    const bound = await boundAttempt();
    if (!bound.ok) return setView({ name: "error", failure: bound });
    if (!bound.data) return setView({ name: "no-link" });
    await open(bound.data);
  }, [open]);

  useEffect(() => {
    // Read the fragment once and remove it from the address and history straight away.
    function take() {
      const secret = inviteSecret(window.location.hash);
      if (!secret) return false;
      invite.current = { secret, key: crypto.randomUUID(), previous: null };
      window.history.replaceState(null, "", window.location.pathname);
      setView({ name: "ready" });
      return true;
    }
    if (!take()) {
      if (invite.current) setView({ name: "ready" });
      else void resume();
    }
    window.addEventListener("hashchange", take);
    return () => window.removeEventListener("hashchange", take);
  }, [resume]);

  /** `replace` is the candidate's explicit choice to leave another open interview. */
  async function join(replace = false) {
    const held = invite.current;
    if (!held) return;
    setBusy(true);
    try {
      const bound = await boundAttempt();
      if (!bound.ok) return setView({ name: "error", failure: bound });
      if (bound.data && !replace) {
        const current = await getSnapshot(bound.data);
        if (current.ok && !CLOSED.includes(current.data.status)) {
          return setView({ name: "other", current: bound.data });
        }
      }
      held.previous = bound.data;
      const result = await exchange(held.secret, held.key, held.previous);
      if (!result.ok) {
        if (result.status === 410) {
          invite.current = null;
          return setView({ name: "unavailable" });
        }
        return setView({ name: "error", failure: result });
      }
      invite.current = null;
      await open(result.data);
    } finally {
      setBusy(false);
    }
  }

  function keepCurrent(id: string) {
    invite.current = null;
    void open(id);
  }

  const heading = (title: string, icon = "mail") => (
    <>
      <Steps current={1} />
      <Hero icon={icon} title={title} />
    </>
  );

  switch (view.name) {
    case "loading":
      return (
        <>
          {heading("Join your interview")}
          <Loading label="Opening…" />
        </>
      );
    case "no-link":
      return (
        <>
          {heading("Join your interview")}
          <Banner title="Open your invitation link">
            This browser has no active interview. Open the private link you were sent, exactly as it was sent.
          </Banner>
        </>
      );
    case "ready":
      return (
        <>
          <Steps current={1} />
          <Hero icon="mail" title="Join your interview">
            <p className="tagline">Speak your skill.</p>
          </Hero>
          <div className="card f fc g4">
            <p>You have been invited to a first-round interview. Joining uses your link and shows the notice.</p>
            <ul className="facts">
              <li>
                <Icon name="bot" />
                The interviewer is an AI, not a person.
              </li>
              <li>
                <Icon name="lock" />
                Nothing starts until you accept the notice.
              </li>
              <li>
                <Icon name="mic-off" />
                No audio is used yet.
              </li>
            </ul>
            <Button variant="primary" className="btn-wide" disabled={busy} onClick={() => join()}>
              {busy ? "Joining…" : "Join interview"}
            </Button>
          </div>
        </>
      );
    case "other":
      return (
        <>
          {heading("Another interview is open", "info")}
          <Banner kind="warn" role="alert" title="This browser already has an interview in progress">
            Using the new link leaves that one. It is not deleted.
          </Banner>
          <div className="actions">
            <Button variant="primary" disabled={busy} onClick={() => keepCurrent(view.current)}>
              Continue the current one
            </Button>
            <Button disabled={busy} onClick={() => join(true)}>
              Use the new link
            </Button>
          </div>
        </>
      );
    case "unavailable":
      return (
        <>
          {heading("Join your interview")}
          <Banner kind="bad" title="This link is not available">
            It may be wrong, already used, expired or withdrawn. We cannot say which. Ask the person who invited you for
            a new link.
          </Banner>
        </>
      );
    case "error":
      return (
        <>
          {heading("Join your interview")}
          <ErrorPanel failure={view.failure} />
          <div className="actions">
            <Button disabled={busy} onClick={() => (invite.current ? join() : void resume())}>
              Try again
            </Button>
          </div>
        </>
      );
    case "attempt":
      return <Attempt view={view} reload={(changed) => open(view.snapshot.attemptId, changed)} />;
  }
}

function Attempt({ view, reload }: { view: Extract<View, { name: "attempt" }>; reload: (changed?: boolean) => void }) {
  const { snapshot, changed } = view;
  const { attemptId, status, allowedActions, consent, notice } = snapshot;
  const stale = !!consent && consent.noticeVersion !== notice.noticeVersion;

  if (CLOSED.includes(status)) {
    return (
      <>
        <Steps current={4} />
        <Hero icon="check-circle" tone="muted" title="This interview is closed">
          <Link className={buttonVariants({ variant: "primary" })} href={`/interview/${attemptId}/complete`}>
            See your receipt
          </Link>
        </Hero>
      </>
    );
  }

  let body;
  if (allowedActions.includes("accept") && (status === "awaiting_consent" || stale)) {
    body = (
      <Consent
        key={notice.noticeVersion}
        snapshot={snapshot}
        changed={changed || stale}
        onRecorded={() => reload()}
        onStale={() => reload(true)}
      />
    );
  } else if (allowedActions.includes("start")) {
    body = <DeviceSetup attemptId={attemptId} />;
  } else if (allowedActions.includes("resume")) {
    body = (
      <>
        <Steps current={3} />
        <Hero icon="repeat" title="Welcome back">
          <p className="eyebrow">Interview in progress</p>
          <p>Your saved answers are kept. The interview clock has kept running.</p>
          <Link className={buttonVariants({ variant: "primary" })} href={`/interview/${attemptId}`}>
            Resume interview
          </Link>
        </Hero>
      </>
    );
  } else {
    body = (
      <>
        <Hero icon="info" tone="warn" title="Join your interview" />
        <Banner kind="warn" title="Nothing can be done with this interview right now">
          Ask the person who invited you for help.
        </Banner>
      </>
    );
  }

  return (
    <>
      {body}
      {allowedActions.includes("withdraw") && <WithdrawButton attemptId={attemptId} onWithdrawn={() => reload()} />}
    </>
  );
}
