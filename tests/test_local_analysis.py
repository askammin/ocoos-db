import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "ocoos-db" / "scripts" / "ocoos_db.py"


class LocalAnalysis(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.source = self.folder / "Source with spaces é.sqlite"
        self.report = self.folder / "analysis.json"
        with closing(sqlite3.connect(self.source)) as database, database:
            database.executescript(
                'CREATE TABLE "Sample Data" (id INTEGER PRIMARY KEY, note TEXT, payload BLOB);'
                """INSERT INTO "Sample Data" VALUES (1, 'raw-payload-value', zeroblob(65536)), (2, NULL, NULL);"""
            )

    def analyze(self, source, *args, good=True, output=None):
        call = subprocess.run(
            [sys.executable, "-B", str(CLI), "analyze-local", str(source),
             "--output", str(output or self.report), *map(str, args)],
            capture_output=True, text=True, encoding="utf-8"
        )
        self.assertEqual(call.returncode, 0 if good else 1, call.stderr)
        if good:
            return json.loads(call.stdout)
        return call.stderr

    def test_counts_without_returning_record_values(self):
        original = self.source.read_bytes()
        result = self.analyze(self.source)
        body = self.report.read_text(encoding="utf-8")
        report = json.loads(body)
        self.assertEqual(result["rows_analyzed"], 2)
        self.assertTrue(result["complete"])
        self.assertEqual(result["source_bytes"], len(original))
        self.assertEqual(report["tables"][0]["name"], "Sample Data")
        self.assertEqual([item["nulls"] for item in report["profile"]["columns"]], [0, 1, 1])
        self.assertNotIn("raw-payload-value", body)
        self.assertNotIn("Sample Data", json.dumps(result))
        self.assertEqual(self.source.read_bytes(), original)
        self.assertIn("Choose a new file", self.analyze(self.source, good=False))
        self.assertEqual(self.report.read_text(encoding="utf-8"), body)

    def test_limit_is_exact_and_full_option(self):
        summary = self.analyze(self.source, "--limit", 1)
        self.assertEqual(summary["rows_analyzed"], 1)
        self.assertFalse(summary["complete"])
        exact = self.analyze(self.source, "--limit", 2, output=self.folder / "exact.json")
        self.assertTrue(exact["complete"])
        full = self.analyze(self.source, "--limit", 0, output=self.folder / "full.json")
        self.assertTrue(full["complete"])
        self.assertEqual(full["rows_analyzed"], 2)

    def test_catalog_and_explicit_table(self):
        with closing(sqlite3.connect(self.source)) as database, database:
            database.execute("CREATE TABLE other (id INTEGER)")
        receipt = self.analyze(self.source)
        self.assertEqual(receipt["table_count"], 2)
        self.assertIsNone(receipt["rows_analyzed"])
        self.assertIn("was not found", self.analyze(self.source, "--table", "missing",
                                                   output=self.folder / "rejected.json", good=False))
        selected = self.analyze(self.source, "--table", "Sample Data", "--schema", "main",
                                output=self.folder / "table.json")
        self.assertEqual(selected["rows_analyzed"], 2)

    def test_disk_backed_csv_and_parquet(self):
        import duckdb

        csv = self.folder / "Sample file.csv"
        csv.write_text("id,note\n0001,hello\n0002,N/A\n", encoding="utf-8")
        self.analyze(csv, "--input-null", "N/A")
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual(report["profile"]["columns"][1]["nulls"], 1)
        parquet = self.folder / "Sample file.parquet"
        with closing(duckdb.connect()) as db:
            db.sql("SELECT 1 AS id, 'example' AS note UNION ALL SELECT 2, NULL").write_parquet(str(parquet))
        result = self.analyze(parquet, "--limit", 1, output=self.folder / "parquet.json")
        self.assertEqual(result["source_format"], "parquet")
        self.assertFalse(result["complete"])
        self.assertEqual(result["rows_analyzed"], 1)
