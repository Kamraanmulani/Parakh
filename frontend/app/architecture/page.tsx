import type { Metadata } from "next";
import type { ReactNode } from "react";
import { MainTabs, Shell } from "@/components/shell";
import { SessionSignOut } from "@/components/sign-out";
import { Badge } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { AgentDiagram, DataDiagram, Flow, Frame, Sequence, Stack, SystemDiagram, Timeline, type Message } from "./diagrams";
import "./architecture.css";

export const metadata: Metadata = { title: "Architecture" };

type Pair = [string, string];

const SECTIONS: Pair[] = [
  ["system", "System"],
  ["workflow", "Hiring workflow"],
  ["voice", "Live conversation"],
  ["agent", "Interview agent"],
  ["disruptions", "Disruptions"],
  ["evaluation", "Evaluation"],
  ["quality", "Quality and responsiveness"],
  ["data", "Data and security"],
  ["scale", "Scale"],
  ["tradeoffs", "Trade-offs"],
];

const STACK = [
  "Next.js 16 · React 19 · TypeScript",
  "Python 3.12 · FastAPI · WebSocket",
  "LangGraph",
  "Gnani STT and TTS",
  "OpenAI",
  "MongoDB",
];

const PROCESSES: Pair[] = [
  ["Four processes", "Caddy, Next.js, FastAPI and the worker. If one exits, the container stops and the host restarts it."],
  ["Keys stay on the server", "The browser calls only its own origin. It holds no speech, model or database credential."],
  ["State is in the database", "Interview progress is rebuilt from saved records, so a restart does not lose answered questions."],
  ["Contract first", "Pydantic models generate the OpenAPI schema and the TypeScript types. The browser validates every reply."],
];

const WORKFLOW: Pair[] = [
  ["Create a role", "Skills with weights totalling 100%, four scoring anchors each, core questions and approved follow-ups."],
  ["Publish", "A published role is immutable, so every candidate is measured against the same version."],
  ["Share a link", "Single use, valid for up to 24 hours. Only a digest of the secret is stored."],
  ["Disclose and consent", "The candidate is told the interviewer is an AI. Nothing is preselected and nothing is recorded before Accept."],
  ["Check devices", "Microphone and speaker are tested before the timer starts."],
  ["Interview", "A live voice conversation within a fixed time budget."],
  ["Report", "A level per skill, each backed by quotes from the transcript, with gaps stated."],
  ["Decide", "A person advances, rejects or asks for another screen, and records a reason."],
];

const LANES = ["Browser", "FastAPI", "Gnani", "MongoDB", "OpenAI"];

const TURN: Message[] = [
  { from: 0, to: 1, text: "16 kHz audio, 32 ms frames" },
  { from: 1, to: 2, text: "stream to speech-to-text" },
  { from: 2, to: 1, text: "partial, then final text" },
  { from: 1, to: 0, text: "live captions" },
  { from: 1, to: 1, text: "end of turn detected" },
  { from: 1, to: 3, text: "save the answer" },
  { from: 1, to: 4, text: "propose the next step" },
  { from: 1, to: 3, text: "save the decision and question" },
  { from: 1, to: 2, text: "text to speech" },
  { from: 2, to: 1, text: "24 kHz audio" },
  { from: 1, to: 0, text: "AI speaks, paced to real time" },
  { from: 0, to: 0, text: "candidate talks over: stop playback", mark: "cut" },
  { from: 0, to: 1, text: "interrupt + amount heard", mark: "cut" },
  { from: 1, to: 1, text: "cancel speech, drop old frames", mark: "cut" },
];

const CONVERSATION: Pair[] = [
  ["Turn end", "0.8 s of silence after the last words, or 1.5 s when the sentence ends on a word such as “and”, “because” or “um”."],
  ["Barge-in", "The browser lowers the volume at 64 ms of speech and stops playback at 128 ms, without waiting for the server."],
  ["Echo", "Echo cancellation, a higher speech threshold during playback and a server filter keep the AI from answering itself."],
  ["Spoken requests", "“Repeat”, “what do you mean”, “skip” and “end the interview” work by voice as well as by button."],
  ["Silence", "A short nudge after 10 s and help options after 20 s. A cough replays the question and uses no follow-up."],
  ["Mishearing", "A likely wrong term or a self-corrected number is confirmed with the candidate before it can count."],
];

