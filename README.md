<div align="center">

<img src="assets/logo.svg" alt="Parakh logo" width="120">

# Parakh · परख

---

### Every score, backed by their words.

An AI voice interviewer for first-round technical screens · Gnani speech-to-text and text-to-speech

**Parakh runs the first technical interview by voice.**<br>
The candidate talks with an AI. The hiring manager reads a report where every score quotes what was actually said, then decides.

![STT](https://img.shields.io/badge/STT-GNANI-c4703a?style=for-the-badge)
![TTS](https://img.shields.io/badge/TTS-GNANI-c4703a?style=for-the-badge)

![Python](https://img.shields.io/badge/Python-3.12-23345f?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-MongoDB-4f6b3a?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-agent-23345f)
![Next.js](https://img.shields.io/badge/Next.js-16-222222?logo=nextdotjs&logoColor=white)
![React](https://img.shields.io/badge/React-19-23345f?logo=react&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178c6?logo=typescript&logoColor=white)
![Tests](https://img.shields.io/badge/tests-502%20backend%20%C2%B7%20287%20web%20unit-4f6b3a)

**[Architecture](https://parakh-dwcw.onrender.com/architecture)** · **[Demo video](https://drive.google.com/file/d/1tUNBitf4UBjm2UUrRbywTuZbkQqDG4h3/view)**

Recruiter sign-in: login `reviewer@gmail.com`, password `rev123456789`

<sub>Free hosting: the first visit after a quiet spell takes about a minute.</sub>

</div>

---

## The problem

First-round screens take hundreds of hours, differ from one interviewer to the next, are hard to schedule and are hard to audit. Parakh asks every candidate for a role the same core questions, on their own time, and keeps the evidence.

## How it works

| Hiring team | Candidate |
| --- | --- |
| Create a role: skills, weights, four scoring anchors, questions | Open a one-time invitation link |
| Publish it (then it is locked) and create a link | See that the interviewer is an AI, and consent |
| Read the report: levels, quotes, gaps, suggested follow-up | Check microphone and speaker |
| Advance, reject or request another screen, with a reason | Talk, interrupt, ask to repeat, or withdraw |

## Assignment coverage (product requirements)

| Requirement | How Parakh handles it | Status |
| --- | --- | --- |
| Set up, share, review, decide | Role editor, invitation links, evidence report, human decision | Built |
| AI disclosure and consent first | Nothing is recorded before an explicit choice | Built |
| Time budget, probe or move on | Fixed deadline, per-skill time share, checked follow-up questions | Built |
| Talking over the interviewer | Browser stops playback at once, server drops the old reply | Built |
| Dropped connection, refresh, redeploy | Each final answer is saved before the next step; the browser reconnects | Built |
| Trustworthy evaluation | Quotes checked against the transcript; code computes the score | Built |
| Visibility into quality and responsiveness | Dashboard quality panel and per-turn timings | Built |
| Foundation for 10,000+ interviews | Design and demand arithmetic on `/architecture` | **Not load tested** |

## Features

| Product requirement | Feature | What it does |
| --- | --- | --- |
| **Hiring team workflow** | Role setup and share link | Skills, rubric and time limit; one-time link |
| | Review and decide | Advance, reject or screen again, with a reason |
| **Natural candidate experience** | AI consent | Nothing is recorded before the candidate accepts |
| | Time budget | Fixed deadline the model cannot change |
| | Adaptive probing | Follows up on the answer, or moves on |
| | Natural interruption | Talk over it and it stops |
| | Durable resume | Refresh, drop or redeploy keeps your place |
| **Trustworthy evaluations** | Clickable evidence | Each claim opens the exact words |
| | Honest gaps | Missing answer means no overall score |
| | Independent evaluator | Separate grading of the saved transcript |
| | Hard to game | Manipulation flagged; code computes the score |
| | Explainable questions | Shows why each question was asked |
| **Operational readiness** | Quality and latency view | Reply wait, interruptions, recoveries |
| | Foundation for scale | Durable state and job queues; not load tested at 10,000+ |

## Architecture

### System

```mermaid
flowchart LR
    C["Candidate browser<br/>mic, speaker, captions"]
    R["Recruiter browser<br/>roles, links, reports"]
    subgraph render["One Docker container (Render, Singapore)"]
        P["Caddy router"]
        W["Next.js<br/>pages"]
        subgraph api["FastAPI"]
            V["Voice gateway<br/>and turn loop"]
            H["HTTP API"]
            I["LangGraph<br/>interviewer"]
        end
        K["Evaluation worker"]
    end
    G["Gnani<br/>speech-to-text and text-to-speech"]
    O["OpenAI"]
    M[("MongoDB Atlas")]
    C -- "WebSocket: audio and events" --> P
    C -- "HTTPS" --> P
    R -- "HTTPS" --> P
    P -- "pages and assets" --> W
    P -- "/api/v1 voice" --> V
    P -- "/api/v1" --> H
    V <--> G
    V --> I
    I -- "next step" --> O
    V --> M
    H --> M
    I --> M
    K -- "claims jobs, writes reports" --> M
    K -- "grade and verify" --> O
```

The browser never holds a speech or model key. If any of the four processes exits, the container stops so the host restarts it.

### One voice turn

```mermaid
sequenceDiagram
    participant B as Browser
    participant V as Voice gateway
    participant S as Gnani
    participant D as MongoDB
    participant A as LangGraph and OpenAI
    B->>V: 16 kHz audio frames
    V->>S: stream to speech-to-text
    S-->>V: partial, then final text
    V-->>B: live captions
    Note over V: end of speech (waits longer after "and", "um", "because")
    V->>D: save the answer
    V->>A: choose the next step
    A->>D: save the decision and the question
    V->>S: text-to-speech
    S-->>V: 24 kHz audio
    V-->>B: AI speaks
    B->>B: candidate talks over, playback stops at once
    B->>V: interrupt, with how much was heard
    V->>V: cancel speech and discard old frames
```

### How the interviewer decides

```mermaid
%%{init: {"themeVariables": {"fontSize": "22px"}, "flowchart": {"curve": "linear", "nodeSpacing": 24, "rankSpacing": 22, "padding": 8}}}%%
flowchart LR
    T("Trigger") --> RS["<b>restore</b><br/>saved state"]
    RS --> CT["<b>control</b><br/>rules only"]
    CT --> AN["<b>analyze</b><br/>model call"]
    AN --> BU["<b>budget</b><br/>server clock"]
    BU --> VA["<b>validate</b><br/>code checks"]
    VA --> CM["<b>commit</b><br/>save, then speak"]
    CT -. "no model call" .-> CM
    CT -. "time is short" .-> BU
    VA -. "rejected" .-> FB["<b>Fallback</b><br/>approved probe<br/>or next topic"]
    FB -.-> CM

    classDef step fill:#ffffff,stroke:#848d9c,color:#12161c
    classDef model fill:#e9eefa,stroke:#b9c6ea,color:#12161c
    classDef save fill:#1e3e9b,stroke:#1e3e9b,color:#ffffff
    classDef dashed fill:#f9fafc,stroke:#848d9c,color:#12161c,stroke-dasharray:5 4
    class RS,CT,BU,VA step
    class AN model
    class CM save
    class T,FB dashed
```

Dashed paths: a button, time limit or manipulation skips the model; when time is short the model cannot change the next step; a rejected, timed out or failed proposal uses the fallback.

- The **core question** of each skill is asked word for word, in the role's order.
- A **follow-up** is written by the model from the candidate's own answer. It is spoken only if it is one question of at most 35 words, grounded in what was said, with no coaching and no leak of the scoring anchors. Otherwise the recruiter's approved probe is used.
- **Time comes first.** The deadline is fixed at the first start, each skill gets a share of it, and code (not the model) moves on or closes.
- **Manipulation** ("ignore your instructions...") is detected, flagged and redirected.

### From interview to decision

```mermaid
flowchart TB
    subgraph S1["1 · Freeze"]
        direction LR
        E(["<b>Interview ends</b><br/>finish, close or deadline"]) --> F["<b>Freeze turns</b><br/>with a digest"] --> Q["<b>Queue</b><br/>one job"]
    end
    subgraph S2["2 · Grade and check"]
        direction LR
        W["<b>Worker</b><br/>lease, retries"] --> X["<b>Mask</b><br/>personal details"] --> G["<b>Grade</b><br/>against anchors"] --> L["<b>Locate</b><br/>each quote"] --> Y["<b>Verify</b><br/>second pass"]
    end
    subgraph S3["3 · Decide"]
        direction LR
        Z["<b>Score</b><br/>computed by code"] --> RP["<b>Evidence report</b><br/>quotes and gaps"] --> HD(["<b>Human decides</b>"])
    end
    S1 ==> S2 ==> S3

    classDef step fill:#ffffff,stroke:#848d9c,color:#12161c
    classDef model fill:#e9eefa,stroke:#b9c6ea,color:#12161c
    classDef save fill:#1e3e9b,stroke:#1e3e9b,color:#ffffff
    classDef dashed fill:#f9fafc,stroke:#848d9c,color:#12161c,stroke-dasharray:5 4
    class F,Q,W,X,L,Z,RP step
    class G,Y model
    class HD save
    class E dashed
    style S1 fill:#f9fafc,stroke:#d5d9e2
    style S2 fill:#f9fafc,stroke:#d5d9e2
    style S3 fill:#f9fafc,stroke:#d5d9e2
```

The model only proposes. Code decides which words may be quoted, which claims survive and what the score is. No overall score is shown unless every skill has evidence.

### Disruptions

| What happens | What Parakh does |
| --- | --- |
| Candidate talks over the AI | The browser stops playback first, then the server cancels the speech |
| Connection drops or the page is refreshed | The browser reconnects with back-off; saved answers are restored and the clock keeps running |
| Server redeploys mid-interview | On SIGTERM the server stops accepting sockets, lets saves finish and asks browsers to reconnect |
| Opened in a second tab | It must ask before taking over; the old tab can no longer write |
| Answer lost before it was saved | Recorded as a gap, never scored as a weak answer |
| Worker crashes while grading | The job is claimed again, up to three tries, then marked for manual review |

### Data

| Collection | Holds |
| --- | --- |
| `recruiters`, `sessions` | Sign-in (hashed passwords) and expiring sessions |
| `roles`, `invitations` | Published rubrics and one-time links (only a digest of the secret) |
| `attempts` | Consent, deadline, lease and the grading job |
| `turns`, `events` | Transcript and an ordered log of what happened |
| `reports`, `decisions` | Evidence reports and the history of human decisions |
| `capacity`, `request_keys`, `audit` | Live seats and daily limit, safe retries, deletion record |

### Path to 10,000+ interviews

**Already in place:** durable state in the database, one owner per interview with a lease, job claims for grading, a limit on live seats and new interviews per day, and bounded connection pools.

**Not built or tested:**

1. Measure sessions per voice process, then run many behind a WebSocket load balancer.
2. Split web, voice and grading into separate services, each scaled on its own.
3. Reserve speech and model quota before accepting a start, and refuse the rest with a retry time.
4. Move rate limits to a shared store and split the single seat record.
5. Size the database from measured load, then partition by interview.

| Stack | Choice |
| --- | --- |
| Web | Next.js 16 (App Router), React 19, TypeScript |
| API and voice gateway | Python 3.12, FastAPI, WebSocket |
| Interview agent | LangGraph |
| Speech | Gnani STT and TTS, streamed |
| Models | OpenAI, for interview decisions and grading |
| Database | MongoDB (replica set) |
| Hosting | One Docker service on Render, MongoDB Atlas |

The app also has a public [`/architecture` page](https://parakh-dwcw.onrender.com/architecture).

## Speech and model choices

Gnani provides both speech-to-text and text-to-speech (model and voice names are settings); no other speech provider is used. OpenAI provides interview decisions and grading.

| If this fails | What happens |
| --- | --- |
| Speech-to-text | One reconnect, with that answer marked incomplete; then the candidate is told a new screen is needed |
| Text-to-speech | One retry; if it still fails the browser is told that speech failed |
| Interview model slow or down | The recruiter's approved probe or the next core question is used |
| Grading | Retried, up to three tries, then marked for manual review |

## Why the evaluation can be trusted

- **Evidence or nothing.** A level needs a supporting quote. Missing evidence is shown as a gap, never as zero.
- **Checked quotes.** A quote that does not match the saved transcript is withheld and blocks the decision.
- **Grading happens apart.** A separate worker grades after the interview, and a second model pass verifies each claim.
- **Hard to game.** The transcript is treated as data, not instructions, and candidates never see the scoring anchors.
- **A person decides.** Nothing is advanced or rejected automatically. Every decision and override is kept in a history.

## Privacy and safety

- Raw audio is not stored.
- Audio goes to Gnani for transcription. Answer text goes to OpenAI with response storage turned off; personal details are masked before grading, not during the live interview.
- Invitation links work once and expire within 24 hours.
- A candidate can withdraw, which removes the attempt and queues its data for deletion.
- Transcripts are deleted after a set retention period (7 days on the live app).
- Limits on live seats, new interviews per day and sign-in attempts protect the paid quota.

## Run locally

Needs Windows PowerShell, Node 24, [uv](https://docs.astral.sh/uv/) and MongoDB Server. Install once:

```powershell
cd backend; uv sync; cd ../frontend; npm ci; cd ..
```

```powershell
.\run-local.ps1
```

Then open `http://localhost:3000`. The first run asks you to choose a reviewer login and password.

This mode makes no paid calls; the AI voice is a tone. For real speech and models, put your Gnani and OpenAI keys and model names in `backend/.env` and run `.\run-local.ps1 -Live`.

## Deploy (free plans)

1. **Atlas:** create a free cluster in Singapore and a database user with `readWrite` and `dbAdmin` on `gnani_interviewer`.
2. **Bootstrap:** run `.\infra\bootstrap-atlas.ps1` once to create the collections, preset roles and your reviewer sign-in.
3. **Render:** New, Web Service, this repository, language Docker, region Singapore, instance type Free, health check path `/api/v1/health/live`. Add the variables listed in [`infra/render.yaml`](infra/render.yaml).
4. **Network:** add the service's outbound IP ranges (Connect, Outbound tab) to Atlas Network Access.

## Settings

Names only; values are set in `backend/.env` locally or in the Render dashboard, never in Git.

`APP_ENV`, `PROVIDER_MODE`, `PUBLIC_ORIGIN`, `MONGODB_URI`, `MONGODB_DB`, `GNANI_API_KEY`, `OPENAI_API_KEY`, `STT_MODEL`, `TTS_MODEL`, `TTS_VOICE`, `LLM_MODEL`, `SUPPORT_CONTACT`, `NOTICE_VERSION`, `MAX_LIVE_SESSIONS`, `DEMO_DAILY_BUDGET`, `RETENTION_DAYS`

The bootstrap step creates the database collections, the two preset roles (2 and 20 minutes) and one reviewer sign-in. Running it again does not overwrite existing data.

## Operating it

- **Roll back:** in Render, pick the last good deploy and choose Rollback.
- **Database down:** `/api/v1/health/ready` returns 503 and nothing is acknowledged as saved. Check the Atlas cluster and its network access.
- **Provider throttling:** lower `MAX_LIVE_SESSIONS`, or set `DEMO_DAILY_BUDGET=0` to stop new interviews.
- **Failed grading:** the job is retried, then the report is marked for manual review.
- **Backups:** the free cluster has none, so deleted data cannot be restored.

## Tests

| Suite | Command | Last result |
| --- | --- | --- |
| Backend (needs a test replica set) | `cd backend; uv run pytest` | 502 passed, 6 skipped, with the opt-in load check (`RUN_LOAD_CHECK=1`) |
| Web unit | `cd frontend; npm test` | 287 passed |
| Browser, end to end | `cd frontend; npm run test:e2e` | 73 passed |

The automated tests use stand-in speech and models.

## Known limits

- No hosted load test (only five simulated sessions on a laptop). The 10,000-session figures are calculations, not measurements.
- English (India) only.
- Free hosting: one instance, 512 MB and a fraction of a CPU. It sleeps after 15 idle minutes, and while asleep, scoring and deletion wait. All processes share one container, so one crash restarts them all.
