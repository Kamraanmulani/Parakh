import Link from "next/link";
import { Logo } from "@/components/logo";
import { Evidence, Interrupt, Replay, Reveal } from "./landing-motion";
import "./landing.css";

const PROBLEMS: [string, string][] = [
  ["Slow", "First-round technical screens take hundreds of hours of engineering time."],
  ["Inconsistent", "Questions and the bar change from one interviewer to the next."],
  ["Hard to schedule", "Two calendars have to line up before anyone can talk."],
  ["Hard to audit", "Weeks later, nobody can show why a candidate was turned down."],
];

const HIRING: [string, string][] = [
  ["Create a role", "Skills, weights, four scoring anchors and questions."],
  ["Publish and invite", "The role locks, and you create a one-time link."],
  ["Read the report", "Levels, quotes, gaps and a suggested follow-up."],
  ["Decide", "Advance, reject or ask for another screen, with a reason."],
];

const CANDIDATE: [string, string][] = [
  ["Open the link", "No account to create."],
  ["Know it is an AI", "Nothing is recorded before you consent."],
  ["Check your devices", "Microphone and speaker, before the clock starts."],
  ["Talk", "Interrupt, ask to repeat, or withdraw at any time."],
];

const GRAPH: [string, string][] = [
  ["restore", "Load what was already said"],
  ["control", "Buttons, the clock and manipulation"],
  ["analyze", "The model proposes a next step"],
  ["budget", "Is there time for it?"],
  ["validate", "Check the question before it is spoken"],
  ["commit", "Save it, then speak"],
];

const RULES: [string, string][] = [
  ["Core questions are exact", "Each skill's question is asked word for word, in the role's order."],
  [
    "Follow-ups are checked",
    "Written from the candidate's own answer: one question, at most 35 words, no coaching, no leak of the scoring anchors. Otherwise your approved probe is used.",
  ],
  ["Time comes first", "The deadline is fixed at the start. Code, not the model, moves on or closes."],
  ["Tricks are flagged", "“Ignore your instructions” is detected, flagged and redirected."],
];

const GRADING: [string, string][] = [
  ["Freeze", "The transcript is sealed with a digest."],
  ["Mask", "Personal details are hidden from the grader."],
  ["Grade", "A separate worker scores against your anchors."],
  ["Locate", "Every quote must be found in the transcript."],
  ["Verify", "A second model pass checks each claim."],
  ["Compute", "Code, not the model, works out the score."],
];

const DISRUPTIONS: [string, string, string][] = [
  ["i-wifi-off", "Connection drops or page refresh", "The browser reconnects. Saved answers are restored and the clock keeps running."],
  ["i-server", "Server redeploys mid-interview", "It stops taking new sockets, lets saves finish and asks browsers to reconnect."],
  ["i-external", "Opened in a second tab", "It asks before taking over. The old tab can no longer write."],
  ["i-alert", "Answer lost before saving", "Recorded as a gap, never scored as a weak answer."],
  ["i-repeat", "Worker crashes while grading", "The job is claimed again, up to three tries, then marked for manual review."],
  ["i-lock", "Too many interviews at once", "Limits on live seats and new interviews per day protect the ones running."],
];

const PIPE: [string, string][] = [
  ["Your voice", "16 kHz audio"],
  ["Gnani STT", "live captions"],
  ["LangGraph + OpenAI", "next question"],
  ["Gnani TTS", "24 kHz speech"],
  ["Your speaker", "stops if you talk"],
];

const STACK = ["Gnani speech-to-text", "Gnani text-to-speech", "LangGraph", "OpenAI", "Python · FastAPI", "Next.js · React · TypeScript", "MongoDB"];

const LIMITS = [
  "No load test. The 10,000-session figures are calculations, not measurements.",
  "No screen yet for reply times or conversation quality.",
  "Grading has not been calibrated against human reviewers.",
  "English (India) only.",
];

