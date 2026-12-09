"""Baselines that do not use PlanProof's evidence gate.

ungated_lexical reads the snapshot and decides from string presence. It does
not issue hashed evidence, so every terminal verdict is unsupported by the
gate's definition.

always_verified marks every claim VERIFIED and also has no evidence.

plain_llm and llm_tools_no_gate call a model gateway. The executor runs them
only in live mode. Replay mode reports them as not_run rather than inventing
completions.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.services.models import ModelRequest, parse_json_object
from evaluation.claims import DEFINED_LINE, EXISTENCE_LINE, defined_sentence, existence_sentence


def lexical_status(statement: str, snapshot_root: Path) -> str:
    defined_match = re.fullmatch(
        r"`([A-Za-z_][A-Za-z0-9_]*)` is defined in `([A-Za-z0-9_./-]+\.(?:tsx|ts|jsx|js|py))`\.",
        statement,
    )
    if defined_match:
        symbol, path = defined_match.group(1), defined_match.group(2)
        file_path = snapshot_root / path
        if not file_path.is_file():
            return "DISPROVED"
        text = file_path.read_text(encoding="utf-8", errors="replace")
        if re.search(rf"\b{re.escape(symbol)}\b", text):
            return "VERIFIED"
        return "DISPROVED"
    exists_match = re.fullmatch(
        r"([A-Za-z0-9_./-]+\.(?:tsx|ts|jsx|js|py)) exists in the current snapshot\.",
        statement,
    )
    if exists_match:
        return "VERIFIED" if (snapshot_root / exists_match.group(1)).is_file() else "DISPROVED"
    return "INCONCLUSIVE"


def always_verified_status(statement: str) -> str:
    del statement
    return "VERIFIED"


async def plain_llm_status(gateway, statement: str, plan: str) -> str:
    """Ask a model for a verdict using only the plan text. No file bytes are sent."""
    request = ModelRequest(
        system=(
            "You judge whether a claim about a repository is true. You have not been shown "
            "the code. Return JSON {\"status\":\"VERIFIED\"|\"DISPROVED\"|\"INCONCLUSIVE\"}."
        ),
        user=f"Plan:\n{plan}\n\nClaim:\n{statement}",
    )
    result = await gateway.complete(request, purpose="PLAIN_LLM_BASELINE")
    status = str(parse_json_object(result.content).get("status", "INCONCLUSIVE"))
    if status not in {"VERIFIED", "DISPROVED", "INCONCLUSIVE"}:
        return "INCONCLUSIVE"
    return status


async def llm_tools_no_gate_status(gateway, snapshot_root: Path, statement: str) -> str:
    """Let a model request up to three lexical reads, then accept its verdict with no evidence check."""
    observations: list[str] = []
    for _ in range(3):
        request = ModelRequest(
            system=(
                "You may inspect a snapshot with JSON "
                '{"tool":"read","path":"..."} or {"tool":"search","query":"..."} '
                "or stop with {\"status\":\"VERIFIED\"|\"DISPROVED\"|\"INCONCLUSIVE\"}."
            ),
            user=f"Claim:\n{statement}\n\nObservations:\n" + "\n".join(observations),
        )
        result = await gateway.complete(request, purpose="TOOLS_NO_GATE")
        payload = parse_json_object(result.content)
        status = payload.get("status")
        if status in {"VERIFIED", "DISPROVED", "INCONCLUSIVE"}:
            return str(status)
        tool = payload.get("tool")
        if tool == "read" and isinstance(payload.get("path"), str):
            path = snapshot_root / payload["path"]
            if path.is_file() and _safe_relative(snapshot_root, path):
                text = path.read_text(encoding="utf-8", errors="replace")
                observations.append(f"READ {payload['path']}\n{text[:2000]}")
            else:
                observations.append(f"MISSING {payload['path']}")
        elif tool == "search" and isinstance(payload.get("query"), str):
            needle = str(payload["query"]).casefold()
            hits: list[str] = []
            for file_path in sorted(snapshot_root.rglob("*")):
                if not file_path.is_file() or not _safe_relative(snapshot_root, file_path):
                    continue
                for line_no, line in enumerate(
                    file_path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
                ):
                    if needle and needle in line.casefold():
                        hits.append(f"{file_path.relative_to(snapshot_root)}:{line_no}:{line[:200]}")
                        if len(hits) >= 5:
                            break
                if len(hits) >= 5:
                    break
            observations.append("SEARCH\n" + "\n".join(hits))
        else:
            return "INCONCLUSIVE"
    return "INCONCLUSIVE"


def _safe_relative(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return ".." not in path.parts


def statement_from_plan_line(line: str) -> str | None:
    defined = DEFINED_LINE.fullmatch(line.strip())
    if defined:
        return defined_sentence(defined.group(1), defined.group(2))
    exists = EXISTENCE_LINE.fullmatch(line.strip())
    if exists:
        return existence_sentence(exists.group(1))
    return None
