from __future__ import annotations

import ast
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import tree_sitter_javascript as tree_sitter_javascript
import tree_sitter_typescript as tree_sitter_typescript
from tree_sitter import Language, Parser

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractedSymbol:
    qualified_name: str
    kind: str
    line_start: int
    line_end: int
    is_exported: bool = False


def extract_python_symbols(path: Path, text: str) -> list[ExtractedSymbol]:
    tree = ast.parse(text, filename=str(path))
    symbols = [ExtractedSymbol(path.stem, "module", 1, max(1, text.count("\n") + 1))]
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imported = ",".join(alias.name for alias in node.names)
            symbols.append(
                ExtractedSymbol(imported, "import", node.lineno, node.end_lineno or node.lineno)
            )
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            symbols.append(
                ExtractedSymbol(node.name, kind, node.lineno, node.end_lineno or node.lineno)
            )
            if isinstance(node, ast.ClassDef):
                for member in node.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        symbols.append(
                            ExtractedSymbol(
                                f"{node.name}.{member.name}",
                                "method",
                                member.lineno,
                                member.end_lineno or member.lineno,
                            )
                        )
    return symbols


_TS_SYMBOL = re.compile(
    r"(?m)^\s*(export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)"
)
_TS_METHOD = re.compile(r"(?m)^\s{2,}(?:async\s+)?([A-Za-z_$][\w$]*)\s*\(")
_TS_IMPORT = re.compile(r"(?m)^\s*import\s+(.+?)\s+from\s+['\"]")
_TS_EXPORT = re.compile(r"(?m)^\s*export\s*\{\s*([^}]+)\s*\}")

_FUNCTION_VALUES = {"arrow_function", "function", "function_expression", "generator_function"}
_LANGUAGES = {
    "javascript": Language(tree_sitter_javascript.language()),
    "typescript": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
}
_PARSERS = {name: Parser(language) for name, language in _LANGUAGES.items()}


def extract_jsts_symbols(text: str, path: str = "") -> list[ExtractedSymbol]:
    """Parse JavaScript or TypeScript with tree-sitter.

    A file that tree-sitter cannot parse falls back to the historical regex
    scan so one syntax error does not drop the rest of the snapshot index.
    """
    try:
        symbols = _extract_jsts_with_tree_sitter(text, path)
    except Exception:
        logger.warning("tree_sitter_parse_failed path=%s", path or "<memory>")
        return _extract_jsts_symbols_regex(text)
    if symbols:
        return symbols
    if _tree_has_error(text, path):
        logger.warning("tree_sitter_error_fallback path=%s", path or "<memory>")
        return _extract_jsts_symbols_regex(text)
    return symbols


def _language_order(path: str) -> list[str]:
    suffix = Path(path).suffix.lower()
    if suffix == ".tsx":
        return ["tsx", "typescript", "javascript"]
    if suffix == ".ts":
        return ["typescript", "tsx", "javascript"]
    if suffix in {".js", ".jsx", ".mjs", ".cjs"}:
        return ["javascript", "tsx"]
    return ["javascript", "typescript", "tsx"]


def _parse_tree(text: str, path: str):
    encoded = text.encode("utf-8")
    last = None
    for name in _language_order(path):
        tree = _PARSERS[name].parse(encoded)
        last = tree
        if not tree.root_node.has_error:
            return tree
    return last


def _tree_has_error(text: str, path: str) -> bool:
    tree = _parse_tree(text, path)
    return tree is None or tree.root_node.has_error


def _extract_jsts_with_tree_sitter(text: str, path: str) -> list[ExtractedSymbol]:
    tree = _parse_tree(text, path)
    if tree is None:
        return []
    found: list[ExtractedSymbol] = []
    seen: set[tuple[str, str, int]] = set()

    def add(name: str, kind: str, node, exported: bool) -> None:
        clean = name.strip()
        if not clean:
            return
        start = node.start_point[0] + 1
        end = max(start, node.end_point[0] + 1)
        key = (kind, clean, start)
        if key in seen:
            return
        seen.add(key)
        found.append(ExtractedSymbol(clean, kind, start, end, exported))

    def visit(node, exported: bool) -> None:
        own_export = exported or node.type == "export_statement"
        if node.type in {"function_declaration", "generator_function_declaration"}:
            name = node.child_by_field_name("name")
            if name is not None:
                add(_text(name), "function", node, own_export)
        elif node.type in {"class_declaration", "abstract_class_declaration"}:
            name = node.child_by_field_name("name")
            if name is not None:
                add(_text(name), "class", node, own_export)
        elif node.type == "method_definition":
            name = node.child_by_field_name("name")
            if name is not None:
                method = _text(name)
                add(method, "method", node, own_export)
                class_name = _enclosing_class_name(node)
                if class_name and method and "." not in method:
                    add(f"{class_name}.{method}", "method", node, own_export)
        elif node.type == "variable_declarator":
            value = node.child_by_field_name("value")
            name = node.child_by_field_name("name")
            if name is not None and value is not None and value.type in _FUNCTION_VALUES:
                add(_text(name), "function", node, own_export)
        elif node.type == "interface_declaration":
            name = node.child_by_field_name("name")
            if name is not None:
                add(_text(name), "interface", node, own_export)
        elif node.type == "type_alias_declaration":
            name = node.child_by_field_name("name")
            if name is not None:
                add(_text(name), "type", node, own_export)
        elif node.type == "enum_declaration":
            name = node.child_by_field_name("name")
            if name is not None:
                add(_text(name), "enum", node, own_export)
        elif node.type == "import_statement":
            clause = next((child for child in node.children if child.type == "import_clause"), None)
            if clause is not None:
                add(_text(clause), "import", node, False)
        elif node.type == "export_specifier":
            alias = node.child_by_field_name("alias")
            name = alias or node.child_by_field_name("name")
            if name is not None:
                add(_text(name), "export", node, True)
        for child in node.children:
            visit(child, own_export)

    visit(tree.root_node, False)
    return found


def _text(node) -> str:
    return node.text.decode("utf-8").strip()


def _enclosing_class_name(node) -> str | None:
    current = node.parent
    while current is not None:
        if current.type in {"class_declaration", "class", "abstract_class_declaration"}:
            name = current.child_by_field_name("name")
            if name is not None:
                return _text(name)
        current = current.parent
    return None


def _extract_jsts_symbols_regex(text: str) -> list[ExtractedSymbol]:
    symbols: list[ExtractedSymbol] = []
    for match in _TS_SYMBOL.finditer(text):
        token = match.group(0)
        kind = "class" if "class" in token else "function"
        line = text.count("\n", 0, match.start()) + 1
        symbols.append(ExtractedSymbol(match.group(2), kind, line, line, bool(match.group(1))))
    for match in _TS_METHOD.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        symbols.append(ExtractedSymbol(match.group(1), "method", line, line))
    for match in _TS_IMPORT.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        symbols.append(ExtractedSymbol(match.group(1).strip(), "import", line, line))
    for match in _TS_EXPORT.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        symbols.append(ExtractedSymbol(match.group(1).strip(), "export", line, line, True))
    return symbols
