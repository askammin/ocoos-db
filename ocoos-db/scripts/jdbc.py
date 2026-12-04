import datetime as dt
import os
import re
import sys
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from common import Column, DatabaseError, Dataset, identifier, require_names, text_value


@dataclass(frozen=True)
class ConnectionSpec:
    url_env: str | None
    driver: str
    jars: tuple[str, ...]
    user_env: str | None = None
    password_env: str | None = None
    url: str | None = field(default=None, repr=False)
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)


def environment_value(name):
    if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or not os.environ.get(name):
        raise DatabaseError(f"Set the JDBC environment variable {name or 'selected for this connection'}.")
    return os.environ[name]


def initialize(specs):
    import jpype

    paths = []
    for spec in specs:
        if spec is None:
            continue
        for jar in spec.jars:
            path = Path(jar).expanduser().resolve(strict=True)
            if not path.is_file() or path.suffix.lower() != ".jar":
                raise DatabaseError("Provide each JDBC driver library as a local JAR file.")
            paths.append(str(path))
    if not jpype.isJVMStarted():
        home = os.environ.get("JAVA_HOME")
        choices = {
            "darwin": "lib/server/libjvm.dylib",
            "win32": "bin/server/jvm.dll",
        }
        relative = choices.get(sys.platform, "lib/server/libjvm.so")
        if home:
            candidate = Path(home) / relative
        else:
            default = Path(os.fsdecode(jpype.getDefaultJVMPath()))
            candidate = default / relative if default.is_dir() else default
        if not candidate.is_file():
            raise DatabaseError("A compatible JVM could not be located. Select the bundled Java runtime or set JAVA_HOME.")
        jpype.startJVM(str(candidate), classpath=list(dict.fromkeys(paths)), convertStrings=True)


def connect(spec, *, writing=False):
    import jpype

    url = spec.url or environment_value(spec.url_env)
    if not url.startswith("jdbc:"):
        raise DatabaseError("The selected environment variable must contain a JDBC URL.")
    props = jpype.JClass("java.util.Properties")()
    for key, variable in (("user", spec.user_env), ("password", spec.password_env)):
        if variable:
            props.setProperty(key, environment_value(variable))
    for key, value in (("user", spec.username), ("password", spec.password)):
        if value is not None:
            props.setProperty(key, value)
    driver = jpype.JClass(spec.driver)()
    connection = driver.connect(url, props)
    if connection is None:
        raise DatabaseError("This JDBC driver did not recognize the URL.")
    try:
        metadata = connection.getMetaData()
        if writing:
            if not metadata.supportsTransactions():
                raise DatabaseError("Use the database's native bulk loader for this nontransactional destination.")
            connection.setAutoCommit(False)
        else:
            try:
                connection.setReadOnly(True)
            except jpype.JClass("java.sql.SQLFeatureNotSupportedException"):
                pass
            if metadata.supportsTransactions():
                connection.setAutoCommit(False)
    except BaseException:
        connection.close()
        raise
    return connection


def reviewed_query(sql):
    import sqlparse
    from sqlparse import tokens

    statements = [statement for statement in sqlparse.parse(sql) if str(statement).strip().strip(";")]
    if len(statements) != 1 or statements[0].get_type() != "SELECT":
        raise DatabaseError("Supply one read-only JDBC SELECT statement.")
    blocked = {"INTO", "CALL", "EXEC", "EXECUTE", "ATTACH", "DETACH", "COPY", "INSTALL", "LOAD", "FOR UPDATE"}
    for token in statements[0].flatten():
        if token.ttype in tokens.Keyword and (token.normalized in blocked or token.ttype in tokens.Keyword.DDL
                or (token.ttype in tokens.Keyword.DML and token.normalized != "SELECT")):
            raise DatabaseError(f"Query contains a write or control operation ({token.normalized}).")


def statement_limits(statement, timeout, maximum=0):
    import jpype

    unsupported = jpype.JClass("java.sql.SQLFeatureNotSupportedException")
    for setter, value in ((statement.setQueryTimeout, timeout), (statement.setFetchSize, 2048)):
        try:
            setter(value)
        except unsupported:
            pass
    if maximum:
        try:
            statement.setMaxRows(maximum)
        except unsupported:
            pass


INTEGRAL = {-6, -5, 4, 5}
APPROXIMATE = {6, 7, 8}
FIXED_POINT = {2, 3}
BINARY = {-4, -3, -2, 2004}
BOOLEAN = {-7, 16}
SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "pg_toast", "mysql", "sys", "performance_schema"}


