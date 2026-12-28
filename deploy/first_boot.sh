#!/bin/bash
# Runs on the Raspberry until it succeeds once. The logger works without it; only publishing needs git.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
APT=(apt-get -q -y -o Acquire::Check-Date=false -o DPkg::Lock::Timeout=600)
"${APT[@]}" update
command -v git >/dev/null || "${APT[@]}" install --no-install-recommends git
touch /var/lib/heatpump-setup.done
