// Playback processor: a thin wrapper so the queue itself can be tested without a browser.
import { Playout, type PlayoutCommand } from "../lib/voice/playout";

class PlaybackProcessor extends AudioWorkletProcessor {
  private readonly playout = new Playout(sampleRate, (report) => this.port.postMessage(report));

  constructor() {
    super();
    this.port.onmessage = (event) => this.playout.command(event.data as PlayoutCommand);
  }

  process(_inputs: Float32Array[][], outputs: Float32Array[][]): boolean {
    const out = outputs[0]?.[0];
    if (out) this.playout.render(out);
    return true;
  }
}

registerProcessor("playback", PlaybackProcessor);
