#!/bin/bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
if [[ $(id -un) != debian ]]; then
    echo "Ce paquet est prévu pour le compte debian du VPS. Ne pas l'exécuter en root." >&2
    exit 2
fi
root=/opt/neo-kraken-micro
unit=neo-kraken-micro.service
if ! python3 -c 'import venv, ensurepip' >/dev/null 2>&1; then
    sudo apt-get update
    sudo apt-get install -y --no-install-recommends python3-venv
fi
sudo install -d -m 755 "$root"
sudo install -m 644 collect.py "$root/collect.py"
if ! sudo test -x "$root/venv/bin/python"; then
    sudo python3 -m venv "$root/venv"
fi
sudo "$root/venv/bin/python" -m pip --isolated --disable-pip-version-check install \
    --index-url https://pypi.org/simple --only-binary=:all: 'websockets==16.0'
temp="$(mktemp -d "$HOME/.kraken-micro-check.XXXXXXXX")"
trap 'rm -rf -- "$temp"' EXIT
"$root/venv/bin/python" -B "$root/collect.py" --out "$temp" --mode full --duration 45 --max-gib 1
"$root/venv/bin/python" -B replay_full.py "$temp" --finalized
sudo install -m 644 "$unit" "/etc/systemd/system/$unit"
sudo systemctl daemon-reload
sudo systemctl enable "$unit"
now="$(date --iso-8601=seconds)"
sudo systemctl restart "$unit"
for i in {1..25}; do
    if sudo journalctl -u "$unit" --since "$now" --no-pager -o cat | grep -x 'SYNCHRONIZED BTC/EUR ETH/EUR SOL/EUR' >/dev/null; then
        sudo systemctl is-active "$unit"
        printf '%s\n' "Collecteur public Kraken synchronisé : BTC/EUR, ETH/EUR, SOL/EUR." \
              "Données : /var/lib/neo-kraken-micro"
        exit 0
    fi
    sleep 1
done
sudo journalctl -u "$unit" --since "$now" --no-pager -n 25
echo "Le service a été installé, mais sa synchronisation n'a pas été confirmée." >&2
exit 1
