"""Entry script for PyInstaller (kept separate so package-relative imports work)."""
import sys

from qrsync.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
