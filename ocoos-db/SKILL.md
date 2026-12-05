---
name: ocoos-db
description: Extract scanned PDF text and tables with offline OCR, inspect and maintain databases, create native backups and restore them, prepare and compare datasets, and export verified data with Ocoos DB.
---

# Ocoos DB

Use the Ocoos DB engine for database, report, OCR, preparation, backup, and restore work. Use the bundled desktop application or its CLI. From a source checkout run `ocoos-db/scripts/ocoos-db capabilities` on macOS or Linux, or `python ocoos-db/scripts/ocoos_db.py capabilities` on Windows. A stripped skill installation can reference the packaged CLI. The matching [public release](https://github.com/askammin/ocoos-db/releases) bundles local engines, OCR, and JDBC drivers.

## Work from the source to the deliverable

- When the user gives an authorized local path, run the bundled analyze-local command and save a new report on the device. For multiple inputs, pass the local paths together to produce one batch report. Use one path directly for a single 50 GB SQLite, DuckDB, CSV, or Parquet file. For CSV and Parquet, use a launcher whose capabilities list them under local_analysis_in_place. Keep the source and report on the device and return the receipt and path. Follow [local file analysis](references/data-workflows.md#local-file-analysis) for Mac and Windows launchers and for local custom queries.
- Identify the exact file engine and supported adapter. Use `detect` for uncertain extensions and `tables` and `describe` for catalog inspection. Work on the files or connections authorized by the user.
- For scanned documents use `ocr` or choose the PDF extraction mode. Set pages, languages, rotation, and column boundaries as needed. Check sample rows, totals, and recognition confidence against the pages. See [native backup and OCR](references/backup-and-ocr.md) for commands and coverage.
- Use read-only SELECT access for analysis. Determine table grain, types, keys, missing data, and join rules. Use `profile`, `compare`, or `schema-compare` for observed differences and label bounded previews.
- Use `admin` to inspect the database. Preview maintenance through `maintenance`; apply changes within the user's authorization. Use `backup` and `restore` for native data recovery. Verify the backup format and restore target. Restore into a new file or empty server database and confirm trust in executable database definitions. Check an uncertain destination before retrying a write.
- Build reusable JSON workflows for transformations and file exports. Verify row counts and type conversions in the delivered file or database. See [data workflows](references/data-workflows.md) for query, workflow, connection, and export examples.

Keep source material, database credentials, and temporary data out of shared recipes and logs unless the user requests a specific disclosure. Use the local desktop engine for offline work with private files. When working in ChatGPT without the bundled local runtime, verify what you can access and identify the local or vendor dependency instead of claiming an OCR, backup, restore, or write ran.
