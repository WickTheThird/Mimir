"""Structure of source files in any language: definitions, syntax errors, fingerprints."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from tree_sitter_language_pack import get_parser

LANGUAGES = {
    ".py": "python",
    ".go": "go",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".rb": "ruby",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".swift": "swift",
    ".php": "php",
    ".cs": "csharp",
    ".scala": "scala",
    ".lua": "lua",
    ".sh": "bash",
}

FUNCTIONS = frozenset(
    {
        "function_definition",
        "function_declaration",
        "function_item",
        "method_declaration",
        "method_definition",
        "method",
        "singleton_method",
        "constructor_declaration",
        "function_signature_item",
        "protocol_function_declaration",
        "init_declaration",
    }
)
TYPES = frozenset(
    {
        "class_definition",
        "class_declaration",
        "class",
        "module",
        "interface_declaration",
        "struct_item",
        "enum_item",
        "trait_item",
        "union_item",
        "type_alias_declaration",
        "enum_declaration",
        "protocol_declaration",
        "object_declaration",
        "record_declaration",
        "struct_specifier",
        "type_item",
        "mod_item",
    }
)
VALUES = frozenset({"const_item", "static_item"})
IMPORTS = frozenset(
    {
        "import_declaration",
        "import_statement",
        "import_from_statement",
        "use_declaration",
        "preproc_include",
        "import_header",
        "using_directive",
        "extern_crate_declaration",
    }
)
BODIES = frozenset(
    {
        "class_body",
        "declaration_list",
        "block",
        "body_statement",
        "enum_body",
        "interface_body",
        "class_declaration_body",
        "object_body",
    }
)
WRAPPERS = frozenset({"export_statement", "decorated_definition", "template_declaration"})
QUOTES = frozenset({'"', "'", "`", '"""', "'''", "string_start", "string_end"})


@dataclass(frozen=True, slots=True)
class Definition:
    name: str
    kind: str
    start: int
    end: int
    fingerprint: str


def language_of(path: str | Path) -> str | None:
    return LANGUAGES.get(Path(path).suffix.lower())


@cache
def _parser(language: str) -> Any:
    return get_parser(language)


def parse(text: str, language: str) -> Any:
    return _parser(language).parse(text.encode("utf-8"))


def _text(node: Any) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None else ""


def fingerprint(node: Any) -> str:
    """The node's structure and tokens, blind to comments, layout and quote style."""
    if "comment" in node.type:
        return ""
    if node.child_count == 0:
        text = _text(node)
        if node.type in QUOTES or text in QUOTES:
            return ""
        return f"{node.type}:{text}"
    parts = [p for p in (fingerprint(c) for c in node.children) if p]
    return f"{node.type}({','.join(parts)})"


def _first(node: Any, types: tuple[str, ...]) -> Any:
    stack = [node]
    while stack:
        current = stack.pop(0)
        if current.type in types:
            return current
        stack.extend(current.named_children)
    return None


def _name(node: Any) -> str:
    named = node.child_by_field_name("name")
    if named is not None:
        return _text(named)
    declarator = node.child_by_field_name("declarator")
    if declarator is not None:
        found = _first(declarator, ("identifier", "field_identifier", "qualified_identifier"))
        return _text(found)
    found = _first(node, ("identifier", "type_identifier", "constant"))
    return _text(found) if found is not None and found.parent is node else ""


def _receiver(node: Any) -> str:
    receiver = node.child_by_field_name("receiver")
    found = _first(receiver, ("type_identifier",)) if receiver is not None else None
    return _text(found)


def _span(node: Any, outer: Any) -> tuple[int, int]:
    start = outer.start_point[0] + 1
    sibling = outer.prev_named_sibling
    while (
        sibling is not None
        and sibling.type in ("attribute_item", "decorator", "annotation")
        and sibling.end_point[0] + 1 >= start - 1
    ):
        start = sibling.start_point[0] + 1
        sibling = sibling.prev_named_sibling
    return start, outer.end_point[0] + 1


