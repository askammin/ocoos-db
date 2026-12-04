import concurrent.futures
import hashlib
import json
import pathlib
import sys
import urllib.request

BASE = "https://repo.maven.apache.org/maven2/"
DRIVERS = {
    "postgresql": ("org/postgresql/postgresql", "42.7.15", "", "org.postgresql.Driver", "PostgreSQL JDBC", "BSD-2-Clause"),
    "mysql": ("org/mariadb/jdbc/mariadb-java-client", "3.5.11", "", "org.mariadb.jdbc.Driver", "MariaDB Connector/J", "LGPL-2.1-or-later"),
    "sqlserver": ("com/microsoft/sqlserver/mssql-jdbc", "13.6.3.jre11", "", "com.microsoft.sqlserver.jdbc.SQLServerDriver", "Microsoft JDBC Driver for SQL Server", "MIT"),
    "access": ("io/github/spannm/ucanaccess", "5.3.0", "-uber", "net.ucanaccess.jdbc.UcanaccessDriver", "UCanAccess and bundled dependencies", "Apache-2.0"),
    "h2": ("com/h2database/h2", "2.4.240", "", "org.h2.Driver", "H2 Database Engine", "MPL-2.0 OR EPL-1.0"),
    "firebird": ("org/firebirdsql/jdbc/jaybird", "6.0.7", "", "org.firebirdsql.jdbc.FBDriver", "Jaybird", "LGPL-2.1-or-later"),
}


def fetch(directory, key, entry):
    coordinate, version, extra, driver, product, license_id = entry
    name = coordinate.split("/")[-1]
    filename = f"{name}-{version}{extra}.jar"
    url = f"{BASE}{coordinate}/{version}/{filename}"
    try:
        with urllib.request.urlopen(url + ".sha256", timeout=25) as response:
            checksum = ("sha256", response.read().decode().split()[0])
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        with urllib.request.urlopen(url + ".sha1", timeout=25) as response:
            checksum = ("sha1", response.read().decode().split()[0])
    dest = directory / filename
    if not dest.is_file() or hashlib.new(checksum[0], dest.read_bytes()).hexdigest() != checksum[1]:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        if hashlib.new(checksum[0], data).hexdigest() != checksum[1]:
            raise ValueError(f"Checksum mismatch for {filename}")
        dest.write_bytes(data)
    return key, {"jar": filename, "class": driver, "product": product, "license": license_id,
                 "source": url, "sha256": hashlib.sha256(dest.read_bytes()).hexdigest()}


def main():
    directory = pathlib.Path(sys.argv[1])
    directory.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor() as work:
        jobs = [work.submit(fetch, directory, key, value) for key, value in DRIVERS.items()]
        manifest = dict(job.result() for job in jobs)
    (directory / "drivers.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(", ".join(manifest))


if __name__ == "__main__":
    main()
