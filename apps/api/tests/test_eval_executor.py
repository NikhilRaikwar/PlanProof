import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.services.models import ModelRequest, ModelResult
from app.workflow.engine import check_evidence_sufficiency
from evaluation.baselines import lexical_status, llm_tools_no_gate_status
from evaluation.claims import extraction_json, render_plan
from evaluation.executor import _run_gate_case
from evaluation.recording import RecordingGateway, replay_content
from evaluation.schemas import EvalExpectation, EvaluationCase, ExpectedStatus


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        planproof_env="development",
        planproof_execution_mode="inline",
        planproof_demo_mode=False,
        planproof_model_cache=False,
    )


def _case(tmp_path: Path) -> EvaluationCase:
    root = tmp_path / "ledger-case"
    root.mkdir()
    (root / "billing").mkdir()
    (root / "billing" / "ledger.py").write_text(
        "def refund_total(amount):\n    return amount\n",
        encoding="utf-8",
    )
    present = "`refund_total` is defined in `billing/ledger.py`."
    missing_symbol = "`missing_helper` is defined in `billing/ledger.py`."
    missing_file = "billing/absent.py exists in the current snapshot."
    present_file = "billing/ledger.py exists in the current snapshot."
    return EvaluationCase(
        case_id="ledger-case",
        case_version="v2",
        fixture_repo="ledger-case",
        fixture_revision="abc123",
        change_request="Check the ledger module before editing it.",
        candidate_plan=render_plan(
            [
                "- billing/ledger.py exists in the current snapshot.",
                "- `refund_total` is defined in `billing/ledger.py`.",
                "- `missing_helper` is defined in `billing/ledger.py`.",
                "- billing/absent.py exists in the current snapshot.",
            ]
        ),
        critical_expected_assumptions=[
            EvalExpectation(
                statement_hint=present_file,
                accepted_statuses={ExpectedStatus.VERIFIED},
                required_evidence_paths=["billing/ledger.py"],
                claim_kind="existence",
            ),
            EvalExpectation(
                statement_hint=present,
                accepted_statuses={ExpectedStatus.VERIFIED},
                required_evidence_paths=["billing/ledger.py"],
                claim_kind="symbol_present",
            ),
            EvalExpectation(
                statement_hint=missing_symbol,
                accepted_statuses={ExpectedStatus.DISPROVED},
                required_evidence_paths=["billing/ledger.py"],
                claim_kind="symbol_absent",
            ),
            EvalExpectation(
                statement_hint=missing_file,
                accepted_statuses={ExpectedStatus.DISPROVED},
                required_evidence_paths=["billing/absent.py"],
                claim_kind="existence",
            ),
        ],
        expected_human_escalation=False,
        tags={"python", "unit"},
    )


@pytest.mark.asyncio
async def test_replay_gate_verifies_present_facts_and_disproves_missing_paths(tmp_path: Path) -> None:
    case = _case(tmp_path)
    gateway = RecordingGateway(mode="replay", seed=0)
    result = await _run_gate_case(case, tmp_path / "ledger-case", _settings(), gateway, 0.0)
    assert result.statuses["billing/ledger.py exists in the current snapshot."] == "VERIFIED"
    assert result.statuses["`refund_total` is defined in `billing/ledger.py`."] == "VERIFIED"
    assert result.statuses["billing/absent.py exists in the current snapshot."] == "DISPROVED"
    by_statement = {item.statement: item for item in result.observations}
    assert by_statement["billing/ledger.py exists in the current snapshot."].evidence_valid
    assert by_statement["billing/absent.py exists in the current snapshot."].evidence_valid
    assert by_statement["`refund_total` is defined in `billing/ledger.py`."].evidence_valid
    # The gate does not prove that a symbol is absent, so this stays a refusal.
    assert result.statuses["`missing_helper` is defined in `billing/ledger.py`."] == "INCONCLUSIVE"


