export interface Capabilities {
  secureContext: boolean;
  audioContext: boolean;
  audioWorklet: boolean;
  userMedia: boolean;
  webSocket: boolean;
}

/** Feature detection only: never asks for a device or creates an audio context. */
export function detectCapabilities(scope: Window & typeof globalThis): Capabilities {
  return {
    secureContext: scope.isSecureContext === true,
    audioContext: typeof scope.AudioContext === "function",
    audioWorklet: typeof scope.AudioWorkletNode === "function",
    userMedia: typeof scope.navigator.mediaDevices?.getUserMedia === "function",
    webSocket: typeof scope.WebSocket === "function",
  };
}

export const REQUIREMENTS: Record<keyof Capabilities, string> = {
  secureContext: "Secure origin (HTTPS or localhost)",
  audioContext: "AudioContext",
  audioWorklet: "AudioWorklet",
  userMedia: "Microphone access (getUserMedia)",
  webSocket: "WebSocket",
};
