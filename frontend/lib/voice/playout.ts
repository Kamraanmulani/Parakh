// The playback queue, at the output device's rate. It runs inside the playback worklet, so it
// must not touch DOM or Node APIs. Only samples written to the output count as heard.
import { OUTPUT_RATE } from "./frames";
import type { PlaybackEvent } from "./media";

const START_S = 0.08; // wait for this much before the first sample, unless the utterance is shorter
const CAP_S = 0.32; // most that may be outstanding
const PROGRESS_S = 0.5;
const DUCKED = 0.2;

export type PlayoutCommand =
  | { type: "begin"; generation: number }
  | { type: "audio"; samples: Float32Array }
  | { type: "end" }
  | { type: "flush" }
  | { type: "duck"; on: boolean };

export type PlayoutReport = PlaybackEvent | { type: "flushed"; generation: number; played: number };

export class Playout {
  private chunks: Float32Array[] = [];
  private offset = 0; // into chunks[0]
  private queued = 0;
  private rendered = 0;
  private reported = 0;
  private generation = 0;
  private open = false; // accepting and playing the current generation
  private started = false;
  private complete = false;
  private gain = 1;
  private target = 1;

  constructor(
    private readonly rate: number,
    private readonly post: (report: PlayoutReport) => void,
  ) {}

  command(command: PlayoutCommand): void {
    if (command.type === "begin") {
      this.clear();
      this.generation = command.generation;
      this.rendered = this.reported = 0;
      this.open = true;
      this.started = this.complete = false;
      this.target = this.gain = 1;
    } else if (command.type === "audio") {
      if (!this.open || command.samples.length === 0) return;
      if (this.queued + command.samples.length > CAP_S * this.rate) {
        this.report("overflow");
        this.open = false;
        this.clear();
        return;
      }
      this.chunks.push(command.samples);
      this.queued += command.samples.length;
    } else if (command.type === "end") {
      this.complete = true;
    } else if (command.type === "flush") {
      this.post({ type: "flushed", generation: this.generation, played: this.played() });
      this.open = false;
      this.clear();
    } else {
      this.target = command.on ? DUCKED : 1;
    }
  }

  /** Fill one output block; unfilled samples stay silent. */
  render(out: Float32Array): void {
    if (!this.open) return;
    if (!this.started) {
      if (this.queued < START_S * this.rate && !(this.complete && this.queued > 0)) {
        if (this.complete) this.finish();
        return;
      }
      this.started = true;
    }
    let at = 0;
    while (at < out.length && this.chunks.length) {
      const chunk = this.chunks[0]!;
      const take = Math.min(out.length - at, chunk.length - this.offset);
      for (let i = 0; i < take; i++) {
        this.gain += (this.target - this.gain) * 0.01;
        out[at + i] = chunk[this.offset + i]! * this.gain;
      }
      at += take;
      this.offset += take;
      if (this.offset === chunk.length) {
        this.chunks.shift();
        this.offset = 0;
      }
    }
    this.queued -= at;
    if (at > 0 && this.rendered === 0) {
      this.rendered = at;
      this.reported = at;
      this.report("started");
    } else {
      this.rendered += at;
      if (this.rendered - this.reported >= PROGRESS_S * this.rate) {
        this.reported = this.rendered;
        this.report("progress");
      }
    }
    if (this.complete && this.queued === 0) this.finish();
  }

  private finish(): void {
    this.open = false;
    this.report("ended");
  }

  private played(): number {
    return Math.round((this.rendered * OUTPUT_RATE) / this.rate);
  }

  private report(type: PlaybackEvent["type"]): void {
    this.post({ type, generation: this.generation, played: this.played() });
  }

  private clear(): void {
    this.chunks = [];
    this.offset = this.queued = 0;
  }
}
