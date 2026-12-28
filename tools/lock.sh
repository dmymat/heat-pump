#!/bin/bash
# Refresh deploy/wheels.lock after changing requirements.txt. Needs pip.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m pip install -q --dry-run --ignore-installed --report /dev/stdout --target /tmp/none --only-binary=:all: \
  --implementation cp --python-version 313 --abi cp313 --abi abi3 --abi none --platform linux_armv6l --platform any \
  --index-url https://www.piwheels.org/simple --extra-index-url https://pypi.org/simple -r requirements.txt |
python3 -c '
import json, sys
print("# Exact files for Raspberry Pi Zero W (ARMv6, Python 3.13). Made by tools/lock.sh")
for x in sorted(json.load(sys.stdin)["install"], key=lambda x: x["metadata"]["name"].lower()):
    d = x["download_info"]
    print(d["url"].split("#")[0], d["archive_info"]["hashes"]["sha256"])' > deploy/wheels.lock.new
mv deploy/wheels.lock.new deploy/wheels.lock