const AGENT_RULES: Pair[] = [
  ["Model proposes, code decides", "The model returns a strict JSON proposal. Code owns question order, time, follow-up limits and every word spoken."],
  ["Core questions", "Asked word for word, in the role’s order, to every candidate."],
  ["Follow-ups", "One question of at most 35 words, built from the candidate’s own answer, with no coaching and no leak of the scoring anchors."],
  ["Probe or move on", "A follow-up needs an unanswered gap, a remaining follow-up and enough time. An answered gap is not asked again."],
  ["Time budget", "The deadline is set at the first start. Time for later skills is reserved and the server clock closes the interview."],
  ["Failure", "The decision call is limited to 6 s. On failure the recruiter’s approved wording is used, so the interview continues."],
];

const DISRUPTIONS: [string, string][] = [
  ["Talking over the AI", "Playback stops in the browser first. The server cancels synthesis and discards queued audio."],
  ["Dropped connection or refresh", "The browser reconnects with back-off using a new one-time ticket. Saved answers are restored and the clock keeps running."],
  ["Server redeploy", "On SIGTERM the API stops taking sockets, finishes writes in flight and asks browsers to reconnect."],
  ["Second tab", "The candidate must confirm the takeover. The old tab loses its epoch and can no longer write."],
  ["Answer lost before saving", "The candidate is asked to repeat it, and the loss is recorded as a gap, never as a weak answer."],
  ["Speech service failure", "Speech output is retried once while the question stays on screen. Recognition reconnects once, then another screen is offered."],
  ["Worker crash", "The job claim expires and is taken again, at most three times, then marked for manual review."],
];

const EVALUATION: Pair[] = [
  ["Freeze", "When the interview ends, the turn list is fixed with a SHA-256 digest and one grading job is queued."],
  ["Mask", "Email addresses, links, phone numbers and names are masked. Voice, timing and identity are not sent."],
  ["Grade", "The model applies only the published anchors, and abstains when support is missing."],
  ["Locate quotes", "Each quote must match exactly one place in the candidate’s own turn, or the claim is dropped."],
  ["Verify", "A separate model call with no memory of the grader checks every claim and the level."],
  ["Score in code", "An overall score exists only when every skill has evidence. Otherwise the report says it needs review."],
  ["Publish once", "One transaction, which loses to a withdrawal or a newer claim."],
  ["Human decision", "Level overrides need a reason, gaps must be acknowledged and each revision is kept."],
];

const GAMING: Pair[] = [
  ["Prompt injection", "Transcript and role text are passed as delimited data, never as instructions. Attempts are flagged."],
  ["Hidden rubric", "Candidates never receive the anchors, and follow-ups that hint at them are rejected."],
  ["No invented evidence", "The model cannot supply quote positions. The server resolves them, and the report page blocks a decision on a disputed quote."],
];

const SPANS: [string, string, number, number][] = [
  ["Final transcript", "server: last final words", 0, 18],
  ["Endpoint", "server: answer saved", 0, 32],
  ["Decision", "server: next question chosen", 32, 36],
  ["First voice audio", "server: first audio sent", 68, 18],
  ["Buffering", "browser: received to played", 84, 16],
  ["Audible wait", "browser: what the candidate feels", 0, 100],
];

const QUALITY: Pair[] = [
  ["Per turn", "The report page lists these stages for every reply, with outcomes such as slow, interrupted, resumed or model timeout. Interruption and recovery times are measured too."],
  ["Dashboard", "Over 24 hours to 7 days: active, completed and abandoned interviews, core questions answered, repeats, interruptions, reconnects, failed jobs, and p50 and p95 latency."],
  ["Targets", "Audible wait 2.5 s, interruption 250 ms, recovery 5 s. These are goals, not measured results."],
  ["Operator totals", "A read-only script reports token, speech and queue counts. A missing value stays unavailable and is never shown as zero."],
];

