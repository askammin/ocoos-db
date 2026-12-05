import json
import os
import re
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from decimal import Decimal
from hashlib import blake2b
from itertools import islice
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from common import Column, DatabaseError, Dataset, bounded, identifier, json_string, require_names, safe_destination
from database_admin import (LOCAL_BACKUPS, NATIVE_BACKUPS, administration, engine_name,
                            local_backup, local_restore, maintain)
from jdbc import ConnectionSpec, append_jdbc, initialize, open_jdbc
from local_analysis import FORMATS as LOCAL_ANALYSIS_FORMATS, IN_PLACE_FORMATS, analyze_local
from ocr import LANGUAGES
from server_backup import native_backup, native_restore
from sources import identify, open_file, select_data, source_file, sqlite_reader
from writers import EXTENSION_ALIASES, FORMATS, export_file, insert_duck, transfer_file

ROOT = Path(__file__).resolve().parents[2]
_DEFAULTS = {"delimiter": None, "encoding": "utf-8-sig", "input_null": None, "sheet": None,
             "timeout": 120, "report_mode": "tables", "ocr_language": "eng", "ocr_pages": None, "ocr_dpi": 240,
             "ocr_rotation": 0, "ocr_columns": None, "ocr_header": False}
PORTS = {"postgresql": 5432, "mysql": 3306, "sqlserver": 1433, "firebird": 3050}


def driver_directory():
    return Path(os.environ.get("OCOOS_DB_DRIVERS") or ROOT / ".drivers")


def installed_drivers():
    location = driver_directory() / "drivers.json"
    return json.loads(location.read_text()) if location.exists() else {}


def h2_tools_spec():
    driver = installed_drivers().get("h2")
    if driver is None:
        raise DatabaseError("The offline H2 driver is missing.")
    return ConnectionSpec(None, driver["class"], (str(driver_directory() / driver["jar"]),))


def jdbc_spec(settings):
    engine = settings.get("engine")
    raw_jdbc = settings.get("jdbc")
    if raw_jdbc:
        return ConnectionSpec(raw_jdbc.get("url_env"), raw_jdbc["driver"], tuple(raw_jdbc["jars"]),
                              raw_jdbc.get("user_env"), raw_jdbc.get("password_env"),
                              url=raw_jdbc.get("url"), username=settings.get("user"), password=settings.get("password"))
    if engine is None or engine == "file":
        if not settings.get("path"):
            return None
        engine = identify(settings["path"])["format"]
    if engine not in PORTS and engine not in {"access", "h2"}:
        return None
    driver = installed_drivers().get(engine)
    if driver is None:
        raise DatabaseError(f"The {engine} driver is missing. Use a packaged Ocoos DB release or build its drivers.")
    if engine in {"access", "h2"}:
        path = source_file(settings["path"])
        if ";" in str(path):
            raise DatabaseError("This driver cannot open paths containing a semicolon.")
        if engine == "access":
            url = f"jdbc:ucanaccess://{path.as_posix()};memory=true;openExclusive=false"
        else:
            text = path.as_posix()
            if not text.endswith(".mv.db"):
                raise DatabaseError("H2 expects a .mv.db file.")
            url = f"jdbc:h2:file:{text[:-6]};IFEXISTS=TRUE;ACCESS_MODE_DATA=r"
    else:
        host = settings.get("host", "").strip()
        port = int(settings.get("port") or PORTS[engine])
        database = settings.get("database", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\]", host) or not 1 <= port <= 65535:
            raise DatabaseError("Enter a valid host and port for the database.")
        if not database or any(char in database for char in ";\x00\r\n"):
            raise DatabaseError("Enter a database name or path supported by this driver.")
        tls = settings.get("tls", True)
        escaped = quote(database, safe="")
        if engine == "postgresql":
            url = f"jdbc:postgresql://{host}:{port}/{escaped}?sslmode={'verify-full' if tls else 'disable'}&connectTimeout=10"
        elif engine == "mysql":
            url = f"jdbc:mariadb://{host}:{port}/{escaped}?sslMode={'verify-full' if tls else 'disable'}&connectTimeout=10000"
        elif engine == "sqlserver":
            url = f"jdbc:sqlserver://{host}:{port};databaseName={{{database}}};encrypt={'true' if tls else 'false'};loginTimeout=10"
            if "}" in database or "{" in database:
                raise DatabaseError("Braces in SQL Server database names require a custom JDBC connection.")
        else:
            encryption = "Required" if tls else "Disabled"
            url = f"jdbc:firebirdsql://{host}:{port}/{database}?wireCrypt={encryption}&connectTimeout=10"
    return ConnectionSpec(None, driver["class"], (str(driver_directory() / driver["jar"]),),
                          user_env=settings.get("user_env"), password_env=settings.get("password_env"), url=url,
                          username=settings.get("user") or ("sa" if engine == "h2" and not settings.get("user_env") else None),
                          password=settings.get("password"))


