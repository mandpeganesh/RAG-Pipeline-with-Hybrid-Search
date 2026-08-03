"""Alembic environment — sync psycopg engine, URL from Settings.

The database URL is never stored in alembic.ini.  It is always read from the
``DATABASE_URL`` environment variable via ``core.config.settings``.

asyncpg DSNs use the ``postgresql+asyncpg://`` scheme; Alembic's sync runner
needs ``postgresql+psycopg://``.  We swap the driver prefix automatically so
that the same env var works for both the application and migrations.

We deliberately use a *synchronous* engine here — Alembic's migration runner
is inherently synchronous, and wrapping it in asyncio adds complexity with no
benefit.
"""

from logging.config import fileConfig

import sqlalchemy as sa
from sqlalchemy import pool

from alembic import context

# ---------------------------------------------------------------------------
# Alembic config object — gives access to alembic.ini values.
# ---------------------------------------------------------------------------
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# ---------------------------------------------------------------------------
# Inject database URL from Settings, normalised to the sync psycopg driver.
# ---------------------------------------------------------------------------
from core.config import settings  # noqa: E402 — must follow fileConfig

_raw_url: str = settings.database_url.get_secret_value()
_sync_url = _raw_url.replace("postgresql+asyncpg://", "postgresql+psycopg://").replace(
    "postgresql+aiopg://", "postgresql+psycopg://"
)
config.set_main_option("sqlalchemy.url", _sync_url)

# ---------------------------------------------------------------------------
# Target metadata — import all models so they register with Base.metadata,
# then hand it to Alembic for autogenerate / alembic check support.
# ---------------------------------------------------------------------------
import core.db.models  # noqa: E402, F401 — registers all ORM classes with Base
from core.db.base import Base  # noqa: E402

target_metadata = Base.metadata


# ---------------------------------------------------------------------------
# Offline mode: emit SQL to stdout — no live DB connection required.
# ---------------------------------------------------------------------------
def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


# ---------------------------------------------------------------------------
# Online mode: run against a live synchronous psycopg connection.
# ---------------------------------------------------------------------------
def run_migrations_online() -> None:
    engine = sa.create_engine(
        _sync_url,
        poolclass=pool.NullPool,
    )
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
