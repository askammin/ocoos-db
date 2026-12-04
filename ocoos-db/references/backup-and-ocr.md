# Scanned PDFs and native database operations

## OCR

Ocoos DB uses Apple Vision where available and bundled Tesseract as a local fallback. Windows also includes the five language models. Recognition uses local rasterized pages and can run without internet access.

```sh
ocoos-db ocr scanned.pdf --pages 2-5 --ocr-lang eng+deu --output text-lines.xlsx
ocoos-db ocr scanned.pdf --ocr-columns 35,65 --ocr-header --output dated-register.csv
ocoos-db query scanned.pdf --report-mode ocr --table data --pages 3 --limit 100
```

Use `eng`, `deu`, `fra`, `ita`, or `spa` and join multiple codes with `+`. Specify `--rotate 90` for a rotated source and `--dpi 300` for finer print. Page ranges are one-based. Line output includes page, line, text, and confidence. Scanned table boundaries are percentages from the left edge after rotation. The optional first-row header must fill each column. Check merged cells, irregular page layouts, and low-confidence values against the original pages. The extraction leaves the original PDF intact.

## Administration

```sh
ocoos-db admin accounts.sqlite
ocoos-db maintenance accounts.sqlite --operation integrity
ocoos-db maintenance accounts.sqlite --operation analyze --table invoices
ocoos-db maintenance accounts.sqlite --operation analyze --table invoices --apply
```

Catalog inspection is read-only. Maintenance choices depend on engine, privileges, and the selected table. SQLite offers integrity and foreign-key checks, statistics, index rebuilds and vacuum. DuckDB supports analyze and checkpoint. PostgreSQL includes analyze, vacuum and reindex. MySQL / MariaDB includes check, analyze and optimize. SQL Server supports updating table statistics. Review scope before applying operations that change files or take table locks.

## Native backups and restores

| Engine | Backup | Restore target |
| --- | --- | --- |
| SQLite | Consistent native database file with a quick integrity check | A new SQLite file |
| DuckDB | Native schema and data copy, including database objects supported by DuckDB's copy command | A new DuckDB file |
| H2 | Native ZIP from a closed local .mv.db database | A new .mv.db file |
| PostgreSQL | Custom pg_dump archive using the matching vendor client | An empty database, via pg_restore in a single transaction without ownership or ACL replay |
| MySQL / MariaDB | Native SQL dump using the matching vendor client | An empty database using a scoped account. DDL can commit incrementally |

```sh
ocoos-db backup source.sqlite -o backup.sqlite
ocoos-db restore backup.sqlite -o restored.sqlite --apply
ocoos-db backup source.duckdb -o backup.duckdb
ocoos-db restore backup.duckdb -o restored.duckdb --apply
ocoos-db backup source.mv.db -o backup.zip
ocoos-db restore backup.zip -o restored.mv.db --apply
ocoos-db backup --connection source.json --client-dir /path/to/bin -o backup.dump
ocoos-db restore backup.dump --connection empty-target.json --client-dir /path/to/bin
ocoos-db restore backup.dump --connection empty-target.json --client-dir /path/to/bin --apply --trusted
```

Server operations use the vendor clients supplied on PATH or in the selected bin directory. They require a reachable server and an engine-compatible client version. Standard PostgreSQL and MySQL profiles accept `password_env`, `user_env`, and an optional local `ssl_ca` file for native tools. Use a least-privileged account, especially for SQL dump restoration. Only restore archives you trust. A MySQL consistent transaction backup assumes transactional tables. For server-wide roles, transactional consistency across mixed storage engines, or restoring SQL Server and Firebird native backups, use the corresponding vendor-specific procedure. Check restored schema, representative counts, and application compatibility before switching over.

[DuckDB database copy](https://duckdb.org/docs/current/sql/statements/copy) · [H2 tools](https://h2database.com/html/tutorial.html#backup_online) · [PostgreSQL pg_restore](https://www.postgresql.org/docs/current/app-pgrestore.html) · [MariaDB backup and restore](https://mariadb.com/docs/server/clients-and-utilities/backup-restore-and-import-clients/mariadb-dump)
