export type CaptureMessage =
  | { type: "frame"; buffer: ArrayBuffer }
  | { type: "level"; rms: number; peak: number; inputSamples: number; outputSamples: number; frames: number }
  | { type: "flushed"; inputSamples: number; outputSamples: number; frames: number; pendingSamples: number };
