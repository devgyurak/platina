"""The declared tables without a migration, for a test database (#27)."""

from platina.core.schema.entities import EntityMap
from platina.migrate.catalog import verbatim
from platina.migrate.connecting import connected
from platina.migrate.metadata import TRIGGERS, metadata


def create_tables(dsn: str, entities: EntityMap, /) -> None:
    """The tables, constraints, indexes and triggers that ``platina migrate`` would create."""
    made = metadata(entities)
    with connected(dsn) as connection:
        made.create_all(connection)
        for trigger in made.info[TRIGGERS].values():
            for statement in trigger.create():
                connection.execute(verbatim(statement))
        connection.commit()
