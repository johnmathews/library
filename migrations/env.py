"""Alembic environment (async engine / asyncpg)."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from library.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

#: How long a migration's statement waits for a lock before it fails (#287).
#: Without it an ``ALTER`` queued behind a long transaction waits for ever, and
#: every query on that table queues behind the ``ALTER``: the app hangs. With
#: it the migration fails after a few seconds, the deploy stops before the new
#: containers start, and the old ones keep serving. Applied to every
#: connection the migrations open, at connect time, so no migration can opt
#: out by accident. ``tests/test_db_timeouts.py`` fails if it goes.
MIGRATION_LOCK_TIMEOUT: str = "5s"


def _database_url() -> str:
    """Resolve the URL migrations run as: explicit config, else the owner's.

    The owner's is ``LIBRARY_MIGRATE_DATABASE_URL``, falling back to
    ``LIBRARY_DATABASE_URL`` (``Settings.migrate_database_url``). Never the
    app role alone where both are set: ``library_app`` cannot create tables
    (docs/deployment.md §1.1.1).
    """
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    from library.config import get_settings

    return get_settings().migrate_database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode: emit SQL without a DBAPI."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an async engine and run migrations within a sync-adapted connection."""
    connectable = create_async_engine(
        _database_url(),
        poolclass=pool.NullPool,
        connect_args={"server_settings": {"lock_timeout": MIGRATION_LOCK_TIMEOUT}},
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
