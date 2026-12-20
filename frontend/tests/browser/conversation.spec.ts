// F08 behaviour with a scripted interviewer. Ticketing and everything over HTTP is real; only
// the voice socket is played by this file, so captions and saved answers can be exercised
// without any speech service.
import { randomUUID } from "node:crypto";
import { expect, test, type Browser, type Page, type WebSocketRoute } from "@playwright/test";
import { accept, button, invite, join } from "./candidate-helpers";

test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

type Message = { type: string; attempt: string; body: Record<string, unknown> };

const QUESTION = "A cache entry has a five-minute TTL. What can a reader see that is wrong?";
const PROBE = "What happens if the price changes one minute after the cache refresh?";
const ANSWER = "The price cache expires every five minutes.";

async function interviewer(page: Page) {
  const sent: Message[] = [];
  let socket: WebSocketRoute;
  let attempt = "";
  let seq = 0;
  let timer: ReturnType<typeof setInterval> | undefined;

  const say = (type: string, body: object, eventSeq?: number) =>
    socket.send(
      JSON.stringify({
        v: 1, type, id: randomUUID(), attempt, epoch: 1, seq: ++seq, ack: 0, body,
        ...(eventSeq && { eventSeq }),
      }),
    );

  await page.routeWebSocket(/\/api\/v1\/voice$/, (ws) => {
    socket = ws;
    seq = 0;
    ws.onMessage((raw) => {
      if (typeof raw !== "string") return;
      const message = JSON.parse(raw) as Message;
      sent.push(message);
      if (message.type !== "hello") return;
      attempt = message.attempt;
      say("ready", {
        epoch: 1,
        serverNow: new Date().toISOString(),
        deadlineAt: new Date(Date.now() + 120_000).toISOString(),
        lastSeq: 0,
        activePrompt: null,
        lastCommittedTurnId: null,
        streamId: 1,
        media: { encoding: "pcm16le", channels: 1, inputHz: 16000, inputSamples: 512, outputHz: 24000, outputSamples: 480 },
      });
    });
  });

  /** A question spoken in real time for `seconds`. */
  function ask(turnId: string, text: string, kind: string, generation: number, seconds = 0.2) {
    say("question", { turnId, text, kind });
    say("audio.begin", { turnId, generation });
    clearInterval(timer);
    let number = 0;
    timer = setInterval(() => {
      if (number >= seconds * 50) {
        clearInterval(timer);
        return say("audio.end", { turnId, generation });
      }
      const frame = Buffer.alloc(968);
      frame.writeUInt32BE(generation, 0);
      frame.writeUInt32BE(number++, 4);
      socket.send(frame);
    }, 20);
  }

  return {
    sent,
    say,
    ask,
    hush: () => clearInterval(timer),
    of: (type: string) => sent.filter((m) => m.type === type),
  };
}

/** In the room, with a microphone that is silent until the test makes it "speak". */
async function connected(page: Page, browser: Browser) {
  const script = await interviewer(page);
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await accept(page);
  await button(page, "Check my microphone").click();
  await button(page, "Play test sound").click();
  await button(page, "I heard it").click();
  await button(page, "Continue to the interview room").click();
  await expect(button(page, "Join interview room")).toBeVisible();
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      const context = new AudioContext();
      const out = context.createMediaStreamDestination();
      const gain = context.createGain();
      gain.gain.value = 0;
      const tone = context.createOscillator();
      tone.connect(gain).connect(out);
      tone.start();
      Object.assign(window, { __voice: (on: boolean) => (gain.gain.value = on ? 0.5 : 0) });
      return out.stream;
    };
  });
  await button(page, "Join interview room").click();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  return script;
}

const voice = (page: Page, on: boolean) =>
  page.evaluate((v) => (window as unknown as { __voice: (on: boolean) => void }).__voice(v), on);
const state = (page: Page) => page.locator(".rm-state");
const transcript = (page: Page) => page.getByRole("region", { name: /Transcript/ });
const announced = (page: Page) => page.locator("p.sr[aria-live]").allTextContents();

test("captions stay provisional until the server saves the answer, then a follow-up is asked", async ({
  page,
  browser,
}) => {
  const script = await connected(page, browser);
  const [first, second, answer] = [randomUUID(), randomUUID(), randomUUID()];
  script.ask(first, QUESTION, "core", 1);
  await expect(page.locator("#question-h")).toHaveText(QUESTION);
  await expect(state(page)).toHaveText("Your turn. I am listening");

  script.say("caption.partial", { segmentId: "s1", text: "The price cache" });
  await expect(transcript(page).getByText("The price cache", { exact: true })).toBeVisible();
  script.say("caption.final", { segmentId: "s1", text: ANSWER });
  await expect(transcript(page).getByText(ANSWER)).toBeVisible();
  await expect(transcript(page).getByText("The price cache", { exact: true })).toHaveCount(0);
  // A final provider segment is not a saved answer, and nothing provisional is read out.
  await expect(transcript(page).getByText("Provisional · may change")).toBeVisible();
  await expect(transcript(page).getByText("Saved", { exact: true })).toHaveCount(0);
  expect((await announced(page)).join(" ")).not.toContain(ANSWER);

  script.say(
    "answer.committed",
    { turnId: answer, promptTurnId: first, segmentIds: ["s1"], text: ANSWER, startMs: 1, endMs: 2 },
    3,
  );
  await expect(state(page)).toHaveText("Answer saved");
  await expect(transcript(page).getByText("Saved", { exact: true })).toBeVisible();
  await expect(transcript(page).getByText(ANSWER)).toHaveCount(1);
  expect((await announced(page)).join(" ")).toContain(`Answer saved: ${ANSWER}`);
  await expect(button(page, "Repeat")).toBeDisabled();

  script.ask(second, PROBE, "probe", 2);
  await expect(page.locator("#question-h")).toHaveText(PROBE);
  await expect(page.getByText(/· Follow-up/)).toBeVisible();
  await expect(button(page, "Repeat")).toBeEnabled();

  script.say(
    "answer.committed",
    { turnId: randomUUID(), promptTurnId: second, segmentIds: [], text: "A long answer", startMs: 1, endMs: 2, truncated: true },
    5,
  );
  await expect(transcript(page).getByText("Saved · shown shortened")).toBeVisible();
});

