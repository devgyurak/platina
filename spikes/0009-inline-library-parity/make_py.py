"""Spike 0009: turn a spike's `.pyi` stub into an inline-typed `.py` module, changing nothing a
caller can see.

- A body that is only `...` becomes `raise NotImplementedError` (a `.py` needs a real body; mypy
  reports `empty-body` otherwise). Class bodies that are only `...` stay.
- Each group of `@overload`s gets an implementation after its last overload, taking
  `*args: Any, **kwargs: Any` and returning `Any` (a `.py` must implement an overload).
- A parameter default `...` outside an overload becomes `_DEFAULT`, a module constant typed `Any`
  (a `.py` cannot default a `bool` parameter to `...`); callers see a default either way.
- Comments, suppressions and every other line are kept byte for byte.

Usage: python make_py.py IN.pyi OUT.py
"""

import ast
import sys
from pathlib import Path


def is_overload(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        (isinstance(d, ast.Name) and d.id == "overload")
        or (isinstance(d, ast.Attribute) and d.attr == "overload")
        for d in fn.decorator_list
    )


def ellipsis_body(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    b = fn.body
    if (
        len(b) == 2
        and isinstance(b[0], ast.Expr)
        and isinstance(b[0].value, ast.Constant)
        and isinstance(b[0].value.value, str)
    ):
        b = b[1:]
    return (
        len(b) == 1
        and isinstance(b[0], ast.Expr)
        and isinstance(b[0].value, ast.Constant)
        and b[0].value.value is Ellipsis
    )


def main() -> None:
    src = Path(sys.argv[1]).read_text()
    lines = src.splitlines(keepends=True)
    tree = ast.parse(src)
    # edits: (line_index, col, end_line_index, end_col, replacement) applied bottom-up
    edits: list[tuple[int, int, int, int, str]] = []
    inserts: list[tuple[int, str]] = []  # (after line index, text)

    def visit_body(body: list[ast.stmt]) -> None:
        groups: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit_body(node.body)
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            ov = is_overload(node)
            if ov:
                groups.setdefault(node.name, []).append(node)
            if ellipsis_body(node) and not ov:
                stmt = node.body[-1]
                edits.append(
                    (
                        stmt.lineno - 1,
                        stmt.col_offset,
                        stmt.end_lineno - 1,
                        stmt.end_col_offset,
                        "raise NotImplementedError",
                    )
                )
            if not ov:
                args = node.args
                defaults = [*args.defaults, *[d for d in args.kw_defaults if d is not None]]
                for d in defaults:
                    if isinstance(d, ast.Constant) and d.value is Ellipsis:
                        edits.append(
                            (
                                d.lineno - 1,
                                d.col_offset,
                                d.end_lineno - 1,
                                d.end_col_offset,
                                "_DEFAULT",
                            )
                        )
        for name, fns in groups.items():
            last = fns[-1]
            indent = " " * fns[0].col_offset
            first = fns[0].args.posonlyargs + fns[0].args.args
            is_method = bool(first) and first[0].arg in ("self", "cls")
            params = (
                f"{first[0].arg}, *args: Any, **kwargs: Any"
                if is_method
                else "*args: Any, **kwargs: Any"
            )
            extra = "".join(
                f"{indent}@{ast.unparse(d)}\n"
                for d in fns[0].decorator_list
                if not (isinstance(d, ast.Name) and d.id == "overload")
            )
            kw = "async def" if isinstance(fns[0], ast.AsyncFunctionDef) else "def"
            if extra.strip() == "@staticmethod":
                params = "*args: Any, **kwargs: Any"
            text = f"{extra}{indent}{kw} {name}({params}) -> Any:  # [0009] overload implementation\n{indent}    raise NotImplementedError\n"
            inserts.append((last.end_lineno - 1, text))

    visit_body(tree.body)
    # apply edits bottom-up so offsets stay valid (each edit is within one line here)
    for li, col, eli, ecol, rep in sorted(edits, reverse=True):
        assert li == eli, "multi-line ellipsis"
        s = lines[li]
        b = s.encode()
        lines[li] = (b[:col] + rep.encode() + b[ecol:]).decode()
    for li, text in sorted(inserts, reverse=True):
        lines.insert(li + 1, text)
    out = "".join(lines)
    # module header: Any and the default sentinel, after the docstring / leading comments
    header = "from typing import Any  # [0009]\n\n_DEFAULT: Any = object()  # [0009] stands in for a stub's `= ...` default\n"
    tree2 = ast.parse(out)
    first_import = next(n for n in tree2.body if isinstance(n, (ast.Import, ast.ImportFrom)))
    ol = out.splitlines(keepends=True)
    ol.insert(first_import.lineno - 1, header)
    Path(sys.argv[2]).write_text("".join(ol))


main()
