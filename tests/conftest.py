import pytest

from durable import Store
from examples.support import Shop


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "runs.db")
    yield store
    store.close()


@pytest.fixture
def shop(tmp_path):
    shop = Shop(tmp_path / "shop.db")
    yield shop
    shop.db.close()


@pytest.fixture
def expire(store):
    def expire_leases():
        store.db.execute("UPDATE runs SET lease_until = 0")

    return expire_leases
