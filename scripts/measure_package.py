"""Measure the unzipped size of a Lambda package before building it.

Downloads Linux (manylinux x86_64, CPython 3.12) wheels for the given
requirements into a temporary folder and sums the uncompressed size of
everything inside them. boto3/botocore are excluded because the Lambda
Python runtime already provides them.

Usage:
    python scripts/measure_package.py <output.json> <requirement> [<requirement> ...]
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

LAMBDA_UNZIPPED_LIMIT_MB = 250
EXCLUDED = ("boto3", "botocore", "s3transfer", "jmespath")


def main() -> None:
    out_path = Path(sys.argv[1])
    requirements = sys.argv[2:]
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [
            sys.executable, "-m", "pip", "download", "--quiet", "--no-cache-dir",
            "--dest", tmp,
            "--platform", "manylinux2014_x86_64",
            "--platform", "manylinux_2_28_x86_64",
            "--python-version", "3.12",
            "--implementation", "cp",
            "--only-binary=:all:",
            *requirements,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        sizes: dict[str, float] = {}
        for wheel in sorted(Path(tmp).glob("*.whl")):
            name = wheel.name.split("-")[0].lower()
            if name.startswith(EXCLUDED):
                continue
            with zipfile.ZipFile(wheel) as zf:
                sizes[wheel.name] = round(sum(i.file_size for i in zf.infolist()) / 1e6, 1)
        total = round(sum(sizes.values()), 1)
        out_path.write_text(
            json.dumps(
                {
                    "requirements": requirements,
                    "pip_returncode": result.returncode,
                    "pip_stderr_tail": result.stderr[-2000:],
                    "unzipped_mb_by_wheel": dict(
                        sorted(sizes.items(), key=lambda kv: kv[1], reverse=True)
                    ),
                    "total_unzipped_mb": total,
                    "lambda_limit_mb": LAMBDA_UNZIPPED_LIMIT_MB,
                    "fits": total < LAMBDA_UNZIPPED_LIMIT_MB,
                },
                indent=2,
            ),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
