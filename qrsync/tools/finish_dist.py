"""Build step 3/3: assemble the distribution folder dist/qrsync (ASCII-only file).

Copies config.json and README_*.md, writes THIRD_PARTY_LICENSES.txt, creates logs/.
Prints each step so a failure shows exactly which file was the problem.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def main() -> int:
    dist = ROOT / "dist" / "qrsync"
    if not (dist / "qrsync.exe").exists():
        print(f"ERROR: {dist / 'qrsync.exe'} not found (PyInstaller step failed?)")
        return 1
    files = [ROOT / "config.json"] + sorted(ROOT.glob("README_*.md"))
    for src in files:
        print(f"copy {src.name}")
        shutil.copy2(src, dist / src.name)
    import collect_licenses
    collect_licenses.main(str(dist / "THIRD_PARTY_LICENSES.txt"))
    (dist / "logs").mkdir(exist_ok=True)
    print("mkdir logs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
