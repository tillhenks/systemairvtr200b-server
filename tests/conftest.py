import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import systemairvtr200b as app_module


@pytest.fixture
def mod():
    """The app module with clean shared state."""
    app_module.cache.clear()
    app_module.timestamps.clear()
    while not app_module.write_queue.empty():
        app_module.write_queue.get_nowait()
    return app_module


@pytest.fixture
def client(mod):
    return mod.app.test_client()
