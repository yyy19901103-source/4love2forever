"""ログ出力。EXE と同じフォルダの logs/qrsync_YYYYMMDD.log に日別保存（M12）。

セル値そのものは書かない（log_cell_values=true の時のみ value_for_log が値を返す）。
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
from pathlib import Path

LOGGER_NAME = "qrsync"
_FMT = "%(asctime)s\t%(levelname)s\t%(message)s"


class DailyFileHandler(logging.Handler):
    """日付が変わったらファイルを切り替えるハンドラ（ローテーション削除はしない）。"""

    def __init__(self, log_dir: os.PathLike | str, prefix: str = "qrsync"):
        super().__init__()
        self.log_dir = Path(log_dir)
        self.prefix = prefix
        self._date: str | None = None
        self._stream = None

    def _path_for(self, date: str) -> Path:
        return self.log_dir / f"{self.prefix}_{date}.log"

    def emit(self, record: logging.LogRecord) -> None:
        try:
            date = _dt.datetime.fromtimestamp(record.created).strftime("%Y%m%d")
            if date != self._date or self._stream is None:
                if self._stream:
                    self._stream.close()
                self.log_dir.mkdir(parents=True, exist_ok=True)
                self._stream = open(self._path_for(date), "a", encoding="utf-8")
                self._date = date
            self._stream.write(self.format(record) + "\n")
            self._stream.flush()
        except Exception:  # ログ失敗で本体を止めない
            self.handleError(record)

    def close(self) -> None:
        if self._stream:
            self._stream.close()
            self._stream = None
        super().close()


def setup_logging(log_dir: os.PathLike | str, level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    for h in list(logger.handlers):
        if isinstance(h, DailyFileHandler):
            logger.removeHandler(h)
            h.close()
    fh = DailyFileHandler(log_dir)
    fh.setFormatter(logging.Formatter(_FMT))
    logger.addHandler(fh)
    return logger


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def value_for_log(text: str, cfg: dict) -> str:
    """ログに値を書くかどうかを設定で切り替える。既定は書かない。"""
    if cfg.get("log_cell_values"):
        return " value=" + repr(text)
    return ""
