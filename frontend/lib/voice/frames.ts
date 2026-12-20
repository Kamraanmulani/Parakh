// Binary audio framing from backend.md "Voice contract": two big-endian uint32s
// (stream or generation ID, zero-based frame number), then mono PCM16 little-endian.

export const PREFIX_BYTES = 8;
export const INPUT_RATE = 16_000;
export const INPUT_SAMPLES = 512;
export const OUTPUT_RATE = 24_000;
export const OUTPUT_SAMPLES = 480;

export type Direction = "input" | "output";

export interface Frame {
  id: number;
  number: number;
  samples: Int16Array;
}

export function toPcm16(value: number): number {
  if (Number.isNaN(value)) return 0;
  const clamped = Math.max(-1, Math.min(1, value));
  return Math.round(clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff);
}

export function encodeFrame(id: number, number: number, samples: Int16Array): ArrayBuffer {
  for (const value of [id, number]) {
    if (!Number.isInteger(value) || value < 0 || value > 0xffffffff) throw new RangeError("not a uint32");
  }
  const buffer = new ArrayBuffer(PREFIX_BYTES + samples.length * 2);
  const view = new DataView(buffer);
  view.setUint32(0, id, false);
  view.setUint32(4, number, false);
  samples.forEach((sample, i) => view.setInt16(PREFIX_BYTES + i * 2, sample, true));
  return buffer;
}

/** `final` allows the shorter, even-length last payload of an output generation. */
export function decodeFrame(buffer: ArrayBuffer, direction: Direction, final = false): Frame {
  const payload = buffer.byteLength - PREFIX_BYTES;
  const full = (direction === "input" ? INPUT_SAMPLES : OUTPUT_SAMPLES) * 2;
  const short = direction === "output" && final && payload > 0 && payload < full && payload % 2 === 0;
  if (payload !== full && !short) throw new RangeError(`invalid ${direction} payload of ${payload} bytes`);
  const view = new DataView(buffer);
  const samples = new Int16Array(payload / 2);
  for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(PREFIX_BYTES + i * 2, true);
  return { id: view.getUint32(0, false), number: view.getUint32(4, false), samples };
}

/** Collects 16 kHz mono floats into complete input frames; a partial frame waits for more audio. */
export class InputFramer {
  private readonly pending = new Int16Array(INPUT_SAMPLES);
  private filled = 0;
  private count = 0;

  constructor(readonly streamId: number) {}

  get frames(): number {
    return this.count;
  }

  get pendingSamples(): number {
    return this.filled;
  }

  /** Drops a partly filled frame. */
  reset(): void {
    this.filled = 0;
  }

  push(audio: Float32Array): ArrayBuffer[] {
    const out: ArrayBuffer[] = [];
    for (const value of audio) {
      this.pending[this.filled++] = toPcm16(value);
      if (this.filled === INPUT_SAMPLES) {
        out.push(encodeFrame(this.streamId, this.count++, this.pending));
        this.filled = 0;
      }
    }
    return out;
  }
}

/** Split one complete 24 kHz generation into output frames. Used for synthetic fixtures. */
export function outputFrames(audio: Float32Array, generation: number): ArrayBuffer[] {
  const pcm = Int16Array.from(audio, toPcm16);
  const out: ArrayBuffer[] = [];
  for (let at = 0; at < pcm.length; at += OUTPUT_SAMPLES) {
    out.push(encodeFrame(generation, out.length, pcm.subarray(at, at + OUTPUT_SAMPLES)));
  }
  return out;
}
