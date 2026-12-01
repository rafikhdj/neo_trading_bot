# NautilusTrader — phases 1 et 2

POC **backtest hors ligne uniquement**, MA 10/30, Kraken BTC/EUR spot,
bougies 5 minutes. Aucun client Kraken, chargement de `.env`, connexion au
compte, paper temps réel ou envoi réel. Les moteurs existants sont conservés.

- [Audit et compatibilité](audit.md).
- [Architecture cible et étapes suivantes](migration_plan.md).
- [Comparaison mesurée et limites](comparison.md).
- [Résultats de référence structurés](reference/summary.json).

## Installation isolée

Version retenue : `nautilus_trader==1.231.0`, publication sans suffixe de
préversion. La CLI refuse une autre version. Les références techniques sont
figées sur son [commit officiel](https://github.com/nautechsystems/nautilus_trader/tree/27a8e54e7ac3c57d6cbf8891f0283dfbaee97317),
pas sur les exemples de la documentation `latest` en cours de transition v2.

CPython 3.12 à 3.14 requis. Vérifié ici avec **Python 3.14.0, macOS 26.5.2,
Apple Silicon**. Pour cette publication PyPI, les wheels macOS exigent
macOS 26+ ARM64 ; aucun wheel macOS Intel n'a été trouvé. Vérifier la
[liste des distributions](https://pypi.org/project/nautilus_trader/1.231.0/#files)
avant d'installer sur une autre machine. Les autres plateformes ne sont pas
validées par ce POC.

Depuis la racine du repository, créer un environnement distinct de `.venv`
(hors du dossier Documents synchronisé sur macOS) :

```sh
NAUTILUS_ENV="$HOME/.local/share/neo_trading_bot/nautilus-1.231"
python3.14 -m venv "$NAUTILUS_ENV"
"$NAUTILUS_ENV/bin/python" -m pip install --only-binary=:all: -r requirements-nautilus-lock.txt
"$NAUTILUS_ENV/bin/python" -m pip check
```

`requirements-nautilus-lock.txt` fige l'environnement effectivement testé,
sans hashes de distributions ; ce n'est pas une garantie multiplateforme.
`requirements-nautilus.txt` donne les dépendances directes pour une nouvelle
résolution contrôlée. Les dépendances du projet historique ne changent pas.
Pandas est fixé à 2.3.3 : le `BarDataWrangler` Cython de cette version échoue
avec les buffers non modifiables de pandas 3.1.2. NumPy 2.3.5 évite les
avertissements observés avec pandas 2.3.3 / NumPy 2.5.5.

## Exécution reproductible

Le dossier de sortie doit être nouveau. Les dates sont UTC, intervalle
`[start, end)` ; seuls les bars entièrement contenus et clôturés sont retenus.

```sh
"$NAUTILUS_ENV/bin/python" -m nautilus_poc \
  --data market_data/kraken/XBTEUR_5m.parquet \
  --rules market_data/kraken/XBTEUR_rules.json \
  --start 2026-10-19T23:55:00Z --end 2026-10-30T02:25:00Z \
  --capital 1000 --fee-rate 0.0025 --slippage-rate 0.001 \
  --position-size 0.1 --short-window 10 --long-window 30 \
  --repeats 3 --output nautilus_results/ma-10-30-reference
```

Relancer avec `--capital 50` et un autre dossier pour mesurer l'effet des
arrondis sur un petit compte. Ce montant reste la valeur par défaut.
Pas de sélection automatique d'une période avantageuse : les trous,
doublons et dates hors grille 5 minutes sont refusés ; choisir explicitement
un segment continu. Les bornes effectives et son hash figurent dans le résultat.

Chaque expérience exporte :

- `comparison.json` : paramètres, source de stratégie, versions, hash du jeu
  de données, equity, exécutions, refus, métriques communes, statistiques
  natives séparées, différences par transaction, attribution du P&L, durées.
- `nautilus_orders.csv`, `nautilus_order_fills.csv`, `nautilus_fills.csv`,
  `nautilus_positions.csv`, `nautilus_account.csv` : DataFrames des rapports
  natifs, sans recalcul des ordres par notre moteur historique.
- `catalog/` : instrument, `Bar` et `QuoteTick` au format natif
  `ParquetDataCatalog`, relisibles par Nautilus.
- `input.parquet`, `rules.json` : copie des seules données et règles utilisées.

Les erreurs retournent un code 1, le succès un code 0. Un échec pendant
l'export peut laisser un dossier partiel ; ne pas le considérer comme une
expérience réussie sans `comparison.json`. Aucun fichier existant n'est écrasé.
Les CSV natifs contiennent des identifiants de simulation, pas du compte réel.

## Tests

```sh
"$NAUTILUS_ENV/bin/python" -m pytest test/test_nautilus_poc.py -q
"$NAUTILUS_ENV/bin/python" -m pytest -q
```

Les tests utilisent des OHLCV synthétiques, sans réseau ni credentials.
Dans l'environnement historique sans Nautilus, ce seul module de tests est
ignoré explicitement ; l'installer est nécessaire pour valider la migration.
Voir le [rapport](comparison.md#validation) pour les résultats et les
10 échecs préexistants, qui ne sont pas cachés ou corrigés dans cette PR.

Ce POC n'est pas une stratégie déployable telle quelle sur un flux réel :
ses quotes synthétiques imposent les hypothèses du backtester existant.
La phase 3 nécessite une validation du propriétaire et des tests distincts.