test("speaking over the interviewer, or pressing Interrupt, stops it and reports what was heard", async ({
  page,
  browser,
}) => {
  const script = await connected(page, browser);
  const turn = randomUUID();

  script.ask(turn, QUESTION, "core", 1, 8);
  await expect(state(page)).toHaveText("AI interviewer is speaking");
  await page.waitForTimeout(600);
  await button(page, "Interrupt").click();
  await expect.poll(() => script.of("interrupt").length).toBe(1);
  const manual = script.of("interrupt")[0]!.body;
  expect(manual).toMatchObject({ generation: 1, source: "manual" });
  expect(manual.playedSamples as number).toBeGreaterThan(2400); // heard some of it
  expect(manual.playedSamples as number).toBeLessThan(48_000);
  await expect(button(page, "Interrupt")).toBeDisabled();
  await expect(state(page)).toHaveText("Your turn. I am listening");
  script.hush();

  script.ask(turn, QUESTION, "core", 2, 8);
  await expect(state(page)).toHaveText("AI interviewer is speaking");
  await page.waitForTimeout(600);
  await voice(page, true);
  await expect.poll(() => script.of("interrupt").length).toBe(2);
  expect(script.of("interrupt")[1]!.body).toMatchObject({ generation: 2, source: "speech" });
  await expect(state(page)).toHaveText("You are speaking");
  expect(script.of("speech.start").length).toBeGreaterThan(0);
  await voice(page, false);
  await expect.poll(() => script.of("speech.stop").length).toBeGreaterThan(0);
  // Frames of the abandoned question are still arriving and are not played.
  await expect(state(page)).toHaveText("Your turn. I am listening");
  script.hush();
  expect(script.of("playback.end")).toEqual([]);
});

test("controls, time warnings, silence help and a spoken end request follow the server", async ({ page, browser }) => {
  const script = await connected(page, browser);
  const turn = randomUUID();
  script.ask(turn, QUESTION, "core", 1);
  await expect(state(page)).toHaveText("Your turn. I am listening");

  await button(page, "Repeat").click();
  await button(page, "More").click();
  await button(page, "Clarify the question").click();
  await button(page, "More").click();
  await button(page, "Skip this question").click();
  await expect.poll(() => script.sent.filter((m) => ["repeat", "clarify", "skip"].includes(m.type)).map((m) => m.body))
    .toEqual([{ turnId: turn }, { turnId: turn }, { turnId: turn }]);

  script.say("time.warning", { remainingS: 14, scope: "topic" });
  await expect(page.getByText("This topic is about to wrap up")).toBeVisible();
  script.say("time.warning", { remainingS: 30, scope: "session" });
  await expect(page.getByText("About 30 seconds left")).toBeVisible();

  script.say("recover", { code: "SILENCE", action: "repeat", message: "You can ask me to repeat or skip." });
  await expect(page.getByText("You can ask me to repeat or skip.")).toBeVisible();
  await button(page, "Repeat the question").click();
  await expect.poll(() => script.of("repeat").length).toBe(2);

  script.say("recover", { code: "END_REQUESTED", action: "confirm_end", message: "Do you want to end?" });
  const dialog = page.getByRole("dialog", { name: "End the interview now?" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Keep going" })).toBeFocused();
  await dialog.getByRole("button", { name: "Keep going" }).click();
  await expect(dialog).toBeHidden();
  await expect.poll(() => script.of("repeat").length).toBe(3);

  script.say("recover", { code: "SPEECH_UNAVAILABLE", action: "rescreen", message: "Speech recognition is unavailable." });
  await expect(page.getByText(/Speech recognition is unavailable\. Contact/)).toBeVisible();

  await page.setViewportSize({ width: 360, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/room-360.png` });
  await page.setViewportSize({ width: 1440, height: 900 });
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/room-1440.png` });
  // The control bar holds all its buttons.
  const bar = (await page.getByRole("navigation", { name: "Interview controls" }).boundingBox())!;
  const end = (await button(page, "End interview").boundingBox())!;
  expect(end.x + end.width).toBeLessThanOrEqual(bar.x + bar.width);

  script.say("completed", { attemptId: script.sent[0]!.attempt, status: "completed", endedAt: new Date().toISOString() }, 9);
  await expect(page).toHaveURL(/\/complete$/);
});
