"""Reads one account in a thread of its own, one request at a time, what the user waits for first."""

from __future__ import annotations

import heapq
import itertools
import threading
from pathlib import Path
from typing import Any, Callable, NamedTuple

from PySide6.QtCore import QObject, Qt, Signal, Slot

from vccflow.config import load_account
from vccflow.ui.inventory import Connection, PlanData, applet_key

# Priorities: what is selected, what is open in the tree, "compare everything".
SELECTED, OPEN, ALL = 0, 1, 2


class Job(NamedTuple):
    kind: str  # login, connect, list, applets, applet
    plan: str = ""
    key: str = ""  # the container of a list, or the applet


class Worker(QObject):
    """Used for one connection: another account, or another login, gets a new one."""

    done = Signal(object, object)    # job, result
    failed = Signal(object, object)  # job, exception
    _answer = Signal(object, object, bool)  # from the thread to the window's thread

    def __init__(self, name: str, config: Path, connect: Callable[[Any], Any] = Connection):
        super().__init__()
        self.name, self.config = name, config
        self._connect = connect
        self._connection: Any = None
        self._listings: dict[str, list[dict]] = {}
        self._heap: list[tuple[int, int, Job]] = []
        self._pending: dict[Job, int] = {}  # not answered yet -> its priority
        self._count = itertools.count()
        self._ready = threading.Condition()
        self._stopped = False
        self._answer.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        threading.Thread(target=self._run, name=f"vccflow {name}", daemon=True).start()

    # --- called from the window ---

    def request(self, job: Job, priority: int = SELECTED) -> None:
        with self._ready:
            if self._stopped or self._pending.get(job, ALL + 1) <= priority:
                return
            self._pending[job] = priority
            heapq.heappush(self._heap, (priority, next(self._count), job))
            self._ready.notify()

    def pending(self, plan: str | None = None) -> int:
        """How many reads are left, of one plan or in all."""
        with self._ready:
            return sum(1 for j in self._pending if plan is None or j.plan == plan)

    def waiting(self, job: Job) -> bool:
        with self._ready:
            return job in self._pending

    def clear(self) -> None:
        """Forget what has not started; a read that is under way still gives its result."""
        with self._ready:
            waiting = {job for _, _, job in self._heap}
            self._heap.clear()
            for job in waiting:
                self._pending.pop(job, None)

    def stop(self) -> None:
        with self._ready:
            self._stopped = True
            self._heap.clear()
            self._pending.clear()
            self._ready.notify()

    @Slot(object, object, bool)
    def _deliver(self, job: Job, result: Any, ok: bool) -> None:
        """In the window's thread: only there may the window be touched. A read counts as pending until here, so
        that "nothing left to read" is never true while an answer is still on its way."""
        with self._ready:
            if self._stopped:
                return
            self._pending.pop(job, None)
        (self.done if ok else self.failed).emit(job, result)

    # --- in the thread ---

    def _next(self) -> Job | None:
        with self._ready:
            while True:
                if self._stopped:
                    return None
                while self._heap:
                    priority, _, job = heapq.heappop(self._heap)
                    if self._pending.get(job) == priority:  # else: asked again with a higher priority, done then
                        self._pending[job] = -1  # running: not queued again
                        return job
                self._ready.wait()

    def _run(self) -> None:
        while (job := self._next()) is not None:
            try:
                result, ok = self._do(job), True
            except Exception as e:  # shown to the user, whatever it is: the thread goes on with the next read
                result, ok = e, False
            try:
                self._answer.emit(job, result, ok)
            except RuntimeError:  # the window was closed meanwhile
                return

    def _do(self, job: Job) -> Any:
        if job.kind == "login":
            return self._login()
        if job.kind == "connect":
            self._connection = self._connect(load_account(self.name, self.config))
            return None
        if job.kind == "list":
            return self._connection.load(job.key)
        if job.kind == "applets":
            data: PlanData = self._connection.list_applets(job.plan)
            self._listings[job.plan] = data.listing or []
            return data
        listing = self._listings[job.plan]
        applet = next(a for a in listing if applet_key(a) == job.key)
        return self._connection.read_applet(job.plan, applet, listing)

    def _login(self) -> None:
        # portal_account is how vccflow knows that the login is the right one: load_account asks for it.
        browser_login(load_account(self.name, self.config))


def browser_login(account) -> None:
    """Log in to the portal in a browser window (Chrome, else Edge) and check it is the right account."""
    from playwright.sync_api import Error

    from vccflow.portal_login import login_and_check
    try:
        login_and_check(account)
    except Error as e:
        if "distribution 'chrome' is not found" not in str(e):
            raise RuntimeError(str(e).splitlines()[0]) from e  # e.g. the browser window was closed
        login_and_check(account, "msedge")
