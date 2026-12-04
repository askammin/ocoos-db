import base64
import datetime as dt
import hashlib
import json
import math
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from itertools import islice
from pathlib import Path
from uuid import UUID


class DatabaseError(Exception):
    pass


@dataclass(frozen=True)
class Column:
    name: str
    native_type: str | None = None


@dataclass
class Dataset:
    columns: tuple[Column, ...]
    rows: object

    @property
    def names(self):
        return tuple(column.name for column in self.columns)


def identifier(name, quote='"'):
    if not name or "\x00" in name:
        raise DatabaseError("An identifier is empty or contains a null character.")
    closer = "]" if quote == "[" else quote
    return quote + name.replace(closer, closer * 2) + closer


def require_names(names, *, case_sensitive=True):
    keys = names if case_sensitive else [name.casefold() for name in names]
    if not names or any(not name or "\x00" in name for name in names) or len(set(keys)) != len(names):
        raise DatabaseError("Use distinct, nonempty column names. Add explicit SQL aliases where needed.")


def blocks(rows, size=2048):
    iterator = iter(rows)
    while batch := list(islice(iterator, size)):
        yield batch


def bounded(rows, maximum, label):
    for number, row in enumerate(rows, 1):
        if maximum and number > maximum:
            raise DatabaseError(f"{label} exceeded {maximum:,} rows. Filter the data or raise the limit.")
        yield row


def json_value(value):
    if type(value) is int and abs(value) > 2**53 - 1:
        return {"$integer": str(value)}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$binary_base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (dt.date, dt.time, dt.datetime)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID, dt.timedelta)):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return {"$float": str(value)}
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    return value


def json_string(value, **options):
    return json.dumps(json_value(value), ensure_ascii=False, allow_nan=False, **options)


def text_value(value, null=""):
    if value is None:
        return null
    if type(value) is int:
        return str(value)
    result = json_value(value)
    if isinstance(result, (dict, list, bool)):
        return json_string(result)
    return str(result)


def sqlite_value(value):
    if isinstance(value, int) and not -(2**63) <= value < 2**63:
        raise DatabaseError("An integer exceeds the SQLite signed 64-bit range. Cast it to text in the query.")
    if isinstance(value, float) and math.isnan(value):
        raise DatabaseError("SQLite converts NaN to NULL. Cast nonfinite values to text before transfer.")
    if isinstance(value, (str, int, float, bytes, bytearray, memoryview)) or value is None:
        return value
    return text_value(value)


def safe_destination(path, source=None, *, existing=False):
    path = Path(path).expanduser()
    path = path.parent.resolve(strict=True) / path.name
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise DatabaseError("Select a regular file as the destination.")
    if source is not None:
        source = source.resolve(strict=True)
        for original in (source, *(Path(str(source) + ext) for ext in ("-wal", "-shm", "-journal", ".wal"))):
            if path == original or (path.exists() and original.exists() and path.samefile(original)):
                raise DatabaseError("The destination overlaps the source or a database sidecar.")
    if existing and not path.is_file():
        raise DatabaseError("The append destination must be an existing database file.")
    return path


@contextmanager
def publish_file(destination, *, overwrite=False):
    if destination.exists() and not overwrite:
        raise DatabaseError("The destination already exists. Choose a fresh path or request overwrite.")
    with tempfile.TemporaryDirectory(prefix=".ocoos-db-", dir=destination.parent) as directory:
        temporary = Path(directory) / destination.name
        yield temporary
        temporary.chmod(0o600)
        with temporary.open("r+b") as output:
            os.fsync(output.fileno())
        if overwrite:
            if destination.is_symlink():
                raise DatabaseError("The destination is a symbolic link.")
            os.replace(temporary, destination)
        elif os.name == "nt":
            os.rename(temporary, destination)
        else:
            os.link(temporary, destination)


def receipt(path, **fields):
    with path.open("rb") as completed:
        digest = hashlib.file_digest(completed, "sha256").hexdigest()
    return {"output": str(path), "bytes": path.stat().st_size, "sha256": digest, **fields}
