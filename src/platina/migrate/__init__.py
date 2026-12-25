"""Shell: schema tooling. ``internal`` creates Platina's own tables and ``expiry``
removes old rows from them; neither needs an extra (ADR-0009).
The rest is the optional extra ``platina[migrate]``: the sealed entity map -> SQLAlchemy
``MetaData``, Alembic, drift checks; the only package that may import sqlalchemy/alembic (guard
A103), and never from this module.
"""

from platina.migrate.expiry import expire_events, expire_runs
from platina.migrate.internal import apply_internal_schema, internal_schema_version

__all__ = ["apply_internal_schema", "expire_events", "expire_runs", "internal_schema_version"]