def read_rows(result, maximum=0):
    metadata = result.getMetaData()
    kinds = [metadata.getColumnType(i) for i in range(1, metadata.getColumnCount() + 1)]
    number = 0
    while (not maximum or number < maximum) and result.next():
        number += 1
        row = []
        for index, kind in enumerate(kinds, 1):
            if kind in BINARY:
                raw = result.getBytes(index)
                value = bytes(raw) if raw is not None else None
            elif kind in BOOLEAN and (kind != -7 or metadata.getPrecision(index) <= 1):
                raw = result.getBoolean(index)
                value = None if result.wasNull() else bool(raw)
            elif kind in APPROXIMATE:
                raw = result.getDouble(index)
                value = None if result.wasNull() else float(raw)
            else:
                raw = result.getString(index)
                value = raw
                if raw is not None:
                    if kind in INTEGRAL:
                        value = int(raw)
                    elif kind in FIXED_POINT:
                        value = Decimal(raw)
            row.append(value)
        yield tuple(row)


class JDBCSource:
    def __init__(self, connection, timeout):
        self.connection = connection
        self.metadata = connection.getMetaData()
        self.catalog = connection.getCatalog()
        try:
            self.schema = connection.getSchema()
        except AttributeError:
            self.schema = None
        except Exception as error:
            if type(error).__name__.split(".")[-1] != "SQLFeatureNotSupportedException":
                raise
            self.schema = None
        self.quote = self.metadata.getIdentifierQuoteString().strip()
        self.timeout = timeout

    def quote_table(self, table, schema=None):
        quote = self.quote
        if not quote:
            raise DatabaseError("This driver did not supply identifier quoting. Use reviewed native SQL.")
        parts = [part for part in (schema, table) if part is not None]
        return ".".join(identifier(part, quote) for part in parts)

    def pattern(self, name):
        if name is None:
            return None
        esc = self.metadata.getSearchStringEscape()
        return name.replace(esc, esc * 2).replace("%", esc + "%").replace("_", esc + "_") if esc else name

    def tables(self, schema=None):
        entries = []
        with closing(self.metadata.getTables(self.catalog, self.pattern(schema), None, None)) as result:
            while result.next():
                namespace = result.getString("TABLE_SCHEM")
                kind = result.getString("TABLE_TYPE")
                if schema is None and (str(namespace).lower() in SYSTEM_SCHEMAS or kind.startswith("SYSTEM")):
                    continue
                if schema is not None and namespace != schema:
                    continue
                entries.append({"catalog": result.getString("TABLE_CAT"), "schema": namespace,
                                "name": result.getString("TABLE_NAME"), "kind": kind})
        return entries

    def describe(self, table, schema=None, *, keys=True):
        import jpype

        matches = {}
        with closing(self.metadata.getColumns(self.catalog, self.pattern(schema), self.pattern(table), None)) as result:
            while result.next():
                namespace = result.getString("TABLE_SCHEM")
                if result.getString("TABLE_NAME") != table or (schema is not None and namespace != schema):
                    continue
                catalog = result.getString("TABLE_CAT")
                matches.setdefault((catalog, namespace), []).append({
                    "name": result.getString("COLUMN_NAME"), "type": result.getString("TYPE_NAME"),
                    "jdbc_type": int(result.getInt("DATA_TYPE")), "ordinal": int(result.getInt("ORDINAL_POSITION")),
                    "not_null": int(result.getInt("NULLABLE")) == 0, "default": result.getString("COLUMN_DEF")
                })
        if len(matches) > 1 and schema is None:
            in_default = {key: value for key, value in matches.items() if key[1] == self.schema}
            if len(in_default) == 1:
                matches = in_default
        if len(matches) != 1:
            raise DatabaseError(f"Driver metadata did not identify one exact table {table!r}. Check schema and case.")
        (catalog, schema), columns = next(iter(matches.items()))
        result = {"catalog": catalog, "schema": schema, "name": table,
                  "columns": sorted(columns, key=lambda column: column["ordinal"])}
        if keys:
            try:
                with closing(self.metadata.getPrimaryKeys(catalog, schema, table)) as metadata:
                    primary = []
                    while metadata.next():
                        primary.append((int(metadata.getShort("KEY_SEQ")), metadata.getString("COLUMN_NAME")))
                    result["primary_key"] = [column for _, column in sorted(primary)]
                with closing(self.metadata.getImportedKeys(catalog, schema, table)) as metadata:
                    foreign = []
                    while metadata.next():
                        foreign.append({field.lower(): metadata.getString(field)
                                        for field in ("FKCOLUMN_NAME", "PKTABLE_SCHEM", "PKTABLE_NAME", "PKCOLUMN_NAME")})
                    result["foreign_keys"] = foreign
                with closing(self.metadata.getIndexInfo(catalog, schema, table, False, True)) as metadata:
                    indexes = []
                    while metadata.next():
                        name = metadata.getString("INDEX_NAME")
                        if name is not None:
                            indexes.append({"name": name, "column": metadata.getString("COLUMN_NAME"),
                                            "unique": not metadata.getBoolean("NON_UNIQUE")})
                    result["indexes"] = indexes
            except jpype.JClass("java.sql.SQLFeatureNotSupportedException"):
                result["metadata_note"] = "This driver does not expose all key or index metadata."
        return result

    def query(self, sql, maximum=0):
        reviewed_query(sql)
        statement = self.connection.createStatement()
        try:
            statement_limits(statement, self.timeout, maximum)
            result = statement.executeQuery(sql)
            metadata = result.getMetaData()
            columns = tuple(Column(metadata.getColumnLabel(i), metadata.getColumnTypeName(i))
                            for i in range(1, metadata.getColumnCount() + 1))
        except BaseException:
            statement.close()
            raise

        def rows():
            with closing(statement), closing(result):
                yield from read_rows(result, maximum)

        return Dataset(columns, rows())


