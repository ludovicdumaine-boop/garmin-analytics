"""Shrink a Lambda build folder and check it against the 250 MB unzipped limit.

Removes files the Lambda never uses: C++ headers, test suites, Cython sources,
bytecode caches, and the AWS SDK (the Lambda Python runtime provides boto3).

Usage: python scripts/prune_package.py <build_dir>
Exit code 1 if the folder is still over the limit.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

LIMIT_MB = 250
RUNTIME_PROVIDED = ("boto3", "botocore", "s3transfer", "jmespath")
DIR_NAMES = {"__pycache__", "tests", "test"}
SUFFIXES = {".pyx", ".pxd", ".pyi", ".h", ".hpp", ".cc", ".cpp"}


def size_mb(root: Path) -> float:
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) / 1e6


def main() -> None:
    root = Path(sys.argv[1])
    before = size_mb(root)

    for name in RUNTIME_PROVIDED:
        for path in root.glob(f"{name}*"):
            shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink()
    shutil.rmtree(root / "pyarrow" / "include", ignore_errors=True)
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_dir() and path.name in DIR_NAMES:
            shutil.rmtree(path, ignore_errors=True)
        elif path.is_file() and path.suffix in SUFFIXES:
            path.unlink()

    after = size_mb(root)
    print(f"Package size: {before:.1f} MB before pruning, {after:.1f} MB after "
          f"(limit {LIMIT_MB} MB)")
    if after >= LIMIT_MB:
        print("ERROR: package exceeds the Lambda unzipped size limit.")
        sys.exit(1)


if __name__ == "__main__":
    main()
