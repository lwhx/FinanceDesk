from alembic import context
from backend.db import make_engine, metadata
from backend.legacy_migration import pre_migrate_normalize


def run():
    if context.is_offline_mode():
        raise RuntimeError("Offline SQLite migrations are not supported")
    engine = make_engine()
    pre_migrate_normalize(engine)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
