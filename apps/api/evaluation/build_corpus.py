"""Build the v2 case set from merged pull requests in permissive public repositories.

Ground truth is computed from the parent tree and the patch, not from a model.
A modified or deleted file exists at the parent commit. An added file does not.
A symbol present on both sides of a modified file is a positive definition claim.
A symbol introduced by the patch, and absent as a word from the parent file, is
a negative definition claim.

The committed snapshots are the parent bytes of the files the claims mention.
Re-running this command refreshes from GitHub and can select newer pull requests.
The checked-in manifest is the frozen selection the report was measured on.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from app.ingestion.parsers import extract_jsts_symbols, extract_python_symbols
from evaluation.claims import defined_line, existence_line, existence_sentence, render_plan
from evaluation.schemas import EvalExpectation, EvaluationCase, ExpectedStatus

ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"}
REPOS = (
    "encode/httpx",
    "pydantic/pydantic",
    "pallets/click",
    "encode/starlette",
    "fastapi/fastapi",
    "Textualize/rich",
    "psf/requests",
    "colinhacks/zod",
    "reduxjs/redux",
    "vitest-dev/vitest",
    "sindresorhus/ky",
    "axios/axios",
)
SOURCE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx"}
SKIP_PARTS = {
    "node_modules",
    "dist",
    "build",
    "vendor",
    "coverage",
    "__pycache__",
    ".next",
    "generated",
}
SKIP_NAMES = {
    "get",
    "set",
    "run",
    "main",
    "test",
    "tests",
    "data",
    "value",
    "error",
    "name",
    "type",
    "item",
    "self",
    "args",
    "key",
    "index",
    "props",
    "state",
    "result",
    "init",
    "setup",
    "config",
    "options",
    "context",
    "request",
    "response",
    "client",
    "model",
    "app",
    "router",
    "schema",
    "info",
    "debug",
    "warn",
    "logger",
    "meta",
    "cls",
    "obj",
    "fn",
    "cb",
    "ok",
}
KIND_RANK = {"function": 0, "class": 1, "interface": 2, "method": 3, "enum": 4, "type": 5}
MAX_FILE_BYTES = 20_000
SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|secret|token|password|BEGIN PRIVATE KEY)\s*[:=]\s*\S+"
)
PATH_RE = re.compile(r"^[A-Za-z0-9_./-]+\.(?:py|ts|tsx|js|jsx)$")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build the PlanProof v2 pull-request case set.")
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--snapshots", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--max-cases", type=int, default=120)
    parser.add_argument("--per-repo", type=int, default=12)
    parser.add_argument("--pr-scan", type=int, default=40)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.cases.mkdir(parents=True, exist_ok=True)
    args.snapshots.mkdir(parents=True, exist_ok=True)
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    selected: list[dict] = []
    skipped: dict[str, int] = {}
    for repo in REPOS:
        if len(selected) >= args.max_cases:
            break
        license_id = _license(repo)
        if license_id not in ALLOWED_LICENSES:
            skipped["license"] = skipped.get("license", 0) + 1
            continue
        pulls = _pulls(repo, args.pr_scan)
        kept = 0
        for pull in pulls:
            if kept >= args.per_repo or len(selected) >= args.max_cases:
                break
            case = _case_from_pull(repo, license_id, pull, args.snapshots)
            if case is None:
                skipped["unlabelable"] = skipped.get("unlabelable", 0) + 1
                continue
            path = args.cases / f"{case.case_id}.json"
            path.write_text(case.model_dump_json(indent=2) + "\n", encoding="utf-8")
            selected.append(
                {
                    "case_id": case.case_id,
                    "repository": repo,
                    "pull_request": pull["number"],
                    "base_sha": pull["baseRefOid"],
                    "head_sha": pull["headRefOid"],
                    "license_spdx": license_id,
                    "url": pull["url"],
                    "claims": len(case.critical_expected_assumptions),
                }
            )
            kept += 1
            print(f"selected {case.case_id} claims={len(case.critical_expected_assumptions)}", flush=True)
    manifest = {
        "generator": "evaluation.build_corpus",
        "case_set_version": "v2",
        "label_rule": "parent snapshot versus merged diff; no model judge",
        "repos": list(REPOS),
        "selected_count": len(selected),
        "skip_counts": skipped,
        "cases": selected,
    }
    args.manifest.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"selected": len(selected), "skipped": skipped}, sort_keys=True))
    if len(selected) < 100:
        print("warning: fewer than 100 cases were labelable from the pinned repositories")
    return 0


def _case_from_pull(repo: str, license_id: str, pull: dict, snapshot_root: Path) -> EvaluationCase | None:
    number = int(pull["number"])
    case_id = _case_id(repo, number)
    files = _files(repo, number)
    candidates = []
    for item in files:
        path = item.get("filename") or ""
        status = item.get("status") or ""
        if status not in {"added", "modified", "removed"}:
            continue
        if not PATH_RE.fullmatch(path):
            continue
        if any(part in SKIP_PARTS for part in Path(path).parts):
            continue
        if path.endswith(".min.js") or path.endswith(".d.ts"):
            continue
        candidates.append((status, path))
    if not candidates:
        return None
    stored: dict[str, str] = {}
    claims: list[tuple[str, str, str, str]] = []
    # Prefer a modified file that can carry both a positive and a negative symbol.
    ordered = sorted(candidates, key=lambda item: {"modified": 0, "removed": 1, "added": 2}[item[0]])
    for status, path in ordered:
        if len(claims) >= 3:
            break
        parent = None if status == "added" else _contents(repo, path, pull["baseRefOid"])
        head = None if status == "removed" else _contents(repo, path, pull["headRefOid"])
        if status != "added" and parent is None:
            continue
        if status == "added" and head is None:
            continue
        if parent is not None and len(parent.encode()) > MAX_FILE_BYTES:
            continue
        if head is not None and len(head.encode()) > MAX_FILE_BYTES:
            continue
        if status == "added":
            claims.append((existence_line(path), existence_sentence(path), "DISPROVED", "existence"))
            continue
        stored[path] = parent or ""
        claims.append((existence_line(path), existence_sentence(path), "VERIFIED", "existence"))
        before_names = _symbols(parent or "", path)
        after_names = _symbols(head or "", path) if head is not None else []
        before_set = {name for _rank, name in before_names}
        kept = [item for item in before_names if item[1] in {name for _rank, name in after_names} or status == "removed"]
        added = [item for item in after_names if item[1] not in before_set]
        kept.sort()
        added.sort()
        if kept:
            _rank, name = kept[0]
            if re.search(rf"\b{re.escape(name)}\b", parent or ""):
                sentence = f"`{name}` is defined in `{path}`."
                claims.append((defined_line(name, path), sentence, "VERIFIED", "symbol_present"))
        for _rank, name in added:
            if re.search(rf"\b{re.escape(name)}\b", parent or ""):
                continue
            sentence = f"`{name}` is defined in `{path}`."
            claims.append((defined_line(name, path), sentence, "DISPROVED", "symbol_absent"))
            break
        if len(claims) >= 3:
            break
    # Cap at three claims, but keep the first existence claim plus the symbol claims.
    claims = claims[:3]
    if not claims:
        return None
    snapshot_dir = snapshot_root / case_id
    if snapshot_dir.exists():
        for child in sorted(snapshot_dir.rglob("*"), reverse=True):
            if child.is_file():
                child.unlink()
            elif child.is_dir():
                child.rmdir()
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    for path, text in stored.items():
        destination = snapshot_dir / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
    if not stored:
        # Git does not store an empty directory. The marker is not source, so the
        # claimed paths stay absent from the snapshot.
        (snapshot_dir / ".gitkeep").write_text(
            "Parent snapshot retained no source files. Added paths are absent.\n",
            encoding="utf-8",
        )
    expectations = []
    plan_lines = []
    for line, sentence, gold, kind in claims:
        plan_lines.append(line)
        path_match = re.search(r"[A-Za-z0-9_./-]+\.(?:tsx|ts|jsx|js|py)", sentence)
        expectations.append(
            EvalExpectation(
                statement_hint=sentence,
                accepted_statuses={ExpectedStatus(gold)},
                required_evidence_paths=[path_match.group(0)] if path_match else [],
                label_source="diff",
                claim_kind=kind,
            )
        )
    language = "python" if any(path.endswith(".py") for path in stored) else "javascript"
    if any(path.endswith((".ts", ".tsx")) for path in stored) or any(
        item[1].endswith((".ts", ".tsx")) for item in candidates
    ):
        language = "typescript" if language == "javascript" else "mixed"
    title = (pull.get("title") or "").strip()
    body = _redact(pull.get("body") or "")
    change_request = _redact(f"{title}\n\n{body}".strip())[:4000] or title or f"{repo}#{number}"
    return EvaluationCase(
        case_id=case_id,
        case_version="v2",
        fixture_repo=case_id,
        fixture_revision=pull["baseRefOid"],
        change_request=change_request,
        candidate_plan=render_plan(plan_lines),
        critical_expected_assumptions=expectations,
        forbidden_unsupported_claims=[],
        expected_human_escalation=False,
        provider_configuration={"mode": "replay", "seed": 0, "extractor": "claim-block-v1"},
        tool_index_configuration={"parser": "ast-treesitter-v1"},
        budget_configuration={"max_model_calls": 3, "max_tool_calls": 20},
        tags={language, "pr-corpus", "diff"},
        source_url=pull["url"],
        base_sha=pull["baseRefOid"],
        head_sha=pull["headRefOid"],
        license_spdx=license_id,
        repository=repo,
        pull_request=number,
    )


def _symbols(text: str, path: str) -> list[tuple[int, str]]:
    if not text.strip():
        return []
    try:
        if path.endswith(".py"):
            extracted = extract_python_symbols(Path(path), text)
        else:
            extracted = extract_jsts_symbols(text, path=path)
    except Exception:
        return []
    found: list[tuple[int, str]] = []
    seen: set[str] = set()
    for symbol in extracted:
        if symbol.kind not in KIND_RANK:
            continue
        name = symbol.qualified_name.split(".")[-1]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{3,40}", name):
            continue
        if name.lower() in SKIP_NAMES or name.startswith("_"):
            continue
        if name in seen:
            continue
        seen.add(name)
        found.append((KIND_RANK[symbol.kind], name))
    return found


def _case_id(repo: str, number: int) -> str:
    name = re.sub(r"[^a-z0-9]+", "-", repo.split("/")[-1].lower()).strip("-")
    return f"{name}-{number}"[:80]


def _license(repo: str) -> str:
    payload = _gh_json(f"repos/{repo}")
    license_info = payload.get("license") or {}
    return str(license_info.get("spdx_id") or "")


def _pulls(repo: str, limit: int) -> list[dict]:
    raw = subprocess.check_output(
        [
            "gh",
            "pr",
            "list",
            "-R",
            repo,
            "--state",
            "merged",
            "--limit",
            str(limit),
            "--json",
            "number,title,body,baseRefOid,headRefOid,url",
        ],
        text=True,
        timeout=120,
    )
    pulls = json.loads(raw)
    return sorted(pulls, key=lambda item: int(item["number"]), reverse=True)


def _files(repo: str, number: int) -> list[dict]:
    payload = _gh_json(f"repos/{repo}/pulls/{number}/files?per_page=100")
    if isinstance(payload, dict):
        return []
    return payload


def _contents(repo: str, path: str, sha: str) -> str | None:
    quoted = path.replace(" ", "%20")
    proc = subprocess.run(
        [
            "gh",
            "api",
            "-H",
            "Accept: application/vnd.github.raw",
            f"repos/{repo}/contents/{quoted}?ref={sha}",
        ],
        capture_output=True,
        timeout=60,
    )
    if proc.returncode != 0 or not proc.stdout:
        return None
    if b"\0" in proc.stdout:
        return None
    try:
        return proc.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _gh_json(path: str):
    raw = subprocess.check_output(["gh", "api", path], text=True, timeout=60)
    return json.loads(raw)


def _redact(text: str) -> str:
    cleaned = SECRET_RE.sub(r"\1=[REDACTED]", text)
    kept = []
    for line in cleaned.splitlines():
        if "exists in the current snapshot" in line or " is defined in `" in line:
            continue
        kept.append(line)
    return "\n".join(kept).strip()


if __name__ == "__main__":
    raise SystemExit(main())
