"""PyInstaller 用の入口スクリプト（パッケージの相対 import を壊さないため別ファイルにする）。"""
import sys

from qrsync.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
