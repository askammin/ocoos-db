"""Integration checks against disposable databases launched by the CI service job."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "ocoos-db" / "scripts" / "ocoos_db.py"


@unittest.skipUnless(os.environ.get("OCOOS_TEST_SERVER_BACKUP") == "1", "Use the CI database services for native server tests.")
class NativeServerBackup(unittest.TestCase):
    def run_cli(self, *args, okay=True):
        result = subprocess.run([sys.executable, "-B", str(CLI), *map(str, args)],
                                text=True, encoding="utf-8", capture_output=True)
        self.assertEqual(result.returncode == 0, okay, result.stderr)
        return json.loads(result.stdout) if okay else result.stderr

    def roundtrip(self, directory, engine, original, restored, extension):
        source, target = (directory / name for name in ("source.json", "target.json"))
        source.write_text(json.dumps(original), encoding="utf-8")
        target.write_text(json.dumps(restored), encoding="utf-8")
        snapshot = directory / ("source." + extension)
        self.run_cli("backup", "--connection", source, "-o", snapshot)
        plan = self.run_cli("restore", snapshot, "--connection", target)
        self.assertEqual(plan["database"], restored["database"])
        result = self.run_cli("restore", snapshot, "--connection", target, "--trusted", "--apply")
        self.assertTrue(result["restored"])
        self.assertIn("not empty", self.run_cli("restore", snapshot, "--connection", target,
                                               "--trusted", "--apply", okay=False))

    def test_postgresql_archive(self):
        profile = {"engine": "postgresql", "host": "localhost", "port": 5432, "database": "ocoos_source",
                   "user": "ocoos_test", "password_env": "OCOOS_TEST_POSTGRES_PASSWORD", "tls": False}
        target = {**profile, "database": "ocoos_restore"}
        environment = {**os.environ, "PGPASSWORD": os.environ["OCOOS_TEST_POSTGRES_PASSWORD"], "PGSSLMODE": "disable"}
        command = ["psql", "-XAt", "-h", "localhost", "-U", "ocoos_test", "--set=ON_ERROR_STOP=1"]
        subprocess.run(command + ["-d", "postgres", "-c", "CREATE DATABASE ocoos_restore"], env=environment, check=True)
        subprocess.run(command + ["-d", "ocoos_source", "-c",
                        "CREATE TABLE sample(id int PRIMARY KEY); INSERT INTO sample VALUES (75);"], env=environment, check=True)
        with tempfile.TemporaryDirectory() as directory:
            self.roundtrip(Path(directory), "postgresql", profile, target, "dump")
        result = subprocess.check_output(command + ["-d", "ocoos_restore", "-c", "SELECT id FROM sample"],
                                         env=environment, text=True)
        self.assertEqual(result.strip(), "75")

    def test_mariadb_dump(self):
        profile = {"engine": "mysql", "host": "127.0.0.1", "port": 3306, "database": "ocoos_source",
                   "user": "root", "password_env": "OCOOS_TEST_MARIADB_PASSWORD", "tls": False}
        target = {**profile, "database": "ocoos_restore"}
        environment = {**os.environ, "MYSQL_PWD": os.environ["OCOOS_TEST_MARIADB_PASSWORD"]}
        command = ["mariadb", "--no-defaults", "-h", "127.0.0.1", "-u", "root", "--skip-ssl", "-NB"]
        subprocess.run(command + ["-e", "CREATE DATABASE ocoos_source; CREATE DATABASE ocoos_restore;"],
                       env=environment, check=True)
        subprocess.run(command + ["ocoos_source", "-e", "CREATE TABLE sample(id INT PRIMARY KEY); INSERT INTO sample VALUES (79);"],
                       env=environment, check=True)
        with tempfile.TemporaryDirectory() as directory:
            self.roundtrip(Path(directory), "mysql", profile, target, "sql")
        result = subprocess.check_output(command + ["ocoos_restore", "-e", "SELECT id FROM sample"],
                                         env=environment, text=True)
        self.assertEqual(result.strip(), "79")


if __name__ == "__main__":
    unittest.main()
