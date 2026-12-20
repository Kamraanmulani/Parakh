import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { toneAmplitude } from "../app/diagnostics/audio/audio-session";
import { detectCapabilities } from "../app/diagnostics/audio/capabilities";
import { sanitizedFindings } from "../app/diagnostics/audio/findings";
import { decodeFrame, encodeFrame, InputFramer, outputFrames, toPcm16 } from "../lib/voice/frames";
import { downmix, Resampler } from "../lib/voice/resample";

const fixture = (name: string): ArrayBuffer =>
  new Uint8Array(readFileSync(new URL(`../../contracts/fixtures/binary/${name}.pcm`, import.meta.url))).buffer;

const tone = (length: number, rate: number, hz = 1000, amplitude = 0.5) =>
  Float32Array.from({ length }, (_, i) => amplitude * Math.sin((2 * Math.PI * hz * i) / rate));

function resample(input: Float32Array, from: number, to: number, chunk: number) {
  const resampler = new Resampler(from, to);
  const parts: number[] = [];
  for (let at = 0; at < input.length; at += chunk) parts.push(...resampler.push(input.subarray(at, at + chunk)));
  const streamed = parts.length;
  parts.push(...resampler.flush());
  return { audio: Float32Array.from(parts), streamed };
}

describe("frames against the shared binary fixtures", () => {
  it.each([
    ["input", "input", false, 512],
    ["output", "output", false, 480],
    ["output-final", "output", true, 120],
  ] as const)("%s decodes and re-encodes byte for byte", (name, direction, final, samples) => {
    const bytes = fixture(name);
    const frame = decodeFrame(bytes, direction, final);
    expect([frame.id, frame.number, frame.samples.length]).toEqual([1, 0, samples]);
    expect(new Uint8Array(encodeFrame(frame.id, frame.number, frame.samples))).toEqual(new Uint8Array(bytes));
  });

  it("rejects malformed, short and unexpected-short payloads", () => {
    expect(() => decodeFrame(fixture("malformed"), "output", true)).toThrow();
    expect(() => decodeFrame(fixture("short-input"), "input")).toThrow();
    expect(() => decodeFrame(fixture("output-final"), "output")).toThrow();
    expect(decodeFrame(fixture("stale-generation"), "output").id).toBe(0); // caller drops it by generation
  });

  it("writes a big-endian prefix and little-endian signed samples", () => {
    const bytes = new Uint8Array(encodeFrame(0x01020304, 0x0a0b0c0d, Int16Array.of(1, -2)));
    expect([...bytes]).toEqual([1, 2, 3, 4, 10, 11, 12, 13, 1, 0, 0xfe, 0xff]);
  });

  it("clamps clipping and keeps silence silent", () => {
    expect([2, 1, 0, -1, -2, NaN].map(toPcm16)).toEqual([32767, 32767, 0, -32768, -32768, 0]);
    const [frame] = new InputFramer(7).push(new Float32Array(512));
    expect(frame!.byteLength).toBe(1032);
    expect(decodeFrame(frame!, "input").samples.every((s) => s === 0)).toBe(true);
  });

  it("holds partial input and numbers frames without gaps", () => {
    const framer = new InputFramer(1);
    expect(framer.push(new Float32Array(511))).toHaveLength(0);
    const frames = framer.push(new Float32Array(514));
    expect(frames.map((f) => decodeFrame(f, "input").number)).toEqual([0, 1]);
    expect(framer.pendingSamples).toBe(1);
  });

  it("splits output into 480-sample frames with a partial final packet", () => {
    expect(outputFrames(new Float32Array(24000), 3).map((f) => f.byteLength)).toEqual(Array(50).fill(968));
    const frames = outputFrames(new Float32Array(24100), 3);
    expect(frames).toHaveLength(51);
    expect(decodeFrame(frames[50]!, "output", true)).toMatchObject({ id: 3, number: 50 });
    expect(frames[50]!.byteLength).toBe(208);
  });
});

describe("resampler", () => {
  it.each([
    [44100, 16000, 44100, 16000],
    [48000, 16000, 48000, 16000],
    [44100, 16000, 1000, 363], // ceil(1000 * 160 / 441)
    [48000, 16000, 1000, 334],
    [24000, 48000, 24000, 48000],
    [24000, 44100, 24000, 44100],
  ])("%i to %i Hz turns %i samples into %i", (from, to, length, expected) => {
    expect(resample(tone(length, from), from, to, 128).audio).toHaveLength(expected);
  });

  it.each([44100, 48000])("is identical for any chunking at %i Hz", (rate) => {
    const input = tone(rate, rate);
    const whole = resample(input, rate, 16000, input.length);
    for (const chunk of [128, 1, 997]) {
      const parts = resample(input, rate, 16000, chunk);
      expect(parts.streamed).toBe(whole.streamed);
      expect(parts.audio).toEqual(whole.audio);
    }
  });

  it.each([44100, 48000])("keeps speech frequencies and rejects aliases from %i Hz", (rate) => {
    const level = (hz: number, at = hz) =>
      toneAmplitude(resample(tone(rate, rate, hz), rate, 16000, 128).audio.subarray(1000, 15000), at, 16000);
    for (const hz of [200, 1000, 4000, 6000]) expect(level(hz)).toBeCloseTo(0.5, 2);
    for (const hz of [9000, 12000, 15000]) expect(level(hz, 16000 - hz)).toBeLessThan(0.001);
  });

  it("downmixes channels by averaging", () => {
    expect([...downmix([Float32Array.of(1, -1), Float32Array.of(0, -1)])]).toEqual([0.5, -1]);
  });
});

describe("diagnostic helpers", () => {
  it("reports missing capabilities without touching a device", () => {
    const scope = { isSecureContext: false, navigator: {}, WebSocket: class {} };
    expect(detectCapabilities(scope as unknown as Window & typeof globalThis)).toEqual({
      secureContext: false, audioContext: false, audioWorklet: false, userMedia: false, webSocket: true,
    });
  });

  it("exports no device ID or full user agent", () => {
    const agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/150.0.1.2 Safari/537.36";
    const findings = sanitizedFindings(
      {
        capabilities: null, level: null, maxPeak: 0.123456, output: "headphones", toneHeard: "yes", echo: null,
        deviceChanges: 1, errors: [], selfTests: [], tracksStopped: true,
        capture: {
          contextRate: 48000, trackRate: 48000, channelCount: 1, echoCancellation: true,
          noiseSuppression: true, deviceId: "secret-device-id",
        },
      },
      agent,
      new Date("2026-12-20T01:02:03Z"),
    );
    expect(findings).toMatchObject({ date: "2026-12-20", browser: "Chrome 150", os: "Windows", maxPeak: 0.12 });
    expect(JSON.stringify(findings)).not.toMatch(/secret-device-id|Mozilla|150\.0/);
  });
});
