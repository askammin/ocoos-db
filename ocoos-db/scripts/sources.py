import csv
import gzip
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from common import Column, DatabaseError, Dataset, blocks, identifier, require_names, sqlite_value


EXTENSIONS = {
    ".duckdb": "duckdb", ".ddb": "duckdb",
    ".csv": "csv", ".tsv": "tsv", ".tab": "tsv",
    ".json": "json", ".jsonl": "jsonl", ".ndjson": "jsonl",
    ".parquet": "parquet", ".pq": "parquet",
    ".xlsx": "xlsx", ".xlsm": "xlsx", ".xls": "excel-legacy", ".xlsb": "excel-legacy", ".ods": "ods",
    ".pdf": "pdf", ".prn": "report", ".txt": "report", ".xml": "xml",
    ".dbf": "dbf", ".mdb": "access", ".accdb": "access",
    ".fdb": "firebird", ".gdb": "firebird-or-vendor", ".h2.db": "h2",
    ".mv.db": "h2", ".hsql": "hsqldb", ".script": "hsqldb-or-script",
    ".sql": "sql-script", ".dump": "backup", ".backup": "backup", ".bak": "backup",
    ".dacpac": "sqlserver-package", ".bacpac": "sqlserver-package",
    ".mdf": "sqlserver-files", ".ndf": "sqlserver-files", ".ldf": "sqlserver-files",
    ".ibd": "mysql-files", ".frm": "mysql-files", ".myd": "mysql-files", ".myi": "mysql-files",
    ".bson": "bson", ".rdb": "redis", ".lmdb": "lmdb",
    ".sqlite": "sqlite-or-encrypted", ".sqlite3": "sqlite-or-encrypted",
}
DIRECT = {"sqlite", "duckdb", "csv", "tsv", "json", "jsonl", "parquet", "xlsx", "dbf", "excel-legacy", "ods", "pdf", "report", "xml"}


def source_file(path):
    path = Path(path).expanduser().resolve(strict=True)
    if not path.is_file():
        raise DatabaseError(f"Select a database or dataset file. Detected {identify(path)['format']} at {path}.")
    return path


def identify(path):
    path = Path(path).expanduser().resolve(strict=True)
    if path.is_dir():
        indicators = {
            "PG_VERSION": "postgresql-data-directory", "WiredTiger": "mongodb-wiredtiger",
            "data.mdb": "lmdb", "CURRENT": "leveldb-or-rocksdb",
        }
        file_format = next((kind for name, kind in indicators.items() if (path / name).is_file()), "directory")
        return {"path": str(path), "format": file_format, "evidence": "directory layout", "direct": False}
    if not path.is_file():
        raise DatabaseError(f"{path} is not a regular file.")
    with path.open("rb") as stream:
        head = stream.read(65536)
    suffixes = "".join(path.suffixes[-2:]).lower()
    signatures = [
        (head.startswith(b"SQLite format 3\x00"), "sqlite"),
        (head[8:12] == b"DUCK", "duckdb"),
        (head[4:19] in (b"Standard Jet DB", b"Standard ACE DB"), "access"),
        (head.startswith(b"PGDMP"), "postgresql-archive"),
        (head.startswith(b"PAR1"), "parquet"),
        (head.startswith(b"%PDF-"), "pdf"),
        (head.startswith(b"REDIS") and head[5:9].isdigit(), "redis"),
        (head.startswith(b"\x1f\x8b"), "gzip"),
    ]
    for matches, file_format in signatures:
        if matches:
            return {"path": str(path), "format": file_format, "evidence": "file header", "direct": file_format in DIRECT}
    if head.startswith(b"PK\x03\x04"):
        try:
            with ZipFile(path) as archive:
                members = set(archive.namelist())
                if "xl/workbook.xml" in members:
                    file_format = "xlsx"
                elif "xl/workbook.bin" in members:
                    file_format = "excel-legacy"
                elif "mimetype" in members and path.suffix.lower() == ".ods":
                    file_format = "ods"
                elif "[Content_Types].xml" in members and "word/document.xml" in members:
                    file_format = "docx"
                else:
                    file_format = EXTENSIONS.get(path.suffix.lower(), "zip")
                return {"path": str(path), "format": file_format, "evidence": "ZIP entries", "direct": file_format in DIRECT}
        except BadZipFile:
            return {"path": str(path), "format": "damaged-zip", "evidence": "file header", "direct": False}
    if head[:4] == b"\xd0\xcf\x11\xe0" and path.suffix.lower() == ".xls":
        return {"path": str(path), "format": "excel-legacy", "evidence": "OLE header", "direct": False}
    file_format = EXTENSIONS.get(suffixes, EXTENSIONS.get(path.suffix.lower(), "unknown"))
    return {
        "path": str(path), "format": file_format,
        "evidence": "extension only" if file_format != "unknown" else "no recognized header",
        "direct": file_format in DIRECT,
    }


