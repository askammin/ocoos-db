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

from check_large_file import enable_sparse


GIB = 1024**3
PAYLOAD_WIDTH = 64 * 1024
SPARSE_CSV_ROW_WIDTH = 512 * 1024
SPARSE_CSV_ENCODING = "utf-32-le"
MARKER = "RAW-LARGE-FIXTURE-VALUE"
FORMATS = ("duckdb", "parquet", "csv")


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


def write_sparse_csv(path, rows):
    # Every row has three UTF-32 fields. Sparse zero ranges encode the payload
    # while leaving each record large enough to test streaming at 50 GiB.
    parts = [(prefix.encode(SPARSE_CSV_ENCODING), suffix.encode(SPARSE_CSV_ENCODING))
             for prefix, suffix in (("0,", ",MISSING\n"), ("1,", f",{MARKER}\n"))]
    header = "id,payload,local_receipt_marker\n".encode(SPARSE_CSV_ENCODING)
    with path.open("wb") as file:
        enable_sparse(file)
        file.seek(len(header) + rows * SPARSE_CSV_ROW_WIDTH - 1)
        file.write(b"\0")
        file.seek(0)
        file.write(header)
        for _ in range(rows // 2):
            for prefix, suffix in parts:
                file.write(prefix)
                file.seek(SPARSE_CSV_ROW_WIDTH - len(prefix) - len(suffix), os.SEEK_CUR)
                file.write(suffix)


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


def extend_native(path, kind, size):
    with path.open("r+b") as file:
        enable_sparse(file)
        if kind == "duckdb":
            file.seek(size - 1)
            file.write(b"\0")
        else:
            # Parquet chunk offsets stay fixed and the footer moves to the new EOF.
            file.seek(-8, os.SEEK_END)
            trailer = file.read(8)
            assert trailer[-4:] == b"PAR1"
            footer_size = int.from_bytes(trailer[:4], "little") + 8
            file.seek(-footer_size, os.SEEK_END)
            end_of_data = file.tell()
            footer = file.read(footer_size)
            file.truncate(end_of_data)
            file.seek(size - footer_size)
            file.write(footer)


def check_format(launcher, kind, size_gib):
    constrained = os.name == "nt" and size_gib > 1
    sparse_csv = constrained and kind == "csv"
    logical_size = size_gib * GIB
    data_size = GIB if constrained and kind != "csv" else logical_size
    row_width = SPARSE_CSV_ROW_WIDTH if sparse_csv else PAYLOAD_WIDTH
    # A Windows sparse CSV allocates at most one 64 KiB unit per 512 KiB row.
    required_space = data_size // 8 + GIB if sparse_csv else 2 * data_size + 2 * GIB
    rows = (data_size // row_width // 2 + 1) * 2
    with TemporaryDirectory(prefix="ocoos-populated-") as folder:
        directory = Path(folder).resolve()
        if disk_usage(directory).free < required_space:
            raise SystemExit(f"The {size_gib} GiB fixture requires additional temporary disk space.")
        source = directory / f"Single local café.{kind}"
        output = directory / "Local analysis.json"
        print(f"Preparing a {size_gib} GiB {kind} fixture on {sys.platform}.", flush=True)
        if sparse_csv:
            write_sparse_csv(source, rows)
        elif kind == "csv":
            write_csv(source, rows)
        else:
            write_native(source, kind, rows)
            if constrained:
                extend_native(source, kind, logical_size)
        before = source.stat()
        assert before.st_size >= logical_size, f"{kind} fixture has just {before.st_size:,} bytes"
        if constrained:
            assert before.st_file_attributes & stat.FILE_ATTRIBUTE_SPARSE_FILE
        print(f"Analyzing one {kind} file ({before.st_size:,} bytes) on {sys.platform}.", flush=True)
        command = [str(launcher), "analyze-local", str(source), "--table", "data", "--limit", "0",
                   "--output", str(output)]
        if kind == "csv":
            command.extend(("--input-null", "MISSING"))
        if sparse_csv:
            command.extend(("--encoding", SPARSE_CSV_ENCODING))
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
