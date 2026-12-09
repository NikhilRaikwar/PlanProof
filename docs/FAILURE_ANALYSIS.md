# Failure analysis

This note covers the replay run in [`evals/reports/eval-report.json`](../evals/reports/eval-report.json). It is not a production incident report. The one recorded hosted run is still the `INCONCLUSIVE` Aelix run in [production-readiness.md](production-readiness.md).

## What the suite actually measures

Each v2 case is a merged public pull request. The snapshot is the parent commit of the files the claim mentions. The candidate plan is a list of sentences. Gold labels come from the diff:

- A modified or deleted file exists at the parent. An added file does not.
- A symbol present on both sides of a modified file is a positive definition claim.
- A symbol introduced by the patch, and absent as a word from the parent file, is a negative definition claim.

The replay extractor turns those sentences into obligations. It does not see the repository and it does not assign a verdict. The verification graph, the tools, and the evidence gate do.

Claim precision and recall treat `VERIFIED` as the positive prediction and a gold `VERIFIED` label as the positive class. `INCONCLUSIVE` is a refusal. It lowers exact-status accuracy and raises the inconclusive rate. It is not a false support. A terminal verdict is unsupported when it has no hash-validated evidence record for the claimed path.

## Observed result

111 cases, 281 diff-labeled claims, replay mode, seed 0.

| Outcome | Count |
| :--- | ---: |
| Gold `VERIFIED`, predicted `VERIFIED`, evidence valid | 259 |
| Gold `DISPROVED`, predicted `DISPROVED`, evidence valid | 6 |
| Gold `DISPROVED` symbol absence, predicted `INCONCLUSIVE` | 16 |
| False `VERIFIED` | 0 |
| Terminal verdict with invalid evidence | 0 |

Exact status is 265/281. The 16 misses are all the same shape: the symbol is not in the parent file, and the gate refuses instead of proving the absence. Path absence is different. A missing file is `DISPROVED` from the complete manifest, with a path-membership record. That is why the 6 true `DISPROVED` verdicts are existence claims, and the 16 symbol-absence claims are not.

The ungated lexical baseline reads the same bytes and answers `DISPROVED` when the identifier is missing, so its exact status is 281/281. It issues no evidence, so its unsupported-verdict rate is 1. The always-verified baseline scores 259/281 precision because 22 claims are false, and its unsupported-verdict rate is also 1.

## Bugs this suite exposed

Two gate bugs showed up as false `VERIFIED` or false `INCONCLUSIVE` results and are fixed on this branch.

1. A definition claim such as `` `missing` is defined in `tests/test_deprecations.py` `` could be accepted because the filename token `test_deprecations` occurred in the path. Sufficiency for an `is defined in` claim now requires the backticked identifier in the source snippet.
2. The call heuristic matched the substring `execut`. `` `ExternalModulesExecutor` is defined in `.../external-executor.ts` `` was treated as a call and then refused, even though the class was in the file and in the symbol index. Call detection is now a word match for execute/executed/executing, not for executor.

A label bug, not a gate bug: the case builder's path search preferred `.ts` inside `.tsx`, so a correct path-membership record was scored as missing evidence. The search now tries `tsx` before `ts`. Those cases were patched in place.

## What is still weak

- Symbol absence is not proved. A complete name index could support a negative record. Today the honest output is `INCONCLUSIVE`.
- The replay extractor only parses the claim-block sentences. It does not measure whether a model can find those claims in a free-text pull request body.
- The plain LLM baseline and the tool-using LLM baseline are implemented and unrun. There is no key in this environment and no recorded completion cache. Their rows are `not_run`.
- Tree-sitter records names and spans. It does not resolve types, and `find_references` is still marked partial.
- Latency in the report is wall clock for ingest plus the graph on the machine that wrote the file, with an in-memory store. It is not a hosted p95. Cost is omitted because replay does not bill a provider.
- Rebuilding the corpus with `evaluation.build_corpus` needs GitHub and can select newer pull requests. The checked-in manifest is the set this report was measured on.

## What I would do next

Run the same 111 cases with `PLANPROOF_PROVIDER_CHAIN` pointed at one live model, save the completion cache, and add a second column to the results table. Until that file exists, this document should not grow a live score.
