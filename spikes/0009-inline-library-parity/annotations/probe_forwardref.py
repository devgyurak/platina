"""Spike 0009 part 3: what `annotationlib` FORWARDREF gives for a field whose names are not all
defined yet (Python 3.14). Run: uv run python probe_forwardref.py"""

import annotationlib
from uuid import UUID


class Col[T]:
    pass


class Id[E](UUID):
    pass


class Order:
    user_id: Col[Id[User]]  # User is defined below
    later: Col[Later | None]  # Later is defined below
    plain: Col[int]
    missing: Col[Nowhere]  # noqa: F821 - never defined, on purpose
    nested_union: Col[Id[User] | None]


def show(label: str) -> None:
    ann = annotationlib.get_annotations(Order, format=annotationlib.Format.FORWARDREF)
    print(f"--- {label}")
    for k, v in ann.items():
        print(f"{k}: {v!r}  ({type(v).__name__})")
    try:
        print("VALUE:", annotationlib.get_annotations(Order, format=annotationlib.Format.VALUE))
    except NameError as e:
        print("VALUE: NameError", e)


show("before User and Later exist")


class User:
    pass


show("after User")


class Later:
    pass


show("after Later")
ann = annotationlib.get_annotations(Order, format=annotationlib.Format.FORWARDREF)
print("--- evaluate the forward ref of `later` now:", annotationlib.call_annotate_function)
fr = ann["later"]
print(type(fr), getattr(fr, "__forward_arg__", None))
print("evaluate():", fr.evaluate() if isinstance(fr, annotationlib.ForwardRef) else fr)
inner = ann["user_id"]
print("user_id args:", inner.__args__, inner.__args__[0].__args__)
