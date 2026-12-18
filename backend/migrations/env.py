from alembic import context
from sqlalchemy import text
from backend.app.db import Base, engine
from backend.app import auth, models  # register ORM metadata

if context.is_offline_mode():
    raise RuntimeError("The baseline requires a live schema inspection")

# Serialize concurrent deployment jobs in PostgreSQL and commit the migration
# atomically. SQLite is used solely by the isolated local verification flow.
with engine.begin() as connection:
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_advisory_xact_lock(638337105038)"))
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
