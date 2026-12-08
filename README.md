<div align="center">

<img src="public/logodesign.png" alt="PlanProof" width="520" />

# PlanProof

**An agent that checks an engineering plan against the code it would change, and refuses to treat the model's word as evidence.**

[![CI](https://github.com/NikhilRaikwar/PlanProof/actions/workflows/ci.yml/badge.svg)](https://github.com/NikhilRaikwar/PlanProof/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-16-black?logo=next.js)](https://nextjs.org/)

[Live deploy](DEPLOY.md) · [How a run works](#how-a-run-works) · [Evaluations](#evaluations) · [Quickstart](#quickstart)

</div>

PlanProof takes a change request and a candidate implementation plan, splits proposed edits from claims about the current code, and checks those claims against an immutable snapshot. The model may suggest what to look at. Deterministic tools and a gate decide what is true. The revised plan is advisory and has to cite server-issued evidence.

The previous Google Cloud deployment is offline. The reason, and the click-by-click free deploy (Vercel + Render + Atlas), is in [DEPLOY.md](DEPLOY.md).

![Verification run](docs/screenshots/verification-run.png)

## Architecture

```mermaid
flowchart LR
  Browser[Browser on Vercel]
  API[FastAPI on Render]
  Mongo[(MongoDB Atlas M0)]
  Tools[Snapshot tools]
  Models[Gemini, Groq, or OpenRouter free]
  Replay[Recorded demo claims]

  Browser -->|HTTPS, bearer session| API
  API --> Mongo
  API -->|inline worker, same process| Tools
  API --> Models
  Models -.->|missing key or provider failure| Replay
  Replay --> Tools
```

The free runtime does not use Cloud Tasks, Redis, or a second worker service. `PLANPROOF_EXECUTION_MODE=inline` schedules the same job the Cloud Tasks endpoint runs. Cloud Tasks is still in the tree for the old GCP path. Production boots without it when the mode is `inline`.

## How a run works

1. **Snapshot.** A public repo, a GitHub App install, or the bundled `payments-platform` fixture is copied into Mongo as files plus symbols. Python symbols come from `ast.parse`. TypeScript symbols come from a regex scan, not a compiler.
2. **Claims.** The model returns a JSON list of obligations with a semantic role: current-state assumption, existing dependency, proposed action, constraint, or human decision. Proposed actions are kept for the revised plan and are not "verified" as if they already exist in the repo.
3. **Tools.** The server authorizes `list_files`, `search_code_lexical`, `read_file_range`, `find_symbol`, `find_references`, and path membership. Evidence rows store the snapshot id, tool run id, path, line range, and SHA-256 of the file. A mismatched hash is dropped.
4. **Gate.** Statuses are `VERIFIED`, `DISPROVED`, `INCONCLUSIVE`, or `HUMAN_REQUIRED`. The run ends `COMPLETE`, `BLOCKED`, `INCONCLUSIVE`, `HUMAN_WAIT` / `HUMAN_DECISION_REQUIRED`, or `FAILED`. A human answer does not erase a code contradiction.
5. **Revised plan.** An advisory plan is synthesized from authorized facts. If the model call fails, the gate result still stands.

Budgets are hard: default 3 model calls and 20 tool calls per run. A missing or exhausted provider fails the run instead of inventing a verification. The one exception is the bundled payments demo: if `PLANPROOF_DEMO_MODE=true` and the plan text is the shipped demo, a recorded claim list is used and the tools still run on the fixture. The trace says `demo-replay`. That is not a benchmark score.

Deep dives: [architecture](docs/ARCHITECTURE.md), [security](docs/SECURITY.md), [evaluation harness](docs/EVALUATIONS.md), [historical GCP notes](docs/DEPLOYMENT_GCP.md).

## Evaluations

Case definitions live in [`evals/cases/v1`](evals/cases/v1). There are **27** versioned cases (schema, API contracts, dependencies, idempotency, prompt injection, provider failure, human escalation, budgets). The loader checks structure and unique ids. Runtime code does not import the expected answers.

The harness scores only an observed `CaseResult` file. It can report critical-assumption recall, status accuracy, evidence provenance, escalation rate, and tool success. If you do not pass observed results, it does not emit those rates. The regression comparator returns `PASS`, `REGRESSION`, or `INSUFFICIENT_DATA`.

This repo does **not** contain an observed full-suite report. A unit test that feeds a perfect result only checks the scorer. Treat older README lines that said "100% status accuracy" as withdrawn. CI runs the harness tests and the 27-case load. It does not call a paid model.

One historical production run is recorded in [docs/production-readiness.md](docs/production-readiness.md): run `375a0873-1fd5-4172-a025-19510cc03d6a` on `NikhilRaikwar/Aelix` finished `INCONCLUSIVE` on 24 September 2026. That is one run, not a suite score.

## Tech stack

| Layer | Choice |
| :--- | :--- |
| UI | Next.js 16, React 19, Tailwind 4 |
| API | Python 3.12, FastAPI, Pydantic v2, uv |
| Orchestration | LangGraph state machine in `apps/api/app/workflow/engine.py` |
| State | MongoDB (Atlas M0 in the free deploy) |
| Models | OpenRouter `google/gemini-2.5-flash`, then AIMLAPI `gpt-4o-mini`. Optional Gemini and Groq keys. 7-day response cache. |
| Tests | pytest, Ruff, Playwright |

## Quickstart

Requirements: Node 22, Python 3.11–3.13, [uv](https://docs.astral.sh/uv/), MongoDB on `localhost:27017` or Docker.

```bash
git clone https://github.com/NikhilRaikwar/PlanProof.git
cd PlanProof
cp .env.example .env
# Put a 32+ character SESSION_SECRET in .env. Model keys can stay empty.
```

```bash
docker compose up --build
```

Or two terminals, with Mongo already running:

```bash
cd apps/api
uv sync --all-groups
export MONGODB_URI=mongodb://127.0.0.1:27017 PLANPROOF_DEMO_MODE=true
export PLANPROOF_EXECUTION_MODE=inline SESSION_SECRET=local-dev-session-secret-32chars
uv run uvicorn app.main:app --reload --port 8000
```

```bash
npm ci
npm run dev
```

Open `http://localhost:3000` and choose **Try the bundled demo**.

### Tests

```bash
npm run secret:scan
npm run typecheck
npm run build
npm run test:ui

cd apps/api
uv run ruff check app tests
uv run pytest -q
```

`pytest -m integration` talks to a real MongoDB and is not part of CI.

## Deploy

[DEPLOY.md](DEPLOY.md) is the runbook: Atlas M0, the Render blueprint button, the Vercel button, and the three env vars you have to paste (`MONGODB_URI`, `SESSION_SECRET`, `PLANPROOF_WEB_ORIGINS`, plus `NEXT_PUBLIC_PLANPROOF_API_URL` on Vercel).

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/NikhilRaikwar/PlanProof)
[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https://github.com/NikhilRaikwar/PlanProof&env=NEXT_PUBLIC_PLANPROOF_API_URL&envDescription=Render%20API%20origin%2C%20no%20trailing%20slash&project-name=planproof&repository-name=planproof)

## Where to look

| Piece | Path |
| :--- | :--- |
| API app | `apps/api/app/main.py` |
| Gate and tool loop | `apps/api/app/workflow/engine.py` |
| Model chain, cache, demo replay | `apps/api/app/services/models.py` |
| Inline worker | `apps/api/app/services/inline_executor.py` |
| Demo session | `apps/api/app/api/demo.py` |
| Recorded demo claims | `apps/api/app/demo/catalog.py` |
| Fixture repo | `demo-repos/payments-platform` |
| Cases | `evals/cases/v1` |
| UI | `app/page.tsx`, `app/workspace` |

## Roadmap

- Tree-sitter or LSP symbol graphs. TS/JS is regex today, and reference search is marked `PARTIAL_LEXICAL`.
- A checked-in observed eval report, produced by a run against the 27 cases, with the gate compared to a baseline.
- Sandboxed test execution. PlanProof does not run repo tests or build scripts.
- More than one tenant's worth of quota. The defaults are a public demo: 3 runs per account per day.

## License

[MIT](LICENSE). Built by [Nikhil Raikwar](https://github.com/NikhilRaikwar).
