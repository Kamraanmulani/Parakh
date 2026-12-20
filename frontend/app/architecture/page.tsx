import type { Metadata } from "next";
import { MainTabs, Shell } from "@/components/shell";
import { SessionSignOut } from "@/components/sign-out";
import { Badge } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";

export const metadata: Metadata = { title: "Architecture" };

type Node = [name: string, text: string, style?: "ext" | "store"];

const TIERS: [string, Node[]][] = [
  [
    "Client",
    [
      ["Candidate browser", "Microphone, speaker, captions. Sends audio frames and button events over one WebSocket."],
      ["Reviewer browser", "Dashboard and report pages. No audio."],
    ],
  ],
  ["Edge", [["HTTPS proxy", "The host ends TLS. Caddy sends /api/v1, including the voice socket, to FastAPI and the rest to Next.js."]]],
  ["Web", [["Next.js (App Router)", "Serves the pages. Never holds speech or model keys."]]],
  [
    "API",
    [
      ["FastAPI", "Voice gateway, interview session, invitations, reports, decisions."],
      ["LangGraph", "The interview as a graph: ask, listen, probe, wrap up."],
    ],
  ],
  [
    "Services and data",
    [
      ["Gnani speech-to-text", "Streaming captions.", "ext"],
      ["Gnani text-to-speech", "The interviewer's voice, streamed.", "ext"],
      ["OpenAI", "Interview decisions and evaluation reasoning.", "ext"],
      ["MongoDB", "Sessions, transcript turns and decisions. Raw audio is not stored.", "store"],
      ["Evaluation worker", "Reads saved turns after the interview, outside the voice path."],
    ],
  ],
];

const INTERRUPTION: [string, string][] = [
  ["Gnani TTS → Browser", "The question plays as streamed audio while captions appear."],
  ["Candidate → Browser", "The browser hears sustained speech, or the candidate presses Interrupt."],
  ["Browser stops playback", "It stops locally first, without waiting for the server."],
  ["FastAPI cancels speech", "Frames from the old reply are discarded, so nothing stale is played."],
  ["Candidate → Gnani STT", "Captions stream back as provisional, then final."],
  ["FastAPI → MongoDB → LangGraph", "The final answer is saved, then the graph picks the next step."],
];

const RECOVERY: [string, string][] = [
  ["Before", "Each final answer is written to MongoDB before the interviewer moves on."],
  ["During the restart", "The browser reconnects. The interview deadline is fixed and keeps running."],
  ["After", "Saved answers are restored. An unfinished answer was never stored, so the candidate repeats it."],
];

const EVIDENCE: [string, string][] = [
  ["Published role", "Skills, weights and four anchors per skill. Locked when published."],
  ["Transcript turn", "Each turn has an id and final text."],
  ["Claim and quote", "A claim names a quoted span inside a turn."],
  ["Level and gaps", "A level needs a supporting quote. Missing evidence is a gap, not a guess."],
  ["Human decision", "Advance, reject or rescreen, with a reason. Never automatic."],
];

const PROJECTION: [string, string, string][] = [
  ["Sessions at once", "Design assumption", "10,000"],
  ["Audio from browsers", "16 kHz, 16-bit mono", "320 MB/s"],
  ["Input frames", "One every 32 ms per session", "312,500 /s"],
  ["Audio to browsers", "24 kHz, AI speaking 35% of the time", "168 MB/s"],
  ["AI replies", "One per 30 seconds per session", "about 333 /s"],
  ["Interviews finishing", "20 minutes each, uniform arrivals", "about 8.3 /s"],
  ["Speech-to-text streams", "One open per session", "10,000 at once"],
  ["Speech synthesis streams", "AI speaking 35% of the time", "about 3,500 at once"],
  ["Live model requests", "One decision per reply", "about 20,000 /min"],
  ["Scoring model requests", "Grader and verifier per interview, no retries", "about 17 /s"],
];

const HOSTING: [string, string][] = [
  ["One container", "Caddy, Next.js, FastAPI and the worker run in a single free Render web service in Singapore. A crash in any one restarts all four."],
  ["Database", "A free MongoDB Atlas cluster in Singapore, reached over TLS with a password."],
  ["Free plan limits", "One instance with 512 MB and a fraction of a CPU. It sleeps after 15 idle minutes and takes about a minute to wake. While it sleeps, scoring and deletion wait."],
  ["Trade-off", "Separate services would isolate failures and keys and scale the parts apart. This layout costs nothing and suits a demonstration."],
];

const ADMISSION: [string, string][] = [
  ["Live seats", "A shared record holds a fixed number of seats. One more start is refused and can be retried."],
  ["Daily limit", "A fixed number of new interviews per UTC day. Reconnecting is not counted again."],
  ["Request limits", "Sign-in, invitation links and voice tickets are limited per address or interview, in one process."],
  ["Provider connections", "One bounded pool of outbound connections per process."],
];

const SCALE_PATH: string[] = [
  "Measure how many sessions one gateway process holds safely, then run enough of them, with spare room for failures, behind a regional WebSocket load balancer.",
  "Run the web server, voice gateways and evaluation workers as separate services, each scaled on its own measure.",
  "Get written speech and model quotas, reserve capacity before accepting a start, and refuse the rest with a retry time so running interviews are protected.",
  "Move rate limits and quota counters to a shared store, and split the single seat record before it becomes a write hotspot.",
  "Size the database replica set and its connection pools from measured pool waits, replication lag and transaction retries before partitioning by interview.",
];

