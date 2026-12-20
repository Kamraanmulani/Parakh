// Owns every device resource the diagnostic opens. Audio stays in memory and is
// discarded on stop(); nothing here sends or stores samples.
import type { CaptureMessage } from "../../../lib/voice/capture-messages";
import { decodeFrame, INPUT_RATE } from "../../../lib/voice/frames";

export const TONE_HZ = 1000;
const WORKLET_URL = "/worklets/capture.js";

export interface CaptureInfo {
  contextRate: number;
  trackRate: number | null;
  channelCount: number | null;
  echoCancellation: boolean | null;
  noiseSuppression: boolean | null;
  deviceId: string | null;
}

export interface Level {
  rms: number;
  peak: number;
  inputSamples: number;
  outputSamples: number;
  frames: number;
}

export interface Callbacks {
  onLevel(level: Level): void;
  onEnded(): void;
}

/** Amplitude of one frequency in a block of samples (Goertzel). */
export function toneAmplitude(samples: ArrayLike<number>, hz: number, rate: number): number {
  const coefficient = 2 * Math.cos((2 * Math.PI * hz) / rate);
  let a = 0;
  let b = 0;
  for (let i = 0; i < samples.length; i++) {
    const next = samples[i]! + coefficient * a - b;
    b = a;
    a = next;
  }
  return samples.length ? (2 * Math.sqrt(Math.max(0, a * a + b * b - coefficient * a * b))) / samples.length : 0;
}

export class AudioSession {
  private generation = 0;
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private collector: number[] | null = null;

  /**
   * Call from a click handler: the context is resumed before the first await.
   * Returns null if stop() ran while permission or the worklet was still pending.
   */
  async start(options: { sampleRate?: number; deviceId?: string }, callbacks: Callbacks): Promise<CaptureInfo | null> {
    this.stop();
    const generation = this.generation;
    const context = new AudioContext(options.sampleRate ? { sampleRate: options.sampleRate } : {});
    this.context = context;
    const unlocked = context.resume();
    unlocked.catch(() => {}); // awaited below; closing the context early must not leave it unhandled
    let stream: MediaStream | null = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          channelCount: 1,
          ...(options.deviceId ? { deviceId: { exact: options.deviceId } } : {}),
        },
      });
      if (generation !== this.generation) return this.discard(stream);
      this.stream = stream;
      await unlocked;
      await context.audioWorklet.addModule(WORKLET_URL);
      if (generation !== this.generation) return this.discard(stream);

      const node = new AudioWorkletNode(context, "capture", { numberOfOutputs: 0, processorOptions: { streamId: 1 } });
      node.port.onmessage = (event: MessageEvent<CaptureMessage>) => {
        if (generation !== this.generation) return;
        const message = event.data;
        if (message.type === "level") callbacks.onLevel(message);
        else if (message.type === "frame" && this.collector) {
          for (const sample of decodeFrame(message.buffer, "input").samples) this.collector.push(sample / 0x8000);
        }
      };
      context.createMediaStreamSource(stream).connect(node);

      const track = stream.getAudioTracks()[0]!;
      track.addEventListener("ended", () => {
        if (generation !== this.generation) return;
        this.stop();
        callbacks.onEnded();
      });
      const settings = track.getSettings();
      return {
        contextRate: context.sampleRate,
        trackRate: settings.sampleRate ?? null,
        channelCount: settings.channelCount ?? null,
        echoCancellation: typeof settings.echoCancellation === "boolean" ? settings.echoCancellation : null,
        noiseSuppression: settings.noiseSuppression ?? null,
        deviceId: settings.deviceId ?? null,
      };
    } catch (error) {
      if (generation !== this.generation) return stream ? this.discard(stream) : null;
      this.stop();
      throw error;
    }
  }

  private discard(stream: MediaStream): null {
    stream.getTracks().forEach((track) => track.stop());
    return null;
  }

  get active(): boolean {
    return this.stream !== null;
  }

  /** Play a short 1 kHz tone on the default output of the unlocked context. */
  async playTone(seconds = 1.5): Promise<void> {
    const context = this.context;
    if (!context) throw new Error("audio is not running");
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.frequency.value = TONE_HZ;
    gain.gain.setValueAtTime(0, context.currentTime);
    gain.gain.linearRampToValueAtTime(0.2, context.currentTime + 0.05);
    gain.gain.setValueAtTime(0.2, context.currentTime + seconds - 0.05);
    gain.gain.linearRampToValueAtTime(0, context.currentTime + seconds);
    oscillator.connect(gain).connect(context.destination);
    oscillator.start();
    oscillator.stop(context.currentTime + seconds);
    await new Promise((resolve) => setTimeout(resolve, seconds * 1000));
    oscillator.disconnect();
    gain.disconnect();
  }

  /** Compare the tone's level in the microphone before and during playback. */
  async measureEcho(): Promise<{ quietDb: number; toneDb: number } | null> {
    const generation = this.generation;
    const listen = async (during: Promise<void>) => {
      this.collector = [];
      await during;
      const heard = this.collector ?? [];
      this.collector = null;
      return Math.round(20 * Math.log10(toneAmplitude(heard, TONE_HZ, INPUT_RATE) + 1e-6));
    };
    const quietDb = await listen(new Promise((resolve) => setTimeout(resolve, 1000)));
    if (generation !== this.generation) return null;
    const toneDb = await listen(this.playTone());
    return generation === this.generation ? { quietDb, toneDb } : null;
  }

  stop(): void {
    this.generation++;
    this.collector = null;
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
    if (this.context && this.context.state !== "closed") void this.context.close();
    this.context = null;
  }
}
