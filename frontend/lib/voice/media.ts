// What the room needs from the browser's audio. `lib/audio-engine.ts` is the real one.

export interface PlaybackEvent {
  type: "started" | "progress" | "ended" | "overflow";
  generation: number;
  /** 24 kHz source samples actually rendered, never merely queued. */
  played: number;
}

export interface MediaHandlers {
  /** One complete 16 kHz input frame, 8-byte prefix not yet stamped. */
  onFrame: (frame: ArrayBuffer) => void;
  onPlayback: (event: PlaybackEvent) => void;
  onMicLost: () => void;
  /** The browser suspended sound and needs a gesture to resume. */
  onSound: (blocked: boolean) => void;
}

export interface Media {
  begin(generation: number): void;
  push(samples: Int16Array): void;
  /** The current generation has been fully received. */
  end(): void;
  /** Drop everything queued. Resolves with the samples of the dropped generation already heard. */
  flush(): Promise<number>;
  duck(on: boolean): void;
  /** Discards buffered microphone input, so nothing said while muted is sent later. */
  clearInput(): void;
  setMuted(muted: boolean): void;
  resume(): Promise<void>;
  replaceMic(): Promise<void>;
  close(): void;
}

export type OpenMedia = (handlers: MediaHandlers) => Promise<Media>;
