"""The Alembic environment of ``platina migrate``: ``platina.migrate.commands`` runs it and gives
it what it needs in ``Config.attributes``."""

from alembic import context

from platina.migrate.connecting import connected

options = context.config.attributes["options"]

if context.is_offline_mode():
    # "named": the text is not for a driver, which would read a percent sign as a parameter.
    context.configure(
        dialect_name="postgresql",
        dialect_opts={"paramstyle": "named"},
        literal_binds=True,
        **options,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    with connected(context.config.attributes["dsn"]) as connection:
        context.configure(connection=connection, **options)
        with context.begin_transaction():
            context.run_migrations()
