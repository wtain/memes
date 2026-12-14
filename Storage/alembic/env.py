import re
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

parent = Path(__file__).parent
sys.path.insert(0, str(parent))

# repo root, so `Storage` (this package) and the top-level `config` package
# (config/settings.py) both resolve unambiguously. Required because alembic's
# prepend_sys_path=. (in alembic.ini) puts Storage/ itself on sys.path (the
# documented workflow runs alembic from cwd=Storage/) — that alone makes
# Storage/config.py *also* importable under the bare name `config`, colliding
# with the real top-level config/ package. Storage/config.py's own
# `from config.settings import settings` would then resolve against itself
# (the shadowing bare "config" entry) instead of the real package, and crash
# with "'config' is not a package". Importing `Storage.config` explicitly
# here, with the repo root on sys.path ahead of Storage/, avoids the bare
# name entirely.
repo_root = parent.parent.parent
sys.path.insert(0, str(repo_root))

from Storage.config import DATABASE_URL

try:
    # Import assuming models are in root/models.py or root/models/
    from models import Base
except ImportError as e:
    print(e)
    raise

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config
# Migrations run on psycopg2. Name it: from SQLAlchemy 2.1 a bare postgresql:// URL means psycopg (v3).
sync_url = re.sub(r"^postgresql(\+\w+)?://", "postgresql+psycopg2://", DATABASE_URL)
config.set_main_option("sqlalchemy.url", sync_url)

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
