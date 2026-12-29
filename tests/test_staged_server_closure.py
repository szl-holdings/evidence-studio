"""The Dockerfile must contain every module needed by its standalone server."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class StagedServerClosure(unittest.TestCase):
    def stage_docker_copy_files(self, directory):
        copied = {}
        for line in (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"COPY (\S+) (\S+)", line)
            if match is None:
                continue
            source, destination = match.groups()
            source_path = ROOT / source
            self.assertTrue(source_path.is_file(), source)
            destination_path = Path(directory) / destination
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_path, destination_path)
            copied[source] = destination_path
        self.assertIn("space/server.py", copied)
        self.assertIn("space/durable_ledger.py", copied)
        self.assertIn("space/calibration.py", copied)
        self.assertIn("space/index.html", copied)
        self.assertIn("space/hub_spaces.json", copied)
        self.assertFalse((Path(directory) / "space").exists())

    def test_staged_standalone_import_and_health_do_not_use_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            self.stage_docker_copy_files(directory)
            # No PYTHONPATH: only the staged directory supplies server and dependencies.
            env = dict(os.environ)
            env.pop("PYTHONPATH", None)
            probe = r'''
import json
import os
import subprocess
import sys
import threading
import tempfile
from http.client import HTTPConnection
from pathlib import Path

import server
from durable_ledger import DurableLedger

assert Path(server.__file__).parent == Path.cwd()
assert server.validate_abstention_calibration.__module__ == "calibration"
httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
thread = threading.Thread(target=httpd.serve_forever)
thread.start()
try:
    connection = HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
    connection.request("GET", "/healthz")
    response = connection.getresponse()
    body = response.read()
    assert response.status == 200, response.status
    assert json.loads(body)["service"] == "evidence-studio"
    connection.close()
finally:
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=10)
assert not thread.is_alive()

with tempfile.TemporaryDirectory() as volume:
    db = Path(volume) / "ledger.sqlite3"
    DurableLedger.initialize(db)
    os.environ["EVIDENCE_STUDIO_LEDGER_DB"] = str(db)
    first = server.merge("counsel", "synthetic", "", idempotency_key="staged-1")
    assert first["decision"] == "ALLOW", first
    assert DurableLedger(db).snapshot() == [first]
    assert server.merge("counsel", "synthetic", "", idempotency_key="staged-1") == first
    del os.environ["EVIDENCE_STUDIO_LEDGER_DB"]

missing = Path("missing-staged-server")
missing.mkdir()
missing_result = subprocess.run(
    [sys.executable, "-B", "-c", "import server"], cwd=missing,
    capture_output=True, text=True, timeout=10,
)
assert missing_result.returncode != 0
assert "No module named 'server'" in missing_result.stderr
print("STAGED_SERVER_IMPORT_AND_HEALTH_OK")
'''
            result = subprocess.run(
                [sys.executable, "-B", "-c", probe], cwd=directory, env=env,
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "STAGED_SERVER_IMPORT_AND_HEALTH_OK")


if __name__ == "__main__":
    unittest.main()

