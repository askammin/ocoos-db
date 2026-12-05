# Ocoos DB data workflows

Run `ocoos-db --help` or `ocoos-db COMMAND --help` for the local interface. The application and CLI share the same engine. A source can be a file, a bundled connector, or a user-provided JDBC driver.

## Local file analysis

Pass an absolute file path from a local desktop task or choose **Analyze local path** in Ocoos DB. The command writes a JSON report and prints a short receipt with the output path, file size and counts. Keep the database and report on the device. Include rows or report details in chat only when the user asks for that disclosure.

On Apple Silicon macOS, invoke the packaged CLI from the application's Resources directory. Adjust the app location to match its installation.

```sh
"/Applications/Ocoos DB.app/Contents/Resources/ocoos-db" analyze-local "$HOME/Data/warehouse.sqlite" --table orders --output "$HOME/Data/orders-analysis.json"
```

On Windows x64, the unpacked ZIP contains **Ocoos DB CLI.cmd** alongside the desktop EXE. If using the self-extracting EXE, start it once and locate the matching CLI inside Ocoos DB's Portable directory under Local App Data. Use the launcher whose capabilities include local_analysis_in_place for direct CSV and Parquet analysis.

```powershell
& 'C:\Tools\Ocoos DB\Ocoos DB CLI.cmd' analyze-local 'D:\Data\warehouse.sqlite' --table orders --output 'D:\Data\orders-analysis.json'
```

- Pass several paths to the same command to analyze them as a batch and write one report. The same table and schema options apply to each input. The desktop app accepts one path per line. For one 50 GB SQLite, DuckDB, CSV, or Parquet file, pass its path as a single input.
- SQLite and DuckDB open in place in read-only mode. Analyze local path streams CSV and TSV directly. Parquet queries project the columns they need from the selected file. JSON and JSONL use local temporary storage for staging.
- A file with one table is profiled automatically. For multiple tables, supply the exact table name and schema when needed. Omitting the table gives a catalog.
- A profile includes row counts and null counts by column. The default analyzes up to 10,000 rows and reports whether more rows exist. Use --limit 0 for a complete scan. Use --timeout to allow a longer SQLite scan in seconds.
- For custom metrics in a native database or Parquet file, use export with a read-only SQL query and a local output file. The receipt is enough to report completion. Open database or report contents in the model context only at the user's direction.

## Inspect, analyze, and deliver

```sh
ocoos-db detect ./unknown.db ./orders.xlsx
ocoos-db describe ./orders.sqlite --table line_items
ocoos-db profile ./orders.sqlite --table line_items --limit 0
ocoos-db explain ./orders.sqlite --sql "SELECT * FROM line_items WHERE order_id = 123"
ocoos-db export ./orders.sqlite --sql-file extract.sql -o ./line_items.parquet
ocoos-db compare ./old.sqlite --table line_items --against ./new.sqlite --against-table line_items --key item_id
ocoos-db schema-compare ./old.sqlite --table line_items --against ./new.sqlite --against-table line_items
ocoos-db transfer ./orders.sqlite --table line_items -o ./inventory.sqlite --target-table line_items
ocoos-db backup ./orders.sqlite -o ./orders-backup.sqlite
```

