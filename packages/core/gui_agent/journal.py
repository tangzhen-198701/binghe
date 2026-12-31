"""Single-flight guard isolated from production databases and profiles."""
import sqlite3
from pathlib import Path
from uuid import uuid4


class Journal:
    """Reserve one unresolved input per offline environment and goal.

    The default is an isolated in-memory experiment. Pass the same file to
    protect across processes. No screenshot, OCR text or account is stored.
    """

    def __init__(self, path: Path | None = None):
        self._db = sqlite3.connect(path if path is not None else ":memory:", timeout=0)
        try:
            self._db.execute("""CREATE TABLE IF NOT EXISTS agent_pending(
                scope TEXT PRIMARY KEY, skill TEXT NOT NULL, ticket TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT 'unresolved_input')""")
        except BaseException:
            self._db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._db.close()

    def pending(self, scope: str) -> tuple[str, str] | None:
        return self._db.execute("SELECT skill, reason FROM agent_pending WHERE scope=?", (scope,)).fetchone()

    def note(self, scope: str, ticket: str, reason: str) -> None:
        with self._db:
            self._db.execute("UPDATE agent_pending SET reason=? WHERE scope=? AND ticket=?",
                             (reason, scope, ticket))

    def reserve(self, scope: str, skill: str) -> str | None:
        ticket = uuid4().hex
        with self._db:
            changed = self._db.execute(
                "INSERT INTO agent_pending(scope, skill, ticket) VALUES (?, ?, ?) ON CONFLICT(scope) DO NOTHING",
                (scope, skill, ticket),
            ).rowcount
        return ticket if changed else None

    def resolve(self, scope: str, ticket: str) -> None:
        with self._db:
            changed = self._db.execute("DELETE FROM agent_pending WHERE scope=? AND ticket=?",
                                       (scope, ticket)).rowcount
            if changed != 1:
                raise sqlite3.IntegrityError("reservation lost")
