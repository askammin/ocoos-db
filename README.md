# Ocoos DB

Ocoos DB is an offline desktop workbench for database exploration, SQL, data preparation, comparison, and export. The desktop app, Codex skill, and Codex agent use the same data engine.

![Ocoos DB query workspace with sample data](docs/workbench.png)

## Get started

- **macOS 13 or later, Apple Silicon** — Download the Mac ZIP, extract it, and move Ocoos DB.app to Applications. This release uses an ad hoc signature.
- **Windows 10 or later, x64** — Download and run the Windows EXE. It extracts the Electron runtime and app files into your local cache. The launcher itself is unsigned. The ZIP offers the same app in an unpacked form and includes a command-line launcher.

Open the sample to explore data immediately. Choose **Open file** for a local source or **Connect** for a database server. The apps include Python, DuckDB, SQLite, Java, six standalone JDBC drivers, and offline OCR for English, German, French, Italian and Spanish. Internet access is unnecessary for local data. A server connection uses your network and the specified server credentials. Connection passwords stay in the running desktop session. Query history stays on the device and can be cleared in **Saved**.

Paste one or more paths into **Analyze local path**. SQLite, DuckDB, CSV, and Parquet files can be analyzed individually at 50 GiB. Native databases open read-only, CSV streams, and Parquet is queried directly. The report and any temporary data stay on the device. The local Codex agent can run the same analysis from a path on Mac and Windows. See the [local file workflow](ocoos-db/references/data-workflows.md#local-file-analysis).

## Workbench

| Area | What this version supports |
| --- | --- |
| Explore | Browse tables and views, inspect types and keys, view foreign-key relationships, write and format SQL, generate basic SELECT statements, sort and search the result preview, profile missing values, chart numeric results, and inspect local query plans. |
| Prepare | Assemble and reorder steps for joins, appends, filters, deduplication, renaming, text cleanup, type conversion, and aggregation. Save a JSON workflow for reuse in the app or CLI. |
| Compare | Compare schemas and count added, removed, changed, and equal rows by key. |
| Administration | Inspect database metadata and storage. Preview and run engine-specific integrity checks, statistics, index rebuilds, vacuum, and checkpoints where supported. |\n| Native backup and restore | Snapshot and restore SQLite, DuckDB and H2 locally. Use the matching vendor clients for native PostgreSQL and MySQL / MariaDB backups and restores into an empty server database. |
| Transfer | Write a fresh SQLite or DuckDB database, append to a SQLite table, or append through a transactional JDBC driver to a prepared destination. Data exports support CSV, TSV, TXT, JSON, JSONL, XML, HTML, Markdown, SQLite SQL, XLSX, DOCX, PDF, and Parquet. |
| Extract | Read SQLite, DuckDB, Access, H2, CSV, TSV, JSON, JSONL, XML, Parquet, DBF, XLSX, XLS, XLSB, and ODS. Extract text or fixed columns from scanned PDFs with offline OCR, or use ruled and spaced-text extraction for searchable documents. |
| Connect | Bundled connectors cover PostgreSQL, MySQL/MariaDB, SQL Server, Firebird, H2, and Microsoft Access. A custom JDBC connection can use a compatible driver and its libraries supplied by the user. |

The application implements workflows found across database IDEs and data-preparation tools, including [DBeaver Enterprise](https://dbeaver.com/docs/dbeaver/Enterprise-Edition/), [Navicat Premium](https://www.navicat.com/en/products/navicat-premium), [Altair Monarch](https://help.altair.com/2023/monarch/help/About_Altair_Monarch_Data_Prep_Studio.htm), [KNIME Analytics Platform](https://www.knime.com/knime-analytics-platform), [Easy Data Transform](https://www.easydatatransform.com/), [DataGrip](https://www.jetbrains.com/datagrip/features/), [TablePlus](https://tableplus.com/docs/getting-started), and [DbVisualizer Pro](https://www.dbvis.com/features/feature-list/). See the [OCR and administration coverage](ocoos-db/references/backup-and-ocr.md) for supported engines and native formats. Replication, SSH/SSO wizards, and automatic cross-engine structural synchronization remain separate vendor workflows.

## Codex skill and agent

The skill is in [ocoos-db](ocoos-db/SKILL.md) and the agent is [ocoos_db.toml](ocoos_db.toml). Clone or download this repository. Run `python3 build/install_codex.py` from its root, then start a Codex chat. Invoke `$ocoos-db` or explicitly ask Codex to use the `ocoos_db` agent. For example:

> Use $ocoos-db to profile my SQLite file, join the customers and orders tables, and export the result to Excel and Parquet.

The desktop app runs locally. Calling a Codex model uses the Codex service. The ChatGPT Work agent instructions are in [ocoos-db-work.md](ocoos-db-work.md).

## CLI and build

Install Python 3.12 and run `python3.12 -m pip install -r requirements.txt`. To use the connectors from source, install a Java 21 runtime and run `python3.12 build/download_drivers.py .drivers`. The delivered releases bundle both runtimes. The packaged Mac CLI is `Ocoos DB.app/Contents/Resources/ocoos-db`. The Windows ZIP includes **Ocoos DB CLI.cmd**.

```sh
ocoos-db tables example.sqlite
ocoos-db query example.sqlite --sql "SELECT * FROM inventory" --limit 100
ocoos-db export example.sqlite --table inventory --output inventory.xlsx
ocoos-db transfer example.sqlite --table inventory --output inventory.duckdb --target-table inventory
ocoos-db ocr scanned.pdf --pages 1-3 --output extracted.xlsx
ocoos-db backup example.sqlite --output native-backup.sqlite
ocoos-db restore native-backup.sqlite --output recovered.sqlite --apply
```

See [the workflow guide](ocoos-db/references/data-workflows.md) for examples and data type notes and [the build guide](build/README.md) for reproducible packaging. To contribute, open an issue or pull request with a small synthetic fixture and the expected result. The CI checks run without access to private databases. New versions are published as tagged GitHub releases.

Code is licensed under Apache 2.0. [Bundled components and brand artwork](THIRD-PARTY.md) carry their own terms.
