"""Exercise the packaged local agent on populated and sparse large SQLite files."""
import argparse
import hashlib
import json
import os
import struct
import sqlite3
import subprocess
import sys
from contextlib import closing
from itertools import islice
from pathlib import Path
from shutil import disk_usage
from tempfile import TemporaryDirectory



def enable_sparse(stream):
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        ioctl = ctypes.WinDLL("kernel32", use_last_error=True).DeviceIoControl
        ioctl.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                          wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
        ioctl.restype = wintypes.BOOL
        transferred = wintypes.DWORD()
        fsctl_set_sparse = 0x900C4
        if not ioctl(msvcrt.get_osfhandle(stream.fileno()), fsctl_set_sparse,
                     None, 0, None, 0, ctypes.byref(transferred), None):
            raise ctypes.WinError(ctypes.get_last_error())


def sparse_database(path, size_gib):
    page_size = 65536
    last_page = size_gib * 1024**3 // page_size
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(
            "PRAGMA page_size=65536; PRAGMA auto_vacuum=OFF;"
            'CREATE TABLE "Large Sample" (id INTEGER PRIMARY KEY, marker TEXT);'
            """INSERT INTO "Large Sample" VALUES (1, NULL), (2, 'RAW-FIXTURE-VALUE');"""
            "PRAGMA writable_schema=ON;"
        )
        root_page = connection.execute("SELECT rootpage FROM sqlite_schema WHERE name='Large Sample'").fetchone()[0]
        assert root_page == 2
        connection.execute("UPDATE sqlite_schema SET rootpage=? WHERE name='Large Sample'", (last_page,))
    # Move the real table page to the end. The gap consists of SQLite freelist
    # pages plus the reserved lock-byte page. Sparse storage keeps the CI fixture small.
    lock_page = 0x40000000 // page_size + 1
    free_pages = (number for number in range(2, last_page) if number != lock_page)
    trunks = []
    while chunk := list(islice(free_pages, page_size // 4 - 7)):
        trunks.append(chunk)
    with path.open("r+b") as stream:
        enable_sparse(stream)
        stream.seek(page_size)
        table_page = stream.read(page_size)
        assert len(table_page) == page_size
        stream.seek((last_page - 1) * page_size)
        stream.write(table_page)
        for index, (page, *leaves) in enumerate(trunks):
            next_page = trunks[index + 1][0] if index + 1 < len(trunks) else 0
            stream.seek((page - 1) * page_size)
            stream.write(struct.pack(f">{2 + len(leaves)}I", next_page, len(leaves), *leaves))
        stream.seek(28)
        stream.write(struct.pack(">III", last_page, trunks[0][0], last_page - 3))
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert connection.execute('SELECT marker FROM "Large Sample" WHERE id=2').fetchone() == ("RAW-FIXTURE-VALUE",)


def check_batch(launcher):
    with TemporaryDirectory(prefix="ocoos-local-batch-") as folder:
        directory = Path(folder)
        sizes = (20, 20, 10)
        sources = [directory / f"Source {index} café.sqlite" for index in range(len(sizes))]
        for source, size in zip(sources, sizes):
            sparse_database(source, size)
        before = [(source.stat().st_size, source.stat().st_mtime_ns) for source in sources]
        output = directory / "Batch report.json"
        result = subprocess.run(
            [str(launcher), "analyze-local", *map(str, sources), "--table", "Large Sample", "--limit", "0",
             "--output", str(output)], capture_output=True, text=True, encoding="utf-8", timeout=120
        )
        if result.returncode:
            raise SystemExit(result.stderr)
        receipt = json.loads(result.stdout)
        report_bytes = output.read_bytes()
        report = json.loads(report_bytes)
        assert receipt["source_count"] == 3 and receipt["rows_analyzed"] == 6 and receipt["complete"]
        assert receipt["source_bytes"] == 50 * 1024**3
        assert [item["source"]["bytes"] for item in report["sources"]] == [size * 1024**3 for size in sizes]
        assert all(item["profile"]["columns"][1]["nulls"] == 1 for item in report["sources"])
        assert receipt["sha256"] == hashlib.sha256(report_bytes).hexdigest()
        assert "Large Sample" not in result.stdout and b"RAW-FIXTURE-VALUE" not in report_bytes
        assert before == [(source.stat().st_size, source.stat().st_mtime_ns) for source in sources]
        print(f"Verified two 20 GiB files in a 50 GiB local batch on {sys.platform}.", flush=True)

def check_single_file(launcher):
    with TemporaryDirectory(prefix="ocoos-single-50-gib-") as folder:
        directory = Path(folder)
        path = directory / "Single 50 GiB café.sqlite"
        output = directory / "Single-file report.json"
        sparse_database(path, 50)
        before = path.stat()
        assert before.st_size == 50 * 1024**3
        result = subprocess.run(
            [str(launcher), "analyze-local", str(path), "--table", "Large Sample",
             "--limit", "0", "--output", str(output)],
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        if result.returncode:
            raise SystemExit(result.stderr)
        receipt = json.loads(result.stdout)
        report_bytes = output.read_bytes()
        report = json.loads(report_bytes)
        assert receipt["source_format"] == "sqlite" and receipt["source_bytes"] == before.st_size
        assert receipt["rows_analyzed"] == 2 and receipt["complete"]
        assert Path(report["source"]["path"]) == path.resolve()
        assert report["profile"]["columns"][1]["nulls"] == 1
        assert receipt["sha256"] == hashlib.sha256(report_bytes).hexdigest()
        assert "Large Sample" not in result.stdout and b"RAW-FIXTURE-VALUE" not in report_bytes
        after = path.stat()
        assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        print(f"Verified one 50 GiB sparse SQLite file ({before.st_size:,} bytes) on {sys.platform}.", flush=True)


def check_populated_file(launcher):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("launcher", type=Path)
    parser.add_argument("--single-only", action="store_true", help="Test just the single 50 GiB file.")
    args = parser.parse_args()
    launcher = args.launcher.resolve(strict=True)
    if not args.single_only:
        check_populated_file(launcher)
        check_batch(launcher)
    check_single_file(launcher)


if __name__ == "__main__":
    main()
