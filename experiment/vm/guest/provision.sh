#!/bin/bash
# Provision the golden machine. Runs inside the build machine as root.
# build_golden.py pushes this directory to /root/cpph-build together with
# provision.env (generated from golden.lock.json) and uvwarm/ (pyproject.toml, uv.lock).
# Every download is checked against a pinned SHA-256; apt reads a fixed Ubuntu snapshot.
set -euo pipefail
BUILD=/root/cpph-build
# shellcheck disable=SC1091
. "$BUILD/provision.env"
export DEBIAN_FRONTEND=noninteractive
log() { echo "[provision $(date -u +%H:%M:%S)] $*"; }

log "apt: snapshot $APT_SNAPSHOT"
APT=(apt-get -o Acquire::Retries=3 -o Dpkg::Options::=--force-confold --snapshot "$APT_SNAPSHOT")
"${APT[@]}" update
"${APT[@]}" -y full-upgrade
# shellcheck disable=SC2086
"${APT[@]}" -y --no-install-recommends install $APT_PKGS
# Fail if apt resolved a pinned package to anything else.
for spec in $APT_PKGS; do
  case "$spec" in *=*) pkg=${spec%%=*}; want=${spec#*=}
    got=$(dpkg-query -W -f='${Version}' "$pkg")
    [ "$got" = "$want" ] || { echo "pin mismatch: $pkg $got != $want" >&2; exit 1; } ;;
  esac
done

log "guest user $GUEST_USER, uid $GUEST_UID (the base image's ubuntu user is removed)"
if id ubuntu >/dev/null 2>&1; then userdel -r ubuntu 2>/dev/null || userdel ubuntu; fi
if ! id "$GUEST_USER" >/dev/null 2>&1; then
  groupadd -g "$GUEST_UID" "$GUEST_USER"
  useradd -m -u "$GUEST_UID" -g "$GUEST_UID" -s /bin/bash "$GUEST_USER"
fi
[ "$(id -u "$GUEST_USER")" = "$GUEST_UID" ] || { echo "$GUEST_USER has uid $(id -u "$GUEST_USER"), want $GUEST_UID" >&2; exit 1; }

log "bubblewrap setuid root, for the Codex sandbox"
# Codex 0.167's Linux sandbox requires bubblewrap. In an unprivileged container on a host with
# kernel.apparmor_restrict_unprivileged_userns=1, the agent user cannot create user namespaces,
# so bwrap runs in its documented setuid mode: it sets up the namespaces with container-root
# privileges and drops them before running the command (it refuses --cap-add for non-root).
# Container root is not host root. The containers also need security.nesting=true (mounts).
chmod 4755 /usr/bin/bwrap

log "compiler defaults: clang 18 (cc, c++, llvm-symbolizer for sanitizer reports)"
update-alternatives --install /usr/bin/cc cc /usr/bin/clang 100
update-alternatives --install /usr/bin/c++ c++ /usr/bin/clang++ 100
ln -sf /usr/bin/llvm-symbolizer-18 /usr/local/bin/llvm-symbolizer

fetch() { # url sha256 out
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet -
}
log "node $NODE_VERSION"
fetch "$NODE_URL" "$NODE_SHA256" /tmp/node.tar.xz
rm -rf /opt/node && mkdir -p /opt/node && tar -xJf /tmp/node.tar.xz -C /opt/node --strip-components=1
for b in node npm npx; do ln -sf "/opt/node/bin/$b" "/usr/local/bin/$b"; done

log "uv $UV_VERSION"
fetch "$UV_URL" "$UV_SHA256" /tmp/uv.tar.gz
mkdir -p /tmp/uv && tar -xzf /tmp/uv.tar.gz -C /tmp/uv --strip-components=1
install -m 0755 /tmp/uv/uv /tmp/uv/uvx /usr/local/bin/

log "codex $CODEX_VERSION"
export npm_config_cache=/tmp/npm-cache npm_config_update_notifier=false npm_config_fund=false npm_config_audit=false
reg=$(npm view "@openai/codex@$CODEX_VERSION" dist.integrity)
[ "$reg" = "$CODEX_INTEGRITY" ] || { echo "registry integrity changed for codex $CODEX_VERSION" >&2; exit 1; }
reg=$(npm view "$CODEX_PLATFORM_PACKAGE" dist.integrity)
[ "$reg" = "$CODEX_PLATFORM_INTEGRITY" ] || { echo "registry integrity changed for $CODEX_PLATFORM_PACKAGE" >&2; exit 1; }
npm install -g --prefix /usr/local "@openai/codex@$CODEX_VERSION"

log "python $UV_PYTHON via uv, prewarm uv cache from the repository lock"
export UV_PYTHON_INSTALL_DIR=/opt/uv/python UV_CACHE_DIR=/opt/uv/cache
uv python install "$UV_PYTHON"
(cd "$BUILD/uvwarm" && uv sync --frozen --no-install-project --python "$UV_PYTHON" && rm -rf .venv)
chmod -R a+rX /opt/uv
chown -R "$GUEST_USER:" /opt/uv/cache

log "guest user $GUEST_USER (uid $GUEST_UID): no sudo, locked root"
rm -f /etc/sudoers.d/orbstack /etc/sudoers.d/90-incus /etc/sudoers.d/90-cloud-init-users
for g in sudo adm lxd; do gpasswd -d "$GUEST_USER" "$g" >/dev/null 2>&1 || true; done
passwd -l root >/dev/null

log "egress firewall"
install -d -m 0755 /etc/cpph
install -m 0644 "$BUILD/egress.nft" /etc/cpph/egress.nft
install -m 0644 "$BUILD/cpph-egress.service" /etc/systemd/system/cpph-egress.service
systemctl enable cpph-egress.service
install -m 0644 "$BUILD/cpph-ready.service" /etc/systemd/system/cpph-ready.service
systemctl enable cpph-ready.service
nft -f /etc/cpph/egress.nft

log "manifest"
install -m 0755 "$BUILD/manifest.sh" /etc/cpph/manifest.sh
/etc/cpph/manifest.sh "$BUILD/provision.env" > /etc/cpph/image-manifest.json

log "cleanup"
apt-get clean
rm -rf /var/lib/apt/lists/* /tmp/* /root/.npm /root/.cache /root/.local "$BUILD"
log done