export default function Page() {
  return (
    <Shell
      width="full"
      tabs={<MainTabs architecture="page" />}
      actions={<SessionSignOut />}
    >
      <div style={{ maxWidth: 760 }}>
        <div className="eyebrow">Public page · /architecture</div>
        <h1 className="h1">Architecture</h1>
        <p className="tagline">Every score, backed by their words.</p>
        <p className="muted">
          This is the intended design. <Badge tone="warn">Projected</Badge> means calculated from stated assumptions.{" "}
          <span className="badge unm">Unmeasured</span> means there is no figure yet. No load figure here is measured.
        </p>
      </div>

      <section aria-labelledby="map" className="f fc g4">
        <h2 id="map" className="h2">
          1 · System map
        </h2>
        <div className="tiers">
          {TIERS.map(([tier, nodes]) => (
            <div className="tier" key={tier}>
              <h3>{tier}</h3>
              {nodes.map(([name, text, style]) => (
                <div className={`node ${style ?? ""}`} key={name}>
                  <b>{name}</b>
                  <span>{text}</span>
                </div>
              ))}
            </div>
          ))}
        </div>
        <p className="sm muted">Dashed boxes are outside services. The ruled box is where data rests.</p>
      </section>

      <section aria-labelledby="interrupt" className="f fc g4">
        <h2 id="interrupt" className="h2">
          2 · Voice interruption
        </h2>
        <p className="muted">When the candidate speaks over the AI, the AI stops.</p>
        <ol className="plain f fc g3">
          {INTERRUPTION.map(([step, text], index) => (
            <li className="stepc" key={step}>
              <b>{index + 1}</b>
              <div className="grow">
                <div className="b">{step}</div>
                <div className="sm">{text}</div>
              </div>
              {index === 2 && <span className="badge unm">Unmeasured</span>}
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="recovery" className="f fc g4">
        <h2 id="recovery" className="h2">
          3 · Recovery across restarts
        </h2>
        <div className="f fw g4">
          {RECOVERY.map(([phase, text]) => (
            <div className="card f fc g2" style={{ flex: "1 1 260px" }} key={phase}>
              <h3 className="h3">{phase}</h3>
              <p className="sm">{text}</p>
            </div>
          ))}
        </div>
      </section>

      <section aria-labelledby="evidence" className="f fc g4">
        <h2 id="evidence" className="h2">
          4 · From rubric to evidence
        </h2>
        <ol className="plain f fw g3">
          {EVIDENCE.map(([name, text]) => (
            <li className="node" style={{ flex: "1 1 200px" }} key={name}>
              <b>{name}</b>
              <span>{text}</span>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="hosting" className="f fc g4">
        <h2 id="hosting" className="h2">
          5 · Where it runs and what was tested
        </h2>
        <div className="f fw g4">
          {HOSTING.map(([name, text]) => (
            <div className="card f fc g2" style={{ flex: "1 1 260px" }} key={name}>
              <h3 className="h3">{name}</h3>
              <p className="sm">{text}</p>
            </div>
          ))}
        </div>
        <h3 className="h3">Admission control</h3>
        <ul className="plain tbl">
          {ADMISSION.map(([name, text]) => (
            <li className="tr" key={name}>
              <span style={{ flex: "1 1 160px" }} className="b">
                {name}
              </span>
              <span style={{ flex: "3 1 260px" }}>{text}</span>
            </li>
          ))}
        </ul>
        <Banner kind="warn" title="Tested capacity">
          No load test has been run, so no number of simultaneous interviews is claimed. The hosted service is meant to
          run one or two at a time. Speech and model quotas are not confirmed.
        </Banner>
      </section>

      <section aria-labelledby="scale" className="f fc g4">
        <h2 id="scale" className="h2">
          6 · Projection to 10,000 sessions
        </h2>
        <Banner kind="warn" title="Projection, not measurement">
          10,000 simultaneous 20-minute sessions with uncompressed audio. Network overhead, retries, synchronized starts
          and extra model calls are not included.
        </Banner>
        <ul className="plain tbl">
          {PROJECTION.map(([what, assumption, value]) => (
            <li className="tr" key={what}>
              <span style={{ flex: "2 1 220px" }}>
                {what}
                <br />
                <span className="sm muted">{assumption}</span>
              </span>
              <span style={{ flex: "1 1 120px" }}>{value}</span>
              <Badge tone="warn">Projected</Badge>
            </li>
          ))}
        </ul>
        <div className="card f fc g2">
          <h3 className="h3">Route to 10,000 (not built)</h3>
          <ol className="sm" style={{ margin: 0, paddingLeft: 20, listStyle: "decimal" }}>
            {SCALE_PATH.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </div>
        <div className="card f fc g2">
          <h3 className="h3">Not measured yet</h3>
          <ul className="sm" style={{ margin: 0, paddingLeft: 20, listStyle: "disc" }}>
            <li>End of speech to AI response under load</li>
            <li>Gnani concurrent stream limit</li>
            <li>OpenAI rate limits and cost per session</li>
            <li>Reconnect behaviour when many browsers return at once</li>
            <li>Evaluation worker queue time</li>
          </ul>
        </div>
      </section>
    </Shell>
  );
}
