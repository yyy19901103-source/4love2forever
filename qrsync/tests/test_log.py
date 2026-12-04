import logging

from qrsync.config import DEFAULT_CONFIG, validate
from qrsync.log import setup_logging
from qrsync.sync_engine import SyncEngine

from fake_sheet import FakeSheet


def _run(tmp_path, log_values):
    logger = setup_logging(tmp_path / "logs")
    cfg = validate(dict(DEFAULT_CONFIG, log_cell_values=log_values))
    sh = FakeSheet()
    sh.set("C2", "SECRET-ORDER-777")
    SyncEngine(sh, cfg, logger).poll_once()
    for h in logger.handlers:
        h.flush()
    files = list((tmp_path / "logs").glob("qrsync_*.log"))
    assert len(files) == 1
    return files[0].read_text(encoding="utf-8")


def test_log_has_no_cell_values_by_default(tmp_path):
    text = _run(tmp_path, False)
    assert "row=2" in text and "OK" in text
    assert "SECRET-ORDER-777" not in text


def test_log_values_when_enabled(tmp_path):
    assert "SECRET-ORDER-777" in _run(tmp_path, True)
    logging.getLogger("qrsync").handlers.clear()
