"""Read local tabular sources and save a report without returning source rows."""
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from common import DatabaseError, identifier, json_string, publish_file, receipt, require_names, safe_destination
from sources import checked_rows, delimited_input, identify, open_file, source_file


IN_PLACE_FORMATS = frozenset({"sqlite", "duckdb", "csv", "tsv", "parquet"})
FORMATS = IN_PLACE_FORMATS | {"json", "jsonl"}


def select_table(tables, name):
    if name is None:
        return tables[0] if len(tables) == 1 else None
    matches = [table for table in tables if table["name"] == name]
    if len(matches) != 1:
        reason = "matches multiple schemas" if matches else "was not found"
        raise DatabaseError(f"Table {name!r} {reason}. Use its exact name and schema.")
    return matches[0]


def profile_table(reader, table, limit):
    name, schema = table["name"], table["schema"]
    metadata = reader.describe(name, schema)
    columns = [field for field in metadata["columns"] if field.get("hidden") != 1]
    source = reader.quote_table(name, schema)
    fields = ["COUNT(*)", *(f"COUNT({identifier(field['name'])})" for field in columns)]
    if limit:
        fields.append(f"EXISTS (SELECT 1 FROM {source} LIMIT 1 OFFSET {limit})")
        source = f"(SELECT * FROM {source} LIMIT {limit}) AS sample"
    # Let the database count nulls. Large binary values never cross into Python.
    result = reader.query("SELECT " + ", ".join(fields) + " FROM " + source)
    values = next(result.rows)
    rows = values[0]
    return {
        "name": name, "schema": schema, "rows_analyzed": rows,
        "complete": not limit or not bool(values[-1]),
        "columns": [
            {"name": field["name"], "type": field["type"], "nulls": rows - present}
            for field, present in zip(columns, values[1:])
        ],
    }


def profile_delimited(path, kind, args, options, limit):
    if args.get("schema") not in (None, "main"):
        raise DatabaseError("Delimited files use the main schema.")
    tables = [{"schema": "main", "name": "data", "kind": "table"}]
    select_table(tables, args.get("table"))
    with delimited_input(path, kind, options) as (names, records):
        require_names(names, case_sensitive=False)
        missing = [0] * len(names)
        count, complete = 0, True
        for row in checked_rows(names, records):
            if limit and count == limit:
                complete = False
                break
            count += 1
            if options.input_null is not None:
                for index, value in enumerate(row):
                    missing[index] += value == options.input_null
    return tables, {
        "name": "data", "schema": "main", "rows_analyzed": count, "complete": complete,
        "columns": [{"name": name, "type": None, "nulls": nulls} for name, nulls in zip(names, missing)],
    }


def profile_database(path, kind, args, options, limit):
    with ExitStack() as stack:
        staging = None
        if kind in {"json", "jsonl"}:
            directory = os.environ.get("OCOOS_DB_ANALYSIS_TEMP") or None
            staging = Path(stack.enter_context(TemporaryDirectory(prefix="ocoos-db-analysis-", dir=directory)))
        reader = stack.enter_context(open_file(path, options, source_kind=kind, staging=staging))
        tables = reader.tables(args.get("schema"))
        table = select_table(tables, args.get("table"))
        return tables, profile_table(reader, table, limit) if table else None


def analyze_file(path, args, options, limit):
    detected = identify(path)["format"]
    kind = args.get("kind") or detected
    if kind not in FORMATS:
        raise DatabaseError(
            f"Local profiling supports SQLite, DuckDB, CSV, TSV, Parquet, JSON and JSONL. "
            f"Detected {detected!r} for {path.name!r}. Use the matching file or database adapter."
        )
    source_bytes = path.stat().st_size
    if kind in {"csv", "tsv"}:
        tables, profile = profile_delimited(path, kind, args, options, limit)
    else:
        tables, profile = profile_database(path, kind, args, options, limit)
    return {
        "source": {"path": str(path), "format": kind, "bytes": source_bytes},
        "tables": tables,
        "profile": profile,
    }


def analyze_local(args, options):
    locations = args.get("paths") or [args.get("path")]
    if not all(locations):
        raise DatabaseError("Provide one or more local file paths.")
    paths = [source_file(location) for location in locations]
    if len(set(paths)) != len(paths):
        raise DatabaseError("Provide each source file once.")
    for path in paths:
        output = safe_destination(args["output"], path)
    if output.suffix.lower() != ".json":
        raise DatabaseError("Save the local analysis as a new .json file.")
    if output.exists():
        raise DatabaseError("Choose a new file for the local analysis report.")
    limit = int(args.get("limit", 10_000))
    if not 0 <= limit <= 2**63 - 1:
        raise DatabaseError("Choose a nonnegative row limit. Zero analyzes all rows.")
    options.timeout = int(args.get("timeout", options.timeout))
    if not 1 <= options.timeout <= 86_400:
        raise DatabaseError("Choose a read timeout between 1 and 86,400 seconds.")
    reports = [analyze_file(path, args, options, limit) for path in paths]
    profiles = [report["profile"] for report in reports if report["profile"] is not None]
    overview = {
        "source_bytes": sum(report["source"]["bytes"] for report in reports),
        "table_count": sum(len(report["tables"]) for report in reports),
        "rows_analyzed": sum(profile["rows_analyzed"] for profile in profiles) if profiles else None,
        "complete": len(profiles) == len(reports) and all(profile["complete"] for profile in profiles) if profiles else None,
    }
    if len(reports) == 1:
        report = reports[0]
        fields = {"source_format": report["source"]["format"], **overview}
    else:
        fields = {"source_count": len(reports), **overview}
        report = {**fields, "sources": reports}
    with publish_file(output) as pending:
        pending.write_text(json_string(report, indent=2) + "\n", encoding="utf-8")
    return receipt(output, **fields)
