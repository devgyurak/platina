#!/usr/bin/env bash
# Spike 0009: does an inline-typed `.py` library give the verdicts its `.pyi` stub gave?
# For each pinned set of spikes 0001 (round 2), 0006 and 0007 (main and round 6): copy the set
# twice - once with the stubs as they are, once with every stub converted by make_py.py - run
# the same `tools.typetests` command on both, and diff every error (file, line, checker, code).
# Run from the repository root. Output: results/.
set -euo pipefail
D=spikes/0009-inline-library-parity
R=$D/results
rm -rf "$R" && mkdir -p "$R"
{ uv run python -V; uv run pyright --version; uv run mypy --version; } >"$R/versions.txt"

errors() { # $1 dir, rest: files -> "file line checker code" per error, sorted
  local dir=$1; shift
  (cd "$dir" && uv run pyright --outputjson "$@" 2>/dev/null || test $? -eq 1) | uv run python -c '
import json, sys
for x in json.load(sys.stdin)["generalDiagnostics"]:
    if x["severity"] == "error":
        print(x["file"].rsplit("/", 1)[-1], x["range"]["start"]["line"] + 1, "pyright", x.get("rule", "<none>"))'
  (cd "$dir" && uv run mypy --strict --show-error-codes --no-incremental "$@" 2>&1 || test $? -eq 1) \
    | sed -nE 's/^([^:]+):([0-9]+): error: .*\[([a-z0-9-]+)\]$/\1 \2 mypy \3/p'
}

run_set() { # $1 name, $2 source dir, $3 stub names (space-separated), rest: checked files
  local name=$1 src=$2 stubs=$3; shift 3
  local A=$R/$name/pyi B=$R/$name/py
  mkdir -p "$A" "$B"
  cp "$src"/*.py "$A/"; cp "$src"/*.py "$B/"
  for s in $stubs; do
    cp "$src/$s.pyi" "$A/"
    uv run python "$D/make_py.py" "$src/$s.pyi" "$B/$s.py"
  done
  local fa=() fb=()
  for f in "$@"; do
    case $f in *.pyi) fa+=("$A/$f"); fb+=("$B/${f%.pyi}.py") ;; *) fa+=("$A/$f"); fb+=("$B/$f") ;; esac
  done
  echo "== $name: stubs as .pyi" | tee -a "$R/typetests.txt"
  uv run python -m tools.typetests "${fa[@]}" 2>&1 | tee -a "$R/typetests.txt" || true
  echo "== $name: stubs as .py" | tee -a "$R/typetests.txt"
  uv run python -m tools.typetests "${fb[@]}" 2>&1 | tee -a "$R/typetests.txt" || true
  local la=() lb=()
  for f in "$@"; do la+=("$f"); case $f in *.pyi) lb+=("${f%.pyi}.py") ;; *) lb+=("$f") ;; esac; done
  errors "$A" "${la[@]}" | sed -E 's/\.pyi /.py /' | sort -u >"$R/$name/errors-pyi.txt"
  errors "$B" "${lb[@]}" | sort -u >"$R/$name/errors-py.txt"
  echo "== $name: errors only with .pyi / only with .py" | tee -a "$R/diff.txt"
  comm -23 "$R/$name/errors-pyi.txt" "$R/$name/errors-py.txt" | sed 's/^/  pyi-only /' | tee -a "$R/diff.txt"
  comm -13 "$R/$name/errors-pyi.txt" "$R/$name/errors-py.txt" | sed 's/^/  py-only  /' | tee -a "$R/diff.txt"
  echo "  ($(wc -l <"$R/$name/errors-pyi.txt") errors with .pyi, $(wc -l <"$R/$name/errors-py.txt") with .py)" | tee -a "$R/diff.txt"
}

S1=spikes/0001-type-surface/round2
run_set s0001-final "$S1" "lib_final lib_final_declared" \
  lib_final.pyi lib_final_declared.pyi domain_final.py domain_final_declared.py \
  pass_final.py fail_final.py pass_final_declared.py fail_final_declared.py \
  pass_variance.py fail_variance.py

S6=spikes/0006-parent-fk-and-column-operands
run_set s0006 "$S6" "lib" lib.pyi domain.py domain_final_declared.py \
  pass_parent_fk.py fail_parent_fk.py pass_operands.py fail_operands.py \
  pass_observed.py fail_observed.py pass_final_declared.py fail_final_declared.py

S7=spikes/0007-phase-1a-type-shapes
UC="uc01_payment.py uc02_refund.py uc03_coupon_checkout.py uc04_stock_allocation.py uc05_seat_hold.py
uc06_order_merge.py uc07_expire_orders.py uc08_transfer_a.py uc08_transfer_b.py uc09_profile_edit.py
uc10_payment_approval.py"
# shellcheck disable=SC2086
run_set s0007 "$S7" "lib" lib.pyi domain.py pass_shapes.py fail_shapes.py probe_runtime_only.py $UC

# round 6: the main directory with round6/ laid over it, as spike 0007's run.sh builds it
O=$R/s0007-r6-src && mkdir -p "$O"
cp "$S7"/*.py "$S7/lib.pyi" "$O/" && cp "$S7"/round6/*.py "$S7/round6/lib.pyi" "$O/"
# shellcheck disable=SC2086
run_set s0007-r6 "$O" "lib" lib.pyi domain.py pass_shapes.py fail_shapes.py probe_runtime_only.py \
  pass_r6.py fail_r6.py $UC
