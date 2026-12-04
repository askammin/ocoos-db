"""Native PostgreSQL and MariaDB/MySQL tools for configured servers."""
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from common import DatabaseError, publish_file, receipt, safe_destination


ENGINES = {"postgresql": 5432, "mysql": 3306}


def settings_for(settings):
    engine = settings.get("engine")
    if engine not in ENGINES or settings.get("jdbc"):
        raise DatabaseError("Native server backups use standard PostgreSQL or MySQL / MariaDB connections.")
    host = str(settings.get("host") or "").strip()
    port = int(settings.get("port") or ENGINES[engine])
    database = str(settings.get("database") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]+|(?:\[[\da-fA-F:]+\]|[\da-fA-F]*:[\da-fA-F:]+)", host) or not 1 <= port <= 65535:
        raise DatabaseError("Provide a valid server host and port for native database tools.")
    if not database or any(char in database for char in "\x00\r\n=:;") or database.startswith("-"):
        raise DatabaseError("Provide a plain database name for the native client.")
    default_user = settings.get("user") or ""
    values = (("user", default_user), ("password", settings.get("password")))
    credentials = {}
    for key, configured in values:
        variable = settings.get(key + "_env")
        if variable:
            if variable not in os.environ:
                raise DatabaseError(f"Set the environment variable {variable!r} before running the native client.")
            configured = os.environ[variable]
        credentials[key] = configured
    if not credentials["user"] or any(c in credentials["user"] for c in "\x00\r\n"):
        raise DatabaseError("Provide the native client user in the connection or its environment variable.")
    if credentials["password"] and any(c in credentials["password"] for c in "\x00\r\n"):
        raise DatabaseError("The native client password contains an unsupported line separator.")
    return engine, host.strip("[]"), str(port), database, credentials["user"], credentials["password"]


def client(names, directory=None):
    folder = None
    if directory:
        folder = Path(directory).expanduser().resolve(strict=True)
        if not folder.is_dir():
            raise DatabaseError("Select the directory that contains the database client tools.")
    for name in names:
        binary = name + (".exe" if os.name == "nt" else "")
        candidate = folder / binary if folder else shutil.which(binary)
        if candidate and Path(candidate).is_file():
            # Distribution wrappers such as pg_wrapper select their command by the invoked name.
            return os.path.abspath(candidate)
    raise DatabaseError(f"Install the vendor client or select its bin directory. Required tool: {names[0]}.")


def clean_environment():
    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith(("PG", "MYSQL_", "MARIADB_")):
            del env[key]
    return env


