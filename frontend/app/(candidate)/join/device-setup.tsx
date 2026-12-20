"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Steps } from "@/components/steps";
import { Badge, type Tone } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { chosenMic } from "@/lib/interview-services";
import { createDeviceCheck, initialDeviceState, type MicStatus } from "@/lib/device-check";

const SEGMENTS = 12;

const STATUS: Record<MicStatus, [Tone, string, string]> = {
  off: ["", "info", "Not checked yet"],
  asking: ["ai", "loader", "Waiting for permission"],
  working: ["ok", "check-circle", "Working"],
  blocked: ["bad", "mic-off", "Permission blocked"],
  missing: ["bad", "alert", "No device found"],
  busy: ["bad", "alert", "Device busy"],
  lost: ["bad", "mic-off", "Disconnected"],
  unsupported: ["bad", "alert", "Not supported"],
};

const PROBLEMS: Partial<Record<MicStatus, [string, string]>> = {
  blocked: ["Microphone is blocked", "Allow the microphone for this site in your browser’s address bar, then press Retry."],
  missing: ["No microphone found", "Connect a microphone or headset, then press Retry."],
  busy: ["Microphone is in use", "Close other apps or tabs using the microphone, then press Retry."],
  lost: ["Microphone disconnected", "Reconnect it or choose another, then press Retry."],
  unsupported: ["This browser cannot run the interview", "Use a current version of Chrome or Edge on this device."],
};

export default function DeviceSetup({ attemptId }: { attemptId: string }) {
  const router = useRouter();
  const [mic, setMic] = useState(initialDeviceState);
  const [speaker, setSpeaker] = useState<"unchecked" | "played" | "heard" | "silent">("unchecked");
  const [slow, setSlow] = useState(false);
  const [check] = useState(() => createDeviceCheck((change) => setMic((old) => ({ ...old, ...change }))));

  useEffect(() => {
    const devices = navigator.mediaDevices;
    const changed = () => void check.refresh();
    devices?.addEventListener("devicechange", changed);
    window.addEventListener("pagehide", check.stop);
    return () => {
      devices?.removeEventListener("devicechange", changed);
      window.removeEventListener("pagehide", check.stop);
      check.stop();
    };
  }, [check]);

  // An unanswered permission prompt leaves the request pending forever; say so.
  useEffect(() => {
    if (mic.status !== "asking") return;
    const timer = setTimeout(() => setSlow(true), 8000);
    return () => clearTimeout(timer);
  }, [mic.status]);

  function start(deviceId?: string) {
    setSlow(false);
    setSpeaker("unchecked");
    void check.start(deviceId);
  }

  const [tone, icon, label] = STATUS[mic.status];
  const problem = PROBLEMS[mic.status];
  const lit = Math.round(mic.level * SEGMENTS);
  const ready = mic.status === "working" && mic.heard && speaker === "heard";

  function proceed() {
    check.stop(); // the room opens its own capture
    chosenMic.deviceId = mic.deviceId;
    router.push(`/interview/${attemptId}`);
  }

  return (
    <>
      <Steps current={2} />
      <div className="page-title">
        <p className="eyebrow">Notice accepted · Device check</p>
        <h1 className="h1">Check your microphone and speaker</h1>
        <p className="muted">
          Nothing is recorded or sent during this check. The interview has not started and the timer is not running.
        </p>
      </div>
      {problem && (
        <Banner
          kind="bad"
          role="alert"
          title={problem[0]}
          action={
            mic.status !== "unsupported" && (
              <Button size="sm" onClick={() => start()}>
                <Icon name="repeat" size="sm" />
                Retry
              </Button>
            )
          }
        >
          {problem[1]}
        </Banner>
      )}
      {mic.status === "asking" && slow && (
        <Banner
          kind="warn"
          title="Still waiting for your answer"
          action={
            <Button
              size="sm"
              onClick={() => {
                check.stop();
                setMic(initialDeviceState);
              }}
            >
              Cancel
            </Button>
          }
        >
          Your browser is asking for the microphone, usually near the address bar. Choose Allow.
        </Banner>
      )}

      <div className="cols cols-devices">
      <section className="card f fc g4" aria-labelledby="mic-h">
        <div className="dev-head">
          <h2 id="mic-h" className="h3">
            <span className={mic.status === "working" && mic.heard ? "num-dot done" : "num-dot"}>1</span> Microphone
          </h2>
          <Badge tone={tone} icon={icon}>
            {label}
          </Badge>
        </div>
        {mic.status === "off" && (
          <div>
            <Button variant="primary" onClick={() => start()}>
              <Icon name="mic" size="sm" />
              Check my microphone
            </Button>
          </div>
        )}
        {mic.devices.length > 0 && (
          <div className="field">
            <label className="lab" htmlFor="mic">
              Microphone
            </label>
            <select id="mic" className="inp" value={mic.deviceId} onChange={(e) => start(e.target.value)}>
              {mic.devices.map((device) => (
                <option key={device.deviceId} value={device.deviceId}>
                  {device.label}
                </option>
              ))}
            </select>
          </div>
        )}
        <div className="field">
          <span className="lab" id="level-h">
            Input level
          </span>
          <div
            className="mbar"
            role="meter"
            aria-labelledby="level-h"
            aria-valuemin={0}
            aria-valuemax={SEGMENTS}
            aria-valuenow={lit}
          >
            {Array.from({ length: SEGMENTS }, (_, i) => (
              <span key={i} className={i < lit ? (i >= 10 ? "hot" : "on") : ""} />
            ))}
          </div>
          <p className="hint">
            {mic.status !== "working"
              ? "No sound is being measured."
              : mic.heard
                ? "Sound is reaching the microphone."
                : "Say a few words to see the bar move."}
          </p>
        </div>
      </section>

      <section className="card f fc g3" aria-labelledby="speaker-h">
        <div className="dev-head">
          <h2 id="speaker-h" className="h3">
            <span className={speaker === "heard" ? "num-dot done" : "num-dot"}>2</span> Speaker
          </h2>
          <Badge tone={speaker === "heard" ? "ok" : speaker === "silent" ? "warn" : ""}>
            {speaker === "heard" ? "Heard it" : speaker === "silent" ? "Not heard" : "Not checked yet"}
          </Badge>
        </div>
        <div className="f fw g3 ac">
          <Button disabled={mic.status !== "working"} onClick={() => check.tone() && setSpeaker("played")}>
            <Icon name="volume" size="sm" />
            Play test sound
          </Button>
          <span className="sm muted">Then tell us if you heard it.</span>
        </div>
        <div className="f fw g2">
          <Button size="sm" disabled={speaker === "unchecked"} onClick={() => setSpeaker("heard")}>
            I heard it
          </Button>
          <Button size="sm" disabled={speaker === "unchecked"} onClick={() => setSpeaker("silent")}>
            I did not hear it
          </Button>
        </div>
        {speaker === "silent" && (
          <p className="sm">Raise the volume or choose another output in your system settings, then play it again.</p>
        )}
      </section>
      </div>

      <div className="f fc g2 center">
        <Button variant="primary" className="btn-wide" disabled={!ready} onClick={proceed}>
          Continue to the interview room
          <Icon name="arrow-r" size="sm" />
        </Button>
        {!ready && <span className="sm muted">Available when the microphone and speaker both work.</span>}
      </div>
    </>
  );
}
