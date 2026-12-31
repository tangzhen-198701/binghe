"""Dry-run only. Accept an inert v1 offline journal copy, never a learning database."""
from contextlib import closing
from pathlib import Path
import sqlite3

from game_packs import SGBH
from gui_agent.journal import Journal
from gui_agent.session import Scope, _check_path


class JournalPreview(Journal):
    """Rehearse one explicitly attributed snapshot in a disposable in-memory journal."""

    def __init__(self, snapshot: Path):
        path = snapshot.absolute()
        if path.drive.startswith("\\\\") or not path.is_file() or path.resolve() != path:
            raise ValueError("expected_local_snapshot")
        _check_path(path)
        if any(path.with_name(path.name + tail).exists() for tail in ("-wal", "-journal", "-shm")):
            raise ValueError("snapshot_not_standalone")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as src:
            src.execute("PRAGMA trusted_schema=OFF")
            if not src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_pending'").fetchone():
                raise ValueError("expected_offline_journal")
            self.rows = src.execute("SELECT scope, skill, ticket, reason FROM agent_pending").fetchall()
        super().__init__()
        self.db = self._db
        self.db.execute("CREATE TABLE quarantine(source_row INTEGER PRIMARY KEY)")
        self._bound = False
        self._owner = None

    def apply(self, owner: Scope | None) -> tuple[int, int]:
        """Return new pending and unassigned counts. No path to an export or a real DB."""
        if ((owner is not None and (type(owner) is not Scope or owner.game_id != SGBH.game_id))
                or (self._bound and owner != self._owner)):
            raise ValueError("different_owner")
        known = {f"{env}/{goal}" for env in SGBH.environments for goal in SGBH.goals}
        added = unknown = 0
        with self.db:
            for index, row in enumerate(self.rows):
                key, skill, ticket, reason = row
                if (owner is None or key not in known or skill not in SGBH.skills
                        or not all(type(v) is str and v for v in row)):
                    unknown += self.db.execute(
                        "INSERT OR IGNORE INTO quarantine VALUES (?)", (index,)).rowcount
                else:
                    added += self.db.execute(
                        "INSERT INTO agent_pending VALUES (?,?,?,?) ON CONFLICT(scope) DO NOTHING", row).rowcount
        self._owner, self._bound = owner, True
        return added, unknown
