#!/bin/bash
# The host bootstrap of RB-10's first install (Part 09 §9.1 "Host software", §9.12; HUMAN-H18), run as root on es-vm
# from a copy of the release: `sudo ops/vm/install.sh <release dir>`, where the directory holds this tree's es/,
# config/ and ops/vm/ (the whole tree of the release commit, e.g. `git archive <git_sha>` unpacked, or
# /opt/es/releases/<git_sha>/ once es-deploy copies one, M4c.4b).
#
#   packages   Docker Engine and the Compose plugin from Docker's Debian repository, held (they move only by RB-10);
#              the Ops Agent; nftables and iproute2 (the edge's firewall and shaper); unattended-upgrades.
#   /srv       es-data, ext4 noatime; formatted only when it holds no filesystem (the first boot), never otherwise.
#   files      the host tools under /opt/es/host (with the release's es/__init__.py and es/clock.py, ADR-071), the
#              units, the Ops Agent, apt, journald and tmpfiles configuration; the edge's nftables, sysctl and
#              module files (Part 09 §9.4); the host state directories (the proxy's ACME store among them, §9.3).
#   sudo       es-deployer@'s one rule, /etc/sudoers.d/es-deploy: its OS Login name (`sa_<unique id>`, Pulumi's
#              `deployerLogin` output, which the operator writes to /etc/es/deployer) may run /opt/es/host/bin/es-deploy
#              as root and nothing else (Part 09 §9.9 step 3; es-deploy matches its three arguments itself).
#   units      enabled: es-secrets, es-gcp-token.timer, es-edge, es-edge.timer, es-stack, es-snapshot-sweep.timer,
#              es-reboot-window.timer, es-ops-check.timer, es-userstate-dump.timer (the last four, and the
#              proxy and worker, never run on the drill VM: their units' condition on /etc/es/drill, Part 09 §9.10,
#              Q-111; started there, a gated timer is a no-op);
#              the edge and the timers started now (the stack starts once es-deploy has applied a release).
#
# The drill VM (/etc/es/drill written first; RB-5, Part 09 §9.10) installs while it has its temporary external address
# and no data disk, so the full install skips mount_data there when es-data is absent; once the address is removed and
# es-drill-data is attached as es-data, --mount-data mounts it (formatting an empty disk, the cold path) and does nothing
# else (M4c.6, ADR-080).
#
# --files-only installs the files under --root (default /) and touches no package, disk or unit: what RB-10 repeats
# after a release changes the host files, and what the install test runs into a scratch root.
# --files-only --check installs nothing: it prints each host file under --root that differs from the release (content,
# mode or link target), one path a line, and exits 1 if any does, else 0. es-deploy runs it at step 8 and reports the
# result in deploy.applied (§9.9 "Release contents"); a mismatch is RB-10's trigger.
set -euo pipefail

root=/
files_only=0
mount_only=0
check=0
differ=0
while [[ $# -gt 1 ]]; do
  case "$1" in
    --root) root=$2; shift 2 ;;
    --files-only) files_only=1; shift ;;
    --check) check=1; shift ;;
    --mount-data) mount_only=1; shift ;;
    *) echo "install.sh: unknown option $1" >&2; exit 2 ;;
  esac
done
# A partial copy is refused here, before any change (M4c.9a: H18's first copy lacked config/).
[[ $# -eq 1 && -d "$1/ops/vm" && -f "$1/es/clock.py" && -f "$1/config/brand.toml" ]] || {
  echo "usage: install.sh [--root DIR] [--files-only [--check] | --mount-data]" \
    "<release dir with es/, config/ and ops/vm/>" >&2
  exit 2; }
src=$1
DOCKER_PACKAGES=(docker-ce docker-ce-cli containerd.io docker-compose-plugin docker-buildx-plugin)
UNITS=(es-secrets.service es-gcp-token.timer es-edge.service es-edge.timer es-stack.service es-snapshot-sweep.timer
  es-reboot-window.timer es-ops-check.timer es-userstate-dump.timer)
TIMERS=(es-gcp-token.timer es-edge.timer es-snapshot-sweep.timer es-reboot-window.timer es-ops-check.timer es-userstate-dump.timer)
DATA_DEVICE=/dev/disk/by-id/google-es-data
DRILL_MARKER=/etc/es/drill  # Part 09 §9.10: written by RB-5 before this script runs on the drill VM
DOCKER_KEY_FPR=9DC858229FC7DD38854AE2D88D81803C0EBFCD88  # Docker's Debian repository signing key
POSTGRES_UID=999  # the db image's postgres user: it owns the data directory's mount point

mode_of() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }  # GNU on the VM; BSD where the tests may run

put() {  # put <mode> <source> <target under root>; under --check, report a target that differs instead
  if [[ $check -eq 1 ]]; then
    if [[ ! -f "$root/$3" ]] || ! cmp -s "$2" "$root/$3" || [[ $(mode_of "$root/$3") != "${1#0}" ]]; then
      echo "/$3"; differ=1
    fi
    return 0
  fi
  mkdir -p "$(dirname "$root/$3")"
  install -m "$1" "$2" "$root/$3"
}

