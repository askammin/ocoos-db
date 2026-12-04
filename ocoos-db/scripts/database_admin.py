"""Database inspection, bounded maintenance, and local native snapshots."""
import sqlite3
from contextlib import closing
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from common import DatabaseError, identifier, publish_file, receipt, safe_destination
from jdbc import JDBCSource, connect, initialize, statement_limits
from sources import identify, source_file, sqlite_reader
from writers import backup_sqlite


LOCAL_BACKUPS = {"sqlite": "sqlite", "duckdb": "duckdb", "h2": "zip"}
NATIVE_BACKUPS = {**LOCAL_BACKUPS, "postgresql": "dump", "mysql": "sql"}

# Actions are fixed statements. Only validated and quoted table identifiers are substituted.
MAINTENANCE = {
    "sqlite": {
        "integrity": ("Check integrity", "PRAGMA main.integrity_check", False, False),
        "foreign-keys": ("Check foreign keys", "PRAGMA main.foreign_key_check", False, False),
        "analyze": ("Update table statistics", "ANALYZE {table}", True, True),
        "reindex": ("Rebuild table indexes", "REINDEX {table}", True, True),
        "vacuum": ("Reclaim unused file space", "VACUUM", True, False),
    },
    "duckdb": {
        "analyze": ("Update database statistics", "ANALYZE", True, False),
        "checkpoint": ("Checkpoint the database", "CHECKPOINT", True, False),
    },
    "postgresql": {
        "analyze": ("Update table statistics", "ANALYZE {table}", True, True),
        "vacuum": ("Vacuum and analyze table", "VACUUM (ANALYZE) {table}", True, True),
        "reindex": ("Rebuild table indexes", "REINDEX TABLE {table}", True, True),
    },
    "mysql": {
        "integrity": ("Check a table", "CHECK TABLE {table}", False, True),
        "analyze": ("Update table statistics", "ANALYZE TABLE {table}", True, True),
        "optimize": ("Optimize table storage", "OPTIMIZE TABLE {table}", True, True),
    },
    "sqlserver": {
        "analyze": ("Update table statistics", "UPDATE STATISTICS {table}", True, True),
    },
}


def engine_name(settings, path, spec=None):
    if settings.get("jdbc"):
        return "jdbc"
    if path is not None:
        return identify(path)["format"]
    engine = settings.get("engine")
    if spec is None and engine not in {"postgresql", "mysql", "sqlserver", "firebird"}:
        raise DatabaseError("Select a database file or a configured database connection.")
    return engine


def duck_reader(path, *, read_only=True):
    import duckdb

    return duckdb.connect(str(path), read_only=read_only, config={
        "enable_external_access": "false",
        "autoload_known_extensions": "false",
        "autoinstall_known_extensions": "false",
    })


def jdbc_metadata(spec):
    with closing(connect(spec)) as database:
        source = JDBCSource(database, 120)
        meta = source.metadata
        objects = source.tables()
        return {
            "product": meta.getDatabaseProductName(),
            "version": meta.getDatabaseProductVersion(),
            "catalog": source.catalog,
            "schema": source.schema,
            "user": meta.getUserName(),
            "tables_and_views": len(objects),
            "transactions": bool(meta.supportsTransactions()),
        }


