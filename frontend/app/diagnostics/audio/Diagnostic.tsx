"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { AudioSession } from "./audio-session";
import { detectCapabilities, REQUIREMENTS, type Capabilities } from "./capabilities";
import { sanitizedFindings, type Observations } from "./findings";
import { selfTest } from "./self-test";

type Status = "idle" | "requesting" | "capturing" | "stopped";

const INITIAL: Observations = {
  capabilities: null, capture: null, level: null, maxPeak: 0, output: "unrecorded", toneHeard: "unrecorded",
  echo: null, deviceChanges: 0, errors: [], selfTests: [], tracksStopped: null,
};

const MIC_HELP: Record<string, string> = {
  NotAllowedError: "Microphone permission was denied or dismissed. Allow it in the browser's site settings, then retry.",
  NotFoundError: "No microphone was found. Connect one, then retry.",
  NotReadableError: "The microphone is busy or unreadable. Close other apps that use it, then retry.",
  OverconstrainedError: "The selected microphone is unavailable. Choose another input, then retry.",
  NotSupportedError: "This browser cannot capture at the chosen context rate. Use the device default.",
};

export default function Diagnostic() {
  const session = useRef<AudioSession | null>(null);
  const [data, setData] = useState<Observations>(INITIAL);
  const [consent, setConsent] = useState(false);
  const [status, setStatus] = useState<Status>("idle");
  const [rate, setRate] = useState("");
  const [deviceId, setDeviceId] = useState("");
  const [inputs, setInputs] = useState<MediaDeviceInfo[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const patch = useCallback((next: Partial<Observations>) => setData((old) => ({ ...old, ...next })), []);
  const record = useCallback((text: string) => setData((old) => ({ ...old, errors: [...old.errors, text] })), []);

  const listInputs = useCallback(async () => {
    const devices = await navigator.mediaDevices.enumerateDevices();
    setInputs(devices.filter((device) => device.kind === "audioinput" && device.deviceId));
  }, []);

  const stop = useCallback(() => {
    const wasActive = session.current?.active;
    session.current?.stop();
    setStatus((old) => (old === "idle" ? old : "stopped"));
    if (wasActive) patch({ tracksStopped: true });
  }, [patch]);

  useEffect(() => {
    const audio = new AudioSession();
    session.current = audio;
    const capabilities = detectCapabilities(window);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- client-only detection, once, after hydration
    patch({ capabilities });
    const changed = () => {
      setData((old) => ({ ...old, deviceChanges: old.deviceChanges + 1 }));
      void listInputs();
    };
    const media = capabilities.userMedia ? navigator.mediaDevices : null;
    media?.addEventListener("devicechange", changed);
    const leave = () => {
      audio.stop();
      setStatus((old) => (old === "idle" ? old : "stopped"));
    };
    window.addEventListener("pagehide", leave);
    return () => {
      media?.removeEventListener("devicechange", changed);
      window.removeEventListener("pagehide", leave);
      audio.stop();
    };
  }, [listInputs, patch]);

  const missing = data.capabilities
    ? (Object.keys(REQUIREMENTS) as (keyof Capabilities)[]).filter((key) => !data.capabilities![key])
    : [];
  const ready = data.capabilities !== null && missing.length === 0;

  async function start() {
    setStatus("requesting");
    setMessage("");
    patch({ capture: null, level: null, maxPeak: 0, echo: null, tracksStopped: null });
    try {
      const capture = await session.current!.start(
        { sampleRate: rate ? Number(rate) : undefined, deviceId: deviceId || undefined },
        {
          onLevel: (level) => setData((old) => ({ ...old, level, maxPeak: Math.max(old.maxPeak, level.peak) })),
          onEnded: () => {
            setStatus("stopped");
            setMessage("The microphone disconnected. Choose an input and start again.");
            record("track-ended");
            patch({ tracksStopped: true });
          },
        },
      );
      if (!capture) return;
      patch({ capture });
      setStatus("capturing");
      await listInputs();
    } catch (error) {
      const name = error instanceof Error ? error.name : "UnknownError";
      setStatus("stopped");
      setMessage(MIC_HELP[name] ?? `The microphone test could not start (${name}).`);
      record(name);
    }
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    try {
      await action();
    } catch (error) {
      record(error instanceof Error ? error.name : "UnknownError");
      setMessage(error instanceof Error ? error.message : "The test failed.");
    } finally {
      setBusy(false);
    }
  }

  const capturing = status === "capturing";
  const findings = JSON.stringify(sanitizedFindings(data, navigatorAgent(), new Date()), null, 2);
  const meter = data.level && capturing ? Math.min(1, data.level.rms * 4) : 0;

  return (
    <main>
      <p><Link href="/">Back to start</Link></p>
      <h1>Audio diagnostic (local only)</h1>
      <p>Use fictional speech. Audio stays in this tab&apos;s memory: it is never uploaded or saved.</p>

      <h2>1. Browser support</h2>
      <ul>
        {(Object.keys(REQUIREMENTS) as (keyof Capabilities)[]).map((key) => (
          <li key={key}>
            {REQUIREMENTS[key]}: <strong>{data.capabilities ? (data.capabilities[key] ? "yes" : "missing") : "checking"}</strong>
          </li>
        ))}
      </ul>
      {missing.length > 0 && (
        <p role="alert">
          This browser or address cannot run a voice interview. Try a current Chrome or Edge over HTTPS or localhost,
          or ask the person who invited you for the alternative interview contact.
        </p>
      )}

      <h2>2. Synthetic conversion check</h2>
      <button
        disabled={!ready || busy}
        onClick={() => run(async () => patch({ selfTests: [await selfTest(44100), await selfTest(48000)] }))}
      >
        Run 44.1 and 48 kHz check
      </button>
      <ul>
        {data.selfTests.map((test) => (
          <li key={test.rate} data-testid={`selftest-${test.rate}`}>
            {test.passed ? "Pass" : "FAIL"} at {test.rate} Hz: {test.inputSamples} in, {test.outputSamples} out,{" "}
            {test.frames} frames, {test.pendingSamples} pending, amplitude {test.amplitude}
          </li>
        ))}
      </ul>

      <h2>3. Microphone</h2>
      <label>
        <input
          type="checkbox"
          checked={consent}
          onChange={(event) => {
            setConsent(event.target.checked);
            if (!event.target.checked) stop();
          }}
        />{" "}
        I consent to a local microphone and speaker test.
      </label>
      <p>
        <label>
          Context rate{" "}
          <select value={rate} disabled={capturing} onChange={(event) => setRate(event.target.value)}>
            <option value="">Device default</option>
            <option value="44100">44100 Hz</option>
            <option value="48000">48000 Hz</option>
          </select>
        </label>{" "}
        <label>
          Input{" "}
          <select value={deviceId} disabled={capturing} onChange={(event) => setDeviceId(event.target.value)}>
            <option value="">System default</option>
            {inputs.map((device, i) => (
              <option key={device.deviceId} value={device.deviceId}>{device.label || `Microphone ${i + 1}`}</option>
            ))}
          </select>
        </label>
      </p>
      <button disabled={!ready || !consent || status === "requesting" || capturing} onClick={start}>
        Start audio test
      </button>{" "}
      <button disabled={status !== "requesting" && !capturing} onClick={stop}>Stop and release microphone</button>
      <p role="status" data-testid="status">
        Microphone {status === "capturing" ? "on" : status === "requesting" ? "waiting for permission" : "off"}
      </p>
      {message && <p role="alert">{message}</p>}
      {data.capture && (
        <p data-testid="capture">
          Context {data.capture.contextRate} Hz, device {data.capture.trackRate ?? "unreported"} Hz, echo cancellation{" "}
          {String(data.capture.echoCancellation)}
        </p>
      )}
      <p>
        <label>
          Level <meter min={0} max={1} value={meter} />
        </label>{" "}
        <span data-testid="frames">{data.level?.frames ?? 0}</span> frames of 512 samples
      </p>

      <h2>4. Speaker, echo and device change</h2>
      <p>
        <label>
          Listening on{" "}
          <select value={data.output} onChange={(e) => patch({ output: e.target.value as Observations["output"] })}>
            <option value="unrecorded">Choose</option>
            <option value="speakers">Speakers</option>
            <option value="headphones">Headphones</option>
          </select>
        </label>
      </p>
      <button disabled={!capturing || busy} onClick={() => run(() => session.current!.playTone())}>Play test tone</button>{" "}
      <label>
        Did you hear it?{" "}
        <select value={data.toneHeard} onChange={(e) => patch({ toneHeard: e.target.value as Observations["toneHeard"] })}>
          <option value="unrecorded">Not answered</option>
          <option value="yes">Yes</option>
          <option value="no">No</option>
        </select>
      </label>
      <p>
        <button
          disabled={!capturing || busy}
          onClick={() => run(async () => patch({ echo: await session.current!.measureEcho() }))}
        >
          Measure echo (stay quiet for 3 seconds)
        </button>{" "}
        {data.echo && (
          <span data-testid="echo">
            Tone in microphone: {data.echo.quietDb} dB quiet, {data.echo.toneDb} dB during playback
          </span>
        )}
      </p>
      <p>
        Plug or unplug a headset to check device change. Changes seen: <span data-testid="changes">{data.deviceChanges}</span>
      </p>

      <h2>5. Sanitized findings</h2>
      <p>Copy this into docs/device-findings.md. It holds no audio, device names or device IDs.</p>
      <textarea readOnly rows={20} cols={80} value={data.capabilities ? findings : ""} aria-label="Sanitized findings" />
    </main>
  );
}

function navigatorAgent(): string {
  return typeof navigator === "undefined" ? "" : navigator.userAgent;
}
