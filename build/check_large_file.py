"""Exercise the packaged local agent on a real 10 GiB+ synthetic SQLite file."""
import hashlib
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from shutil import disk_usage
from tempfile import TemporaryDirectory


def main():
    launcher = Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory(prefix="ocoos-large-file-") as folder:
        directory = Path(folder)
        path = directory / "Local Swiss data - café.sqlite"
        output = directory / "Local report.json"
        row_count, blob_size = 656, 16 * 1024**2
        if disk_usage(directory).free < 12 * 1024**3:
            raise SystemExit("The large-file check needs 12 GiB of free temporary storage.")
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.executescript(
                "PRAGMA page_size=65536; PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;"
                'CREATE TABLE "Large Sample" (id INTEGER PRIMARY KEY, payload BLOB, marker TEXT);'
            )
            connection.executemany('INSERT INTO "Large Sample" VALUES (?, zeroblob(?), ?)',
                                   ((i, blob_size, None if i % 2 else "RAW-FIXTURE-VALUE")
                                    for i in range(1, row_count + 1)))
        before = path.stat()
        assert before.st_size > 10 * 1024**3
        print(f"Testing {before.st_size:,} bytes from a local SQLite path.", flush=True)
        completed = subprocess.run(
            [str(launcher), "analyze-local", str(path), "--table", "Large Sample", "--limit", "0",
             "--timeout", "900", "--output", str(output)],
            check=True, capture_output=True, text=True, encoding="utf-8", timeout=930,
        )
        receipt = json.loads(completed.stdout)
        report_bytes = output.read_bytes()
        report = json.loads(report_bytes)
        assert receipt["source_bytes"] == before.st_size and receipt["rows_analyzed"] == row_count
        assert receipt["complete"] and receipt["sha256"] == hashlib.sha256(report_bytes).hexdigest()
        assert [column["nulls"] for column in report["profile"]["columns"]] == [0, 0, row_count // 2]
        assert "Large Sample" not in completed.stdout and b"RAW-FIXTURE-VALUE" not in report_bytes
        after = path.stat()
        assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        print(f"Verified {row_count} rows on {sys.platform}. The report stayed local and stdout contained only a receipt.")


if __name__ == "__main__":
    main()