def administration(settings, args, path, spec):
    engine = engine_name(settings, path, spec)
    available = [{"id": op, "label": title, "writes": writes, "needs_table": needs_table}
                 for op, (title, _, writes, needs_table) in MAINTENANCE.get(engine, {}).items()
                 if not settings.get("read_only") or not writes]
    summary = {"engine": engine, "maintenance": available, "backup_extension": NATIVE_BACKUPS.get(engine)}
    if engine == "sqlite":
        with closing(sqlite_reader(path)) as database:
            def setting(name):
                return database.execute("PRAGMA main." + name).fetchone()[0]
            summary["info"] = {
                "version": sqlite3.sqlite_version,
                "tables": database.execute("SELECT count(*) FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*'").fetchone()[0],
                "journal_mode": setting("journal_mode"),
                "page_size": setting("page_size"),
                "allocated_bytes": setting("page_count") * setting("page_size"),
                "unused_bytes": setting("freelist_count") * setting("page_size"),
            }
    elif engine == "duckdb":
        with closing(duck_reader(path)) as database:
            table_count = database.execute(
                "SELECT count(*) FROM duckdb_tables() WHERE database_name=current_database() AND NOT internal"
            ).fetchone()[0]
            summary["info"] = {"version": database.execute("SELECT version()").fetchone()[0],
                               "tables": table_count, "file_bytes": path.stat().st_size}
    elif spec is not None:
        summary["info"] = jdbc_metadata(spec)
    else:
        raise DatabaseError("Select a database for administration.")
    return summary


def result_rows(rows, columns, title, affected=None):
    return {"operation": title, "columns": list(columns), "rows": [list(row) for row in rows], "affected": affected}


def maintain(settings, args, path, spec):
    engine = engine_name(settings, path, spec)
    operation = MAINTENANCE.get(engine, {}).get(args.get("operation"))
    if operation is None:
        raise DatabaseError("This engine does not offer the selected maintenance operation.")
    title, template, writes, needs_table = operation
    if writes and settings.get("read_only"):
        raise DatabaseError("This connection has been marked read-only.")
    table, schema = args.get("table"), args.get("schema")
    if needs_table and not table:
        raise DatabaseError("Select a table for this operation.")
    if engine == "sqlite" and schema not in (None, "main"):
        raise DatabaseError("SQLite maintenance operates on the main database.")
    default = "main" if engine == "sqlite" else None
    quote = {"mysql": chr(96), "sqlserver": "["}.get(engine, '"')
    qualified = ".".join(identifier(part, quote) for part in (schema or default, table) if part)
    sql = template.format(table=qualified)
    if args.get("dry_run") or (writes and not args.get("apply")):
        return {"operation": title, "plan": sql, "writes": writes,
                "database": str(path) if path else settings.get("database"),
                "host": settings.get("host")}
    if engine == "sqlite":
        connection = (sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=5)
                      if writes else sqlite_reader(path))
        with closing(connection) as database:
            if writes:
                database.execute("PRAGMA trusted_schema=OFF")
            cursor = database.execute(sql)
            return result_rows(cursor.fetchall(), [info[0] for info in cursor.description or []], title)
    if engine == "duckdb":
        with closing(duck_reader(path, read_only=not writes)) as database:
            cursor = database.execute(sql)
            return result_rows(cursor.fetchall(), [info[0] for info in cursor.description or []], title)
    with closing(connect(spec, writing=writes)) as database:
        if writes:
            database.setAutoCommit(True)
        with closing(database.createStatement()) as statement:
            statement_limits(statement, int(settings.get("timeout") or 120))
            if statement.execute(sql):
                from jdbc import read_rows

                with closing(statement.getResultSet()) as response:
                    metadata = response.getMetaData()
                    names = [metadata.getColumnLabel(index) for index in range(1, metadata.getColumnCount() + 1)]
                    return result_rows(read_rows(response), names, title)
            count = statement.getUpdateCount()
            return result_rows([], [], title, int(count) if count >= 0 else None)


def duck_snapshot(path, output):
    import duckdb

    def sql_path(file):
        return "'" + file.as_posix().replace("'", "''") + "'"

    with publish_file(output) as temporary:
        with closing(duckdb.connect(":memory:", config={
            "autoinstall_known_extensions": "false", "autoload_known_extensions": "false",
        })) as database:
            database.execute(f"ATTACH {sql_path(path)} AS backup_source (READ_ONLY)")
            database.execute(f"ATTACH {sql_path(temporary)} AS backup_target")
            database.execute("SET enable_external_access=false")
            database.execute("COPY FROM DATABASE backup_source TO backup_target")
        with closing(duck_reader(temporary)) as restored:
            if restored.execute("SELECT count(*) FROM duckdb_tables() WHERE database_name=current_database()").fetchone() is None:
                raise DatabaseError("The restored DuckDB catalog could not be opened.")
    return receipt(output, format="duckdb", integrity="catalog verified")


