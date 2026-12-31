import threading
import time
from collections import Counter

import pytest

from durable import LeaseLost, Store, Worker


def test_worker_that_lost_its_lease_cannot_write(store, expire):
    run_id = store.submit("task")
    stale = store.claim(10, 5)
    expire()
    current = store.claim(10, 5)

    with pytest.raises(LeaseLost):
        store.append(stale, 1, "completed", "step", "fingerprint", "stale")
    with pytest.raises(LeaseLost):
        store.renew(stale, 10)
    with pytest.raises(LeaseLost):
        store.finish(stale, "done", result="stale")

    store.finish(current, "done", result="current")
    assert store.run(run_id)["result"] == "current"
    assert store.events(run_id) == []


def test_each_run_is_claimed_by_one_worker(store):
    for number in range(40):
        store.submit(str(number))
    executed = Counter()

    class CountingAgent:
        def run(self, context, task):
            executed[task] += 1
            return task

    def drain():
        own = Store(store.path)
        while Worker(own, CountingAgent()).run_once():
            pass
        own.close()

    threads = [threading.Thread(target=drain) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert executed == {str(number): 1 for number in range(40)}


def test_heartbeat_keeps_a_long_step_owned(store):
    class SlowAgent:
        def run(self, context, task):
            time.sleep(1.5)
            other = Store(store.path)
            assert other.claim(10, 5) is None
            other.close()
            return "finished"

    run_id = store.submit("task")
    Worker(store, SlowAgent(), lease_seconds=0.6).run_once()
    assert store.run(run_id)["status"] == "done"


def test_run_that_keeps_crashing_workers_is_abandoned(store, expire):
    run_id = store.submit("poison")
    for _ in range(3):
        assert store.claim(10, 3)
        expire()
    assert store.claim(10, 3) is None
    assert store.run(run_id)["status"] == "failed"