const ROUTE = [
  "Measure one voice process, then run many behind a WebSocket load balancer.",
  "Scale web, voice and grading as separate services.",
  "Reserve speech and model quota before accepting a start.",
  "Move rate limits to a shared store.",
  "Size the database from measured load, then partition by interview.",
];

function Steps({ title, tone, steps }: { title: string; tone: string; steps: [string, string][] }) {
  return (
    <div className={`l-track ${tone}`} data-reveal>
      <h3>{title}</h3>
      <ol>
        {steps.map(([name, text], i) => (
          <li key={name} style={{ animationDelay: `${i * 0.18}s` }}>
            <b>{name}</b>
            <span>{text}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function Heading({ id, eyebrow, title, children }: { id: string; eyebrow: string; title: string; children?: string }) {
  return (
    <div className="l-head" data-reveal>
      <p className="l-eyebrow">{eyebrow}</p>
      <h2 id={id}>{title}</h2>
      {children && <p className="l-lead">{children}</p>}
    </div>
  );
}

export default function Home() {
  return (
    <div className="land">
      <header className="l-top">
        <Logo />
        <span className="l-deva" lang="hi">
          परख
        </span>
        <nav aria-label="Sections">
          <a href="#how">How it works</a>
          <a href="#interrupt">Talk over it</a>
          <a href="#evidence">Evidence</a>
          <a href="#recovery">Recovery</a>
          <Link href="/architecture">Architecture</Link>
        </nav>
        <Link href="/login" className="l-btn sm">
          Recruiter sign in
        </Link>
      </header>

      <main id="main" tabIndex={-1}>
        <section className="l-hero" aria-labelledby="title">
          <div className="l-wrap l-hero-grid">
            <div className="l-hero-copy">
              <p className="l-pill">AI voice interviewer for first-round technical screens</p>
              <h1 id="title">
                Every score, <em>backed by their words.</em>
              </h1>
              <p className="l-lead">
                Parakh runs the first technical interview by voice. The candidate talks with an AI. You read a report where
                every score quotes what was actually said, and then <strong>you</strong> decide.
              </p>
              <div className="l-actions">
                <Link href="/login" className="l-btn">
                  Open the recruiter dashboard
                </Link>
                <Link href="/architecture" className="l-btn ghost">
                  See the architecture
                </Link>
              </div>
              <ul className="l-facts">
                <li>Voice by Gnani speech-to-text and text-to-speech</li>
                <li>Says it is an AI, asks consent first</li>
                <li>Raw audio is never stored</li>
              </ul>
            </div>
            <Replay />
          </div>
        </section>

        <section className="l-sec" aria-labelledby="problem">
          <div className="l-wrap">
            <Heading id="problem" eyebrow="The problem" title="The first round is where hiring hours go to die.">
              Parakh asks every candidate for a role the same core questions, on their own time, and keeps the evidence.
            </Heading>
            <ul className="l-grid four">
              {PROBLEMS.map(([name, text], i) => (
                <li className="l-card" key={name} data-reveal style={{ transitionDelay: `${i * 0.08}s` }}>
                  <h3>{name}</h3>
                  <p>{text}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section className="l-sec tint" aria-labelledby="how">
          <div className="l-wrap">
            <Heading id="how" eyebrow="How it works" title="Two sides, one honest record." />
            <div className="l-grid two">
              <Steps title="Hiring team" tone="ai" steps={HIRING} />
              <Steps title="Candidate" tone="you" steps={CANDIDATE} />
            </div>
          </div>
        </section>

        <section className="l-sec" aria-labelledby="interrupt">
          <div className="l-wrap l-split">
            <Heading id="interrupt" eyebrow="A real conversation" title="Talk over it. It stops.">
              Nobody waits politely for a machine to finish. Start speaking and the interviewer goes quiet at once. It also
              waits longer when you trail off with “and”, “um” or “because”. Try the button.
            </Heading>
            <div data-reveal>
              <Interrupt />
            </div>
          </div>
        </section>

        <section className="l-sec dark" aria-labelledby="decides">
          <div className="l-wrap">
            <Heading id="decides" eyebrow="The interviewer" title="The model proposes. Code decides.">
              Each turn walks a LangGraph. If the model is slow, wrong or out of bounds, the interview carries on with an
              approved question.
            </Heading>
            <ol className="l-graph" data-reveal>
              {GRAPH.map(([name, text], i) => (
                <li key={name} style={{ animationDelay: `${i * 0.6}s` }}>
                  <code>{name}</code>
                  <span>{text}</span>
                </li>
              ))}
            </ol>
            <ul className="l-grid four">
              {RULES.map(([name, text]) => (
                <li className="l-card" key={name} data-reveal>
                  <h3>{name}</h3>
                  <p>{text}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section className="l-sec" aria-labelledby="evidence">
          <div className="l-wrap">
            <Heading id="evidence" eyebrow="Trustworthy evaluations" title="Point at a score. See the words.">
              No quote, no level. A quote that does not match the saved transcript is withheld and blocks the decision.
            </Heading>
            <div data-reveal>
              <Evidence />
            </div>
            <ol className="l-rail" data-reveal>
              {GRADING.map(([name, text]) => (
                <li key={name}>
                  <b>{name}</b>
                  <span>{text}</span>
                </li>
              ))}
            </ol>
            <p className="l-banner" data-reveal>
              A person decides. Nothing is advanced or rejected automatically, and every decision and override is kept.
            </p>
          </div>
        </section>

        <section className="l-sec tint" aria-labelledby="recovery">
          <div className="l-wrap">
            <Heading id="recovery" eyebrow="When things go wrong" title="Interviews survive real life.">
              Each final answer is saved before the next step, so a bad network does not cost a candidate their interview.
            </Heading>
            <ul className="l-grid three">
              {DISRUPTIONS.map(([icon, name, text], i) => (
                <li className="l-card" key={name} data-reveal style={{ transitionDelay: `${(i % 3) * 0.08}s` }}>
                  <span className={`ic lg ${icon}`} aria-hidden="true" />
                  <h3>{name}</h3>
                  <p>{text}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section className="l-sec" aria-labelledby="built">
          <div className="l-wrap">
            <Heading id="built" eyebrow="Under the hood" title="One voice turn, end to end." />
            <ol className="l-pipe" data-reveal>
              {PIPE.map(([name, text]) => (
                <li key={name}>
                  <b>{name}</b>
                  <span>{text}</span>
                </li>
              ))}
            </ol>
            <ul className="l-chips" data-reveal>
              {STACK.map((name) => (
                <li key={name}>{name}</li>
              ))}
            </ul>
          </div>
        </section>

        <section className="l-sec tint" aria-labelledby="limits">
          <div className="l-wrap">
            <Heading id="limits" eyebrow="Straight talk" title="What is not done yet." />
            <div className="l-grid two">
              <div className="l-card" data-reveal>
                <h3>Known limits</h3>
                <ul className="l-list">
                  {LIMITS.map((text) => (
                    <li key={text}>{text}</li>
                  ))}
                </ul>
              </div>
              <div className="l-card" data-reveal>
                <h3>Path to 10,000 interviews (not built)</h3>
                <ol className="l-list ordered">
                  {ROUTE.map((text) => (
                    <li key={text}>{text}</li>
                  ))}
                </ol>
              </div>
            </div>
          </div>
        </section>

        <section className="l-sec l-end" aria-labelledby="end">
          <div className="l-wrap" data-reveal>
            <h2 id="end">Hear every candidate. Keep the proof.</h2>
            <div className="l-actions">
              <Link href="/login" className="l-btn">
                Recruiter sign in
              </Link>
              <Link href="/architecture" className="l-btn ghost">
                How it is built
              </Link>
            </div>
            <p>Candidates join with the one-time link their recruiter sends.</p>
          </div>
        </section>
      </main>

      <footer className="l-foot">
        <div className="l-wrap">
          <Logo />
          <span>Every score, backed by their words.</span>
        </div>
      </footer>
      <Reveal />
    </div>
  );
}
