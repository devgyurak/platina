"""Patch the scratch worktree (already in marker variant V1) with one of two `.add()` shapes.

A: three self-type overloads (`Column[O, int]` / `float` / `Decimal`).
B: one constrained type variable `_N = TypeVar("_N", int, float, Decimal)`.
"""

import pathlib
import sys

wt = pathlib.Path(sys.argv[1])
shape = sys.argv[2]
fields = wt / "src/platina/core/model/fields.py"
s = fields.read_text()
if "from decimal import Decimal" not in s:
    s = s.replace(
        "import annotationlib\n", "import annotationlib\nfrom decimal import Decimal\n", 1
    )
if shape == "A":
    method = """
    @overload
    def add(self: Column[_O_co, int], delta: int, /) -> Op[_O_co]: ...
    @overload
    def add(self: Column[_O_co, float], delta: float, /) -> Op[_O_co]: ...
    @overload
    def add(self: Column[_O_co, Decimal], delta: Decimal, /) -> Op[_O_co]: ...
    def add(self, delta: object, /) -> Op[Any]:
        raise NotImplementedError
"""
else:
    s = s.replace(
        '_T = TypeVar("_T")\n', '_T = TypeVar("_T")\n_N = TypeVar("_N", int, float, Decimal)\n', 1
    )
    method = """
    def add(self: Column[_O_co, _N], delta: _N, /) -> Op[_O_co]:
        raise NotImplementedError
"""
s = s.replace(
    "    def desc(self) -> Ordering[_O_co]:",
    method.lstrip("\n") + "\n    def desc(self) -> Ordering[_O_co]:",
    1,
)
fields.write_text(s)