const SECURITY: [string, string][] = [
  ["Sessions", "HttpOnly, Secure, __Host- cookies. Only token digests are stored."],
  ["Requests", "Origin and CSRF checks on writes, idempotency keys, bounded body and message sizes."],
  ["Voice socket", "A one-use ticket valid for 30 s, bound to the session, attempt and tab."],
  ["Passwords and limits", "Argon2id hashing. Sign-in, invitation and ticket requests are rate limited."],
  ["Concurrency", "An epoch number and a 30 s lease allow one writer per interview. Writes use MongoDB transactions."],
  ["Privacy", "Raw audio is not stored. Transcripts are deleted after the retention period. Withdrawal hides data at once and queues deletion."],
];

const TODAY: Pair[] = [
  ["Caddy", "one router"],
  ["One container", "web, API, voice and worker together"],
  ["Admission", "live seats and a daily limit, both configurable"],
  ["MongoDB Atlas", "one free cluster"],
];

const TARGET: Pair[] = [
  ["Regional load balancer", "sticky WebSocket routing"],
  ["Voice gateways", "many instances, scaled on live sessions"],
  ["Separate web and workers", "scaled on requests and queue age"],
  ["Shared quota store", "reserve provider capacity before accepting a start"],
  ["MongoDB, sized then partitioned", "by interview, from measured load"],
];

