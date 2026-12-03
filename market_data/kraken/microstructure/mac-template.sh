#!/bin/bash
set -euo pipefail
umask 077
host=139.99.40.94
userhost=debian@$host
fingerprint=SHA256:Yr4zNpTIvJs/Xgu5FfENgbBbirtWujzMxHvZ8NE9bhg
tmp="$(mktemp -d /tmp/neo-micro.XXXXXXXX)"
remote=''
ready=0
keep_window() { if [[ -t 0 ]]; then read -r -p "Appuie sur Entrée pour fermer cette fenêtre. " _ || true; fi; }
cleanup() {
  ret=$?
  trap - EXIT INT TERM
  if [[ -n "$remote" ]]; then ssh_ctl "$userhost" "rm -rf -- '$remote'" </dev/null >/dev/null 2>&1 || true; fi
  if [[ -S "$tmp/ssh" ]]; then ssh_ctl -O exit "$userhost" >/dev/null 2>&1 || true; fi
  rm -rf -- "$tmp"
  if [[ $ret != 0 ]]; then
    echo "Installation ou vérification incomplète. Ne partage jamais ton mot de passe."
  fi
  keep_window
  exit "$ret"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
ssh_opts=(/usr/bin/ssh -F /dev/null -S "$tmp/ssh" -o UserKnownHostsFile="$tmp/host" -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes -o HostKeyAlgorithms=ssh-ed25519 -o IdentityFile=none -o ConnectTimeout=10 -o ServerAliveInterval=20)
ssh_ctl() { "${ssh_opts[@]}" -o ControlMaster=no -o BatchMode=yes "$@"; }
/usr/bin/ssh-keyscan -T 8 -t ed25519 "$host" > "$tmp/host" 2>/dev/null
test "$(/usr/bin/ssh-keygen -lf "$tmp/host" -E sha256 | awk 'NR==1 {print $2}')" = "$fingerprint"
if [[ $(uname -s) == Darwin ]]; then decode=-D; else decode=-d; fi
/usr/bin/base64 "$decode" > "$tmp/package.tgz" <<'NEO_PACKAGE'
__NEO_PACKAGE__
NEO_PACKAGE
CHECKSUM_INSTALLED_PAYLOAD
echo "Connexion SSH au VPS. Entre ton mot de passe uniquement dans cette fenêtre si nécessaire."
"${ssh_opts[@]}" -M -fN "$userhost"
remote="$(ssh_ctl "$userhost" 'umask 077; mktemp -d "$HOME/.kraken-micro-upload.XXXXXXXX"')"
[[ "$remote" =~ ^/home/debian/\.kraken-micro-upload\.[A-Za-z0-9]+$ ]]
ssh_ctl "$userhost" "tar -xzf - -C '$remote'" < "$tmp/package.tgz"
ssh_ctl -tt "$userhost" "bash '$remote/install-vps.sh'"
