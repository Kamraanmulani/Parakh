// The only thing the diagnostic lets you save. Built from an explicit allow-list:
// no audio, device labels, device IDs, or full user-agent string.
import type { CaptureInfo, Level } from "./audio-session";
import type { Capabilities } from "./capabilities";
import type { SelfTest } from "./self-test";

export interface Observations {
  capabilities: Capabilities | null;
  capture: CaptureInfo | null;
  level: Level | null;
  maxPeak: number;
  output: "unrecorded" | "speakers" | "headphones";
  toneHeard: "unrecorded" | "yes" | "no";
  echo: { quietDb: number; toneDb: number } | null;
  deviceChanges: number;
  errors: string[];
  selfTests: SelfTest[];
  tracksStopped: boolean | null;
}

export function browserSummary(userAgent: string): { browser: string; os: string } {
  const match =
    /(Edg)\/(\d+)/.exec(userAgent) ?? /(Firefox)\/(\d+)/.exec(userAgent) ??
    /(Chrome)\/(\d+)/.exec(userAgent) ?? /Version\/(\d+).*(Safari)/.exec(userAgent);
  const browser = !match ? "unknown" : match[2] === "Safari" ? `Safari ${match[1]}` : `${match[1]} ${match[2]}`;
  const os =
    /Android/.test(userAgent) ? "Android" : /iPhone|iPad/.test(userAgent) ? "iOS" :
    /Windows/.test(userAgent) ? "Windows" : /Mac OS X/.test(userAgent) ? "macOS" :
    /Linux/.test(userAgent) ? "Linux" : "unknown";
  return { browser, os };
}

export function sanitizedFindings(observations: Observations, userAgent: string, date: Date) {
  const { capture, level } = observations;
  return {
    date: date.toISOString().slice(0, 10),
    ...browserSummary(userAgent),
    capabilities: observations.capabilities,
    capture: capture && {
      contextRate: capture.contextRate,
      trackRate: capture.trackRate,
      channelCount: capture.channelCount,
      echoCancellation: capture.echoCancellation,
      noiseSuppression: capture.noiseSuppression,
    },
    inputSamples: level?.inputSamples ?? 0,
    outputSamples: level?.outputSamples ?? 0,
    frames: level?.frames ?? 0,
    maxPeak: Number(observations.maxPeak.toFixed(2)),
    output: observations.output,
    toneHeard: observations.toneHeard,
    echo: observations.echo,
    deviceChanges: observations.deviceChanges,
    errors: observations.errors,
    selfTests: observations.selfTests,
    tracksStopped: observations.tracksStopped,
  };
}
