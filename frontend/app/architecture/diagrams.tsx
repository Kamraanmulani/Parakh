// Diagrams for /architecture. Wide drawings keep their size and scroll inside their own frame on
// small screens, so text stays readable and the page never scrolls sideways.
import type { ReactNode } from "react";

type Kind = "plain" | "core" | "ext" | "store" | "data";

export function Frame({ label, children }: { label: string; children: ReactNode }) {
  return (
    <figure className="arch-fig">
      <figcaption className="arch-hint">Scroll sideways to see the whole diagram.</figcaption>
      <div className="arch-scroll" role="region" aria-label={label} tabIndex={0}>
        {children}
      </div>
    </figure>
  );
}

function Svg({ width, height, label, children }: { width: number; height: number; label: string; children: ReactNode }) {
  return (
    <svg className="arch-svg" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label}>
      <defs>
        <marker id="arch-head" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0 0L8 4L0 8z" />
        </marker>
      </defs>
      {children}
    </svg>
  );
}

function Box({ x, y, w, h, title, lines = [], kind = "plain" }: {
  x: number;
  y: number;
  w: number;
  h: number;
  title: string;
  lines?: string[];
  kind?: Kind;
}) {
  const top = y + h / 2 - (lines.length * 16) / 2 + 5;
  return (
    <g className={`bx bx-${kind}`}>
      <rect x={x} y={y} width={w} height={h} rx="8" />
      <text x={x + w / 2} y={top} className="bx-t">
        {title}
      </text>
      {lines.map((line, i) => (
        <text x={x + w / 2} y={top + 17 + i * 16} className="bx-s" key={line}>
          {line}
        </text>
      ))}
    </g>
  );
}

function Link({ d, both, dashed }: { d: string; both?: boolean; dashed?: boolean }) {
  return (
    <path
      d={d}
      className={dashed ? "ln ln-dash" : "ln"}
      markerEnd="url(#arch-head)"
      markerStart={both ? "url(#arch-head)" : undefined}
    />
  );
}

function Note({ x, y, anchor = "middle", children }: { x: number; y: number; anchor?: "start" | "middle" | "end"; children: string }) {
  return (
    <text x={x} y={y} className="nt" textAnchor={anchor}>
      {children}
    </text>
  );
}

export function SystemDiagram() {
  return (
    <Svg
      width={1000}
      height={670}
      label="Browsers reach Caddy, which routes pages to Next.js and the API to FastAPI. FastAPI talks to Gnani, OpenAI and MongoDB. A worker grades interviews using OpenAI and MongoDB."
    >
      <rect x="10" y="135" width="700" height="425" rx="14" className="zone" />
      <Note x={26} y={550} anchor="start">ONE DOCKER CONTAINER · RENDER, SINGAPORE</Note>

      <Box x={70} y={14} w={250} h={66} title="Candidate browser" lines={["mic, speaker, captions"]} />
      <Box x={400} y={14} w={250} h={66} title="Recruiter browser" lines={["roles, links, reports"]} />
      <Box x={170} y={165} w={380} h={60} title="Caddy" lines={["one origin; TLS ends at the host"]} />
      <Box x={30} y={300} w={180} h={100} title="Next.js 16" lines={["React 19 pages", "no provider keys"]} />

      <rect x="240" y="276" width="450" height="154" rx="10" className="group" />
      <Note x={254} y={300} anchor="start">FASTAPI · PYTHON 3.12</Note>
      <Box x={254} y={320} w={122} h={94} title="HTTP API" lines={["auth, roles,", "reports"]} kind="core" />
      <Box x={388} y={320} w={154} h={94} title="Voice gateway" lines={["WebSocket,", "turn loop"]} kind="core" />
      <Box x={554} y={320} w={122} h={94} title="Interviewer" lines={["LangGraph"]} kind="core" />

      <Box x={470} y={458} w={210} h={72} title="Worker" lines={["grading, expiry, deletion"]} kind="core" />

      <Box x={790} y={215} w={200} h={84} title="Gnani" lines={["streaming STT", "streaming TTS"]} kind="ext" />
      <Box x={790} y={350} w={200} h={94} title="OpenAI" lines={["next-step decision", "grading + verification"]} kind="ext" />
      <Box x={250} y={590} w={320} h={70} title="MongoDB Atlas" lines={["replica set, transactions"]} kind="store" />

      <Link d="M195 80 L280 163" both />
      <Note x={222} y={116} anchor="end">HTTPS + WebSocket</Note>
      <Link d="M525 80 L440 163" both />
      <Note x={498} y={116} anchor="start">HTTPS</Note>
      <Link d="M220 225 L125 298" />
      <Note x={158} y={258} anchor="end">pages</Note>
      <Link d="M340 225 L320 274" />
      <Note x={322} y={252} anchor="end">/api/v1</Note>
      <Link d="M465 318 L465 250 L788 250" both />
      <Note x={626} y={242}>audio and text</Note>
      <Link d="M678 372 L788 385" />
      <Note x={735} y={368}>decide</Note>
      <Link d="M682 494 L745 494 L745 420 L788 420" />
      <Note x={752} y={512}>grade</Note>
      <Link d="M370 430 L370 588" both />
      <Note x={382} y={450} anchor="start">save first</Note>
      <Link d="M520 530 L520 588" both />
      <Note x={532} y={577} anchor="start">claim jobs</Note>
    </Svg>
  );
}

