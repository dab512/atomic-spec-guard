"""Tree-sitter source facts for Kotlin and Swift (no project/compiler invocation)."""

from bisect import bisect_right
from functools import lru_cache
import re


# atomic-spec://SKSTORE-ATOMIC-GUARD-001/DR-8
# Загружаем грамматику только для выбранного языка; Python-only установка остаётся независимой.
@lru_cache(maxsize=2)
def grammar(swift):
    from tree_sitter import Language

    if swift:
        import tree_sitter_swift as binding
    else:
        import tree_sitter_kotlin as binding
    return Language(binding.language())


FUNCTIONS = set(
    "function_declaration protocol_function_declaration secondary_constructor init_declaration deinit_declaration anonymous_function getter setter computed_getter computed_setter subscript_declaration".split()
)
TYPES = set(
    "class_declaration protocol_declaration object_declaration type_alias typealias_declaration companion_object".split()
)
DECISIONS = set(
    "if_expression if_statement when_entry switch_entry for_statement while_statement repeat_while_statement do_while_statement catch_block".split()
)
COMMENTS = {"line_comment", "block_comment", "comment", "multiline_comment"}


# atomic-spec://SKSTORE-ATOMIC-GUARD-001/DR-8
# Позиции относятся к исходным байтам UTF-8; кириллица перед блоком не сдвигает принадлежность комментария.
def span(first, last):
    return dict(
        start=first.start_point.row + 1,
        column=first.start_point.column + 1,
        end=last.end_point.row + 1,
        end_column=last.end_point.column + 1,
        start_offset=first.start_byte,
        end_offset=last.end_byte,
        offset_encoding="utf-8",
    )


# atomic-spec://SKSTORE-ATOMIC-GUARD-001/DR-3
# Только синтаксические токены комментариев образуют непрерывную группу с пояснением.
def notes(groups, parse_annotation):
    result = []
    for group in groups:
        lines = []
        for n in group:
            content = n.text.decode()
            if content.startswith("//"):
                content = content.lstrip("/")
            else:
                content = content[2:-2].lstrip("*")
            lines.extend(line.strip().lstrip("*").strip() for line in content.splitlines())
        refs, prose = parse_annotation(lines)
        if refs:
            result.append(
                dict(
                    kind="CommentGroup",
                    name="file annotation",
                    refs=refs,
                    description=prose,
                    comment_column=group[0].start_point.column + 1,
                    **span(group[0], group[-1]),
                )
            )
    return result


# atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-4
# Однострочный блочный комментарий внутри заголовка относится только к объявлению с этим ключевым словом и именем.
def kotlin_inline_annotation(node, name, source, annotations, ends):
    if name is None:
        return None
    keyword = next((child for child in node.children if child.type in {"fun", "class", "interface", "object"}), None)
    if keyword is None or keyword.end_point.row != name.start_point.row:
        return None
    idx = bisect_right(ends, name.start_byte) - 1
    if idx < 0:
        return None
    note = annotations[idx]
    start, end = note["start_offset"], note["end_offset"]
    if (
        note["start"] != note["end"]
        or note["start"] != name.start_point.row + 1
        or start < keyword.end_byte
        or not source[start:end].startswith(b"/*")
        or source[keyword.end_byte : start].strip()
        or source[end : name.start_byte].strip()
    ):
        return None
    return note


# atomic-spec://SKSTORE-ATOMIC-GUARD-001/AC-2
# Критерий самостоятельного теста относится к объявлению с тестовым атрибутом либо к методу XCTestCase.
def is_test(node, name):
    modifiers = next((c for c in node.named_children if c.type == "modifiers"), None)
    if modifiers:
        for attr in modifiers.named_children:
            if attr.type in {"annotation", "attribute"} and re.match(rb"@(?:[\w.]+\.)?Test\b", attr.text):
                return True
    if name.startswith("test") and node.parent and node.parent.parent:
        return any(
            c.type == "inheritance_specifier" and c.text.split(b".")[-1] == b"XCTestCase"
            for c in node.parent.parent.named_children
        )
    return False