link() {  # link <target> <name under root>
  if [[ $check -eq 1 ]]; then
    [[ $(readlink "$root/$2" 2>/dev/null) == "$1" ]] || { echo "/$2"; differ=1; }
    return 0
  fi
  mkdir -p "$(dirname "$root/$2")"
  ln -sfn "$1" "$root/$2"
}

dir() {  # dir <mode> <directory under root>; nothing to compare under --check
  [[ $check -eq 1 ]] || install -d -m "$1" "$root/$2"
}

deployer_rule() {  # es-deployer@'s one sudo rule, for the OS Login name in /etc/es/deployer (written by the operator)
  local user rule
  user=""
  [[ -f "$root/etc/es/deployer" ]] && user=$(tr -d '[:space:]' < "$root/etc/es/deployer")
  if [[ -z $user ]]; then
    [[ $check -eq 1 ]] || echo "install.sh: no /etc/es/deployer, so no sudo rule for es-deployer@ yet (RB-10)" >&2
    return 0
  fi
  [[ $user =~ ^sa_[0-9]{1,30}$ ]] || { echo "install.sh: /etc/es/deployer is not an OS Login name sa_<id>" >&2; exit 1; }
  rule=$(mktemp)
  printf '# es-deployer@ (deploy.yml, over IAP SSH): es-deploy only (Part 09 §9.9 step 3)\n%s ALL=(root) NOPASSWD: %s\n' \
    "$user" /opt/es/host/bin/es-deploy > "$rule"
  put 0440 "$rule" etc/sudoers.d/es-deploy
  rm -f "$rule"
}

install_packages() {
  apt-get update
  # bind9-dnsutils and openssl: es-probe's DNS and certificate checks (§9.9 checks 1 and 2).
  apt-get install --yes --no-install-recommends ca-certificates curl gnupg nftables iproute2 unattended-upgrades python3 \
    bind9-dnsutils openssl
  install -d -m 0755 /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
  gpg --show-keys --with-colons /etc/apt/keyrings/docker.asc | grep -q "^fpr:*$DOCKER_KEY_FPR:" || {
    echo "install.sh: Docker's key is not $DOCKER_KEY_FPR" >&2; rm -f /etc/apt/keyrings/docker.asc; exit 1; }
  local codename
  codename=$(sed -n 's/^VERSION_CODENAME=//p' /etc/os-release)
  echo "deb [signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $codename stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update
  apt-mark unhold "${DOCKER_PACKAGES[@]}" >/dev/null 2>&1 || true
  apt-get install --yes --no-install-recommends "${DOCKER_PACKAGES[@]}"
  apt-mark hold "${DOCKER_PACKAGES[@]}"
  curl -fsSL https://dl.google.com/cloudagents/add-google-cloud-ops-agent-repo.sh -o /tmp/add-ops-agent-repo.sh
  bash /tmp/add-ops-agent-repo.sh --also-install
}

mount_data() {
  local probe=0
  blkid --probe "$DATA_DEVICE" >/dev/null 2>&1 || probe=$?
  if [[ $probe -eq 2 ]]; then  # a low-level probe found no signature at all (8, conflicting ones, is not that)
    mkfs.ext4 -m 0 -E lazy_itable_init=0,lazy_journal_init=0,discard "$DATA_DEVICE"
  fi
  [[ $probe -eq 0 || $probe -eq 2 ]] || { echo "install.sh: blkid --probe exit $probe on es-data" >&2; exit 1; }
  local uuid
  uuid=$(blkid -s UUID -o value "$DATA_DEVICE")
  if ! grep -q "^UUID=$uuid /srv " /etc/fstab; then
    sed -i '\|^UUID=[^ ]* /srv ext4 |d' /etc/fstab  # a replaced es-data (RB-4, a cold path): the old disk's line goes
    echo "UUID=$uuid /srv ext4 defaults,noatime,discard,nofail 0 2" >> /etc/fstab
    systemctl daemon-reload  # srv.mount, which es-stack requires, is generated from fstab
  fi
  mkdir -p /srv
  mountpoint -q /srv || mount /srv
  install -d -m 0700 -o "$POSTGRES_UID" -g "$POSTGRES_UID" /srv/pgdata  # postgres must traverse it (uid 999)
}