def run_tool(binary, args, env, *, timeout, password=None, file_input=None, file_output=None):
    streams = {"stdin": file_input if file_input else subprocess.DEVNULL,
               "stdout": file_output if file_output else subprocess.PIPE, "stderr": subprocess.PIPE}
    try:
        task = subprocess.run([binary, *args], env=env, timeout=timeout, **streams,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
    except subprocess.TimeoutExpired as error:
        raise DatabaseError("The native client timed out. Verify the destination before retrying a restore.") from error
    if task.returncode != 0:
        detail = task.stderr.decode("utf-8", errors="replace")
        if password:
            detail = detail.replace(password, "[redacted]")
        detail = " ".join(line.strip() for line in detail.splitlines() if line.strip())
        raise DatabaseError(f"{Path(binary).stem} exited with status {task.returncode}. {detail[:1400]}")
    return (task.stdout or b"").decode("utf-8", errors="replace").strip()


@contextmanager
def native_context(settings, binary):
    engine, host, port, database, user, password = settings_for(settings)
    env = clean_environment()
    tls = bool(settings.get("tls", True))
    ca = settings.get("ssl_ca")
    if ca:
        ca = str(Path(ca).expanduser().resolve(strict=True))
    timeout = min(max(int(settings.get("backup_timeout") or 1800), 10), 86400)
    with tempfile.TemporaryDirectory(prefix="ocoos-db-native-") as directory:
        if engine == "postgresql":
            options = ["--host=" + host, "--port=" + port, "--username=" + user,
                       "--dbname=" + database, "--no-password"]
            env.update(PGSSLMODE="verify-full" if tls else "disable", PGCONNECT_TIMEOUT="10",
                       PGCLIENTENCODING="UTF8")
            if ca:
                env["PGSSLROOTCERT"] = ca
            if password is not None:
                passfile = Path(directory) / "pgpass"
                def field(value):
                    return value.replace("\\", "\\\\").replace(":", "\\:")
                passfile.write_text(":".join(map(field, (host, port, database, user, password))) + "\n", encoding="utf-8")
                passfile.chmod(0o600)
                env["PGPASSFILE"] = str(passfile)
        else:
            conf = Path(directory) / "client.cnf"
            def opt(value):
                return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'
            values = {"host": host, "port": port, "user": user, "default-character-set": "utf8mb4"}
            if password is not None:
                values["password"] = password
            if ca:
                values["ssl-ca"] = ca
            conf.write_text("[client]\n" + "".join(f"{key}={opt(value)}\n" for key, value in values.items()), encoding="utf-8")
            conf.chmod(0o600)
            options = ["--defaults-file=" + str(conf)]
            names = (Path(binary).stem, Path(binary).resolve().stem)
            if any("mariadb" in name.lower() for name in names):
                options.extend(["--ssl", "--ssl-verify-server-cert"] if tls else ["--skip-ssl"])
            else:
                options.append("--ssl-mode=" + ("VERIFY_IDENTITY" if tls else "DISABLED"))
        yield options, env, database, timeout, password


def native_backup(settings, output, directory=None, *, dry_run=False):
    engine, host, _, database, _, _ = settings_for(settings)
    if not output:
        raise DatabaseError("Choose a local file for the new native backup.")
    output = safe_destination(output)
    if output.exists():
        raise DatabaseError("Choose a new file for this backup.")
    if dry_run:
        return {"operation": "Create a native server backup", "engine": engine,
                "host": host, "database": database, "destination": str(output)}
    names = ("pg_dump",) if engine == "postgresql" else ("mariadb-dump", "mysqldump")
    binary = client(names, directory)
    with native_context(settings, binary) as (options, env, database, timeout, password), publish_file(output) as temporary:
        if engine == "postgresql":
            run_tool(binary, [*options, "--format=custom", "--file=" + str(temporary)], env,
                     timeout=timeout, password=password)
            with temporary.open("rb") as data:
                if data.read(5) != b"PGDMP":
                    raise DatabaseError("pg_dump did not write a native custom archive.")
        else:
            with temporary.open("wb") as data:
                run_tool(binary, [*options, "--single-transaction", "--quick", "--skip-lock-tables",
                                  "--skip-add-drop-table", "--routines", "--events", "--triggers", "--", database],
                         env, timeout=timeout, password=password, file_output=data)
            if not temporary.stat().st_size:
                raise DatabaseError("The native client did not write a SQL dump.")
    return receipt(output, format="pg_dump custom" if engine == "postgresql" else "native SQL dump",
                   database=database)


def native_restore(settings, source, directory=None, *, apply=False, trusted=False):
    engine, host, _, database, _, _ = settings_for(settings)
    if settings.get("read_only"):
        raise DatabaseError("Choose a writable restore connection.")
    with source.open("rb") as data:
        header = data.read(16_384)
    if engine == "postgresql" and not header.startswith(b"PGDMP"):
        raise DatabaseError("Select a native PostgreSQL custom-format pg_dump archive.")
    if engine == "mysql" and not re.search(br"(?im)^--\s*(?:mysql|mariadb)\s+dump\b", header):
        raise DatabaseError("Select a native mysqldump or mariadb-dump SQL file.")
    if not apply:
        return {"operation": "Restore a trusted native backup into an empty database",
                "engine": engine, "host": host, "database": database, "source": str(source), "writes": True}
    if not trusted:
        raise DatabaseError("Confirm that you trust this backup before executing its database definitions.")

    if engine == "postgresql":
        reader = client(("psql",), directory)
        restore = client(("pg_restore",), directory)
        with native_context(settings, reader) as (options, env, _, timeout, password):
            server_version = run_tool(reader, [*options, "-XAt", "--command=SHOW server_version_num"],
                                      env, timeout=min(timeout, 120), password=password)
            client_version = run_tool(restore, ["--version"], env, timeout=min(timeout, 120))
            version = re.search(r"PostgreSQL\)\s+(\d+)", client_version)
            if not server_version.isdecimal() or not version:
                raise DatabaseError("The PostgreSQL server or pg_restore version could not be verified.")
            server_major = int(server_version) // 10000
            if int(version[1]) > server_major:
                raise DatabaseError(f"Select PostgreSQL {server_major} client tools for this server. "
                                    f"The selected pg_restore is version {version[1]}.")
            # The default public schema and standard built-in extensions are allowed.
            # Any user object or extra schema indicates a prepared database with existing data.
            check = (
                "SELECT (SELECT count(*) FROM pg_namespace WHERE nspname <> 'public'"
                " AND nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema')"
                " + (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public')"
                " + (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public')"
                " + (SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public')"
                " + (SELECT count(*) FROM pg_extension WHERE extname <> 'plpgsql')"
            )
            count = run_tool(reader, [*options, "-XAt", "--set=ON_ERROR_STOP=1", "--command=" + check],
                             env, timeout=min(timeout, 120), password=password)
            if count != "0":
                raise DatabaseError("The PostgreSQL destination is not empty. Select a new database.")
            run_tool(restore, [*options, "--no-owner", "--no-privileges", "--exit-on-error",
                               "--single-transaction", "--", str(source)],
                     env, timeout=timeout, password=password)
    else:
        restore = client(("mariadb", "mysql"), directory)
        with native_context(settings, restore) as (options, env, database, timeout, password):
            database_args = [*options, "--batch", "--skip-column-names", "--skip-reconnect"]
            check = (
                "SELECT (SELECT count(*) FROM information_schema.tables WHERE table_schema=DATABASE())"
                " + (SELECT count(*) FROM information_schema.routines WHERE routine_schema=DATABASE())"
                " + (SELECT count(*) FROM information_schema.events WHERE event_schema=DATABASE())"
            )
            count = run_tool(restore, [*database_args, "--execute=" + check, "--", database],
                             env, timeout=min(timeout, 120), password=password)
            if count != "0":
                raise DatabaseError("The MySQL / MariaDB destination is not empty. Select a new database.")
            with source.open("rb") as data:
                try:
                    # MariaDB requires a positional database with --one-database to apply the dump.
                    run_tool(restore, [*database_args, "--binary-mode", "--local-infile=0",
                                       "--one-database", "--", database],
                             env, timeout=timeout, password=password, file_input=data)
                except DatabaseError as error:
                    raise DatabaseError(f"{error} Some statements may have committed. Inspect the destination before retrying.") from error
    return {"restored": True, "engine": engine, "host": host, "database": database,
            "source": str(source), "transactional": engine == "postgresql"}
