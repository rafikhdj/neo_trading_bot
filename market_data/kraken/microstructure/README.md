# Collecteur public Kraken Spot L2

Installation Debian via `install-vps.sh` (compte debian, sudo), ou via
`Installer-Collecteur-Kraken-L2.command` généré sur le Mac. Le contrôle
d'installation en simulation de collecte exige une capture scellée des
3 paires (BTC/EUR, ETH/EUR, SOL/EUR) sans anomalie, avant d'activer le
service au démarrage. Aucun accès privé à Kraken. Les bougies et le
dashboard ne sont pas modifiés.

Le service conserve le flux réel complet du carnet top 10 avec CRC32,
les cotations issues de ce carnet et les transactions signées. Les
fichiers scellés sont conservés dans /var/lib/neo-kraken-micro. Le service
s'arrête sans purger les archives si le disque passe sous 3 GiB libres
ou si cette collecte atteint 24 GiB. Mesurer l'espace et la croissance
après la mise en service; mettre en place une destination d'archivage
vérifiée avant le plafond. Ne pas estimer 120 jours avec un échantillon
de quelques secondes.

État : `systemctl status neo-kraken-micro.service`. Historique :
`journalctl -u neo-kraken-micro.service`. Audit indépendant :
`python replay_full.py /var/lib/neo-kraken-micro` depuis une copie
stable de l'archive pour éviter la course avec les nouvelles écritures.
Ajouter `--finalized` seulement pour un échantillon fermé, d'un seul
démarrage, sans interruption. Une interruption ou un fichier partiel
n'est pas une journée de données complète. Voir docs/microstructure_research.md
dans le dépôt pour le catalogue Nautilus et la méthodologie.
