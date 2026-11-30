#!/usr/bin/env bash
# Spike 0011. Usage: run.sh WORKTREE, where WORKTREE is a scratch `git worktree add --detach` of
# the commit the write-up names (the probes patch it; never point this at your checkout).
set -euo pipefail
WT=$(cd "$1" && pwd)
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
OUT="$HERE/results"
mkdir -p "$OUT"
cd "$WT"
run() { uv run --project "$REPO" "$@"; }
for V in V1 V2; do
  run python "$HERE/marker/make_variant.py" "$WT" "$V" "$HERE/marker/pass_marker.py"
  own=Expr; imp="from platina.core.expr.operand import Expr"
  if [ "$V" = V2 ]; then own=OwnedExpr; imp="$imp, OwnedExpr"; fi
  for f in extra_marker extra2_marker; do
    sed -e "s/OWNED/$own/g" -e "s/IMPORT_MARKER/$imp/" "$HERE/marker/$f.py.tmpl" > "tests/typing/$f.py"
  done
  echo "######## marker $V"
  run pyright tests/typing/pass_marker.py tests/typing/fail_marker.py tests/typing/extra_marker.py tests/typing/extra2_marker.py | tee "$OUT/marker-$V-pyright.txt" || true
  run mypy tests/typing/pass_marker.py tests/typing/fail_marker.py tests/typing/extra_marker.py tests/typing/extra2_marker.py | tee "$OUT/marker-$V-mypy.txt" || true
  rm tests/typing/*_marker.py
  echo "-- existing type tests with the marker as Column's base"
  run python -m tools.typetests | tee "$OUT/marker-$V-typetests.txt"
done
for SH in A B; do
  run python "$HERE/marker/make_variant.py" "$WT" V1 "$HERE/marker/pass_marker.py"
  run python "$HERE/add/patch_add.py" "$WT" "$SH"
  cp "$HERE/add/probe_add.py" tests/typing/probe_add.py
  run pyright tests/typing/probe_add.py --outputjson > "$OUT/add-$SH-pyright.json" || true
  run mypy tests/typing/probe_add.py > "$OUT/add-$SH-mypy.txt" || true
  echo "######## add shape $SH"
  run python "$HERE/tabulate.py" "$OUT/add-$SH-pyright.json" "$OUT/add-$SH-mypy.txt" tests/typing/probe_add.py | tee "$OUT/add-$SH-table.txt"
done
git -C "$WT" checkout -q -- . && git -C "$WT" clean -q -fd