export function AgentDiagram() {
  return (
    <Svg
      width={1000}
      height={326}
      label="The interviewer graph runs restore, control, analyze, budget, validate and commit. Control can skip the model, and validate falls back to approved wording."
    >
      <Box x={4} y={120} w={92} h={60} title="Trigger" kind="ext" />
      <Box x={124} y={120} w={118} h={60} title="restore" lines={["saved state"]} />
      <Box x={270} y={120} w={118} h={60} title="control" lines={["rules only"]} />
      <Box x={416} y={120} w={118} h={60} title="analyze" lines={["model call"]} kind="core" />
      <Box x={562} y={120} w={118} h={60} title="budget" lines={["server clock"]} />
      <Box x={708} y={120} w={118} h={60} title="validate" lines={["code checks"]} />
      <Box x={866} y={120} w={130} h={60} title="commit" lines={["save, then speak"]} kind="store" />
      <Link d="M96 150 L122 150" />
      <Link d="M242 150 L268 150" />
      <Link d="M388 150 L414 150" />
      <Link d="M534 150 L560 150" />
      <Link d="M680 150 L706 150" />
      <Link d="M826 150 L864 150" />

      <Link d="M329 120 L329 45 L931 45 L931 118" dashed />
      <Note x={630} y={34}>button, time limit or manipulation: no model call</Note>
      <Link d="M329 180 L329 235 L621 235 L621 182" dashed />
      <Note x={475} y={255}>time is short: the model cannot change the next step</Note>
      <Box x={690} y={235} w={240} h={64} title="Fallback" lines={["approved probe or next topic"]} kind="ext" />
      <Link d="M767 180 L767 233" dashed />
      <Link d="M900 235 L900 182" dashed />
      <Note x={810} y={319}>rejected, timed out or failed</Note>
    </Svg>
  );
}

