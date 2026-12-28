#!/bin/bash
# Started from the panel, button "Увімкнути доступ здалеку". Safe to run again.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
APT=(apt-get -q -y -o Acquire::Check-Date=false -o DPkg::Lock::Timeout=600)
base=https://pkgs.tailscale.com/stable/raspbian/trixie
curl -fsSL --retry 3 "$base.noarmor.gpg" -o /usr/share/keyrings/tailscale-archive-keyring.gpg
curl -fsSL --retry 3 "$base.tailscale-keyring.list" -o /etc/apt/sources.list.d/tailscale.list
"${APT[@]}" update
"${APT[@]}" install tailscale
systemctl enable --now tailscaled
