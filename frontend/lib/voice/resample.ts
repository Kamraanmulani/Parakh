// Streaming mono resampler: windowed-sinc low-pass evaluated at exact rational positions.
// Runs in both the page and AudioWorklet scopes, so it must not touch DOM or Node APIs.

function gcd(a: number, b: number): number {
  return b === 0 ? a : gcd(b, a % b);
}

export class Resampler {
  private readonly up: number;
  private readonly down: number;
  private readonly half: number;
  private readonly table: Float32Array[];
  private buffer = new Float32Array(4096);
  private length = 0;
  private start = 0; // absolute input index held at buffer[0]
  private total = 0; // input samples received
  private produced = 0; // output samples emitted

  constructor(readonly inputRate: number, readonly outputRate: number) {
    if (!Number.isInteger(inputRate) || !Number.isInteger(outputRate) || inputRate <= 0 || outputRate <= 0) {
      throw new RangeError("sample rates must be positive integers");
    }
    const divisor = gcd(inputRate, outputRate);
    this.up = outputRate / divisor;
    this.down = inputRate / divisor;
    this.half = Math.ceil(32 * Math.max(1, inputRate / outputRate));
    const cutoff = (0.45 * Math.min(inputRate, outputRate)) / inputRate; // cycles per input sample
    this.table = Array.from({ length: this.up }, (_, phase) => this.taps(phase / this.up, cutoff));
  }

  private taps(fraction: number, cutoff: number): Float32Array {
    const row = new Float32Array(2 * this.half);
    let sum = 0;
    for (let k = 0; k < row.length; k++) {
      const d = fraction + this.half - 1 - k; // distance from the output instant to input sample k
      const x = 2 * Math.PI * cutoff * d;
      const sinc = x === 0 ? 1 : Math.sin(x) / x;
      const w = d / this.half;
      const blackman = Math.abs(w) >= 1 ? 0 : 0.42 + 0.5 * Math.cos(Math.PI * w) + 0.08 * Math.cos(2 * Math.PI * w);
      row[k] = sinc * blackman;
      sum += row[k]!;
    }
    for (let k = 0; k < row.length; k++) row[k]! /= sum; // unity gain at DC
    return row;
  }

  push(input: Float32Array): Float32Array {
    this.append(input);
    this.total += input.length;
    return this.drain(Infinity, this.total);
  }

  /** Emit the filter tail. Total output is then exactly ceil(input * outputRate / inputRate). */
  flush(): Float32Array {
    this.append(new Float32Array(this.half));
    return this.drain(Math.ceil((this.total * this.up) / this.down), this.total + this.half);
  }

  private append(input: Float32Array): void {
    if (this.length + input.length > this.buffer.length) {
      const grown = new Float32Array(Math.max(this.buffer.length * 2, this.length + input.length));
      grown.set(this.buffer.subarray(0, this.length));
      this.buffer = grown;
    }
    this.buffer.set(input, this.length);
    this.length += input.length;
  }

  private drain(limit: number, available: number): Float32Array {
    const out: number[] = [];
    while (this.produced < limit) {
      const position = this.produced * this.down;
      const base = Math.floor(position / this.up);
      if (base + this.half >= available) break;
      const row = this.table[position % this.up]!;
      const first = base - this.half + 1;
      let value = 0;
      for (let k = 0; k < row.length; k++) {
        const index = first + k - this.start;
        if (index >= 0) value += this.buffer[index]! * row[k]!; // before the stream is silence
      }
      out.push(value);
      this.produced++;
    }
    const keepFrom = Math.floor((this.produced * this.down) / this.up) - this.half + 1;
    const drop = Math.min(this.length, Math.max(0, keepFrom - this.start));
    if (drop > 0) {
      this.buffer.copyWithin(0, drop, this.length);
      this.length -= drop;
      this.start += drop;
    }
    return Float32Array.from(out);
  }
}

/** Average all channels of one render quantum into mono. */
export function downmix(channels: readonly Float32Array[]): Float32Array {
  const mono = new Float32Array(channels[0]?.length ?? 0);
  for (const channel of channels) {
    for (let i = 0; i < mono.length; i++) mono[i]! += channel[i]! / channels.length;
  }
  return mono;
}
