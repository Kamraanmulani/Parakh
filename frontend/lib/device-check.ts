// Local microphone and speaker check after consent. Nothing is recorded or sent: audio only
// feeds a level meter. Every start cancels the one before, so only one capture is ever open.
export type MicStatus = "off" | "asking" | "working" | "blocked" | "missing" | "busy" | "lost" | "unsupported";

export interface DeviceState {
  status: MicStatus;
  level: number; // 0..1
  heard: boolean; // sound has reached the meter from this device
  devices: { deviceId: string; label: string }[];
  deviceId: string;
}

export const initialDeviceState: DeviceState = { status: "off", level: 0, heard: false, devices: [], deviceId: "" };

export function micProblem(error: unknown): MicStatus {
  const name = error instanceof Error ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") return "blocked";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "missing";
  if (name === "NotReadableError" || name === "AbortError") return "busy";
  return "unsupported";
}

export function createDeviceCheck(update: (change: Partial<DeviceState>) => void) {
  let generation = 0;
  let stream: MediaStream | null = null;
  let context: AudioContext | null = null;
  let timer: ReturnType<typeof setInterval> | undefined;

  function release() {
    clearInterval(timer);
    stream?.getTracks().forEach((track) => track.stop());
    stream = null;
    void context?.close().catch(() => {});
    context = null;
  }

  function stop() {
    generation++;
    release();
  }

  async function listDevices() {
    const all = await navigator.mediaDevices.enumerateDevices();
    return all
      .filter((d) => d.kind === "audioinput" && d.deviceId)
      .map((d, i) => ({ deviceId: d.deviceId, label: d.label || `Microphone ${i + 1}` }));
  }

  /** Call from a user gesture, so playback is allowed to start. */
  async function start(deviceId = "") {
    stop();
    const mine = generation;
    if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined") {
      return update({ status: "unsupported" });
    }
    update({ status: "asking", level: 0, heard: false });
    const audio = new AudioContext();
    context = audio;
    void audio.resume().catch(() => {});
    try {
      const granted = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          ...(deviceId && { deviceId: { exact: deviceId } }),
        },
      });
      // Permission answered after the page moved on: stop what just arrived.
      if (mine !== generation) return granted.getTracks().forEach((track) => track.stop());
      stream = granted;
      const track = granted.getAudioTracks()[0]!;
      track.addEventListener("ended", () => {
        if (mine !== generation) return;
        release();
        update({ status: "lost", level: 0, heard: false });
      });
      const analyser = audio.createAnalyser();
      analyser.fftSize = 1024;
      audio.createMediaStreamSource(granted).connect(analyser);
      const samples = new Float32Array(analyser.fftSize);
      let heard = false;
      timer = setInterval(() => {
        analyser.getFloatTimeDomainData(samples);
        const rms = Math.sqrt(samples.reduce((sum, s) => sum + s * s, 0) / samples.length);
        heard ||= rms > 0.01;
        update({ level: Math.min(1, rms * 5), heard });
      }, 100);
      const devices = await listDevices();
      if (mine !== generation) return;
      update({ status: "working", devices, deviceId: track.getSettings().deviceId ?? deviceId });
    } catch (error) {
      if (mine !== generation) return;
      release();
      update({ status: micProblem(error), level: 0 });
    }
  }

  /** A short tone, so the candidate can confirm the speaker. */
  function tone() {
    const audio = context;
    if (!audio) return false;
    const oscillator = audio.createOscillator();
    const gain = audio.createGain();
    gain.gain.value = 0.15;
    oscillator.frequency.value = 440;
    oscillator.connect(gain).connect(audio.destination);
    oscillator.start();
    oscillator.stop(audio.currentTime + 0.8);
    return true;
  }

  async function refresh() {
    if (stream) update({ devices: await listDevices() });
  }

  return { start, stop, tone, refresh };
}
