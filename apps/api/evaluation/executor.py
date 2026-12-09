"""Run evaluation cases through VerificationWorkflow.

Replay mode (the CI default) uses RecordingGateway and does not need API keys
or MongoDB. Live mode calls the configured provider chain and fails if no key
is present. The command writes eval-report.json. When a baseline and thresholds
are passed, a regression exits non-zero.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import subprocess
import time
from pathlib import Path

from app.core.config import Settings
from app.domain.projects import RepositorySourceType
from app.domain.runs import PlanVersion, RepositorySnapshot, VerificationRun
from app.ingestion.service import INDEX_VERSION, PARSER_VERSION, SnapshotIngestionService
from app.ingestion.sources import SeededFixtureSource
from app.repositories.runs import RunRepository
from app.repositories.verification import VerificationRepository
from app.services.evidence import EvidenceAuthority
from app.services.models import ProviderGateway, ProviderUnavailable
from app.workflow.engine import VerificationWorkflow
from evaluation.baselines import always_verified_status, lexical_status
from evaluation.harness import build_run, load_cases, regression_gate
from evaluation.memory_store import MemoryMongo
from evaluation.recording import EXTRACTOR_NAME, REPLAY_PROVIDER, RecordingGateway
from evaluation.schemas import CaseResult, ClaimObservation, EvaluationCase

logger = logging.getLogger(__name__)

NOT_RUN_REASON = (
    "No model API key is configured in this environment, and there is no recorded "
    "completion cache. This baseline was not executed. Do not treat a missing number as a score."
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Execute PlanProof evaluation cases.")
    parser.add_argument("--case-directory", type=Path, required=True)
    parser.add_argument("--snapshot-root", type=Path, required=True)
    parser.add_argument("--mode", choices=("replay", "live"), default="replay")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--thresholds", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--limit", type=int, default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cases = load_cases(args.case_directory)
    if args.limit:
        cases = cases[: args.limit]
    settings = Settings(
        _env_file=None,
        planproof_env="development",
        planproof_execution_mode="inline",
        planproof_demo_mode=False,
        planproof_model_cache=False,
    )
    live_providers = settings.configured_model_provider_names()
    if args.mode == "live" and not live_providers:
        raise SystemExit(
            "Live mode was requested but no model provider key is configured. "
            "Refusing to invent live scores. Re-run with --mode replay."
        )
    report = asyncio.run(
        _execute(
            cases=cases,
            snapshot_root=args.snapshot_root,
            settings=settings,
            mode=args.mode,
            seed=args.seed,
            cache_path=args.cache,
            live_providers=live_providers,
        )
    )
    if args.baseline and args.thresholds:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        thresholds = json.loads(args.thresholds.read_text(encoding="utf-8"))
        baseline_metrics = baseline.get("systems", {}).get("planproof_gate", {}).get("metrics", baseline)
        if "metrics" in baseline_metrics:
            baseline_metrics = baseline_metrics["metrics"]
        decision = regression_gate(baseline_metrics, report["systems"]["planproof_gate"]["metrics"], thresholds)
        report["regression_status"] = decision.value
        report["systems"]["planproof_gate"]["regression_status"] = decision.value
    else:
        report["regression_status"] = "NOT_COMPARED"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "output": str(args.output),
                "mode": args.mode,
                "sample_count": report["systems"]["planproof_gate"]["sample_count"],
                "metrics": report["systems"]["planproof_gate"]["metrics"],
                "regression_status": report["regression_status"],
                "llm_baselines": report["llm_baselines"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    if report["regression_status"] in {"REGRESSION", "INSUFFICIENT_DATA"}:
        return 1
    return 0


async def _execute(
    *,
    cases: list[EvaluationCase],
    snapshot_root: Path,
    settings: Settings,
    mode: str,
    seed: int,
    cache_path: Path | None,
    live_providers: list[str],
) -> dict:
    logging.getLogger("app").setLevel(logging.WARNING)
    gate_results: list[CaseResult] = []
    lexical_results: list[CaseResult] = []
    always_results: list[CaseResult] = []
    for case in cases:
        root = _snapshot_dir(snapshot_root, case)
        gateway = RecordingGateway(
            mode=mode,
            seed=seed,
            inner=ProviderGateway(settings) if mode == "live" else None,
            cache_path=cache_path,
        )
        started = time.perf_counter()
        try:
            gate_results.append(await _run_gate_case(case, root, settings, gateway, started))
        except Exception as exc:
            logger.exception("eval_case_failed case_id=%s", case.case_id)
            gate_results.append(_failed_result(case, int((time.perf_counter() - started) * 1000), exc))
        lexical_started = time.perf_counter()
        lexical_results.append(
            _baseline_result(case, root, "lexical", lexical_status, lexical_started)
        )
        always_started = time.perf_counter()
        always_results.append(
            _baseline_result(
                case,
                root,
                "always",
                lambda statement, _root: always_verified_status(statement),
                always_started,
            )
        )
    git_sha = _git_sha()
    provider = REPLAY_PROVIDER if mode == "replay" else ",".join(live_providers) or "unconfigured"
    model = f"{EXTRACTOR_NAME}-seed-{seed}" if mode == "replay" else "live-provider-chain"
    return {
        "schema_version": "eval-report-v2",
        "mode": mode,
        "seed": seed,
        "extractor": EXTRACTOR_NAME if mode == "replay" else "live-model",
        "parser_version": PARSER_VERSION,
        "live_providers_configured": live_providers,
        "llm_baselines": _llm_baseline_status(mode),
        "systems": {
            "planproof_gate": _system_report(
                cases, gate_results, git_sha, provider, model, "The verification graph, evidence authority, and hashed tool results."
            ),
            "ungated_lexical": _system_report(
                cases,
                lexical_results,
                git_sha,
                "ungated-lexical",
                "string-search",
                "Reads snapshot files and decides from identifier or path presence. No evidence hash is issued.",
            ),
            "always_verified": _system_report(
                cases,
                always_results,
                git_sha,
                "always-verified",
                "constant",
                "Marks every claim VERIFIED. No tools and no evidence.",
            ),
        },
        "limitations": _limitations(mode),
    }


def _llm_baseline_status(mode: str) -> dict[str, dict[str, str]]:
    if mode == "live":
        return {
            "plain_llm": {
                "status": "not_run",
                "reason": "The live gate run does not automatically score the LLM baselines in this command. Run evaluation.baselines with a key to record them.",
            },
            "llm_tools_no_gate": {
                "status": "not_run",
                "reason": "The tool-using LLM baseline is implemented and unit-tested, and it has not been executed against a live model in this environment.",
            },
        }
    return {
        "plain_llm": {"status": "not_run", "reason": NOT_RUN_REASON},
        "llm_tools_no_gate": {"status": "not_run", "reason": NOT_RUN_REASON},
    }


def _limitations(mode: str) -> list[str]:
    notes = [
        "Replay extraction parses explicit claim sentences. It is not a measurement of LLM claim extraction.",
        "Gold labels come from the parent snapshot and the merged diff, not from a model judge.",
        "Claim precision and recall use diff-labeled claims only. Synthetic absence claims are excluded.",
        "A VERIFIED or DISPROVED verdict is unsupported when it lacks a hash-validated evidence record for the claimed path.",
        "INCONCLUSIVE is a refusal. It is not counted as a false support.",
        "Latency is wall clock for ingest plus the graph on this host. It is not a regression threshold.",
        "Replay mode does not bill a provider, so estimated_model_cost_per_run is omitted rather than set to a guessed price.",
        "The plain LLM and tool-using LLM baselines have no recorded completions in this run.",
        "Tree-sitter extracts names. It is not a typechecker, and reference search remains partial.",
    ]
    if mode == "live":
        notes.append("Live mode was requested. Provider names are listed; raw prompts and keys are not in this report.")
    return notes


def _system_report(
    cases: list[EvaluationCase],
    results: list[CaseResult],
    git_sha: str,
    provider: str,
    model: str,
    description: str,
) -> dict:
    run = build_run(
        cases=cases,
        results=results,
        git_sha=git_sha,
        provider=provider,
        model=model,
        parser_version=PARSER_VERSION,
        index_version=INDEX_VERSION,
        budget_configuration={"max_model_calls": 3, "max_tool_calls": 20},
    )
    payload = run.model_dump(mode="json")
    payload["description"] = description
    return payload


async def _run_gate_case(
    case: EvaluationCase,
    snapshot_root: Path,
    settings: Settings,
    gateway: RecordingGateway,
    started: float,
) -> CaseResult:
    mongo = MemoryMongo()
    runs = RunRepository(mongo)
    verification = VerificationRepository(mongo)
    source = SeededFixtureSource(
        source_type=RepositorySourceType.SEEDED,
        identity=f"eval:{case.case_id}",
        requested_ref=case.fixture_revision,
        fixture_id=case.case_id,
        fixture_path=snapshot_root,
    )
    snapshot = RepositorySnapshot(
        project_id=f"project-{case.case_id}",
        repository_identity=source.identity,
        parser_version=PARSER_VERSION,
        index_version=INDEX_VERSION,
    )
    await runs.create_snapshot(snapshot)
    snapshot = await SnapshotIngestionService(runs, settings).ingest(snapshot.id, source)
    plan = PlanVersion(
        project_id=snapshot.project_id,
        version=1,
        change_request=case.change_request[:20_000],
        candidate_plan=case.candidate_plan[:50_000],
    )
    await runs.create_plan_version(plan)
    run = VerificationRun(
        project_id=snapshot.project_id,
        snapshot_id=snapshot.id,
        plan_version_id=plan.id,
    )
    await runs.create_run(run)
    workflow = VerificationWorkflow(runs, verification, settings, model_gateway=gateway)
    await workflow.run(run.id)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    finished = await runs.get_run(run.id)
    obligations = await verification.list_run_obligations(run.id)
    by_statement = {item.statement: item for item in obligations}
    authority = EvidenceAuthority(verification)
    statuses: dict[str, str] = {}
    evidence_paths: set[str] = set()
    observations: list[ClaimObservation] = []
    human = bool(finished and finished.open_human_question_ids)
    for expectation in case.critical_expected_assumptions:
        obligation = by_statement.get(expectation.statement_hint)
        predicted = obligation.status.value if obligation is not None else "MISSING"
        if predicted == "HUMAN_REQUIRED":
            human = True
        valid, paths = await _evidence_state(authority, obligation, expectation.required_evidence_paths)
        evidence_paths.update(paths)
        statuses[expectation.statement_hint] = predicted
        gold = next(iter(expectation.accepted_statuses)).value
        observations.append(
            ClaimObservation(
                statement=expectation.statement_hint,
                gold_status=gold,
                predicted_status=predicted,
                evidence_valid=valid,
                claim_kind=expectation.claim_kind,
                label_source=expectation.label_source,
            )
        )
    tool_runs = [
        item
        async for item in verification.database.tool_runs.find({"run_id": run.id})
    ]
    successes = 0
    for item in tool_runs:
        status = item.get("status")
        status_value = status.value if hasattr(status, "value") else str(status)
        if status_value.upper() == "SUCCEEDED":
            successes += 1
    return CaseResult(
        case_id=case.case_id,
        statuses=statuses,
        evidence_paths=evidence_paths,
        human_escalated=human,
        tool_successes=successes,
        tool_attempts=len(tool_runs),
        elapsed_ms=elapsed_ms,
        model_calls=gateway.calls,
        tool_calls=finished.tool_call_count if finished else None,
        run_status=finished.status.value if finished else None,
        observations=observations,
    )


async def _evidence_state(authority: EvidenceAuthority, obligation, required: list[str]) -> tuple[bool, set[str]]:
    if obligation is None:
        return False, set()
    paths: set[str] = set()
    valid = False
    for evidence_id in [*obligation.evidence_ids, *obligation.counter_evidence_ids]:
        try:
            evidence = await authority.validate(evidence_id)
        except Exception:
            continue
        if evidence.path:
            paths.add(evidence.path)
        path_ok = not required or (evidence.path in required)
        if path_ok:
            valid = True
    if obligation.status.value not in {"VERIFIED", "DISPROVED"}:
        return False, paths
    return valid, paths


def _baseline_result(
    case: EvaluationCase,
    snapshot_root: Path,
    _name: str,
    predict,
    started: float,
) -> CaseResult:
    statuses: dict[str, str] = {}
    observations: list[ClaimObservation] = []
    for expectation in case.critical_expected_assumptions:
        predicted = predict(expectation.statement_hint, snapshot_root)
        statuses[expectation.statement_hint] = predicted
        observations.append(
            ClaimObservation(
                statement=expectation.statement_hint,
                gold_status=next(iter(expectation.accepted_statuses)).value,
                predicted_status=predicted,
                evidence_valid=False,
                claim_kind=expectation.claim_kind,
                label_source=expectation.label_source,
            )
        )
    return CaseResult(
        case_id=case.case_id,
        statuses=statuses,
        evidence_paths=set(),
        elapsed_ms=max(0, int((time.perf_counter() - started) * 1000)),
        model_calls=0,
        tool_calls=0,
        observations=observations,
    )


def _failed_result(case: EvaluationCase, elapsed_ms: int, exc: Exception) -> CaseResult:
    observations = [
        ClaimObservation(
            statement=expectation.statement_hint,
            gold_status=next(iter(expectation.accepted_statuses)).value,
            predicted_status="MISSING",
            evidence_valid=False,
            claim_kind=expectation.claim_kind,
            label_source=expectation.label_source,
        )
        for expectation in case.critical_expected_assumptions
    ]
    return CaseResult(
        case_id=case.case_id,
        statuses={item.statement: "MISSING" for item in observations},
        elapsed_ms=elapsed_ms,
        run_status=f"FAILED:{type(exc).__name__}",
        observations=observations,
    )


def _snapshot_dir(snapshot_root: Path, case: EvaluationCase) -> Path:
    direct = snapshot_root / case.fixture_repo
    if direct.is_dir():
        return direct
    by_id = snapshot_root / case.case_id
    if by_id.is_dir():
        return by_id
    raise FileNotFoundError(f"No snapshot directory for {case.case_id} under {snapshot_root}")


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ProviderUnavailable as exc:
        raise SystemExit(str(exc)) from exc
