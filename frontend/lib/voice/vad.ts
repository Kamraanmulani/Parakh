// Local speech onset and offset from the level of 32 ms input frames. These are hints for the
// server and for interrupting playback; they never decide what was said.

export type SpeechSignal = "onset" | "sustained" | "offset" | null;

const ONSET = 2; // 64 ms: duck
const SUSTAINED = 4; // 128 ms: interrupt
const OFFSET = 10; // 320 ms of quiet
const MIN_LEVEL = 0.015;

export class SpeechDetector {
  private floor = 0.003;
  private voiced = 0;
  private quiet = 0;
  private speaking = false;

  /** Frames in a row above the threshold, ending with the last one pushed. */
  get voicedRun(): number {
    return this.voiced;
  }

  /** The last frame pushed was voiced and belongs to speech, not a single click. */
  get hearingSpeech(): boolean {
    return this.speaking && this.voiced > 0;
  }

  /** `playing` raises the bar, so what is left of the AI's voice after echo cancellation is ignored. */
  push(rms: number, playing: boolean): SpeechSignal {
    const threshold = Math.max(MIN_LEVEL, this.floor * 3) * (playing ? 2 : 1);
    if (rms < threshold) {
      this.floor += (Math.min(rms, 0.02) - this.floor) * 0.05;
      this.voiced = 0;
      if (this.speaking && ++this.quiet >= OFFSET) {
        this.speaking = false;
        return "offset";
      }
      return null;
    }
    this.quiet = 0;
    this.voiced++;
    if (this.voiced === ONSET && !this.speaking) {
      this.speaking = true;
      return "onset";
    }
    return this.voiced === SUSTAINED ? "sustained" : null;
  }

  reset(): void {
    this.voiced = this.quiet = 0;
    this.speaking = false;
  }
}

export function level(samples: Int16Array): number {
  let sum = 0;
  for (const s of samples) sum += s * s;
  return Math.sqrt(sum / samples.length) / 0x8000;
}
