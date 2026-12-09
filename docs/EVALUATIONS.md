# Evaluations

The scored set is [`evals/cases/v2`](../evals/cases/v2). The v1 files under [`evals/cases/v1`](../evals/cases/v1) are still loaded by the schema tests. They are not the report.

Nothing in `app/` imports an expected answer. The executor lives in `apps/api/evaluation/` and calls `VerificationWorkflow` with the same obligation extractor, tools, and evidence authority as a product run. CI uses an in-memory stand-in for MongoDB so the graph runs without Atlas. Production persistence is unchanged.

## Modes

| Mode | When | Model behavior |
| :--- | :--- | :--- |
| `replay` | Default. CI. No API key. | Obligation JSON is a pure function of the claim sentences in the plan. Seed 0 is recorded on the model name. It does not change the sentences. Investigation and revision receive fixed empty JSON so the graph can finish. |
| `live` | A provider key is configured and `--mode live` is set. | `ProviderGateway` is called. Responses are appended to a cache keyed by seed and prompt hash. If no key is set, the command exits and does not invent a score. |

`make eval` runs replay and fails if claim precision, claim recall, exact status, or the supported-verdict rate drops below the checked-in baseline by more than the thresholds in [`evals/thresholds/v2.json`](../evals/thresholds/v2.json). Those thresholds are zero. Latency is reported and not gated, because it depends on the host.

## Labels

`evaluation.build_corpus` reads merged pull requests from a fixed list of MIT, Apache-2.0, and BSD repositories. For each selected change it stores the parent bytes of the files the claims mention and writes gold labels from the diff. The procedure is in the module docstring. The frozen list is [`evals/corpus/v2-manifest.json`](../evals/corpus/v2-manifest.json).

## Metrics

Defined in `evaluation/harness.py` and filled only from observations the executor recorded.

- **Claim precision.** Among `VERIFIED` predictions on diff-labeled claims, the fraction whose gold label is `VERIFIED`.
- **Claim recall.** Among diff-labeled claims whose gold label is `VERIFIED`, the fraction predicted `VERIFIED`.
- **Exact status.** The fraction of diff-labeled claims whose predicted status equals the gold status. This is also `status_accuracy` in the JSON.
- **Unsupported-verdict rate.** Among `VERIFIED` and `DISPROVED` predictions, the fraction without a hash-validated evidence record for the required path. `supported_verdict_rate` is one minus that rate.
- **Inconclusive rate.** The fraction of diff-labeled claims whose prediction is neither `VERIFIED` nor `DISPROVED`.
- **Latency.** Integer milliseconds for snapshot ingest plus the graph, then p50 and p95 across cases.
- **Cost.** `estimated_model_cost_per_run` is omitted in replay. A zero dollar figure would look like a measured bill.

Baselines in the same command:

- `ungated_lexical` reads the snapshot and does not issue evidence.
- `always_verified` marks every claim `VERIFIED`.
- `plain_llm` and `llm_tools_no_gate` are code paths. This environment has not run them. The report says `not_run`.

## Reproduce

```bash
make eval
```

From `apps/api`, the same command is `uv run python -m evaluation.executor` with `--case-directory ../../evals/cases/v2`, `--snapshot-root ../../evals/snapshots/v2`, `--mode replay`, and `--seed 0`.

Live, when a key is present:

```bash
cd apps/api
uv run python -m evaluation.executor \
  --case-directory ../../evals/cases/v2 \
  --snapshot-root ../../evals/snapshots/v2 \
  --mode live \
  --seed 0 \
  --cache ../../evals/cache/live-seed-0.jsonl \
  --output ../../evals/reports/eval-report-live.json
```

The cache directory is not committed. Do not put keys in it.

The reading of the current numbers is [FAILURE_ANALYSIS.md](FAILURE_ANALYSIS.md).