@contextmanager
def open_source(settings, spec=None):
    options = SimpleNamespace(**{**_DEFAULTS, **{k: v for k, v in settings.items() if k in _DEFAULTS and v is not None}})
    options.timeout = int(options.timeout)
    if spec:
        with open_jdbc(spec, options.timeout) as reader:
            yield reader
    else:
        with open_file(source_file(settings["path"]), options, source_kind=settings.get("kind")) as reader:
            yield reader


def preview(data, limit):
    selected = list(islice(data.rows, limit + 1))
    return {"columns": data.names, "types": [column.native_type for column in data.columns],
            "rows": selected[:limit], "has_more": len(selected) > limit}


def summarize(data, limit):
    profiles = [{"name": col.name, "type": col.native_type, "nulls": 0, "blanks": 0,
                 "distinct": set(), "distinct_capped": False, "min": None, "max": None}
                for col in data.columns]
    scanned = 0
    has_more = False
    for row in data.rows:
        if limit and scanned == limit:
            has_more = True
            break
        scanned += 1
        for profile, value in zip(profiles, row):
            if value is None:
                profile["nulls"] += 1
                continue
            if isinstance(value, str) and not value.strip():
                profile["blanks"] += 1
            if not profile["distinct_capped"]:
                profile["distinct"].add(blake2b(json_string(value, sort_keys=True).encode(), digest_size=12).digest())
                profile["distinct_capped"] = len(profile["distinct"]) >= 10000
            if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
                numeric = Decimal(str(value))
                if numeric.is_finite():
                    profile["min"] = numeric if profile["min"] is None else min(profile["min"], numeric)
                    profile["max"] = numeric if profile["max"] is None else max(profile["max"], numeric)
    for profile in profiles:
        profile["distinct"] = len(profile["distinct"])
    return {"rows_scanned": scanned, "complete": not has_more, "columns": profiles}


def compare(left, right, keys, maximum):
    require_names(left.names)
    require_names(right.names)
    if set(left.names) != set(right.names):
        raise DatabaseError("Results have different columns. Compare their schemas or select matching aliases.")
    if not keys or len(set(keys)) != len(keys) or set(keys) - set(left.names):
        raise DatabaseError("Choose one or more distinct key columns present in both datasets.")

    def keyed(data):
        offsets = [data.names.index(column) for column in left.names]
        key_offsets = [data.names.index(column) for column in keys]
        selected = {}
        for row in bounded(data.rows, maximum, "Comparison"):
            values = [row[index] for index in key_offsets]
            if any(value is None for value in values):
                raise DatabaseError("Comparison keys contain NULL values.")
            key = json_string(values, sort_keys=True)
            if key in selected:
                raise DatabaseError("The comparison key is not unique.")
            checksum = json_string([row[index] for index in offsets], sort_keys=True).encode()
            selected[key] = blake2b(checksum, digest_size=24).digest()
        return selected

    lhs = keyed(left)
    rhs = keyed(right)
    overlap = lhs.keys() & rhs.keys()
    changed = sum(lhs[key] != rhs[key] for key in overlap)
    return {"left_rows": len(lhs), "right_rows": len(rhs), "left_only": len(lhs) - len(overlap),
            "right_only": len(rhs) - len(overlap), "changed": changed, "equal": len(overlap) - changed, "keys": keys}


def schema_compare(left, right):
    left_cols = {col["name"]: col for col in left["columns"]}
    right_cols = {col["name"]: col for col in right["columns"]}
    attributes = ("type", "not_null", "default")
    differences = []
    for name in sorted(left_cols.keys() & right_cols.keys()):
        changes = {key: [left_cols[name].get(key), right_cols[name].get(key)] for key in attributes
                   if left_cols[name].get(key) != right_cols[name].get(key)}
        if changes:
            differences.append({"name": name, "changes": changes})
    def key_summary(metadata):
        columns = metadata.get("columns", [])
        return metadata.get("primary_key", [c["name"] for c in sorted(columns, key=lambda c: c.get("primary_key_order", 0))
                                             if c.get("primary_key_order")])
    return {"left_only": sorted(left_cols.keys() - right_cols.keys()), "right_only": sorted(right_cols.keys() - left_cols.keys()),
            "column_changes": differences, "left_primary_key": key_summary(left), "right_primary_key": key_summary(right),
            "left_objects": {k: left.get(k, []) for k in ("indexes", "foreign_keys", "constraints")},
            "right_objects": {k: right.get(k, []) for k in ("indexes", "foreign_keys", "constraints")}}


