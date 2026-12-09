<div align="center">

<img src="public/logodesign.png" alt="PlanProof" width="520" />

# PlanProof

**An agent that checks an engineering plan against the code it would change, and refuses to treat the model's word as evidence.**

[![CI](https://github.com/NikhilRaikwar/PlanProof/actions/workflows/ci.yml/badge.svg)](https://github.com/NikhilRaikwar/PlanProof/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

</div>

A change request and a candidate plan go in. PlanProof splits proposed edits from claims about the current code, checks those claims against an immutable snapshot, and will not mark a claim true without a server-issued evidence record. The model may suggest what to look at. The tools and the gate decide what is true.

The hosted Google Cloud deployment is offline. Local run is `make setup && make up`. The free hosted path is [DEPLOY.md](DEPLOY.md). There is no production URL in this README.

## Results

Replay run, seed 0, no model key. 111 cases, 281 claims, taken from merged pull requests in 12 public MIT, Apache-2.0, and BSD repositories. The parent commit is the snapshot. Gold labels come from the diff, not from a model judge. Source of every number: [`evals/reports/eval-report.json`](evals/reports/eval-report.json).

```bash
make eval
```

| System | How it ran | Precision | Recall | Exact status | Unsupported-verdict rate |
| :--- | :--- | ---: | ---: | ---: | ---: |
| PlanProof gate | Replay extractor, real graph and evidence hashes | 1.000 (259/259) | 1.000 (259/259) | 0.943 (265/281) | 0.000 (0/265) |
| Ungated lexical | Reads the snapshot, no evidence record | 1.000 (259/259) | 1.000 (259/259) | 1.000 (281/281) | 1.000 |
| Always verified | No tools | 0.922 (259/281) | 1.000 | 0.922 (259/281) | 1.000 |
| Plain LLM | Not run | — | — | — | — |
| LLM with tools, no gate | Not run | — | — | — | — |

Replay host latency for the gate, ingest plus the graph: p50 10 ms, p95 16 ms. That clock is in the report and is not a CI gate. Replay does not bill a provider, so there is no cost figure. Three model-gateway calls are counted per case (extraction, investigation planning, revision). The last two are fixed empty JSON.

The 16 exact-status misses are symbol-absence claims. The identifier is not in the parent file. The gate returns `INCONCLUSIVE` instead of proving the negative. Path absence is `DISPROVED` with a manifest record. The lexical baseline answers those 16 as `DISPROVED` and has no evidence, which is why its exact status is higher and its unsupported-verdict rate is 1.

The plain LLM and the tool-using LLM are implemented. This environment has no provider key and no recorded completion cache, so those rows stay `not_run`. Details, including two gate bugs this suite exposed and the fixes, are in [docs/FAILURE_ANALYSIS.md](docs/FAILURE_ANALYSIS.md). The metric definitions are in [docs/EVALUATIONS.md](docs/EVALUATIONS.md).

## Architecture

```mermaid
flowchart TD
  Plan[Change request and candidate plan]
  Extract[Obligation extraction]
  Models[Provider chain]
  Replay[Replay extractor]
  Snap[Immutable snapshot]
  Index[Python ast and tree-sitter]
  Tools[Snapshot tools]
  Gate[Evidence gate]
  Revised[Advisory revised plan]

  Plan --> Extract
  Extract --> Models
  Extract --> Replay
  Models -->|keys present| Extract
  Replay -->|no key, or demo plan| Extract
  Snap --> Index
  Index --> Tools
  Extract --> Gate
  Tools --> Gate
  Gate --> Revised
```

The browser talks to a FastAPI process. `PLANPROOF_EXECUTION_MODE=inline` runs the LangGraph workflow in that process. MongoDB holds snapshots, tool runs, and evidence. The eval command uses the same workflow class and an in-memory store so CI does not need Atlas.

Default provider order, skipping any key that is empty: OpenRouter, AIMLAPI, Gemini, Groq, OpenAI, Anthropic. `PLANPROOF_PROVIDER_CHAIN=anthropic,openai` swaps Claude and OpenAI to the front. Anthropic uses the Messages API. The others use the OpenAI chat API. A failed provider is retried on 408, 429, and 5xx, then the next provider is tried. If every provider fails and the bundled payments plan is in demo mode, a recorded claim list is used and the tools still run. Any other missing provider fails the run.

## How a run works

1. **Snapshot.** A public repo, a GitHub App install, or the bundled payments fixture is copied. Python symbols come from `ast`. JavaScript and TypeScript symbols come from tree-sitter, with a regex fallback if a file does not parse.
2. **Claims.** The model returns obligations with a role: current-state assumption, existing dependency, proposed action, constraint, or human decision. Proposed actions are kept for the revised plan and are not verified as if they already exist.
3. **Tools.** `list_files`, `search_code_lexical`, `read_file_range`, `find_symbol`, `find_references`, and path membership. Evidence stores the snapshot id, tool run id, path, line range, and SHA-256. A mismatched hash is dropped.
4. **Gate.** Statuses are `VERIFIED`, `DISPROVED`, `INCONCLUSIVE`, or `HUMAN_REQUIRED`. A human answer does not erase a code contradiction.
5. **Revised plan.** Advisory, and it has to cite server-issued evidence. If that model call fails, the gate result still stands.

Budgets default to 3 model calls and 20 tool calls. The trace for the bundled demo says `demo-replay`. That is not the table above.

## Design decisions

- **The gate is the product, the model is a proposer.** Verdicts require a tool run and a content hash. That is why unsupported-verdict rate is a headline metric and why the lexical baseline, which is accurate on this structural set, still scores 1.0 unsupported.
- **Labels come from the diff.** A model judge would be circular and easy to over-trust. The cost is that the claims are structural: file existence and a definition. Behavioral claims are not in this table.
- **Replay is a function of the plan text.** CI is reproducible without keys. It does not measure free-text extraction. Live mode is the same command with `--mode live`, and it refuses to run if no key is set.
- **Tree-sitter instead of a regex scan.** Names and end lines come from the grammar. A file that fails to parse falls back to the old regex so one syntax error does not drop the snapshot.
- **Inline execution for the free deploy.** Cloud Tasks remains in the tree for the old GCP path. The Docker Compose stack does not start Redis or a second worker.

## Failure modes

- Symbol absence stays `INCONCLUSIVE`. The gate can prove a path is missing. It does not yet prove a name is missing.
- A qualitative claim ("secure", "backward compatible") cannot be verified from a snippet.
- Provider outage or a bad JSON response fails the run, or falls back to demo replay only for the bundled payments plan.
- Tree-sitter is not a typechecker. Reference search is still partial.
- The scored set is 111 pull requests, not a sample of all code review. The v1 directory is 27 hand-written case definitions and is not this table.

Longer write-up: [docs/FAILURE_ANALYSIS.md](docs/FAILURE_ANALYSIS.md).

## What I'd do next

1. Run `--mode live` on these 111 cases with one pinned model, commit the cache, and add a live column next to replay.
2. Issue a negative symbol record when the index is complete and the name is absent, so those 16 claims can be `DISPROVED` with evidence instead of `INCONCLUSIVE`.
3. Score extraction on the raw pull-request body, separate from the gate, so the replay parser is not the only extractor in the table.
4. Replace partial lexical references with a real reference pass.
5. Sandboxed test execution. PlanProof does not run repo tests today.

## Quickstart

Requirements: Docker, or Node 22, Python 3.11–3.13, and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/NikhilRaikwar/PlanProof.git
cd PlanProof
make setup
make up
```

Open `http://localhost:3000` and choose **Try the bundled demo**. Model keys in `.env` can stay empty.

Without Docker, with MongoDB already on `localhost:27017`:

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

### Tests

```bash
make test
make eval
```

`pytest -m integration` talks to a real MongoDB and is not part of CI.

## Where to look

| Piece | Path |
| :--- | :--- |
| Workflow | `apps/api/app/workflow/engine.py` |
| Provider chain | `apps/api/app/services/models.py` |
| Tree-sitter symbols | `apps/api/app/ingestion/parsers.py` |
| Eval executor | `apps/api/evaluation/executor.py` |
| Corpus builder | `apps/api/evaluation/build_corpus.py` |
| Cases, snapshots, report | `evals/cases/v2`, `evals/snapshots/v2`, `evals/reports/eval-report.json` |
| UI | `app/page.tsx`, `app/workspace` |

## License

[MIT](LICENSE). Built by [Nikhil Raikwar](https://github.com/NikhilRaikwar).

Third-party snapshot bytes under `evals/snapshots/v2` stay under the upstream license recorded in [`evals/corpus/v2-manifest.json`](evals/corpus/v2-manifest.json).
