"""Create a zip file for the Lambda package, handling long paths reliably."""
import os
import sys
import zipfile

build_dir = sys.argv[1]
out_path = sys.argv[2]

with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
    for root, dirs, files in os.walk(build_dir):
        for file in files:
            abs_path = os.path.join(root, file)
            arc_name = os.path.relpath(abs_path, build_dir)
            zf.write(abs_path, arc_name)

print(f"Created {out_path} ({os.path.getsize(out_path):,} bytes)")
