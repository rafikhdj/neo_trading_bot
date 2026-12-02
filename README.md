# Neo Trading Bot · NautilusTrader

Un seul moteur principal : **NautilusTrader 1.231.0** pour les données,
backtests, paper, exécution Kraken, comptes, positions et rapports.
Les douze stratégies quantitatives restent LONG/FLAT et leurs fonctions sont
inchangées. Le moteur natif permet aussi des stratégies avancées/multi-actifs.

[Installation, architecture, commandes et limites](docs/nautilus/migration.md) ·
[Résultats de validation](docs/nautilus/validation.md) ·
[Expériences, audit et exports Research](docs/research/backtest_reliability.md) ·
[Comparaison historique du POC](docs/nautilus/comparison.md).

## Démarrage

CPython 3.12–3.14 ; vérifié sur macOS 26.5.2 ARM64 / Python 3.14.0.
Utiliser un environnement distinct de l'ancien `.venv` :

```sh
NEO_ENV="$HOME/.local/share/neo_trading_bot/nautilus-1.231"
python3.14 -m venv "$NEO_ENV"
"$NEO_ENV/bin/python" -m pip install --only-binary=:all: -r requirements-lock.txt
source "$NEO_ENV/bin/activate"
python -m pip check
python -m trading market-data instruments --pairs XBTEUR ETHEUR
python -m trading market-data import --instrument BTC/EUR.KRAKEN \
  --minutes 5 --input market_data/kraken/XBTEUR_5m.parquet
python -m backtest --strategy moving_average --instrument BTC/EUR.KRAKEN \
  --minutes 5 --params '{"short_window":10,"long_window":30}'
python -m dashboard
```

Dashboard : http://127.0.0.1:8000 — Strategy Lab, Backtesting, Paper et Live.
Il ne démarre pas de worker ou de trading réel au lancement. Les vues de détail
utilisent les rapports natifs, Plotly et la Tearsheet ; les expériences restent
consultables après redémarrage.

En backtest, sans commission fixe explicite, les taux maker/taker du catalogue
sont enregistrés avec le run. Pour BTC/EUR et ETH/EUR avec un catalogue à
0/0, le simulateur utilise le [palier spot Kraken Pro de base](https://www.kraken.com/pro/fees)
relevé le 2 décembre 2026 : 0,40 % maker et 0,80 % taker. C'est une
hypothèse de recherche, pas le tarif personnel ni le tarif historique de
chaque bougie. Pour une autre paire sans taux taker, le lancement demande
une commission fixe ou un catalogue renseigné. Les anciens résultats ne
sont pas recalculés ; relancer pour appliquer le nouveau modèle.

Les sessions utilisent le **Sandbox natif** et un Redis local avec AOF durable.
Leur lancement reste désactivé jusqu'à activation explicite après contrôles.
[Installation Redis et supervision](docs/nautilus/migration.md#paper-natif-et-supervision).
Aucun ordre réel n'a été envoyé pendant la migration.

## Outils read-only indépendants

```sh
python -m data.kraken_private
python -m live_trading.verify_read_only --public-only
```

Le premier conserve ses trois endpoints de consultation et son `.env` local.
Le second est un diagnostic historique BTC/EUR strictement read-only, pas une
certification du connecteur natif. Aucun transport maison d'ordres ne subsiste.
Les clés read-only ne sont jamais réutilisées par le runtime live natif.

## Tests

```sh
python -m pytest -q
```

Redis Server et Node sont nécessaires aux tests d'intégration et de dashboard.
Ils utilisent un Redis temporaire et des flux simulés, sans credentials Kraken.
Voir les commandes et résultats réels dans le rapport de validation.

Les anciens moteurs et leurs tests spécifiques ont été remplacés. Les utilitaires
mathématiques de notebook restent testés, avec les dix cas historiques corrigés.
Les Parquet d'origine sont conservés ; `runtime/` et `.env` sont exclus de Git.
