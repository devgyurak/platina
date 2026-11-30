"""Spike 0008: build the variant stubs from base/lib.pyi (spike 0007 round 6) into results/<variant>/ (git-ignored). Every added or
changed line carries `# [0008]`. Run from this directory: `uv run python make_variants.py`."""

import re
import shutil
from pathlib import Path

HERE = Path(__file__).parent
BASE = (HERE / "base" / "lib.pyi").read_text()
OPS = ("__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__")
IN_ANCHOR = '    ) -> Pred[_O_co]: ...  # [0007] #59 "needs an `in_` operand"\n'
IS_NULL = (
    "    # [0008] V-A: explicit null tests, only on a nullable column (self type `U | None`)\n"
    "    def is_null[U](self: Column[_O_co, U | None], /) -> Pred[_O_co]: ...  # [0008]\n"
    "    def is_not_null[U](self: Column[_O_co, U | None], /) -> Pred[_O_co]: ...  # [0008]\n"
)


def once(src: str, old: str, new: str) -> str:
    assert src.count(old) == 1, old
    return src.replace(old, new)


def variant_a(src: str) -> str:
    return once(src, IN_ANCHOR, IN_ANCHOR + IS_NULL)


def first_overload(op: str) -> str:
    # the first overload line of each operator in Column (the decorator line before `def op[O2](`)
    return f"    def {op}[O2](  # [0007] from spike 0006\n        self, other: Column[O2, _T], /\n"


def variant_b(src: str) -> str:
    """V-A plus a deprecated `None` overload in front of each operator's overloads."""
    src = variant_a(src)
    src = once(
        src,
        "from uuid import UUID\n",
        "from uuid import UUID\nfrom warnings import deprecated  # [0008]\n",
    )
    for op in OPS:
        pat = re.compile(r"(    @overload[^\n]*\n)(" + re.escape(first_overload(op)) + ")")
        m = list(pat.finditer(src))
        assert len(m) == 1, op
        dec = m[0].group(1)
        ignore = "  # type: ignore[override]" if op in ("__eq__", "__ne__") else ""
        added = (
            f"    @overload{ignore}  # [0008] V-B\n"
            f'    @deprecated("compare with None through is_null() / is_not_null()")  # [0008] V-B\n'
            f"    def {op}(self, other: None, /) -> Pred[_O_co]: ...  # [0008] V-B\n"
        )
        # the original first overload keeps its decorator but loses the override ignore (moved up)
        dec2 = dec.replace("  # type: ignore[override]  # finding L2", "")
        src = src[: m[0].start()] + added + dec2 + m[0].group(2) + src[m[0].end() :]
    return src


def variant_d(src: str, ops: tuple[str, ...] = OPS) -> str:
    """V-A plus a `None` overload that returns a type that is not a predicate (V-D6: on `==` and
    `!=` only, after the independent reproduction)."""
    src = variant_a(src)
    src = once(
        src,
        "class Op[O]:\n",
        "class NullComparison:  # [0008] V-D: what `col == None` gives; not a Pred\n"
        '    """[0008] Not an Expr: rejected wherever a predicate is required."""\n\n'
        "class Op[O]:\n",
    )
    for op in ops:
        pat = re.compile(r"(    @overload[^\n]*\n)(" + re.escape(first_overload(op)) + ")")
        m = list(pat.finditer(src))
        assert len(m) == 1, op
        ignore = "  # type: ignore[override]" if op in ("__eq__", "__ne__") else ""
        added = (
            f"    @overload{ignore}  # [0008] V-D\n"
            f"    def {op}(self, other: None, /) -> NullComparison: ...  # [0008] V-D\n"
        )
        dec2 = m[0].group(1).replace("  # type: ignore[override]  # finding L2", "")
        src = src[: m[0].start()] + added + dec2 + m[0].group(2) + src[m[0].end() :]
    return src


ORDER_OPS = ("__lt__", "__le__", "__gt__", "__ge__")


def variant_dp(src: str) -> str:
    """V-D': V-D with the ordering `None` overloads restricted to nullable columns (self type), so
    a non-null column keeps today's operator error (architect review)."""
    src = variant_d(src)
    for op in ORDER_OPS:
        src = once(
            src,
            f"    def {op}(self, other: None, /) -> NullComparison: ...  # [0008] V-D\n",
            f"    def {op}[U](self: Column[_O_co, U | None], other: None, /) -> NullComparison: ...  # [0008] V-D'\n",
        )
    return src


