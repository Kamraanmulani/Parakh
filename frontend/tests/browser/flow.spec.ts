// F13: one run through the product against the real API and a disposable database. Speech and the
// model are simulated and the microphone is synthetic, so this says nothing about live speech.
import { expect, test, type Page } from "@playwright/test";
import { accept, button, join, probe, title, watch } from "./candidate-helpers";
import { asReviewer, gradeAttempt } from "./report-helpers";

test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

/** Publishes the two-minute preset through the editor and returns a fresh invitation link. */
async function setUp(recruiter: Page) {
  await asReviewer(recruiter);
  await recruiter.goto("/roles/new");
  await recruiter.getByRole("button", { name: "Cache demo · 2 min" }).click();
  const role = `Flow ${Date.now()}`;
  await recruiter.getByLabel("Title").fill(role);
  await recruiter.getByRole("button", { name: "Publish role" }).click();
  const drawer = recruiter.getByRole("dialog");
  await expect(drawer.getByRole("heading", { name: role })).toBeVisible();
  await drawer.getByLabel("Candidate name (optional)").fill("Flow Fictional");
  await drawer.getByRole("button", { name: "Create invitation" }).click();
  return (await recruiter.getByTestId("share-url").textContent())!;
}

test("setup, consent, a short interview, evidence and a human decision", async ({ page, browser }) => {
  test.setTimeout(120_000);
  const recruiter = await (await browser.newContext()).newPage();
  const link = await setUp(recruiter);

  await watch(page);
  await join(page, link);
  expect(await probe(page)).toMatchObject({ requests: 0, sockets: 0 }); // nothing before consent
  await accept(page);
  await button(page, "Check my microphone").click();
  await button(page, "Play test sound").click();
  await button(page, "I heard it").click();
  await button(page, "Continue to the interview room").click();
  await expect(button(page, "Join interview room")).toBeVisible();

  // A microphone that is silent until the test "speaks", counted like the real one.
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
      (window as unknown as { __tracks: MediaStreamTrack[] }).__tracks.push(...out.stream.getTracks());
      return out.stream;
    };
  });
  await button(page, "Join interview room").click();
  await expect(page.locator(".rm-state")).toHaveText("Your turn. I am listening");
  const first = await page.locator("#question-h").textContent();
  const speak = (on: boolean) =>
    page.evaluate((v) => (window as unknown as { __voice: (on: boolean) => void }).__voice(v), on);
  await speak(true);
  await page.waitForTimeout(1500);
  await speak(false);
  await expect(page.locator("#question-h")).not.toHaveText(first!); // the saved answer brought a follow-up
  await expect(page.locator(".rm-state")).toHaveText("Your turn. I am listening");

  const attemptId = new URL(page.url()).pathname.split("/")[2]!;
  await button(page, "End interview").click();
  await button(page, "Yes, end interview").click();
  await expect(title(page, "Your interview is complete")).toBeVisible();
  await expect.poll(async () => (await probe(page)).tracks.filter((t) => t !== "ended")).toEqual([]);

  gradeAttempt(attemptId);
  await recruiter.goto(`/reports/${attemptId}`);
  await expect(recruiter.getByRole("region", { name: "Summary" })).toBeVisible();
  await recruiter.getByRole("button", { name: /“expires every five minutes”/ }).click();
  await expect(recruiter.locator("li:focus mark")).toHaveText("expires every five minutes");

  const panel = recruiter.getByRole("region", { name: "Your decision" });
  await panel.getByRole("radio", { name: /Request another screen/ }).check();
  await panel.getByLabel("Reason (required)").fill("Fictional run: one short answer only.");
  for (const box of await panel.getByRole("checkbox").all()) await box.check();
  await panel.getByRole("button", { name: "Save decision" }).click();
  await expect(panel).toContainText("Saved as revision 1.");
  await recruiter.context().close();
});

test("declining closes the link, and neither the candidate nor a stranger can read results", async ({
  page,
  browser,
}) => {
  const recruiter = await (await browser.newContext()).newPage();
  const link = await setUp(recruiter);
  await recruiter.context().close();

  await watch(page);
  await join(page, link);
  await page.getByRole("radio", { name: /^Decline/ }).check();
  await button(page, "Confirm my choice").click();
  await expect(title(page, "This interview is closed")).toBeVisible();
  expect(await probe(page)).toMatchObject({ requests: 0, sockets: 0 });

  const statuses = () =>
    Promise.all(["/api/v1/roles", "/api/v1/attempts", "/api/v1/analytics"].map((path) =>
      page.evaluate(async (url) => (await fetch(url)).status, path)));
  expect(await statuses()).toEqual([401, 401, 401]); // with the candidate's own cookie
  await page.context().clearCookies();
  expect(await statuses()).toEqual([401, 401, 401]);
});