install_files() {
  local f
  for f in "$src"/ops/vm/bin/*; do put 0755 "$f" "opt/es/host/bin/$(basename "$f")"; done
  # The operator's commands (§9.6: `sudo es-edge block …`; §9.9: `sudo es-probe`): sudo's secure_path holds
  # /usr/local/sbin, not our bin.
  link /opt/es/host/bin/es-edge usr/local/sbin/es-edge
  link /opt/es/host/bin/es-probe usr/local/sbin/es-probe
  for f in "$src"/ops/vm/lib/es_host/*.py; do put 0644 "$f" "opt/es/host/lib/es_host/$(basename "$f")"; done
  put 0644 "$src/es/__init__.py" opt/es/host/lib/es/__init__.py
  put 0644 "$src/es/clock.py" opt/es/host/lib/es/clock.py
  # The ops check's shared line and the control file's reader (ADR-075), and the public name it probes.
  put 0644 "$src/es/obs/__init__.py" opt/es/host/lib/es/obs/__init__.py
  put 0644 "$src/es/obs/ops_alert.py" opt/es/host/lib/es/obs/ops_alert.py
  put 0644 "$src/es/ops/__init__.py" opt/es/host/lib/es/ops/__init__.py
  put 0644 "$src/es/ops/control_file.py" opt/es/host/lib/es/ops/control_file.py
  put 0644 "$src/es/config/__init__.py" opt/es/host/lib/es/config/__init__.py
  put 0644 "$src/es/config/brand.py" opt/es/host/lib/es/config/brand.py
  put 0644 "$src/config/brand.toml" opt/es/host/lib/config/brand.toml  # es/config/brand.py: parents[2]/config
  put 0644 "$src/es/config/edge.py" opt/es/host/lib/es/config/edge.py  # es-edge reads its shared ranges through it
  put 0644 "$src/config/edge.toml" opt/es/host/lib/config/edge.toml  # es/config/edge.py: parents[2]/config
  for f in "$src"/ops/vm/nftables/*.nft; do put 0644 "$f" "etc/nftables.d/$(basename "$f")"; done
  put 0644 "$src/ops/vm/sysctl/60-es-edge.conf" etc/sysctl.d/60-es-edge.conf
  put 0644 "$src/ops/vm/modules-load/es-edge.conf" etc/modules-load.d/es-edge.conf
  for f in "$src"/ops/vm/systemd/*.service "$src"/ops/vm/systemd/*.timer; do
    put 0644 "$f" "etc/systemd/system/$(basename "$f")"
  done
  put 0644 "$src/ops/vm/ops-agent/config.yaml" etc/google-cloud-ops-agent/config.yaml
  put 0644 "$src/ops/vm/apt/20auto-upgrades" etc/apt/apt.conf.d/20auto-upgrades
  put 0644 "$src/ops/vm/apt/52es-unattended-upgrades" etc/apt/apt.conf.d/52es-unattended-upgrades
  put 0644 "$src/ops/vm/journald/es.conf" etc/systemd/journald.conf.d/es.conf
  put 0644 "$src/ops/vm/tmpfiles/es.conf" etc/tmpfiles.d/es.conf
  deployer_rule
  dir 0711 var/lib/es  # entered, not listed: es-deployer@'s login reads deploy/applied.json through it (deploy.yml step 2)
  dir 0700 var/lib/es/ops-check
  dir 0700 var/lib/es/edge
  dir 0700 var/lib/es/caddy  # /var/lib/es/caddy, the proxy's /data: its ACME account, keys and certificates (§9.3)
  dir 0700 var/lib/es/proxy  # the proxy's /etc/caddy: the applied release's Caddyfile (es-deploy step 6)
  dir 0755 var/lib/es/deploy  # es-deploy's lock and applied.json (0644; no secret in either)
  dir 0755 opt/es/releases
}

if [[ $check -eq 1 && $files_only -eq 0 ]]; then
  echo "install.sh: --check needs --files-only" >&2; exit 2
fi
if [[ $mount_only -eq 1 ]]; then
  [[ $files_only -eq 0 && $check -eq 0 && $root == / ]] || {
    echo "install.sh: --mount-data takes no other option" >&2; exit 2; }
  mount_data
  echo "install.sh: es-data mounted on /srv"
  exit 0
fi
if [[ $files_only -eq 0 ]]; then
  [[ $root == / ]] || { echo "install.sh: --root needs --files-only" >&2; exit 2; }
  install_packages
  if [[ -e $DRILL_MARKER && ! -e $DATA_DEVICE ]]; then
    echo "install.sh: drill VM without es-data: remove the external address, attach es-drill-data as es-data," \
      "then run install.sh --mount-data (RB-5)"
  else
    mount_data
  fi
fi
install_files
if [[ $check -eq 1 ]]; then
  exit "$differ"
fi
if [[ $files_only -eq 0 ]]; then
  systemd-tmpfiles --create /etc/tmpfiles.d/es.conf
  systemctl daemon-reload
  systemctl restart systemd-journald google-cloud-ops-agent systemd-modules-load systemd-sysctl
  systemctl enable "${UNITS[@]}"
  systemctl start es-edge.service
  systemctl start "${TIMERS[@]}"
  echo "install.sh: installed; start the stack with: systemctl start es-stack (after es-deploy has applied a release)"
fi