def variant_e(src: str, nullable_forms: bool = True) -> str:
    """V-E: V-D' plus first overloads that send ordering on an enum column (decision 3) and every
    comparison on a dataclass-like value column (decision 4) to non-predicate types. V-E' drops the
    `V | None` / `E | None` self forms (mypy ignores the bound there)."""
    src = variant_dp(src)
    src = once(
        src,
        "from uuid import UUID\n",
        "from enum import Enum  # [0008] V-E\nfrom uuid import UUID\nfrom _typeshed import DataclassInstance  # [0008] V-E\n",
    )
    src = once(
        src,
        "class Op[O]:\n",
        "class EnumOrdering:  # [0008] V-E: what ordering on an enum column gives; not a Pred\n"
        '    """[0008] Not an Expr."""\n\n'
        "class ValueComparison:  # [0008] V-E: a comparison on an embedded value column; not a Pred\n"
        '    """[0008] Not an Expr."""\n\n'
        "class Op[O]:\n",
    )
    for op in OPS:
        anchor = (
            f"    def {op}[U](self: Column[_O_co, U | None], other: None, /) -> NullComparison: ...  # [0008] V-D'\n"
            if op in ORDER_OPS
            else f"    def {op}(self, other: None, /) -> NullComparison: ...  # [0008] V-D\n"
        )
        add = (
            "    @overload  # [0008] V-E\n"
            f"    def {op}[V: DataclassInstance](self: Column[_O_co, V], other: object, /) -> ValueComparison: ...  # [0008] V-E\n"
        )
        if nullable_forms:
            add += (
                "    @overload  # [0008] V-E\n"
                f"    def {op}[V: DataclassInstance](self: Column[_O_co, V | None], other: object, /) -> ValueComparison: ...  # [0008] V-E\n"
            )
        if op in ORDER_OPS:
            add += (
                "    @overload  # [0008] V-E\n"
                f"    def {op}[E: Enum](self: Column[_O_co, E], other: object, /) -> EnumOrdering: ...  # [0008] V-E\n"
            )
            if nullable_forms:
                add += (
                    "    @overload  # [0008] V-E\n"
                    f"    def {op}[E: Enum](self: Column[_O_co, E | None], other: object, /) -> EnumOrdering: ...  # [0008] V-E\n"
                )
        src = once(src, anchor, anchor + add)
    return src


def variant_f(src: str) -> str:
    """V-F (the reproduction's E9, round 2): V-D6 plus first overloads keyed on the OTHER
    operand's type - `other: DataclassInstance` on all six operators (decision 4) and
    `other: Enum` on the four ordering ones (decision 3) - returning non-predicate types. mypy
    needs `# type: ignore[overload-overlap]` on them (an enum or a value is also a `_T`)."""
    src = variant_d(src, ("__eq__", "__ne__"))
    src = once(
        src,
        "from uuid import UUID\n",
        "from enum import Enum  # [0008] V-F\nfrom uuid import UUID\nfrom _typeshed import DataclassInstance  # [0008] V-F\n",
    )
    src = once(
        src,
        "class Op[O]:\n",
        "class ValueComparison:  # [0008] V-F: a comparison with a value object; not a Pred\n"
        '    """[0008] Not an Expr."""\n\n'
        "class EnumOrdering:  # [0008] V-F: ordering against an enum member; not a Pred\n"
        '    """[0008] Not an Expr."""\n\n'
        "class Op[O]:\n",
    )
    ign = "  # type: ignore[overload-overlap]  # [0008] V-F"
    for op in ("__eq__", "__ne__"):
        old = f"    @overload  # type: ignore[override]  # [0008] V-D\n    def {op}(self, other: None, /)"
        new = (
            f"    @overload  # type: ignore[override]  # [0008] V-F\n"
            f"    def {op}(self, other: DataclassInstance, /) -> ValueComparison: ...{ign}\n"
            f"    @overload  # [0008] V-D\n    def {op}(self, other: None, /)"
        )
        src = once(src, old, new)
    for op in ORDER_OPS:
        first = f"    @overload  # [0007] from spike 0006\n{first_overload(op)}"
        add = (
            f"    @overload  # [0008] V-F\n    def {op}(self, other: DataclassInstance, /) -> ValueComparison: ...{ign}\n"
            f"    @overload  # [0008] V-F\n    def {op}(self, other: Enum, /) -> EnumOrdering: ...{ign}\n"
        )
        src = once(src, first, add + first)
    return src


NULLABLE = '''
class NullableColumn(Column[_O_co, _T | None], Generic[_O_co, _T]):  # noqa: UP046  # [0008] V-C
    """[0008] V-C: class access of a nullable `Col[T | None]` field. The value overloads take a
    `T`, never `None`; the column overloads are Column's. Only this type has the null tests."""

    def is_null(self, /) -> Pred[_O_co]: ...  # [0008]
    def is_not_null(self, /) -> Pred[_O_co]: ...  # [0008]
'''


def nullable_ops() -> str:
    out = []
    for op in OPS:
        ign = "  # type: ignore[override]"  # LSP: narrower than Column (all six)
        out += [
            f"    @overload{ign}  # [0008]",
            f"    def {op}[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...  # [0008]",
            "    @overload  # [0008]",
            f"    def {op}[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...  # [0008]",
            "    @overload  # [0008]",
            f"    def {op}(self, other: _T, /) -> Pred[_O_co]: ...  # pyright: ignore[reportIncompatibleMethodOverride]  # [0008]",
        ]
    return "\n".join(out) + "\n"


def variant_c(src: str) -> str:
    src = once(
        src,
        '_O_inv = TypeVar("_O_inv")',
        NULLABLE + nullable_ops() + '\n_O_inv = TypeVar("_O_inv")',
    )
    return once(
        src,
        "class Col[T]:\n    @overload\n",
        "class Col[T]:\n"
        "    @overload  # [0008] V-C: a nullable field's class access\n"
        "    def __get__[O, U](self: Col[U | None], instance: None, owner: type[O], /) -> NullableColumn[O, U]: ...  # [0008]\n"
        "    @overload\n",
    )


for name, fn in {
    "va": variant_a,
    "vb": variant_b,
    "vc": variant_c,
    "vd": variant_d,
    "vdp": variant_dp,
    "ve": variant_e,
    "vep": lambda src: variant_e(src, nullable_forms=False),
    "vd6": lambda src: variant_d(src, ("__eq__", "__ne__")),
    "vf": variant_f,
}.items():
    d = HERE / "results" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "lib.pyi").write_text(fn(BASE))
    shutil.copy(HERE / "base" / "domain.py", d / "domain.py")