def update_cell(settings, table, edit):
    path = source_file(settings["path"])
    if identify(path)["format"] != "sqlite" or settings.get("read_only"):
        raise DatabaseError("Grid editing requires an editable SQLite database.")
    old, value = edit["old"], edit["value"]
    if any(isinstance(item, (dict, list)) for item in (old, value, *edit["key"].values())):
        raise DatabaseError("Edit ordinary scalar values in the grid.")
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE")
        column = edit["column"]
        metadata = db.execute(f"PRAGMA main.table_xinfo({identifier(table)})").fetchall()
        keys = {entry[1] for entry in metadata if entry[5]}
        if not keys or keys != edit["key"].keys() or column not in {entry[1] for entry in metadata if not entry[5] and not entry[6]}:
            raise DatabaseError("Select a non-key column on a table with a primary key.")
        where = " AND ".join(f"{identifier(name)} IS ?" for name in edit["key"])
        col = identifier(column)
        sql = f"UPDATE main.{identifier(table)} SET {col}=? WHERE {where} AND {col} IS ?"
        if db.execute(sql, [value, *edit["key"].values(), old]).rowcount != 1:
            raise DatabaseError("The row changed after loading. Refresh the table and check the new value.")
    return {"rows": 1, "table": table, "column": column}


def workflow_statement(step, table, inputs):
    previous = identifier(table)
    action = step["action"]
    column = identifier(step["column"]) if step.get("column") else None
    if action == "trim" and column:
        return f"SELECT * REPLACE (trim(CAST({column} AS VARCHAR)) AS {column}) FROM {previous}", []
    if action == "case" and column:
        function = "upper" if step.get("direction") == "upper" else "lower"
        return f"SELECT * REPLACE ({function}(CAST({column} AS VARCHAR)) AS {column}) FROM {previous}", []
    if action == "fill" and column:
        return f"SELECT * REPLACE (coalesce({column}, ?) AS {column}) FROM {previous}", [step["value"]]
    if action == "replace" and column:
        return (f"SELECT * REPLACE (replace(CAST({column} AS VARCHAR), ?, ?) AS {column}) FROM {previous}",
                [step["find"], step["value"]])
    if action == "filter" and column:
        operator = step["operator"]
        if operator in {"=", "!=", ">", ">=", "<", "<="}:
            return f"SELECT * FROM {previous} WHERE {column} {operator} ?", [step["value"]]
        if operator == "contains":
            return f"SELECT * FROM {previous} WHERE contains(CAST({column} AS VARCHAR), ?)", [step["value"]]
        if operator in {"is null", "is not null"}:
            return f"SELECT * FROM {previous} WHERE {column} {operator.upper()}", []
    if action == "sort" and column:
        order = "DESC" if step.get("direction") == "descending" else "ASC"
        return f"SELECT * FROM {previous} ORDER BY {column} {order} NULLS LAST", []
    if action == "cast" and column:
        kind = step["type"].upper()
        if kind in {"VARCHAR", "BIGINT", "DOUBLE", "DECIMAL(38,10)", "DATE", "TIMESTAMP", "BOOLEAN"}:
            return f"SELECT * REPLACE (CAST({column} AS {kind}) AS {column}) FROM {previous}", []
    if action == "rename" and column:
        return f"SELECT * RENAME ({column} AS {identifier(step['name'])}) FROM {previous}", []
    if action == "select":
        require_names(step["columns"], case_sensitive=False)
        return f"SELECT {', '.join(map(identifier, step['columns']))} FROM {previous}", []
    if action == "deduplicate":
        return f"SELECT DISTINCT * FROM {previous}", []
    if action == "aggregate" and column:
        operation = step["operation"].upper()
        if operation in {"COUNT", "SUM", "AVG", "MIN", "MAX"}:
            group = identifier(step["group_by"]) if step.get("group_by") else None
            group_select = f"{group}, " if group else ""
            group_clause = f" GROUP BY {group}" if group else ""
            return f'SELECT {group_select}{operation}({column}) AS "value" FROM {previous}{group_clause}', []
    if action in {"join", "append"} and step.get("input") in inputs:
        other = identifier(step["input"])
        if action == "append":
            return f"SELECT * FROM {previous} UNION ALL BY NAME SELECT * FROM {other}", []
        join_kind = "LEFT" if step.get("kind") == "left" else "INNER"
        right_key = identifier(step["right_key"])
        return f"SELECT lhs.*, rhs.* EXCLUDE ({right_key}) FROM {previous} lhs {join_kind} JOIN {other} rhs ON lhs.{column} = rhs.{right_key}", []
    raise DatabaseError(f"Invalid or incomplete workflow step {action!r}.")


