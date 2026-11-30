#!/usr/bin/env bash
# Spike 0008: every check of the write-up, from the repository root. Output: results/.
set -euo pipefail
D=spikes/0008-null-comparison-shapes
R=$D/results
mkdir -p "$R" && find "$R" -mindepth 1 -maxdepth 1 ! -name repro -exec rm -rf {} +  # keep the reproduction's files
{ uv run python -V; uv run pyright --version; uv run mypy --version; } >"$R/versions.txt"

# 1. Variant stubs from spike 0007's round-6 stub (base/), and each stub clean under both checkers.
uv run python "$D/make_variants.py"
for v in va vb vc vd vdp ve vep vd6 vf; do
  cp "$D/probe.py" "$R/$v/probe.py"
  (cd "$R/$v" && uv run pyright lib.pyi domain.py >"../$v-stub-pyright.txt" 2>&1 || test $? -eq 1)
  (cd "$R/$v" && uv run mypy --strict --show-error-codes --no-incremental lib.pyi domain.py \
    >"../$v-stub-mypy.txt" 2>&1 || test $? -eq 1)
  # 2. The probe under the project configuration (pyright strict for spikes/, mypy --strict).
  (cd "$R/$v" && uv run pyright --outputjson probe.py >"../$v-probe-pyright.json" 2>/dev/null || test $? -eq 1)
  (cd "$R/$v" && uv run mypy --strict --show-error-codes --no-incremental probe.py \
    >"../$v-probe-mypy.txt" 2>&1 || test $? -eq 1)
done
# 3. V-B only: mypy reports @deprecated only with the `deprecated` error code enabled.
(cd "$R/vb" && uv run mypy --strict --show-error-codes --no-incremental --enable-error-code deprecated \
  probe.py >"../vb-probe-mypy-deprecated.txt" 2>&1 || test $? -eq 1)

# 4. Regression: spike 0007's round-6 build (every pinned pass/fail file and the ten use cases)
#    against each variant stub. Each must end like the base run: 0 problem(s).
S=spikes/0007-phase-1a-type-shapes
for v in base va vc vd vdp ve vep vd6 vf; do
  B=$R/regress-$v
  L=$R/$v/lib.pyi; [ "$v" = base ] && L=$D/base/lib.pyi
  rm -rf "$B" && mkdir -p "$B"
  cp "$S"/*.py "$B/" && cp "$S"/round6/*.py "$B/"
  cp "$L" "$B/lib.pyi"
  uv run python -m tools.typetests "$B/lib.pyi" "$B/domain.py" "$B/pass_shapes.py" \
    "$B/fail_shapes.py" "$B/probe_runtime_only.py" "$B/pass_r6.py" "$B/fail_r6.py" \
    "$B/uc01_payment.py" "$B/uc02_refund.py" "$B/uc03_coupon_checkout.py" \
    "$B/uc04_stock_allocation.py" "$B/uc05_seat_hold.py" "$B/uc06_order_merge.py" \
    "$B/uc07_expire_orders.py" "$B/uc08_transfer_a.py" "$B/uc08_transfer_b.py" \
    "$B/uc09_profile_edit.py" "$B/uc10_payment_approval.py" >"$R/regress-$v.txt" 2>&1 || true
done

# 4b. Regression: spike 0006's #51 operand tables against each stub. The base already reports four
#     problems (0006's domain declares `one_to_many(owned=True)` and expects `SetChange` from
#     `Order.where`, both changed by spike 0007); every variant must report exactly the same.
S6=spikes/0006-parent-fk-and-column-operands
for v in base va vc vd vdp ve vep vd6 vf; do
  B=$R/regress0006-$v
  L=$R/$v/lib.pyi; [ "$v" = base ] && L=$D/base/lib.pyi
  rm -rf "$B" && mkdir -p "$B"
  cp "$S6/domain.py" "$S6/pass_operands.py" "$S6/fail_operands.py" "$B/" && cp "$L" "$B/lib.pyi"
  uv run python -m tools.typetests "$B/lib.pyi" "$B/domain.py" "$B/pass_operands.py" \
    "$B/fail_operands.py" 2>&1 | sed "s|regress0006-$v/||" >"$R/regress0006-$v.txt" || true
done
for v in va vc vd vdp ve vep vd6 vf; do
  diff -q "$R/regress0006-base.txt" "$R/regress0006-$v.txt" && echo "0006 operands, $v: same as base"
done

# 5. The recommended shape (V-D6, which includes V-A) pinned with tools.typetests.
cp "$D/pass_null.py" "$D/fail_null.py" "$R/vd6/"
uv run python -m tools.typetests "$R/vd6/lib.pyi" "$R/vd6/domain.py" "$R/vd6/pass_null.py" \
  "$R/vd6/fail_null.py" 2>&1 | tee "$R/pinned-vd6.txt"

# 5b. V-A + V-D6 as an inline-typed .py implementation (the library is not a stub).
uv run pyright "$D/impl_check.py" >"$R/impl_check-pyright.txt" 2>&1 || test $? -eq 1
uv run mypy --strict --show-error-codes --no-incremental "$D/impl_check.py" >"$R/impl_check-mypy.txt" 2>&1 || test $? -eq 1

# 6. The tables of the write-up.
uv run python "$D/summarize.py" "$R" va vb vc vd vdp ve vep vd6 vf >"$R/summary.md"