const DEMAND: [string, string, string][] = [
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

const SCALE_PATH = [
  "Measure how many sessions one gateway process holds safely, then run enough of them, with spare room for failures, behind a regional load balancer.",
  "Run the web server, voice gateways and evaluation workers as separate services, each scaled on its own measure.",
  "Get written speech and model quotas, reserve capacity before accepting a start and refuse the rest with a retry time.",
  "Move rate limits and quota counters to a shared store, and split the single seat record before it becomes a write hotspot.",
  "Size the database and its connection pools from measured waits and replication lag before partitioning.",
];

const TRADEOFFS: [string, string][] = [
  ["One container", "Free to host and simple to deploy. A crash restarts everything, and the free plan sleeps when idle."],
  ["MongoDB as the job queue", "No broker to run. One polling worker grades one interview at a time."],
  ["In-process rate limits", "Enough for one instance. They must move to a shared store before scaling out."],
  ["Transcript only", "No audio is kept, which limits privacy risk but means a disputed word cannot be replayed."],
  ["Speech provider", "Gnani for both speech-to-text and text-to-speech, behind an interface. No fallback provider."],
  ["Not yet done", "No load test, grading not calibrated against human reviewers, English (India) only."],
];

function Section({ id, title, lead, children }: { id: string; title: string; lead: string; children: ReactNode }) {
  const number = SECTIONS.findIndex(([key]) => key === id) + 1;
  return (
    <section id={id} aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="h2">
        <i aria-hidden="true">{String(number).padStart(2, "0")}</i>
        {title}
      </h2>
      <p className="lead">{lead}</p>
      {children}
    </section>
  );
}

function Cards({ items }: { items: Pair[] }) {
  return (
    <div className="facts">
      {items.map(([name, text]) => (
        <div className="card" key={name}>
          <h3 className="h3">{name}</h3>
          <p>{text}</p>
        </div>
      ))}
    </div>
  );
}

function Rows({ items }: { items: [string, string][] }) {
  return (
    <ul className="plain tbl">
      {items.map(([name, text]) => (
        <li className="tr" key={name}>
          <span>{name}</span>
          <span>{text}</span>
        </li>
      ))}
    </ul>
  );
}

export default function Page() {
  return (
    <Shell width="full" tabs={<MainTabs architecture="page" />} actions={<SessionSignOut />} className="arch">
      <div className="arch-top">
        <h1 className="h1">Architecture</h1>
        <p className="muted">
          Parakh is an AI voice interviewer for first-round technical screens. This page describes how it is built, how it
          behaves when things fail and what has not been proven yet.
        </p>
        <ul className="plain f fw g2" aria-label="Technology">
          {STACK.map((item) => (
            <li key={item}>
              <Badge tone="ai">{item}</Badge>
            </li>
          ))}
        </ul>
        <nav className="arch-chips" aria-label="On this page">
          {SECTIONS.map(([id, label]) => (
            <a href={`#${id}`} key={id}>
              {label}
            </a>
          ))}
        </nav>
      </div>

      <Section id="system" title="System overview" lead="One origin serves the pages, the API and the voice socket.">
        <Frame label="System diagram">
          <SystemDiagram />
        </Frame>
        <Cards items={PROCESSES} />
      </Section>

      <Section id="workflow" title="Hiring workflow" lead="From a role definition to a recorded human decision.">
        <Flow steps={WORKFLOW} />
      </Section>

      <Section
        id="voice"
        title="Live voice conversation"
        lead="Audio streams both ways over one WebSocket. Each answer is saved before the interviewer moves on."
      >
        <Frame label="Sequence of one voice turn">
          <Sequence lanes={LANES} messages={TURN} />
        </Frame>
        <Cards items={CONVERSATION} />
      </Section>

      <Section
        id="agent"
        title="Interview agent"
        lead="A LangGraph graph makes one decision per trigger. It keeps no memory between calls: state is read from the database."
      >
        <Frame label="Interview agent graph">
          <AgentDiagram />
        </Frame>
        <Cards items={AGENT_RULES} />
      </Section>

      <Section id="disruptions" title="Real-world disruptions" lead="What happens, and what the system does about it.">
        <Rows items={DISRUPTIONS} />
      </Section>

      <Section
        id="evaluation"
        title="Trustworthy evaluation"
        lead="Grading runs after the interview, in a separate process. A claim survives only if the candidate’s words support it."
      >
        <Flow steps={EVALUATION} />
        <Cards items={GAMING} />
      </Section>

      <Section
        id="quality"
        title="Quality and responsiveness"
        lead="Timings are recorded where they happen, by the server or the browser, and overlapping stages are never added up."
      >
        <Timeline spans={SPANS} />
        <p className="sm muted">The bars show how the stages overlap. They are not to scale.</p>
        <Cards items={QUALITY} />
      </Section>

      <Section id="data" title="Data, security and privacy" lead="Thirteen MongoDB collections with schema validation and indexes.">
        <Frame label="Data model">
          <DataDiagram />
        </Frame>
        <Rows items={SECURITY} />
      </Section>

      <Section
        id="scale"
        title="Path to 10,000 concurrent interviews"
        lead="The foundation is durable state, one owner per interview and claimed jobs. The larger design below is not built."
      >
        <div className="pair">
          <Stack title="Today: built" nodes={TODAY} />
          <Stack title="Target: not built" nodes={TARGET} dashed />
        </div>
        <Banner kind="warn" title="Projection, not measurement">
          No load test has been run, so no capacity is claimed. The figures assume 10,000 simultaneous 20-minute sessions
          with uncompressed audio, excluding network overhead, retries and synchronised starts.
        </Banner>
        <ul className="plain tbl demand">
          {DEMAND.map(([what, assumption, value]) => (
            <li className="tr" key={what}>
              <span>
                {what}
                <br />
                <span className="sm muted">{assumption}</span>
              </span>
              <span>{value}</span>
              <Badge tone="warn">Projected</Badge>
            </li>
          ))}
        </ul>
        <div className="card f fc g2">
          <h3 className="h3">Route from here</h3>
          <ol className="sm" style={{ margin: 0, paddingLeft: 20, listStyle: "decimal" }}>
            {SCALE_PATH.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          <p className="sm muted">
            Still unmeasured: reply time under load, speech stream limits, model rate limits and cost, reconnect storms and
            grading queue time.
          </p>
        </div>
      </Section>

      <Section id="tradeoffs" title="Trade-offs and limits" lead="Choices made to fit the scope, and their cost.">
        <Rows items={TRADEOFFS} />
      </Section>
    </Shell>
  );
}
