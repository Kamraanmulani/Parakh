"use client";

// The moving parts of the landing page. Everything here is an illustration with made-up
// sample text; nothing records audio or calls the API.
import { useEffect, useState, useSyncExternalStore } from "react";

const QUESTION = "Your support chatbot gave a customer the wrong refund policy. What do you check first?";
const BEFORE = "I would pull the exact chat and see what the model was given. If ";
const QUOTE = "the right policy never reached the prompt, it is a retrieval bug";
const AFTER = ", not a model bug.";
const ANSWER = BEFORE + QUOTE + AFTER;

// Timeline of the replay, in ticks of 40 ms: question, pause, answer, highlight, card, hold.
const Q_END = QUESTION.length;
const A_START = Q_END + 20;
const A_END = A_START + ANSWER.length;
const MARK = A_END + 15;
const CARD = MARK + 25;
const LOOP = CARD + 140;

const REDUCED = "(prefers-reduced-motion: reduce)";

function useReducedMotion() {
  return useSyncExternalStore(
    (changed) => {
      const query = window.matchMedia(REDUCED);
      query.addEventListener("change", changed);
      return () => query.removeEventListener("change", changed);
    },
    () => window.matchMedia(REDUCED).matches,
    () => true, // the server renders the finished state
  );
}

/** Text typed so far. The rest is kept in the layout, hidden, so nothing below jumps. */
function Typed({ text, count }: { text: string; count: number }) {
  const shown = Math.max(0, Math.min(count, text.length));
  return (
    <>
      {text.slice(0, shown)}
      <span className="l-ghost">{text.slice(shown)}</span>
    </>
  );
}

function Wave({ on }: { on: boolean }) {
  return (
    <span className={on ? "l-wave on" : "l-wave"} aria-hidden="true">
      {Array.from({ length: 12 }, (_, i) => (
        <i key={i} style={{ animationDelay: `${(i % 5) * 0.11}s` }} />
      ))}
    </span>
  );
}

export function Replay() {
  const reduced = useReducedMotion();
  const [tick, setTick] = useState(0);
  const [paused, setPaused] = useState(false);
  const still = reduced || paused;

  useEffect(() => {
    if (still) return;
    const timer = setInterval(() => setTick((t) => (t + 1) % LOOP), 40);
    return () => clearInterval(timer);
  }, [still]);

  const t = reduced ? LOOP : tick;
  const said = t - A_START;
  const marked = t >= MARK;

  return (
    <figure className="l-replay">
      <figcaption className="l-replay-h">
        <span className="l-live">
          <i aria-hidden="true" /> Illustration of an interview
        </span>
        {!reduced && (
          <button type="button" className="l-mini" onClick={() => setPaused((p) => !p)}>
            {paused ? "Play" : "Pause"}
          </button>
        )}
      </figcaption>
      <div className="l-turn ai">
        <div className="l-turn-h">
          <b>AI interviewer</b>
          <Wave on={!still && t < Q_END} />
        </div>
        <p>
          <Typed text={QUESTION} count={t} />
        </p>
      </div>
      <div className={t >= A_START ? "l-turn you" : "l-turn you wait"}>
        <div className="l-turn-h">
          <b>Candidate</b>
          <Wave on={!still && t >= A_START && t < A_END} />
        </div>
        <p>
          <Typed text={BEFORE} count={said} />
          <span className={marked ? "l-hl on" : "l-hl"}>
            <Typed text={QUOTE} count={said - BEFORE.length} />
          </span>
          <Typed text={AFTER} count={said - BEFORE.length - QUOTE.length} />
        </p>
      </div>
      <div className={t >= CARD ? "l-evidence on" : "l-evidence"}>
        <span className="l-lv">2 / 3</span>
        <div>
          <b>LLM reliability</b>
          <span>“{QUOTE}”</span>
        </div>
      </div>
    </figure>
  );
}

const REPLY = "Thanks. Next, tell me how you would measure that your fix actually worked, and over what";
const STOPPED = [
  "The browser stops playback first",
  "The server cancels the speech and drops old frames",
  "How much you heard is recorded, and it listens",
];

