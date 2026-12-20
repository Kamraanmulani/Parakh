"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { z } from "zod";
import { Steps } from "@/components/steps";
import { Badge } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { Button, buttonVariants } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { useInterviewSession } from "@/hooks/useInterviewSession";
import type { CandidateSnapshot } from "@/lib/schemas/http";
import type { PromptKind, RecoverAction } from "@/lib/voice/protocol";
import { formatClock, roomStatus, type Line, type RoomState } from "@/lib/voice/state";
import { WithdrawButton } from "../../withdraw-button";

type Snapshot = z.infer<typeof CandidateSnapshot>;

const KIND: Record<PromptKind, string> = {
  opening: "Opening",
  core: "Question",
  probe: "Follow-up",
  clarification: "Clarification",
  repeat: "Repeated question",
  closing: "Closing",
};

/** `rescreen` has no control here: the message names the person to contact. */
const RECOVER: Partial<Record<RecoverAction, string>> = {
  repeat: "Repeat the question",
  replay: "Repeat the question",
  device: "Reconnect microphone",
  reconnect: "Reconnect",
  confirm_end: "Review",
};

const LINE_TAG: Record<Line["status"], string> = {
  asked: "",
  interrupted: "Interrupted",
  provisional: "Provisional · may change",
  saved: "Saved",
  shortened: "Saved · shown shortened",
  unsaved: "Not confirmed as saved",
};

/** `over`: the server's clock ran out, so nothing is left whatever this tab last heard. */
function Countdown({ deadline, budgetS, over }: { deadline: number | null; budgetS: number; over: boolean }) {
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (deadline === null) return;
    const tick = () => setNow(performance.now());
    tick();
    const timer = setInterval(tick, 500);
    document.addEventListener("visibilitychange", tick);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [deadline]);
  const left = over ? 0 : deadline === null || now === 0 ? budgetS * 1000 : deadline - now;
  return (
    <span className="rm-stat rm-time">
      <Icon name="clock" size="sm" />
      <span className="sr">Time remaining </span>
      {formatClock(left)} left
    </span>
  );
}

function Stat({ tone, icon, children }: { tone?: "ok" | "warn" | "bad"; icon: string; children: ReactNode }) {
  return (
    <span className={`rm-stat ${tone ?? ""}`}>
      <Icon name={icon} size="sm" />
      {children}
    </span>
  );
}

function Indicators({ state }: { state: RoomState }) {
  const connection =
    state.transport === "ready" ? (
      <Stat tone="ok" icon="wifi">Connected</Stat>
    ) : state.transport === "connecting" || state.transport === "reconnecting" ? (
      <Stat tone="warn" icon="wifi">{state.transport === "connecting" ? "Connecting…" : "Reconnecting…"}</Stat>
    ) : (
      <Stat icon="wifi-off">Not connected</Stat>
    );
  const mic = {
    off: <Stat icon="mic-off">Mic off</Stat>,
    listening: <Stat tone="ok" icon="mic">Mic live</Stat>,
    muted: <Stat tone="warn" icon="mic-off">Mic muted</Stat>,
    unavailable: <Stat tone="bad" icon="mic-off">Mic not working</Stat>,
  }[state.capture];
  return (
    <div className="rm-r" role="group" aria-label="Session status">
      {connection}
      {mic}
    </div>
  );
}

