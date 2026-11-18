#!/bin/bash
# One-time host setup for the cpph experiment on an Ubuntu 24.04 host. Run as:
#   sudo bash experiment/vm/host/setup_host.sh
# Idempotent. Each step prints what it does. It:
#   1. installs Incus 6.0 from the Ubuntu archive (no snap, no third-party repository);
#   2. installs and starts the host firewall (cpph-host.nft) BEFORE Incus creates its
#      bridge, because Incus turns on IP forwarding;
#   3. adds the invoking user to `incus-admin` (root-equivalent, like sudo);
#   4. creates the storage pool `cpph` and the bridge `cpphbr0` from incus-preseed.yaml.
# It changes nothing else: no other firewall rules, services, or users.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
USER_NAME=${SUDO_USER:?run with sudo from your own account}
[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
step() { echo; echo "==> $*"; }

step "1. apt install incus (Ubuntu noble universe) and dnsmasq-base (bridge DHCP/DNS)"
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends incus dnsmasq-base
incus --version

step "2. host firewall: /etc/cpph-host/cpph-host.nft + cpph-host-firewall.service"
install -d -m 0755 /etc/cpph-host
install -m 0644 "$HERE/cpph-host.nft" /etc/cpph-host/cpph-host.nft
install -m 0644 "$HERE/cpph-host-firewall.service" /etc/systemd/system/cpph-host-firewall.service
nft -c -f /etc/cpph-host/cpph-host.nft
systemctl daemon-reload
systemctl enable cpph-host-firewall.service
systemctl restart cpph-host-firewall.service
nft list table inet cpph_host >/dev/null && nft list table bridge cpph_l2 >/dev/null && echo "firewall tables loaded"

step "2b. ufw (if active): allow DHCP and DNS from cpphbr0 to the host, and routing cpphbr0 -> uplink"
# ufw's INPUT/FORWARD policies are DROP on shift-01, which would drop the containers' DHCP,
# DNS, and internet traffic. These rules open only those paths for cpphbr0; cpph-host.nft
# still rejects the host's other ports and every blocked destination (a reject or drop in
# any table wins).
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
  UPLINK=$(ip -4 route show default | awk '{for (i = 1; i < NF; i++) if ($i == "dev") {print $(i+1); exit}}')
  ufw allow in on cpphbr0 to any port 67 proto udp comment 'cpph incus dhcp'
  ufw allow in on cpphbr0 to any port 53 comment 'cpph incus dns'
  ufw route allow in on cpphbr0 out on "$UPLINK" comment 'cpph incus egress'
else
  echo "ufw not active; nothing to do"
fi

step "3. add $USER_NAME to incus-admin (takes effect at next login, or with 'newgrp incus-admin')"
usermod -aG incus-admin "$USER_NAME"

step "4. incus admin init --preseed (storage pool 'cpph', bridge 'cpphbr0')"
if incus storage show cpph >/dev/null 2>&1; then
  echo "storage pool cpph already exists; skipping preseed"
else
  incus admin init --preseed < "$HERE/incus-preseed.yaml"
fi

step "summary"
incus storage list
incus network list
sysctl net.ipv4.ip_forward net.ipv6.conf.all.forwarding
systemctl is-active cpph-host-firewall.service
echo "done"
