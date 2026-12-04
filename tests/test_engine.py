import json
import os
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


class Engine(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.source = self.path / "sample with space.db"
        create(self.source)
        self.before = self.source.read_bytes()

    def cli(self, *args, good=True, env=None):
        process = subprocess.run([sys.executable, "-B", str(CLI), *map(str,args)],
                                 capture_output=True, text=True, encoding="utf-8", env=env)
        if not good:
            self.assertNotEqual(process.returncode,0, process.stdout)
            return process.stderr
        self.assertEqual(process.returncode,0, process.stderr)
        return json.loads(process.stdout)

    def rpc(self, action, args, good=True):
        process = subprocess.run([sys.executable,"-B",str(CLI),"rpc"], input=json.dumps({"action":action,"args":args}),
                                 capture_output=True,text=True,encoding="utf-8")
        answer = json.loads(process.stdout)
        self.assertEqual(answer["ok"], good, answer)
        return answer.get("data") if good else answer["error"]

    def test_prepare_and_compare(self):
        profile = self.cli("profile",self.source,"--table","roster","--limit",0)
        self.assertEqual(profile["rows_scanned"],14)
        self.assertEqual(next(c for c in profile["columns"] if c["name"]=="age")["nulls"],1)
        self.assertEqual(self.cli("describe",self.source,"--table","roster")["foreign_keys"][0]["table"],"clubs")
        self.assertEqual(self.cli("query",self.source,"--sql","WITH t AS (SELECT 1 AS n) SELECT n FROM t")["rows"],[[1]])
        self.assertIn("not authorized",self.cli("query",self.source,"--sql","DELETE FROM roster RETURNING *",good=False))
        settings = {"path":str(self.source)}
        flow = self.rpc("workflow",{
            "inputs":[{"name":"players","source":settings,"table":"roster"},{"name":"teams","source":settings,"table":"clubs"}],
            "steps":[{"action":"filter","column":"goals","operator":">","value":9},
                     {"action":"join","column":"club_id","input":"teams","right_key":"club_id"},
                     {"action":"sort","column":"goals","direction":"descending"}]
        })
        self.assertIn("club_name",flow["columns"])
        self.assertEqual(len(flow["rows"]),2)
        self.assertEqual(flow["rows"][0][flow["columns"].index("goals")],13)
        output = self.path / "backup.sqlite"
        self.assertEqual(self.cli("backup",self.source,"-o",output)["integrity"],"ok")
        result = self.cli("compare",self.source,"--table","roster","--against",output,"--against-table","roster","--key","player_id")
        self.assertEqual((result["equal"],result["changed"]),(14,0))
        self.assertEqual(self.source.read_bytes(),self.before)

    def test_data_products(self):
        for fmt in ("csv","tsv","txt","json","jsonl","xml","html","md","sql","xlsx","docx","pdf","parquet"):
            with self.subTest(format=fmt):
                output = self.path / ("selected."+fmt)
                result = self.cli("export",self.source,"--sql","SELECT player_id, player, goals FROM roster ORDER BY player_id","-o",output)
                self.assertEqual(result["rows"],14)
                self.assertGreater(output.stat().st_size,20)
                if fmt in {"xlsx","csv","tsv","json","jsonl","xml","parquet","pdf"}:
                    imported = self.cli("query",output,"--table","data","--limit",100)
                    self.assertEqual(len(imported["rows"]),14)
                    self.assertEqual(imported["rows"][0][1],"Avery Cole")
        from docx import Document
        self.assertEqual(Document(self.path / "selected.docx").tables[0].cell(1,1).text,"Avery Cole")
        with sqlite3.connect(":memory:") as target:
            target.executescript((self.path / "selected.sql").read_text(encoding="utf-8"))
            self.assertEqual(target.execute("SELECT COUNT(*) FROM data").fetchone(),(14,))
        self.assertEqual(self.source.read_bytes(),self.before)

    def test_transfer_and_atomic_failure(self):
        for suffix in ("sqlite","duckdb"):
            with self.subTest(destination=suffix):
                file = self.path / ("new."+suffix)
                report = self.cli("transfer",self.source,"--table","roster","--target-table","roster","-o",file)
                self.assertEqual(report["rows"],14)
                self.assertEqual(self.cli("query",file,"--sql","SELECT COUNT(*) AS total FROM roster")["rows"],[[14]])
        file = self.path/"selected.csv"
        self.cli("export",self.source,"--table","roster","-o",file)
        original = file.read_bytes()
        self.cli("export",self.source,"--table","roster","-o",file,"--overwrite","--max-rows",2,good=False)
        self.assertEqual(file.read_bytes(),original)
        self.assertIn("overlaps",self.cli("export",self.source,"--table","roster","-o",self.source,"--format","csv","--overwrite",good=False))
        target = self.path/"rollback.sqlite"
        with closing(sqlite3.connect(target)) as db,db:
            db.execute("CREATE TABLE roster(player_id INTEGER PRIMARY KEY, player TEXT)")
            db.execute("INSERT INTO roster VALUES (102,'already there')")
        self.cli("transfer",self.source,"--sql","SELECT player_id, player FROM roster ORDER BY player_id",
                 "--target-table","roster","-o",target,"--append",good=False)
        self.assertEqual(self.cli("query",target,"--table","roster")["rows"],[[102,"already there"]])
        self.assertEqual(self.source.read_bytes(),self.before)

    def test_direct_h2_and_jdbc_transfer(self):
        driver_directory = Path(os.environ.get("OCOOS_DB_DRIVERS") or ROOT / ".drivers")
        jar = driver_directory / "h2-2.4.240.jar"
        java = shutil.which("java")
        if "JAVA_HOME" in os.environ:
            java = str(Path(os.environ["JAVA_HOME"]) / "bin" / ("java.exe" if os.name=="nt" else "java"))
        if not jar.exists() or not java:
            self.skipTest("A standalone H2 driver and Java runtime are required")
        target = self.path/"h2data"
        url = "jdbc:h2:file:" + target.as_posix()
        result = subprocess.run([java,"-cp",str(jar),"org.h2.tools.Shell","-url",url,"-user","sa","-password","",
            "-sql",'CREATE TABLE ROSTER ("player_id" BIGINT PRIMARY KEY, "player" VARCHAR(150));'],
            capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        env = {**os.environ,"OCOOS_TEST_H2_URL":url,"OCOOS_TEST_H2_USER":"sa"}
        profile = self.path/"connector.json"
        profile.write_text(json.dumps({"jdbc":{"url_env":"OCOOS_TEST_H2_URL","user_env":"OCOOS_TEST_H2_USER",
                             "driver":"org.h2.Driver","jars":[str(jar)]}}),encoding="utf-8")
        result = self.cli("transfer",self.source,"--sql","SELECT player_id, player FROM roster",
                          "--target-connection",profile,"--target-table","ROSTER","--append",env=env)
        self.assertEqual(result["rows"],14)
        opened = self.rpc("query",{"source":{"path":str(target)+".mv.db"},"table":"ROSTER","limit":20})
        self.assertEqual(len(opened["rows"]),14)
        self.assertEqual(opened["rows"][0],[101,"Avery Cole"])


    def test_access_file(self):
        directory = Path(os.environ.get("OCOOS_DB_DRIVERS") or ROOT / ".drivers")
        jar = directory / "ucanaccess-5.3.0-uber.jar"
        if not jar.is_file():
            self.skipTest("The UCanAccess driver is required")
        source = self.path / "sales with space.accdb"
        tool_code = """
import os, pathlib, sys, jpype
home = os.environ.get("JAVA_HOME")
if home:
    locations = {"darwin":"lib/server/libjvm.dylib","win32":"bin/server/jvm.dll"}
    candidate = pathlib.Path(home) / locations.get(sys.platform,"lib/server/libjvm.so")
else:
    candidate = pathlib.Path(os.fsdecode(jpype.getDefaultJVMPath()))
    if candidate.is_dir():
        candidate /= "lib/server/libjvm.dylib"
jpype.startJVM(str(candidate), classpath=[sys.argv[1]], convertStrings=True)
driver = jpype.JClass("net.ucanaccess.jdbc.UcanaccessDriver")()
url = "jdbc:ucanaccess://" + pathlib.Path(sys.argv[2]).as_posix() + ";newDatabaseVersion=V2010"
db = driver.connect(url, jpype.JClass("java.util.Properties")())
st = db.createStatement()
st.executeUpdate("CREATE TABLE sales (id INTEGER, label VARCHAR(50))")
st.executeUpdate("INSERT INTO sales VALUES (1, 'Offline test')")
st.close()
db.close()
"""
        env = {**os.environ, "PYTHONPATH": str(ROOT/".runtime")}
        result = subprocess.run([sys.executable, "-B", "-c", tool_code, str(jar), str(source)],
                                capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode,0,result.stderr)
        data = self.cli("query",source,"--table","sales")
        self.assertEqual(data["rows"],[[1,"Offline test"]])


import shutil

if __name__ == "__main__":
    unittest.main()