def sqlite_reader(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)
    db.execute("PRAGMA query_only = ON")
    db.execute("PRAGMA trusted_schema = OFF")
    return db


def sqlite_query_guard(action, arg1, arg2, _source, _trigger):
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in {"load_extension", "writefile", "readfile", "eval"}:
        return sqlite3.SQLITE_DENY
    if action in {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


class SQLiteSource:
    def __init__(self, db, timeout):
        self.db = db
        self.timeout = timeout

    def tables(self, schema=None):
        if schema not in (None, "main"):
            raise DatabaseError("SQLite file sources use the main schema.")
        rows = self.db.execute(
            "SELECT name, type FROM sqlite_schema WHERE type IN ('table','view') "
            "AND name NOT GLOB 'sqlite_*' ORDER BY name"
        )
        return [{"schema": "main", "name": name, "kind": kind} for name, kind in rows]

    def quote_table(self, table, schema=None):
        if schema not in (None, "main"):
            raise DatabaseError("SQLite file sources use the main schema.")
        return "main." + identifier(table)

    def describe(self, table, schema=None):
        self.quote_table(table, schema)
        entry = self.db.execute(
            "SELECT name, type, sql FROM sqlite_schema WHERE name=? COLLATE NOCASE AND type IN ('table','view')",
            (table,),
        ).fetchone()
        if entry is None:
            raise DatabaseError(f"No table or view named {table!r} in main.")
        name, kind, ddl = entry
        escaped = identifier(name)
        columns = [
            {
                "name": col, "type": type_name or None, "not_null": bool(not_null),
                "default": default, "primary_key_order": pk, "hidden": hidden,
            }
            for _, col, type_name, not_null, default, pk, hidden in self.db.execute(f"PRAGMA main.table_xinfo({escaped})")
        ]
        foreign_keys = [
            dict(zip(("id", "sequence", "table", "from", "to", "on_update", "on_delete", "match"), row))
            for row in self.db.execute(f"PRAGMA main.foreign_key_list({escaped})")
        ]
        indexes = [
            {
                "name": index, "unique": bool(unique), "origin": origin, "partial": bool(partial),
                "columns": [
                    col for _, _, col in self.db.execute(f"PRAGMA main.index_info({identifier(index)})")
                ],
            }
            for _, index, unique, origin, partial in self.db.execute(f"PRAGMA main.index_list({escaped})")
        ]
        return {"schema": "main", "name": name, "kind": kind, "ddl": ddl, "columns": columns,
                "foreign_keys": foreign_keys, "indexes": indexes}

    def query(self, sql, maximum=0):
        deadline = time.monotonic() + self.timeout
        self.db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
        self.db.set_authorizer(sqlite_query_guard)
        try:
            cursor = self.db.execute(sql)
            if cursor.description is None:
                raise DatabaseError("Supply one read-only query that returns rows.")
            source_rows = (row for batch in iter(lambda: cursor.fetchmany(2048), []) for row in batch)
            if maximum:
                from itertools import islice
                source_rows = islice(source_rows, maximum)
            return Dataset(tuple(Column(info[0]) for info in cursor.description), source_rows)
        except sqlite3.DatabaseError:
            self.db.set_authorizer(None)
            raise


class DuckSource:
    def __init__(self, db):
        self.db = db

    def quote_table(self, table, schema=None):
        return identifier(schema or "main") + "." + identifier(table)

    def tables(self, schema=None):
        sql = ("SELECT table_schema, table_name, table_type FROM information_schema.tables "
               "WHERE table_catalog=current_database()")
        values = []
        if schema:
            sql += " AND table_schema=?"
            values.append(schema)
        rows = self.db.execute(sql + " ORDER BY table_schema, table_name", values).fetchall()
        return [{"schema": ns, "name": name, "kind": kind} for ns, name, kind in rows]

    def describe(self, table, schema=None):
        schema = schema or "main"
        details = self.db.execute(
            "SELECT table_type FROM information_schema.tables "
            "WHERE table_catalog=current_database() AND table_schema=? AND table_name=?",
            (schema, table),
        ).fetchone()
        if details is None:
            raise DatabaseError(f"No table or view named {table!r} in {schema!r}.")
        kind = details[0]
        columns = self.db.execute(
            "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_catalog=current_database() AND table_schema=? AND table_name=? ORDER BY ordinal_position",
            (schema, table),
        ).fetchall()
        if kind == "VIEW":
            ddl = self.db.execute(
                "SELECT sql FROM duckdb_views() WHERE database_name=current_database() AND schema_name=? AND view_name=?",
                (schema, table),
            ).fetchone()
            constraints, indexes = [], []
        else:
            ddl = self.db.execute(
                "SELECT sql FROM duckdb_tables() WHERE database_name=current_database() AND schema_name=? AND table_name=?",
                (schema, table),
            ).fetchone()
            constraints = self.db.execute(
                "SELECT constraint_type, constraint_text FROM duckdb_constraints() "
                "WHERE database_name=current_database() AND schema_name=? AND table_name=?",
                (schema, table),
            ).fetchall()
            indexes = self.db.execute(
                "SELECT index_name, is_unique, expressions FROM duckdb_indexes() "
                "WHERE database_name=current_database() AND schema_name=? AND table_name=?",
                (schema, table),
            ).fetchall()
        return {"schema": schema, "name": table, "kind": kind, "ddl": ddl[0] if ddl else None,
                "columns": [
                    {"name": name, "type": dtype, "not_null": nullable == "NO", "default": default}
                    for name, dtype, nullable, default in columns
                ],
                "constraints": [{"type": dtype, "definition": definition} for dtype, definition in constraints],
                "indexes": [{"name": name, "unique": unique, "expressions": expr} for name, unique, expr in indexes]}

    def query(self, sql, maximum=0):
        import duckdb

        statements = self.db.extract_statements(sql)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise DatabaseError("Supply one read-only SELECT query.")
        cursor = self.db.execute(statements[0])
        columns = tuple(Column(info[0], str(info[1])) for info in cursor.description)
        rows = (row for batch in iter(lambda: cursor.fetchmany(2048), []) for row in batch)
        if maximum:
            from itertools import islice
            rows = islice(rows, maximum)
        return Dataset(columns, rows)


@contextmanager
def delimited_input(path, kind, options):
    open_text = gzip.open if path.suffix.lower() == ".gz" else open
    delimiter = options.delimiter or ("\t" if kind == "tsv" else ",")
    with open_text(path, "rt", newline="", encoding=options.encoding) as file:
        rows = csv.reader(file, delimiter=delimiter, strict=True)
        yield next(rows, []), rows


def checked_rows(names, rows):
    for number, row in enumerate(rows, 2):
        if len(row) != len(names):
            raise DatabaseError(f"Record {number:,} has {len(row)} fields. Expected {len(names)}.")
        yield row


def create_input_table(db, names, rows, null=None):
    require_names(names, case_sensitive=False)
    db.execute("CREATE TABLE data (" + ", ".join(map(identifier, names)) + ")")
    placeholders = ", ".join("?" for _ in names)

    def convert():
        for row in checked_rows(names, rows):
            yield tuple(None if null is not None and value == null else sqlite_value(value) for value in row)

    for batch in blocks(convert()):
        db.executemany(f"INSERT INTO data VALUES ({placeholders})", batch)
    db.commit()
    db.execute("PRAGMA query_only = ON")
    db.execute("PRAGMA trusted_schema = OFF")


def report_rows(lines, delimiter=None):
    import re

    data = (line.strip() for line in lines if line.strip())
    if delimiter:
        reader = csv.reader(data, delimiter=delimiter, strict=True)
        for row in reader:
            if len(row) > 1:
                yield tuple(value.strip() for value in row)
    else:
        for line in data:
            row = tuple(re.split(r"\s{2,}", line.strip()))
            if len(row) > 1:
                yield row


def using_ocr(options):
    from types import SimpleNamespace

    return SimpleNamespace(**{**vars(options), "report_mode": "ocr"})


def stage_pdf(db, path, options):
    from ocr import stage_ocr

    if options.report_mode in {"ocr", "ocr-table"}:
        stage_ocr(db, path, options)
        return

    import pdfplumber

    with pdfplumber.open(path) as pdf:
        if options.report_mode == "text":
            rows = report_rows(
                (line for page in pdf.pages for line in (page.extract_text(layout=True) or "").splitlines()),
                options.delimiter,
            )
            header = next(rows, ())
            def records():
                for row in rows:
                    if row != tuple(header):
                        yield row
            create_input_table(db, header, records())
            return
        if options.sheet:
            try:
                chosen = int(options.sheet)
            except ValueError as error:
                raise DatabaseError("Use a one-based PDF table number.") from error
            if chosen < 1:
                raise DatabaseError("Use a one-based PDF table number.")
        else:
            chosen = None
        tables = (table for page in pdf.pages for table in page.extract_tables() if len(table) >= 2)
        header = None
        saved = []
        for number, table in enumerate(tables, 1):
            if chosen is not None and number != chosen:
                continue
            fields = tuple((cell or "").strip() or f"field_{index}" for index, cell in enumerate(table[0], 1))
            if header is None:
                header = fields
            if header != fields:
                raise DatabaseError("The PDF contains different table layouts. Choose a table number to extract.")
            saved.extend(table[1:])
            if chosen is not None:
                break
        if header is None:
            if options.report_mode == "auto" and options.sheet is None:
                fallback = using_ocr(options)
                stage_ocr(db, path, fallback)
                return
            raise DatabaseError("No matching PDF table was found. Choose a different table, spaced text, or scanned-page OCR.")
        create_input_table(db, header, saved)


def stage_xml(db, path):
    from xml.etree import ElementTree

    entries = iter(ElementTree.parse(path).getroot())
    first = next(entries, None)
    if first is None:
        raise DatabaseError("XML source contains no record elements.")
    def normalize(entry):
        return [(child.get("name") or child.tag, None if child.get("null") == "true" else child.text)
                for child in entry]
    header = [name for name, _ in normalize(first)]
    def records():
        from itertools import chain
        for entry in chain([first], entries):
            fields = normalize(entry)
            if [name for name, _ in fields] != header:
                raise DatabaseError("XML records have different fields or ordering.")
            yield tuple(value for _, value in fields)
    create_input_table(db, header, records())


def stage_sqlite(db, path, kind, options):
    if kind in {"csv", "tsv"}:
        with delimited_input(path, kind, options) as (names, rows):
            create_input_table(db, names, rows, options.input_null)
    elif kind == "xlsx":
        from openpyxl import load_workbook

        with closing(load_workbook(path, read_only=True, data_only=True, keep_links=False)) as workbook:
            if not workbook.worksheets or (options.sheet and options.sheet not in workbook.sheetnames):
                raise DatabaseError(f"Select an available sheet from {workbook.sheetnames}.")
            sheet = workbook[options.sheet] if options.sheet else workbook.worksheets[0]
            records = sheet.values
            header = list(next(records, ()))
            while header and header[-1] is None:
                header.pop()
            def trimmed():
                for row in records:
                    end = len(header)
                    if len(row) < end:
                        yield (*row, *((None,) * (end - len(row))))
                    else:
                        yield row[:end] if all(value is None for value in row[end:]) else row
            create_input_table(db, [str(name) if name is not None else "" for name in header], trimmed())
    elif kind in {"excel-legacy", "ods"}:
        from python_calamine import CalamineWorkbook
        workbook = CalamineWorkbook.from_path(str(path))
        sheet_names = workbook.sheet_names
        if not sheet_names or (options.sheet and options.sheet not in sheet_names):
            raise DatabaseError(f"Select an available sheet from {sheet_names}.")
        worksheet = workbook.get_sheet_by_name(options.sheet or sheet_names[0])
        rows = iter(worksheet.to_python())
        header = [str(value) if value is not None else "" for value in next(rows, ())]
        create_input_table(db, header, rows)
    elif kind == "pdf":
        stage_pdf(db, path, options)
    elif kind == "xml":
        stage_xml(db, path)
    elif kind == "report":
        with path.open(encoding=options.encoding) as report:
            rows = report_rows(report, options.delimiter)
            header = next(rows, ())
            create_input_table(db, header, (row for row in rows if row != header))
    else:
        from dbfread import DBF

        encoding = None if options.encoding == "utf-8-sig" else options.encoding
        table = DBF(str(path), encoding=encoding, ignore_missing_memofile=False)
        create_input_table(db, table.field_names, (tuple(record.values()) for record in table))


@contextmanager
def open_file(path, options, *, source_kind=None, staging=None):
    kind = source_kind or identify(path)["format"]
    if kind not in DIRECT:
        raise DatabaseError(f"Format {kind!r} requires the matching provider. See references/data-workflows.md.")
    if kind == "sqlite":
        with closing(sqlite_reader(path)) as db:
            yield SQLiteSource(db, options.timeout)
    elif kind in {"duckdb", "parquet", "json", "jsonl"}:
        import duckdb

        config = {"autoinstall_known_extensions": "false", "autoload_known_extensions": "false"}
        if kind == "duckdb":
            config["enable_external_access"] = "false"
        if kind == "parquet":
            config["enable_external_file_cache"] = "false"
        if kind == "duckdb":
            location = str(path)
        elif kind in {"json", "jsonl"} and staging:
            location = str(staging / "input.duckdb")
        else:
            location = ":memory:"
        with closing(duckdb.connect(location, read_only=kind == "duckdb", config=config)) as db:
            if kind == "parquet":
                db.execute("SET allowed_paths = ?", [[str(path)]])
                db.execute("SET enable_external_access=false")
                db.read_parquet(str(path)).create_view("data")
            elif kind in {"json", "jsonl"}:
                db.execute("LOAD json")
                mode = "newline_delimited" if kind == "jsonl" else "auto"
                db.execute("CREATE TABLE data AS SELECT * FROM read_json_auto(?, format=?)", [str(path), mode])
                db.execute("SET enable_external_access=false")
            db.execute("SET lock_configuration=true")
            yield DuckSource(db)
    else:
        location = staging / "input.sqlite" if staging else ":memory:"
        with closing(sqlite3.connect(location)) as db:
            if staging:
                db.execute("PRAGMA temp_store=FILE")
            stage_sqlite(db, path, kind, options)
            yield SQLiteSource(db, options.timeout)


def select_data(source, *, table=None, schema=None, sql=None, maximum=0):
    if sql is not None:
        return source.query(sql, maximum)
    metadata = source.describe(table, schema)
    dataset = source.query("SELECT * FROM " + source.quote_table(table, schema), maximum)
    types = {column["name"]: column.get("type") for column in metadata["columns"]}
    dataset.columns = tuple(Column(column.name, column.native_type or types.get(column.name)) for column in dataset.columns)
    return dataset
