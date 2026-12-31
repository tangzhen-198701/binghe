"""Per-grant, shadow-only selection. SQLite owns the trusted package digest and activation history."""
from pathlib import Path
import re
import sqlite3
from time import monotonic

from .session import Expired
from .training import TrainingPipeline, require, verify_package

_UNAVAILABLE = (OSError, sqlite3.Error, ValueError, TypeError, Expired, RuntimeError, ImportError)


class ModelManager:
    def __init__(self, teaching):
        teaching._require()
        self.owner = teaching
        self.ctx = teaching.context
        self.latest = -1

    def _transaction(self, write=False):
        require(self.ctx is self.owner.context, "expired_session")
        return self.owner.transaction(write=write)

    def _plan(self, db, run):
        require(type(run) is str and re.fullmatch("[a-f0-9]{32}", run))
        row = db.execute("SELECT dataset FROM candidate_origins WHERE run=?", (run,)).fetchone()
        require(row, "unknown_candidate")
        data = self.owner.store.root / "datasets" / row[0]
        plan = TrainingPipeline.inspect(data, self.ctx.scope, self.ctx.goal, row[0], run)
        require(plan.grant == self.owner.grant and self.owner.registry.manifest(self.ctx.scope.game_id)
                == self.owner.spec, "expired_candidate")
        return plan

    def register(self, folder):
        # Only invoked by the training parent after a successful, checked worker exit.
        with self._transaction(True) as db:
            plan = self._plan(db, folder.name)
            sha, _, _ = verify_package(folder, plan)
            db.execute("INSERT INTO model_packages VALUES (?,?)", (folder.name,sha))

    def _verified(self, db, run):
        plan = self._plan(db, run)
        row = db.execute("SELECT digest FROM model_packages WHERE run=?", (run,)).fetchone()
        require(row, "unregistered_candidate")
        verify_package(plan.output, plan, row[0])
        return plan.output, row[0]

    def fingerprint(self, folder):
        with self._transaction() as db:
            path, sha = self._verified(db, folder.name)
            require(path == folder)
            return sha

    def labels(self, folder):
        with self._transaction() as db:
            path, _ = self._verified(db,folder.name)
            require(path==folder)
            return tuple(self._plan(db,folder.name).labels)

    def valid(self, folder):
        try:
            return isinstance(folder, Path) and bool(self.fingerprint(folder))
        except _UNAVAILABLE:
            return False

    def _state(self, db):
        return db.execute("SELECT active,previous,generation FROM model_selection WHERE grant_id=?",
                          (self.owner.grant,)).fetchone() or (None,None,0)

    def _switch(self, db, new, previous, generation):
        db.execute("INSERT OR REPLACE INTO model_selection VALUES (?,?,?,?)",
                   (self.owner.grant,new,previous,generation+1))

    def activate(self, folder, *, reviewed=False):
        require(reviewed is True, "review_required")
        with self._transaction(True) as db:
            path, _ = self._verified(db, folder.name)
            require(path == folder)
            active, previous, gen = self._state(db)
            if active != folder.name:
                self._switch(db, folder.name, active or previous, gen)

    def disable(self):
        with self._transaction(True) as db:
            active, previous, gen = self._state(db)
            self._switch(db, None, active or previous, gen)

    def rollback(self):
        with self._transaction(True) as db:
            active, previous, gen = self._state(db)
            require(previous, "no_previous_model")
            self._verified(db, previous)
            self._switch(db, previous, active, gen)

    def binding(self):
        try:
            with self._transaction() as db:
                run, _, gen = self._state(db)
                if run:
                    path, sha = self._verified(db, run)
                    return path, sha, gen
        except _UNAVAILABLE:
            pass
        return None

    def active(self):
        binding = self.binding()
        return binding[0] if binding else None

    def ticket(self, frame):
        require(type(frame) is int and frame > self.latest, "stale_frame")
        self.latest = frame
        binding = self.binding()
        if binding:
            return (self.ctx, frame, *binding)

    def current(self, ticket, frame):
        return bool(type(ticket) is tuple and len(ticket) == 5 and ticket[0] is self.ctx
                    and ticket[1] == frame == self.latest
                    and self.binding() == ticket[2:])

    def predict(self, frame, infer, *, timeout=2.0):
        """Discard late replies. The isolated inference process enforces the hard timeout."""
        try:
            ticket = self.ticket(frame)
            if not ticket or not 0 < timeout <= 90:
                return None
            start = monotonic()
            label, score = infer(ticket[2])
            if (monotonic()-start <= timeout and self.current(ticket, frame)
                    and label in self.labels(ticket[2])
                    and type(score) in (int,float) and .8 <= score <= 1):
                return label, score
        except _UNAVAILABLE:
            pass
        return None
