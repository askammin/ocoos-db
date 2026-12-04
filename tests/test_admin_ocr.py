"""Round trips for the workbench's offline OCR and native database snapshots."""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "ocoos-db" / "scripts" / "ocoos_db.py"
sys.path[:0] = [str(ROOT / "build"), str(ROOT / ".runtime")]
from demo import create
from demo_scan import create as create_scan


class NativeFeatures(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name).resolve()

    def execute(self, *arguments, good=True):
        result = subprocess.run([sys.executable, "-B", str(CLI), *map(str, arguments)],
                                capture_output=True, text=True, encoding="utf-8")
        if good:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        return result.stderr

    def test_scanned_pdf_page_selection_and_columns(self):
        scan = self.folder / "image scan.pdf"
        create_scan(scan)
        digest = hashlib.sha256(scan.read_bytes()).hexdigest()
        rows = self.execute("ocr", scan, "--pages", "2")["rows"]
        self.assertTrue(any("elena rossi" in row[2].lower() for row in rows), rows)
        self.assertTrue(all(row[0] == 2 for row in rows))
        table = self.execute("ocr", scan, "--ocr-columns", "45", "--ocr-header")
        self.assertEqual(table["columns"][:2], ["Name", "Units"])
        self.assertEqual([row[1] for row in table["rows"]], ["17", "29", "38"])
        csv = self.folder / "scan.csv"
        self.assertEqual(self.execute("ocr", scan, "--pages", "1", "-o", csv)["rows"], 3)
        self.assertIn("Ada Martin", csv.read_text(encoding="utf-8"))
        self.assertIn("between 1 and 2", self.execute("ocr", scan, "--pages", "4", good=False))
        self.assertEqual(hashlib.sha256(scan.read_bytes()).hexdigest(), digest)

    def test_sqlite_snapshot_and_maintenance(self):
        source, archive, recovered = (self.folder / name for name in ("source.sqlite", "backup.sqlite", "restored.sqlite"))
        create(source)
        summary = self.execute("admin", source)
        self.assertEqual(summary["backup_extension"], "sqlite")
        preview = self.execute("maintenance", source, "--operation", "analyze", "--table", "roster")
        self.assertTrue(preview["writes"])
        with closing(sqlite3.connect(source)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_stat1'").fetchone())
        self.execute("maintenance", source, "--operation", "analyze", "--table", "roster", "--apply")
        with closing(sqlite3.connect(source)) as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM sqlite_stat1 WHERE tbl='roster'").fetchone())
        integrity = self.execute("maintenance", source, "--operation", "integrity")
        self.assertEqual(integrity["rows"], [["ok"]])
        before = source.read_bytes()
        self.execute("backup", source, "-o", archive)
        self.execute("restore", archive, "-o", recovered)
        self.assertFalse(recovered.exists())
        self.execute("restore", archive, "-o", recovered, "--apply")
        self.assertEqual(self.execute("query", recovered, "--sql", "SELECT count(*) FROM roster")["rows"], [[14]])
        self.assertIn("new destination", self.execute("restore", archive, "-o", recovered, "--apply", good=False))
        self.assertEqual(source.read_bytes(), before)

    def test_duckdb_snapshot_keeps_schema_and_relations(self):
        import duckdb

        source, archive, recovered = (self.folder / name for name in ("source.duckdb", "backup.duckdb", "restored.duckdb"))
        with closing(duckdb.connect(str(source))) as db:
            db.execute("CREATE SCHEMA ops; CREATE TABLE ops.measurements(id INTEGER PRIMARY KEY, amount INTEGER);")
            db.execute("INSERT INTO ops.measurements VALUES (7, 18); CREATE INDEX amount_index ON ops.measurements(amount);")
            db.execute("CREATE VIEW ops.checked AS SELECT amount FROM ops.measurements;")
        self.execute("backup", source, "-o", archive)
        self.execute("restore", archive, "-o", recovered, "--apply")
        self.assertEqual(self.execute("query", recovered, "--table", "checked", "--schema", "ops")["rows"], [[18]])
        details = self.execute("describe", recovered, "--table", "measurements", "--schema", "ops")
        self.assertIn("amount_index", [index["name"] for index in details["indexes"]])

    def test_h2_snapshot_and_native_restore(self):
        driver = Path(os.environ.get("OCOOS_DB_DRIVERS") or ROOT / ".drivers") / "h2-2.4.240.jar"
        binary = (Path(os.environ["JAVA_HOME"]) / "bin" / ("java.exe" if os.name == "nt" else "java")
                  if os.environ.get("JAVA_HOME") else shutil.which("java"))
        if not binary or not driver.is_file():
            self.skipTest("The native H2 test requires the release driver and Java.")
        source = self.folder / "source"
        archive = self.folder / "backup.zip"
        recovered = self.folder / "restored.mv.db"
        subprocess.run([str(binary), "-cp", str(driver), "org.h2.tools.Shell",
                        "-url", "jdbc:h2:file:" + source.as_posix(), "-user", "sa", "-password", "",
                        "-sql", "CREATE TABLE SAMPLE(ID INTEGER PRIMARY KEY); INSERT INTO SAMPLE VALUES (18);"],
                       check=True, capture_output=True)
        self.execute("backup", str(source) + ".mv.db", "-o", archive)
        self.execute("restore", archive, "-o", recovered, "--apply")
        self.assertEqual(self.execute("query", recovered, "--table", "SAMPLE")["rows"], [[18]])


if __name__ == "__main__":
    unittest.main()