def use_workflow(args):
    import duckdb

    inputs = args["inputs"]
    steps = args.get("steps", [])
    if not 1 <= len(inputs) <= 8 or len(steps) > 40:
        raise DatabaseError("A workflow accepts 1–8 inputs and up to 40 steps.")
    names = [item["name"] for item in inputs]
    require_names(names, case_sensitive=False)
    if any(name.lower().startswith("__ocoos_") for name in names):
        raise DatabaseError("Use input aliases without the reserved __ocoos_ prefix.")
    specs = [jdbc_spec(item["source"]) for item in inputs]
    if any(specs):
        initialize(specs)
    with closing(duckdb.connect(":memory:", config={"enable_external_access": "false", "autoinstall_known_extensions": "false"})) as db:
        for item, spec in zip(inputs, specs):
            with open_source(item["source"], spec) as source:
                data = select_data(source, **selection(item))
                insert_duck(db, data, item["name"])
        current = names[0]
        for index, step in enumerate(steps):
            sql, values = workflow_statement(step, current, names)
            target = f"__ocoos_step_{index}"
            db.execute(f"CREATE TABLE {identifier(target)} AS {sql}", values)
            if current.startswith("__ocoos_step_"):
                db.execute(f"DROP TABLE {identifier(current)}")
            current = target
        cursor = db.execute(f"SELECT * FROM {identifier(current)}")
        dataset = Dataset(tuple(Column(col[0], str(col[1])) for col in cursor.description),
                          (row for group in iter(lambda: cursor.fetchmany(2048), []) for row in group))
        if args.get("output"):
            output = safe_destination(args["output"])
            for item in inputs:
                if item["source"].get("path"):
                    safe_destination(output, source_file(item["source"]["path"]))
            return export_file(output, dataset, export_format(output, args), args.get("options"))
        return preview(dataset, min(5000, max(1, int(args.get("limit", 500)))))


def selection(args):
    sql = args.get("sql")
    table = args.get("table")
    if bool(sql) == bool(table):
        raise DatabaseError("Select a table or supply one SQL query.")
    return {"sql": sql, "table": table, "schema": args.get("schema")}


def export_format(path, args):
    fmt = args.get("format") or path.suffix.lower().lstrip(".")
    return EXTENSION_ALIASES.get(fmt, fmt)


def restore(args):
    archive = source_file(args.get("backup"))
    apply = bool(args.get("apply"))
    if args.get("target"):
        return native_restore(args["target"], archive, args.get("client_dir"),
                              apply=apply, trusted=bool(args.get("trusted")))
    if not args.get("output"):
        raise DatabaseError("Select a new destination file for the restore.")
    engine = args.get("engine") or identify(archive)["format"]
    if engine == "zip":
        engine = "h2"
    spec = h2_tools_spec() if engine == "h2" and apply else None
    return local_restore(archive, args["output"], engine, spec, apply=apply)


