import sqlite3
import threading
import time
from contextlib import contextmanager

from durable.context import Context
from durable.errors import LeaseLost, UncertainOutcome
from durable.store import Store


class Worker:
    def __init__(
        self, store, agent, context=Context, lease_seconds=10.0, poll_seconds=0.2, max_claims=20
    ):
        self.store = store
        self.agent = agent
        self.context = context
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self.max_claims = max_claims

    def run_forever(self):
        while True:
            if not self.run_once():
                time.sleep(self.poll_seconds)

    def run_once(self):
        lease = self.store.claim(self.lease_seconds, self.max_claims)
        if lease is None:
            return False
        with self._heartbeat(lease):
            try:
                self.store.finish(lease, **self._execute(lease))
            except LeaseLost:
                pass
        return True

    def _execute(self, lease):
        try:
            result = self.agent.run(self.context(self.store, lease), lease.input)
        except (LeaseLost, sqlite3.Error):
            raise
        except UncertainOutcome as error:
            return {"status": "review", "error": str(error)}
        except Exception as error:
            return {"status": "failed", "error": f"{type(error).__name__}: {error}"}
        return {"status": "done", "result": result}

    @contextmanager
    def _heartbeat(self, lease):
        stopped = threading.Event()
        thread = threading.Thread(target=self._renew_until, args=(lease, stopped), daemon=True)
        thread.start()
        try:
            yield
        finally:
            stopped.set()
            thread.join()

    def _renew_until(self, lease, stopped):
        store = Store(self.store.path)
        try:
            while not stopped.wait(self.lease_seconds / 3):
                store.renew(lease, self.lease_seconds)
        except LeaseLost:
            pass
        finally:
            store.close()