@contextmanager
def open_jdbc(spec, timeout):
    with closing(connect(spec)) as connection:
        yield JDBCSource(connection, timeout)


def bind(statement, index, value, kind):
    import jpype

    if value is None:
        statement.setNull(index, kind)
    elif isinstance(value, (bytes, memoryview, bytearray)):
        statement.setBytes(index, bytes(value))
    elif isinstance(value, bool):
        statement.setBoolean(index, value)
    elif isinstance(value, int) and -(2**63) <= value < 2**63:
        statement.setLong(index, value)
    elif isinstance(value, (int, Decimal)):
        statement.setBigDecimal(index, jpype.JClass("java.math.BigDecimal")(str(value)))
    elif isinstance(value, float):
        statement.setDouble(index, value)
    elif kind in {91, 92, 93, 2013, 2014} and isinstance(value, (str, dt.date, dt.time)):
        time_class = {91: "LocalDate", 92: "LocalTime", 93: "LocalDateTime",
                      2013: "OffsetTime", 2014: "OffsetDateTime"}[kind]
        text = text_value(value)
        if kind in {93, 2014}:
            text = text.replace(" ", "T", 1)
        statement.setObject(index, jpype.JClass("java.time." + time_class).parse(text), kind)
    elif kind == 1111:
        statement.setObject(index, text_value(value), kind)
    else:
        statement.setString(index, text_value(value))


def append_jdbc(dataset, spec, table, schema, timeout, *, dry_run=False):
    from common import blocks

    with closing(connect(spec, writing=not dry_run)) as connection:
        source = JDBCSource(connection, timeout)
        details = source.describe(table, schema, keys=False)
        columns = {column["name"]: column["jdbc_type"] for column in details["columns"]}
        require_names(dataset.names)
        missing = [name for name in dataset.names if name not in columns]
        if missing:
            raise DatabaseError(f"Destination columns missing {missing}. Use SQL aliases or prepare the target table.")
        qualified = source.quote_table(table, details["schema"])
        if dry_run:
            return {"mode": "plan", "target_table": qualified, "columns": dataset.names}
        if source.metadata.getDatabaseProductName().lower() in {"mysql", "mariadb"}:
            catalog = details["schema"] or details["catalog"]
            with closing(connection.prepareStatement(
                "SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=? AND TABLE_NAME=?"
            )) as check:
                check.setString(1, catalog)
                check.setString(2, table)
                with closing(check.executeQuery()) as result:
                    if not result.next() or str(result.getString(1)).upper() != "INNODB":
                        raise DatabaseError("JDBC append requires a MySQL or MariaDB InnoDB destination table.")
        names = ", ".join(identifier(name, source.quote) for name in dataset.names)
        slots = ", ".join("?" for _ in dataset.names)
        rows_written = 0
        batch_counts_known = True
        try:
            with closing(connection.prepareStatement(f"INSERT INTO {qualified} ({names}) VALUES ({slots})")) as statement:
                statement.setQueryTimeout(timeout)
                for batch in blocks(dataset.rows, 512):
                    for row in batch:
                        for index, (name, value) in enumerate(zip(dataset.names, row), 1):
                            bind(statement, index, value, columns[name])
                        statement.addBatch()
                    updates = list(statement.executeBatch())
                    if len(updates) != len(batch) or any(n not in (1, -2) for n in updates):
                        raise DatabaseError("The JDBC driver did not acknowledge every insert.")
                    batch_counts_known = batch_counts_known and all(n == 1 for n in updates)
                    statement.clearBatch()
                    rows_written += len(batch)
        except BaseException:
            connection.rollback()
            raise
        try:
            connection.commit()
        except BaseException as error:
            raise DatabaseError("The JDBC commit result is uncertain. Verify the destination before retrying.") from error
        return {"target_table": qualified, "rows": rows_written, "columns": dataset.names,
                "driver_reported_each_row": batch_counts_known, "mode": "append"}
