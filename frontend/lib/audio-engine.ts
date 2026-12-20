// The room's browser audio: microphone -> capture worklet -> frames, and frames -> playback
// worklet -> speaker. The two graphs never connect, so the microphone is never played back.
import { chosenMic } from "@/lib/interview-services";
import type { CaptureMessage } from "@/lib/voice/capture-messages";
import { OUTPUT_RATE } from "@/lib/voice/frames";
import type { OpenMedia } from "@/lib/voice/media";
import type { PlayoutCommand, PlayoutReport } from "@/lib/voice/playout";
import { Resampler } from "@/lib/voice/resample";

export const openMedia: OpenMedia = async (handlers) => {
  // Created before any await, while the click that asked for it still allows sound.
  const context = new AudioContext();
  let stream = null as MediaStream | null; // assigned inside openMic
  try {
    void context.resume().catch(() => {});
    await Promise.all(["capture", "playback"].map((name) => context.audioWorklet.addModule(`/worklets/${name}.js`)));
    const capture = new AudioWorkletNode(context, "capture", { numberOfOutputs: 0 });
    const player = new AudioWorkletNode(context, "playback", { numberOfInputs: 0, outputChannelCount: [1] });
    player.connect(context.destination);

    let source: MediaStreamAudioSourceNode | null = null;
    async function openMic() {
      const next = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          ...(chosenMic.deviceId && { deviceId: chosenMic.deviceId }), // a preference, not "exact"
        },
      });
      stream?.getTracks().forEach((track) => track.stop());
      source?.disconnect();
      stream = next;
      next.getAudioTracks()[0]!.addEventListener("ended", handlers.onMicLost);
      source = context.createMediaStreamSource(next);
      source.connect(capture);
    }
    await openMic();

    let resampler = new Resampler(OUTPUT_RATE, context.sampleRate);
    let lastPlayed = 0;
    const flushing: ((played: number) => void)[] = [];
    const tell = (command: PlayoutCommand) =>
      player.port.postMessage(command, command.type === "audio" ? [command.samples.buffer] : []);

    capture.port.onmessage = ({ data }: MessageEvent<CaptureMessage>) => {
      if (data.type === "frame") handlers.onFrame(data.buffer);
    };
    player.port.onmessage = ({ data }: MessageEvent<PlayoutReport>) => {
      lastPlayed = data.played;
      if (data.type === "flushed") flushing.shift()?.(data.played);
      else handlers.onPlayback(data);
    };
    context.onstatechange = () => handlers.onSound(context.state !== "running" && context.state !== "closed");

    return {
      begin(generation) {
        resampler = new Resampler(OUTPUT_RATE, context.sampleRate);
        lastPlayed = 0;
        tell({ type: "begin", generation });
      },
      push(samples) {
        const floats = Float32Array.from(samples, (s) => s / 0x8000);
        tell({ type: "audio", samples: resampler.push(floats) });
      },
      end() {
        tell({ type: "audio", samples: resampler.flush() });
        tell({ type: "end" });
      },
      flush() {
        tell({ type: "flush" });
        return new Promise<number>((resolve) => {
          flushing.push(resolve);
          // A suspended context may never answer: fall back to the last reported position.
          setTimeout(() => {
            const at = flushing.indexOf(resolve);
            if (at >= 0) flushing.splice(at, 1);
            resolve(lastPlayed);
          }, 200);
        });
      },
      duck: (on) => tell({ type: "duck", on }),
      clearInput: () => capture.port.postMessage("reset"),
      setMuted(muted) {
        stream?.getAudioTracks().forEach((track) => (track.enabled = !muted));
      },
      resume: () => context.resume(),
      replaceMic: openMic,
      close() {
        context.onstatechange = null;
        capture.port.onmessage = player.port.onmessage = null;
        stream?.getTracks().forEach((track) => track.stop());
        void context.close().catch(() => {});
      },
    };
  } catch (error) {
    stream?.getTracks().forEach((track) => track.stop());
    void context.close().catch(() => {});
    throw error;
  }
};
