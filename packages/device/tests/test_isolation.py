import subprocess
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from browser_connection import BrowserConnection

class IsolationTest(unittest.TestCase):
    def test_concurrent_workers_report_their_own_logs(self):
        launch = subprocess.Popen
        keys = iter(("A", "B"))
        code = """
import sys
sys.stdin.readline()
print('ICE_RPC {"value":"ready"}', flush=True)
sys.stdin.readline()
print(sys.argv[1], file=sys.stderr)
"""
        def fake(args, **kwargs):
            return launch([sys.executable, "-u", "-c", code, next(keys)], **kwargs)

        with TemporaryDirectory() as directory, patch("browser_connection.subprocess.Popen", fake), ExitStack() as stack:
            connections = {}
            for key in ("A", "B"):
                logs = Path(directory) / key / "logs"
                conn = BrowserConnection("background", log_dir=logs)
                stack.callback(conn.close)
                connections[key] = conn
            for key, conn in connections.items():
                path = Path(directory) / key / "logs" / "browser-worker.log"
                with self.assertRaisesRegex(RuntimeError, "退出") as error:
                    conn.screen()
                self.assertIn(str(path), str(error.exception))
                self.assertEqual(path.read_text(encoding="utf8").splitlines(), [key])

    def test_worker_death(self):
        launch=subprocess.Popen
        code="import sys,json;sys.stdin.readline();print('ICE_RPC '+json.dumps({'value':'test'}),flush=True);sys.stdin.readline();sys.exit(1)"
        def fake(args,**kwargs):
            return launch([sys.executable,'-u','-c',code],**kwargs)
        with patch('browser_connection.subprocess.Popen',side_effect=fake):
            connection=BrowserConnection()
            try:
                self.assertEqual(connection.dev.serial,'test')
                with self.assertRaisesRegex(RuntimeError,'退出') as error:
                    connection.screen()
                path = Path(__file__).resolve().parents[3] / "logs" / "browser-worker.log"
                self.assertEqual(Path(connection.log.name), path)
                self.assertIn(str(path), str(error.exception))
                self.assertEqual(connection.process.wait(timeout=5),1)
            finally:
                connection.close()
            self.assertTrue(connection.closed)