export function DataDiagram() {
  return (
    <Svg
      width={1000}
      height={330}
      label="A role has invitations; an invitation creates one attempt; an attempt has turns, events and a report; a report has decisions."
    >
      <Box x={10} y={20} w={170} h={62} title="recruiters" lines={["Argon2id hash"]} kind="data" />
      <Box x={240} y={20} w={170} h={62} title="sessions" lines={["token digest, TTL"]} kind="data" />
      <Link d="M180 51 L238 51" />

      <Box x={10} y={140} w={170} h={66} title="roles" lines={["immutable rubric"]} kind="data" />
      <Box x={240} y={140} w={170} h={66} title="invitations" lines={["secret digest"]} kind="data" />
      <Box x={470} y={130} w={190} h={86} title="attempts" lines={["consent, lease,", "deadline, job"]} kind="store" />
      <Link d="M180 173 L238 173" />
      <Link d="M410 173 L468 173" />

      <Box x={760} y={20} w={230} h={62} title="turns" lines={["transcript, never audio"]} kind="data" />
      <Box x={760} y={105} w={230} h={62} title="events" lines={["ordered log + timings"]} kind="data" />
      <Box x={760} y={190} w={100} h={62} title="reports" lines={["evidence"]} kind="data" />
      <Box x={890} y={190} w={100} h={62} title="decisions" lines={["history"]} kind="data" />
      <Link d="M660 150 L710 150 L710 51 L758 51" />
      <Link d="M660 165 L720 165 L720 136 L758 136" />
      <Link d="M660 195 L710 195 L710 221 L758 221" />
      <Link d="M860 221 L888 221" />

      <Note x={10} y={260} anchor="start">CROSS-CUTTING</Note>
      <Box x={10} y={270} w={220} h={52} title="capacity" lines={["seats, daily limit"]} kind="data" />
      <Box x={254} y={270} w={220} h={52} title="request_keys" lines={["safe retries"]} kind="data" />
      <Box x={498} y={270} w={220} h={52} title="audit" lines={["publish, decide, delete"]} kind="data" />
      <Box x={742} y={270} w={248} h={52} title="schema_versions" lines={["bootstrap record"]} kind="data" />
    </Svg>
  );
}

export type Lane = 0 | 1 | 2 | 3 | 4;
export type Message = { from: Lane; to: Lane; text: string; mark?: "cut" };

export function Sequence({ lanes, messages }: { lanes: string[]; messages: Message[] }) {
  return (
    <div className="seq">
      <div className="seq-row seq-head">
        {lanes.map((lane) => (
          <b key={lane}>{lane}</b>
        ))}
      </div>
      <ol className="plain">
        {messages.map(({ from, to, text, mark }, i) => {
          const left = Math.min(from, to);
          const span = Math.abs(to - from) + 1;
          const way = from === to ? "self" : from < to ? "right" : "left";
          return (
            <li className="seq-row" key={text}>
              <div
                className={`seq-msg ${way} ${mark ?? ""}`}
                style={{ gridColumn: `${left + 1} / span ${span}` }}
              >
                <span>
                  <i>{i + 1}</i>
                  {text}
                  <span className="sr">
                    , {lanes[from]}
                    {from !== to && ` to ${lanes[to]}`}
                  </span>
                </span>
                {from !== to && <div className="seq-line" style={{ marginInline: `${50 / span}%` }} aria-hidden="true" />}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export function Flow({ steps }: { steps: [name: string, text: string][] }) {
  return (
    <ol className="plain flow">
      {steps.map(([name, text], i) => (
        <li key={name}>
          <i aria-hidden="true">{i + 1}</i>
          <b>{name}</b>
          <span>{text}</span>
        </li>
      ))}
    </ol>
  );
}

export function Timeline({ spans }: { spans: [name: string, where: string, start: number, width: number][] }) {
  return (
    <div className="tl">
      <div className="tl-row tl-scale" aria-hidden="true">
        <span />
        <div>
          <span>candidate stops speaking</span>
          <span>reply is heard</span>
        </div>
      </div>
      <ul className="plain">
        {spans.map(([name, where, start, width]) => (
          <li className="tl-row" key={name}>
            <span>
              <b>{name}</b>
              <small>{where}</small>
            </span>
            <div aria-hidden="true">
              <i style={{ marginLeft: `${start}%`, width: `${width}%` }} />
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Stack({ title, nodes, dashed }: { title: ReactNode; nodes: [name: string, text: string][]; dashed?: boolean }) {
  return (
    <div className={dashed ? "stk stk-plan" : "stk"}>
      <h3 className="h3">{title}</h3>
      <ol className="plain">
        {nodes.map(([name, text]) => (
          <li key={name}>
            <b>{name}</b>
            <span>{text}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}
