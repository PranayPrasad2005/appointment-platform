from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from app.config import settings

config = context.config
url = settings.migrate_database_url

# Print "Running upgrade ..." (alembic.ini) for the alembic command only: a program that
# calls Alembic itself has no cmd_opts, and keeps its own logging.
if config.cmd_opts is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

if context.is_offline_mode():
    context.configure(url=url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