def h2_member(path):
    try:
        with ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) != 1:
                raise DatabaseError("Select an H2 native backup containing one .mv.db file.")
            item = members[0]
            name = item.filename
            if name.startswith("/") and not name.startswith("//"):
                name = name[1:]  # H2 emits a single leading separator in native backups.
            if (not name.lower().endswith(".mv.db") or len(name) <= 6
                    or any(char in name for char in "/\\:\x00") or item.flag_bits & 1):
                raise DatabaseError("The H2 archive must contain one unencrypted .mv.db file at its root.")
            return name
    except BadZipFile as error:
        raise DatabaseError("Select a valid H2 native backup ZIP.") from error


def h2_snapshot(source, output, spec):
    import jpype

    if not source.name.endswith(".mv.db"):
        raise DatabaseError("Choose a current H2 .mv.db file.")
    initialize([spec])
    with publish_file(output) as temporary:
        # H2's native offline utility verifies that the physical database is closed.
        utility = jpype.JClass("org.h2.tools.Backup")
        utility.execute(str(temporary), str(source.parent), source.name[:-6], True)
        h2_member(temporary)
    return receipt(output, format="h2", integrity="native archive verified")


def h2_restore(path, output, spec):
    import shutil

    import jpype

    if not output.name.endswith(".mv.db"):
        raise DatabaseError("Save an H2 restore as a new .mv.db file.")
    original = h2_member(path)
    initialize([spec])
    with publish_file(output) as temporary:
        # Normalize the single validated entry before passing it to the native restore utility.
        archive_path = temporary.parent / "restore-input.zip"
        with ZipFile(path) as source, ZipFile(archive_path, "w") as target:
            with source.open(source.infolist()[0]) as read, target.open(original, mode="w", force_zip64=True) as write:
                shutil.copyfileobj(read, write)
        jpype.JClass("org.h2.tools.Restore").execute(str(archive_path), str(temporary.parent), temporary.name[:-6])
        if not temporary.is_file() or not temporary.stat().st_size:
            raise DatabaseError("The H2 utility did not produce the requested database.")
        # The archive's database can use its original login or encryption.
        # Preserving its physical bytes avoids changing these settings during recovery.
    return receipt(output, format="h2", integrity="native archive restored")


def local_backup(engine, path, destination, spec):
    output = safe_destination(destination, path)
    if engine == "sqlite":
        return backup_sqlite(path, output)
    if engine == "duckdb":
        return duck_snapshot(path, output)
    if engine == "h2":
        return h2_snapshot(path, output, spec)
    raise DatabaseError("This engine has no bundled local backup adapter.")


def local_restore(path, destination, engine, h2_spec=None, *, apply=False):
    output = safe_destination(destination, path)
    if output.exists():
        raise DatabaseError("Choose a new destination file for a native restore.")
    source_kind = identify(path)["format"]
    if engine == "sqlite" and source_kind != "sqlite" or engine == "duckdb" and source_kind != "duckdb":
        raise DatabaseError("The selected file does not match the chosen native database format.")
    if engine == "h2":
        h2_member(path)
    elif engine not in {"sqlite", "duckdb"}:
        raise DatabaseError("The backup format is not a supported local database snapshot.")
    if not apply:
        return {"operation": "Restore to a new database file", "source": str(path), "destination": str(output),
                "engine": engine, "writes": True}
    if engine == "h2":
        return h2_restore(path, output, h2_spec)
    return local_backup(engine, path, output, h2_spec)
