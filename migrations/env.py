from alembic import context
from backend.db import make_engine, metadata
from backend.legacy_migration import pre_migrate_normalize


def schema_filter(connection):
    # SQLite reflection may miss the inline, unnamed UNIQUE declarations in
    # 0008. Only treat a matching, single-column table constraint as equivalent.
    legacy = {("admin_users", "username"), ("mcp_tokens", "token_hash")}

    def include(obj, name, type_, reflected, compare_to):
        if type_ != "unique_constraint" or reflected or compare_to is not None or name is not None:
            return True
        columns = list(obj.columns)
        if len(columns) != 1 or (obj.table.name, columns[0].name) not in legacy:
            return True
        existing = connection.exec_driver_sql("""
            SELECT 1 FROM pragma_index_list(?) AS idx
            JOIN pragma_index_info(idx.name) AS col
            WHERE idx."unique" = 1 AND idx.origin = 'u' AND idx.partial = 0
            GROUP BY idx.name HAVING count(*) = 1 AND min(col.name) = ?
        """, (obj.table.name, columns[0].name)).first()
        return existing is None

    return include


def run():
    if context.is_offline_mode():
        raise RuntimeError("Offline SQLite migrations are not supported")
    engine = make_engine()
    pre_migrate_normalize(engine)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata, render_as_batch=True,
                          include_object=schema_filter(connection))
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
