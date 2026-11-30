# ruff: noqa: E711 - comparisons with None are what this spike probes
"""Spike 0008: misuse under V-D6 (V-A plus `None` overloads on `==` / `!=` only); every marked line must fail in both checkers."""

from domain import Item, Money, Order, Payment
from lib import Check

# fmt: off
Order.number.is_null()                       # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: not nullable
Order.status.is_not_null()                   # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: not nullable (enum)
Order.total.is_null()                        # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: not nullable (embedded)
Order.total.path(Money.amount).is_null()     # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: not nullable (path)
Item.order_id.is_null()                      # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: not nullable (parent_fk)
Payment.method.is_not_null()                 # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: not nullable (enum)
Order.where(Order.paid_with == None)         # expect-error[reportArgumentType, arg-type]: == None is not a predicate
Order.where(Order.paid_with != None)         # expect-error[reportArgumentType, arg-type]: != None is not a predicate
Order.where(Order.number == None)            # expect-error[reportArgumentType, arg-type]: == None is not a predicate
Check(lambda: Order.paid_at == None)         # expect-error[reportArgumentType, arg-type, return-value]: == None is not a predicate
assert Order.expires_at >= None               # expect-error[reportOperatorIssue, operator]: non-null ordering against None stays an operator error
# fmt: on
