import os
import shutil
import sys

import pytest

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


@pytest.fixture
def config_dir():
    return os.path.join(APP_DIR, "config")


@pytest.fixture
def cfg(config_dir):
    from vwl.config import load_config

    return load_config(config_dir)


@pytest.fixture
def tmp_config(tmp_path, config_dir):
    d = tmp_path / "config"
    shutil.copytree(config_dir, d)
    return d


class FakeClock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, minutes):
        self.t += minutes * 60


@pytest.fixture
def clock():
    import datetime as dt

    return FakeClock(dt.datetime(2026, 12, 4, 9, 0, 0).timestamp())
