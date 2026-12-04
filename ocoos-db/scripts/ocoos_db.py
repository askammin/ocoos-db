#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
packages = Path(os.environ.get("OCOOS_DB_PACKAGES", str(ROOT / ".runtime")))
if packages.is_dir():
    sys.path.insert(0, str(packages))

from common import DatabaseError, json_string
from operations import run


def error_message(error):
    root = type(error).__module__.split(".")[0]
    if root in {"java", "org", "com", "net", "io", "_jpype"}:
        state = error.getSQLState() if hasattr(error, "getSQLState") else None
        state = state if state and re.fullmatch(r"[A-Z0-9]{5}", state) else None
        name = type(error).__name__.split(".")[-1]
        return f"JDBC operation failed ({name}{', SQLSTATE ' + state if state else ''}). Check connection metadata, privileges, data types, and certificates."
    if isinstance(error, ModuleNotFoundError):
        return f"Missing dependency {error.name!r}. Use a bundled release or install the supported libraries."
    return str(error)


def dispatch_json():
    request = json.load(sys.stdin)
    return run(request["action"], request.get("args", {}))


def parser():
    cli = argparse.ArgumentParser(prog="ocoos-db", description="Offline database analysis, preparation and export")
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("rpc", help="Run one request from standard input")
    sub.add_parser("capabilities", help="Show local formats and bundled drivers")
    detect = sub.add_parser("detect", help="Identify database or dataset files")
    detect.add_argument("paths", nargs="+")
    workflow = sub.add_parser("workflow", help="Run a saved JSON transformation workflow")
    workflow.add_argument("recipe", type=Path)
    actions = {
        "tables": "List tables and views", "describe": "Inspect columns, keys and indexes",
        "query": "Preview a table or SELECT", "profile": "Profile values and missing data",
        "export": "Export a query or table", "transfer": "Write a database file or append to a target",
        "compare": "Compare rows by key", "schema-compare": "Compare table definitions",
        "explain": "Inspect a local query plan", "backup": "Make a verified native SQLite backup",
        "health": "Check SQLite integrity",
    }
    for action, title in actions.items():
        item = sub.add_parser(action, help=title)
        item.add_argument("path", nargs="?")
        item.add_argument("--connection", type=Path, help="Connection JSON for JDBC")
        item.add_argument("--kind", help="Use a specific file format")
        item.add_argument("--sheet", help="Spreadsheet sheet or one-based PDF table number")
        item.add_argument("--report-mode", choices=("tables", "text"))
        item.add_argument("--encoding", default="utf-8-sig")
        item.add_argument("--delimiter")
        item.add_argument("--input-null")
        item.add_argument("--schema")
        if action not in {"tables", "backup", "health"}:
            source = item.add_mutually_exclusive_group(required=True)
            source.add_argument("--table")
            if action not in {"describe", "schema-compare"}:
                source.add_argument("--sql")
                source.add_argument("--sql-file", type=Path)
        if action in {"query", "profile", "compare"}:
            item.add_argument("--limit", type=int, default={"query": 500, "profile": 10000, "compare": 100000}[action])
        if action in {"compare", "schema-compare"}:
            item.add_argument("--against", required=True)
            item.add_argument("--against-table", required=True)
            item.add_argument("--against-schema")
            if action == "compare":
                item.add_argument("--key", action="append", required=True)
        if action in {"export", "backup"}:
            item.add_argument("--output", "-o", required=True)
        if action == "export":
            item.add_argument("--format")
            item.add_argument("--overwrite", action="store_true")
            item.add_argument("--spreadsheet-safe", action="store_true")
            item.add_argument("--null", default="")
            item.add_argument("--max-rows", type=int)
        if action == "transfer":
            target = item.add_mutually_exclusive_group(required=True)
            target.add_argument("--output", "-o")
            target.add_argument("--target-connection", type=Path)
            item.add_argument("--target-table", required=True)
            item.add_argument("--target-schema")
            item.add_argument("--target-kind", choices=("sqlite", "duckdb"))
            item.add_argument("--append", action="store_true")
            item.add_argument("--dry-run", action="store_true")
    return cli


def run_cli(namespace):
    args = vars(namespace)
    action = args.pop("action")
    if action == "rpc":
        return dispatch_json()
    if action in {"detect", "capabilities"}:
        return run(action, args)
    if action == "workflow":
        return run(action, json.loads(args["recipe"].read_text(encoding="utf-8")))
    path = args.pop("path")
    connection = args.pop("connection")
    if bool(path) == bool(connection):
        raise DatabaseError("Provide a source path or a connection profile.")
    if connection:
        args["source"] = json.loads(connection.read_text(encoding="utf-8"))
    else:
        args["source"] = {"path": path, **{key: args.pop(key) for key in (
                          "kind", "sheet", "encoding", "report_mode", "delimiter", "input_null")}}
    if args.get("sql_file"):
        args["sql"] = args.pop("sql_file").read_text(encoding="utf-8-sig")
    if args.get("limit", 0) < 0:
        raise DatabaseError("Use a nonnegative row limit.")
    if action in {"compare", "schema-compare"}:
        args["against"] = {"source": {"path": args["against"]}, "table": args["against_table"],
                           "schema": args["against_schema"]}
        args["keys"] = args.get("key")
    if action == "transfer" and args.get("target_connection"):
        args["target"] = json.loads(args.pop("target_connection").read_text(encoding="utf-8"))
    if action == "export":
        args["options"] = {"overwrite": args["overwrite"], "null": args["null"],
                           "spreadsheet_safe": args["spreadsheet_safe"], "maximum": args["max_rows"]}
    return run(action, args)


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    cli = parser()
    namespace = cli.parse_args()
    is_rpc = namespace.action == "rpc"
    try:
        result = run_cli(namespace)
        print(json_string({"ok": True, "data": result} if is_rpc else result,
                          **({} if is_rpc else {"indent": 2})))
    except Exception as error:
        if os.environ.get("OCOOS_DB_DEBUG") == "1":
            raise
        if is_rpc:
            print(json_string({"ok": False, "error": error_message(error)}))
        else:
            print("Ocoos DB: " + error_message(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