def run(action, args):
    if action == "capabilities":
        return {"formats": sorted(FORMATS), "drivers": installed_drivers(), "direct": ["SQLite", "DuckDB", "CSV", "TSV",
                "JSON", "JSONL", "Parquet", "XLSX", "XLS", "XLSB", "ODS", "DBF", "PDF", "XML", "TXT", "PRN"],
                "ocr_languages": list(LANGUAGES), "native_backups": NATIVE_BACKUPS,
                "local_analysis": sorted(LOCAL_ANALYSIS_FORMATS), "local_analysis_in_place": sorted(IN_PLACE_FORMATS),
                "local_analysis_batch": True}
    if action == "detect":
        return [identify(path) for path in args["paths"]]
    if action == "analyze-local":
        options = SimpleNamespace(**{**_DEFAULTS, **{key: args[key] for key in ("encoding", "delimiter", "input_null")
                                                     if args.get(key) is not None}})
        return analyze_local(args, options)
    if action == "format":
        import sqlparse
        return {"sql": sqlparse.format(args["sql"], reindent=True, keyword_case="upper")}
    if action == "workflow":
        return use_workflow(args)
    settings = args.get("source", {})
    path = source_file(settings["path"]) if settings.get("path") else None
    if action == "restore":
        return restore(args)
    if action == "backup":
        engine = engine_name(settings, path)
        if engine in LOCAL_BACKUPS:
            output = safe_destination(args["output"], path)
            if args.get("dry_run"):
                if output.exists():
                    raise DatabaseError("Choose a new file for this backup.")
                return {"operation": "Create a native database backup", "engine": engine,
                        "source": str(path), "destination": str(output)}
            return local_backup(engine, path, output, h2_tools_spec() if engine == "h2" else None)
        return native_backup(settings, args.get("output"), args.get("client_dir"), dry_run=args.get("dry_run", False))
    if action == "edit":
        return update_cell(settings, args["table"], args["edit"])
    if action == "health":
        if path is None or identify(path)["format"] != "sqlite":
            raise DatabaseError("Integrity checks are available for SQLite files.")
        with closing(sqlite_reader(path)) as database:
            return {"status": [row[0] for row in database.execute("PRAGMA quick_check")]}
    primary_spec = jdbc_spec(settings)
    second_spec = jdbc_spec(args["against"]["source"]) if action in {"compare", "schema-compare"} else None
    target_spec = jdbc_spec(args["target"]) if action == "transfer" and args.get("target") else None
    specs = [primary_spec, second_spec, target_spec]
    if any(specs):
        initialize(specs)
    if action == "admin":
        return administration(settings, args, path, primary_spec)
    if action == "maintenance":
        return maintain(settings, args, path, primary_spec)
    with ExitStack() as stack:
        reader = stack.enter_context(open_source(settings, primary_spec))
        if action in {"tables", "open-document"}:
            tables = reader.tables(args.get("schema"))
            if action == "tables" or not tables:
                return tables if action == "tables" else {"tables": tables}
            table = tables[0]
            name = table["name"]
            schema = table.get("schema")
            limit = min(5000, max(1, int(args.get("limit", 500))))
            description = reader.describe(name, schema)
            data = select_data(reader, table=name, schema=schema, maximum=limit + 1)
            return {"tables": tables, "description": description, "result": preview(data, limit)}
        if action == "describe":
            return reader.describe(args["table"], args.get("schema"))
        if action == "schema-compare":
            right = args["against"]
            second = stack.enter_context(open_source(right["source"], second_spec))
            return schema_compare(reader.describe(args["table"], args.get("schema")),
                                  second.describe(right["table"], right.get("schema")))
        if action == "explain":
            if primary_spec:
                raise DatabaseError("Use the server's native explain facility for JDBC sources.")
            from jdbc import reviewed_query
            from sources import SQLiteSource
            reviewed_query(args["sql"])
            if isinstance(reader, SQLiteSource):
                columns = ["id", "parent", "unused", "detail"]
                sql = "EXPLAIN QUERY PLAN " + args["sql"]
            else:
                columns = ["key", "plan"]
                sql = "EXPLAIN " + args["sql"]
            records = reader.db.execute(sql).fetchall()
            return {"columns": columns, "rows": records}
        if action == "chart":
            action = "query"
        chosen = selection(args)
        maximum = min(5000, max(1, int(args.get("limit", 500))))
        data = select_data(reader, **chosen, maximum=maximum + 1 if action == "query" else 0)
        if action == "query":
            return preview(data, maximum)
        if action == "profile":
            return summarize(data, int(args.get("limit", 10000)))
        if action == "compare":
            right = args["against"]
            second = stack.enter_context(open_source(right["source"], second_spec))
            return compare(data, select_data(second, **selection(right)), args["keys"], int(args.get("limit", 100000)))
        if action == "export":
            output = safe_destination(args["output"], path)
            return export_file(output, data, export_format(output, args), args.get("options"))
        if action == "transfer":
            if target_spec:
                if args["target"].get("engine") in {"access", "h2"}:
                    raise DatabaseError("This desktop connection opens local Access and H2 files for reading. Use custom JDBC to configure a writable H2 target.")
                if args["target"] == settings:
                    raise DatabaseError("Use a separate target connection for transfer.")
                if not args.get("append") and not args.get("dry_run"):
                    raise DatabaseError("Enable append to write to an existing JDBC destination table.")
                return append_jdbc(data, target_spec, args["target_table"], args.get("target_schema"), 120,
                                   dry_run=args.get("dry_run", False))
            output = safe_destination(args["output"], path, existing=args.get("append", False))
            target_kind = args.get("target_kind") or ("duckdb" if output.suffix.lower() in {".duckdb", ".ddb"} else "sqlite")
            return transfer_file(output, data, target_kind, args["target_table"],
                                 append=args.get("append", False), dry_run=args.get("dry_run", False))
    raise DatabaseError(f"Unknown operation {action!r}.")