export default function LiveRoom({ snapshot, onWithdrawn }: { snapshot: Snapshot; onWithdrawn: () => void }) {
  const { state, interview } = useInterviewSession(snapshot.attemptId);
  const endDialog = useRef<HTMLDialogElement>(null);
  const [more, setMore] = useState(false);
  const [transcript, setTranscript] = useState(true);

  const live = state.transport === "ready";
  const speakingAi = state.playout === "playing" || state.playout === "buffering";
  const muted = state.capture === "muted";
  const answerable =
    live && !!state.prompt && !state.awaiting && state.prompt.kind !== "opening" && state.prompt.kind !== "closing";
  const joining = state.transport === "connecting" || state.transport === "reconnecting";
  const started = state.transport !== "idle" || !!state.stopped || state.ending;
  const status = roomStatus(state);
  const asked = state.notice?.action === "confirm_end";
  const timeUp = state.stopped?.code === "DEADLINE_PASSED";
  // Nothing more can happen here: the way on is the receipt.
  const overForGood = timeUp || state.stopped?.code === "ATTEMPT_CLOSED";

  // A spoken request to end opens the same confirmation as the button; nothing ends by itself.
  useEffect(() => {
    if (asked) endDialog.current?.showModal();
  }, [asked]);

  // Only finished things are announced: never partial captions or the ticking clock.
  const lastSaved = [...state.lines].reverse().find((l) => l.who === "you" && (l.status === "saved" || l.status === "shortened"));
  const lastAsked = state.prompt?.text ?? "";

  function keepGoing() {
    endDialog.current?.close();
    // Replaying the question also withdraws the pending spoken request on the server.
    if (asked) interview.control("repeat");
  }

  function control(type: "repeat" | "clarify" | "skip") {
    setMore(false);
    interview.control(type);
  }

  function recover(kind: RecoverAction) {
    if (kind === "repeat" || kind === "replay") interview.control("repeat");
    else if (kind === "device") void interview.replaceMic();
    else if (kind === "confirm_end") endDialog.current?.showModal();
    else if (kind === "reconnect") {
      interview.leave();
      void interview.join();
    }
  }
  const action = state.notice?.action;

  // Beside the orb while the interview runs; above the Join card before it.
  const question = (
    <section className={state.prompt ? "qbox" : "qbox waiting"} aria-labelledby="question-h">
      <div className="rm-eb">
        {snapshot.role.title}
        {state.prompt ? ` · ${KIND[state.prompt.kind]}` : ""}
        {state.saved > 0 ? ` · ${state.saved} saved now` : ""}
      </div>
      <h1 id="question-h" className="rm-q">
        {state.prompt?.text ?? "Your first question will appear here."}
      </h1>
    </section>
  );

  return (
    <>
      {!started && <Steps current={3} />}
      <div className="rm-top">
        <span className="rm-id">
          <Icon name="bot" size="sm" />
          <b>AI interviewer</b> Automated, not a person
        </span>
        <div className="f fw ac g4">
          <Countdown deadline={state.deadline} budgetS={snapshot.role.budgetS} over={timeUp} />
          <Indicators state={state} />
        </div>
      </div>

      <div className="rm-col cols cols-room" style={{ marginInline: "auto" }}>
        <div className="rm-main">
        <div className="rm-orbbox">
          <div className={`orb orb-${status.orb}`} aria-hidden="true">
            <i className="o1" />
            <i className="o2" />
            <i className="o3" />
          </div>
          <div>
            <div className="rm-state">{status.title}</div>
            <div className="rm-sub">{status.detail}</div>
          </div>
        </div>
        <p className="sr" role="status">
          {status.title === "You are speaking" || status.title.startsWith("Your turn") ? "" : status.title}
        </p>
        <p className="sr" aria-live="polite">
          {lastAsked}
        </p>
        <p className="sr" aria-live="polite">
          {lastSaved ? `Answer saved: ${lastSaved.text}` : ""}
        </p>

        {started && question}
        </div>

        <div className="rm-side">
        {!started && question}

        {state.takeover && (
          <Banner
            kind="warn"
            role="alert"
            title="Open in another tab"
            action={
              <Button size="sm" onClick={() => void interview.join(true)}>
                Use this tab
              </Button>
            }
          >
            Your interview is open somewhere else. Using this tab disconnects the other one.
          </Banner>
        )}
        {state.stopped && (
          <Banner
            kind="bad"
            role="alert"
            title={timeUp ? "Time is up" : "Interview paused"}
            action={
              overForGood ? (
                <Link className={buttonVariants({ size: "sm" })} href={`/interview/${snapshot.attemptId}/complete`}>
                  See your receipt
                </Link>
              ) : (
              state.stopped.retry &&
              (state.stopped.code === "FINISH_UNCONFIRMED" ? (
                <div className="f fc g2">
                  <Button size="sm" onClick={() => void interview.finish()}>
                    Try ending again
                  </Button>
                  <Button size="sm" onClick={() => void interview.join()}>
                    Return to interview
                  </Button>
                </div>
              ) : (
                <Button size="sm" onClick={() => void interview.join()}>
                  Reconnect
                </Button>
              ))
              )
            }
          >
            {state.stopped.message}
          </Banner>
        )}
        {state.soundBlocked && (
          <Banner
            kind="info"
            title="Your browser paused the sound"
            action={
              <Button size="sm" onClick={() => void interview.resumeSound()}>
                Resume audio
              </Button>
            }
          >
            Press the button to hear the interviewer.
          </Banner>
        )}
        {state.capture === "unavailable" && (
          <Banner
            kind="bad"
            role="alert"
            title="Microphone disconnected"
            action={
              <Button size="sm" onClick={() => void interview.replaceMic()}>
                Reconnect microphone
              </Button>
            }
          >
            Plug it in or choose a default microphone in your system, then reconnect.
          </Banner>
        )}
        {state.warning && (
          <Banner kind="warn" role={state.warning.scope === "session" ? "alert" : "status"} title="Time check">
            {state.warning.scope === "session"
              ? "About 30 seconds left in this interview."
              : "This topic is about to wrap up. Finish your point."}
          </Banner>
        )}
        {state.notice && (
          <Banner
            kind="warn"
            role="alert"
            title="Note"
            action={
              action && RECOVER[action] && (
                <Button size="sm" onClick={() => recover(action)}>
                  {RECOVER[action]}
                </Button>
              )
            }
          >
            {state.notice.message}
            {state.notice.action === "rescreen" && ` Contact ${snapshot.notice.supportContact}.`}
          </Banner>
        )}

        {!started && !state.takeover && (
          <div className="card f fc g3 ac">
            <p>
              {snapshot.status === "live"
                ? "Your saved answers are kept. The timer has kept running."
                : `The ${Math.round(snapshot.role.budgetS / 60)}-minute timer starts when you join and does not pause.`}
            </p>
            <Button variant="primary" onClick={() => void interview.join()}>
              <Icon name="mic" size="sm" />
              {snapshot.status === "live" ? "Resume interview" : "Join interview room"}
            </Button>
            <Link className="lnk" href="/join">
              Back to your interview steps
            </Link>
          </div>
        )}

        {started && (
          <section className="rm-trw" aria-labelledby="transcript-h">
            <div className="rm-trh">
              <h2 id="transcript-h" className="rm-th">
                Transcript
              </h2>
              <span>Audio is not stored</span>
              <button className="rm-lnk" aria-expanded={transcript} onClick={() => setTranscript(!transcript)}>
                {transcript ? "Hide transcript" : "Show transcript"}
              </button>
            </div>
            {transcript && (
              <div className="rm-tr" tabIndex={0} aria-label="Transcript, newest at the bottom" role="region">
                <div className="rm-tri">
                  {state.lines.length === 0 && <p className="muted">The conversation appears here.</p>}
                  {state.lines.map((line) => (
                    <div
                      key={line.key}
                      className={`rm-t rm-t-${line.who} ${line.status === "provisional" || line.status === "unsaved" ? "is-prov" : ""}`}
                    >
                      <div className="rm-t-h">
                        <b>{line.who === "ai" ? "AI interviewer" : "You"}</b>
                        {LINE_TAG[line.status] && (
                          <Badge tone={line.status === "saved" || line.status === "shortened" ? "ok" : ""}>
                            {LINE_TAG[line.status]}
                          </Badge>
                        )}
                      </div>
                      <p className="rm-t-x">{line.text}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        )}
        </div>
      </div>

      {(live || joining) && (
        <div className="rm-barw" onKeyDown={(e) => e.key === "Escape" && setMore(false)}>
          <nav className="rm-bar" aria-label="Interview controls">
            <button
              className="rm-b is-warn"
              aria-pressed={muted}
              disabled={!live || state.capture === "unavailable"}
              onClick={() => interview.mute(!muted)}
            >
              <Icon name={muted ? "mic" : "mic-off"} />
              {muted ? "Unmute" : "Mute"}
            </button>
            <button className="rm-b" disabled={!live || !speakingAi} onClick={interview.interrupt}>
              <Icon name="pause" />
              Interrupt
            </button>
            <button className="rm-b" disabled={!answerable} onClick={() => interview.control("repeat")}>
              <Icon name="repeat" />
              Repeat
            </button>
            <span className="rm-mw">
              <button className="rm-b" disabled={!live} aria-expanded={more} onClick={() => setMore(!more)}>
                <Icon name="more" />
                More
              </button>
              {more && (
                <div className="rm-menu" role="group" aria-label="More controls">
                  <button
                    className="rm-mi"
                    disabled={!answerable}
                    onClick={() => control("clarify")}
                  >
                    <Icon name="help" />
                    Clarify the question
                  </button>
                  <button
                    className="rm-mi"
                    disabled={!answerable}
                    onClick={() => control("skip")}
                  >
                    <Icon name="skip" />
                    Skip this question
                  </button>
                </div>
              )}
            </span>
            <span className="rm-sep" aria-hidden="true" />
            <button className="rm-end" onClick={() => endDialog.current?.showModal()}>
              <Icon name="stop" />
              End interview
            </button>
          </nav>
        </div>
      )}

      <dialog ref={endDialog} className="dlg" aria-labelledby="end-title" onCancel={() => asked && interview.control("repeat")}>
        <h2 id="end-title">End the interview now?</h2>
        <p>Your saved answers are sent for review by a person. You will not be able to continue.</p>
        <div className="f fw g3">
          <Button autoFocus onClick={keepGoing}>
            Keep going
          </Button>
          <Button
            variant="primary"
            onClick={() => {
              endDialog.current?.close();
              void interview.finish();
            }}
          >
            Yes, end interview
          </Button>
        </div>
      </dialog>

      <WithdrawButton
        attemptId={snapshot.attemptId}
        onConfirm={interview.leave}
        onUnconfirmed={interview.withdrawUnconfirmed}
        onWithdrawn={onWithdrawn}
      />
    </>
  );
}
