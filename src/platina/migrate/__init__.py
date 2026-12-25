"""Shell: schema tooling. ``internal`` creates Platina's own tables, ``expiry`` removes
old rows from them, ``consumers`` moves the consumers of the event log and ``jobs`` decides about
dead jobs; none needs an extra
(ADR-0009).
The rest is the optional extra ``platina[migrate]``: the sealed entity map -> SQLAlchemy
``MetaData``, Alembic, drift checks; the only package that may import sqlalchemy/alembic (guard
A103), and never from this module.
"""

from platina.migrate.consumers import ConsumerPlace, consumers, forget_consumer, skip_events
from platina.migrate.expiry import expire_events, expire_jobs, expire_runs
from platina.migrate.internal import apply_internal_schema, internal_schema_version
from platina.migrate.jobs import DeadJob, JobCount, count_jobs, dead_jobs, retry_job, skip_job

__all__ = [
    "ConsumerPlace",
    "DeadJob",
    "JobCount",
    "apply_internal_schema",
    "consumers",
    "count_jobs",
    "dead_jobs",
    "expire_events",
    "expire_jobs",
    "expire_runs",
    "forget_consumer",
    "internal_schema_version",
    "retry_job",
    "skip_events",
    "skip_job",
]
