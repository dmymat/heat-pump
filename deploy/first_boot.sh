#!/bin/bash
# Runs on the Raspberry until it succeeds once. The logger works without it; only publishing needs git.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
APT=(apt-get -q -y -o Acquire::Check-Date=false -o DPkg::Lock::Timeout=600)
"${APT[@]}" update
command -v git >/dev/null || "${APT[@]}" install --no-install-recommends git

key=/etc/heatpump-tailscale.key       # present only if remote access was chosen
if [ -s "$key" ]; then
  if ! command -v tailscale >/dev/null; then
    base=https://pkgs.tailscale.com/stable/raspbian/trixie
    curl -fsSL "$base.noarmor.gpg" -o /usr/share/keyrings/tailscale-archive-keyring.gpg
    curl -fsSL "$base.tailscale-keyring.list" -o /etc/apt/sources.list.d/tailscale.list
    "${APT[@]}" update
    "${APT[@]}" install tailscale
  fi
  tailscale up --auth-key="file:$key" --ssh --hostname=heatpump --timeout=60s
  rm -f "$key"
fi
touch /var/lib/heatpump-setup.done
