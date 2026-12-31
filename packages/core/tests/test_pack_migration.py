from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from gui_agent.journal import Journal
from gui_agent.migration import JournalPreview
from gui_agent.session import Scope


class PreviewTest(unittest.TestCase):
    def test_rehearsal_is_idempotent_transactional_and_disposable(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "copy.db"
            with Journal(source) as journal:
                journal.reserve("simulator/queue.inspect", "drawer.open")
                journal.reserve("replay/queue.inspect", "notice.close")
                journal.reserve("unknown", "unknown")
            digest = sha256(source.read_bytes()).digest()
            a = Scope("sgbh", "a", "p")
            with JournalPreview(source) as preview:
                self.assertEqual(preview.apply(None), (0, 3))
                self.assertEqual(preview.apply(None), (0, 0))
            with JournalPreview(source) as preview:
                with self.assertRaises(ValueError):
                    preview.apply(Scope("test", "a", "p"))
                preview.db.execute("""CREATE TRIGGER fault BEFORE INSERT ON agent_pending
                                      WHEN (SELECT COUNT(*) FROM agent_pending)>0
                                      BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
                with self.assertRaises(sqlite3.IntegrityError):
                    preview.apply(a)
                self.assertEqual(preview.db.execute("SELECT count(*) FROM agent_pending").fetchone()[0], 0)
                preview.db.execute("DROP TRIGGER fault")
                self.assertEqual(preview.apply(a), (2, 1))
                self.assertEqual(preview.apply(a), (0, 0))
                with self.assertRaises(ValueError):
                    preview.apply(Scope("sgbh", "b", "p"))
                self.assertEqual(preview.pending("simulator/queue.inspect"), ("drawer.open", "unresolved_input"))
            self.assertEqual(digest, sha256(source.read_bytes()).digest())
            with Journal(source) as journal:
                self.assertEqual(journal.pending("unknown")[0], "unknown")
            self.assertEqual(list(Path(tmp).iterdir()), [source])
