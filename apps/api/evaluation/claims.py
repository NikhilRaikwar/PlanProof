"""Deterministic claim sentences shared by the corpus builder and the replay extractor.

The sentences are the candidate plan. Gold statuses are not in the text. The
extractor's only job is to turn these sentences into obligation JSON. It does
not open a repository and it does not assign VERIFIED or DISPROVED.
"""

from __future__ import annotations

import json
import re

_PATH = r"[A-Za-z0-9_./-]+\.(?:tsx|ts|jsx|js|py)"
_SYMBOL = r"[A-Za-z_][A-Za-z0-9_]*"
EXISTENCE_LINE = re.compile(rf"- ({_PATH}) exists in the current snapshot\.")
DEFINED_LINE = re.compile(rf"- `({_SYMBOL})` is defined in `({_PATH})`\.")


def existence_sentence(path: str) -> str:
    return f"{path} exists in the current snapshot."


def defined_sentence(symbol: str, path: str) -> str:
    return f"`{symbol}` is defined in `{path}`."


def existence_line(path: str) -> str:
    return f"- {existence_sentence(path)}"


def defined_line(symbol: str, path: str) -> str:
    return f"- {defined_sentence(symbol, path)}"


def render_plan(lines: list[str]) -> str:
    body = "\n".join(lines)
    return f"Claims about the current snapshot:\n{body}\n"


def obligation_from_line(line: str) -> dict[str, object] | None:
    stripped = line.strip()
    defined = DEFINED_LINE.fullmatch(stripped)
    if defined:
        symbol, path = defined.group(1), defined.group(2)
        return {
            "statement": defined_sentence(symbol, path),
            "semantic_role": "CURRENT_STATE_ASSUMPTION",
            "category": "SYMBOL",
            "criticality": "HIGH",
            "verification_hints": [symbol, path],
        }
    exists = EXISTENCE_LINE.fullmatch(stripped)
    if exists:
        path = exists.group(1)
        return {
            "statement": existence_sentence(path),
            "semantic_role": "EXISTING_DEPENDENCY",
            "category": "DEPENDENCY",
            "criticality": "HIGH",
            "verification_hints": [path],
        }
    return None


def obligations_from_text(text: str) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    for line in text.splitlines():
        item = obligation_from_line(line)
        if item is not None:
            found.append(item)
    return found


def extraction_json(text: str) -> str:
    return json.dumps({"obligations": obligations_from_text(text)}, sort_keys=True)
