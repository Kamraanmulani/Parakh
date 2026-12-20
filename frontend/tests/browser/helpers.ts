import { expect, type Page } from "@playwright/test";

export type Probe = { __requests: number; __tracks: MediaStreamTrack[]; __contexts: AudioContext[]; __delayMs: number };

// Records every getUserMedia call, track and context so cleanup can be asserted.
export async function instrument(page: Page) {
  await page.addInitScript(() => {
    const probe = window as unknown as Probe;
    Object.assign(probe, { __requests: 0, __tracks: [], __contexts: [], __delayMs: 0 });
    const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      probe.__requests++;
      await new Promise((resolve) => setTimeout(resolve, probe.__delayMs));
      const stream = await original(constraints);
      probe.__tracks.push(...stream.getTracks());
      return stream;
    };
    window.AudioContext = class extends AudioContext {
      constructor(options?: AudioContextOptions) {
        super(options);
        probe.__contexts.push(this);
      }
    };
  });
  await page.goto("/diagnostics/audio");
  await expect(page.getByRole("button", { name: "Run 44.1 and 48 kHz check" })).toBeEnabled();
}

export const read = (page: Page) =>
  page.evaluate(() => {
    const probe = window as unknown as Probe;
    return {
      requests: probe.__requests,
      tracks: probe.__tracks.map((t) => t.readyState),
      contexts: probe.__contexts.map((c) => c.state),
    };
  });

export const consent = (page: Page) => page.getByRole("checkbox").check();
export const start = (page: Page) => page.getByRole("button", { name: "Start audio test" }).click();
export const frames = async (page: Page) => Number(await page.getByTestId("frames").textContent());
