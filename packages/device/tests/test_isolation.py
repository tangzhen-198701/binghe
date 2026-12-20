import subprocess
import sys
import unittest
from unittest.mock import patch
from browser_connection import BrowserConnection

class IsolationTest(unittest.TestCase):
    def test_worker_death(self):
        launch=subprocess.Popen
        code="import sys,json;sys.stdin.readline();print('ICE_RPC '+json.dumps({'value':'test'}),flush=True);sys.stdin.readline();sys.exit(1)"
        def fake(args,**kwargs):
            return launch([sys.executable,'-u','-c',code],**kwargs)
        with patch('browser_connection.subprocess.Popen',side_effect=fake):
            connection=BrowserConnection()
            try:
                self.assertEqual(connection.dev.serial,'test')
                with self.assertRaisesRegex(RuntimeError,'退出'):
                    connection.screen()
                self.assertEqual(connection.process.wait(timeout=5),1)
            finally:
                connection.close()
            self.assertTrue(connection.closed)
