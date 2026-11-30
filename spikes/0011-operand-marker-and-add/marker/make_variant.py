"""Patch the scratch worktree into marker variant V1 (one covariant Expr[O]) or V2 (Expr + OwnedExpr[O]).

Usage: make_variant.py WORKTREE V1|V2 MARKER_DIR/pass_marker.py  (the templates are `*.py.tmpl`)
"""

import pathlib
import subprocess
import sys

wt = pathlib.Path(sys.argv[1])
variant = sys.argv[2]
subprocess.run(["git", "-C", str(wt), "checkout", "-q", "--", "."], check=True)
subprocess.run(["git", "-C", str(wt), "clean", "-q", "-fd", "tests/typing"], check=True)

nodes = wt / "src/platina/core/expr/nodes.py"
s = (
    nodes.read_text()
    .replace("class Expr:", "class Node:")
    .replace("class ServerNow(Expr):", "class ServerNow(Node):")
    .replace("def server_now() -> Expr:", "def server_now() -> Node:")
)
nodes.write_text(s)
for f in ["src/platina/core/model/specifiers.py", "src/platina/core/model/fields.py"]:
    p = wt / f
    p.write_text(
        p.read_text()
        .replace(
            "from platina.core.expr.nodes import Expr", "from platina.core.expr.nodes import Node"
        )
        .replace("server_default: Expr", "server_default: Node")
    )

head = 'from typing import Generic, TypeVar\n\n_O_co = TypeVar("_O_co", covariant=True)\n\n\n'
if variant == "V1":
    operand = (
        head
        + "class Expr(Generic[_O_co]):  # noqa: UP046\n    __slots__ = ()\n\n\nclass Ordering(Expr[_O_co]):\n    __slots__ = ()\n"
    )
    owned = "Expr"
else:
    operand = (
        head
        + "class Expr:\n    __slots__ = ()\n\n\nclass OwnedExpr(Expr, Generic[_O_co]):  # noqa: UP046\n    __slots__ = ()\n\n\nclass Ordering(OwnedExpr[_O_co]):\n    __slots__ = ()\n"
    )
    owned = "OwnedExpr"
(wt / "src/platina/core/expr/operand.py").write_text('"""Probe."""\n\n' + operand)

pred = wt / "src/platina/core/expr/pred.py"
s = pred.read_text().replace(
    "from typing import Generic, TypeVar\n",
    f"from typing import Generic, TypeVar\n\nfrom platina.core.expr.operand import {owned}\n",
)
s = s.replace("class Pred(Generic[_O_co]):", f"class Pred({owned}[_O_co]):")
pred.write_text(s)

fields = wt / "src/platina/core/model/fields.py"
s = fields.read_text()
s = s.replace(
    "from platina.core.expr.refs import ColumnRef\n",
    f"from platina.core.expr.operand import Ordering, {owned}\nfrom platina.core.expr.refs import ColumnRef\nfrom platina.core.changes.types import Op\n",
)
s = s.replace(
    "class Column(Generic[_O_co, _T]):", f"class Column({owned}[_O_co], Generic[_O_co, _T]):"
)
s = s.replace(
    '''    def __repr__(self) -> str:
        return f"<Column {_field_label(self.__platina_ref__)}>"''',
    """    def __repr__(self) -> str:
        return f"<Column {_field_label(self.__platina_ref__)}>"

    def to(self, value: _T, /) -> Op[_O_co]:
        raise NotImplementedError

    def path[U](self, field: Column[_T, U], /) -> Column[_O_co, U]:
        raise NotImplementedError

    def desc(self) -> Ordering[_O_co]:
        raise NotImplementedError""",
    1,
)
fields.write_text(s)

any_ = "Expr[object]" if variant == "V1" else "Expr"
for name in ["pass_marker.py", "fail_marker.py"]:
    body = (pathlib.Path(sys.argv[3]).parent / f"{name}.tmpl").read_text()
    imp = "from platina.core.expr.operand import Expr" + (", OwnedExpr" if variant == "V2" else "")
    (wt / "tests/typing" / name).write_text(
        body.replace("OWNED", owned).replace("ANY_EXPR", any_).replace("IMPORT_MARKER", imp)
    )
