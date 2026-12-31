"""Explicit offline game selection. No registration, discovery or I/O at import."""
from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path

from .journal import Journal
from .registry import Registry
from .runtime import Report, execute
from .session import Expired, RunContext, Scope, ScopeMismatch, SessionPool, Storage
from .settings import Settings


class OfflineSession(AbstractContextManager):
    def __init__(self, pool, context: RunContext, storage, settings, env, task):
        self._pool, self._context = pool, context
        self._storage, self._settings = storage, settings
        self._env, self._task = env, task
        self._guard = partial(pool.guard, context)
        self._started = False
        self._undelivered = None

    @property
    def context(self):
        return self._context

    def close(self):
        self._pool.end(self.context)

    def __exit__(self, *_):
        self.close()

    def run(self, *, stop=None) -> Report:
        try:
            with self._guard():
                if self._started:
                    return Report("not_run", "already_started")
                self._started = True
                if self._env.session_id != self.context.session_id or self._env.kind != self.context.environment:
                    return Report("handoff", "session_changed")
                if stop is not None and stop.is_set():
                    return Report("handoff", "stopped")
                # An actionless package has no pending input and needs no persistent journal.
                readonly = self.context.mode == "shadow" or not self._settings.manifest.skills
                journal = Journal(None if readonly else self._storage.journal_path())
        except Expired:
            return Report("handoff", "session_changed")
        with journal:
            result = execute(self._env, self._settings, self.context.goal, self._task,
                             journal, stop=stop, guard=self._guard, context=self.context)
        self._undelivered = result
        return result

    def deliver(self, callback, result):
        """Publish only into this exact live turn. Callback must be short and synchronous."""
        try:
            with self._guard():
                if result is None or result is not self._undelivered:
                    return False
                self._undelivered = None
                callback(self.context, result)
        except Expired:
            return False
        return True


class OfflineHost:
    def __init__(self, registry: Registry, root: Path):
        self.registry = registry
        self.root = root
        self._pool = SessionPool()

    def open(self, scope: Scope, target: str, settings: Settings, goal: str,
             *, replay: Path | None = None) -> OfflineSession:
        spec = self.registry.manifest(scope.game_id)
        if settings.manifest != spec:
            raise ValueError("manifest_mismatch")
        kind = "replay" if replay is not None else "simulator"
        ctx = self._pool.start(scope, target, settings, goal, kind)
        try:
            pack = self.registry.resolve(scope.game_id)
            task = pack.create_task(goal)
            if not callable(getattr(task, "execute", None)):
                raise ValueError("invalid_task")
            env = pack.environment(replay)
            source_scope = getattr(env, "scope", None)
            if source_scope is not None and source_scope != scope:
                raise ScopeMismatch()
            if env.kind != kind:
                raise ValueError("wrong_environment")
            env.bind(ctx.session_id)
            if env.session_id != ctx.session_id:
                raise ValueError("wrong_session")
            return OfflineSession(self._pool, ctx, Storage(self.root, scope), settings, env, task)
        except BaseException:
            self._pool.end(ctx)
            raise


def rotation_turn(sessions, publish):
    """Bridge a single pass of rotation.rotate. Never resolve a late slot to a new role."""
    from scheduler.rotation import account_key
    bindings = {account_key(key): session for key, session in sessions.items()}

    def turn(key, stop, seconds):
        session = bindings[key]
        if stop.is_set() or seconds <= 0:
            return
        result = session.run(stop=stop)
        if not stop.is_set():
            session.deliver(publish, result)

    return turn
