"""起動入口。引数なし→GUI、--batch→一括モード（CLI）。

EXE は画面アプリ（コンソールなし）としてビルドするため、CLI の結果は
logs/ と終了コードで確認する（0=成功, 1=QR作成エラーあり, 2=失敗）。
バッチファイルからは `start /wait "" qrsync.exe --batch ...` で呼ぶ。
"""
from __future__ import annotations

import argparse
import sys

from .config import APP_NAME, APP_VERSION, ConfigError, app_base_dir, load_config
from .log import setup_logging


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qrsync", description=f"{APP_NAME}: Excel の値から QR を自動生成")
    p.add_argument("--config", help="config.json のパス（既定: EXE と同じフォルダ）")
    p.add_argument("--batch", metavar="XLSX", help="一括モード：指定ファイルを開き全行生成して上書き保存")
    p.add_argument("--sheet", default=None, help="対象シート名（既定: config の sheet_name、空ならアクティブシート）")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logger = setup_logging(app_base_dir() / "logs")
    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        logger.error(f"設定エラー: {e}")
        if not args.batch:
            from .gui import show_fatal
            show_fatal(f"設定エラー: {e}")
        print(f"設定エラー: {e}", file=sys.stderr)
        return 2
    logger.info(f"{APP_NAME} {APP_VERSION} 起動 mode={'batch' if args.batch else 'gui'}")

    if args.batch:
        from .excel_com import run_batch
        sheet = args.sheet if args.sheet is not None else cfg["sheet_name"]
        try:
            errors = run_batch(args.batch, sheet, cfg, logger)
        except Exception as e:
            logger.exception(f"一括モード失敗: {e}")
            print(f"失敗: {e}", file=sys.stderr)
            return 2
        return 1 if errors else 0

    from .gui import run_gui
    return run_gui(cfg, logger, args.config)


if __name__ == "__main__":
    sys.exit(main())
