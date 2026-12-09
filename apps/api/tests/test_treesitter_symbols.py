from app.ingestion.parsers import extract_jsts_symbols
from app.ingestion.service import PARSER_VERSION


def test_parser_version_records_tree_sitter() -> None:
    assert PARSER_VERSION == "ast-treesitter-v1"


def test_tree_sitter_reads_arrow_functions_and_ignores_comments() -> None:
    text = "\n".join(
        [
            "// function notAFunction() {}",
            "export const add = (left, right) => left + right;",
            "/* class Ghost {}",
            "export function real() {",
            "  return 1;",
            "}",
        ]
    )
    symbols = {(item.kind, item.qualified_name) for item in extract_jsts_symbols(text, path="widget.ts")}
    assert ("function", "add") in symbols
    assert ("function", "real") in symbols
    assert "notAFunction" not in {name for _kind, name in symbols}
    assert "Ghost" not in {name for _kind, name in symbols}
    real = next(item for item in extract_jsts_symbols(text, path="widget.ts") if item.qualified_name == "real")
    assert real.line_end > real.line_start
    assert real.is_exported


def test_tree_sitter_records_interface_and_qualified_method() -> None:
    text = "export interface Box { id: string }\nclass Service {\n  run(): void {\n    return;\n  }\n}\n"
    symbols = extract_jsts_symbols(text, path="service.ts")
    kinds = {(item.kind, item.qualified_name) for item in symbols}
    assert ("interface", "Box") in kinds
    assert ("class", "Service") in kinds
    assert ("method", "run") in kinds
    assert ("method", "Service.run") in kinds
