"""Verify single-file analysis with populated DuckDB, CSV, and Parquet inputs."""
import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from shutil import disk_usage
from tempfile import TemporaryDirectory

import duckdb


GIB = 1024**3
PAYLOAD_WIDTH = 64 * 1024
MARKER = "RAW-LARGE-FIXTURE-VALUE"
FORMATS = ("duckdb", "csv", "parquet")


def prepare_directory(directory, size_gib):
    if os.name == "nt":
        # The files contain complete records. NTFS compression reduces only
        # allocated blocks, so the analyzer still reads the requested length.
        command = subprocess.run(["compact.exe", "/C", "/Q", str(directory)],
                                 capture_output=True, text=True)
        if command.returncode:
            raise SystemExit(command.stderr or command.stdout)
        if not directory.stat().st_file_attributes & stat.FILE_ATTRIBUTE_COMPRESSED:
            raise SystemExit("The Windows test requires a temporary directory supporting NTFS compression.")
    elif disk_usage(directory).free < (size_gib * 2 + 2) * GIB:
        raise SystemExit(f"The {size_gib} GiB fixture requires additional temporary disk space.")


def write_csv(path, rows):
    padding = b"x" * PAYLOAD_WIDTH
    pair = b"0," + padding + b",MISSING\n1," + padding + b"," + MARKER.encode("ascii") + b"\n"
    block_pairs = 64
    blocks, remaining = divmod(rows // 2, block_pairs)
    with path.open("wb") as file:
        file.write(b"id,payload,marker\n")
        block = pair * block_pairs
        for _ in range(blocks):
            file.write(block)
        file.write(pair * remaining)


def write_native(path, kind, rows):
    sql = (f"SELECT i AS id, repeat('x', {PAYLOAD_WIDTH}) AS payload, "
           f"CASE WHEN i % 2 = 0 THEN NULL ELSE '{MARKER}' END AS marker FROM range({rows}) AS records(i)")
    if kind == "duckdb":
        with duckdb.connect(str(path), config={"threads": "2"}) as database:
            database.execute("SET force_compression='uncompressed'")
            database.execute("CREATE TABLE data AS " + sql)
            database.execute("CHECKPOINT")
    else:
        with duckdb.connect(config={"threads": "2"}) as database:
            database.execute(f"COPY ({sql}) TO ? (FORMAT PARQUET, COMPRESSION UNCOMPRESSED, "
                             "DICTIONARY_SIZE_LIMIT 0, ROW_GROUP_SIZE 2048)", [str(path)])


def check_format(launcher, kind, size_gib):
    rows = (size_gib * GIB // PAYLOAD_WIDTH // 2 + 1) * 2
    with TemporaryDirectory(prefix="ocoos-populated-") as folder:
        directory = Path(folder).resolve()
        prepare_directory(directory, size_gib)
        source = directory / f"Single local café.{kind}"
        output = directory / "Local analysis.json"
        if kind == "csv":
            write_csv(source, rows)
        else:
            write_native(source, kind, rows)
        before = source.stat()
        assert before.st_size >= size_gib * GIB, f"{kind} fixture has just {before.st_size:,} bytes"
        if os.name == "nt":
            assert before.st_file_attributes & stat.FILE_ATTRIBUTE_COMPRESSED
        print(f"Analyzing one {kind} file ({before.st_size:,} bytes) on {sys.platform}.", flush=True)
        command = [str(launcher), "analyze-local", str(source), "--table", "data", "--limit", "0",
                   "--output", str(output)]
        if kind == "csv":
            command.extend(("--input-null", "MISSING"))
        # Verify the formats can be analyzed without a staging directory.
        env = {**os.environ, "OCOOS_DB_ANALYSIS_TEMP": str(directory / "unused-staging")}
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=1200, env=env)
        if result.returncode:
            raise SystemExit(result.stderr or f"Analysis exited with status {result.returncode}.")
        receipt = json.loads(result.stdout)
        report_bytes = output.read_bytes()
        report = json.loads(report_bytes)
        assert receipt["source_format"] == kind and receipt["source_bytes"] == before.st_size
        assert receipt["rows_analyzed"] == rows and receipt["complete"]
        assert receipt["sha256"] == hashlib.sha256(report_bytes).hexdigest()
        assert "sources" not in report and Path(report["source"]["path"]) == source
        assert [column["nulls"] for column in report["profile"]["columns"]] == [0, 0, rows // 2]
        assert MARKER not in result.stdout and MARKER.encode("ascii") not in report_bytes
        assert not (directory / "unused-staging").exists()
        after = source.stat()
        assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        print(f"Verified one {size_gib} GiB {kind} input on {sys.platform}: {rows:,} rows.", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("launcher", type=Path)
    cli.add_argument("--gib", type=int, default=50, choices=(1, 50))
    cli.add_argument("--format", choices=FORMATS, action="append")
    args = cli.parse_args()
    launcher = args.launcher.resolve(strict=True)
    for kind in args.format or FORMATS:
        check_format(launcher, kind, args.gib)


if __name__ == "__main__":
    main()
