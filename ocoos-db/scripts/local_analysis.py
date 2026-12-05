"""Read local tabular sources and save a report without returning source rows."""
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from common import DatabaseError, identifier, json_string, publish_file, receipt, safe_destination
from sources import identify, open_file, source_file


FORMATS = frozenset({"sqlite", "duckdb", "csv", "tsv", "parquet", "json", "jsonl"})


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


def analyze_local(args, options):
    path = source_file(args["path"])
    detected = identify(path)["format"]
    kind = args.get("kind") or detected
    if kind not in FORMATS:
        raise DatabaseError(
            f"Local profiling supports SQLite, DuckDB, CSV, TSV, Parquet, JSON and JSONL. "
            f"Detected {detected!r}. Use the matching file or database adapter."
        )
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
    source_bytes = path.stat().st_size
    with ExitStack() as stack:
        staging = None
        if kind not in {"sqlite", "duckdb"}:
            directory = os.environ.get("OCOOS_DB_ANALYSIS_TEMP") or None
            staging = Path(stack.enter_context(TemporaryDirectory(prefix="ocoos-db-analysis-", dir=directory)))
        reader = stack.enter_context(open_file(path, options, source_kind=kind, staging=staging))
        tables = reader.tables(args.get("schema"))
        table = select_table(tables, args.get("table"))
        profile = profile_table(reader, table, limit) if table else None
    report = {
        "source": {"path": str(path), "format": kind, "bytes": source_bytes},
        "tables": tables,
        "profile": profile,
    }
    with publish_file(output) as pending:
        pending.write_text(json_string(report, indent=2) + "\n", encoding="utf-8")
    return receipt(
        output, source_format=kind, source_bytes=source_bytes, table_count=len(tables),
        rows_analyzed=profile["rows_analyzed"] if profile else None,
        complete=profile["complete"] if profile else None,
    )