- `query` returns a bounded preview. `profile --limit 0` scans all rows. Distinct tracking is capped at 10,000 values per column.
- SQL supports one read-only SELECT. Use exact schema and column names, quote database identifiers for their dialect, and assign unique column aliases. JDBC sources should use read-only credentials.
- The output receipt includes row count, columns, and a SHA-256 digest for a newly written file. Fresh files publish atomically. A path that overlaps a source or its sidecars is rejected. Use `--spreadsheet-safe` when opening delimited output as a spreadsheet and preserving formula-like text as literal text matters.
- CSV and TSV preserve text on import. NULL defaults to an empty field on export and can use a marker. JSON represents binary in a tagged Base64 object and decimal values as strings. XML stores field names as attributes. XLSX writes strings as text cells, keeps decimals and large integers as text, and splits sheets at Excel's row limit. DOCX and PDF are bounded document exports with a 2,000-row default. Use Parquet or a database for larger machine-readable results.
- SQLite transfer creates a data table with the result's fields. It does not recreate application triggers, roles, indexes, or foreign keys. Use native SQLite backup when you need the complete database. DuckDB and Parquet map scalar types and require explicit casts for incompatible or mixed values. Verify loss-sensitive precision, timestamps, binary, and nested values.
- For JDBC append, prepare a target table with compatible data types and alias source columns to the exact destination names. Run `--dry-run` first to validate matching columns. Check constraints, expected keys, and counts independently. MySQL/MariaDB append is supported for InnoDB. Access and H2 file presets read files. Custom JDBC can configure a separately authorized writable database.

## Sources and reports

For scanned-page OCR and native backup or restore, see [backup and OCR](backup-and-ocr.md).

- Select an Excel or ODS worksheet by name using `--sheet`. XLSX extracts stored formula results where available. For CSV/TSV set the delimiter and encoding when necessary.
- Use `--sheet 2` to select the second detected table in a PDF. Use `--report-mode text` for lines with columns separated by repeated spaces. TXT and PRN accept the same text layout or an explicit single-character delimiter. Use the OCR modes for scans. Handwriting, irregular page layouts, embedded attachments, and vendor PDF model files may require specialized extraction. Reconcile headers, rows and totals against the original pages.
- If an Access file requires a password or the UCanAccess driver lacks support for a special field, use a vendor-supported export or an authorized JDBC/ODBC path. DBF memo sidecars must stay next to their source.
- A server backup is an engine-specific format. Restore supported backups to a separate compatible environment when the user authorizes a restore. PostgreSQL commonly needs pg_restore or psql. SQL Server backups and data files need the matching SQL Server restore or attach mechanism. Vendor data directories, encrypted SQLite, and physical files require the corresponding engine, keys, and permissions. Treat dump scripts as executable input and review them before restore. Use native tools for MongoDB, Redis, LMDB, RocksDB, and other non-JDBC file stores or convert a permitted native export.

## JDBC connection profiles

A standard profile can hold `engine`, `host`, `port`, `database`, `user`, and `tls` for a bundled connector. Use an environment-backed profile to avoid writing secrets into JSON. Store the URL, user, and password in local environment variables through an approved secret mechanism.

```json
{
  "jdbc": {
    "url_env": "MY_DATABASE_JDBC_URL",
    "driver": "org.postgresql.Driver",
    "jars": ["/path/to/postgresql-driver.jar"],
    "user_env": "MY_DATABASE_USER",
    "password_env": "MY_DATABASE_PASSWORD"
  }
}
```

Use `ocoos-db tables --connection profile.json` or `ocoos-db transfer local.sqlite --table data --target-connection profile.json --target-table data --target-schema public --append`. Keep URLs with credentials out of shell arguments and shared files. Desktop custom JDBC asks for the class and JARs separately. Bundled server profiles support standard authentication. Use a trusted, compatible driver and verify engine-specific authentication, certificate, and SQL requirements.

## Workflow recipes

Inputs can point to different datasets. Each contains a name, a source and either a table and optional schema or a SQL SELECT. Transforms execute in order on the first input. Subsequent inputs can be joined or appended.

```json
{
  "inputs": [
    {"name": "orders", "source": {"path": "/path/to/orders.csv"}, "table": "data"}
  ],
  "steps": [
    {"action": "trim", "column": "customer"},
    {"action": "cast", "column": "quantity", "type": "BIGINT"},
    {"action": "filter", "column": "quantity", "operator": ">", "value": 0}
  ],
  "output": "/path/to/clean_orders.xlsx"
}
```

Omit `output` to preview. Run `ocoos-db workflow workflow.ocoos.json`. See the desktop Prepare view for supported transforms. Keep temporary data and credentials out of shared workflow files. Validate shared recipes against supplied sources before running them.