# atomic-spec://SKSTORE-ATOMIC-GUARD-001/DR-8
# Неполное дерево не годится для проверки отсутствия разметки: возвращаем ошибку, а не частичный успех.
def mobile_source(item, parse_annotation):
    path = item["path"]
    try:
        from tree_sitter import Parser

        source = item["source"].encode()
        root = Parser(grammar(path.endswith(".swift"))).parse(source).root_node
    except (ImportError, ValueError, RuntimeError) as error:
        return {"path": path, "units": [], "error": str(error)}
    if root.has_error:
        problem = root
        while not (problem.is_error or problem.is_missing):
            child = next((c for c in problem.children if c.has_error or c.is_missing), None)
            if child is None:
                break
            problem = child
        return {
            "path": path,
            "units": [],
            "error": f"incomplete syntax at {problem.start_point.row + 1}:{problem.start_point.column + 1}",
        }

    # atomic-spec://SKSTORE-ATOMIC-GUARD-001/DR-2
    # Индекс объявлений и отпечаток токенов строятся без выполнения кода и без комментариев в семантическом diff.
    stack, declarations, groups, tokens, code_lines = [root], [], [], [], set()
    while stack:
        node = stack.pop()
        if node.type in COMMENTS:
            if (
                groups
                and groups[-1][0].start_point.row + 1 not in code_lines
                and node.start_point.row - groups[-1][-1].end_point.row <= 1
                and not source[groups[-1][-1].end_byte : node.start_byte].strip()
            ):
                groups[-1].append(node)
            else:
                groups.append([node])
            continue
        if node.type in FUNCTIONS or node.type in TYPES or node.type in DECISIONS:
            declarations.append(node)
        if node.child_count:
            stack.extend(reversed(node.children))
        elif node.end_byte > node.start_byte:
            tokens.append((node.type, node.text.decode()))
            code_lines.update(range(node.start_point.row + 1, node.end_point.row + 2))

    annotations = notes(groups, parse_annotation)
    ends = [a["end_offset"] for a in annotations]
    units = []
    for node in declarations:
        pos = span(node, node)
        idx = bisect_right(ends, node.start_byte) - 1
        note = annotations[idx] if idx >= 0 else None
        if note:
            start = note["start_offset"]
            if (
                pos["start"] - note["end"] > 1
                or source[source.rfind(b"\n", 0, start) + 1 : start].strip()
                or source[note["end_offset"] : node.start_byte].strip()
            ):
                note = None
        ident = node.child_by_field_name("name") or node.child_by_field_name("type")
        if note is None and not path.endswith(".swift"):
            note = kotlin_inline_annotation(node, ident, source, annotations, ends)
        name = ident.text.decode() if ident else node.type
        function = node.type in FUNCTIONS
        kind = "FunctionDeclaration" if function else "ClassDeclaration" if node.type in TYPES else node.type
        role = "scenario" if function and is_test(node, name) else "decision" if node.type in DECISIONS else ""
        units.append(
            dict(
                id=f"{path}:{kind}:{node.start_byte}:{node.end_byte}",
                kind=kind,
                role=role,
                name=name,
                ast_nodes=node.descendant_count,
                header_end=pos["start"],
                comment_start=note["start"] if note else pos["start"],
                comment_column=note["comment_column"] if note else 1,
                refs=note["refs"] if note else [],
                description=note["description"] if note else "",
                **pos,
            )
        )
    return dict(
        path=path,
        facts_version=2,
        units=units,
        tokens=tokens,
        annotations=annotations,
        code_lines=sorted(code_lines),
        generated=any(
            re.match(rb"^(?://+|/\*+)\s*(?:Code generated .* DO NOT EDIT\.|@generated\b)", n.text, re.I)
            for group in groups
            for n in group
        ),
    )