@pytest.mark.asyncio
async def test_filename_token_does_not_verify_an_absent_symbol(tmp_path: Path) -> None:
    root = tmp_path / "name-case"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_deprecations.py").write_text(
        "def test_attr_deprecated():\n    return 1\n",
        encoding="utf-8",
    )
    absent = "`test_unusable_name_deprecated` is defined in `tests/test_deprecations.py`."
    case = EvaluationCase(
        case_id="name-case",
        case_version="v2",
        fixture_repo="name-case",
        fixture_revision="abc123",
        change_request="Check a test module.",
        candidate_plan=render_plan([f"- {absent}"]),
        critical_expected_assumptions=[
            EvalExpectation(
                statement_hint=absent,
                accepted_statuses={ExpectedStatus.DISPROVED},
                required_evidence_paths=["tests/test_deprecations.py"],
                claim_kind="symbol_absent",
            )
        ],
        expected_human_escalation=False,
        tags={"python", "unit"},
    )
    result = await _run_gate_case(
        case, root, _settings(), RecordingGateway(mode="replay", seed=0), 0.0
    )
    assert result.statuses[absent] == "INCONCLUSIVE"


def test_definition_claim_about_an_executor_is_not_a_call_claim() -> None:
    obligation = SimpleNamespace(
        statement="`ExternalModulesExecutor` is defined in `packages/vitest/src/runtime/external-executor.ts`.",
        verification_hints=["ExternalModulesExecutor", "packages/vitest/src/runtime/external-executor.ts"],
    )
    snippet = "export class ExternalModulesExecutor {\n  constructor() {}\n}\n"
    assert check_evidence_sufficiency(
        obligation,
        "packages/vitest/src/runtime/external-executor.ts",
        snippet,
        "packages/vitest/src/runtime/external-executor.ts",
    )


def test_replay_extractor_depends_only_on_claim_text() -> None:
    plan = render_plan(["- billing/ledger.py exists in the current snapshot."])
    first = extraction_json(f"Change request:\nhello\nCandidate plan:\n{plan}")
    second = extraction_json(f"Change request:\nhello\nCandidate plan:\n{plan}")
    assert first == second
    assert json.loads(first)["obligations"][0]["statement"] == "billing/ledger.py exists in the current snapshot."
    assert "VERIFIED" not in first
    request = ModelRequest(system="You are PlanProof's formal obligation extractor.", user=plan)
    assert replay_content(request, None) == extraction_json(plan)


def test_lexical_baseline_has_no_evidence_but_reads_bytes(tmp_path: Path) -> None:
    _case(tmp_path)
    root = tmp_path / "ledger-case"
    assert lexical_status("billing/absent.py exists in the current snapshot.", root) == "DISPROVED"
    assert lexical_status("`refund_total` is defined in `billing/ledger.py`.", root) == "VERIFIED"
    assert lexical_status("`missing_helper` is defined in `billing/ledger.py`.", root) == "DISPROVED"


class _ScriptedGateway:
    def __init__(self, payloads: list[str]) -> None:
        self._payloads = payloads

    async def complete(self, request, run_id=None, purpose=None) -> ModelResult:
        del request, run_id, purpose
        return ModelResult(
            provider="script",
            model="script",
            content=self._payloads.pop(0),
            latency_ms=0,
            retry_count=0,
        )


@pytest.mark.asyncio
async def test_tools_baseline_accepts_the_model_verdict_without_evidence(tmp_path: Path) -> None:
    root = tmp_path / "snap"
    root.mkdir()
    (root / "app.py").write_text("def ready():\n    return 1\n", encoding="utf-8")
    gateway = _ScriptedGateway(
        [
            json.dumps({"tool": "read", "path": "app.py"}),
            json.dumps({"status": "VERIFIED"}),
        ]
    )
    status = await llm_tools_no_gate_status(gateway, root, "`ready` is defined in `app.py`.")
    assert status == "VERIFIED"
    assert gateway._payloads == []
