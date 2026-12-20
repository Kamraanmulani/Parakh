// Runs the built capture worklet on a synthetic tone. No microphone or speaker involved.
import type { CaptureMessage } from "../../../lib/voice/capture-messages";
import { decodeFrame, INPUT_RATE } from "../../../lib/voice/frames";
import { toneAmplitude, TONE_HZ } from "./audio-session";

export interface SelfTest {
  rate: number;
  inputSamples: number;
  outputSamples: number;
  frames: number;
  pendingSamples: number;
  amplitude: number;
  passed: boolean;
}

const SECONDS = 1.28; // a whole number of 128-sample render quanta at 44.1 and 48 kHz

export async function selfTest(rate: 44100 | 48000): Promise<SelfTest> {
  const length = Math.round(rate * SECONDS);
  const context = new OfflineAudioContext(2, length, rate);
  await context.audioWorklet.addModule("/worklets/capture.js");
  const buffer = context.createBuffer(2, length, rate);
  for (let channel = 0; channel < 2; channel++) {
    buffer.getChannelData(channel).set(
      Float32Array.from({ length }, (_, i) => 0.5 * Math.sin((2 * Math.PI * TONE_HZ * i) / rate)),
    );
  }
  const source = context.createBufferSource();
  source.buffer = buffer;
  const node = new AudioWorkletNode(context, "capture", { numberOfOutputs: 0, channelCount: 2 });
  const heard: number[] = [];
  const flushed = new Promise<Extract<CaptureMessage, { type: "flushed" }>>((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error("capture worklet did not answer")), 5000);
    node.port.onmessage = (event: MessageEvent<CaptureMessage>) => {
      const message = event.data;
      if (message.type === "frame") {
        for (const sample of decodeFrame(message.buffer, "input").samples) heard.push(sample / 0x8000);
      } else if (message.type === "flushed") {
        clearTimeout(timeout);
        resolve(message);
      }
    };
  });
  source.connect(node);
  source.start();
  await context.startRendering();
  node.port.postMessage("flush");
  const { inputSamples, outputSamples, frames, pendingSamples } = await flushed;
  const amplitude = Number(toneAmplitude(heard.slice(1600, 17600), TONE_HZ, INPUT_RATE).toFixed(3));
  const expected = Math.round(INPUT_RATE * SECONDS);
  const passed =
    inputSamples === length && outputSamples === expected && frames * 512 + pendingSamples === expected &&
    Math.abs(amplitude - 0.5) < 0.01;
  return { rate, inputSamples, outputSamples, frames, pendingSamples, amplitude, passed };
}
