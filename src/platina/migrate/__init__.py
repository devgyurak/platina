"""Shell: schema tooling. ``internal`` creates Platina's own tables, ``expiry`` removes
old rows from them and ``consumers`` moves the consumers of the event log; none needs an extra
(ADR-0009).
The rest is the optional extra ``platina[migrate]``: the sealed entity map -> SQLAlchemy
``MetaData``, Alembic, drift checks; the only package that may import sqlalchemy/alembic (guard
A103), and never from this module.
"""

from platina.migrate.consumers import ConsumerPlace, consumers, forget_consumer, skip_events
from platina.migrate.expiry import expire_events, expire_runs
from platina.migrate.internal import apply_internal_schema, internal_schema_version

__all__ = [
    "ConsumerPlace",
    "apply_internal_schema",
    "consumers",
    "expire_events",
    "expire_runs",
    "forget_consumer",
    "internal_schema_version",
    "skip_events",
]
