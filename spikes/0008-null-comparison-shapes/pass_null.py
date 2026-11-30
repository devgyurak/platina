"""Spike 0008: the shapes of V-D6 (V-A plus `None` overloads on `==` / `!=` only) that must pass, pinned with assert_type."""

from datetime import datetime
from typing import assert_type

from domain import Money, Order, Payment, PaymentMethod, User, Wallet
from lib import Column, NullComparison, Op, Pred, RowSet

# V-A: null tests on nullable columns
assert_type(Order.paid_with.is_null(), Pred[Order])
assert_type(Order.paid_at.is_not_null(), Pred[Order])
assert_type(Order.user_id.is_null(), Pred[Order])
assert_type(Payment.provider_ref.is_not_null(), Pred[Payment])
assert_type(User.default_address_id.is_null(), Pred[User])
assert_type(Order.where(Order.paid_with.is_null()), RowSet[Order])
# V-D6: `==` / `!=` with None is a NullComparison on every column
assert_type(Order.paid_with == None, NullComparison)  # noqa: E711 - the probe
assert_type(Order.paid_with != None, NullComparison)  # noqa: E711 - the probe
assert_type(Order.number == None, NullComparison)  # noqa: E711 - the probe
# Ordering a nullable column against None still types (decision 2 is rejected at run time only)
assert_type(Order.paid_at >= None, Pred[Order])
# Unchanged: #51's decided comparisons, NULL assignment, class access
assert_type(Order.paid_with == PaymentMethod.CARD, Pred[Order])
assert_type(Order.paid_at >= datetime(2026, 1, 1), Pred[Order])
assert_type(Order.user_id == Wallet.user_id, Pred[Order | Wallet])
assert_type(Wallet.user_id == Order.user_id, Pred[Wallet | Order])
assert_type(Order.total.path(Money.amount) == Order.total.path(Money.amount), Pred[Order])
assert_type(Order.paid_with.to(None), Op[Order])
assert_type(Order.paid_with, Column[Order, PaymentMethod | None])