def _values(node: Any) -> list[tuple[str, Any]]:
    if node.type in ("const_declaration", "var_declaration"):
        return [(_name(spec), spec) for spec in node.named_children if spec.type.endswith("_spec")]
    if node.type in ("lexical_declaration", "variable_declaration"):
        return [(_name(d), node) for d in node.named_children if d.type == "variable_declarator"]
    if node.type == "type_declaration":
        return [
            (_name(spec), spec if len(node.named_children) > 1 else node)
            for spec in node.named_children
            if spec.type in ("type_spec", "type_alias")
        ]
    if node.type in ("expression_statement", "assignment") and node.named_children:
        inner = node if node.type == "assignment" else node.named_children[0]
        if inner.type == "assignment":
            left = inner.child_by_field_name("left")
            if left is not None and left.type == "identifier":
                return [(_text(left), node)]
    return []


def definitions(text: str, language: str) -> list[Definition]:
    """Top-level definitions and the methods inside types, with their line spans."""
    tree = parse(text, language)
    found: list[Definition] = []
    imports: list[Any] = []

    def add(name: str, kind: str, node: Any, outer: Any) -> None:
        if name:
            start, end = _span(node, outer)
            found.append(Definition(name, kind, start, end, fingerprint(outer)))

    def visit(node: Any, parent: str, depth: int) -> None:
        outer = node
        if node.type in WRAPPERS:
            inner = [c for c in node.named_children if c.type not in ("decorator", "comment")]
            if not inner:
                return
            node = inner[-1]
        if node.type in IMPORTS and depth == 0:
            imports.append(outer)
            return
        if node.type in FUNCTIONS:
            owner = parent or _receiver(node)
            add(f"{owner}.{_name(node)}" if owner else _name(node), "function", node, outer)
            return
        if node.type in TYPES:
            name = _name(node)
            add(f"{parent}.{name}" if parent else name, "type", node, outer)
            body = node.child_by_field_name("body") or next(
                (c for c in node.named_children if c.type in BODIES), None
            )
            if body is not None and depth < 2:
                for child in body.named_children:
                    visit(child, name, depth + 1)
            return
        if node.type == "impl_item":
            target = _text(node.child_by_field_name("type"))
            body = node.child_by_field_name("body")
            for child in body.named_children if body is not None else []:
                visit(child, target, depth + 1)
            return
        if node.type in VALUES:
            add(_name(node), "value", node, outer)
            return
        if depth == 0:
            kind = "type" if node.type == "type_declaration" else "value"
            for name, spec in _values(node):
                add(name, kind, spec, spec if spec is not node else outer)

    for child in tree.root_node.named_children:
        visit(child, "", 0)
    if imports:
        start, end = imports[0].start_point[0] + 1, imports[-1].end_point[0] + 1
        found.insert(
            0,
            Definition(
                "<imports>", "imports", start, end, "|".join(fingerprint(n) for n in imports)
            ),
        )
    return found


def errors(text: str, language: str, limit: int = 3) -> list[str]:
    """Where the parser could not make sense of the file, by line."""
    tree = parse(text, language)
    if not tree.root_node.has_error:
        return []
    found = []
    stack = [tree.root_node]
    while stack and len(found) < limit:
        node = stack.pop(0)
        if node.type == "ERROR" or node.is_missing:
            what = f"missing {node.type}" if node.is_missing else "unexpected code"
            found.append(f"line {node.start_point[0] + 1}: {what}")
            continue
        if node.has_error:
            stack.extend(node.children)
    return found or ["the file does not parse"]


def same_code(before: str, after: str, language: str) -> bool:
    return fingerprint(parse(before, language).root_node) == fingerprint(
        parse(after, language).root_node
    )


__all__ = [
    "LANGUAGES",
    "Definition",
    "definitions",
    "errors",
    "fingerprint",
    "language_of",
    "parse",
    "same_code",
]