export function Interrupt() {
  const reduced = useReducedMotion();
  const [chars, setChars] = useState(0);
  const [cut, setCut] = useState<number | null>(null);
  const speaking = cut === null;

  useEffect(() => {
    if (!speaking || reduced) return;
    const timer = setInterval(() => setChars((c) => (c > REPLY.length + 40 ? 0 : c + 1)), 45);
    return () => clearInterval(timer);
  }, [speaking, reduced]);

  const shown = cut ?? (reduced ? REPLY.length : chars);

  return (
    <div className={speaking ? "l-int" : "l-int you"}>
      {/* The interview room's orb; its shapes and motion come from design.css. */}
      <div className={speaking ? "orb orb-ai" : "orb orb-you"} aria-hidden="true">
        <i className="o1" />
        <i className="o2" />
        <i className="o3" />
      </div>
      <div>
        <p className="l-int-state" role="status">
          {speaking ? "AI interviewer is speaking" : "Listening to you"}
        </p>
        <p className="l-int-sub">{speaking ? "You can interrupt at any time." : "The AI stopped mid-sentence."}</p>
      </div>
      {/* The caption and the steps share this space, so the box does not jump. */}
      <div className="l-int-body">
        <p className="l-int-text">
          {speaking ? <Typed text={REPLY} count={shown} /> : `${REPLY.slice(0, shown)} —`}
        </p>
        {!speaking && (
          <ol className="l-int-log">
            {STOPPED.map((line, i) => (
              <li key={line} style={{ animationDelay: `${i * 0.25}s` }}>
                {line}
              </li>
            ))}
          </ol>
        )}
      </div>
      <button
        type="button"
        className={speaking ? "l-btn you" : "l-btn ghost"}
        onClick={() => {
          if (speaking) setCut(Math.min(shown, REPLY.length));
          else {
            setCut(null);
            setChars(0);
          }
        }}
      >
        {speaking ? "Interrupt the AI" : "Play it again"}
      </button>
    </div>
  );
}

const SKILLS = [
  {
    name: "Debugging",
    level: 3,
    quote: "I replay the failing request with the same inputs before I change anything",
  },
  {
    name: "LLM reliability",
    level: 2,
    quote: "the right policy never reached the prompt, it is a retrieval bug",
  },
  { name: "System design", level: null, quote: null },
] as const;

const TRANSCRIPT: [string, string, number | null, string][] = [
  ["When it breaks in production, ", "I replay the failing request with the same inputs before I change anything", 0, "."],
  ["For the refund answer: if ", "the right policy never reached the prompt, it is a retrieval bug", 1, ", not a model bug."],
  ["", "We ran out of time before the design question.", null, ""],
];

export function Evidence() {
  const [active, setActive] = useState(0);
  const skill = SKILLS[active] ?? SKILLS[0];
  return (
    <div className="l-report">
      <div className="l-panel">
        <div className="l-panel-h">Sample report</div>
        {SKILLS.map((s, i) => (
          <button
            key={s.name}
            type="button"
            className="l-skill"
            aria-pressed={i === active}
            onClick={() => setActive(i)}
            onMouseEnter={() => setActive(i)}
            onFocus={() => setActive(i)}
          >
            <span>{s.name}</span>
            <span className="l-meter" aria-hidden="true">
              {[1, 2, 3].map((n) => (
                <i key={n} className={s.level !== null && n <= s.level ? "on" : ""} />
              ))}
            </span>
            <b>{s.level === null ? "Gap" : `${s.level} / 3`}</b>
          </button>
        ))}
        <p className="l-note">No overall score: one skill has no evidence.</p>
      </div>
      <div className="l-panel">
        <div className="l-panel-h">What the candidate said</div>
        {TRANSCRIPT.map(([before, quote, owner, after]) => (
          <p key={quote} className={owner === null ? "l-line dim" : "l-line"}>
            {before}
            <span className={owner === active ? "l-hl on" : "l-hl"}>{quote}</span>
            {after}
          </p>
        ))}
        <p className="l-note" role="status">
          {skill.quote ? `Highlighted: the words behind “${skill.name}”.` : `${skill.name}: shown as a gap, never as zero.`}
        </p>
      </div>
    </div>
  );
}

/** Fades sections in as they are reached. Without JavaScript everything is simply visible. */
export function Reveal() {
  useEffect(() => {
    const root = document.querySelector(".land");
    if (!root || window.matchMedia(REDUCED).matches) return;
    const seen = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          entry.target.classList.add("in");
          seen.unobserve(entry.target);
        }
      },
      { rootMargin: "0px 0px -8% 0px" },
    );
    root.querySelectorAll("[data-reveal]").forEach((el) => seen.observe(el));
    root.classList.add("motion");
    return () => {
      seen.disconnect();
      root.classList.remove("motion");
    };
  }, []);
  return null;
}
