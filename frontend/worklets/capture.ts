// Capture processor: downmix, anti-aliased resample to 16 kHz, emit contract input frames.
// It has no outputs, so microphone audio never reaches the playout path.
import { InputFramer, INPUT_RATE } from "../lib/voice/frames";
import { downmix, Resampler } from "../lib/voice/resample";

const LEVEL_EVERY = 16; // render quanta, about 43 ms at 48 kHz

class CaptureProcessor extends AudioWorkletProcessor {
  private resampler = new Resampler(sampleRate, INPUT_RATE);
  private readonly framer: InputFramer;
  private inputSamples = 0;
  private outputSamples = 0;
  private quanta = 0;
  private squares = 0;
  private measured = 0;
  private peak = 0;
  private stopped = false;

  constructor(options?: { processorOptions?: { streamId?: number } }) {
    super();
    this.framer = new InputFramer(options?.processorOptions?.streamId ?? 1);
    this.port.onmessage = (event) => {
      // Audio from before an unmute or a new connection is discarded, never sent late.
      if (event.data === "reset") {
        this.resampler = new Resampler(sampleRate, INPUT_RATE);
        return this.framer.reset();
      }
      if (event.data !== "flush") return;
      this.emit(this.resampler.flush());
      this.stopped = true;
      this.port.postMessage({ type: "flushed", ...this.counts(), pendingSamples: this.framer.pendingSamples });
    };
  }

  process(inputs: Float32Array[][]): boolean {
    if (this.stopped) return false;
    const channels = inputs[0];
    if (!channels?.length) return true;
    const mono = downmix(channels);
    this.inputSamples += mono.length;
    for (const value of mono) {
      this.squares += value * value;
      this.peak = Math.max(this.peak, Math.abs(value));
    }
    this.measured += mono.length;
    this.emit(this.resampler.push(mono));
    if (++this.quanta % LEVEL_EVERY === 0) {
      this.port.postMessage({
        type: "level",
        rms: Math.sqrt(this.squares / this.measured),
        peak: this.peak,
        ...this.counts(),
      });
      this.squares = this.measured = this.peak = 0;
    }
    return true;
  }

  private emit(audio: Float32Array): void {
    this.outputSamples += audio.length;
    for (const buffer of this.framer.push(audio)) this.port.postMessage({ type: "frame", buffer }, [buffer]);
  }

  private counts() {
    return { inputSamples: this.inputSamples, outputSamples: this.outputSamples, frames: this.framer.frames };
  }
}

registerProcessor("capture", CaptureProcessor);
